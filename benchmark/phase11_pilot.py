"""Execute the approved three-pair trial once. Task, model input and verifier stay frozen."""
import http.client
import json
import os
import re
import sys
from decimal import Decimal
from pathlib import Path

from benchmark.__main__ import ROOT, read, write
from benchmark.final_plan import design
from reliablefix.__main__ import run
from reliablefix.config import Config
from reliablefix.model import ChatModel
from reliablefix.sandbox import Docker

OUT = ROOT/"runs/phase11-pilot"
HOST = "api.deepseek.com"


def token():
    if key := os.environ.pop("DEEPSEEK_API_KEY", None):
        return key
    settings = ROOT/"experiments/text-retainer-01/dsh-home/.env"
    for line in settings.read_text(encoding="utf-8-sig").splitlines():
        if m := re.fullmatch(r"\s*(?:export\s+)?DEEPSEEK_API_KEY\s*=\s*(.+?)\s*",line):
            return m[1].strip("'\u0022")
    raise RuntimeError("credential unavailable")


def check_balance(key):
    conn = http.client.HTTPSConnection(HOST, timeout=20)
    try:
        conn.request("GET","/user/balance",headers={"Authorization":"Bearer "+key})
        response = conn.getresponse()
        if response.status!=200:
            raise RuntimeError(f"balance HTTP {response.status}")
        account = json.load(response)
        if account["is_available"]:
            for row in account["balance_infos"]:
                balance = Decimal(row["total_balance"])
                if row["currency"] in ("USD","CNY") and balance > 0:
                    return row["currency"], balance
        raise RuntimeError("account unavailable or unsupported balance")
    finally:
        conn.close()


class PilotModel(ChatModel):
    def __init__(self,key,folder,shared,billing):
        super().__init__()
        self.key,self.folder,self.shared = key,folder,shared
        self.billing = billing

    def action(self, history, *, timeout, on_body):
        if self.shared["calls"]>=60 or self.shared["stop"]:
            raise RuntimeError("batch stopped")
        data=self.request_body(history)
        prompt_bound = len(json.dumps(history).encode()) + 128 + 32*len(history)
        input_rate, output_rate = self.billing["rates"]
        reservation = (input_rate*prompt_bound + output_rate*2048) / 1000000
        if reservation > self.billing["remaining"]:
            self.shared["stop"] = "next request exceeds available billing allowance"
            raise RuntimeError(self.shared["stop"])
        on_body(data)
        conn=http.client.HTTPSConnection(HOST,timeout=min(60,timeout))
        self.shared["calls"]+=1
        try:
            conn.request("POST","/chat/completions",body=data,headers={
                "Authorization":"Bearer "+self.key,"Content-Type":"application/json"})
            res=conn.getresponse()
            if res.status!=200:
                self.shared["stop"]=f"HTTP {res.status}"
                raise RuntimeError(self.shared["stop"])
            body=json.load(res)
        finally:
            conn.close()
        with (self.folder/"provider.jsonl").open("a",encoding="utf8") as f:
            f.write(json.dumps({k:body.get(k) for k in ("id","model","system_fingerprint","created","usage")})+"\n")
        version=body.get("model")
        if not isinstance(version,str) or not ("flash" in version.lower()) or version!=self.shared.setdefault("version",version):
            self.shared["stop"]="unexpected or changed provider model"
        usage=body.get("usage") or {}
        if not all(type(usage.get(k)) is int for k in ("prompt_tokens","completion_tokens")):
            self.shared["stop"]="unknown billing"
        else:
            self.billing["remaining"] -= (input_rate*usage["prompt_tokens"] +
                                           output_rate*usage["completion_tokens"]) / 1000000
        choice=body["choices"][0]
        self.finish_reason=choice.get("finish_reason")
        return choice["message"]["content"],usage


def main():
    if sys.argv[1:]!=["--execute-approved-pilot"]:
        raise SystemExit("explicit approved-pilot flag required")
    plan=design()
    if plan!=read(ROOT/"runs/phase10-design.json"):
        raise ValueError("design mismatch")
    if OUT.exists():
        raise FileExistsError("a trial already exists")
    key=token()
    currency, balance = check_balance(key)
    rates = (Decimal("0.30"), Decimal("1.20")) if currency=="USD" else (Decimal(2),Decimal(8))
    billing = {"rates":rates, "remaining":min(balance,Decimal("0.30") if currency=="USD" else Decimal(2))}
    box=Docker()
    probe=box.probe()
    OUT.mkdir()
    write(OUT/"admission.json",dict(probe=probe,account_available=True,currency=currency,
                                    billing_guard="per request, peak cache miss",calls=60,
                                    tokens=600000,max_estimated_usd="0.290592"))
    shared={"calls":0,"stop":None}
    for row in plan["tasks"]:
        if row["task"] not in plan["pilot_tasks"]:
            continue
        for arm in row["order"]:
            parent=OUT/row["task"]/arm
            parent.mkdir(parents=True)
            cfg=Config(**plan["configs"][arm])
            model=PilotModel(key,parent,shared,billing)
            if model.model!=plan["model"]:
                raise ValueError("model mismatch")
            result=run(ROOT/"tasks/holdout"/(row["task"]+".json"),model,cfg.steps,parent,Docker(),config=cfg)
            write(OUT/"batch.json",shared)
            print(row["task"],arm,result["state"],shared["calls"],flush=True)
            if shared["stop"] or result["state"] not in ("budget_exhausted","verification_failed","succeeded"):
                raise RuntimeError("batch halted; inspect archived run")

if __name__=="__main__":
    main()
