"""lite setup: look, show every change, ask once, apply, check."""
import os
import sys

from . import changes, core, doctor, memory, scan, search

DEFAULT_OPEN = {
    "areas": "Which areas is your work split into, and which folders belong to each?",
    "apart": "Which areas must never see each other?",
    "home": "If you have more than one Mac, which one should be home?",
}
GUARD = """#!/bin/sh
# Written by cyber-lite. This folder is private and has no remote.
echo "cyber-lite: ~/lite is private. Nothing in it gets pushed." >&2
exit 1
"""


def claim():
    """Make the data folder, or stop if something else already uses that name."""
    d = core.data()
    if d.exists() and not (d / ".lite").exists() and any(d.iterdir()):
        raise SystemExit("%s already exists and is not from this kit, so it stays untouched.\n"
                         "Choose another folder: echo \"$HOME/lite-data\" > %s/.data-dir" % (core.tilde(d), core.tilde(core.KIT)))
    core.ensure_private()
    if not (d / ".lite").exists():
        core.write(d / ".lite", "cyber-lite data folder\n")
    if not (d / ".gitignore").exists():
        core.write(d / ".gitignore", "private/\n.DS_Store\n")
    if not (d / ".git").exists():
        core.git_data("init", "-q")
    guard = d / ".git" / "hooks" / "pre-push"
    if (d / ".git").is_dir() and core.read(guard) != GUARD:
        core.write(guard, GUARD, 0o755)
        core.git_data("config", "core.hooksPath", str(guard.parent))


def answers():
    a = core.read_json(core.private() / "answers.json")
    if a is not None and not isinstance(a, dict):
        raise SystemExit("answers.json should hold one JSON object.")
    return a or {}


def put(path, meta, body):
    """Update the top part of a file. Text the user wrote below it stays."""
    old_meta, old_body = core.parse(core.read(path))
    text = core.render(dict(old_meta, **meta), old_body or body)
    if text != core.read(path):
        core.write(path, text)


def file_answers(a, report):
    """Turn the answers into Markdown files. Anything unanswered goes to open.md."""
    if a.get("me"):
        memory.remember(a["me"], name="about-me", type="about")
    for area in a.get("areas") or []:
        paths = ", ".join(core.tilde(os.path.expanduser(p)) for p in area.get("paths", []))
        put(core.data() / "areas" / core.slug(area["name"]) / "area.md",
            {"name": area["name"], "paths": paths, "apart": "yes" if area.get("apart") else "no"}, "# " + area["name"])
    for s in a.get("systems") or []:
        put(core.data() / "systems" / (core.slug(s["name"]) + ".md"),
            {"name": s["name"], "choice": s.get("choice", "link"), "status": s.get("status", "active"),
             "description": core.redact(s.get("description", ""))}, core.redact(s.get("how") or "# " + s["name"]))
    if a.get("home"):
        put(core.data() / "systems" / "home-machine.md",
            {"name": "home machine", "choice": "link", "status": "active",
             "description": "decide later" if a["home"] == "later" else "the %s is home" % a["home"]}, "# Home machine")
    questions = list(a.get("open") or [])
    if not a:
        questions = list(DEFAULT_OPEN.values())
        for key in ("telegram", "knowledge"):
            sec = next((s for s in report["sections"] if s["key"] == key), {"items": []})
            questions += ["What should Claude do with %s: use it, read it, link it or leave it?" % i["name"]
                          for i in sec["items"] if i.get("name")][:5]
    path = core.data() / "open.md"
    if a or not path.exists():
        text = "# Waiting for an answer\n\n" + "".join("- %s\n" % q for q in questions or ["Nothing right now."])
        if text != core.read(path):
            core.write(path, text)


def main(plan_only=False, yes=False):
    claim()
    report = core.read_json(core.private() / "report.json")
    if not report:
        print("Looking at what is already here. This only reads.")
        report = scan.scan()
        scan.save_report(report)
    a = answers()
    todo, blocked = changes.plan()
    print("\nChanges outside %s:\n" % core.tilde(core.data()))
    print(changes.show(todo, blocked) or "None. Everything is already in place.\n")
    print("Inside %s: %d areas, %d systems, %d memories to copy in, the starter lessons, one page per repo, and search."
          % (core.tilde(core.data()), len(a.get("areas") or []), len(a.get("systems") or []), len(a.get("take") or [])))
    if plan_only:
        print("\nNothing has been changed. To go ahead: %s setup --yes" % core.tilde(changes.LITE))
        return 0
    if not yes and todo:
        if not sys.stdin.isatty():
            print("\nNothing has been changed. Add --yes to go ahead.")
            return 1
        if input("\nMake these changes? [y/N] ").strip().lower() not in ("y", "yes"):
            print("Nothing has been changed.")
            return 1
    file_answers(a, report)
    memory.install_starter()
    memory.take(a.get("take") or [])
    memory.import_repos(report)
    memory.build_index()
    core.save("setup %s" % core.VERSION)
    changes.apply(todo)
    print("\nBuilding search. The first time can take a minute.")
    done, left = search.refresh()
    print("Indexed %d files." % done + (" %d left for next time." % left if left else ""))
    core.save("setup %s" % core.VERSION)
    print()
    code = doctor.main()
    print("\nPut everything back at any time: %s undo" % core.tilde(changes.LITE))
    return code
