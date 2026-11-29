"""Recompute evaluation denominators from archived events and offline outputs, read-only."""
from collections import Counter
import json
from benchmark.__main__ import ROOT, read
from benchmark.feedback_trial import metrics, load_events
from benchmark.symbol_eval import summarize
from benchmark.context_eval import check_archive

def calculate():
    runs = ROOT/"runs"
    groups = {}
    for arm in ("basic","enhanced"):
        totals = Counter()
        for path in (runs/"phase3-feedback"/arm).glob("*/*/result.json"):
            result = read(path)
            row = metrics(load_events(path.with_name("trace.jsonl")),result)
            passed = result["state"]=="succeeded"
            totals.update(tasks=1,passed=int(passed),new_passed=int(passed and path.parents[1].name!="all-unique"),
                          errors=row["tool_errors"],tools=row["tools"],input=row["input"],output=row["output"])
        groups[arm]=totals
    records = read(runs/"phase6-final/primary.json")
    ast = summarize(records)
    chars = read(runs/"phase7-final/summary.json")["all"]["totals"]
    return dict(feedback=groups,queries=ast["queries"],cross_queries=sum(len(r["rows"]) for r in records if r["task"]=="multi-self"),
                recall={k:ast[k]["25"] for k in ("control","ast","matched")},
                checked_views=check_archive(runs/"phase7-final"),characters=[chars["control_chars"],chars["bounded_chars"]],
                security=read(runs/"phase10-security/summary.json")["tests"],
                tasks=len(read(runs/"phase10-design.json")["tasks"]),
                qualification=read(runs/"phase10-clean-qualification/results.json"))

if __name__=="__main__":
    print(json.dumps(calculate(),indent=2))
