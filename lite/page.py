"""lite page: one local page with everything going on, in every area. Read only, and only this Mac can open it."""
import base64
import hashlib
import hmac
import html
import importlib
import os
import re
import secrets
import socketserver
import time
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import date, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlencode, urlsplit

from . import core, memory, search

PORT = 47800
STATES = (("active", "Active"), ("blocked", "Blocked"), ("open", "Next"), ("done", "Done"))
STYLE = """
:root{color-scheme:light dark;--bg:#fff;--ink:#1c1f21;--soft:#5d666b;--line:#dde1e3;--link:#0a5f8a;--you:#ab3a08}
@media(prefers-color-scheme:dark){:root{--bg:#15181a;--ink:#e4e7e8;--soft:#9aa4a9;--line:#31383c;--link:#7cc0e4;--you:#f2996b}}
*{box-sizing:border-box}
body{margin:0 auto;padding:20px clamp(16px,2.5vw,40px) 48px;max-width:1900px;background:var(--bg);color:var(--ink);
font:15px/1.45 system-ui,-apple-system,sans-serif;overflow-wrap:anywhere}
a{color:var(--link);text-decoration:none}a:hover{text-decoration:underline}
:focus-visible{outline:2px solid var(--link);outline-offset:2px}
h1{font-size:22px;line-height:1.25;margin:0}h2{font-size:19px;line-height:1.3;margin:0}
h3{font-size:13px;font-weight:600;color:var(--soft);margin:18px 0 4px}p{margin:4px 0}
header{display:flex;flex-wrap:wrap;gap:12px 32px;align-items:end;justify-content:space-between;margin-bottom:20px}
form{display:flex;flex-wrap:wrap;gap:4px 8px;flex:0 1 420px}label{flex:1 0 100%;font-size:13px;color:var(--soft)}
input,button{font:inherit;color:inherit;background:var(--bg);border:1px solid var(--soft);border-radius:4px;padding:6px 10px}
input[type=search]{flex:1;min-width:0}
.areas{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,340px),1fr));gap:36px 40px;margin:28px 0 36px}
.areas>section{border-top:2px solid var(--ink);padding-top:10px;min-width:0}
.soft{color:var(--soft);font-size:13px}.you{color:var(--you);font-weight:600}
ul{list-style:none;margin:0;padding:0}li{padding:6px 0;border-top:1px solid var(--line)}li:first-child{border-top:0}
li p{margin:1px 0;font-size:13px}
table{border-collapse:collapse;width:100%}th{font-size:13px;font-weight:400;color:var(--soft);text-align:left}
th,td{padding:5px 12px 5px 0;vertical-align:top;border-top:1px solid var(--line)}tr:first-child th{border-top:0}
th+th,td+td{font-size:13px;width:1%;white-space:nowrap}th:last-child,td:last-child{padding-right:0}td:first-child{min-width:140px}
dl{display:grid;grid-template-columns:max-content 1fr;gap:4px 16px;margin:8px 0}dt{color:var(--soft)}dd{margin:0;min-width:0}
.text{white-space:pre-wrap;font:inherit;margin:20px 0 0;padding-top:16px;border-top:1px solid var(--line)}
.text+p{margin-top:16px}.text,.read{max-width:80ch}summary{cursor:pointer;margin-top:18px;color:var(--link)}
"""
HEADERS = {
    "Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-store", "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY", "Cross-Origin-Resource-Policy": "same-origin",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Content-Security-Policy": "default-src 'none'; style-src 'sha256-%s'; form-action 'self'; base-uri 'none'; "
                               "frame-ancestors 'none'" % base64.b64encode(hashlib.sha256(STYLE.encode()).digest()).decode()}


# Small pieces of HTML. Everything that comes from a file goes through e() or link().

def e(text):
    return html.escape(core.redact(str(text)))


def link(text, *parts):
    return '<a href="/%s">%s</a>' % ("/".join(quote(p, safe="") for p in parts), e(text))


def count(n, word):
    return "%d %s%s" % (n, word, "" if n == 1 else "s")


def ago(when):
    """A time as words. Takes seconds, or text like 2026-01-02 15:04."""
    if isinstance(when, str):
        try:
            when = datetime.strptime(when[:16].replace("T", " "), "%Y-%m-%d %H:%M").timestamp()
        except ValueError:
            return when
    s = time.time() - when
    for size, word in ((86400, "day"), (3600, "hour"), (60, "minute")):
        if s >= size:
            return count(int(s // size), word) + " ago" if s < 60 * 86400 else time.strftime("%d %b %Y", time.localtime(when))
    return "just now"


def late(task):
    return task["status"] != "done" and re.match(r"\d{4}-\d\d-\d\d$", task.get("due") or "") and \
        task["due"] < date.today().isoformat()


def due(task):
    try:
        day = datetime.strptime(task.get("due") or "", "%Y-%m-%d").date()
    except ValueError:
        return e(task.get("due") or "none")
    n, text = (day - date.today()).days, "%d %s" % (day.day, day.strftime("%b %Y"))
    if task["status"] == "done":
        return text
    if n < 0:
        return '<span class="you">%s, %s late</span>' % (text, count(-n, "day"))
    return text + (", today" if n == 0 else ", tomorrow" if n == 1 else ", in " + count(n, "day"))


# What there is to show

def load():
    """Everything the page needs. A part that cannot be read is named in "broken", never shown as empty."""
    broken = []

    def part(what, module, work, empty):
        try:
            return work(importlib.import_module("lite." + module))
        except Exception as problem:
            broken.append("Could not read %s: %s" % (what, problem))
            return empty
    tasks = part("tasks", "tasks", lambda m: m.tasks(done=True), [])
    projects = part("projects", "projects", lambda m: m.projects(), [])
    areas = part("areas", "memory", lambda m: m.areas(), [])
    extra = {x["area"] for x in tasks + projects} - {a["slug"] for a in areas}
    areas += [{"slug": s, "name": s.capitalize(), "paths": [], "apart": False} for s in sorted(extra)]
    for a in areas:
        a["tasks"] = [t for t in tasks if t["area"] == a["slug"]]
        a["projects"] = [p for p in projects if p["area"] == a["slug"]]
    areas.sort(key=lambda a: (not a["tasks"] and not a["projects"], a["slug"] == "unsorted"))
    return {"areas": areas, "tasks": tasks, "projects": projects, "broken": broken, "part": part,
            "questions": [l[2:] for l in core.read(core.data() / "open.md").splitlines()
                          if l.startswith("- ") and "Nothing right now" not in l]}


_pool, _facts, _running = ThreadPoolExecutor(12), {}, {}


def _look(path):
    """Last commit and unsaved changes of one repo. Takes no locks and runs no program named in the repo's settings."""
    if not (Path(path) / ".git").exists():
        return {"note": "not a git folder"}
    env = dict(os.environ, GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0", GIT_NO_LAZY_FETCH="1")
    git = ["git", "-C", path, "-c", "core.fsmonitor=false", "-c", "log.showSignature=false"]
    code, status, _ = core.run(git + ["status", "--porcelain"], timeout=4, env=env)
    if code:
        return {"note": "too slow to check" if code == 124 else "git could not read it"}
    commit = core.run(git + ["log", "-1", "--format=%ct %s"], timeout=2, env=env)[1].strip().partition(" ")
    return {"unsaved": len(status.splitlines()), "last": int(commit[0] or 0), "subject": commit[2]}


def git_facts(projects):
    """Fill in p["git"]. Waits half a second at most. Slow repos finish in the background for the next view."""
    paths = {str(Path(str(p["path"])).expanduser()) for p in projects if p["exists"]}

    def job(path):
        try:
            _facts[path] = (time.time(), _look(path))
        except Exception:
            _facts[path] = (time.time(), {"note": "git could not read it"})
        finally:
            _running.pop(path, None)
    for path in paths:
        if path not in _running and time.time() - _facts.get(path, (0,))[0] > 15:
            _running[path] = None  # set before the job starts, so the job can always clear it
            _running[path] = _pool.submit(job, path)
    wait([f for f in [_running.get(p) for p in paths] if f], timeout=0.5)
    for p in projects:
        p["git"] = _facts.get(str(Path(str(p["path"])).expanduser()), (0, {"note": "still checking, reload"}))[1] \
            if p["exists"] else {"note": "not on this Mac"}


# Lists

def task_row(t, names, short=True):
    facts = []
    if t.get("project"):
        facts.append("Project: " + e(names.get(t["project"], t["project"])))
    if t.get("due"):
        facts.append("Due: " + due(t))
    out = "<li>" + link(t["name"], "task", t["area"], t["id"])
    if facts:
        out += '<p class="soft">%s</p>' % " &nbsp; ".join(facts)
    if t["status"] in ("active", "blocked"):
        when, text = split_note(t["notes"][-1]) if t.get("notes") else ("", "")
        out += "<p>%s</p>" % (('<span class="soft">Last note%s:</span> ' % (", " + e(ago(when)) if when else "")) + e(
            memory._cut(text, 220 if short else 600)) if text else '<span class="soft">Last note: none yet</span>')
    return out + "</li>"


def split_note(note):
    """(when, text) of a note line."""
    m = re.match(r"(?:- )?(\d{4}-\d\d-\d\d \d\d:\d\d): (.*)\Z", str(note), re.S)
    return m.groups() if m else ("", str(note))


def task_lists(tasks, names, limits, more=""):
    """Tasks under a heading per state. limits = {state: how many}. A state left out is not shown."""
    out = ""
    for state, title in STATES:
        rows = [t for t in tasks if t["status"] == state]
        if state not in limits or not rows:
            continue
        shown = "".join(task_row(t, names, bool(more)) for t in rows[:limits[state]])
        rest = len(rows) - limits[state]
        out += '<h3%s>%s: %d</h3><ul>%s</ul>' % (' class="you"' if state == "blocked" else "", title, len(rows), shown)
        if rest > 0:
            out += "<p>%s</p>" % link("%d more" % rest, "area", more)
    return out


def project_table(projects, limit=0, more=""):
    """Last worked on first."""
    rows = sorted(projects, key=lambda p: (p.get("status") in ("paused", "done"), -p["git"].get("last", 0), p["name"].lower()))
    out = ("<h3>Projects: %d</h3>" % len(rows) if limit else "") + "<table><tr><th>Name<th>Last commit<th>Unsaved</tr>"
    for p in rows[:limit or None]:
        g, state = p["git"], p.get("status") or "active"
        name = link(p["name"], "project", p["area"], p["id"]) + (
            ' <span class="soft">(%s)</span>' % e(state) if state != "active" else "")
        out += "<tr><td>%s%s</tr>" % (name, '<td colspan="2" class="soft">' + e(g["note"]) if "note" in g else "<td>%s<td>%s" % (
            ago(g["last"]) if g["last"] else "no commits yet", count(g["unsaved"], "file") if g["unsaved"] else "none"))
    out += "</table>"
    return out + ("<p>%s</p>" % link("%d more" % (len(rows) - limit), "area", more) if limit and len(rows) > limit else "")


def fields(pairs):
    return "<dl>%s</dl>" % "".join("<dt>%s<dd>%s" % p for p in pairs)


# Pages. Each returns (title, HTML), or None when there is no such thing.

def shell(title, body, area=None, query="", home=False):
    apart = area and area["apart"]
    box = ('<form action="/search" method="get" role="search"><label for="q">Search memory, projects and past sessions%s</label>'
           '<input type="search" id="q" name="q" value="%s" required>%s<button>Search</button></form>') % (
        ", with %s included" % e(area["name"]) if apart else "", e(query),
        '<input type="hidden" name="area" value="%s">' % html.escape(area["slug"]) if area else "")
    trail = '<p class="soft">As of %s. Reload for the latest.</p>' % time.strftime("%H:%M") if home else \
        "<p>" + link("All areas") + (" / " + link(area["name"], "area", area["slug"]) if area and area["name"] != title else "") + "</p>"
    head = "%s<h1>%s</h1>" % ("" if home else trail, e(title)) + (trail if home else "")
    return ('<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">'
            "<title>%s</title><style>%s</style></head><body><header><div>%s</div>%s</header><main>%s</main></body></html>"
            % (e(title), STYLE, head, box, body))


def home_page(d):
    git_facts(d["projects"])
    names = {p["id"]: p["name"] for p in d["projects"]}
    checks = d["part"]("the checks", "doctor", lambda m: m.problems(), [])  # adds to "broken" when it fails
    problems = d["broken"] + checks
    try:
        m = importlib.import_module("lite.backup")
        c, backup = m.config(), m.problem()
        state = "last good copy " + ago(c.get("last_good", 0)) if c else \
            "not set up yet. In the Terminal app, run: lite backup setup DEST"
    except ImportError:
        backup, state = "", "not part of this version"
    except Exception as problem:
        backup = state = "the backup could not be checked: %s" % problem
    problems += ["Backup: " + backup] if backup else []

    def some(rows):
        return ", ".join(link(t["name"], "task", t["area"], t["id"]) for t in rows[:6]) + (
            " and %d more" % (len(rows) - 6) if len(rows) > 6 else "")
    you = [("Blocked", some([t for t in d["tasks"] if t["status"] == "blocked"])),
           ("Late", some([t for t in d["tasks"] if late(t)])),
           ("To answer", '<a href="#questions">%s</a>' % count(len(d["questions"]), "question") if d["questions"] else ""),
           ("To fix", '<a href="#state">%s</a>' % count(len(problems), "problem") if problems else "")]
    you = [(k, v) for k, v in you if v]
    out = '<h2%s>%s</h2>' % ((' class="you"', "Needs you") if you else ("", "Nothing needs you right now")) + (fields(you) if you else "")
    out += '<div class="areas">'
    for a in d["areas"]:
        out += "<section><h2>%s</h2>" % link(a["name"], "area", a["slug"])
        out += '<p class="soft">Kept apart from other areas</p>' if a["apart"] else ""
        going = task_lists(a["tasks"], names, {"active": 5, "blocked": 5, "open": 3}, a["slug"])
        out += going or ("<p>No tasks yet. Tell Claude what is next here, or run:<br>lite task add \"NAME\" --area %s</p>"
                         % e(a["slug"]))
        out += project_table(a["projects"], 6, a["slug"]) if a["projects"] else \
            "<p>No projects yet. To add one, run:<br>lite project add FOLDER --area %s</p>" % e(a["slug"])
        out += "</section>"
    out += "</div>"
    if not d["areas"] and not d["broken"]:
        out += "<p>No areas yet. Run lite setup, or tell Claude which companies and projects you work on.</p>"
    if d["questions"]:
        out += '<h2 id="questions">Questions for you</h2><p class="soft">Tell Claude the answer in any session.</p><ul class="read">%s</ul>' \
            % "".join("<li>%s</li>" % e(q) for q in d["questions"])
    bad = "".join('<li class="you">%s</li>' % e(p) for p in problems)
    return "Everything going on", out + '<h3 id="state">State of lite</h3>%s<p class="soft">Backup: %s<br>Checks: %s</p>' % (
        "<ul>%s</ul>" % bad if bad else "", "see above" if backup else e(state),
        "see above" if len(problems) > bool(backup) else "no problems found")


def area_page(d, area):
    git_facts(area["projects"])
    names = {p["id"]: p["name"] for p in d["projects"]}
    out = fields([("Folders", e(", ".join(core.tilde(p) for p in area["paths"]) or "none")),
                  ("Kept apart", "yes, other areas do not see it" if area["apart"] else "no")])
    everything = len(area["tasks"])
    out += '<div class="areas"><section><h2>Tasks</h2>' + (task_lists(
        area["tasks"], names, {"active": everything, "blocked": everything, "open": everything})
        or '<p>Nothing to do here. To add a task, run:<br>lite task add "NAME" --area %s</p>' % e(area["slug"]))
    done = sorted((t for t in area["tasks"] if t["status"] == "done"), key=lambda t: t.get("updated") or "", reverse=True)
    if done:
        out += "<details><summary>Done: %d</summary><ul>%s</ul></details>" % (
            len(done), "".join(task_row(t, names) for t in done))
    out += "</section><section><h2>Projects: %d</h2>" % len(area["projects"]) + (project_table(area["projects"]) if area["projects"] else
                                                     "<p>No projects yet. To add one, run:<br>lite project add FOLDER --area %s</p>"
                                                     % e(area["slug"]))
    return area["name"], out + "</section></div>"


def file_page(item, first, skip):
    """A whole file: its fields by name, then its text."""
    meta, body = core.parse(core.read(item["path"] if "page" not in item else item["page"]))
    rest = [(e(k.replace("_", " ").capitalize()), e(v)) for k, v in meta.items() if k not in skip + ("name",)]
    return '<div class="read">%s</div><pre class="text">%s</pre>' % (fields(first + rest), e(body) or "Nothing written yet.")


def task_page(d, t):
    project = next((p for p in d["projects"] if p["id"] == t.get("project")), None)
    return t["name"], file_page(t, [
        ("Status", '<span class="you">blocked</span>' if t["status"] == "blocked" else e(t["status"])),
        ("Project", link(project["name"], "project", project["area"], project["id"]) if project else e(t.get("project") or "none")),
        ("Due", due(t))], ("status", "project", "due")) + '<p class="soft">File: %s</p>' % e(core.tilde(t["path"]))


def project_page(d, p):
    git_facts([p])
    g = p["git"]
    facts = [("Git", e(g["note"]))] if "note" in g else [
        ("Last commit", e("%s: %s" % (ago(g["last"]), g["subject"])) if g["last"] else "no commits yet"),
        ("Unsaved changes", count(g["unsaved"], "file") if g["unsaved"] else "none")]
    mine = [dict(t, project="") for t in d["tasks"] if t.get("project") == p["id"]]
    tasks = task_lists(mine, {}, {"active": len(mine), "blocked": len(mine), "open": len(mine)})
    return p["name"], file_page(p, [("Status", e(p.get("status") or "active"))] + facts, ("status",)) + \
        '<p class="soft">File: %s</p>' % e(core.tilde(p["page"])) + (
            '<div class="read">%s</div>' % tasks if tasks else "<p>No open tasks for this project.</p>")


def search_page(d, query, area):
    out, hidden = "", [a["name"] for a in d["areas"] if a["apart"] and a is not area]
    if not query.strip():
        return "Search", "<p>Type a few words in the box above.</p>"
    left = search.refresh(budget=0.4)[1]
    pages = {str(x.get("page") or x["path"]): (kind, x["area"], x["id"]) for kind in ("task", "project") for x in d[kind + "s"]}
    for h in search.search(query, limit=20, area=area["slug"] if area else None):
        at = pages.get(h["path"])
        out += '<li>%s<p class="soft">Kind: %s &nbsp; Date: %s &nbsp; File: %s</p><p>%s</p></li>' % (
            link(h["title"], *at) if at else e(h["title"]), e(h["kind"].replace("-", " ")), e((h["when"] or "unknown")[:10]),
            e(core.tilde(h["path"])), e(h["snippet"]))
    out = '<ul class="read">%s</ul>' % out if out else "<p>Nothing found. Try fewer or other words.</p>"
    if left:
        out += "<p>%s not indexed yet. Reload to search more.</p>" % count(left, "file")
    if hidden:
        out += '<p class="soft">Not searched, because they are kept apart: %s. Open the area and search from there.</p>' % e(", ".join(hidden))
    return "Search: " + memory._cut(query, 80), out


def build(path, query):
    """(HTML) for an address, or None. Names in the address are only compared with the lists, never opened."""
    parts, d = [unquote(p) for p in path.strip("/").split("/")], load()
    areas = {a["slug"]: a for a in d["areas"]}
    if parts == [""]:
        return shell(*home_page(d), home=True)
    if parts == ["search"]:
        if query.get("area") and query["area"] not in areas:
            return None
        area, q = areas.get(query.get("area")), query.get("q", "")[:500]
        return shell(*search_page(d, q, area), area=area, query=q)
    if len(parts) == 2 and parts[0] == "area" and parts[1] in areas:
        return shell(*area_page(d, areas[parts[1]]), area=areas[parts[1]])
    if len(parts) == 3 and parts[0] in ("task", "project"):
        for x in d[parts[0] + "s"]:
            if [x["area"], x["id"]] == parts[1:]:
                return shell(*(task_page if parts[0] == "task" else project_page)(d, x), area=areas[x["area"]])
    return None


# The server

def token():
    """The key that opens the page. Kept, so a bookmark keeps working. Delete the file to lock out old bookmarks."""
    path = core.private() / "page-token"
    if len(core.read(path).strip()) < 32:
        core.ensure_private()
        core.write(path, secrets.token_urlsafe(32) + "\n", 0o600)
    return core.read(path).strip()


class Handler(BaseHTTPRequestHandler):
    timeout = 10
    server_version, sys_version = "lite", ""

    def log_message(self, *args):
        pass

    def reply(self, code, body="", **extra):
        body = body.encode("utf-8", "replace")
        self.send_response(code)
        for k, v in list(HEADERS.items()) + [("Content-Length", str(len(body)))] + list(extra.items()):
            self.send_header(k.replace("_", "-"), v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def do_GET(self):
        # Another site can point its own name at 127.0.0.1, so only answer to this Mac's names.
        names = ["%s:%d" % (h, self.server.server_address[1]) for h in ("127.0.0.1", "localhost")]
        if self.headers.get_all("Host", []) not in [[n] for n in names]:
            return self.reply(403, "Wrong address.")
        url, key = urlsplit(self.path), self.server.key
        query = {k: v[0] for k, v in parse_qs(url.query).items()}
        cookie = hmac.new(key.encode(), b"cookie", "sha256").hexdigest()
        if "key" in query and hmac.compare_digest(query.pop("key").encode("utf-8", "replace"), key.encode()):
            clean = "/" + url.path.lstrip("/\\") + ("?" + urlencode(query) if query else "")
            return self.reply(303, Location=clean, Set_Cookie="lite=%s; Path=/; HttpOnly; SameSite=Strict; Max-Age=31536000" % cookie)
        sent = re.findall(r"(?:^|;)\s*lite=([0-9a-f]{64})(?=;|$)", self.headers.get("Cookie", ""))
        if not any(hmac.compare_digest(s, cookie) for s in sent):
            return self.reply(403, "This page is locked. Open it by running: lite page")
        try:
            page = build(url.path, query)
        except Exception as problem:
            return self.reply(500, shell("Something went wrong", "<p>%s</p><p>Run lite doctor, then reload.</p>" % e(problem)))
        self.reply(200 if page else 404, page or shell("Not found", "<p>There is nothing here. It may have been moved or renamed.</p>"))

    do_HEAD = do_GET


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def server_bind(self):
        socketserver.TCPServer.server_bind(self)  # the usual one also looks up this Mac's name, which can be slow

    def handle_error(self, request, client_address):
        pass  # the browser went away


def serve(port=PORT):
    """A server on the first free port from `port` up. Port 0 takes any."""
    for p in range(port, port + (20 if port else 1)):
        try:
            server = Server(("127.0.0.1", p), Handler)
        except (OSError, OverflowError):
            continue
        server.key = token()
        return server
    return None


def add_parser(sub):
    s = sub.add_parser("page", help="open one page with everything going on, in every area")
    s.add_argument("--port", type=int, default=PORT)
    s.add_argument("--no-open", action="store_true", help="only print the address")


def main(args):
    server = serve(args.port)
    if not server:
        print("No free port from %d up. Try another with --port." % args.port)
        return 1
    address = "http://127.0.0.1:%d/?key=%s" % (server.server_address[1], server.key)
    print("Your page is at %s\nOnly this Mac can open it. Keep the address to yourself.\nPress Control-C to stop." % address, flush=True)
    if not args.no_open:
        core.run(["open", address])
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    server.server_close()
    return 0
