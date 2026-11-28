import json

import pytest

from benchmark.feedback import diagnose
from benchmark.feedback_trial import FeedbackModel, metrics


@pytest.mark.parametrize("raw,error,kind", [
    ('{}{}', "expected nonempty action object", "format"),
    ('{"type":"read"}', "'tool'", "format"),
    ('{"tool":"search"}', "'query'", "argument"),
    ('{"tool":"read","path":"../oracle.py"}', "path outside task source set", "permission"),
    ('{"tool":"replace","path":"a.py","old":"x","new":"y"}', "edit must match exactly once", "execution")
])
def test_error_category(raw, error, kind):
    assert diagnose(raw, error)[0] == kind


@pytest.mark.parametrize("group", ["basic", "enhanced"])
def test_request_changes_only_rejected_observations(tmp_path, monkeypatch, group):
    original = [{"role":"system","content":"rules"}, {"role":"user","content":"issue"},
                {"role":"assistant","content":'{"type":"read"}'},
                {"role":"user","content":json.dumps({"tool_error":"'tool'"})}]
    audit = tmp_path/"requests.jsonl"
    model = FeedbackModel(group, audit, "test-only")
    captured = []
    monkeypatch.setattr(model.base,"action", lambda h: captured.append(h))
    model.action(original)
    extended = original + [{"role":"assistant","content":'{"tool":"search","query":"x"}'},
                           {"role":"user","content":"[]"}]
    model.action(extended)
    assert captured[0][:3] == original[:3]
    assert (captured[0][3] == original[3]) == (group == "basic")
    assert captured[1] == captured[0] + extended[4:]
    assert json.loads(original[3]["content"]) == {"tool_error":"'tool'"}
    assert "test-only" not in audit.read_text()


def test_recovery_counts_submit_and_excludes_last_error():
    events = []
    for step in range(1,4):
        events.extend([dict(event="model.request",step=step),dict(event="model.response",step=step,action="{}",usage={}),
                       dict(event="tool.result",step=step,observation={"tool_error":"bad"})])
    result = dict(run="test",state="budget_exhausted",reason="")
    end = dict(event="run.end",t=1)
    row = metrics(events+[end],result)
    assert (row["recovered"],row["opportunities"],row["first_edit"]) == (0,2,None)
    events[-1] = dict(event="agent.end",step=3,reason="submitted")
    row = metrics(events+[end],result)
    assert (row["recovered"],row["opportunities"]) == (1,2)
