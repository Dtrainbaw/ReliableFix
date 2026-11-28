"""Opt-in tests against an actual local Docker daemon."""
import os
import subprocess

import pytest

from reliablefix.sandbox import Docker, SandboxError

pytestmark = pytest.mark.skipif(os.environ.get("RF_TEST_DOCKER") != "1", reason="requires local Docker")


def test_isolation_and_limits():
    box = Docker()
    assert all(box.probe().values())
    with pytest.raises(subprocess.TimeoutExpired):
        box._run("import time; time.sleep(30)", b"", 3)
    with pytest.raises(SandboxError, match="output limit"):
        box.observe({}, "print('x'*100000)")
    code, output = box.observe({}, "print('ok')")
    assert (code, output.strip()) == (0, "ok")


@pytest.mark.parametrize("script,state", [("known-fix","succeeded"),("unchanged","verification_failed")])
def test_independent_verifier(tmp_path,script,state):
    from pathlib import Path
    from reliablefix.__main__ import run
    from reliablefix.model import Actions
    tasks = Path(__file__).resolve().parents[1]/"tasks"
    result = run(tasks/"all-unique.json",Actions(tasks/(script+".json")),10,tmp_path,Docker())
    assert result["state"] == state
    assert result["verification"]["passed"] == (state=="succeeded")
