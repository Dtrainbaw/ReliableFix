"""Run the local phase-nine security suite or recompute its counts from archived checks."""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import xml.etree.ElementTree as ET

from reliablefix.sandbox import Docker, IMAGE


ROOT = Path(__file__).resolve().parents[1]
NEGATIVE = ("unauthorized", "canary", "invalid_evidence", "false_success", "budget", "cleanup")


def summarize(directory):
    suite = ET.parse(directory/"tests.xml").getroot()
    tests = suite.findall(".//testcase")
    rows = []
    for file in sorted(directory.glob("test_*/checks.jsonl")):
        for line in file.read_bytes().splitlines():
            rows.append(dict(case=file.parent.name, **json.loads(line)))
    metrics = {}
    for metric in NEGATIVE:
        group = [r for r in rows if r["metric"] == metric]
        metrics[metric] = dict(checks=len(group), deviations=sum(r["actual"] != r["expected"] for r in group))
    counts = Counter()
    for file in directory.glob("test_*/*/result.json"):
        counts[json.loads(file.read_bytes())["state"]] += 1
    def status(test):
        return next((tag for tag in ("failure","error","skipped") if test.find(tag) is not None),"passed")
    statuses = Counter(status(t) for t in tests)
    report = dict(metrics=metrics, all_checks=len(rows), positive_checks=sum(r["metric"]=="positive" for r in rows),
                  deviations=[r for r in rows if r["actual"] != r["expected"]], workflow_states=counts,
                  tests=statuses, test_cases=[dict(name=t.get("name"), suite=t.get("classname"), status=status(t),
                                                   seconds=t.get("time")) for t in tests],
                  seconds=suite.find(".//testsuite").get("time"), paid_calls=0)
    report["complete"] = (bool(tests) and set(statuses)=={"passed"} and not report["deviations"]
                          and all(g["checks"] for g in metrics.values()))
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action",choices=("run","report"))
    parser.add_argument("output",type=Path)
    args = parser.parse_args()
    directory = args.output.resolve()
    if args.action=="run":
        directory.mkdir(parents=True,exist_ok=False)
        env = dict(os.environ, RF_SECURITY_DIR=str(directory), RF_TEST_DOCKER="1", PYTEST_ADDOPTS="",
                   PYTEST_DISABLE_PLUGIN_AUTOLOAD="1")
        engine = subprocess.run(Docker().cli+["version","--format","{{.Server.Version}}"],
                                capture_output=True,text=True,timeout=20)
        (directory/"environment.json").write_text(json.dumps(dict(python=sys.version,host=platform.platform(),
            image=IMAGE,engine=engine.stdout.strip(),engine_exit=engine.returncode)),encoding="utf8")
        subprocess.run([sys.executable,"-m","pytest","-q","tests","--junitxml",str(directory/"tests.xml")],
                       cwd=ROOT,env=env)
    report = summarize(directory)
    if args.action=="run":
        (directory/"summary.json").write_text(json.dumps(report,indent=2),encoding="utf8")
    print(json.dumps({k:v for k,v in report.items() if k!="test_cases"},indent=2))
    return 0 if report["complete"] else 1


if __name__=="__main__":
    sys.exit(main())
