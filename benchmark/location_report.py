"""Summarize existing location evaluations without loading any credentials."""
import argparse
from pathlib import Path
from statistics import mean

from benchmark.__main__ import read, write


def summarize(folder, trial=None):
    locations = read(folder/"locations.json")
    if trial is None:
        labels = read(folder/"labels.json")
        queries = [q for run in locations for q in run["queries"]]
        result = dict(searches=len(queries),reordered=sum(
            any(p["index"]!=i for i,p in enumerate(q["permutation"])) for q in queries))
        for arm in ("control","treatment"):
            result[arm]={}
            for k in ("1","5","25"):
                rows=[q[arm][k] for q in queries]
                result[arm][k]={metric:mean(r[metric] for r in rows)
                                for metric in ("file_recall","symbol_recall","rr")}
                result[arm][k].update({metric:sum(r[metric] for r in rows)
                                       for metric in ("hits","chars","unlabeled")})
                cross=[q[arm][k]["file_recall"] for r in locations if len(labels[r["task"]])>1
                       for q in r["queries"]]
                result[arm][k]["cross_file_recall"]=mean(cross)
    else:
        metrics=read(trial/"metrics.json")
        result=[]
        for run in locations:
            arm,task=run["arm"],run["task"]
            row,=(r for r in metrics[arm] if r["task"]==task)
            changed=[q["step"] for q in run["queries"] if any(
                p["index"]!=i for i,p in enumerate(q["permutation"]))]
            result.append(dict(row,arm=arm,first_target=run["first_target"],reads=len(run["reads"]),
                               searches=len(run["queries"]),repeated_chars=run["repeated_chars"],
                               target_file_coverage=run["target_file_coverage"],
                               reordered_steps=changed if arm=="treatment" else []))
    write(folder/"summary.json",result)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("location_folder",type=Path)
    parser.add_argument("--trial",type=Path)
    args=parser.parse_args()
    summarize(args.location_folder,args.trial)
