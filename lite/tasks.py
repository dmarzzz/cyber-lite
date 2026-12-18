"""Tasks: one Markdown file each, in the area they belong to."""
import os
import re
import time

from . import core, memory

STATUSES = ("active", "blocked", "open", "done")  # also the order they are listed in
NAME_LIMIT = 80
STAMP = r"- \d{4}-\d\d-\d\d \d\d:\d\d: "
NOTES = re.compile(r"(?:\A|(?<=\n))## Notes\n+(?=%s)" % STAMP)
FRONT = re.compile(r"\A---\n(.*?)\n---(?:\n|\Z)", re.S)


# Shared with projects.py

def fields(text):
    """Like core.parse, but a value such as `make ARGS="a b"` keeps its own quotes."""
    meta, body = core.parse(text)
    front = FRONT.match(text)
    for key, value in re.findall(r"(?m)^\s*([\w-]+):[ \t]*(\S.*)$", front.group(1) if front else ""):
        value = value.strip()
        if len(value) > 1 and value[0] == value[-1] and value[0] in "\"'" and value[0] not in value[1:-1]:
            value = value[1:-1]
        meta[key] = value
    return meta, body


def change(text, values):
    """Set some frontmatter lines and leave the rest of the file as it was. An empty value removes its line."""
    front = FRONT.match(text)
    lines = front.group(1).split("\n") if front else []
    rest = text[front.end():] if front else "\n" + text
    for key, value in values.items():
        value = core.one_line(re.sub(r"\s*\n\s*", " ", str(value or "")))
        if len(value) > 1 and value[0] == value[-1] and value[0] in "\"'":
            quote = "'" if value[0] == '"' else '"'
            value = quote + value + quote if quote not in value else value
        at = [i for i, line in enumerate(lines) if line.startswith(key + ":")]
        lines = [line for i, line in enumerate(lines) if i not in at]
        if value:
            lines.insert(at[0] if at else len(lines), "%s: %s" % (key, value))
    return "---\n" + "\n".join(lines) + "\n---\n" + rest


def area_slug(area):
    return "unsorted" if area == "unsorted" else memory.find_area(area)["slug"]


def here():
    """The area of the folder this runs in, or None."""
    try:
        return memory.area_for(os.getcwd())
    except OSError:
        return None


def visible(items, area):
    """What may be shown inside an area. An area kept apart shows only itself, and nobody else shows it."""
    if area is None:
        return items
    if area["apart"]:
        return [i for i in items if i["area"] == area["slug"]]
    apart = {a["slug"] for a in memory.areas() if a["apart"]}
    return [i for i in items if i["area"] not in apart]


def pick(items, id, what):
    """The one item with this id, area/id, or the start of either."""
    id = str(id or "").strip().lower()

    def names(i):
        return i["id"].lower(), ref(i).lower()
    hits = [i for i in items if id in names(i)] or [i for i in items if id and any(n.startswith(id) for n in names(i))]
    if len(hits) == 1:
        return hits[0]
    if hits:
        raise ValueError("%s fits more than one %s: %s" % (id, what, ", ".join(ref(i) for i in hits[:6])))
    raise ValueError("No %s called %s here. To see them: lite %s list" % (what, core.redact(id) or "that", what))


def ref(item):
    return "%s/%s" % (item["area"], item["id"])


def free_path(area, kind, base):
    """A file name no area uses yet, so a short id stays enough."""
    root, n, name = core.data() / "areas", 1, base
    while any(root.glob("*/%s/%s.md" % (kind, name))):
        n += 1
        name = "%s-%d" % (base, n)
    return root / area / kind / (name + ".md")


# Tasks

def _read(path):
    meta, text = fields(core.read(path))
    cut = NOTES.search(text)
    notes = []
    for line in text[cut.end():].split("\n") if cut else []:
        if re.match(STAMP, line):
            notes.append(line[2:].strip())
        elif line.strip():
            notes[-1] += " " + line.strip()
    status = meta.get("status", "").lower()
    task = {k: meta.get(k, "") for k in ("project", "due", "created", "updated")}
    task.update(id=path.stem, area=path.parent.parent.name, name=meta.get("name") or path.stem, notes=notes, path=path,
                status=status if status in STATUSES else "open", body=(text[:cut.start()] if cut else text).strip())
    return task


def tasks(area=None, done=False):
    found = [_read(p) for p in (core.data() / "areas").glob("*/tasks/*.md") if not p.name.startswith(".")]
    if area:
        slug = area_slug(area)
        found = [t for t in found if t["area"] == slug]
    left = sorted((t for t in found if t["status"] != "done"),
                  key=lambda t: (STATUSES.index(t["status"]), t["due"] or "9999", t["created"], t["id"]))
    over = sorted((t for t in found if t["status"] == "done"), key=lambda t: t["updated"], reverse=True)
    return left + (over if done else [])


def get(id):
    return pick(tasks(done=True), id, "task")


def _date(due):
    due = str(due or "").strip()
    try:
        return time.strftime("%Y-%m-%d", time.strptime(due, "%Y-%m-%d")) if due else ""
    except ValueError:
        raise ValueError("The due date must look like 2026-01-31, not %s." % core.redact(due))


def _split(name, body):
    """A short name, and a body that holds the full text when the name had to be cut."""
    full, body = core.redact(str(name or "").strip()), core.redact(str(body or "").strip())
    if not full:
        raise ValueError("A task needs a name.")
    line = " ".join(full.split("\n")[0].split())
    if len(line) > NAME_LIMIT:
        first = re.split(r"(?<=\w)[.:;,!?] ", line)[0]
        line = first if 10 <= len(first) <= NAME_LIMIT else memory._cut(line, NAME_LIMIT)
    if line != " ".join(full.split()) and full not in body:
        body = (full + "\n\n" + body).strip()
    return line, body


def _write(path, text, message):
    core.ensure_private()
    core.write(path, text.rstrip() + "\n")
    core.save("task: " + message)
    return _read(path)


def _update(task, values, note=""):
    text = change(core.read(task["path"]), dict(values, updated=time.strftime("%Y-%m-%d %H:%M:%S"))).rstrip() + "\n"
    note = " ".join(core.redact(str(note or "")).split())
    if note:
        text += ("" if NOTES.search(fields(text)[1]) else "\n## Notes\n\n") + "- %s: %s\n" % (time.strftime("%Y-%m-%d %H:%M"), note)
    return _write(task["path"], text, task["id"])


def _project(id, area="", among=None):
    from . import projects
    found = projects.projects() if among is None else among
    return pick([p for p in found if p["id"] == id and p["area"] == area] or found, id, "project")


@core.locked()
def add(name, body="", project="", area="", due=""):
    """Make a task. One with the same name that is not done yet is returned instead, with "new" False."""
    name, body = _split(name, body)
    due, area = _date(due), area_slug(area) if area else ""
    page = _project(project, area) if project else None
    if not area:
        area = page["area"] if page else (here() or {"slug": "unsorted"})["slug"]
    project = page["id"] if page else ""
    for t in tasks(area):
        # A cut name can fit two different tasks, so then the text has to match as well.
        if t["name"].casefold() == name.casefold() and (not name.endswith("...") or body in t["body"]):
            extra = {k: v for k, v in (("project", project), ("due", due)) if v and not t[k]}
            news = body if body and body not in t["body"] and not any(" ".join(body.split()) in n for n in t["notes"]) else ""
            return dict(_update(t, extra, news) if extra or news else t, new=False)
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    text = change("\n" + body, {"name": name, "project": project, "status": "open", "due": due, "created": now, "updated": now})
    path = free_path(area, "tasks", core.slug(name))
    return dict(_write(path, text, "add " + path.stem), new=True)


@core.locked()
def set_status(id, status, note=""):
    if status not in STATUSES:
        raise ValueError("Status must be one of: %s." % ", ".join(STATUSES))
    return _update(get(id), {"status": status}, note)


@core.locked()
def edit(id, name=None, body=None, due=None, project=None, area=None):
    """Change what is given. An empty text clears it. A new area moves the file and never writes over another."""
    task, values = get(id), {}
    area = area_slug(area) if area else task["area"]
    if name is not None:
        values["name"], full = _split(name, task["body"] if body is None else body)
        body = full if full != task["body"] else body
    if due is not None:
        values["due"] = _date(due)
    if project is not None:
        values["project"] = _project(project, area)["id"] if project else ""
    if body is not None:
        text = core.read(task["path"])
        front = FRONT.match(text)
        rest = text[front.end():] if front else text
        cut = NOTES.search(rest)
        core.write(task["path"], (front.group(0) if front else "") + "\n" + core.redact(body.strip()) + "\n"
                   + ("\n" + rest[cut.start():] if cut else ""))
    if area != task["area"]:
        dest = core.data() / "areas" / area / "tasks" / task["path"].name
        if dest.exists():
            dest = free_path(area, "tasks", task["id"])
        dest.parent.mkdir(parents=True, exist_ok=True)
        os.rename(str(task["path"]), str(dest))
        task = _read(dest)
    return _update(task, values)


# The command

def line(t):
    extra = [t["area"] + (", " + t["project"] if t["project"] else "")] + (["due " + t["due"]] if t["due"] else [])
    return core.redact("%-8s %s\n         %s  (%s)" % (t["status"], t["name"], t["id"], ", ".join(extra)))


def add_parser(sub):
    p = sub.add_parser("task", help="add, list, start, stop and finish tasks")
    act = p.add_subparsers(dest="action", metavar="ACTION")
    s = act.add_parser("add", help="add a task: a short name, with the detail in --body")
    s.add_argument("name", nargs="+")
    for f in ("body", "project", "area", "due"):
        s.add_argument("--" + f, default="")
    s = act.add_parser("list", help="what is left to do")
    s.add_argument("--area", default="")
    s.add_argument("--all", action="store_true", help="finished ones too")
    for name, text in (("show", "everything about one task"), ("start", "mark it as being worked on"),
                       ("stop", "put it down, with a note for whoever picks it up"), ("block", "it waits on something"),
                       ("done", "finish it"), ("edit", "change it")):
        s = act.add_parser(name, help=text)
        s.add_argument("id")
        if name in ("stop", "block", "done"):
            s.add_argument("--note", default="", required=name != "done",
                           help="where it stands and what is next" if name == "stop" else "a line to keep with it")
        if name == "edit":
            for f in ("name", "body", "due", "project", "area"):
                s.add_argument("--" + f)


def main(args):
    try:
        return _main(args)
    except ValueError as e:
        print(e)
        return 1


def _main(args):
    action, area = args.action or "list", here()
    if action == "add":
        if args.project:
            from . import projects
            args.project = ref(_project(args.project, args.area, visible(projects.projects(), area)))
        t = add(" ".join(args.name), args.body, args.project, args.area, args.due)
        print(("Added:\n" if t["new"] else "Already on the list:\n") + line(t))
        return 0
    if action == "list":
        want = area_slug(args.area) if getattr(args, "area", "") else None
        if want and not visible([{"area": want}], area):
            raise ValueError("Areas that are kept apart do not mix. Run this from a folder of %s, or outside every area." % want)
        found = visible(tasks(want, getattr(args, "all", False)), area)
        print("\n".join(line(t) for t in found) or "No open tasks.")
        return 0
    t = pick(visible(tasks(done=True), area), args.id, "task")
    if action == "show":
        print(line(t))
        for part in (t["body"], "\n".join("- " + n for n in t["notes"])):
            if part:
                print("\n" + core.redact(part))
        print("\n" + core.tilde(t["path"]))
        return 0
    if action == "edit":
        given = {k: getattr(args, k) for k in ("name", "body", "due", "project", "area") if getattr(args, k) is not None}
        if not given:
            raise ValueError("Say what to change: --name, --body, --due, --project or --area.")
        if given.get("project"):
            from . import projects
            given["project"] = ref(_project(given["project"], t["area"], visible(projects.projects(), area)))
        t = edit(ref(t), **given)
    else:
        # Stopping only puts down what was being worked on. A blocked or finished task stays that way.
        stopped = "open" if t["status"] == "active" else t["status"]
        status = {"start": "active", "stop": stopped, "block": "blocked", "done": "done"}[action]
        t = set_status(ref(t), status, getattr(args, "note", ""))
    print(line(t))
    return 0
