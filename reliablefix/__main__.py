import argparse
import json
import subprocess
import sys
import time
import uuid
from pathlib import Path

from .core import Task, Workspace, digest
from .model import Actions, ChatModel, RULES
from .sandbox import Docker, IMAGE
from .verifier import verify


def run(path, model, steps, root, sandbox, before_request=None, search_order=None):
    run_id = uuid.uuid4().hex
    directory = (root / run_id).resolve()
    directory.mkdir(parents=True)
    trace = directory / "trace.jsonl"
    started = time.monotonic()
    def event(kind, **fields):
        with trace.open("a", encoding="utf-8") as out:
            out.write(json.dumps(dict(run=run_id, t=round(time.monotonic()-started, 4),
                                      event=kind, **fields), ensure_ascii=True) + "\n")

    state = "budget_exhausted"
    reason = ""
    evidence = None
    first_edit = None
    verifier_entered = False
    workspace = None
    try:
        code_id = {p.name: digest(p.read_bytes()) for p in Path(__file__).parent.glob("*.py")}
        event("run.start", backend=model.name, model=model.model, budget=steps, image=IMAGE,
              implementation=code_id)
        task = Task(path)
        (directory / "task.json").write_bytes(path.read_bytes())
        event("task.loaded", task=task.name, commit=task.commit, manifest=digest(path.read_bytes()))
        checks = sandbox.probe()
        event("sandbox.ready", checks=checks)
        workspace = Workspace(task.snapshot())
        history = [dict(role="system", content=RULES),
                   dict(role="user", content=task.issue + "\nFiles: " + ", ".join(task.paths))]
        for step in range(1, steps + 1):
            remaining = steps-step+1
            has_candidate = bool(workspace.freeze())
            if before_request is not None:
                notice = before_request(step, remaining, has_candidate)
                if notice:
                    event("budget.notice", step=step, remaining=remaining,
                          has_candidate=has_candidate, content=notice)
            event("model.request", step=step, remaining_before=remaining, has_candidate=has_candidate,
                  messages_sha256=digest(json.dumps(history).encode()))
            raw, usage = model.action(history)
            finish = getattr(model, "finish_reason", None)
            event("model.response", step=step, action=raw, usage=usage, remaining_after=remaining-1,
                  finish_reason=finish if isinstance(finish, str) else None)
            history.append(dict(role="assistant", content=raw))
            parse_error = None
            try:
                action = json.loads(raw)
                if not isinstance(action, dict):
                    raise ValueError("expected action object")
            except (ValueError, TypeError) as error:
                parse_error = str(error)
                action = {}
            if action == {"tool":"submit"}:
                event("agent.end", step=step, reason="submitted", has_candidate=has_candidate,
                      remaining_after=remaining-1)
                changes = workspace.freeze()
                (directory / "candidate.diff").write_bytes(workspace.diff().encode())
                verifier_entered = True
                event("verification.start", step=step)
                evidence = verify(task, changes, sandbox, directory, event)
                state = "succeeded" if evidence["passed"] and changes else "verification_failed"
                break
            target = action.get("path")
            old_text = workspace.files.get(target) if isinstance(target, str) else None
            try:
                if action:
                    observation = workspace.act(action)
                else:
                    observation = {"tool_error": "expected nonempty action object"}
            except (KeyError, TypeError, ValueError) as error:
                observation = {"tool_error": str(error)}
            if search_order is not None and action.get("tool") == "search" and isinstance(observation,list):
                ranking = search_order(task.issue, observation)
                indices = [row["index"] for row in ranking]
                if sorted(indices) != list(range(len(observation))):
                    raise ValueError("search ranking must permute existing hits")
                event("search.order", step=step, query=action["query"], candidates=observation, ranking=ranking)
                observation = [observation[i] for i in indices]
            changed = (action.get("tool") == "replace" and observation == "edited"
                       and old_text != workspace.files[target])
            if changed and first_edit is None:
                first_edit = step
            event("tool.result", step=step, observation=observation, parse_error=parse_error,
                  rejection=observation.get("tool_error") if isinstance(observation, dict) else None,
                  changed=changed, first_edit=first_edit, has_candidate=bool(workspace.freeze()),
                  remaining_after=remaining-1)
            history.append(dict(role="user", content=json.dumps(observation)))
    except subprocess.TimeoutExpired as error:
        state, reason = "timeout", f"subprocess exceeded {error.timeout} seconds"
    except KeyboardInterrupt:
        state = "cancelled"
    except Exception as error:
        state, reason = "environment_error", f"{type(error).__name__}: {error}"
    event("run.end", state=state, reason=reason, verification=evidence, first_edit=first_edit,
          has_candidate=bool(workspace.freeze()) if workspace is not None else None,
          verifier_entered=verifier_entered)
    result = dict(run=run_id, state=state, reason=reason, verification=evidence)
    (directory / "result.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("task", type=Path)
    backends = parser.add_mutually_exclusive_group()
    backends.add_argument("--script", type=Path)
    backends.add_argument("--interactive", action="store_true")
    parser.add_argument("--steps", type=int, default=10, choices=range(1, 33), metavar="1..32")
    parser.add_argument("--runs", type=Path, default=Path("runs"))
    args = parser.parse_args()
    model = Actions(args.script) if args.script or args.interactive else ChatModel()
    result = run(args.task, model, args.steps, args.runs, Docker())
    print(json.dumps(result, ensure_ascii=True), flush=True)
    return 0 if result["state"] == "succeeded" else 1


if __name__ == "__main__":
    sys.exit(main())
