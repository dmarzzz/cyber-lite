"""Runs when a Claude session starts. Broken things first, then this project, its tasks and the area's notes.
Silent when there is nothing to say."""
import json
import os
import subprocess
import sys

MOST = 10


def backup_behind():
    """Start the daily backup on its own, so the session does not wait for it."""
    from . import backup, changes
    if backup.due():
        subprocess.Popen([str(changes.LITE), "backup", "now", "--quiet"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True, cwd="/")


def project_lines(cwd):
    from . import projects
    here, best = os.path.realpath(cwd) + "/", None
    for p in projects.projects():
        root = os.path.realpath(os.path.expanduser(str(p["path"] or "/nowhere"))) + "/"
        if here.startswith(root) and (best is None or len(root) > best[0]):
            best = (len(root), p)
    if not best:
        return []
    p = best[1]
    says = [label + " " + str(p[key]).rstrip(".") for key, label in (("read", "read first:"), ("check", "check the work with:"), ("never", "never:")) if p[key]]
    return ["Project %s. %s." % (p["name"], "; ".join(says))] if says else []


def task_lines(area):
    from . import tasks
    out = []
    for t in tasks.tasks():
        if t["status"] == "active" and t["area"] == area["slug"]:
            out.append("Active task %s: %s%s" % (t["id"], t["name"], " | last note " + t["notes"][-1] if t["notes"] else ""))
    return out[:3] + (["%d more active: lite task list" % (len(out) - 3)] if len(out) > 3 else [])


def lines(cwd):
    from . import backup, core, doctor, memory
    bad = doctor.problems()[:3]
    late = backup.problem()
    out = ["cyber-lite needs fixing: " + p for p in bad + ([late] if late else [])]
    if not cwd:
        return out
    area = memory.area_for(cwd)
    out += project_lines(cwd)
    out += task_lines(area or {"slug": "unsorted"})
    if area:
        notes = memory.area_index(area)
        if notes:
            out.append("This folder is part of %s. Its notes are in %s/areas/%s/memory:"
                       % (area["name"], core.tilde(core.data()), area["slug"]))
            room = MOST - len(out) - 1
            out += notes[:room + (len(notes) == room + 1)]
            if len(notes) > room + 1:
                out.append("%d more: lite search" % (len(notes) - room))
    return out


def main():
    try:
        try:
            cwd = json.load(sys.stdin).get("cwd") or ""
        except (ValueError, AttributeError):
            cwd = ""
        # Wide at-sign: text from a file must never look like an import.
        print("\n".join(" ".join(l.split())[:300].replace("@", "\uff20") for l in lines(cwd)[:MOST]), end="")
    except Exception:  # a broken hook must never get in the way of a session
        pass
    try:
        backup_behind()
    except Exception:
        pass
    return 0
