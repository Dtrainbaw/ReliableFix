"""Host tests never import or run the target repository."""
import json
from pathlib import Path
from unittest.mock import Mock

import pytest

from reliablefix.__main__ import run
from reliablefix.core import Task, Workspace
from reliablefix.model import ChatModel
from reliablefix.sandbox import Docker, SandboxError
from reliablefix.verifier import verify

TASK = Path(__file__).resolve().parents[1] / "tasks/all-unique.json"


@pytest.mark.parametrize("path", ["../oracle.py", "/tmp/x", "new.py", ".git/config"])
def test_edit_is_confined(path):
    ws = Workspace({"a.py":"x"})
    with pytest.raises(ValueError):
        ws.act(dict(tool="replace", path=path, old="x", new="y"))
    assert not ws.freeze()


def test_tools_require_exact_match():
    ws = Workspace({"a.py":"abc\nabc\nend"})
    assert len(ws.act(dict(tool="search", query="abc"))) == 2
    assert ws.act(dict(tool="read", path="a.py", line=3)) == "end"
    with pytest.raises(ValueError):
        ws.act(dict(tool="replace", path="a.py", old="abc", new="x"))


def test_probe_required():
    with pytest.raises(SandboxError):
        Docker().observe({}, "")


def test_invalid_commit(tmp_path):
    data = json.loads(TASK.read_bytes())
    data["commit"] = "main"
    path = tmp_path / "bad.json"
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError):
        Task(path)


def test_verifier_rejects_extra_files(tmp_path):
    sandbox = Mock()
    with pytest.raises(ValueError):
        verify(Task(TASK), {"oracle.py":"x"}, sandbox, tmp_path, Mock())
    sandbox.observe.assert_not_called()


def test_probe_failure_stops_model(tmp_path):
    model = Mock(name="script", model="local")
    model.name = "script"
    sandbox = Mock()
    sandbox.probe.side_effect = SandboxError("isolation failed")
    assert run(TASK, model, 3, tmp_path, sandbox)["state"] == "environment_error"
    model.action.assert_not_called()
    sandbox.observe.assert_not_called()


@pytest.mark.parametrize("response,state", [
    (("garbage", {}), "budget_exhausted"),
    (('{"tool":"replace","path":"../oracle.py"}', {}), "budget_exhausted"),
    (KeyboardInterrupt(), "cancelled")
])
def test_loop_terminal_states(tmp_path, response, state):
    model = Mock(model="local")
    model.name = "script"
    model.action.side_effect = [response]
    sandbox = Mock()
    sandbox.probe.return_value = {}
    result = run(TASK, model, 1, tmp_path, sandbox)
    assert result["state"] == state
    sandbox.observe.assert_not_called()
    events = [json.loads(s) for s in (tmp_path/result["run"]/"trace.jsonl").read_text().splitlines()]
    assert events[-1]["event"] == "run.end"
    if state == "budget_exhausted":
        assert "tool_error" in events[-2]["observation"]


def test_missing_credentials(monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="missing"):
        ChatModel().action([])
