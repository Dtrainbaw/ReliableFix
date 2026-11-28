"""Post-hoc evaluator. Labels and syntax parsing are never loaded by the model runner."""
import argparse
import ast
import json
from pathlib import Path

from benchmark.__main__ import ROOT, manifests, write
from benchmark.feedback_trial import load_events
from benchmark.replay_budget import Coverage
from reliablefix.core import Task, Workspace, digest
from reliablefix.retrieval import order_hits


# Qualified names enclosing the upstream zero-context diff hunks on the BUGGY revision.
LABELS = {
    "all-unique":{"more_itertools/more.py":["all_unique"]},
    "huge-range":{"more_itertools/more.py":["numeric_range.__eq__","numeric_range.__hash__"]},
    "lazy-slice":{"more_itertools/more.py":["peekable._get_slice"]},
    "zero-readline":{"boltons/ioutils.py":["SpooledStringIO.readline"]},
    "multi-self":{"boltons/dictutils.py":["OrderedMultiDict.update_extend"],
                  "boltons/urlutils.py":["OrderedMultiDict.update_extend"]},
    "barrel-slice":{"boltons/listutils.py":["BarrelList.iter_slice"]},
}


def spans(source, names):
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []
    result = []
    def visit(node, prefix):
        for child in ast.iter_child_nodes(node):
            scope = prefix
            if isinstance(child,(ast.ClassDef,ast.FunctionDef,ast.AsyncFunctionDef)):
                scope = (*prefix, child.name)
                name = ".".join(scope)
                if name in names:
                    result.append((name,child.lineno,child.end_lineno))
            visit(child,scope)
    visit(tree,())
    return result


def score(hits, labels, ranges, k):
    files, symbols, ranks = set(),set(),[]
    outside = 0
    for rank,hit in enumerate(hits,1):
        path, line, _ = hit.split(":",2)
        matches = {(path,name) for name,start,end in ranges.get(path,[]) if start<=int(line)<=end}
        if matches:
            ranks.append(rank)
        else:
            outside += 1
        if rank<=k:
            symbols.update(matches)
            if path in labels:
                files.add(path)
    return dict(file_recall=len(files)/len(labels),symbol_recall=len(symbols)/sum(map(len,labels.values())),
                first=ranks[0] if ranks else None,rr=1/ranks[0] if ranks else 0,
                unlabeled=outside,hits=len(hits),chars=sum(map(len,hits)))


def inspect(task, slug, files, trace, ranked=False):
    ws = Workspace(files)
    labels = LABELS[slug]
    ranges = {p:spans(files[p],names) for p,names in labels.items()}
    if any({x[0] for x in ranges[p]} != set(labels[p]) for p in labels):
        raise ValueError("baseline symbol label missing: "+slug)
    coverage = Coverage()
    seen_files, queries, reads = set(), [], []
    first_target = None
    events = load_events(trace)
    orders = {e["step"]:e for e in events if e["event"]=="search.order"}
    for e in events:
        if e["event"]=="model.response":
            raw = e["action"]
        if e["event"]!="tool.result" or isinstance(e["observation"],dict):
            continue
        a = json.loads(raw)
        obs = e["observation"]
        result = ws.act(a)
        if a["tool"]=="search":
            ranking = order_hits(task.issue,result,True)
            reranked = [result[r["index"]] for r in ranking]
            if e["step"] in orders:
                audit = orders[e["step"]]
                if audit["candidates"]!=result or audit["ranking"]!=order_hits(task.issue,result,ranked):
                    raise ValueError("search audit mismatch")
            elif ranked:
                raise ValueError("missing ranking audit")
            query = dict(step=e["step"],query=a["query"],candidates=result,permutation=ranking)
            for group,hits in (("control",result),("treatment",reranked)):
                query[group] = {str(k):score(hits,labels,ranges,k) for k in (1,5,25)}
            queries.append(query)
            result = reranked if ranked else result
        elif a["tool"]=="read":
            path = a["path"]
            view = coverage.record(path,digest(ws.files[path].encode()),ws.files[path],a.get("line",1),obs)
            matched = [name for name,lo,hi in ranges.get(path,[]) if view["first"] and
                       lo<=view["last"] and hi>=view["first"]]
            if matched:
                seen_files.add(path)
                if first_target is None:
                    first_target=e["step"]
            reads.append(dict(step=e["step"],path=path,matched=matched,**view))
        elif a["tool"]=="replace" and a["path"] in labels:
            ranges[a["path"]]=spans(ws.files[a["path"]],labels[a["path"]])
        if result != obs:
            raise ValueError(f"replay mismatch: {trace} step {e['step']}")
    return dict(task=slug,trace=trace.relative_to(ROOT).as_posix(),queries=queries,reads=reads,
                first_target=first_target,target_file_coverage=len(seen_files)/len(labels),
                repeated_chars=sum(r["visible_chars"]-r["new_chars"] for r in reads))


def evaluate(output, online=False):
    output.mkdir(parents=True,exist_ok=False)
    inputs = (("control","phase5-search/control"),("treatment","phase5-search/treatment")) if online else (
        ("phase3","phase3-feedback/enhanced"),("phase4","phase4-budget/control"))
    rows = []
    for _,path in manifests():
        task = Task(path)
        files = task.snapshot()
        for arm,dirname in inputs:
            trace, = (ROOT/"runs"/dirname/path.stem).glob("*/trace.jsonl")
            rows.append(dict(arm=arm,**inspect(task,path.stem,files,trace,ranked=arm=="treatment")))
    write(output/"locations.json",rows)
    write(output/"labels.json",LABELS)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("output",type=Path)
    parser.add_argument("--online",action="store_true")
    args=parser.parse_args()
    evaluate(args.output,args.online)
