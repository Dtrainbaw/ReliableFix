"""Replay phase-three observations against the pinned Git blobs, without running repo code."""
import argparse
import json
from pathlib import Path

from benchmark.__main__ import ROOT, manifests, write
from benchmark.feedback import diagnose
from benchmark.feedback_trial import load_events
from reliablefix.core import Task, Workspace, digest


class Coverage:
    """Visible columns start at zero. Intervals are prefixes because read starts at a line."""
    def __init__(self):
        self.prefixes = {}

    def record(self, path, version, source, start, observation):
        window = source.splitlines()[start-1:start+48]
        expected = "\n".join(window)
        if observation != expected[:8000]:
            raise ValueError("read disagrees with Git replay")
        rows = []
        # Empty output does not distinguish an empty line from no visible content.
        visible_rows = observation.split("\n") if observation else []
        if len(expected) > len(observation) and observation.endswith("\n"):
            visible_rows.pop()  # The next line's first character did not fit.
        for line, visible in enumerate(visible_rows, start):
            key = (path, version, line)
            previous = self.prefixes.get(key)
            count = len(visible)
            self.prefixes[key] = max(previous or 0, count)
            rows.append((line, count, max(0, count - (previous or 0)), previous is None))
        return dict(first=start if rows else None, last=rows[-1][0] if rows else None,
                    visible_lines=len(rows), new_lines=sum(r[3] for r in rows),
                    visible_chars=sum(r[1] for r in rows), new_chars=sum(r[2] for r in rows),
                    last_line_chars=rows[-1][1] if rows else 0,
                    clipped=len(expected) > len(observation), file_sha256=version)


class Versions:
    def __init__(self, files):
        self.hashes = {p:digest(v.encode()) for p, v in files.items()}
        self.history = [self.fingerprint()]

    def fingerprint(self):
        return digest(json.dumps(sorted(self.hashes.items()), separators=(",", ":")).encode())

    def edit(self, path, content):
        self.hashes[path] = digest(content.encode())
        current = self.fingerprint()
        if current == self.history[-1]:
            return "unchanged"
        returned = current in self.history
        self.history.append(current)
        for period in range(2, len(self.history)//2 + 1):
            if self.history[-period:] == self.history[-2*period:-period]:
                return f"repeated_cycle_{period}"
        return "returned" if returned else "changed"


def replay(task, events):
    ws = Workspace(task.snapshot())
    versions, coverage = Versions(ws.files), Coverage()
    steps = events[0]["budget"]
    responses = {e["step"]:e for e in events if e["event"] == "model.response"}
    loaded = next(e for e in events if e["event"] == "task.loaded")
    if task.commit != loaded["commit"] or task.name != loaded["task"]:
        raise ValueError("trace and manifest differ")
    rows = []
    for e in events:
        if e["event"] not in ("tool.result", "agent.end"):
            continue
        n = e["step"]
        response = responses[n]
        raw = response["action"]
        try:
            action = json.loads(raw)
        except ValueError:
            action = None
        tool = action.get("tool") if isinstance(action, dict) else None
        row = dict(step=n, before=steps-n+1, after=steps-n, tool=tool,
                   usage=response["usage"], finish_reason=response.get("finish_reason"),
                   raw_response_step=n, transition="unchanged")
        obs = e.get("observation")
        if isinstance(obs, dict) and "tool_error" in obs:
            row["error"] = diagnose(raw, obs["tool_error"])[1]
            row["reported"] = obs["tool_error"]
        elif e["event"] == "tool.result":
            if ws.act(action) != obs:
                raise ValueError(f"tool result mismatch at step {n}")
            path = action.get("path")
            row["path"] = path
            if tool == "read":
                row["read"] = coverage.record(path, versions.hashes[path], ws.files[path],
                                              action.get("line", 1), obs)
            elif tool == "search":
                row.update(query=action["query"], hits=len(obs))
            elif tool == "replace":
                row["transition"] = versions.edit(path, ws.files[path])
        row.update(fingerprint=versions.history[-1], candidate_paths=sorted(ws.freeze()))
        rows.append(row)
    return dict(run=events[0]["run"], commit=task.commit, state=events[-1]["state"], rows=rows,
                diff_sha256=digest(ws.diff().encode()))


def main(output):
    output.mkdir(parents=True, exist_ok=False)
    for spec, path in manifests():
        parent = ROOT/"runs/phase3-feedback/enhanced"/spec["task"]
        trace, = parent.glob("*/trace.jsonl")
        events = load_events(trace)
        if events[-1]["state"] != "budget_exhausted":
            continue
        result = replay(Task(path), events)
        if digest(trace.with_name("unsubmitted.diff").read_bytes()) != result["diff_sha256"]:
            raise ValueError("archived patch disagrees with replay")
        write(output/(path.stem+".json"), dict(trace=str(trace.relative_to(ROOT).as_posix()),
              trace_sha256=digest(trace.read_bytes()), **result))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    main(parser.parse_args().output)
