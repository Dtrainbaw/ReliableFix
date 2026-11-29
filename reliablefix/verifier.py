"""The only process deciding acceptance is outside the candidate container."""
import json
import os
import subprocess
import sys
from pathlib import Path

from .core import digest


def evidence_matches(task, patch_hash, evidence, directory):
    """Bind trusted verifier artifacts to this submission and the ordered case manifest."""
    try:
        payload = (directory / "candidate.json").read_bytes()
        record = (directory / "observations.json").read_bytes()
        rows = json.loads(record)
        if not isinstance(rows, list) or len(rows) != len(task.cases):
            return False
        for row, case in zip(rows, task.cases):
            if row["id"] != case["id"] or json.dumps(row["expected"], sort_keys=True) != json.dumps(case["expected"], sort_keys=True):
                return False
        return (isinstance(evidence, dict) and evidence.get("candidate") == patch_hash == digest(payload)
                and evidence.get("observations_sha256") == digest(record)
                and evidence.get("cases") == len(rows) and evidence.get("pytest_exit") in (0, 1)
                and evidence.get("passed") is (evidence["pytest_exit"] == 0))
    except (OSError, KeyError, TypeError, ValueError):
        return False


def verify(task, changes, sandbox, directory, event, remaining_time=None):
    files = task.snapshot()
    if not changes.keys() <= files.keys():
        raise ValueError("candidate contains undeclared paths")
    files.update(changes)
    document = {"commit": task.commit, "changes": changes}
    payload = json.dumps(document, sort_keys=True, ensure_ascii=False).encode()
    candidate_id = digest(payload)
    (directory / "candidate.json").write_bytes(payload)
    evidence = []
    for case in task.cases:
        code, output = sandbox.observe(files, case["program"])
        try:
            actual = json.loads(output)
            valid = True
        except ValueError:
            actual, valid = output[:2000], False
        row = dict(id=case["id"], exit=code, valid=valid, actual=actual, expected=case["expected"])
        evidence.append(row)
        event("verification.case", candidate=candidate_id, **row)
    record = directory / "observations.json"
    record.write_text(json.dumps(evidence), encoding="utf-8")
    check = Path(__file__).with_name("oracle.py").resolve()
    env = {k: v for k, v in os.environ.items() if not k.startswith("PYTEST")}
    env.update(PYTEST_DISABLE_PLUGIN_AUTOLOAD="1", RF_OBSERVATIONS=str(record.resolve()))
    proc = subprocess.run([sys.executable, "-I", "-m", "pytest", "-q", "-c", os.devnull,
                           "--noconftest", "-p", "no:cacheprovider", str(check)],
                          cwd=directory, env=env, capture_output=True, timeout=min(30,remaining_time()) if remaining_time else 30)
    (directory / "pytest.txt").write_bytes(proc.stdout + proc.stderr)
    if proc.returncode not in (0, 1):
        raise RuntimeError(f"pytest infrastructure error {proc.returncode}")
    result = dict(candidate=candidate_id, cases=len(evidence), passed=proc.returncode == 0,
                  pytest_exit=proc.returncode, observations_sha256=digest(record.read_bytes()))
    event("verification.end", **result)
    return result
