"""Projects: one page per repo. What to read first, how to check the work, and what must never be done."""
import os
import re
import signal
import subprocess
import tempfile
from pathlib import Path

from . import core, memory, tasks

STATUSES = ("active", "paused", "done")
CHECK_SECONDS = 600
ADDRESS = re.compile(r"\w[\w+.-]*://.+|(?:[^/\s]+@)?[\w.-]+:[^/\s].*")


def clean_remote(url):
    """A clone address with every password or token taken out. "" when that cannot be done safely."""
    url = str(url or "").strip()
    if core.one_line(url) != url:
        return ""
    m = re.match(r"(\w[\w+.-]*)://([^/]*)(.*)", url)
    if m:
        user, host = m.group(2).rpartition("@")[::2]
        if not re.match(r"(?:[\w.-]*|\[[0-9a-fA-F:]+\])(?::\d*)?$", host):
            return ""
        # Only ssh needs the user name. In https it can be a token.
        user = user.split(":")[0] + "@" if user and "ssh" in m.group(1) else ""
        url = "%s://%s%s%s" % (m.group(1), user, host, re.split(r"[?#]", m.group(3))[0])
    elif "@" in url.split("/")[0]:
        user, rest = url.split("/")[0].rpartition("@")[::2]
        url = user.split(":")[0] + "@" + rest + url[len(url.split("/")[0]):]
    return url if core.redact(url) == url else ""


def _read(page):
    meta, body = tasks.fields(core.read(page))
    path = str(core.home() / Path(meta["path"]).expanduser()) if meta.get("path") else ""
    status = meta.get("status", "").lower()
    out = {k: meta.get(k, "") for k in ("description", "read", "check", "never")}
    out.update(id=page.stem, area=page.parent.parent.name, name=meta.get("name") or page.stem, path=path, page=page,
               remote=clean_remote(meta.get("remote")), status=status if status in STATUSES else "active",
               exists=bool(path) and os.path.isdir(path), body=body)
    return out


def projects():
    found = [_read(p) for p in (core.data() / "areas").glob("*/projects/*.md") if not p.name.startswith(".")]
    return sorted(found, key=lambda p: (STATUSES.index(p["status"]), p["area"], p["id"]))


def get(id):
    return tasks.pick(projects(), id, "project")


@core.locked()
def update(id, area=None, **values):
    """Change some lines of a page. A new area moves the page and never writes over another."""
    p = get(id)
    values = {k: str(v).strip() for k, v in values.items() if v is not None}
    if values.get("status", "active") not in STATUSES:
        raise ValueError("Status must be one of: %s." % ", ".join(STATUSES))
    check = values.get("check", "")
    plain = re.sub(r"\$\{?\w+\}?", "$", check)  # a variable is fine, a key is not
    if core.redact(plain) != plain:
        raise ValueError("That check seems to hold a key or password. Keep it in the repo's own settings file instead.")
    if core.one_line(check) != check:
        raise ValueError("The check must be one line. Put longer ones in a script in the repo.")
    values = {k: v if k == "check" else core.redact(v) for k, v in values.items()}
    page, area = p["page"], tasks.area_slug(area) if area else p["area"]
    if area != p["area"]:
        dest = core.data() / "areas" / area / "projects" / page.name
        if dest.exists():
            raise ValueError("%s already has a project called %s, so nothing was moved." % (area, p["id"]))
        dest.parent.mkdir(parents=True, exist_ok=True)
        os.rename(str(page), str(dest))
        page = dest
    core.write(page, tasks.change(core.read(page), values))
    core.save("project: " + p["id"])
    return _read(page)


# Git

def _env():
    """No questions on the terminal, and nothing left over from a git hook that started us."""
    skip = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_PREFIX")
    return dict({k: v for k, v in os.environ.items() if k not in skip}, GIT_TERMINAL_PROMPT="0")


def _git(folder, *args, **kw):
    code, out, err = core.run(["git", "-C", str(folder)] + list(args), timeout=kw.get("timeout", 60), env=_env())
    return code, out.strip(), core.redact(err.strip())


def _clone(remote, path):
    path = Path(path)
    if path.exists() and (not path.is_dir() or any(path.iterdir())):
        raise ValueError("%s is in the way and is not a git repo. Nothing was changed." % core.tilde(path))
    path.parent.mkdir(parents=True, exist_ok=True)
    print("Cloning to %s" % core.tilde(path), flush=True)
    code, _, err = _git(path.parent, "clone", "-q", "--", remote, str(path), timeout=900)
    if code:
        raise ValueError("Could not clone %s: %s" % (remote, err))


def add(where, area="", to=""):
    """Make a page for a repo on this Mac, or clone one first. A repo that has a page keeps it."""
    slug, local = tasks.area_slug(area) if area else "", Path(where).expanduser()
    if local.is_dir():
        path = Path(os.path.abspath(str(local)))
    elif ADDRESS.fullmatch(where.strip()):
        remote = clean_remote(where)
        if not remote:
            raise ValueError("That address holds a password or an odd character. Use the plain one.")
        folders = memory.find_area(slug)["paths"] if slug and slug != "unsorted" else []
        parent = Path(os.path.abspath(str(Path(to).expanduser() if to else folders[0] if folders else Path.cwd())))
        path = parent / (re.sub(r"\.git$", "", re.split(r"[/:]", remote.rstrip("/"))[-1]) or "repo")
        if not (path / ".git").exists():
            near = next(d for d in [parent] + list(parent.parents) if d.is_dir())
            if _git(near, "rev-parse", "--is-inside-work-tree")[1] == "true":
                raise ValueError("%s is inside another repo. Say where to put this one with --to." % core.tilde(parent))
            _clone(remote, path)
        elif clean_remote(_git(path, "config", "--get", "remote.origin.url")[1]) != remote:
            raise ValueError("%s is already there and is a different repo." % core.tilde(path))
    else:
        raise ValueError("%s is neither a folder nor a git address." % core.redact(where))
    if not (path / ".git").exists():
        raise ValueError("%s is not a git repo." % core.tilde(path))
    for p in projects():
        if p["path"] and memory._real(p["path"]) == memory._real(path):
            return dict(p, new=False)
    slug = slug or (memory.area_for(path) or {"slug": "unsorted"})["slug"]
    lines = [x.strip() for x in core.read(path / "README.md")[:6000].splitlines()]
    about = next((x for x in lines if len(x) > 15 and re.match(r"\w", x)), "")
    page = tasks.free_path(slug, "projects", core.slug(path.name))
    core.ensure_private()
    core.write(page, core.render({
        "name": path.name, "path": core.tilde(path), "status": "active",
        "remote": clean_remote(_git(path, "config", "--get", "remote.origin.url")[1]),
        "description": memory._cut(core.redact(about), 300),
        "read": ", ".join(f for f in ("CLAUDE.md", "AGENTS.md", "README.md") if (path / f).exists())}, "# " + path.name))
    core.save("project: add " + page.stem)
    return dict(_read(page), new=True)


def _base(repo, remote):
    """What new work starts from: the default branch, as the remote has it unless the local one is ahead."""
    def there(name):
        return _git(repo, "rev-parse", "-q", "--verify", name + "^{commit}")[0] == 0
    head = _git(repo, "symbolic-ref", "-q", "refs/remotes/%s/HEAD" % remote)[1] if remote else ""
    names = [head[len("refs/remotes/%s/" % remote):]] if head else []
    for name in names + ["main", "master"]:
        far, near = "refs/remotes/%s/%s" % (remote, name), "refs/heads/" + name
        if remote and there(far):
            ahead = there(near) and _git(repo, "merge-base", "--is-ancestor", far, near)[0] == 0
            return near if ahead else far
        if there(near):
            return near
    return "HEAD"


def branch(repo, words):
    """Fetch, then switch to a new branch. Refuses rather than touch work that is not saved."""
    code, state, err = _git(repo, "status", "--porcelain", "--untracked-files=normal")
    if code:
        raise ValueError("Git could not read %s: %s" % (core.tilde(repo), err))
    if state:
        raise ValueError("%s has unsaved changes, so nothing was touched. Commit them first:\n%s"
                         % (core.tilde(repo), core.redact("\n".join(state.split("\n")[:10]))))
    if _git(repo, "rev-parse", "-q", "--verify", "HEAD")[0]:
        raise ValueError("%s has no commits yet. Make the first one, then start." % core.tilde(repo))
    if _git(repo, "symbolic-ref", "-q", "HEAD")[0] and not _git(repo, "for-each-ref", "--count=1", "--contains", "HEAD")[1]:
        raise ValueError("%s has commits that are on no branch. Give them one first: git switch -c NAME" % core.tilde(repo))
    remotes = _git(repo, "remote")[1].split()
    remote = "origin" if "origin" in remotes else remotes[0] if remotes else ""
    if remote:
        code, _, err = _git(repo, "fetch", "-q", remote, timeout=120)
        if code:
            print("Could not fetch, so this starts from what is on this Mac. %s" % err)
    base, stem, n = _base(repo, remote), "lite/" + core.slug(words), 1
    name = stem
    while _git(repo, "show-ref", "--verify", "--quiet", "refs/heads/" + name)[0] == 0:
        n += 1
        name = "%s-%d" % (stem, n)
    code, _, err = _git(repo, "switch", "-q", "--no-overwrite-ignore", "--no-track", "-c", name, base)
    if code:
        raise ValueError("Git would not switch to a new branch: %s" % err)
    return name, re.sub(r"^refs/(heads|remotes)/", "", base)


def check(repo, command):
    """Run the page's check. Returns (exit code, or None when it ran out of time; the end of its output)."""
    with tempfile.TemporaryFile() as out:
        proc = subprocess.Popen(["/bin/sh", "-c", command], cwd=str(repo), env=_env(), stdin=subprocess.DEVNULL,
                                stdout=out, stderr=subprocess.STDOUT, start_new_session=True)
        try:
            code = proc.wait(timeout=CHECK_SECONDS)
        except BaseException as e:  # also on Ctrl-C: stop it and everything it started
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                pass
            proc.wait()
            if not isinstance(e, subprocess.TimeoutExpired):
                raise
            code = None
        size = out.seek(0, 2)
        out.seek(max(0, size - 16000))
        text = out.read().decode("utf-8", "replace")
    if size > 16000:
        text = text.partition("\n")[2]  # the first line is cut, and could hold half a key
    return code, "\n".join(core.redact(text).rstrip().split("\n")[-30:])


def start(id, words):
    """From nothing to a branch with a known state, and a task to go with it. True unless the check failed."""
    p, words = get(id), " ".join(words.split())
    if not words:
        raise ValueError("Say what you are going to do: lite project start %s WORDS" % p["id"])
    if not p["path"]:
        raise ValueError("The page of %s has no path." % p["id"])
    if not (Path(p["path"]) / ".git").exists():
        if not p["remote"]:
            raise ValueError("%s is not a git repo, and its page has no clone address under remote." % core.tilde(p["path"]))
        _clone(p["remote"], p["path"])
    name, base = branch(p["path"], words)
    print("%s\nNew branch %s, from %s." % (core.tilde(p["path"]), name, base))
    print("Read first: %s" % (core.redact(p["read"]) or "nothing listed"))
    if p["never"]:
        print("Never: %s" % core.redact(p["never"]))
    result = "No check is set. To set one: lite project set %s --check COMMAND" % p["id"]
    code = 0
    if p["check"]:
        print("Running the check: %s" % core.redact(p["check"]), flush=True)
        code, text = check(p["path"], p["check"])
        if text:
            print(text)
        result = "Check passed." if code == 0 else "Check failed: " + (
            "it ran longer than %d minutes and was stopped." % (CHECK_SECONDS // 60) if code is None else "exit code %d." % code)
    print(result)
    t = tasks.add(words, project=tasks.ref(p), area=p["area"])
    t = tasks.set_status(tasks.ref(t), "active", "Branch %s, from %s. %s" % (name, base, result if p["check"] else "No check is set."))
    print("\nTask started:\n" + tasks.line(t))
    return code == 0


# The command

def line(p):
    where = core.tilde(p["path"]) if p["path"] else "no path"
    return core.redact("%-7s %s  (%s)\n        %s%s" % (p["status"], p["id"], p["area"], where, "" if p["exists"] else ", not on this Mac"))


def add_parser(sub):
    parser = sub.add_parser("project", help="list your projects, or start work on one")
    act = parser.add_subparsers(dest="action", metavar="ACTION")
    act.add_parser("list", help="every project")
    act.add_parser("show", help="everything about one project").add_argument("id")
    s = act.add_parser("set", help="change its page")
    s.add_argument("id")
    for f, text in (("read", "files to read first, with commas"), ("check", "one command that tests the work"),
                    ("never", "what must never be done"), ("area", "move it to this area"), ("description", "what it is")):
        s.add_argument("--" + f, help=text)
    s.add_argument("--status", choices=STATUSES)
    s = act.add_parser("add", help="add a repo on this Mac, or clone one")
    s.add_argument("where", metavar="PATH_OR_GIT_ADDRESS")
    s.add_argument("--area", default="")
    s.add_argument("--to", default="", metavar="FOLDER", help="clone into this folder")
    s = act.add_parser("start", help="new branch, run the check, start a task")
    s.add_argument("id")
    s.add_argument("words", nargs="+")


def main(args):
    try:
        return _main(args)
    except (ValueError, OSError) as e:
        print(e)
        return 1


def _main(args):
    action, area = args.action or "list", tasks.here()
    found = tasks.visible(projects(), area)
    if action == "list":
        print("\n".join(line(p) for p in found) or "No projects yet. To add one: lite project add FOLDER")
        return 0
    if action == "add":
        p = add(args.where, args.area, args.to)
        print(("Added:\n" if p["new"] else "Already there:\n") + line(p))
        return 0
    p = tasks.pick(found, args.id, "project")
    if action == "start":
        return 0 if start(tasks.ref(p), " ".join(args.words)) else 1
    if action == "set":
        given = {k: getattr(args, k) for k in ("read", "check", "never", "status", "area", "description")
                 if getattr(args, k) is not None}
        if not given:
            raise ValueError("Say what to change: --read, --check, --never, --status, --area or --description.")
        p = update(tasks.ref(p), **given)
    print(line(p))
    for label, key in (("What it is", "description"), ("Clone address", "remote"), ("Read first", "read"),
                       ("Check", "check"), ("Never", "never")):
        if p[key]:
            print("%s: %s" % (label, core.redact(p[key])))
    if action == "show":
        for t in tasks.visible(tasks.tasks(), area):
            if t["project"] == p["id"]:
                print(tasks.line(t))
        print(core.tilde(p["page"]))
    return 0
