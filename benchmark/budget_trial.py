"""Six interleaved pairs, one notice before request 8. No transport retries."""
import argparse
import json
import os
from pathlib import Path
import subprocess

from benchmark.__main__ import BUDGET, ROOT, configuration, manifests, partial_diff, read, write
from benchmark.feedback import render
from benchmark.feedback_trial import FeedbackModel, HIST, load_events, metrics
from reliablefix.__main__ import run
from reliablefix.core import Task, digest
from reliablefix.model import ChatModel, RULES
from reliablefix.sandbox import Docker


def reminder(remaining, has_candidate):
    if remaining != 3:
        return None
    prefix = "Harness step budget: 3 actions remain, including this one. "
    if has_candidate:
        return prefix + "There is a nonempty candidate. Plan any remaining checks and submit if ready."
    return prefix + "There is no candidate yet. Focus exploration and leave room for an edit and submission."


class AuditedChat(ChatModel):
    def __init__(self, audit):
        super().__init__()
        self.audit = audit
        self.notice = None
        self.notice_index = None

    def request_body(self, history):
        messages = list(history)
        if self.notice is not None:
            index = self.notice_index
            messages[index] = dict(role="user", content=messages[index]["content"]+"\n\n"+self.notice)
        payload = super().request_body(messages)
        with self.audit.open("a", encoding="utf8") as out:
            out.write(json.dumps(dict(step=len(messages)//2, body_sha256=digest(payload),
                                      body=json.loads(payload)))+"\n")
        return payload


class TrialModel(FeedbackModel):
    def __init__(self, arm, parent, credential):
        super().__init__("enhanced", parent/"feedback.jsonl", credential)
        self.arm = arm
        self.base = AuditedChat(parent/"requests.jsonl")

    def before_request(self, step, remaining, has_candidate):
        note = reminder(remaining, has_candidate) if self.arm == "treatment" else None
        if note:
            self.base.notice_index = 2*step-1
            self.base.notice = note
        return note

    @property
    def finish_reason(self):
        return self.base.finish_reason


def experiment(root, *, search_trial=False):
    credential = os.environ.pop("DEEPSEEK_API_KEY")
    config = configuration()
    if config != read(HIST/"qualified.json") or ChatModel().model != config["model"]:
        raise ValueError("configuration differs from qualified suite")
    frozen = "c99dbcc0476fcc513917b2e40d2970ad1b3b1120"
    git = ["git", "-c", f"safe.directory={ROOT.as_posix()}", "-C", str(ROOT)]
    for path in ("reliablefix/core.py","reliablefix/sandbox.py","reliablefix/oracle.py",
                 "reliablefix/verifier.py","benchmark/feedback.py","benchmark/feedback_trial.py"):
        if subprocess.check_output(git+["show",f"{frozen}:{path}"]).splitlines() != (ROOT/path).read_bytes().splitlines():
            raise ValueError("frozen dependency changed: "+path)
    box = Docker()
    server = json.loads(subprocess.check_output(box.cli+["version","--format","{{json .Server}}"], timeout=30))
    expected = read(HIST/"environment.json")["docker"]["Server"]
    if any(server[k] != expected[k] for k in ("Version","Os","Arch")):
        raise ValueError("Docker engine differs from qualification")
    checks = box.probe()
    plan = [(path.stem, arm) for i, (_, path) in enumerate(manifests())
            for arm in (("control","treatment") if i%2 == 0 else ("treatment","control"))]
    root.mkdir(parents=True, exist_ok=False)
    sources = [p for folder in ("benchmark","reliablefix") for p in (ROOT/folder).glob("*.py")]
    parent_commit = "97af849f8e8321308daf87373d3be5625eaaac8e" if search_trial else frozen
    write(root/"design.json", dict(qualified=config, parent_commit=parent_commit, order=plan, checks=checks,
          factor="search_order" if search_trial else "budget_notice",
          docker={k:server[k] for k in ("Version","Os","Arch")}, remaining_threshold=None if search_trial else 3,
          max_requests=len(plan)*BUDGET, code={p.relative_to(ROOT).as_posix():digest(p.read_bytes()) for p in sources}))
    for task, arm in plan:
        parent = root/arm/task
        parent.mkdir(parents=True)
        model = TrialModel(arm, parent, credential)
        if search_trial:
            from functools import partial
            from reliablefix.retrieval import order_hits
            result = run(ROOT/"tasks"/(task+".json"), model, BUDGET, parent, Docker(),
                         search_order=partial(order_hits,ranked=arm=="treatment"))
        else:
            result = run(ROOT/"tasks"/(task+".json"), model, BUDGET, parent, Docker(), model.before_request)
        print(task, arm, result["state"], flush=True)
        if result["state"] == "cancelled":
            break
    report(root)


def audit_requests(parent, task, arm, events):
    """Independently reconstruct each message from the original issue, response and observation."""
    audit = parent/"requests.jsonl"
    wire = load_events(audit) if audit.exists() else []
    feedback = parent/"feedback.jsonl"
    feedback_rows = load_events(feedback) if feedback.exists() else []
    history = [dict(role="system", content=RULES),
               dict(role="user", content=task.issue+"\nFiles: "+", ".join(task.paths))]
    notices = {e["step"]:e for e in events if e["event"]=="budget.notice"}
    raw = None
    count = 0
    for e in events:
        if e["event"] == "model.request":
            step = e["step"]
            note = reminder(e["remaining_before"],e["has_candidate"]) if arm == "treatment" else None
            if notices.get(step, {}).get("content") != note:
                raise ValueError(f"notice mismatch at {parent}:{step}")
            if note:
                history[-1] = dict(role="user", content=history[-1]["content"]+"\n\n"+note)
            if count == len(wire):  # a failure before constructing the HTTP body
                if any(x["event"]=="model.response" and x["step"]==step for x in events):
                    raise ValueError("response has no request audit")
                break
            row = wire[count]
            # Pin the phase-three payload contract independently of the transport method.
            expected = dict(model="deepseek-flash", messages=history, temperature=0,
                            thinking={"type":"disabled"}, max_tokens=2048, response_format={"type":"json_object"})
            if row["step"]!=step or row["body"]!=expected or row["body_sha256"]!=digest(json.dumps(expected).encode()):
                raise ValueError(f"wire payload mismatch at {parent}:{step}")
            count += 1
        elif e["event"] == "model.response":
            raw = e["action"]
            history.append(dict(role="assistant", content=raw))
        elif e["event"] == "tool.result":
            obs = e["observation"]
            if isinstance(obs,dict) and "tool_error" in obs:
                obs = render(raw,obs["tool_error"])
            history.append(dict(role="user",content=json.dumps(obs)))
    if count != len(wire) or len(feedback_rows) < count:
        raise ValueError("extra or missing request records")
    return count


def report(root):
    output = {}
    for arm in ("control","treatment"):
        rows = []
        for _, path in manifests():
            parent = root/arm/path.stem
            results = list(parent.glob("*/result.json"))
            if not results:
                rows.append(dict(task=path.stem,state="missing"))
                continue
            f, = results
            events = load_events(f.with_name("trace.jsonl"))
            with_notices = read(root/"design.json").get("factor","budget_notice")=="budget_notice"
            audited = audit_requests(parent, Task(path), arm if with_notices else "control", events)
            if not f.with_name("unsubmitted.diff").exists():
                partial_diff(f,path,events)
            row = metrics(events,read(f))
            end = events[-1]
            submit = next((e for e in events if e["event"]=="agent.end"), {})
            notices = [e for e in events if e["event"]=="budget.notice"]
            actions = []
            for e in events:
                if notices and e["event"]=="model.response" and e["step"]>=notices[0]["step"]:
                    try:
                        a = json.loads(e["action"])
                    except ValueError:
                        a = None
                    actions.append(a.get("tool") if isinstance(a,dict) else "invalid")
            first, step = end["first_edit"], submit.get("step")
            rows.append(dict(row, task=path.stem, first_edit=first, submit=step,
                             edit_to_submit=step-first if first and step else None,
                             candidate=end["has_candidate"], verifier=end["verifier_entered"],
                             verification=end["verification"], notices=notices, after_notice=actions, audited=audited))
        output[arm] = rows
    write(root/"metrics.json",output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("run","report"))
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    (experiment if args.mode=="run" else report)(args.output.resolve())
