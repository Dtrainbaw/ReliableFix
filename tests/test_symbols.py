import pytest

from reliablefix.symbols import SymbolWorkspace


def search(ws, query):
    return ws.act(dict(tool="search",query=query))


def test_cross_file_scope_and_repeated_definitions():
    code="class A:\n async def f(self):\n  def inner(): pass\n def f(self): pass\nclass B:\n def f(self): pass"
    ws=SymbolWorkspace({"a.py":code,"b.py":code})
    assert len(search(ws,"A.f"))==4
    records=[c["symbol"] for c in ws.last_search["definitions"]]
    assert [(s["path"],s["start"]) for s in records]==[("a.py",2),("a.py",4),("b.py",2),("b.py",4)]
    assert records[0]["end"]==3 and records[0]["kind"]=="method"
    assert len(search(ws,"A.f.inner"))==2
    assert ws.last_search["definitions"][0]["symbol"]["kind"]=="function"
    assert [h.split(":")[0] for h in search(ws,"b.A.f")]==["b.py","b.py"]
    assert all("class A" in hit for hit in search(ws,"class A"))
    assert not ws.last_search["refreshed"]


def test_current_source_only_and_lexical_fallback():
    ws=SymbolWorkspace({"a.py":"def item(): pass","b.py":"# item here\n?"})
    assert len(search(ws,"item"))==2
    assert ws.last_search["parse_errors"]=={"b.py":"SyntaxError"}
    def edit(old,new):
        ws.act(dict(tool="replace",path="a.py",old=old,new=new))
    edit("def item(): pass","\n\ndef item(): pass")
    assert search(ws,"item")[0].startswith("a.py:3:")
    assert set(ws.last_search["refreshed"])=={"a.py"}
    edit("def item(): pass","# item here\n?")
    assert search(ws,"item")==["a.py:3: # item here","b.py:1: # item here"]
    assert not ws.last_search["definitions"]
    assert search(ws,"# item here")==ws.last_search["lexical"]
    assert ws.last_search["fallback"]=="non_symbol_query"
    assert search(ws,"../secret.py")==[]
    with pytest.raises(ValueError):
        ws.act(dict(tool="replace",path="other.py",old="a",new="b"))
    assert set(ws.index)=={"a.py","b.py"}


def test_limits_and_calls():
    ws=SymbolWorkspace({"a.py":"call()\n"+"\n".join("def call(): pass #"+("a"*240) for _ in range(35))})
    rows=search(ws,"call")
    assert len(rows)==25 and all(len(r.split(": ",1)[1])<=220 for r in rows)
    assert "a.py:1: call()" not in rows
    ws=SymbolWorkspace({"a.py":"use_widget()\ndef use_widget(): pass"})
    assert search(ws,"use_widget")==["a.py:2: def use_widget(): pass","a.py:1: use_widget()"]


def test_nonphysical_line_separators_use_actual_lexical_positions():
    ws=SymbolWorkspace({"a.py":"# one\ftwo\ndef f(): pass"})
    assert search(ws,"def f")==["a.py:3: def f(): pass"]
    assert ws.last_search["parse_errors"]=={"a.py":"line_coordinate_mismatch"}
