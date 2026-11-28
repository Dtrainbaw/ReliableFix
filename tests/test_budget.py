import json
from unittest.mock import Mock

import pytest

from benchmark.budget_trial import TrialModel, audit_requests, reminder
from benchmark.feedback_trial import load_events
from benchmark.replay_budget import Coverage, Versions
from benchmark.task_budget import TaskBudget
from reliablefix import __main__ as workflow
from reliablefix.core import Task


def test_reminder_boundary():
    for remaining in (10,9,8,7,6,5,4,2,1,0):
        assert reminder(remaining, True) is None
    assert "nonempty" in reminder(3, True)
    assert "no candidate" in reminder(3, False)


def test_visible_columns_and_versions():
    coverage = Coverage()
    source = "a"*7999+"\n"+"bbbbb\nx"
    def read(version, start):
        obs = "\n".join(source.splitlines()[start-1:start+48])[:8000]
        return coverage.record("a.py",version,source,start,obs)
    assert read("v1",1)["last"] == 1
    assert read("v1",2)["new_lines"] == 2
    assert read("v1",3)["new_chars"] == 0
    assert read("v2",3)["new_chars"] == 1
    assert read("v2",4)["visible_lines"] == 0
    source = "a"*7996+"\n"+"bbbbbb"
    assert read("v3",1)["last_line_chars"] == 3
    assert read("v3",2)["new_chars"] == 3


def test_revert_is_not_a_cycle():
    v = Versions({"a":"x","b":"y"})
    assert v.history == Versions({"b":"y","a":"x"}).history
    assert v.edit("a","x") == "unchanged"
    assert v.edit("a","z") == "changed"
    assert v.edit("a","x") == "returned"
    assert v.edit("a","z") == "repeated_cycle_2"


def test_global_ledger():
    b = TaskBudget(3,100,20,max_interventions=1)
    assert b.reserve(10,20,5) == 15
    with pytest.raises(ValueError):
        b.reserve(1,1,6)
    b.settle((8,12))
    b.intervene(8)
    with pytest.raises(ValueError):
        b.intervene(9)
    b.reserve(10,20,10)
    b.settle()
    assert (b.remaining_steps,b.available_tokens,b.unconfirmed)==(1,50,30)
    for amount, now in [(51,11),(1,20)]:
        with pytest.raises(ValueError):
            b.reserve(amount,0,now)
    b.reserve(50,0,19)
    b.settle((50,0))
    with pytest.raises(ValueError):
        b.reserve(0,0,19)


@pytest.mark.parametrize("arm", ["control","treatment"])
@pytest.mark.parametrize("has_patch,submit", [(True,True),(False,False)])
def test_workflow_wire_and_verification(tmp_path,monkeypatch,arm,has_patch,submit):
    path = tmp_path/"demo.json"
    path.write_text(json.dumps(dict(id="demo",repo=".",commit="0"*40,issue="demo",
                                   files=["a.py"],cases=[dict(id="case",program="",expected=1)])))
    monkeypatch.setattr(Task,"snapshot",lambda self: {"a.py":"x"})
    box = Mock()
    box.probe.return_value = {}
    verify = Mock(return_value={"passed":False})
    monkeypatch.setattr(workflow,"verify",verify)
    model = TrialModel(arm,tmp_path,"test-private")
    search = dict(tool="search",query="x")
    actions = [dict(tool="replace",path="a.py",old="x",new="z") if has_patch else search,
               {},search,search,dict(tool="submit") if submit else search]
    def call(history):
        model.base.request_body(history)
        model.base.finish_reason = "stop"
        return json.dumps(actions.pop(0)), {"prompt_tokens":4,"completion_tokens":1}
    monkeypatch.setattr(model.base,"action",call)
    result = workflow.run(path,model,5,tmp_path,box,model.before_request)
    es = load_events(tmp_path/result["run"]/"trace.jsonl")
    assert audit_requests(tmp_path, Task(path), arm, es) == 5
    assert es[-1]["verifier_entered"] == submit
    assert es[-1]["first_edit"] == (1 if has_patch else None)
    assert result["state"] == ("verification_failed" if submit else "budget_exhausted")
    assert verify.call_count == int(submit)
    assert not actions
    assert "test-private" not in (tmp_path/"requests.jsonl").read_text()
    notices = [e for e in es if e["event"]=="budget.notice"]
    assert len(notices)==int(arm=="treatment")
    if notices:
        assert notices[0]["step"]==3 and notices[0]["has_candidate"]==has_patch


def test_provider_finish_reason_and_request_bytes(monkeypatch):
    from io import BytesIO
    from reliablefix.model import ChatModel
    conn = Mock()
    body = BytesIO(b'{"choices":[{"message":{"content":"{}"},"finish_reason":"length"}],"usage":{"completion_tokens":2048}}')
    body.status = 200
    conn.getresponse.return_value = body
    monkeypatch.setattr("reliablefix.model.http.client.HTTPSConnection", lambda *a, **kw:conn)
    monkeypatch.setenv("DEEPSEEK_API_KEY","test-private")
    m = ChatModel()
    raw,usage = m.action([])
    assert (raw,usage["completion_tokens"],m.finish_reason)==("{}",2048,"length")
    assert conn.request.call_args.kwargs["body"] == m.request_body([])
