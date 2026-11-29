"""Two transparent deterministic reviewer stand-ins. Input is a public request only."""
import json
import re


def added_lines(diff):
    path=None
    line=0
    removed=[]
    for text in diff.splitlines():
        if text.startswith("+++ b/"):
            path=text[6:]
        elif text.startswith("@@ "):
            line=int(re.search(r"\+(\d+)",text)[1])
            removed=[]
        elif text.startswith("-") and not text.startswith("--- "):
            removed.append(text[1:].strip())
        elif text.startswith("+"):
            yield path,line,text[1:],tuple(removed)
            line+=1
        elif text.startswith(" "):
            line+=1
            removed=[]


def response(request):
    role=request["role"]
    messages=request["messages"]
    public=json.loads(messages[1]["content"])
    for path,line,code,removed in added_lines(public["diff"]):
        if role=="correctness" and code.strip().startswith("raise NotImplementedError"):
            kind="logic"
            observation="The added statement raises NotImplementedError."
            risk="Execution reaching this statement cannot return the requested result."
            suggestion="Implement the required behavior on this path."
        elif role=="regression" and any(" if " in old and " else " in old and
                                        code.strip().rstrip(":")==old.split(" if ")[0] for old in removed):
            kind="compatibility"
            observation="The change keeps the first branch and removes a conditional fallback."
            risk="Inputs previously handled by the fallback now take the primary path."
            suggestion="Check the old fallback inputs and preserve their behavior."
        else:
            continue
        if len(messages)==2:
            return dict(action="read",path=path,start=line,end=line)
        evidence=json.loads(messages[-1]["content"])
        return dict(action="finish",findings=[dict(reviewer_id=role,candidate_hash=public["candidate_hash"],
                    finding_type=kind,severity="high",path=path,start=line,end=line,
                    quote=evidence["lines"][0],observation=observation,risk=risk,
                    suggestion=suggestion,direction="change")])
    return dict(action="finish",findings=[])
