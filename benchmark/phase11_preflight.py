"""Read frozen evidence and probe local Docker. No HTTP model dispatch."""
import copy
import json
import os
import subprocess
import sys

from benchmark.__main__ import ROOT, manifests, matches, read
from benchmark.audit_integrated import audit
from benchmark.final_plan import design
from benchmark.holdout import inputs
from reliablefix.core import Task, digest
from reliablefix.model import ChatModel, RULES
from reliablefix.sandbox import Docker, IMAGE
from reliablefix.verifier import evidence_matches


def check():
    plan = design()
    if plan != read(ROOT/"runs/phase10-design.json"):
        raise ValueError("frozen plan mismatch")
    model = ChatModel()
    if model.model != plan["model"]:
        raise ValueError("configured model differs from design")
    checked = []
    for spec, path in manifests()+inputs():
        t = Task(path)
        row = next(r for r in plan["tasks"] if r["task"] == path.stem)
        public = [dict(role="system",content=RULES),dict(role="user",content=t.issue+"\nFiles: "+", ".join(t.paths))]
        body = json.loads(model.request_body(public))
        if digest(json.dumps(body["messages"]).encode()) != row["initial_messages_sha"] or body["temperature"] != 0 or body["max_tokens"] != 2048 or body["thinking"] != {"type":"disabled"}:
            raise ValueError("initial request mismatch")
        base = t.snapshot()
        fixed = copy.copy(t)
        fixed.commit = spec["fix"]
        patch = {p:s for p,s in fixed.snapshot().items() if base[p]!=s}
        if not patch:
            raise ValueError("empty reference")
        folder = "phase2-baseline" if row["split"]=="familiar" else "phase10-clean-qualification"
        for arm, changes in (("red",{}),("green",patch)):
            directory = ROOT/"runs"/folder/path.stem/arm
            sha = digest(json.dumps(dict(commit=t.commit, changes=changes),sort_keys=True,ensure_ascii=False).encode())
            verdict = read(directory/"verdict.json")
            failures = [r["id"] for r in read(directory/"observations.json") if not matches(r)]
            if not evidence_matches(t,sha,verdict,directory) or verdict["passed"]!=(arm=="green") or set(failures)!=set(spec["red"] if arm=="red" else []):
                raise ValueError(f"invalid archived acceptance: {path.stem}/{arm}")
            checked.append([path.stem,arm,failures])
    traces = [audit(p.parent) for p in (ROOT/"runs/phase10-security").rglob("result.json")]
    docker = Docker()
    return dict(qualified=checked,request_headers_checked=0,initial_bodies=12,audited_traces=len(traces),
                credential_in_process=bool(os.getenv("DEEPSEEK_API_KEY")),model=model.model,
                dependencies=subprocess.check_output([sys.executable,"-m","pip","check"],text=True).strip(),
                image=json.loads(subprocess.check_output(docker.cli+["image","inspect",IMAGE,"--format","{{json .RepoDigests}}"])),
                probe=docker.probe(),paid_calls=0)


if __name__=="__main__":
    print(json.dumps(check(),indent=2))
