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
    if (d / ".git").is_dir() and (
            core.read(guard) != GUARD or str(guard.parent) not in core.read(d / ".git" / "config")):
        core.write(guard, GUARD, 0o755)
        core.git_data("config", "core.hooksPath", str(guard.parent))


def answers():
    """What the user decided, checked. A mistake stops here, before anything is written."""
    path = core.private() / "answers.json"
    if not path.exists():
        return {}
    a, wrong = core.read_json(path), []
    if not isinstance(a, dict):
        raise SystemExit("%s is not a valid JSON object. Nothing was changed." % core.tilde(path))

    def check(ok, text):
        if not ok:
            wrong.append(text)
        return ok

    def texts(v):
        return isinstance(v, list) and all(isinstance(x, str) and x.strip() for x in v)
    for key in ("open", "take"):
        check(texts(a.get(key) or []), '"%s" should be a list of texts' % key)
    for key in ("me", "home"):
        check(isinstance(a.get(key) or "", str), '"%s" should be text' % key)
    for key in ("areas", "systems"):
        a[key] = a.get(key) or []
        if not check(isinstance(a[key], list) and all(isinstance(x, dict) for x in a[key]), '"%s" should be a list of objects' % key):
            a[key] = []
        a[key] = [{k: v for k, v in x.items() if v is not None} for x in a[key]]
        a[key] = [x for x in a[key] if check(isinstance(x.get("name"), str) and x["name"].strip(), 'every entry in "%s" needs a name' % key)]
        for x in a[key]:
            x["name"] = " ".join(x["name"].split())
        slugs = [core.slug(x["name"]) for x in a[key]]
        check(len(set(slugs)) == len(slugs), 'two entries in "%s" have nearly the same name' % key)
    for x in a["areas"]:
        paths = x.setdefault("paths", [])
        if check(texts(paths), 'the folders of "%s" should be a list' % x["name"]):
            check(not any("," in p for p in paths), 'a folder of "%s" has a comma in its name, which is not supported' % x["name"])
            check(not any(os.path.realpath(os.path.expanduser(p)) in ("/", os.path.realpath(str(core.home()))) for p in paths),
                  '"%s" cannot be your whole home folder' % x["name"])
        check(isinstance(x.get("apart", False), bool), '"apart" of "%s" should be true or false' % x["name"])
    for x in a["systems"]:
        if x.get("choice") == "retired":
            x.update(choice="leave", status="retired")
        check(x.get("choice", "link") in ("use", "read", "link", "leave"), 'choice of "%s" should be use, read, link or leave' % x["name"])
        check(x.get("status", "active") in ("active", "retired"), 'status of "%s" should be active or retired' % x["name"])
        check(all(isinstance(x.get(k, ""), str) for k in ("description", "how", "area")), '"%s" has something that should be text' % x["name"])
        check(not x.get("area") or core.slug(str(x["area"])) in [core.slug(y["name"]) for y in a["areas"]],
              'the area of "%s" is not in "areas"' % x["name"])
    if wrong:
        raise SystemExit("answers.json needs fixing. Nothing was changed.\n- " + "\n- ".join(wrong))
    return a


def put(path, meta, body, replace=False):
    """Update the top part of a file. Text the user wrote below it stays, unless the answer itself changed."""
    old_meta, old_body = core.parse(core.read(path))
    text = core.render(dict(old_meta, **meta), body if replace else old_body or body)
    if text != core.read(path):
        core.write(path, text)


def file_answers(a, report):
    """Turn the answers into Markdown files. Anything unanswered goes to open.md."""
    before = core.read_json(core.private() / "answers-applied.json", {})

    def same(kind, entry, path):
        """Already filed and not changed since, so edits made by hand in the file stay."""
        return path.exists() and entry in (before.get(kind) or [])
    if a.get("me") and not (a["me"] == before.get("me") and (core.data() / "memory" / "about-me.md").exists()):
        memory.remember(a["me"], name="about-me", type="about")
    for area in a.get("areas") or []:
        paths = ", ".join(core.tilde(os.path.expanduser(p)) for p in area.get("paths", []))
        folder = core.data() / "areas" / core.slug(area["name"])
        if same("areas", area, folder / "area.md"):
            continue
        old = core.data() / "areas" / core.slug(str(area.get("was") or area["name"]))
        if old != folder and old.exists() and not folder.exists():
            os.rename(str(old), str(folder))
        meta = core.parse(core.read(folder / "area.md"))[0]
        now = {p.strip() for p in paths.split(",")}
        gone = {p.strip() for k in ("was", "paths") for p in meta.get(k, "").split(",") if p.strip()} - now
        put(folder / "area.md", {"name": area["name"], "paths": paths, "was": ", ".join(sorted(gone)),
                                 "apart": "yes" if area.get("apart") else "no"}, "# " + area["name"])
    for s in a.get("systems") or []:
        if same("systems", s, core.data() / "systems" / (core.slug(s["name"]) + ".md")):
            continue
        put(core.data() / "systems" / (core.slug(s["name"]) + ".md"),
            {"name": s["name"], "choice": s.get("choice", "link"), "status": s.get("status", "active"),
             "area": s.get("area", ""), "description": core.redact(s.get("description", ""))},
            core.redact(s.get("how") or "# " + s["name"]),
            replace=bool(s.get("how")) and s["how"] != {x.get("name"): x.get("how") for x in before.get("systems") or []}.get(s["name"]))
    if a:
        core.write_json(core.private() / "answers-applied.json", a)
        for kind in ("areas", "systems"):
            kept = {core.slug(x["name"]) for x in a[kind]} | {"unsorted", "home-machine"}
            for p in sorted((core.data() / kind).glob("*")):
                if p.stem not in kept and not p.name.startswith("."):
                    print("Still there, though not in the answers: %s. Delete it if you no longer want it." % core.tilde(p))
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
    if not path.exists() or (a and a.get("open") != before.get("open")):
        text = "# Waiting for an answer\n\n" + "".join("- %s\n" % core.redact(q) for q in questions or ["Nothing right now."])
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
    core.save("before setup")
    file_answers(a, report)
    memory.install_starter()
    memory.take(a.get("take") or [])
    memory.separate()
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
