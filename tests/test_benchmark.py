import json

from benchmark.__main__ import measure, report


def test_incomplete_batch_has_no_success_rate(tmp_path):
    report(tmp_path)
    data = json.loads((tmp_path / "summary.json").read_bytes())
    assert data["all"] == {"planned": 6, "completed": 0, "successes": 0, "success_rate": None}
    assert data["new_tasks"]["planned"] == 5


def test_unanswered_request_has_unknown_usage():
    row = measure([{"event": "model.request", "t": 0.1}], {"run": "x", "state": "environment_error", "reason": "offline"})
    assert row["calls"] == 1 and row["tools"] == 0
    assert row["input"] is None and row["output"] is None


def test_submit_excluded_from_tool_count():
    events = [{"event": "model.request"}, {"event": "model.response", "usage": {"prompt_tokens": 3, "completion_tokens": 2}},
              {"event": "agent.end", "reason": "submitted"}, {"event": "run.end", "t": 1.0}]
    row = measure(events, {"state": "verification_failed", "run": "x", "reason": ""})
    assert (row["calls"], row["tools"], row["input"], row["output"]) == (1, 0, 3, 2)
