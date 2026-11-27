"""Trusted pytest entry. Candidate observations arrive as plain JSON."""
import json
import os
from pathlib import Path

import pytest


def pytest_generate_tests(metafunc):
    rows = json.loads(Path(os.environ["RF_OBSERVATIONS"]).read_text(encoding="utf-8"))
    if not rows:
        raise ValueError("empty acceptance suite")
    metafunc.parametrize("row", rows, ids=[r["id"] for r in rows])


def test_observation(row):
    assert row["exit"] == 0
    assert row["valid"]
    assert json.dumps(row["actual"], sort_keys=True) == json.dumps(row["expected"], sort_keys=True)
