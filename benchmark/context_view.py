"""Offline projection of public tool receipts. No verifier, filesystem or model capabilities."""
from dataclasses import dataclass
import json

from benchmark.budget_trial import reminder
from benchmark.feedback import diagnose, render
from benchmark.replay_budget import Coverage
from reliablefix.core import digest
from reliablefix.model import RULES


class ContextError(ValueError):
    """Abort view construction; never dispatch a partially checked view."""


@dataclass(frozen=True)
class ReadEvidence:
    step: int
    path: str
    version: str
    start: int
    widths: tuple  # [0, width) visible columns per line, including a partial last line
    repeated: int


@dataclass(frozen=True)
class Turn:
    step: int
    action: str
    tool: str
    raw_result: str
    feedback: str
    error: str | None
    read: ReadEvidence | None
    hits: tuple  # (path, version, original hit) in the authorized order


class ContextManager:
    def __init__(self, issue, paths):
        self.paths = tuple(paths)
        self.goal = issue+"\nFiles: "+", ".join(self.paths)
        self.turns = []
        self.coverage = Coverage()
        self.notices = {}

    def note_budget(self, step, remaining, candidate):
        note = reminder(remaining,candidate)
        if not note or step != len(self.turns)+1 or not self.turns:
            raise ContextError("invalid budget notice position")
        self.notices[step-1] = note

    def record(self, raw, observation, files):
        """Called after dispatch with its checked observation and post-action workspace."""
        step = len(self.turns)+1
        raw_result = json.dumps(observation)
        read, hits, error = None, [], None
        feedback = raw_result
        if isinstance(observation,dict) and "tool_error" in observation:
            tool = "rejected"
            error = diagnose(raw,observation["tool_error"])[1]
            feedback = json.dumps(render(raw,observation["tool_error"]))
        else:
            action = json.loads(raw)
            tool = action["tool"]
            if tool in ("read","replace") and action["path"] not in self.paths:
                raise ContextError("unauthorized receipt path")
            if tool == "read":
                path = action["path"]
                source = files[path]
                version = digest(source.encode())
                start = action.get("line",1)
                row = self.coverage.record(path,version,source,start,observation)
                widths = tuple(map(len,observation.split("\n")[:row["visible_lines"]]))
                read = ReadEvidence(step,path,version,start,widths,row["visible_chars"]-row["new_chars"])
            elif tool == "search" and isinstance(observation,list):
                versions = {}
                for hit in observation:
                    path, line, preview = hit.split(":",2)
                    if path not in self.paths or int(line)<1:
                        raise ContextError("unauthorized search location")
                    if " "+files[path].splitlines()[int(line)-1][:220] != preview:
                        raise ContextError("search preview differs from workspace")
                    if path not in versions:
                        versions[path] = digest(files[path].encode())
                    hits.append((path,versions[path],hit))
            elif tool != "replace" or observation != "edited":
                raise ContextError("unexpected successful tool receipt")
        self.turns.append(Turn(step,raw,tool,raw_result,feedback,error,read,tuple(hits)))

    def header(self):
        return [dict(role="system",content=RULES),dict(role="user",content=self.goal)]

    def history(self, *, wire=False):
        messages = self.header()
        for t in self.turns:
            content = t.feedback if wire else t.raw_result
            if wire and t.step in self.notices:
                content += "\n\n"+self.notices[t.step]
            messages.extend((dict(role="assistant",content=t.action),dict(role="user",content=content)))
        return messages

    def view(self, versions, *, compress_errors):
        """Only an explicitly selected experimental view. Both arms share version checks."""
        if set(versions)!=set(self.paths):
            raise ContextError("incomplete or unauthorized workspace versions")
        latest = {t.error:t.step for t in self.turns if t.error}
        messages = self.history(wire=True)
        changes = []
        for t in self.turns:
            replacements = []
            if compress_errors and t.error and t.step!=latest[t.error] and len(t.action)>160:
                replacements.append((2*t.step, f"[Earlier rejected action omitted: {t.error}]", "repeat_error"))
            if t.read and versions[t.read.path]!=t.read.version:
                replacements.append((2*t.step+1,json.dumps(dict(historical_read=t.step,
                                     path=t.read.path,status="superseded")),"superseded_read"))
            if t.hits:
                current = [hit for path,version,hit in t.hits if versions[path]==version]
                if len(current)!=len(t.hits):
                    replacements.append((2*t.step+1,json.dumps(dict(current_hits=current,
                                         superseded_hits=len(t.hits)-len(current))),"superseded_search"))
            for index,content,reason in replacements:
                if index%2 and t.step in self.notices:
                    content += "\n\n"+self.notices[t.step]
                messages[index] = dict(role=messages[index]["role"],content=content)
                changes.append(dict(index=index,reason=reason,content=content))
        return messages,changes
