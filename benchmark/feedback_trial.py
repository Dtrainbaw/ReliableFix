"""Matched tool-feedback experiment. Run or summarize without rewriting historical evidence."""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
import subprocess

from benchmark.__main__ import ROOT, BUDGET, lock, manifests, measure, partial_diff, read, write
from benchmark.feedback import diagnose, render
from reliablefix.__main__ import run
from reliablefix.core import digest
from reliablefix.model import ChatModel
from reliablefix.sandbox import Docker

HIST = ROOT / "runs/phase2-baseline"


class FeedbackModel:
    """Keep raw observations; audit the exact substitution used on the wire."""
    def __init__(self, group, audit, credential):
        self.base = ChatModel()
        self.name, self.model = self.base.name, self.base.model
        self.group, self.audit, self.credential = group, audit, credential
        self.replacements = {}

    def action(self, history):
        index = len(history) - 1
        change = None
        if index > 1 and self.group == "enhanced":
            obs = json.loads(history[index]["content"])
            if isinstance(obs, dict) and "tool_error" in obs:
                change = render(history[index-1]["content"], obs["tool_error"])
                self.replacements[index] = dict(role="user", content=json.dumps(change))
        messages = [self.replacements.get(i, message) for i, message in enumerate(history)]
        with self.audit.open("a", encoding="utf8") as f:
            f.write(json.dumps(dict(step=index//2+1, changed=change,
                                    sent_sha256=digest(json.dumps(messages).encode()))) + "\n")
        os.environ["DEEPSEEK_API_KEY"] = self.credential
        try:
            return self.base.action(messages)
        finally:
            os.environ.pop("DEEPSEEK_API_KEY", None)


def experiment(root):
    credential = os.environ.pop("DEEPSEEK_API_KEY")
    if lock() != read(HIST/"qualified.json") or ChatModel().model != "deepseek-flash":
        raise ValueError("Qualified environment or model changed")
    box = Docker()
    server = json.loads(subprocess.check_output(box.cli + ["version","--format","{{json .Server}}"], timeout=30))
    previous = read(HIST/"environment.json")["docker"]["Server"]
    if any(server[k] != previous[k] for k in ("Version","Os","Arch")):
        raise ValueError("Docker engine differs from qualified baseline")
    checks = box.probe()
    root.mkdir(parents=True, exist_ok=False)
    plan = [(spec["task"], group) for i, (spec, _) in enumerate(manifests())
            for group in (("basic","enhanced") if i % 2 == 0 else ("enhanced","basic"))]
    write(root/"design.json", dict(config=lock(), order=plan, docker=server["Version"], checks=checks,
          feedback_sha256=digest(Path(__file__).with_name("feedback.py").read_bytes()),
          driver_sha256=digest(Path(__file__).read_bytes())))
    for task, group in plan:
        path = ROOT/"tasks"/(task+".json")
        parent = root/group/task
        parent.mkdir(parents=True)
        model = FeedbackModel(group, parent/"requests.jsonl", credential)
        result = run(path, model, BUDGET, parent, Docker())
        print(task, group, result["state"], flush=True)
        if result["state"] == "cancelled":
            return
    report(root)


def load_events(path):
    return [json.loads(line) for line in path.read_bytes().splitlines()]


def metrics(events, result):
    row = measure(events, result)
    raw = {e["step"]:e["action"] for e in events if e["event"] == "model.response"}
    outcomes, errors = {}, []
    edit = None
    for e in events:
        if e["event"] == "agent.end" and e.get("reason") == "submitted":
            outcomes[e["step"]] = True
        if e["event"] != "tool.result":
            continue
        obs, step = e["observation"], e["step"]
        failed = isinstance(obs, dict) and "tool_error" in obs
        outcomes[step] = not failed
        if failed:
            kind, code, _, _ = diagnose(raw[step], obs["tool_error"])
            errors.append(dict(step=step, category=kind, code=code))
        if obs == "edited" and edit is None:
            edit = step
    next_steps = [e["step"]+1 for e in errors if e["step"]+1 in raw]
    row.update(errors=errors, first_edit=edit, opportunities=len(next_steps),
               recovered=sum(outcomes.get(step, False) for step in next_steps))
    return row


def report(root):
    output = {}
    for group, folder in (("historical", HIST/"model"), ("basic", root/"basic"), ("enhanced", root/"enhanced")):
        rows = []
        for spec, path in manifests():
            parent = folder/spec["task"]
            results = list(parent.glob("*/result.json"))
            if len(results) != 1:
                raise ValueError(f"Expected one completed trial at {parent}")
            f = results[0]
            events = load_events(f.with_name("trace.jsonl"))
            if group != "historical":
                partial_diff(f, path, events)
            rows.append(dict(task=spec["task"], **metrics(events, read(f))))
        totals = {k:sum(row[k] for row in rows) if all(row[k] is not None for row in rows) else None
                  for k in ("calls","tools","tool_errors","input","output","seconds","recovered","opportunities")}
        totals.update(successes=sum(row["state"]=="succeeded" for row in rows), tasks=len(rows),
                      categories=dict(Counter(e["category"] for row in rows for e in row["errors"])))
        output[group] = dict(totals=totals, rows=rows)
    write(root/"metrics.json", output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["run","report"])
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    (experiment if args.mode == "run" else report)(args.output.resolve())
