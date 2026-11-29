"""Prepare fixed Git objects or independently qualify held-out tasks. No model backend."""
import argparse
import copy
import json
from pathlib import Path
import subprocess

from benchmark.__main__ import ROOT, matches, read, write
from reliablefix.core import Task, digest
from reliablefix.sandbox import Docker, IMAGE
from reliablefix.verifier import evidence_matches, verify

SUITE = ROOT / "benchmark/holdout.json"
LOCK = SUITE.with_suffix(".lock.json")


def checksum(path):
    return digest(json.dumps(read(path), sort_keys=True, ensure_ascii=True).encode())


def inputs():
    return [(spec, ROOT/"tasks/holdout"/(spec["task"]+".json")) for spec in read(SUITE)]


def signature():
    return {"suite":checksum(SUITE), "manifests":{p.name:checksum(p) for _,p in inputs()}}


def prepare():
    for spec, path in inputs():
        task = Task(path)
        if not task.repo.exists():
            task.repo.parent.mkdir(parents=True, exist_ok=True)
            subprocess.run(["git", "init", "--bare", str(task.repo)], check=True)
        git = ["git","-c",f"safe.directory={task.repo.as_posix()}","-C",str(task.repo)]
        for sha in (spec["base"],spec["fix"]):
            if subprocess.run(git+["cat-file","-e",sha+"^{commit}"],capture_output=True).returncode:
                subprocess.run(git+["fetch","--depth=1","--no-tags",spec["upstream"],sha],check=True)


def qualify(root):
    root.mkdir(parents=True,exist_ok=False)
    box = Docker()
    write(root/"environment.json",dict(image=IMAGE,probe=box.probe(),inputs=signature()))
    results = []
    for spec, path in inputs():
        task = Task(path)
        if task.commit != spec["base"] or task.name != spec["task"]:
            raise ValueError("manifest identity mismatch")
        base = task.snapshot()
        corrected = copy.copy(task)
        corrected.commit = spec["fix"]
        changes = {p:v for p,v in corrected.snapshot().items() if base[p]!=v}
        if not changes or not spec["red"]:
            raise ValueError("qualification requires a repair and an original failure")
        for arm, patch in (("red",{}),("green",changes)):
            directory = root/task.name/arm
            directory.mkdir(parents=True)
            verdict = verify(task,patch,box,directory,lambda *args,**kwargs: None)
            write(directory/"verdict.json",verdict)
            patch_hash = digest(json.dumps(dict(commit=task.commit,changes=patch),sort_keys=True,
                                           ensure_ascii=False).encode())
            if not evidence_matches(task,patch_hash,verdict,directory):
                raise ValueError("unbound verifier evidence")
            rows = read(directory/"observations.json")
            failed = [r["id"] for r in rows if not matches(r)]
            expected = spec["red"] if arm=="red" else []
            ok = set(failed)==set(expected) and verdict["passed"]==(arm=="green")
            results.append(dict(task=task.name,arm=arm,failed=failed,expected=expected,
                                cases=len(rows),qualified=ok,candidate=patch_hash))
            write(root/"results.json",results)
            print(task.name,arm,failed,ok,flush=True)
    if not all(row["qualified"] for row in results):
        raise ValueError("unexpected red/green results; see results.json")
    write(root/"qualified.json",signature())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command",choices=["prepare","qualify","check"])
    parser.add_argument("output",type=Path,nargs="?")
    args = parser.parse_args()
    if read(LOCK)!=signature():
        parser.error("held-out data differ from frozen inputs")
    if args.command=="prepare":
        prepare()
    elif args.command=="qualify":
        if not args.output:
            parser.error("qualification requires a fresh output path")
        qualify(args.output)
    else:
        print(json.dumps(signature(),indent=2))


if __name__=="__main__":
    main()
