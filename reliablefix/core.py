"""Git object snapshots and single-writer text tools. No checkout or hooks."""
import difflib
import hashlib
import json
import re
import subprocess
from pathlib import Path


def digest(data):
    return hashlib.sha256(data).hexdigest()


class Task:
    def __init__(self, path):
        data = json.loads(path.read_text(encoding="utf-8"))
        self.repo = (path.parent / data["repo"]).resolve()
        self.commit = data["commit"]
        self.name = data["id"]
        self.issue = data["issue"]
        self.paths = data["files"]
        self.cases = data["cases"]
        if not re.fullmatch("[a-f0-9]{40}", self.commit):
            raise ValueError("expected a full Git commit")
        if not 1 <= len(self.paths) <= 64 or len(self.paths) != len(set(self.paths)):
            raise ValueError("invalid source set")
        for name in self.paths:
            if not re.fullmatch(r"(?:[A-Za-z0-9_][\w.-]*/)*[A-Za-z0-9_][\w.-]*\.py", name, re.ASCII):
                raise ValueError("expected a portable relative Python path")
        ids = [c["id"] for c in self.cases]
        if not 1 <= len(ids) <= 64 or len(set(ids)) != len(ids):
            raise ValueError("invalid case set")
        for case in self.cases:
            if not isinstance(case["program"], str) or "expected" not in case:
                raise ValueError("invalid acceptance case")

    def snapshot(self):
        git = ["git", "--no-replace-objects", "-c", f"safe.directory={self.repo.as_posix()}",
               "-C", str(self.repo)]
        def read(*args):
            return subprocess.check_output(git + list(args), timeout=20)
        if read("cat-file", "-t", self.commit).strip() != b"commit":
            raise ValueError("expected commit object")
        files = {}
        size = 0
        for name in self.paths:
            entry = read("ls-tree", self.commit, "--", name).decode().split()
            if len(entry) != 4 or entry[0] not in ("100644", "100755") or entry[3] != name:
                raise ValueError(f"expected tracked regular file: {name}")
            size += int(read("cat-file", "-s", entry[2]))
            if size > 2_000_000:
                raise ValueError("source budget exceeded")
            files[name] = read("cat-file", "blob", entry[2]).decode("utf-8")
        return files


class Workspace:
    def __init__(self, files):
        self.base = dict(files)
        self.files = dict(files)

    def act(self, action):
        name = action["tool"]
        if name == "search":
            query = action["query"]
            if not isinstance(query, str) or not 1 <= len(query) <= 512:
                raise ValueError("invalid query")
            hits = []
            for path, content in self.files.items():
                for n, line in enumerate(content.splitlines(), 1):
                    if query in line:
                        hits.append(f"{path}:{n}: {line[:220]}")
                        if len(hits) == 25:
                            return hits
            return hits
        path = action["path"]
        if path not in self.files:
            raise ValueError("path outside task source set")
        content = self.files[path]
        if name == "read":
            start = action.get("line", 1)
            if type(start) != int or start < 1:
                raise ValueError("expected positive line number")
            return "\n".join(content.splitlines()[start-1:start+48])[:8000]
        if name == "replace":
            old, new = action["old"], action["new"]
            if not isinstance(old, str) or not isinstance(new, str) or not old or content.count(old) != 1:
                raise ValueError("edit must match exactly once")
            if len(new) > 8000:
                raise ValueError("edit too large")
            self.files[path] = content.replace(old, new, 1)
            return "edited"
        raise ValueError("unknown tool")

    def freeze(self):
        return {p: v for p, v in self.files.items() if v != self.base[p]}

    def diff(self):
        return "".join(line for p in self.freeze() for line in difflib.unified_diff(
            self.base[p].splitlines(True), self.files[p].splitlines(True),
            fromfile="a/" + p, tofile="b/" + p))
