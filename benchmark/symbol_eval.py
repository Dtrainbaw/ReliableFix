"""Replay frozen searches. Labels are applied here, after both tools return."""
import argparse
import json
from pathlib import Path
from statistics import mean

from benchmark.__main__ import ROOT, manifests, read, write
from benchmark.feedback_trial import load_events
from benchmark.location_eval import LABELS, score, spans
from reliablefix.core import Task, Workspace, digest
from reliablefix.symbols import SymbolWorkspace


def targets(hits, ranges):
    found=set()
    for hit in hits:
        path,line,_=hit.split(":",2)
        found.update((path,name) for name,lo,hi in ranges.get(path,[]) if lo<=int(line)<=hi)
    return sorted(found)


def replay(record, files):
    task = record["task"]
    control, treatment = Workspace(files), SymbolWorkspace(files)
    ranges = {p:spans(files[p],names) for p,names in LABELS[task].items()}
    trace = ROOT/record["trace"]
    events = load_events(trace)
    historical = {q["step"]:q for q in record["queries"]}
    rows=[]
    for e in events:
        if e["event"]=="model.response":
            raw=e["action"]
        if e["event"]!="tool.result" or isinstance(e["observation"],dict):
            continue
        action=json.loads(raw)
        old,new=control.act(action),treatment.act(action)
        if action["tool"]!="search":
            if old!=new or old!=e["observation"]:
                raise ValueError("workspace replay mismatch")
            if action["tool"]=="replace" and action["path"] in ranges:
                path=action["path"]
                ranges[path]=spans(control.files[path],LABELS[task][path])
            continue
        frozen=historical[e["step"]]
        observed=([old[p["index"]] for p in frozen["permutation"]]
                  if record["arm"]=="treatment" else old)
        if old!=frozen["candidates"] or frozen["query"]!=action["query"] or observed!=e["observation"]:
            raise ValueError("frozen query or candidate mismatch")
        old_set,new_set=set(old),set(new)
        # Sensitivity check: also limit treatment to actual control count and characters.
        matched=[]
        chars_left=sum(map(len,old))
        for hit in new:
            if len(matched)==len(old):
                break
            if len(hit)<=chars_left:
                matched.append(hit)
                chars_left-=len(hit)
        variants=dict(control=old,ast=new,matched=matched,
                      shared_control=[h for h in old if h in new_set],
                      shared_ast=[h for h in new if h in old_set])
        scores={arm:{str(k):score(hits,LABELS[task],ranges,k) for k in (1,5,25)}
                for arm,hits in variants.items()}
        old_targets,new_targets=set(targets(old,ranges)),set(targets(new,ranges))
        rows.append(dict(step=e["step"],workspace=digest(json.dumps(control.files,sort_keys=True).encode()),
                         **treatment.last_search,scores=scores,matched=matched,
                         gained=sorted(new_targets-old_targets),lost=sorted(old_targets-new_targets),
                         new_hits=[h for h in new if h not in old_set],
                         dropped=[h for h in old if h not in new_set]))
    if len(rows)!=len(historical):
        raise ValueError("missing search events")
    return dict(task=task,arm=record["arm"],trace=record["trace"],trace_sha256=digest(trace.read_bytes()),rows=rows)


def summarize(runs):
    qs=[q for run in runs for q in run["rows"]]
    cross=[q for run in runs if len(LABELS[run["task"]])>1 for q in run["rows"]]
    result=dict(queries=len(qs),added_lines=sum(len(q["new_hits"]) for q in qs),
                dropped_lines=sum(len(q["dropped"]) for q in qs),
                gained_target_instances=sum(len(q["gained"]) for q in qs),
                lost_target_instances=sum(len(q["lost"]) for q in qs),
                rebuilt_files=sum(len(q["refreshed"]) for q in qs),
                build_ms=sum(q["build_ns"] for q in qs)/1e6)
    for arm in qs[0]["scores"]:
        result[arm]={}
        for k in ("1","5","25"):
            rows=[q["scores"][arm][k] for q in qs]
            result[arm][k]={key:mean(r[key] for r in rows) for key in ("file_recall","symbol_recall","rr")}
            result[arm][k].update(chars=sum(r["chars"] for r in rows),hits=sum(r["hits"] for r in rows),
                                  cross_file_recall=mean(q["scores"][arm][k]["file_recall"] for q in cross))
    return result


def evaluate(out):
    out.mkdir(parents=True,exist_ok=False)
    snapshots={p.stem:Task(p).snapshot() for _,p in manifests()}
    summary={}
    for name,source in (("primary","phase5-offline"),("additional","phase5-online")):
        frozen=ROOT/"runs"/source/"locations.json"
        runs=[replay(r,snapshots[r["task"]]) for r in read(frozen)]
        write(out/(name+".json"),runs)
        summary[name]=dict(source_sha256=digest(frozen.read_bytes()),**summarize(runs))
    write(out/"summary.json",summary)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("output",type=Path)
    evaluate(parser.parse_args().output)
