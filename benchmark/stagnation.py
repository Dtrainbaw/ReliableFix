"""Offline advisory prototype. No model, filesystem tool or verifier authority."""
from collections import deque
from dataclasses import dataclass
import hashlib
import json

from benchmark.feedback import diagnose, render


def signature(raw, observation):
    try:
        action = json.loads(raw)
    except ValueError:
        action = raw.strip()
    payload = json.dumps([action, observation], sort_keys=True, ensure_ascii=True)
    return hashlib.sha256(payload.encode()).hexdigest()


class Detector:
    def __init__(self):
        self.failures = deque(maxlen=4)

    def observe(self, step, raw, observation):
        if not isinstance(observation, dict) or "tool_error" not in observation:
            self.failures.clear()
            return None
        self.failures.append((step, signature(raw, observation)))
        keys = [key for _, key in self.failures]
        if len(keys) < 3:
            return None
        if keys[-1] == keys[-2] == keys[-3]:
            pattern = "identical_failures"
        elif len(keys) == 4 and keys[:2] == keys[2:]:
            pattern = "alternating_failures"
        else:
            pattern = "consecutive_failures"
        return dict(pattern=pattern, evidence=list(self.failures), code=diagnose(raw, observation["tool_error"])[1])


@dataclass(frozen=True)
class Allowance:
    """Remaining resources supplied by a caller, never replenished by the policy."""
    steps: int
    tokens: int
    seconds: float


class Intervention:
    def __init__(self):
        self.count = 0
        self.last = -10

    def propose(self, signal, step, raw, observation, remaining):
        if signal is None or self.count >= 2 or step - self.last < 3:
            return None
        feedback = render(raw, observation["tool_error"])
        message = dict(role="user", content=json.dumps(dict(
            repeated_failure=signal["pattern"], correction=feedback["tool_error"])))
        # Conservative byte bound for this extra text plus framing. The request
        # scheduler must also reserve the rest of the prompt and response.
        if remaining.steps < 1 or remaining.tokens < len(message["content"].encode()) + 32 or remaining.seconds <= 0:
            return None
        self.last = step
        self.count += 1
        return message
