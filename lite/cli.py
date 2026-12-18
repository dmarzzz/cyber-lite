"""The lite command."""
import argparse
import os
import re
import sys

from . import core


def version_key(tag):
    return tuple(int(n) for n in re.findall(r"\d+", tag))


def update():
    """Move the kit to the newest release, then show what it would change."""
    def git(*a):
        return core.run(["git", "-C", str(core.KIT)] + list(a), timeout=60)
    if git("status", "--porcelain")[1].strip():
        print("The kit folder has local edits, so it was not updated: %s" % core.tilde(core.KIT))
        return 1
    code, _, err = git("fetch", "-q", "--tags", "origin")
    if code:
        print("Could not reach GitHub: %s" % core.redact(err.strip()))
        return 1
    tags = [t for t in git("tag", "-l", "v*")[1].split() if re.match(r"^v\d+\.\d+\.\d+$", t)]
    new = max(tags, key=version_key) if tags else "v0"
    if version_key(new) <= version_key(core.VERSION):
        print("You have the newest version, %s." % core.VERSION)
        return 0
    code, _, err = git("merge", "-q", "--ff-only", new)
    if code:
        print("Could not update: %s" % err.strip())
        return 1
    print("Updated from %s to %s.\n" % (core.VERSION, new[1:]))
    for part in re.split(r"(?m)^(?=## )", core.read(core.KIT / "CHANGELOG.md"))[1:]:
        if version_key(part.split("\n")[0]) > version_key(core.VERSION):
            print(part.strip() + "\n")
    sys.stdout.flush()
    os.execv(sys.executable, [sys.executable, str(core.KIT / "bin" / "lite"), "setup"])


def main(argv=None):
    p = argparse.ArgumentParser(prog="lite", description="Claude Code that remembers how you work.")
    p.add_argument("--version", action="version", version=core.VERSION)
    sub = p.add_subparsers(dest="cmd", metavar="COMMAND")
    s = sub.add_parser("scan", help="look at what is already on this Mac. Changes nothing")
    s.add_argument("--allow", action="append", default=[], metavar="FOLDER", help="also look in this folder, such as Documents")
    s = sub.add_parser("setup", help="show every change, ask once, then apply")
    s.add_argument("--plan", action="store_true", help="only show the changes")
    s.add_argument("--yes", action="store_true", help="apply without asking")
    s = sub.add_parser("doctor", help="check that everything works")
    s.add_argument("--prove", action="store_true", help="also ask a fresh Claude session in each account what it knows")
    s = sub.add_parser("remember", help="save one fact or correction")
    s.add_argument("text", nargs="+")
    for f in ("why", "how", "name", "area"):
        s.add_argument("--" + f, default="")
    s.add_argument("--type", default="correction", choices=["about", "correction", "fact", "lesson"])
    for name, text in (("search", "search memory, projects and past sessions"),
                       ("search-all", "the same, with areas that are kept apart. Claude has to ask before using it")):
        s = sub.add_parser(name, help=text)
        s.add_argument("words", nargs="+")
        s.add_argument("--kind", choices=["memory", "task", "project", "system", "session", "claude-memory", "instructions"])
        s.add_argument("--limit", type=int, default=8)
    s = sub.add_parser("import", help="list Claude's own memories from every account, or copy some in")
    s.add_argument("--take", default="", metavar="ID,ID")
    s.add_argument("--all", action="store_true", help="also list those from areas kept apart")
    sub.add_parser("undo", help="put every file back as it was")
    sub.add_parser("update", help="get the newest version")
    from . import backup, page, projects, tasks
    for part in (tasks, projects, page, backup):
        part.add_parser(sub)
    sub.add_parser("hook")
    sub.add_parser("guard")
    a = p.parse_args(argv)
    if not a.cmd:
        p.print_help()
        return 0
    if a.cmd == "hook":
        from . import hook
        return hook.main()
    if a.cmd == "guard":
        from . import guard
        return guard.main()
    if a.cmd == "update":
        return update()
    from . import changes, doctor, memory, scan, search, setup
    if a.cmd == "doctor":
        return doctor.main(a.prove)
    if a.cmd == "setup":
        return setup.main(a.plan, a.yes)
    if a.cmd == "undo":
        said = changes.undo()
        for line in said or ["There was nothing to undo."]:
            print(line)
        if said:
            print("Your notes are still in %s. Delete that folder if you do not want them." % core.tilde(core.data()))
        return 1 if any(l.startswith("could not") for l in said) else 0
    if a.cmd == "backup":  # before claim(), so a restore on a new Mac finds the data folder still empty
        return backup.main(a)
    setup.claim()
    parts = {"task": tasks, "project": projects, "page": page}
    if a.cmd in parts:
        return parts[a.cmd].main(a)
    if a.cmd == "scan":
        report = scan.scan(a.allow)
        scan.save_report(report)
        print(scan.to_markdown(report))
        print("Saved to %s/report.md. Nothing else was changed." % core.tilde(core.private()))
    elif a.cmd == "remember":
        here = memory.area_for(os.getcwd())
        if here and here["apart"] and not a.area and a.type != "about":
            a.area = here["slug"]  # said inside an area that is kept apart, so it stays there
        try:
            path = memory.remember(" ".join(a.text), a.why, a.how, a.name, a.type, a.area)
        except ValueError as e:
            print(e)
            return 1
        print("Saved to %s" % core.tilde(path))
    elif a.cmd == "import":
        if a.take:
            print("Copied %d. The originals stay where they are." % memory.take([i for i in a.take.split(",") if i]))
            memory.build_index()
            core.save("import memories")
        else:
            here = memory.area_for(os.getcwd())
            apart = {x["slug"] for x in memory.areas() if x["apart"]} - {here["slug"] if here else ""}
            found = memory.candidates()
            shown = [c for c in found if a.all or c["area"] not in apart]
            if len(shown) < len(found):
                print("%d from areas kept apart are not listed. See them with --all." % (len(found) - len(shown)))
            for c in shown:
                print("%s  %s%s\n    %s  (%s)" % (c["id"], core.redact(c["name"]), "  [area: %s]" % c["area"] if c["area"] else "",
                                                 core.redact(c["description"]), core.tilde(c["path"])))
    elif a.cmd in ("search", "search-all"):
        _, left = search.refresh(budget=10)
        hits = search.search(" ".join(a.words), a.limit, memory.area_for(os.getcwd()), a.cmd == "search-all", a.kind)
        for h in hits:
            print("[%s] %s  %s\n  %s\n  %s\n" % (h["kind"], h["title"], (h["when"] or "")[:10],
                                                " ".join(h["snippet"].split()), core.tilde(h["path"])))
        if not hits:
            print("Nothing found.")
        if left:
            print("%d files are not indexed yet. Search again to continue." % left)
    return 0
