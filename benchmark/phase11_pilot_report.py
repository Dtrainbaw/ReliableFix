"""Offline evaluation of the six preregistered pilot traces. No model calls."""
import json
from collections import defaultdict

from benchmark.__main__ import ROOT, matches, read, write
from benchmark.audit_integrated import audit
from benchmark.feedback import render
from benchmark.feedback_trial import load_events, metrics
from benchmark.location_eval import score, spans
from benchmark.replay_budget import Coverage
from reliablefix.core import Task, Workspace, digest
from reliablefix.model import ChatModel, RULES
from reliablefix.symbols import SymbolWorkspace

OUT = ROOT / "runs/phase11-pilot"


def inspect(row, arm, plan):
    task_path = ROOT / "tasks/holdout" / (row["task"] + ".json")
    task = Task(task_path)
    parent = OUT / row["task"] / arm
    result_path, = parent.glob("*/result.json")
    folder = result_path.parent
    audit(folder)
    events = load_events(folder / "trace.jsonl")
    result = read(result_path)
    metric = metrics(events, result)
    ws = (SymbolWorkspace if arm == "ast" else Workspace)(task.snapshot())
    labels = defaultdict(list)
    for path, symbol, *_ in row["targets"]:
        labels[path].append(symbol)
    provider = load_events(parent / "provider.jsonl")
    replies = [e for e in events if e["event"] == "model.response"]
    sent = [e for e in events if e["event"] == "transport.request"]
    assert len(sent) == len(replies) == len(provider)
    assert [p["usage"] for p in provider] == [e["usage"] for e in replies]
    assert next(e["config"] for e in events if e["event"]=="config.loaded") == plan["configs"][arm]
    assert digest(json.dumps(sent[0]["body"]["messages"]).encode()) == row["initial_messages_sha"]
    history = [dict(role="system",content=RULES),dict(role="user",content=task.issue+"\nFiles: "+", ".join(task.paths))]
    model = ChatModel()
    reads, searches, edits, submit = [], [], [], None
    cov = Coverage()
    observations = {e["step"]:e for e in events if e["event"]=="tool.result"}
    for request, reply in zip(sent,replies,strict=True):
        step = reply["step"]
        assert json.loads(model.request_body(history)) == request["body"]
        raw = reply["action"]
        history.append(dict(role="assistant",content=raw))
        if step not in observations:
            assert json.loads(raw) == {"tool":"submit"}
            submit = step
            continue
        e = observations[step]
        obs = e["observation"]
        if e["rejection"]:
            payload = render(raw, e["rejection"])
        else:
            payload = obs
            a = json.loads(raw)
            assert ws.act(a) == obs
            path = a.get("path")
            if a["tool"]=="search":
                ranges = {p:spans(ws.files[p],names) for p,names in labels.items()}
                lexical = ws.last_search["lexical"] if arm == "ast" else obs
                searches.append(dict(step=step,query=a["query"],returned=len(obs),
                                     added=[h for h in obs if h not in lexical],
                                     dropped=[h for h in lexical if h not in obs],
                                     changed_order=obs!=lexical,
                                     at5=score(obs,labels,ranges,5),at25=score(obs,labels,ranges,25)))
            elif a["tool"]=="read":
                start = a.get("line",1)
                view = cov.record(path,digest(ws.files[path].encode()),ws.files[path],start,obs)
                visible = {i for i,line in enumerate(obs.split("\n"),start) if line.strip()}
                targets = [name for name,lo,hi in spans(ws.files[path],labels.get(path,[]))
                           if any(lo<=i<=hi for i in visible)]
                reads.append(dict(step=step,path=path,targets=targets,**view))
            elif e["changed"]:
                edits.append(step)
        history.append(dict(role="user",content=json.dumps(payload)))
    end = events[-1]
    assert bool(ws.freeze()) == end["has_candidate"]
    ledger = next(e["ledger"] for e in events if e["event"]=="budget.final")
    usage = [p["usage"] for p in provider]
    input_tokens = sum(u["prompt_tokens"] for u in usage)
    output_tokens = sum(u["completion_tokens"] for u in usage)
    assert (input_tokens,output_tokens) == (ledger["input_tokens"],ledger["output_tokens"])
    patch = ws.diff().encode()
    patch_file = folder/("candidate.diff" if submit else "unsubmitted.diff")
    if not submit and not patch_file.exists():
        with patch_file.open("xb") as out:
            out.write(patch)
    assert patch_file.read_bytes() == patch
    cases = [e for e in events if e["event"]=="verification.case"]
    return dict(metric,task=row["task"],arm=arm,calls=len(sent),input=input_tokens,output=output_tokens,
                trace=(folder/"trace.jsonl").relative_to(ROOT).as_posix(),submit=submit,
                nonempty=end["has_candidate"],verifier=end["verifier_entered"],edits=edits,
                unknown_tokens=ledger["unconfirmed"],cached=sum(u["prompt_cache_hit_tokens"] for u in usage),
                first_target=next((r["step"] for r in reads if r["targets"]),None),
                target_file_coverage=len({r["path"] for r in reads if r["targets"]})/len(labels),
                repeated_chars=sum(r["visible_chars"]-r["new_chars"] for r in reads),
                reads=reads,searches=searches,failed_cases=[e["id"] for e in cases if not matches(e)],
                cases=len(cases))


def main():
    if not __debug__:
        raise RuntimeError("replay requires enabled assertions")
    plan = read(ROOT/"runs/phase10-design.json")
    rows = [inspect(task,arm,plan) for task in plan["tasks"] if task["task"] in plan["pilot_tasks"]
            for arm in task["order"]]
    calls = sum(r["calls"] for r in rows)
    assert calls == read(OUT/"batch.json")["calls"] <= 60
    assert sum(r["input"]+r["output"]+r["unknown_tokens"] for r in rows) <= 600000
    write(OUT/"metrics.json", rows)
    for r in rows:
        print(r["task"], r["arm"], r["state"], r["calls"], r["input"], r["output"], r["seconds"],
              r["first_target"], r["edits"], r["submit"], r["failed_cases"])


if __name__ == "__main__":
    main()
