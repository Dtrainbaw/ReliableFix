"""Run from ReliableFix: python -m benchmark qualify|run|report OUTPUT."""
import argparse
import copy
import json
import os
import platform
import subprocess
import sys
from pathlib import Path

import pytest

from reliablefix.__main__ import run
from reliablefix.core import Task, Workspace, digest
from reliablefix.model import ChatModel
from reliablefix.sandbox import Docker, IMAGE
from reliablefix.verifier import verify

ROOT = Path(__file__).resolve().parents[1]
SUITE = ROOT / "benchmark/suite.json"
BASE = "eaedbf3cf1b70f1a951d22eab8e1bceba42efef7"
BUDGET = 10


def write(path, data):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(data, indent=2, ensure_ascii=True), encoding="utf8")
    temp.replace(path)


def read(path):
    return json.loads(path.read_bytes())


def manifests():
    return [(item, ROOT / "tasks" / (item["task"] + ".json")) for item in read(SUITE)]


def lock():
    git = ["git", "-c", f"safe.directory={ROOT.as_posix()}", "-C", str(ROOT)]
    for src in (ROOT / "reliablefix").glob("*.py"):
        frozen = subprocess.check_output(git + ["show", f"{BASE}:reliablefix/{src.name}"])
        if frozen.splitlines() != src.read_bytes().splitlines():
            raise ValueError(f"baseline changed: {src.name}")
    return configuration()


def configuration():
    return dict(commit=BASE, manifests={p.name:digest(p.read_bytes()) for _, p in manifests()},
                suite=digest(SUITE.read_bytes()), model="deepseek-flash", temperature=0,
                thinking="disabled", steps=BUDGET, max_output_tokens=2048, image=IMAGE,
                tools=["search","read","replace","submit"], python=sys.version,
                platform=platform.platform(), pytest=pytest.__version__)


def qualify(root):
    root.mkdir(parents=True, exist_ok=False)
    env = lock()
    box = Docker()
    env["docker"] = json.loads(subprocess.check_output(box.cli + ["version","--format","{{json .}}"], timeout=45))
    env["probe"] = box.probe()
    write(root / "environment.json", env)
    for spec, path in manifests():
        task = Task(path)
        base = task.snapshot()
        fixed = copy.copy(task)
        fixed.commit = spec["fix"]
        changes = {k:v for k,v in fixed.snapshot().items() if v != base[k]}
        if not changes:
            raise ValueError(f"no upstream source fix for {path.name}")
        for label, candidate in [("red", {}), ("green", changes)]:
            directory = root / spec["task"] / label
            directory.mkdir(parents=True)
            verdict = verify(task, candidate, box, directory, lambda *a, **kw: None)
            write(directory / "verdict.json", verdict)
            rows = read(directory / "observations.json")
            failures = [r["id"] for r in rows if not matches(r)]
            expected = spec["red"] if label == "red" else []
            if set(failures) != set(expected) or verdict["passed"] != (label == "green"):
                raise ValueError(f"{path.name} {label}: actual failures {failures}, expected {expected}")
            print(spec["task"], label, failures, flush=True)
    write(root / "qualified.json", lock())


def matches(row):
    return row["exit"] == 0 and row["valid"] and json.dumps(row["actual"], sort_keys=True) == json.dumps(row["expected"], sort_keys=True)


def batch(root):
    if read(root / "qualified.json") != lock():
        raise ValueError("configuration differs from qualified suite")
    agent = ChatModel()
    if agent.model != "deepseek-flash" or not os.getenv("DEEPSEEK_API_KEY"):
        raise ValueError("expected configured baseline model")
    output = root / "model"
    output.mkdir()  # A second invocation cannot overwrite or silently retry a trial.
    for spec, path in manifests():
        parent = output / spec["task"]
        result = run(path, agent, BUDGET, parent, Docker())
        print(spec["task"], result["state"], flush=True)
        if result["state"] == "cancelled":
            break
    report(root)


def measure(events, result):
    responses = [e for e in events if e["event"] == "model.response"]
    tools = [e for e in events if e["event"] == "tool.result"]
    requests = sum(e["event"] == "model.request" for e in events)
    def tokens(key):
        if len(responses) == requests and all(key in e["usage"] for e in responses):
            return sum(e["usage"][key] for e in responses)
        return None
    return dict(state=result["state"], run=result["run"], reason=result["reason"] or result["state"],
                calls=requests, tools=len(tools),
                tool_errors=sum(isinstance(e["observation"], dict) and "tool_error" in e["observation"] for e in tools),
                input=tokens("prompt_tokens"), output=tokens("completion_tokens"), seconds=events[-1]["t"])


def partial_diff(path, task_path, events):
    """Recover successful edits if the agent stopped before submission."""
    if path.with_name("candidate.diff").exists():
        return
    actions = {}
    ws = Workspace(Task(task_path).snapshot())
    for event in events:
        if event["event"] == "model.response":
            actions[event["step"]] = event["action"]
        elif event["event"] == "tool.result" and event["observation"] == "edited":
            ws.act(json.loads(actions[event["step"]]))
    path.with_name("unsubmitted.diff").write_bytes(ws.diff().encode())


def report(root):
    rows = []
    for spec, task_path in manifests():
        files = list((root / "model" / spec["task"]).glob("*/result.json"))
        if len(files) > 1:
            raise ValueError("ambiguous trial")
        if not files:
            rows.append(dict(task=spec["task"], state="missing"))
            continue
        path = files[0]
        events = [json.loads(s) for s in path.with_name("trace.jsonl").read_bytes().splitlines()]
        partial_diff(path, task_path, events)
        row = measure(events, read(path))
        rows.append(dict(task=spec["task"], **row))
    def score(group):
        completed = sum(r["state"] != "missing" for r in group)
        passed = sum(r["state"] == "succeeded" for r in group)
        return dict(planned=len(group), completed=completed, successes=passed,
                    success_rate=passed / len(group) if completed == len(group) else None)
    write(root / "summary.json", {"all": score(rows), "new_tasks": score(rows[1:]), "rows": rows})


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["qualify","run","report"])
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    {"qualify":qualify, "run":batch, "report":report}[args.mode](args.output.resolve())
