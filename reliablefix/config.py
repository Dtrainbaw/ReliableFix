"""Version-one local configuration. No plugin imports or executable config values."""
from dataclasses import dataclass, fields
import json


@dataclass(frozen=True)
class Config:
    retrieval: str = "lexical"
    feedback: str = "raw"
    context: str = "off"
    detector: str = "off"
    intervene: bool = False
    review: str = "none"
    observe: bool = False
    steps: int = 10
    tokens: int = 1000000
    seconds: int = 600
    repair_steps: int = 10
    review_steps: int = 4
    review_input_chars: int = 64000
    review_output_chars: int = 16000
    review_seconds: int = 30
    interventions: int = 2

    def __post_init__(self):
        choices = dict(retrieval=("lexical","ast"), feedback=("raw","structured"),
                       context=("off","shadow","candidate"), detector=("off","observe"),
                       review=("none","correctness","regression","dual"))
        for key, options in choices.items():
            if getattr(self,key) not in options:
                raise ValueError("invalid "+key)
        for key in ("intervene","observe"):
            if type(getattr(self,key)) is not bool:
                raise ValueError("expected boolean: "+key)
        for f in fields(self):
            if f.type is int and (type(getattr(self,f.name)) is not int or getattr(self,f.name)<0):
                raise ValueError("invalid limit: "+f.name)
        if self.intervene and self.detector=="off":
            raise ValueError("intervention requires detector")
        if self.context=="candidate" and self.feedback!="structured":
            raise ValueError("candidate view requires structured feedback")

    @classmethod
    def load(cls, path, steps=None):
        data=json.loads(path.read_bytes()) if path else {}
        if not isinstance(data,dict):
            raise ValueError("expected a configuration object")
        if steps is not None:
            data.update(steps=steps,repair_steps=steps)
        return cls(**data)


class StopRun(RuntimeError):
    def __init__(self,state,reason):
        super().__init__(reason)
        self.state=state
