"""Runs before Claude opens a file, when some areas are kept apart. Stops mix-ups between areas.
It is a guard rail, not a security wall: a command can still hide a path from it."""
import json
import os
import re
import sys
from pathlib import Path

from . import core, memory

TOOLS = "Read|Edit|Write|NotebookEdit|Glob|Grep|Bash"


def targets(tool, given, cwd):
    """Every path a tool call names."""
    if tool == "Bash":
        words = re.findall(r"\"([^\"]+)\"|'([^']+)'|((?:\\.|[^\s\"'|;&<>()=])+)", given.get("command") or "")
        found = [re.sub(r"\\(.)", r"\1", "".join(w)) for w in words]
        found = [w for w in found if "/" in w or w == ".."]
    else:
        found = [given.get(k) for k in ("file_path", "notebook_path", "path", "pattern", "glob")]
    for f in found:
        if isinstance(f, str) and f:
            f = f.replace("${HOME}", "~").replace("$HOME", "~")
            yield os.path.join(cwd, os.path.expanduser(re.split(r"[*?\[{]", f)[0]))


def owner(path, known):
    """The area a path belongs to: its folders, its notes in the data folder, or its Claude history."""
    path, root = os.path.normpath(path), str(core.data() / "areas") + "/"
    if path.startswith(root):
        name = path[len(root):].split("/")[0]
        return next((a for a in known if a["slug"] == name), None)
    m = re.search(r"/projects/(-[^/]+)", path)
    return (memory.project_area(m.group(1), "", known) if m else None) or memory.area_for(path, known)


def blocked(tool, given, cwd):
    """The area this call would reach into by mistake, or None. A session outside every area may open anything."""
    known = memory.areas()
    here = memory.area_for(cwd, known)
    if not here or not any(a["apart"] for a in known):
        return None
    for path in targets(tool, given, cwd):
        there = owner(path, known)
        if there and there["slug"] != here["slug"] and (here["apart"] or there["apart"]):
            return here, there
    return None


def main():
    try:
        call = json.load(sys.stdin)
        hit = blocked(call.get("tool_name", ""), call.get("tool_input") or {}, call.get("cwd") or os.getcwd())
        if hit:
            print(json.dumps({"hookSpecificOutput": {
                "hookEventName": "PreToolUse", "permissionDecision": "deny",
                "permissionDecisionReason": "%s and %s are kept apart. This session is in %s, so it cannot open that. "
                "If the user wants it, ask them to start a session in the other folder." % (hit[0]["name"], hit[1]["name"], hit[0]["name"])}}))
    except Exception:  # never block work because the guard broke
        pass
    return 0
