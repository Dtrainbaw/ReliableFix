"""Build an evaluator-only preregistration. This command has no model dispatch."""
import argparse
from dataclasses import asdict
import json
from pathlib import Path

from benchmark.__main__ import ROOT, manifests, read
from benchmark.holdout import LOCK, inputs, signature
from benchmark.location_eval import LABELS, spans
from reliablefix.config import Config
from reliablefix.core import Task, digest
from reliablefix.model import RULES
from reliablefix.sandbox import IMAGE


def design():
    frozen = signature()
    if frozen != read(LOCK):
        raise ValueError("holdout lock mismatch")
    arms = {name:asdict(Config.load(ROOT/"configs"/f"final-{name}.json")) for name in ("control","ast")}
    if {key for key in arms["control"] if arms["control"][key]!=arms["ast"][key]} != {"retrieval"}:
        raise ValueError("expected only retrieval to differ")
    rows = []
    for split, entries in (("familiar",manifests()), ("heldout",inputs())):
        for i,(spec,path) in enumerate(entries):
            task = Task(path)
            files = task.snapshot()
            if split=="heldout":
                targets = [label.split(":",1) for label in spec["targets"]]
            else:
                targets = [(p,s) for p,names in LABELS[path.stem].items() for s in names]
            locations = []
            for p, symbol in targets:
                positions = spans(files[p], [symbol])
                if not positions:
                    raise ValueError(f"missing evaluator label: {path.stem}, {symbol}")
                locations.extend([p,*row] for row in positions)
            public = [dict(role="system",content=RULES),
                      dict(role="user",content=task.issue+"\nFiles: "+", ".join(task.paths))]
            rows.append(dict(split=split,task=path.stem,commit=task.commit,files=len(files),
                             manifest_sha=digest(json.dumps(read(path),sort_keys=True).encode()),
                             initial_messages_sha=digest(json.dumps(public).encode()),targets=locations,
                             order=["ast","control"] if (i+(split=="heldout"))%2 else ["control","ast"]))
    return dict(status="design_only",model="deepseek-flash",temperature=0,thinking="disabled",
                max_output_tokens=2048,image=IMAGE,configs=arms,tasks=rows,holdout_lock=frozen,
                full_max_calls=2*len(rows)*arms["control"]["steps"],
                pilot_tasks=["inherited-cache","version-index","rotate-keep"],pilot_max_calls=60)


if __name__=="__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output",type=Path)
    args = parser.parse_args()
    plan = design()
    with args.output.open("x",encoding="utf8") as stream:
        json.dump(plan,stream,indent=2)
