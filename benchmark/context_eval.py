"""Compare context views on archived API requests only. Does not instantiate a model."""
import argparse
from collections import Counter
from dataclasses import asdict
import json
from pathlib import Path
from time import perf_counter_ns

from benchmark.__main__ import ROOT, manifests, write
from benchmark.budget_trial import audit_requests
from benchmark.context_view import ContextManager
from benchmark.feedback_trial import load_events
from reliablefix.core import Task, Workspace, digest


def sha(messages):
    return digest(json.dumps(messages).encode())


def check(condition, message):
    if not condition:
        raise ValueError(message)


def inventory(manager, messages, versions, issue):
    parts = Counter(system_protocol=len(messages[0]["content"]),task=len(issue),
                    file_list=len(messages[1]["content"])-len(issue))
    counts = Counter()
    latest = {t.error:t.step for t in manager.turns if t.error}
    for t in manager.turns:
        parts["invalid_response" if t.error else t.tool+"_action"] += len(t.action)
        parts["error_feedback" if t.error else t.tool+"_result"] += len(t.feedback)
        if t.step in manager.notices:
            parts["budget_notice"] += 2+len(manager.notices[t.step])
        if t.error and t.step!=latest[t.error]:
            counts["older_same_error_chars"] += len(t.action)
        if t.read:
            counts["repeat_read_cols"] += t.read.repeated
            kind = "current" if versions[t.read.path]==t.read.version else "stale"
            counts[kind+"_read_cols"] += sum(t.read.widths)
        for path,version,hit in t.hits:
            if version!=versions[path]:
                counts["stale_search_hit_chars"] += len(hit)
    return parts, counts


def verify_view(manager, wire, view, changes, versions, compress):
    """Check roles, protected bytes, current code and replacement allowlist independently."""
    retained = Counter(current_read_columns=0,lost_current_columns=0,stale_read_columns=0,
                       stale_search_hit_chars=0)
    rebuilt = [dict(m) for m in wire]
    latest = {}
    for t in reversed(manager.turns):
        latest.setdefault(t.error,t.step)
    for change in changes:
        i = change["index"]
        check(2<=i<len(wire),"protected message index")
        rebuilt[i]["content"] = change["content"]
    check(rebuilt==view,"cannot reproduce view from request and deltas")
    for t in manager.turns:
        i = 2*t.step
        keep = not (compress and t.error and latest[t.error]>t.step and len(t.action)>160)
        expected = t.action if keep else f"[Earlier rejected action omitted: {t.error}]"
        check(view[i]["content"]==expected,"unexpected change to action")
        suffix = "\n\n"+manager.notices[t.step] if t.step in manager.notices else ""
        result = view[i+1]["content"]
        if t.read and versions[t.read.path]!=t.read.version:
            check(result==json.dumps(dict(historical_read=t.step,path=t.read.path,status="superseded"))+suffix,
                  "stale read in view")
        elif any(versions[p]!=v for p,v,_ in t.hits):
            kept=[hit for p,v,hit in t.hits if versions[p]==v]
            check(result==json.dumps(dict(current_hits=kept,superseded_hits=len(t.hits)-len(kept)))+suffix,
                  "stale search preview in view")
        else:
            check(result==wire[i+1]["content"],"lost current evidence or feedback")
        if t.read:
            visible = sum(t.read.widths)
            copied = result==wire[i+1]["content"]
            if versions[t.read.path]==t.read.version:
                retained["current_read_columns" if copied else "lost_current_columns"]+=visible
            elif copied:
                retained["stale_read_columns"]+=visible
        if any(versions[p]!=v for p,v,_ in t.hits):
            emitted = json.loads(result.removesuffix(suffix) if suffix else result)["current_hits"]
            retained["stale_search_hit_chars"]+=sum(len(h) for p,v,h in t.hits
                                                    if versions[p]!=v and h in emitted)
    return dict(retained)


def replay(path, task, base, phase, arm):
    parent = ROOT/"runs"/phase/arm/path.stem
    trace, = parent.glob("*/trace.jsonl")
    events = load_events(trace)
    wire_file = parent/"requests.jsonl"
    requests = load_events(wire_file)
    audited = audit_requests(parent,task,arm if phase=="phase4-budget" else "control",events)
    check(audited==len(requests),"incomplete wire")
    loaded=next(e for e in events if e["event"]=="task.loaded")
    check(loaded["manifest"]==digest(path.read_bytes()) and loaded["commit"]==task.commit,"wrong task")
    manager = ContextManager(task.issue,task.paths)
    ws = Workspace(base)
    versions = {p:digest(s.encode()) for p,s in base.items()}
    rows, order = [], {}
    for e in events:
        kind=e["event"]
        if kind=="budget.notice":
            manager.note_budget(e["step"],e["remaining"],e["has_candidate"])
        elif kind=="model.request":
            step=e["step"]
            check(step==len(rows)+1 and sha(manager.history())==e["messages_sha256"],"raw history mismatch")
            w=requests[step-1]
            wire=w["body"]["messages"]
            check(manager.history(wire=True)==wire,"public transcript differs from wire")
            parts,counts=inventory(manager,wire,versions,task.issue)
            orig=sum(len(m["content"]) for m in wire)
            check(sum(parts.values())==orig,"categories not exhaustive")
            row=dict(step=step,raw_history_sha=e["messages_sha256"],body_sha=w["body_sha256"],
                     raw_chars=sum(len(m["content"]) for m in manager.history()),
                     wire_chars=orig,categories=dict(parts),evidence=dict(counts))
            used_paths={t.read.path for t in manager.turns if t.read}
            used_paths.update(p for t in manager.turns for p,_,_ in t.hits)
            row["evidence_versions"]={p:versions[p] for p in sorted(used_paths)}
            for variant,compress in (("control",False),("bounded",True)):
                start=perf_counter_ns()
                view,changes=manager.view(versions,compress_errors=compress)
                elapsed=perf_counter_ns()-start
                retention=verify_view(manager,wire,view,changes,versions,compress)
                row[variant]=dict(chars=sum(len(m["content"]) for m in view),sha=sha(view),
                                  deltas=changes,build_ns=elapsed,retention=retention)
            rows.append(row)
        elif kind=="model.response":
            raw=e["action"]
            rows[-1]["usage"]=e["usage"]
        elif kind=="search.order":
            order[e["step"]]=e
        elif kind=="tool.result":
            obs=e["observation"]
            if not isinstance(obs,dict):
                action=json.loads(raw)
                expected=ws.act(action)
                if e["step"] in order:
                    audit=order[e["step"]]
                    idx=[r["index"] for r in audit["ranking"]]
                    check(audit["candidates"]==expected and sorted(idx)==list(range(len(expected))),"bad search")
                    expected=[expected[i] for i in idx]
                check(expected==obs,"source snapshot mismatch")
                if action["tool"]=="replace":
                    p=action["path"]
                    versions[p]=digest(ws.files[p].encode())
            manager.record(raw,obs,ws.files)
    check(len(rows)==len(requests),"missing request")
    return dict(phase=phase,arm=arm,task=path.stem,state=events[-1]["state"],
                trace=trace.relative_to(ROOT).as_posix(),trace_sha=digest(trace.read_bytes()),
                wire_sha=digest(wire_file.read_bytes()),requests=rows,
                reads=[asdict(t.read) for t in manager.turns if t.read])


def summarize(runs):
    total,parts,evidence=Counter(),Counter(),Counter()
    retention={"control":Counter(), "bounded":Counter()}
    for run in runs:
        for r in run["requests"]:
            parts.update(r["categories"])
            evidence.update(r["evidence"])
            for key in ("raw_chars","wire_chars"):
                total[key]+=r[key]
            total["requests"]+=1
            for arm in ("control","bounded"):
                total[arm+"_chars"]+=r[arm]["chars"]
                total[arm+"_build_ns"]+=r[arm]["build_ns"]
                retention[arm].update(r[arm]["retention"])
            total["changed_requests"]+=r["bounded"]["chars"]!=r["control"]["chars"]
            total["error_replacements"]+=sum(c["reason"]=="repeat_error" for c in r["bounded"]["deltas"])
            for k in ("prompt_tokens","completion_tokens"):
                total[k]+=r["usage"][k]
    return dict(totals=dict(total),categories=dict(parts),evidence=dict(evidence),
                counterfactual_prompt_tokens=None,unit="Unicode message-content characters",
                retention={arm:dict(counts) for arm,counts in retention.items()})


def check_archive(out):
    """Reconstruct saved views from archived wire bytes; never call the policy builder."""
    runs=json.loads((out/"views.json").read_bytes())
    n=0
    for run in runs:
        trace=ROOT/run["trace"]
        source=trace.parents[1]/"requests.jsonl"
        check(digest(trace.read_bytes())==run["trace_sha"] and digest(source.read_bytes())==run["wire_sha"],
              "original input hash mismatch")
        wire=load_events(source)
        events=load_events(trace)
        raw_hashes={e["step"]:e["messages_sha256"] for e in events if e["event"]=="model.request"}
        observed={e["step"]:e["usage"] for e in events if e["event"]=="model.response"}
        check(len(wire)==len(run["requests"])==len(observed),"missing archived steps")
        for w,r in zip(wire,run["requests"],strict=True):
            check(w["step"]==r["step"] and sha(w["body"])==r["body_sha"]==w["body_sha256"],
                  "original request mismatch")
            check(raw_hashes[r["step"]]==r["raw_history_sha"] and observed[r["step"]]==r["usage"],
                  "raw history or usage mismatch")
            for variant in ("control","bounded"):
                saved=r[variant]
                view=[dict(m) for m in w["body"]["messages"]]
                for delta in saved["deltas"]:
                    i=delta["index"]
                    check(2<=i<len(view),"protected message in delta")
                    view[i]["content"]=delta["content"]
                check(sha(view)==saved["sha"] and sum(len(m["content"]) for m in view)==saved["chars"],
                      "archive delta or checksum mismatch")
            n+=1
    check(summarize(runs)==json.loads((out/"summary.json").read_bytes())["all"],"totals mismatch")
    return n


def evaluate(out):
    out.mkdir(parents=True,exist_ok=False)
    runs=[]
    for _,path in manifests():
        task=Task(path)
        base=task.snapshot()
        for phase in ("phase4-budget","phase5-search"):
            for arm in ("control","treatment"):
                runs.append(replay(path,task,base,phase,arm))
    write(out/"views.json",runs)
    write(out/"summary.json",dict(all=summarize(runs),by_phase={
        phase:summarize([r for r in runs if r["phase"]==phase])
        for phase in ("phase4-budget","phase5-search")}))


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("output",type=Path)
    parser.add_argument("--check",action="store_true")
    args=parser.parse_args()
    if args.check:
        print(f"{check_archive(args.output)} request pairs verified")
    else:
        evaluate(args.output)
