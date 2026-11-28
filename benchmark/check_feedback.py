"""Offline audit of the two sets of outgoing model messages against the raw events."""
import argparse
import json
from pathlib import Path

from benchmark.__main__ import manifests, read, write
from benchmark.feedback import render
from benchmark.feedback_trial import load_events
from reliablefix.core import digest
from reliablefix.model import RULES


def fingerprint(messages):
    return digest(json.dumps(messages).encode())


def check(root):
    checked = {}
    first_requests = {}
    for spec, path in manifests():
        task = read(path)
        initial = [dict(role="system", content=RULES),
                   dict(role="user", content=task["issue"] + "\nFiles: " + ", ".join(task["files"]))]
        for group in ("basic", "enhanced"):
            parent = root/group/spec["task"]
            traces = list(parent.glob("*/trace.jsonl"))
            if len(traces) != 1:
                raise ValueError(f"ambiguous or missing run: {parent}")
            audits = load_events(parent/"requests.jsonl")
            original, sent = list(initial), list(initial)
            changed = None
            count = 0
            for e in load_events(traces[0]):
                if e["event"] == "model.request":
                    a = audits[count]
                    if (a["step"] != e["step"] or a["changed"] != changed
                            or a["sent_sha256"] != fingerprint(sent)
                            or e["messages_sha256"] != fingerprint(original)):
                        raise ValueError(f"request mismatch in {parent}, step {e['step']}")
                    if count == 0:
                        first_requests.setdefault(spec["task"], a["sent_sha256"])
                        if a["sent_sha256"] != first_requests[spec["task"]]:
                            raise ValueError("paired initial requests differ")
                    count += 1
                    changed = None
                elif e["event"] == "model.response":
                    raw = e["action"]
                    for history in (original, sent):
                        history.append(dict(role="assistant", content=raw))
                elif e["event"] == "tool.result":
                    obs = e["observation"]
                    original.append(dict(role="user", content=json.dumps(obs)))
                    if group == "enhanced" and isinstance(obs, dict) and "tool_error" in obs:
                        changed = render(raw, obs["tool_error"])
                    sent.append(dict(role="user", content=json.dumps(changed or obs)))
            if count != len(audits):
                raise ValueError("request count differs")
            checked[f"{group}/{spec['task']}"] = count
    write(root/"audit.json", dict(requests=sum(checked.values()), trials=checked,
                                  paired_initial_requests=len(first_requests)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    check(parser.parse_args().root)
