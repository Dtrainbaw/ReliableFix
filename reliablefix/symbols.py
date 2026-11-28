"""Definition lookup over immutable source strings owned by a task's Workspace."""
import ast
from dataclasses import asdict, dataclass
import re
from time import perf_counter_ns

from .core import Workspace, digest


@dataclass(frozen=True)
class Symbol:
    path: str
    version: str
    name: str
    qualified: str
    scope: str
    kind: str
    start: int
    end: int


@dataclass
class FileIndex:
    source: str
    version: str
    definitions: list
    error: str | None


def build(path, source):
    version = digest(source.encode())
    # Workspace.read uses splitlines(); the AST counts only CR/LF physical lines.
    if re.search(r"[\v\f\x1c-\x1e\x85\u2028\u2029]", source):
        return FileIndex(source, version, [], "line_coordinate_mismatch")
    definitions = []
    def visit(node, scope, parent_kind):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                kind = "class" if isinstance(child, ast.ClassDef) else (
                    "method" if parent_kind == "class" else "function")
                qualified = ".".join(filter(None,(scope, child.name)))
                definitions.append(Symbol(path,version,child.name,qualified,scope,kind,
                                          child.lineno,child.end_lineno))
                visit(child,qualified,kind)
            else:
                visit(child,scope,parent_kind)
    try:
        visit(ast.parse(source), "", "")
    except (SyntaxError, ValueError, RecursionError) as error:
        return FileIndex(source,version,[],type(error).__name__)
    return FileIndex(source,version,definitions,None)


PATTERN = re.compile(r"(?:(def|class)\s+)?([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)")


def match(symbol, prefix, term):
    if prefix and (prefix=="class") != (symbol.kind=="class"):
        return None
    if "." in term:
        module = symbol.path.removesuffix(".py").replace("/", ".").removesuffix(".__init__")
        return "qualified" if term in (symbol.qualified, module+"."+symbol.qualified) else None
    if symbol.name==term:
        return "name"
    if term in symbol.name.strip("_").split("_"):
        return "component"
    return None


class SymbolWorkspace(Workspace):
    """Same action protocol. The last search audit stays on the trusted side."""
    def __init__(self, files):
        super().__init__(files)
        self.index = {}
        self.last_search = None

    def act(self, action):
        result = super().act(action)
        if action["tool"]!="search":
            return result
        query = action["query"]
        parsed = PATTERN.fullmatch(query.strip())
        candidates, refreshed, errors = [], {}, {}
        build_ns = 0
        if parsed:
            for path in self.base:
                source = self.files[path]
                cached = self.index.get(path)
                if cached is None or cached.source is not source:
                    start = perf_counter_ns()
                    cached = self.index[path] = build(path,source)
                    build_ns += perf_counter_ns()-start
                    refreshed[path] = cached.version
                if cached.error:
                    errors[path] = cached.error
                    continue
                lines = None
                for symbol in cached.definitions:
                    reason = match(symbol,*parsed.groups())
                    if reason:
                        if lines is None:
                            lines = source.splitlines()
                        hit = f"{path}:{symbol.start}: {lines[symbol.start-1][:220]}"
                        candidates.append(dict(symbol=asdict(symbol),reason=reason,hit=hit))
        candidates.sort(key=lambda c:c["reason"]=="component")
        merged = list(dict.fromkeys([c["hit"] for c in candidates]+result))[:25]
        fallback = ("non_symbol_query" if not parsed else "no_definition" if not candidates
                    else "lexical_tail")
        self.last_search = dict(query=query,lexical=result,definitions=candidates,
                                refreshed=refreshed,build_ns=build_ns,parse_errors=errors,
                                fallback=fallback,returned=merged)
        return merged
