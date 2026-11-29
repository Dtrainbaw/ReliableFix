"""Offline fixtures and grading. Only the evaluator can see labels and oracle records."""
import argparse
from pathlib import Path
import json

from benchmark.__main__ import ROOT, matches, read, write
from benchmark.feedback_trial import load_events
from benchmark.review_trial import STRATEGIES, load_changes, run
from reliablefix.core import Task, Workspace, digest
from reliablefix.review import CandidateSnapshot
from reliablefix.sandbox import Docker, IMAGE
from reliablefix.verifier import verify


MORE="more_itertools/more.py"
CASES=(
    ("known","all-unique","phase2-baseline/all-unique/green",None),
    ("model","zero-readline","phase5-search/treatment/zero-readline/bb9379be79ad4056b39160bd10059e27",None),
    ("regression","all-unique","a9b8e290540a4a05a67e4117b6e9f33c",(MORE,4282,"compatibility")),
    ("unsubmitted","multi-self","phase4-budget/treatment/multi-self/e22c32a790f34f1f954467ed19824980",None),
    ("stub","all-unique",None,(MORE,4260,"logic")),
    ("constant","all-unique",None,(MORE,4260,"logic")),
)


def unsubmitted(ws,folder):
    for e in load_events(folder/"trace.jsonl"):
        if e["event"]=="model.response":
            raw=e["action"]
        if e["event"]=="tool.result" and e["observation"]=="edited":
            ws.act(json.loads(raw))
    if ws.diff().encode()!=(folder/"unsubmitted.diff").read_bytes():
        raise ValueError("unsubmitted patch disagrees with archive")
    return ws.freeze()


def evaluate(out):
    out.mkdir(parents=True,exist_ok=False)
    box=Docker()
    write(out/"probe.json",box.probe())
    files=("reliablefix/review.py","benchmark/review_trial.py","benchmark/review_fixture.py",
           "benchmark/review_eval.py","reliablefix/core.py","reliablefix/verifier.py","reliablefix/sandbox.py")
    write(out/"design.json",dict(image=IMAGE,code_sha256={p:digest((ROOT/p).read_bytes()) for p in files},
          roles=STRATEGIES,transport="local deterministic",actual_model_calls=0,
          scoring="One labeled root issue per failing candidate; match type, path and inclusive line."))
    rows=[]
    for key,slug,origin,label in CASES:
        dest=out/key
        dest.mkdir()
        task=Task(ROOT/"tasks"/(slug+".json"))
        base=task.snapshot()
        folder=ROOT/"runs"/origin if origin else None
        if key=="unsubmitted":
            changes=unsubmitted(Workspace(base),folder)
        elif folder:
            changes=load_changes(task,folder/"candidate.json")
        else:
            ws=Workspace(base)
            header="def all_unique(iterable, key=None):"
            stmt="raise NotImplementedError" if key=="stub" else "return True"
            ws.act(dict(tool="replace",path=MORE,old=header,new=header+"\n    "+stmt))
            changes=ws.freeze()
        snap=CandidateSnapshot.freeze(task,base,changes)
        if not folder or key=="unsubmitted":
            verdict=verify(task,changes,box,dest,lambda *a,**kw:None)
            write(dest/"verdict.json",verdict)
            observations=dest/"observations.json"
        else:
            verdict=(read(folder/"verdict.json") if key=="known" else read(folder/"result.json")["verification"])
            observations=folder/"observations.json"
        if (verdict["candidate"]!=snap.patch_hash or verdict["observations_sha256"]!=digest(observations.read_bytes())
                or verdict["passed"]!=(label is None)):
            raise ValueError("label/verifier evidence mismatch: "+key)
        failed=[o["id"] for o in read(observations) if not matches(o)]
        write(dest/"snapshot.json",snap.public())
        reports={arm:run(snap,arm) for arm in STRATEGIES}
        write(dest/"reviews.json",reports)
        for arm,report in reports.items():
            items=report["decisions"]
            valid=[d for d in items if d["status"]=="valid"]
            def hits(f):
                return label and f["path"]==label[0] and f["start"]<=label[1]<=f["end"] and f["finding_type"]==label[2]
            found=sum(bool(hits(d["finding"])) for d in valid)
            sessions=report["sessions"]
            rows.append(dict(case=key,task=slug,origin=origin,strategy=arm,patch_hash=snap.patch_hash,
                       candidate_hash=snap.candidate_hash,label=label,failed_cases=failed,passed=verdict["passed"],
                       detected=bool(found),clean_alert=label is None and bool(valid),
                       unmatched=len(valid)-found,findings=len(items),evidence_valid=sum(d["status"] in
                       ("valid","duplicate") for d in items),duplicates=sum(d["status"]=="duplicate" for d in items),
                       statuses=[s["status"] for s in sessions],calls=sum(s["calls"] for s in sessions),
                       input_chars=sum(s["input_chars"] for s in sessions),output_chars=sum(s["output_chars"] for s in sessions)))
    totals={}
    for arm in STRATEGIES:
        subset=[r for r in rows if r["strategy"]==arm]
        totals[arm]={k:sum(r[k] for r in subset) for k in ("detected","clean_alert","unmatched","findings",
                     "evidence_valid","duplicates","calls","input_chars","output_chars")}
        totals[arm].update(issues=sum(r["label"] is not None for r in subset),clean=sum(r["passed"] for r in subset))
    write(out/"metrics.json",dict(reviewer="deterministic fixtures",actual_model_calls=0,
          per_candidate_limits=dict(calls=4,input_chars=64000,output_chars=16000,seconds=30,concurrency=1),
          totals=totals,rows=rows))


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("output",type=Path)
    evaluate(parser.parse_args().output)
