"""Offline review endpoint: python -m benchmark.review_trial TASK CANDIDATE OUTPUT."""
import argparse
import json
from pathlib import Path

from benchmark.review_fixture import response
from reliablefix.core import Task
from reliablefix.review import CandidateSnapshot, Review


STRATEGIES={"none":(),"correctness":("correctness",),"regression":("regression",),
            "dual":("correctness","regression")}


def load_changes(task,path):
    payload=json.loads(path.read_bytes())
    if set(payload)!={"commit","changes"} or payload["commit"]!=task.commit:
        raise ValueError("candidate belongs to a different base")
    changes=payload["changes"]
    if not isinstance(changes,dict) or not all(isinstance(v,str) for v in changes.values()):
        raise ValueError("invalid candidate")
    return changes


def run(snapshot,strategy):
    review=Review(snapshot,STRATEGIES[strategy])
    while request:=review.request():
        review.respond(request["ticket"],json.dumps(response(request)))
    return review.report()


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("task",type=Path)
    parser.add_argument("candidate",type=Path)
    parser.add_argument("output",type=Path)
    parser.add_argument("--strategy",choices=STRATEGIES,default="dual")
    args=parser.parse_args()
    task=Task(args.task)
    snapshot=CandidateSnapshot.freeze(task,task.snapshot(),load_changes(task,args.candidate))
    report=run(snapshot,args.strategy)
    with args.output.open("x",encoding="utf8") as f:
        json.dump(report,f,indent=2)
