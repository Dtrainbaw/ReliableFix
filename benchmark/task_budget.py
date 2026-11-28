"""Offline contract for a single in-flight request, owned by one Workflow."""
from dataclasses import dataclass, field
from math import isfinite


@dataclass
class TaskBudget:
    max_steps: int
    max_tokens: int
    deadline: float  # absolute value in the Workflow's monotonic clock
    max_interventions: int = 0
    steps: int = field(init=False, default=0)
    input_tokens: int = field(init=False, default=0)
    output_tokens: int = field(init=False, default=0)
    unconfirmed: int = field(init=False, default=0)
    interventions: int = field(init=False, default=0)
    reserved: int | None = field(init=False, default=None)

    def __post_init__(self):
        for limit in (self.max_steps,self.max_tokens,self.max_interventions):
            self._count(limit)
        if not isfinite(self.deadline):
            raise ValueError("finite deadline required")

    @staticmethod
    def _count(value):
        if type(value) is not int or value < 0:
            raise ValueError("nonnegative integer required")

    @property
    def remaining_steps(self):
        return self.max_steps-self.steps

    @property
    def available_tokens(self):
        return self.max_tokens-self.input_tokens-self.output_tokens-self.unconfirmed-(self.reserved or 0)

    def reserve(self, input_upper_bound, output_limit, now):
        for count in (input_upper_bound,output_limit):
            self._count(count)
        amount = input_upper_bound+output_limit
        if self.reserved is not None or now >= self.deadline or self.remaining_steps < 1 or amount > self.available_tokens:
            raise ValueError("request outside remaining budget")
        self.steps += 1
        self.reserved = amount
        return self.deadline-now

    def settle(self, usage=None):
        if self.reserved is None:
            raise ValueError("no pending request")
        if usage is None:  # timeout, cancellation or ambiguous billing
            self.unconfirmed += self.reserved
        else:
            prompt, completion = usage
            self._count(prompt)
            self._count(completion)
            self.input_tokens += prompt
            self.output_tokens += completion
        self.reserved = None

    def intervene(self, now):
        if now >= self.deadline or self.remaining_steps < 1 or self.interventions >= self.max_interventions:
            raise ValueError("intervention outside remaining budget")
        self.interventions += 1
