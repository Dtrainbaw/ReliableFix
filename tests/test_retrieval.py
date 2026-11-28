import pytest

from benchmark.location_eval import score, spans
from reliablefix.core import Workspace
from reliablefix.retrieval import order_hits


def test_same_capped_clipped_candidates_and_explicit_symbol():
    ws=Workspace({"a.py":"needle other\n"*23,"b.py":"needle other\ndef Widget(): # needle"+"x"*300+"\nneedle"})
    hits=ws.act({"tool":"search","query":"needle"})
    assert len(hits)==25 and len(hits[-1].split(":",2)[2].strip())==220
    control=order_hits("Widget in b.py",hits,False)
    ranked=order_hits("Widget in b.py",hits,True)
    assert [r["index"] for r in control]==list(range(25))
    assert [r["index"] for r in ranked][:2]==[24,23]
    assert sorted(r["index"] for r in ranked)==list(range(25))
    assert [r["index"] for r in ranked][2:]==list(range(23))
    assert order_hits("Widget",[],True)==[]
    with pytest.raises(ValueError):
        ws.act({"tool":"read","path":"private.py"})


def test_symbol_metrics_include_misses_and_distinguish_same_names():
    source="class A:\n def f(self):\n  def inner(): pass\nclass B:\n def f(self): pass"
    assert spans(source,["A.f.inner","B.f"])==[("A.f.inner",3,3),("B.f",5,5)]
    assert spans("def (",["f"])==[]
    labels={"a":["f"],"b":["f"]}
    row=score(["a:1: x","b:2: y"],labels,{"b":[("f",2,2)]},1)
    assert (row["file_recall"],row["symbol_recall"],row["rr"],row["unlabeled"])==(.5,0,.5,1)
    assert score([],labels,{},5)["rr"]==0
