"""Render a rejected action for the next model request, without changing dispatch."""
import json


FORMS = {
    "search": {"tool": "search", "query": "symbol_name"},
    "read": {"tool": "read", "path": "<listed path>", "line": 1},
    "replace": {"tool": "replace", "path": "<listed path>", "old": "<unique text>", "new": "<replacement>"},
    "submit": {"tool": "submit"},
}


def diagnose(raw, error):
    try:
        action = json.loads(raw)
    except (ValueError, TypeError):
        return "format", "invalid_json", "Return exactly one JSON object without extra objects, fences or prose.", "search"
    if not isinstance(action, dict) or not action:
        return "format", "object_required", "A single nonempty JSON action object is required.", "search"
    tool = action.get("tool")
    if not isinstance(tool, str) or tool not in FORMS:
        return "format", "tool_selector", "The action needs the field tool with one of search, read, replace, submit.", "search"
    if tool == "submit":
        return "argument", "submit_fields", "The submit action takes no other fields.", tool
    if error == "path outside task source set" and isinstance(action.get("path"), str):
        return "permission", "path_denied", "This path is outside the allowed source set. Choose a path from the task.", tool
    if tool in ("read", "replace") and not isinstance(action.get("path"), str):
        return "argument", "path_required", "Supply a string path from the task.", tool
    if error == "edit must match exactly once":
        if isinstance(action.get("old"), str) and action["old"] and isinstance(action.get("new"), str):
            return "execution", "edit_conflict", "The old text has zero or multiple matches. Read the relevant lines and copy a unique span.", tool
        return "argument", "edit_text", "old must be nonempty text and new must be text.", tool
    details = {"invalid query": "query must contain 1 to 512 characters.",
               "expected positive line number": "line must be an integer of at least 1.",
               "edit too large": "new must contain at most 8000 characters."}
    for field in FORMS[tool]:
        if field not in action and not (tool == "read" and field == "line"):
            return "argument", "missing_field", f"Missing required field {field}.", tool
    if error in details:
        return "argument", "invalid_value", details[error], tool
    return "execution", "tool_failure", f"The tool reported: {error}", tool


def render(raw, error):
    kind, code, detail, tool = diagnose(raw, error)
    return {"tool_error": {"category": kind, "code": code, "reason": detail,
                           "format": "Send one JSON object. Use listed paths and real source text.",
                           "example": FORMS[tool]}}
