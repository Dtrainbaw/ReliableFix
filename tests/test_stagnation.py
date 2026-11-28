import json

import pytest

from benchmark.stagnation import Allowance, Detector, Intervention, signature

ERR = {"tool_error": "'tool'"}
A = '{"type":"search","query":"foo"}'
B = '{"type":"search","query":"bar"}'
ROOM = Allowance(7, 2048, 30)


def test_canonical_pair_and_alternation():
    assert signature(A, ERR) == signature('{"query":"foo", "type":"search"}', ERR)
    d = Detector()
    signals = [d.observe(i, action, ERR) for i, action in enumerate([A,B,A,B],1)]
    assert [s and s["pattern"] for s in signals] == [None,None,"consecutive_failures","alternating_failures"]


def test_single_error_and_repeated_normal_work():
    d = Detector()
    assert d.observe(1,A,ERR) is None
    for step, obs in enumerate(["line","line","edited","line","edited","line"],2):
        # Includes rereading after an edit and reverting a prior edit.
        action = '{"tool":"read","path":"a.py"}'
        if obs == "edited":
            old,new = ("a","b") if step == 4 else ("b","a")
            action = json.dumps(dict(tool="replace",path="a.py",old=old,new=new))
        assert d.observe(step,action,obs) is None
    assert not d.failures


def test_cooldown_quota_trace_and_recovery():
    d, policy = Detector(), Intervention()
    messages = []
    for step in range(1,10):
        signal = d.observe(step,A,ERR)
        message = policy.propose(signal,step,A,ERR,ROOM)
        if message:
            assert message["role"] == "user"
            assert json.loads(message["content"])["correction"]["code"] == "tool_selector"
            assert signal["pattern"] == "identical_failures"
            messages.append(step)
    assert messages == [3,6]
    assert d.observe(10,'{"tool":"search","query":"foo"}',[]) is None
    assert (policy.count,len(d.failures)) == (2,0)


@pytest.mark.parametrize("budget",[Allowance(0,1000,1),Allowance(1,3,1),Allowance(1,1000,0)])
def test_budget_veto_spends_no_quota(budget):
    p = Intervention()
    assert p.propose({"pattern":"consecutive_failures"},3,A,ERR,budget) is None
    assert p.count == 0


def test_scripted_next_response_after_advice():
    d, p = Detector(), Intervention()
    for step in range(1,4):
        signal = d.observe(step,A,ERR)
    msg = p.propose(signal,3,A,ERR,ROOM)
    action = json.loads(msg["content"])["correction"]["example"]
    assert action["tool"] == "search"
    assert d.observe(4,json.dumps(action),[]) is None
    assert p.last == 3 and p.count == 1
