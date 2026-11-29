"""Per-run state for the configured CLI. The workflow alone assigns terminal state."""
from dataclasses import asdict
import json
import time

from benchmark.context_view import ContextManager
from benchmark.feedback import render
from benchmark.replay_budget import Versions
from benchmark.review_fixture import response
from benchmark.stagnation import Allowance, Detector, Intervention
from benchmark.task_budget import TaskBudget
from .config import StopRun
from .core import digest
from .model import Actions, ChatModel
from .review import Review, encode


class Runtime:
    def __init__(self,cfg,started,event,directory,reviewer=response):
        self.cfg,self.event,self.directory,self.reviewer=cfg,event,directory,reviewer
        self.budget=TaskBudget(cfg.steps,cfg.tokens,started+cfg.seconds,cfg.interventions)
        self.detector=Detector() if cfg.detector=="observe" else None
        self.policy=Intervention() if cfg.intervene else None
        self.replacements={}
        self.notes={}
        self.ctx=self.versions=None
        event("config.loaded",config=asdict(cfg))

    def remaining(self):
        seconds=self.budget.deadline-time.monotonic()
        if seconds<=0:
            raise StopRun("deadline_exhausted","task deadline reached")
        return seconds

    def attach(self,task,ws):
        if self.cfg.observe or self.cfg.context!="off":
            self.ctx=ContextManager(task.issue,task.paths)
            self.versions=Versions(ws.files)
            self.event("workspace.initial",fingerprint=self.versions.history[-1],versions=self.versions.hashes)

    def observe(self,step,raw,obs,ws,action):
        try:
            if self.ctx:
                transition="unchanged"
                if obs=="edited":
                    path=action["path"]
                    transition=self.versions.edit(path,ws.files[path])
                self.ctx.record(raw,obs,ws.files)
                receipt=self.ctx.turns[-1].read
                self.event("workspace.observed",step=step,transition=transition,
                           fingerprint=self.versions.history[-1],read=asdict(receipt) if receipt else None)
            if self.cfg.feedback=="structured" and isinstance(obs,dict) and "tool_error" in obs:
                self.replacements[2*step+1]=json.dumps(render(raw,obs["tool_error"]))
            if self.detector:
                signal=self.detector.observe(step,raw,obs)
                self.event("detector.observed",step=step,signal=signal)
                if self.policy and signal and self.budget.interventions<self.cfg.interventions:
                    available=Allowance(min(self.budget.remaining_steps,self.cfg.repair_steps-step),
                                        self.budget.available_tokens,self.remaining())
                    note=self.policy.propose(signal,step,raw,obs,available)
                    if note:
                        self.budget.intervene(time.monotonic())
                        self.notes[2*step+1]=note["content"]
                        self.event("intervention.created",step=step,content=note["content"])
        except StopRun:
            raise
        except Exception as exc:
            raise StopRun("observer_error",type(exc).__name__) from exc

    def messages(self,step,history):
        sent=[dict(role=m["role"],content=self.replacements.get(i,m["content"]))
              for i,m in enumerate(history)]
        if self.cfg.context!="off":
            try:
                view,deltas=self.ctx.view(self.versions.hashes,compress_errors=True)
            except Exception as exc:
                raise StopRun("context_error",type(exc).__name__) from exc
            self.event("context.view",step=step,mode=self.cfg.context,messages=view,
                       sha=digest(encode(view).encode()),deltas=deltas)
            if self.cfg.context=="candidate":
                sent=view
        for i,note in self.notes.items():
            sent[i]=dict(role="user",content=sent[i]["content"]+"\n\n"+note)
        return sent

    def reserve(self,actor,step,prompt,output):
        self.remaining()
        try:
            seconds=self.budget.reserve(prompt,output,time.monotonic())
        except ValueError as exc:
            self.remaining()
            self.event("budget.denied",actor=actor,step=step,prompt=prompt,output=output)
            raise StopRun("budget_exhausted","step or token admission limit") from exc
        self.event("budget.reserved",actor=actor,step=step,prompt=prompt,output=output,
                   ledger=asdict(self.budget))
        return seconds

    def settle(self,actor,step,usage):
        charge=None
        if isinstance(usage,dict):
            counts=usage.get("prompt_tokens"),usage.get("completion_tokens")
            if all(type(v) is int and v>=0 for v in counts):
                charge=counts
        reserved=self.budget.reserved
        self.budget.settle(charge)
        self.event("budget.settled",actor=actor,step=step,usage=charge,ledger=asdict(self.budget))
        if charge and sum(charge)>reserved:
            raise StopRun("budget_overrun","reported usage exceeded reservation")

    def action(self,step,model,history):
        sent=self.messages(step,history)
        estimate=len(json.dumps(sent).encode())+128+32*len(sent)
        seconds=self.reserve("repair",step,estimate,2048)
        def audit(data):
            self.event("transport.request",step=step,actor="repair",body=json.loads(data),
                       body_sha256=digest(data))
        try:
            if isinstance(model,ChatModel):
                raw,usage=model.action(sent,timeout=seconds,on_body=audit)
            else:
                audit(json.dumps(dict(model=model.model,messages=sent)).encode())
                raw,usage=model.action(sent)
        except BaseException as exc:
            self.settle("repair",step,None)
            if isinstance(exc,KeyboardInterrupt):
                raise
            self.remaining()
            state = "model_timeout" if isinstance(exc, TimeoutError) else "model_error"
            raise StopRun(state,type(exc).__name__) from exc
        local_usage=dict(prompt_tokens=0,completion_tokens=0) if isinstance(model,Actions) else usage
        self.settle("repair",step,local_usage)
        if time.monotonic()>=self.budget.deadline:
            self.event("model.late",step=step,action=raw,usage=usage)
            raise StopRun("deadline_exhausted","late model response discarded")
        return raw,usage

    def review(self,snapshot):
        roles={"none":(),"dual":("correctness","regression")}.get(self.cfg.review,(self.cfg.review,))
        if not roles:
            return
        review=Review(snapshot,roles,calls=min(self.cfg.review_steps,self.budget.remaining_steps),
                      input_chars=self.cfg.review_input_chars,output_chars=self.cfg.review_output_chars,
                      seconds=self.cfg.review_seconds,session_seconds=self.cfg.review_seconds)
        review.deadline=min(review.deadline,self.budget.deadline)
        try:
            while req:=review.request():
                actor=req["role"]
                sid=f"{self.directory.name}/{actor}"
                step=self.budget.steps+1
                self.reserve(sid,step,0,0)  # Built-in reviewer is local and makes zero model calls.
                self.event("review.request",session=sid,step=step,candidate=snapshot.candidate_hash,
                           messages=req["messages"],sha=digest(encode(req["messages"]).encode()))
                try:
                    raw=json.dumps(self.reviewer(req))
                except KeyboardInterrupt:
                    review.cancel()
                    raise
                except Exception:
                    if review.clock()<req["deadline"]:
                        review.delivery_failed(req["ticket"])
                    continue
                finally:
                    self.settle(sid,step,dict(prompt_tokens=0,completion_tokens=0))
                if review.clock()<req["deadline"]:
                    try:
                        review.respond(req["ticket"],raw)
                    except ValueError:
                        if review.clock()<req["deadline"]:
                            raise
                self.remaining()
        finally:
            report=review.report()
            (self.directory/"review.json").write_text(json.dumps(report),encoding="utf8")
            self.event("review.end",candidate=report["candidate_hash"],patch=report["patch_hash"],
                       sessions=[(s["role"],s["status"]) for s in report["sessions"]])
