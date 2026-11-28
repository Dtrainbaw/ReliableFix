"""Replay recorded outcomes; proposals are counterfactual and never sent."""
import argparse
from collections import Counter
import json
from pathlib import Path

from benchmark.__main__ import ROOT, write
from benchmark.feedback_trial import HIST, load_events
from benchmark.stagnation import Allowance, Detector, Intervention


def inspect_run(events):
    detector, policy = Detector(), Intervention()
    raw, accepted, signals, subtypes = {}, {}, [], Counter()
    cap_hits = 0
    for e in events:
        step = e.get("step")
        if e["event"] == "model.response":
            raw[step] = e["action"]
            cap_hits += e["usage"].get("completion_tokens") == 2048
        if e["event"] == "agent.end" and e["reason"] == "submitted":
            accepted[step] = True
        if e["event"] != "tool.result":
            continue
        obs = e["observation"]
        failed = isinstance(obs, dict) and "tool_error" in obs
        accepted[step] = not failed
        if failed:
            subtypes[subtype(raw[step], obs)] += 1
        signal = detector.observe(step, raw[step], obs)
        if signal:
            message = policy.propose(signal, step, raw[step], obs, Allowance(10-step, 8192, 60))
            signals.append(dict(step=step, signal=signal, proposed_message=message))
    for item in signals:
        item["observed_next_legal_without_new_policy"] = accepted.get(item["step"] + 1)
    return dict(run=events[0]["run"], signals=signals, cap_hits=cap_hits, error_types=dict(subtypes))


def subtype(raw, obs):
    from benchmark.feedback import diagnose, FORMS
    _, code, _, _ = diagnose(raw, obs["tool_error"])
    if code == "invalid_json":
        try:
            _, end = json.JSONDecoder().raw_decode(raw.lstrip())
            tail = raw.lstrip()[end:].lstrip()
            if tail.startswith("---"):
                tail = tail[3:].lstrip()
            other, _ = json.JSONDecoder().raw_decode(tail)
            if isinstance(other, dict):
                return "multiple_objects"
        except ValueError:
            pass
    if code == "tool_selector":
        value = json.loads(raw)
        if "tool" not in value:
            return "missing_selector"
        if isinstance(value["tool"], str) and value["tool"] not in FORMS:
            return "unknown_name"
    return code


def main(out):
    groups = {"historical": HIST/"model", "basic": ROOT/"runs/phase3-feedback/basic",
              "enhanced": ROOT/"runs/phase3-feedback/enhanced"}
    out.mkdir(parents=True, exist_ok=True)
    for group, folder in groups.items():
        paths = sorted(folder.glob("*/*/trace.jsonl"))
        if len(paths) != 6:
            raise ValueError("incomplete suite")
        write(out/(group+".json"), {p.parent.parent.name:inspect_run(load_events(p)) for p in paths})


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    main(parser.parse_args().output)
