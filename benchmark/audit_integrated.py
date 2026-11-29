"""Cross-check stored artifacts without loading a target repository or starting a model."""
import argparse
import json
from pathlib import Path

from reliablefix.core import digest
from reliablefix.model import RULES
from reliablefix.review import encode


def audit(directory):
    events = [json.loads(line) for line in (directory/"trace.jsonl").read_bytes().splitlines()]
    result = json.loads((directory/"result.json").read_bytes())
    task_data = (directory/"task.json").read_bytes()
    task = json.loads(task_data)
    history = [dict(role="system",content=RULES),
               dict(role="user",content=task["issue"]+"\nFiles: "+", ".join(task["files"]))]
    def require(ok, label):
        if not ok:
            raise ValueError(f"audit mismatch: {label}")
    pending = None
    snapshot = None
    entered = False
    step = 0
    manifest = False
    verdict = None
    observations = []
    for e in events:
        require(e["run"] == result["run"] == directory.name, "run ID")
        kind = e["event"]
        if kind == "task.loaded":
            require(e["manifest"]==digest(task_data) and e["task"]==task["id"], "task manifest")
            manifest = True
        elif kind == "model.request":
            step += 1
            require(step == e["step"] and digest(json.dumps(history).encode())==e["messages_sha256"], "history")
        elif kind == "model.response":
            require(step == e["step"], "response step")
            history.append(dict(role="assistant",content=e["action"]))
        elif kind == "tool.result":
            require(step == e["step"], "tool step")
            history.append(dict(role="user",content=json.dumps(e["observation"])))
        elif kind == "context.view":
            require(e["step"]==step and digest(encode(e["messages"]).encode())==e["sha"], "context view")
        elif kind == "budget.reserved":
            require(pending is None, "overlapping reservation")
            pending = (e["actor"],e["step"])
        elif kind == "budget.settled":
            require(pending==(e["actor"],e["step"]) and e["ledger"]["reserved"] is None, "settlement")
            pending = None
        elif kind == "transport.request":
            require(pending==("repair",step) and digest(json.dumps(e["body"]).encode())==e["body_sha256"],
                    "request bytes and reservation")
        elif kind == "candidate.frozen":
            snapshot = e
        elif kind == "review.request":
            require(e["candidate"]==snapshot["candidate"] and e["session"].startswith(result["run"]+"/")
                    and pending==(e["session"],e["step"]) and e["sha"]==digest(encode(e["messages"]).encode()),
                    "review request")
        elif kind == "review.end":
            report = json.loads((directory/"review.json").read_bytes())
            require(snapshot["candidate"]==e["candidate"]==report["candidate_hash"]
                    and snapshot["patch"]==report["patch_hash"],"review identity")
        elif kind == "verification.start":
            require(snapshot is not None, "candidate frozen before verify")
            entered = True
        elif kind == "verification.case":
            require(entered and e["candidate"] == snapshot["patch"], "observation candidate")
            observations.append({k:e[k] for k in ("id","exit","valid","actual","expected")})
        elif kind == "verification.end":
            verdict = {k:e[k] for k in ("candidate","cases","passed","pytest_exit","observations_sha256")}
            payload = (directory/"candidate.json").read_bytes()
            records = (directory/"observations.json").read_bytes()
            require(entered and e["candidate"]==snapshot["patch"]==digest(payload)
                    and e["observations_sha256"]==digest(records),"verification artifacts")
            rows = json.loads(records)
            require(encode(rows)==encode(observations) and e["cases"]==len(task["cases"])
                    and [(r["id"],encode(r["expected"])) for r in rows]
                    == [(c["id"],encode(c["expected"])) for c in task["cases"]], "verification cases")
            accepted = all(r["exit"]==0 and r["valid"] and encode(r["actual"])==encode(r["expected"]) for r in rows)
            require(accepted is e["passed"] and e["pytest_exit"] == int(not accepted), "oracle result")
    end = events[-1]
    require(manifest and pending is None and end["event"]=="run.end" and end["state"]==result["state"]
            and end["task"]==task["id"] and entered==end["verifier_entered"],"terminal state")
    if result["state"]=="succeeded":
        require(verdict and verdict==end["verification"]==result["verification"] and verdict["passed"]
                and verdict["pytest_exit"]==0 and json.loads(payload)["changes"],"success")
    return dict(run=result["run"],task=task["id"],repair_requests=step,state=result["state"],events=len(events))


if __name__=="__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory",type=Path)
    print(json.dumps(audit(parser.parse_args().directory)))
