"""A read-only look at this Mac: what is here, so the kit can fit around it.

No writes (except save_report), no network, no sudo, no privacy prompts, no secret values.
Every section says what it checked and how many it found.
"""
import json
import os
import plistlib
import re
import shutil
import threading
import time
from collections import Counter
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from . import core

APPS = ["/Applications", "/System/Applications"]
TAILSCALE_APP = "/Applications/Tailscale.app/Contents/MacOS/Tailscale"
DEPTH, REPO_DEPTH, WALK_SECONDS, CODE_SECONDS, GIT_SECONDS, TOTAL_SECONDS = 5, 3, 7, 4, 6, 18
# Opening these can make macOS ask for permission, or make a cloud drive download files.
GUARDED = ("Desktop", "Documents", "Downloads", "Pictures", "Photos", "Movies", "Music", "Library",
           "iCloud Drive", "iCloud Drive (Archive)", "Dropbox", "OneDrive", "Google Drive", "Box")
SKIP = {"node_modules", "bower_components", "venv", "env", "site-packages", "__pycache__", "build", "dist", "target",
        "out", "vendor", "Pods", "DerivedData", "coverage"}
BUNDLE = (".app", ".photoslibrary", ".musiclibrary", ".framework", ".bundle", ".xcodeproj", ".xcassets")
FILES = {"deps": re.compile(r"(package\.json|pyproject\.toml|Pipfile|setup\.py|.*requirements.*\.(txt|in))$"),
         "code": re.compile(r"(?!setup\.py).*\.(py|[cm]?js|tsx?)$"), "mcp": re.compile(r"\.mcp\.json$"),
         "env": re.compile(r"\.env(?!.*(example|sample|template))")}
SCRIPT = re.compile(r"(?i)python|node|bun|deno|uv|tsx|npm")
BOT_LIBS = {"python-telegram-bot": "python-telegram-bot", "telegram": "python-telegram-bot", "aiogram": "aiogram",
            "pytelegrambotapi": "telebot", "telebot": "telebot", "telethon": "telethon", "grammy": "grammy",
            "telegraf": "telegraf", "node-telegram-bot-api": "node-telegram-bot-api"}
BOT_IMPORT = re.compile(
    r"^\s*(?:from|import)\s+(telegram(?=\.ext|\s+import\s+\(?\s*(?:Bot|Update|Inline|Reply))|aiogram|telebot|telethon)\b"
    r"|(?:from|require\(|import)\s*[\"'](?:npm:)?(grammy|telegraf|node-telegram-bot-api)\b", re.M)
BOT_CALL, DIRECT = re.compile(r"api\.telegram\.org/(?:file/)?bot"), "direct calls to Telegram"
BOT_KEY = re.compile(r"(?im)^\s*(?:export )?\w*(?:TELEGRAM|BOT_TOKEN|TG_)\w*\s*=\s*\S")
POLLS = re.compile(r"run_polling|start_polling|infinity_polling|\.polling\(|getUpdates|get_updates"
                   r"|polling\s*:\s*true|\bbot\.(?:start|launch)\(")
HOOKED = re.compile(r"run_webhook|set_?webhook|webhookCallback|start_webhook", re.I)
GRAPH, MEMORY, VECTOR = "graph database", "agent memory", "vector store"
# names in dependency files; the lower-case name is also the command and the program
STORES = {"Neo4j": (GRAPH, "neo4j neo4j-driver py2neo"), "Kuzu": (GRAPH, "kuzu"), "Memgraph": (GRAPH, "gqlalchemy"),
          "Graphiti": (MEMORY, "graphiti-core"), "Mem0": (MEMORY, "mem0ai"), "Cognee": (MEMORY, "cognee"),
          "Chroma": (VECTOR, "chromadb"), "Qdrant": (VECTOR, "qdrant-client @qdrant/js-client-rest"),
          "LanceDB": (VECTOR, "lancedb @lancedb/lancedb")}
STORE_DATA = {"chroma.sqlite3": "Chroma", "qdrant_storage": "Qdrant", "lancedb": "LanceDB"}
MEMORY_MCP = re.compile(r"(?i)memory|mem0|neo4j|graphiti|knowledge|obsidian|cognee|\bzep\b|chroma|qdrant|memgraph|kuzu")
AGENTS = [("Codex", ".codex", ["AGENTS.md"]), ("Cursor", ".cursor", []), ("Gemini", ".gemini", ["GEMINI.md"]),
          ("Hermes", ".hermes", ["SOUL.md", "AGENTS.md"]),
          ("OpenClaw", ".openclaw", ["workspace/AGENTS.md", "workspace/SOUL.md", "workspace/MEMORY.md"])]
TASK_APPS = {"Things": "Things3", "Reminders": "Reminders", "Linear": "Linear", "Notion": "Notion", "Todoist": "Todoist"}


def clean(text, limit=160):
    """One short line with nothing secret in it."""
    text = core.redact(re.sub(r"[\x00-\x1f\x7f]+|\s{2,}", " ", str(text))).strip()
    return text if len(text) <= limit else text[:limit - 3].rstrip() + "..."


def program(path):
    """A program's name only, never its arguments."""
    name = os.path.basename(str(path).strip()).lstrip("-")
    return clean(name, 40) if re.match(r"[\w.+@() -]+$", name) else "unnamed program"


def why(code, err=""):
    known = {127: "not installed", 124: "no answer in time"}
    return known.get(code) or ("not allowed" if re.search(r"(?i)not permitted|denied", err) else "could not check")


def inside(path, folder):
    return path == folder or path.startswith(folder.rstrip("/") + "/")


def absent(names):
    return ["Not installed: " + ", ".join(names)] if names else []


def once(fn):
    """Work that several sections share: done once, and a failure is raised again for each of them."""
    def get(self):
        with self.lock:
            first = fn.__name__ not in self.kept
            result = self.kept.setdefault(fn.__name__, Future())
        if first:
            try:
                result.set_result(fn(self))
            except Exception as e:
                result.set_exception(e)
        return result.result()
    return get


class Look:
    """The shared view of the machine for one scan."""

    def __init__(self, allow=()):
        self.home, self.kept, self.lock = str(core.home()), {}, threading.Lock()
        agreed = {os.path.basename(str(a).rstrip("/")).lower() for a in allow}
        self.guarded = [g for g in GUARDED if g.lower() not in agreed]
        self.unseen = [g for g in self.guarded if os.path.lexists(os.path.join(self.home, g))]

    def ok(self, path):
        """False if opening this path, after following links, would enter a guarded folder."""
        path = str(path)
        return not any(inside(p, os.path.join(base, g)) for p in (os.path.abspath(path), os.path.realpath(path))
                       for base in {self.home, os.path.realpath(self.home)} for g in self.guarded)

    def text(self, path, limit=200000, walked=False):
        """Read a file, unless it is guarded, or is a cloud file that would have to be downloaded.
        walked = it came from our own walk, so only a link can lead somewhere guarded."""
        try:
            if (not walked or os.path.islink(path)) and not self.ok(path):
                return ""
            if not os.path.isfile(path) or getattr(os.stat(path), "st_flags", 0) & 0x40000000:
                return ""
            with open(str(path), "rb") as f:
                return f.read(limit).decode("utf-8", "replace")
        except OSError:
            return ""

    def json(self, path):
        """A JSON object, {} if the file is missing, None if it is broken."""
        try:
            got = json.loads(self.text(path, 50000000) or "{}")
            return got if isinstance(got, dict) else None
        except ValueError:
            return None

    def names(self, folder):
        try:
            return sorted(n for n in os.listdir(str(folder)) if n[:1] != ".") if self.ok(folder) else []
        except OSError:
            return []

    def app(self, name):
        return any(os.path.exists("%s/%s.app" % (d, name)) for d in APPS + [self.home + "/Applications"])

    def tree_notes(self):
        ask = "Not looked at, because macOS may ask you first: %s. Say yes to any of them and I will look."
        return self.tree()["notes"] + ([ask % ", ".join(self.unseen)] if self.unseen else [])

    @once
    def tree(self):
        """One walk of the home folder that every section shares."""
        t = {k: [] for k in ("repos", "worktrees", "vaults", "deps", "code", "env", "mcp", "stores", "notes")}
        t["md"], levels, end = Counter(), {self.home: DEPTH}, time.time() + WALK_SECONDS
        own = {os.path.realpath(str(core.data())), os.path.realpath(str(core.KIT))}
        mounts = set(re.findall(r" on (/.*?) \(", core.run(["mount"], 3)[1]))  # other disks and shares can hang

        def refused(e):
            if isinstance(e, PermissionError):
                t["notes"].append("Not allowed to open %s" % e.filename)

        for d, dirs, files in os.walk(self.home, onerror=refused):
            if time.time() > end:
                t["notes"].append("Stopped at the %d second limit, so some folders were not seen." % WALK_SECONDS)
                break
            left, found, dirs[:] = levels.pop(d), list(dirs), []
            link = self.text(d + "/.git", 2000) if ".git" in files else ""
            if "/worktrees/" in link:
                t["worktrees"].append((d, re.sub(r"gitdir:\s*|(/\.git)?/worktrees/.*", "", link, flags=re.S)))
            if "pyvenv.cfg" in files or "/worktrees/" in link or os.path.realpath(d) in own:
                continue
            if ".git" in found:
                t["repos"].append(d)
                left = left if d == self.home else min(left, REPO_DEPTH)
            if ".obsidian" in found:
                t["vaults"].append(d)
            t["stores"] += [(STORE_DATA.get(n, "Kuzu"), d) for n in found + files if n in STORE_DATA or n.endswith(".kuzu")]
            t["md"][d] += sum(f.endswith(".md") for f in files)
            for kind, rule in FILES.items():
                t[kind] += [d + "/" + f for f in files if rule.match(f)]
            for n in sorted(found) if left else []:
                guarded = d == self.home and (n in self.guarded or n.startswith(("OneDrive", "iCloud")))
                if n[0] != "." and n not in SKIP and not n.endswith(BUNDLE) and not guarded and d + "/" + n not in mounts:
                    dirs.append(n)
                    levels[d + "/" + n] = left - 1
        return t

    @once
    def deps(self):
        """{folder: set of lower-case package names in its dependency files}"""
        out = {}
        for path in self.tree()["deps"]:
            rule = r"\"([\w@/.-]+)\"\s*:\s*\"" if path.endswith(".json") else \
                r"(?m)(?:^|[\"'])[ \t]*([A-Za-z][\w.-]+)(?=[ \t\"'\[=<>~!;@,]|$)"
            names = {n.lower().replace("_", "-") for n in re.findall(rule, self.text(path, walked=True))}
            out.setdefault(os.path.dirname(path), set()).update(names)
        return out

    @once
    def processes(self):
        """[(program name, full command, folder it runs in)]. The command is for matching only, never shown."""
        tables = []
        for field in ("comm", "args"):
            code, out, err = core.run(["ps", "-axww", "-o", "pid=,%s=" % field], 5)
            if code:
                raise RuntimeError("running programs: " + why(code, err))
            tables.append(dict(r for r in (line.split(None, 1) for line in out.splitlines()) if len(r) == 2))
        names, commands = tables
        names, folders, pid = {p: program(c) for p, c in names.items()}, {}, ""
        scripts = ",".join(p for p, n in names.items() if SCRIPT.match(n)) or "0"
        for line in core.run(["lsof", "-a", "-w", "-d", "cwd", "-Fpn", "-p", scripts], 5)[1].splitlines():
            if line[:1] == "p":
                pid = line[1:]
            elif line[:1] == "n":
                folders[pid] = line[1:]
        return [(n, commands.get(p, ""), folders.get(p, "")) for p, n in names.items()]

    def running(self):
        """(processes, containers, note). Empty with a note if the machine will not say."""
        try:
            return (self.processes(),) + self.containers()
        except Exception as e:
            return [], [], "Could not tell what is running: " + clean(e)

    @once
    def jobs(self):
        """User LaunchAgents: {label: plist dict}."""
        folder, out = self.home + "/Library/LaunchAgents", {}
        for n in sorted(os.listdir(folder)) if os.path.isdir(folder) else []:
            if n.endswith(".plist"):
                try:
                    p = plistlib.loads(Path(folder, n).read_bytes())
                    out[clean(p.get("Label") or n[:-6], 80)] = p
                except Exception:
                    out[clean(n[:-6], 80)] = {}
        return out

    @once
    def containers(self):
        """([(name, image)], note). Asks only a Docker that already runs on this Mac."""
        if not shutil.which("docker"):
            return [], "Docker: not installed"
        host = os.environ.get("DOCKER_HOST") or core.run(
            ["docker", "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"], 4)[1]
        if re.match(r"\s*(tcp|ssh|https?)://", host):
            return [], "Docker: points at another machine, so it was not asked"
        on = any(re.search(r"(?i)docker|orbstack|colima|limactl|podman", p[0]) for p in self.processes())
        code, out, err = core.run(["docker", "ps", "--format", "{{.Names}}\t{{.Image}}"], 5) if on else (1, "", "connect")
        if code:
            return [], "Docker: installed, " + ("not running" if "connect" in err else why(code, err))
        return [tuple(clean(x, 80) for x in line.split("\t")) for line in out.splitlines() if "\t" in line], "Docker: running"

    @once
    def mcp(self):
        """[(name, transport, where it is set, looks like a memory server)]. Never commands, env or addresses."""
        sources = [(j.get("mcpServers"), os.path.dirname(f)) for f in self.tree()["mcp"] for j in [self.json(f) or {}]]
        for d in core.config_dirs():
            main = str(d) == self.home + "/.claude" and not (d / ".claude.json").exists()
            j = self.json(Path(self.home, ".claude.json") if main else d / ".claude.json") or {}
            blocks = [j] + [p for p in (j.get("projects") or {}).values() if isinstance(p, dict)]
            sources += [(b.get("mcpServers"), str(d)) for b in blocks]
        out = set()
        for servers, where in sources:
            for name, s in (servers or {}).items():
                kind = s.get("type") or ("stdio" if s.get("command") else "http")
                words = " ".join([name, str(s.get("command"))] + [str(a) for a in s.get("args") or []])
                name = "unnamed" if "://" in name else clean(name, 60)
                out.add((name, clean(kind, 20), where, bool(MEMORY_MCP.search(words))))
        return sorted(out)

    @once
    def has_git(self):
        """Apple's git opens an installer window when the developer tools are missing, so check for them first."""
        path = shutil.which("git")
        return bool(path) and (path != "/usr/bin/git" or core.run(["xcode-select", "-p"], 3)[0] == 0)

    def git(self, folder, *args):
        """A git read that takes no lock, runs no hook and fetches nothing. None if it failed."""
        env = {k: v for k, v in os.environ.items() if k not in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE")}
        env.update(GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0", GIT_NO_LAZY_FETCH="1")
        cmd = ["git", "-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null", "-C", str(folder)] + list(args)
        code, out, _ = core.run(cmd, 3, env=env) if self.has_git() else (127, "", "")
        return out if code == 0 else None


def machine(look):
    def ask(pattern, *cmd):
        code, out, err = core.run(list(cmd), 8)
        m = re.search(pattern, out + err)
        return clean(m.group(1)) if m else why(code, err)
    memory, sleep = ask(r"(\d+)", "sysctl", "-n", "hw.memsize"), ask(r"(?m)^\s*sleep\s+(\d+)", "pmset", "-g")
    code, _, err = core.run(["defaults", "read", "/Library/Preferences/com.apple.loginwindow", "autoLoginUser"], 4)
    backup = ask(r"(No destinations|Kind)", "tmutil", "destinationinfo")
    facts = {
        "Model": ask(r"Model Name: (.+)", "system_profiler", "SPHardwareDataType"),
        "Chip": ask(r"(.+)", "sysctl", "-n", "machdep.cpu.brand_string"),
        "Memory": "%d GB" % (int(memory) // 2 ** 30) if memory.isdigit() else memory,
        "Free disk": "%d GB" % (shutil.disk_usage(look.home).free // 10 ** 9),
        "macOS": ask(r"(.+)", "sw_vers", "-productVersion"),
        "Sleep": "never" if sleep == "0" else "when idle for %s min" % sleep if sleep.isdigit() else sleep,
        "Disk encryption (FileVault)": ask(r"FileVault is (On|Off)", "fdesetup", "status").lower(),
        "Automatic login": "on" if code == 0 else "off" if code == 1 else why(code, err),
        "Time Machine": {"Kind": "a backup disk is set", "No destinations": "no backup disk set"}.get(backup, backup)}
    return {"items": [{"name": n, "value": v} for n, v in facts.items()]}


def claude(look):
    items, notes = [], []
    code, out, err = core.run(["claude", "--version"], 6, env=dict(os.environ, DISABLE_AUTOUPDATER="1"))
    notes.append("Claude Code version: " + (why(code, err) if code else clean(out, 40)))
    for d in core.config_dirs():
        if not d.is_dir() or not look.ok(d):
            notes.append("%s %s" % (d, "is in a folder that was not looked at" if d.is_dir() else "does not exist yet"))
            continue
        hooks, plugins, mode = Counter(), set(), "default"
        for name in ("settings.json", "settings.local.json"):
            s = look.json(d / name)
            if s is None:
                notes.append("%s is not valid JSON" % (d / name))
                continue
            for event, groups in (s.get("hooks") or {}).items():
                hooks[clean(event, 40)] += sum(len(g.get("hooks") or []) for g in groups)
            plugins |= {clean(k, 60) for k, v in (s.get("enabledPlugins") or {}).items() if v}
            mode = (s.get("permissions") or {}).get("defaultMode") or mode
        md, real = d / "CLAUDE.md", os.path.realpath(str(d / "CLAUDE.md"))
        tracked = os.path.exists(real) and look.ok(real) and look.git(
            os.path.dirname(real), "ls-files", "--error-unmatch", os.path.basename(real)) is not None
        sessions, memories = Counter(), 0
        for p in look.names(d / "projects"):
            sessions[p] = sum(n.endswith(".jsonl") for n in look.names(d / "projects" / p))
            memories += sum(n.endswith(".md") and n != "MEMORY.md" for n in look.names(d / "projects" / p / "memory"))
        prefix = re.sub(r"[^A-Za-z0-9]", "-", look.home)
        items.append({
            "name": d.name, "path": str(d), "folder_is_link": d.is_symlink(),
            "claude_md_bytes": os.path.getsize(real) if os.path.exists(real) else 0,
            "claude_md_link_to": real if md.is_symlink() else "", "claude_md_in_git": tracked,
            "claude_md_marked_blocks": len(re.findall(r"(?i)<!--[^>]*\b(?:begin|start)\b", look.text(md))),
            "rules": [n for n in look.names(d / "rules") if n.endswith(".md") or (d / "rules" / n).is_dir()],
            "hooks": dict(hooks), "permission_mode": clean(mode, 30), "plugins": sorted(plugins),
            "skills": [n for n in look.names(d / "skills") if (d / "skills" / n / "SKILL.md").exists()],
            "mcp": sorted({"%s (%s)" % m[:2] for m in look.mcp() if m[2] == str(d)}),
            "sessions": sum(sessions.values()), "projects": len(sessions), "memories": memories,
            "busiest": ["%s (%d)" % (p.replace(prefix, "", 1).strip("-") or "home folder", n)
                        for p, n in sessions.most_common(5) if n]})
    folders = {i["path"] for i in items}
    for p in (Path(look.home, "CLAUDE.md"), Path(look.home, "AGENTS.md")):
        if p.exists():
            items.append({"name": "~/" + p.name, "path": str(p), "bytes": p.stat().st_size, "link": p.is_symlink()})
    extra = sorted({"%s (%s)" % m[:2] for m in look.mcp() if m[2] not in folders})
    notes += ["MCP servers set inside projects: " + ", ".join(extra)] if extra else []
    notes += ["There is a dotfiles folder (~/%s). It may own CLAUDE.md." % n
              for n in (".local/share/chezmoi", ".dotfiles", "dotfiles") if Path(look.home, n).exists()]
    return {"items": items, "notes": notes, "status": "not installed" if code == 127 and not items else ""}


def agents(look):
    items, missing = [], []
    for name, folder, files in AGENTS:
        d = Path(look.home, folder)
        ways = {"command": shutil.which(name.lower()), "app": look.app(name), "folder": d.is_dir()}
        if not any(ways.values()):
            missing.append(name)
            continue
        mcp = re.findall(r"(?m)^\[mcp_servers\.\"?([\w -]+)\"?\]", look.text(d / "config.toml"))
        mcp += (look.json(d / "mcp.json") or {}).get("mcpServers") or {}
        items.append({"name": name, "found": [w for w, yes in ways.items() if yes], "path": str(d) if d.is_dir() else "",
                      "mcp": [clean(m, 60) for m in mcp], "instructions": [
                          "%s (%d bytes)" % (d / f, (d / f).stat().st_size) for f in files if (d / f).is_file()]})
    return {"items": items, "notes": absent(missing)}


def background(look):
    items, notes = [], []
    code, out, err = core.run(["launchctl", "list"], 4)
    if code:
        notes.append("Which background jobs run now: " + why(code, err))
    live = {r[2]: "running" if r[0] != "-" else "waiting" for r in (x.split("\t") for x in out.splitlines()) if len(r) == 3}
    for label, p in look.jobs().items():
        args = p.get("ProgramArguments") or [p.get("Program") or "unknown"]
        when = [w for k, w in (("KeepAlive", "always on"), ("StartCalendarInterval", "at set times"),
                               ("StartInterval", "every %s seconds" % p.get("StartInterval")),
                               ("WatchPaths", "when a file changes"), ("RunAtLoad", "at login")) if p.get(k)]
        items.append({"name": label, "kind": "brew service" if label.startswith("homebrew.") else "background job",
                      "program": program(args[0]), "when": (when or ["on request"])[0], "state": live.get(label, "off")})
    code, out, err = core.run(["crontab", "-l"], 4)
    if code and "no crontab" not in err:
        notes.append("Scheduled commands (cron): " + why(code, err))
    for when, command in re.findall(r"(?m)^\s*(@\w+|(?:[\d*/,\w-]+[ \t]+){4}[\d*/,\w-]+)[ \t]+(.+)", out):
        words = re.sub(r"^cd\s[^;&]*(&&|;)\s*", "", command).split()
        first = next((w for w in words if "=" not in w), "unknown")
        items.append({"name": "cron: " + program(first), "kind": "cron job", "when": when})
    _, boxes, note = look.running()
    items += [{"name": n, "kind": "container", "image": image} for n, image in boxes]
    notes.append(note)
    code, out, err = core.run(["lsof", "-nPw", "-iTCP", "-sTCP:LISTEN", "-Fcn"], 6)
    if code and (code != 1 or err.strip()):
        notes.append("Open ports: " + why(code, err))
    ports, who = {}, ""
    for line in out.splitlines():
        if line[:1] == "c":
            who = program(line[1:].replace("\\x20", " "))
        elif line[:1] == "n" and line.rsplit(":", 1)[-1].isdigit():
            host, port = line[1:].rsplit(":", 1)
            reach = "this Mac only" if host in ("127.0.0.1", "[::1]", "localhost") else "other devices can reach it"
            ports.setdefault((who, reach), set()).add(int(port))
    items += [{"name": who, "kind": "open port", "ports": sorted(n), "reach": reach} for (who, reach), n in sorted(ports.items())]
    return {"items": items, "notes": notes}


def telegram(look):
    tree, found, notes = look.tree(), {}, look.tree_notes()
    for folder, names in look.deps().items():
        libs = {BOT_LIBS[n] for n in names & set(BOT_LIBS) if n != "telegram"}
        if libs:
            found[folder] = libs
    code = sorted(tree["code"], key=lambda p: not re.search(r"(?i)bot|telegram|tg", p[len(look.home):]))
    end = time.time() + CODE_SECONDS
    for seen, path in enumerate(code):
        if time.time() > end:
            notes.append("Looked inside %d of %d code files before the time limit." % (seen, len(code)))
            break
        text = look.text(path, 60000, walked=True)
        if not re.search(r"telegra|aiogram|telebot|telethon|grammy", text):
            continue
        libs = {BOT_LIBS[a or b] for a, b in BOT_IMPORT.findall(text)} | ({DIRECT} if BOT_CALL.search(text) else set())
        if libs:
            here = d = os.path.dirname(path)
            while d not in look.deps() and d not in tree["repos"] and d != look.home:
                d = os.path.dirname(d)
            found.setdefault(path if here == look.home else here if d == look.home else d, set()).update(libs)
    procs, _, note = look.running()
    unsure = "" if procs else "could not check"
    notes += [note] if unsure else []
    items = []
    for place, libs in found.items():
        texts = [look.text(p, 60000, walked=True) for p in [p for p in code if inside(p, place)][:300]]
        ways = [w for rule, w in ((POLLS, "polling"), (HOOKED, "webhook")) if any(rule.search(t) for t in texts)]
        runs = [n for n, args, cwd in procs if SCRIPT.match(n) and (inside(cwd, place) or place + "/" in args + "/")]
        items.append({
            "name": os.path.basename(place), "path": place, "library": sorted(libs),
            "running": unsure or ("yes, %s runs from this folder" % runs[0] if runs else "no"),
            "gets_messages_by": " or ".join(ways) or ("only sends, it seems" if libs == {DIRECT} else "unknown"),
            "bot_key_is_in": [p for p in tree["env"] if inside(p, place) and BOT_KEY.search(look.text(p, walked=True))][:3],
            "started_by": [n for n, p in look.jobs().items() if place + "/" in json.dumps(p, default=str) + "/"][:3]})
    for d in core.config_dirs():
        on = any(k.startswith("telegram@") and v for k, v in ((look.json(d / "settings.json") or {}).get("enabledPlugins") or {}).items())
        key = d / "channels" / "telegram" / ".env"
        if on or key.parent.is_dir():
            runs = any(re.search(r"plugins/\S*telegram|plugin:telegram", args) for _, args, _ in procs)
            items.append({"name": "Claude's telegram plugin", "path": str(d), "turned_on": "yes" if on else "no",
                          "running": unsure or ("yes" if runs else "no"), "gets_messages_by": "polling",
                          "bot_key_is_in": [str(key)] if key.exists() else []})
    items.sort(key=lambda i: not i["running"].startswith("yes"))
    warning = ["Only one process can poll a bot for messages. Never start a second one on the same bot."]
    return {"items": items, "notes": (warning if items else []) + notes}


def knowledge(look):
    tree, items, missing, notes = look.tree(), [], [], look.tree_notes()
    listed = core.read_json(look.home + "/Library/Application Support/obsidian/obsidian.json", {}).get("vaults") or {}
    vaults = {os.path.realpath(v): v for v in [v["path"] for v in listed.values() if v.get("path")] + tree["vaults"]
              if os.path.lexists(v)}
    for v in sorted(vaults.values()):
        n = sum(c for d, c in tree["md"].items() if inside(d, v))
        items.append({"name": os.path.basename(v), "kind": "Obsidian vault", "path": v,
                      "notes": "at least %d" % n if n else "none counted" if look.ok(v) else "not looked at"})
    if not vaults:
        notes.insert(0, "Obsidian: " + ("installed, no vault found" if look.app("Obsidian") else "not installed"))
    procs, boxes, docker = look.running()
    for name, (kind, packages) in STORES.items():
        word = name.lower()
        used = sorted(d for d, names in look.deps().items() if names & set(packages.split()))
        data = sorted({d for n, d in tree["stores"] if n == name})
        runs = {"container " + n for n, image in boxes if word in image.lower()} | {
            n for n, args, _ in procs if word in n.lower() or (n in ("java", "Python", "python3") and word in args)}
        tool = shutil.which(word) or look.app(name) or look.app(name + " Desktop") or any(word in j for j in look.jobs())
        if used or data or runs or tool:
            items.append({"name": name, "kind": kind, "installed": "yes" if tool else "only as a library",
                          "running": ", ".join(sorted(runs)[:3]) or "no", "used_in": used[:8], "data_in": data[:8]})
        else:
            missing.append(name)
    items += [{"name": n, "kind": "MCP memory server", "transport": t, "set_in": d} for n, t, d, memory in look.mcp() if memory]
    groups, repos = Counter(), set(tree["repos"]) - {look.home}
    for d, n in tree["md"].items():
        if d != look.home and not any(inside(d, v) for v in vaults.values()):
            top = d
            while top not in repos and os.path.dirname(top) != look.home:
                top = os.path.dirname(top)
            groups[top] += n
    items += [{"name": os.path.basename(d), "kind": "large Markdown folder", "path": d, "notes": "at least %d" % n}
              for d, n in groups.most_common(10) if n >= 100]
    return {"items": items, "notes": absent(missing) + [docker] + notes}


def network(look):
    tool, item = shutil.which("tailscale"), {"name": "Tailscale", "state": "installed, not running"}
    if not tool:
        if not os.path.exists(TAILSCALE_APP):
            return {"items": [], "status": "not installed", "notes": absent(["Tailscale"])}
        if not any("tailscale" in p[0].lower() for p in look.processes()):  # never open the app ourselves
            return {"items": [item]}
        tool = TAILSCALE_APP

    def ask(*args):
        code, out, err = core.run([tool] + list(args) + ["--json"], 5, env=dict(os.environ, TAILSCALE_BE_CLI="1"))
        try:
            return json.loads(out or "{}") or {}, why(code, err) if code else ""
        except ValueError:
            return {}, why(code, err)
    status, problem = ask("status")
    if not status:
        return {"items": [item], "notes": ["Tailscale status: " + problem] if problem else []}
    state = clean(status.get("BackendState") or "unknown", 30)
    item["state"] = {"Running": "signed in and connected", "NeedsLogin": "not signed in",
                     "Stopped": "signed in, turned off"}.get(state, state)
    if state == "Running":
        peers = [p for p in (status.get("Peer") or {}).values() if "mullvad" not in str(p.get("DNSName"))]
        item["devices"] = dict(Counter(clean(p.get("OS") or "other", 20) for p in [status.get("Self") or {}] + peers))
        serve, problem = ask("serve", "status")
        ports = sorted(set(serve.get("TCP") or {}) | {k.rsplit(":", 1)[-1] for k in serve.get("Web") or {}})
        item["serve"] = problem or ("in use on port " + ", ".join(ports) if ports else "not in use")
        item["open_to_the_internet"] = any((serve.get("AllowFunnel") or {}).values())
    return {"items": [item]}


def remote_of(url):
    """Reduce a git address to (host, owner/repo). Anything else in it, such as a password, is dropped."""
    m = re.match(r"(?!file:)\w[\w+.-]*://(?:[^/]*@)?([^/:@]+)(?::\d+)?/(.+)", url) or \
        re.match(r"(?!file:)(?:[^/]*@)?([^/:@]+):([^/].*)", url)
    if not m:
        return "a folder on this Mac" if url else "", ""
    path = re.sub(r"\.git$", "", re.split(r"[?#]", m.group(2))[0].strip("/"))
    return clean(m.group(1), 80), clean("/".join(path.split("/")[-2:]), 120)


def first_line(text):
    """The first plain sentence of a README."""
    for line in text.splitlines():
        line = re.sub(r"!?\[([^\]]*)\]\([^)]*\)|[*`]", r"\1", line.strip())
        if len(line) > 15 and re.match(r"[\w\"']", line):
            return clean(line)
    return ""


def projects(look):
    tree, notes, end = look.tree(), look.tree_notes(), time.time() + GIT_SECONDS
    known = {os.path.realpath(r) for r in tree["repos"]}
    extra = [(d, m) for d, m in tree["worktrees"] if os.path.realpath(m) not in known]
    if len(tree["worktrees"]) > len(extra):
        notes.append("%d extra working copies of these repos are not listed" % (len(tree["worktrees"]) - len(extra)))
    if not look.has_git():
        notes.append("git: not installed, so last commits and unsaved changes are unknown")

    def touched(d):
        return os.path.getmtime(d + "/.git/index") if os.path.exists(d + "/.git/index") else 0

    def one(pair):
        d, main = pair
        config = look.text(main + "/.git/config") or look.text(main + "/config")
        urls = dict(re.findall(r"(?m)^\[remote \"([^\"]+)\"\][^\[]*?^\s*url\s*=\s*(\S+)", config))
        host, remote = remote_of(urls.get("origin") or next(iter(urls.values()), ""))
        # the home folder itself can be a dotfiles repo: asking git about it would walk into guarded folders
        ask = time.time() < end and d != look.home and look.ok(main)
        last = look.git(d, "log", "-1", "--format=%cs") if ask else None
        state = look.git(d, "status", "--porcelain", "--ignore-submodules=all") if ask else None
        readme = next((n for n in look.names(d) if n.lower().startswith("readme")), "README.md")
        return {"name": os.path.basename(d), "path": d, "remote_host": host, "remote": remote,
                "last_commit": (last or "").strip(), "dirty": None if state is None else bool(state.strip()),
                "claude_md": os.path.exists(d + "/CLAUDE.md"), "agents_md": os.path.exists(d + "/AGENTS.md"),
                "readme": first_line(look.text(d + "/" + readme, 6000))}

    with ThreadPoolExecutor(8) as pool:
        items = list(pool.map(one, [(r, r) for r in sorted(tree["repos"], key=touched, reverse=True)] + extra))
    unknown = sum(i["dirty"] is None for i in items)
    if unknown:
        notes.append("%d repos could not be checked for unsaved changes in the time allowed" % unknown)
    return {"items": sorted(items, key=lambda i: i["last_commit"], reverse=True), "notes": notes}


def tasks(look):
    have = [n for n, app in TASK_APPS.items() if look.app(app)]
    return {"items": [{"name": n, "state": "installed"} for n in have],
            "notes": absent([n for n in TASK_APPS if n not in have]) + ["Their data was not opened."]}


SECTIONS = [
    (machine, "This Mac", "model, memory, system version, sleep, disk encryption, login and backup"),
    (claude, "Claude", "every Claude settings folder: instructions, rules, hooks, skills, plugins, MCP, sessions, memories"),
    (agents, "Other agents", "commands, apps and settings folders of " + ", ".join(a[0] for a in AGENTS)),
    (background, "Running in the background", "your background jobs, brew services, cron, Docker containers, open ports"),
    (telegram, "Telegram bots", "bot libraries in project files and code, Claude's telegram plugin, running programs"),
    (knowledge, "Knowledge stores", "Obsidian, graph databases, agent memory, vector stores, MCP servers, Markdown folders"),
    (network, "Network", "Tailscale: installed, signed in, kinds of devices, Serve"),
    (projects, "Projects", "git repos in your home folder, up to %d folders deep" % DEPTH),
    (tasks, "Task apps", "whether these exist: " + ", ".join(TASK_APPS))]


def scrub(value):
    """Last pass over everything that leaves the scan."""
    if isinstance(value, dict):
        return {scrub(k): scrub(v) for k, v in value.items()}
    if isinstance(value, list):
        return [scrub(v) for v in value]
    return core.redact(value) if isinstance(value, str) else value


def scan(allow=()):
    """Look at the machine. allow = guarded folders the owner agreed to, such as ["Documents"]."""
    look, done, end = Look(allow), {}, time.time() + TOTAL_SECONDS

    def work(fn):
        try:
            got = fn(look)
            done[fn.__name__] = scrub({
                "count": len(got["items"]), "status": got.get("status") or ("ok" if got["items"] else "nothing found"),
                "items": got["items"], "notes": got.get("notes", [])})
        except Exception as e:
            done[fn.__name__] = {"count": 0, "status": "not allowed" if isinstance(e, PermissionError) else "not looked at",
                                 "items": [], "notes": ["This part failed: %s %s" % (type(e).__name__, clean(e))]}
    threads = [threading.Thread(target=work, args=(s[0],), daemon=True) for s in SECTIONS]
    for t in threads:
        t.start()
    for t in threads:
        t.join(max(0, end - time.time()))
    late = {"count": 0, "status": "not looked at", "items": [], "notes": ["This part took too long, so it was skipped."]}
    return {"version": core.VERSION, "when": datetime.now().astimezone().isoformat(timespec="seconds"),
            "sections": [dict({"key": fn.__name__, "title": title, "checked": checked}, **done.get(fn.__name__, late))
                         for fn, title, checked in SECTIONS]}


def to_markdown(report, most=12):
    """The report for a person: about one screen per section."""
    def show(key, value):
        if isinstance(value, dict):
            value = ["%s %s" % kv for kv in value.items()]
        if isinstance(value, list):
            value = ", ".join(map(str, value[:6])) + (" and %d more" % (len(value) - 6) if len(value) > 6 else "")
        label = {"value": "", "path": "", "dirty": "unsaved changes", "readme": "about", "mcp": "MCP"}.get(key, key)
        return ("%s: %s" % (label.replace("_", " ").replace("md", "file"), "yes" if value is True else value)).lstrip(": ")

    out = ["# What is on this Mac", "", "Looked on %s. Nothing was changed." % report["when"][:16].replace("T", " at ")]
    for s in report["sections"]:
        out += ["", "## " + s["title"], "", "Checked: %s." % s["checked"], "",
                "Found: %d. Status: %s." % (s["count"], s["status"]), ""]
        for i in s["items"][:most]:
            parts = [show(k, v) for k, v in i.items() if k != "name" and v not in ("", None, False, 0, [], {})]
            out.append("- **%s**: %s" % (i.get("name", "unnamed"), "; ".join(parts)))
        if len(s["items"]) > most:
            out.append("- and %d more, listed in report.json" % (len(s["items"]) - most))
        out += ["- Note: " + n for n in s["notes"]]
    home = re.escape(str(core.home())) + r"(?=[/\s;,.)]|$)"
    return "\n".join(core.redact(re.sub(home, "~", line)) for line in out) + "\n"


def save_report(report):
    core.ensure_private()
    core.write_json(core.private() / "report.json", report)
    core.write(core.private() / "report.md", to_markdown(report), 0o600)
