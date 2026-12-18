"""A messy fake Mac home to test against. Every key in here is fake and put together at run time."""
import atexit
import json
import os
import plistlib
import pwd
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
REPO = Path(__file__).resolve().parent.parent
START, END = "<!-- cyber-lite:start -->", "<!-- cyber-lite:end -->"

# The tests use a copy of the kit, so a .data-dir in the real one cannot lead them to real data.
_kit = Path(os.path.realpath(tempfile.mkdtemp(prefix="lite-kit-")))
atexit.register(shutil.rmtree, str(_kit), True)
KIT = _kit / "cyber-lite"
shutil.copytree(str(REPO), str(KIT), ignore=shutil.ignore_patterns(".git", ".data-dir", "__pycache__", "tests"))
(KIT / "starter").mkdir(exist_ok=True)
(KIT / "starter" / "zz-test-lesson.md").write_text(
    "---\nname: zz-test-lesson\ndescription: starter lesson used by the tests\ntype: lesson\n---\n\nMeasure twice.\n")
sys.path.insert(0, str(KIT))

# Split so that neither GitHub push protection nor leakcheck.py sees a key in this file.
ANTHROPIC = "sk-" + "ant-api03-" + "Zq7Lw2Xn9Bv4Kt6Rm1Pd8Hs3"
GITHUB = "ghp" + "_" + "Qx81LmZt5Rw0Kb7Nv3Yc6Hd2Jf9Gs4Pa1Te8"
TELEGRAM = "71234" + "56789" + ":" + "AAHfakeFAKEfake" + "Tz5Wq8Lk2Mx7Vb4Nc1Rd"
AWS = "AK" + "IA" + "QZ7XFAKE4KEY9TST"
PASSWORD = "Wombat" + "Glacier" + "4471"
URL_PASSWORD = "Pelican" + "Orbit" + "9052"
MCP_ARG = "plainarg" + "Kv82mznq41xy"
MCP_QUERY = "plainquery" + "Jt63wbrc90pl"
PLIST_KEY = "plainplist" + "Hd57vxgs28qe"
SECRETS = [ANTHROPIC, GITHUB, TELEGRAM, AWS, PASSWORD, URL_PASSWORD, MCP_ARG, MCP_QUERY, PLIST_KEY]

MAIN_MD = "\n\n#  My rules  \n\n\tAlways say caf\u00e9, never coffee.   \n\n\n- no newline at the end".encode("utf-8")
WORK_MD = b"# Work account\r\n\r\nUse metric units.\r\n"
SETTINGS = """{
    "model": "opus",
  "madeUpKey": {"keep": ["me", 1, null]},
    "permissions": {"allow": ["Bash(ls:*)"], "deny": ["Read(./.env)"], "defaultMode": "default"},
  "hooks": {
    "SessionStart": [{"hooks": [{"type": "command", "command": "echo mine"}]}],
    "Stop": [{"matcher": "", "hooks": [{"type": "command", "command": "say done"}]}]
  }
}"""

STUBS = {
    "tailscale": """case "$1" in
status) echo '{"BackendState":"Running","Self":{"HostName":"fake-mac","OS":"macOS","Online":true},"Peer":{"k":{"HostName":"fake-phone","OS":"android","Online":true}}}';;
serve) echo '{}';; *) echo 1.90.0;; esac""",
    "docker": """case "$1" in ps) echo 'fake-neo4j';; *) echo 'Docker version 27.0.0';; esac""",
    "brew": "echo 'Name Status User File'; echo 'fake-redis started me ~/fake.plist'",
    "crontab": "echo '0 4 * * * API_TOKEN=%s /opt/fake/nightly.sh'" % PASSWORD,
    "lsof": "echo 'COMMAND PID USER FD TYPE DEVICE SIZE/OFF NODE NAME'\n"
            "echo 'fakeserv 77 me 5u IPv4 0x0 0t0 TCP 127.0.0.1:8123 (LISTEN)'",
    "ps": "echo '  PID COMMAND'; echo '  991 python3 bot.py --token %s'" % TELEGRAM,
    "claude": "echo '2.1.352 (Claude Code)'",
}


def real_home():
    return os.path.realpath(pwd.getpwuid(os.getuid()).pw_dir)


def guard(home):
    """Stop unless home is a throwaway folder."""
    real = real_home()
    h, tmp = os.path.realpath(str(home)), os.path.realpath(tempfile.gettempdir())
    if h == real or real.startswith(h + "/") or not h.startswith(tmp + "/"):
        raise RuntimeError("refusing to run: HOME is not a throwaway folder")
    return Path(h)


def clean_env(home):
    """The whole environment for a child process: nothing from the real one."""
    home = guard(home)
    return {"HOME": str(home), "PATH": "%s:/usr/bin:/bin:/usr/sbin:/sbin" % (home.parent / "stubs"),
            "LANG": "en_US.UTF-8", "TMPDIR": tempfile.gettempdir(), "PYTHONDONTWRITEBYTECODE": "1"}


def put(path, content, mode=0o644):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content if isinstance(content, bytes) else content.encode("utf-8"))
    path.chmod(mode)
    return path


def git(home, folder, *args, **env):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@localhost", "-C", str(folder)] + list(args),
                          env=dict(clean_env(home), **env), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          universal_newlines=True)


def repo(home, path, files, remote="", commit=True):
    for name, text in files.items():
        put(path / name, text)
    git(home, path, "init", "-q")
    if remote:
        git(home, path, "remote", "add", "origin", remote)
    if commit:
        git(home, path, "add", "-A")
        assert git(home, path, "commit", "-q", "-m", "first").returncode == 0
    return path


def transcript(cwd, session, rows, agent=""):
    """Claude Code's own jsonl shape. rows = (type, content, is a side task)."""
    out, parent = [], None
    for i, (kind, content, side) in enumerate(rows):
        uid = "00000000-0000-4000-8000-%012d" % i
        msg = {"role": kind, "content": content}
        if kind == "assistant":
            msg.update(model="claude-opus-5-5", id="msg_%d" % i, type="message", stop_reason="end_turn",
                       usage={"input_tokens": 1, "output_tokens": 1})
        row = {"parentUuid": parent, "isSidechain": side, "type": kind, "message": msg, "uuid": uid,
               "timestamp": "2026-12-01T10:%02d:00.000Z" % i, "userType": "external", "entrypoint": "cli",
               "cwd": str(cwd), "sessionId": session, "version": "2.1.352", "gitBranch": "main"}
        if agent:
            row["agentId"] = agent
        out.append(json.dumps(row))
        parent = uid
    out.append(json.dumps({"type": "ai-title", "aiTitle": "Harbour permits", "sessionId": session}))
    return "\n".join(out) + "\n"


def memory_md(name, description, body, kind="feedback"):
    return "---\nname: %s\ndescription: %s\nmetadata:\n  type: %s\n---\n\n%s\n" % (name, description, kind, body)


def project_dir(config, cwd):
    return config / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(cwd))


def stubs(root):
    for name, body in STUBS.items():
        put(Path(root) / "stubs" / name, "#!/bin/sh\n" + body + "\n", 0o755)


def messy_home(root):
    """Build root/home and root/stubs (fake commands). Returns the home folder."""
    home = Path(root) / "home"
    home.mkdir(parents=True)
    home = guard(home)
    stubs(root)
    main, work, third = home / ".claude", home / ".claude-work", home / "Claude Accounts" / "third"
    put(main / "CLAUDE.md", MAIN_MD)
    put(main / "settings.json", SETTINGS, 0o600)
    put(work / "CLAUDE.md", WORK_MD, 0o640)
    put(third / "CLAUDE.md", "# Third account\n")
    put(home / ".zshrc", "export EDITOR=vim\nalias claude3='CLAUDE_CONFIG_DIR=\"$HOME/Claude Accounts/third\" claude'\n")

    # Code folders
    code = home / "code"
    shop = repo(home, code / "shop", {"README.md": "# Shop\n\nSells harbour lamps.\n", "CLAUDE.md": "Run make.\n"},
                "https://me:" + URL_PASSWORD + "@" + "git.example.com/me/shop.git")
    put(shop / "README.md", "# Shop\n\nSells harbour lamps and bells.\n")  # dirty
    repo(home, code / "empty", {"notes.txt": "nothing committed\n"}, commit=False)
    repo(home, code / "agents-only", {"AGENTS.md": "Be brief.\n", "README.md": "# Agents only\n"},
         "git@github.com:someone/agents-only.git")
    repo(home, home / "Documents" / "hidden-repo", {"README.md": "# Hidden\n"})
    put(home / "tg-bot" / "requirements.txt", "python-telegram-bot==21.4\n")
    put(home / "tg-bot" / "bot.py", "from telegram.ext import Application\n")
    put(home / "tg-bot" / ".env", "TELEGRAM_BOT_TOKEN=%s\nDB_PASSWORD=%s\n" % (TELEGRAM, PASSWORD), 0o600)
    vault = home / "Second Brain"
    put(vault / ".obsidian" / "app.json", "{}")
    put(vault / "Ideas.md", "# Ideas\n\n[[Lamps]]\n")

    # Claude history, memories and MCP servers
    rows = [("user", "Please sort the zeppelin permits. My key is %s" % ANTHROPIC, False),
            ("assistant", [{"type": "thinking", "thinking": "quokkathought about permits", "signature": "x"}], False),
            ("assistant", [{"type": "tool_use", "id": "toolu_1", "name": "Bash", "input": {"command": "ls"}}], False),
            ("user", [{"type": "tool_result", "tool_use_id": "toolu_1", "is_error": False,
                       "content": "axolotloutput aws %s and %s" % (AWS, GITHUB)}], False),
            ("assistant", [{"type": "text", "text": "Sorted by marmalade date. I set password=%s" % PASSWORD}], False),
            ("user", "narwhalside errand", True)]
    put(project_dir(main, shop) / "11111111-1111-4111-8111-111111111111.jsonl", transcript(shop, "s1", rows), 0o600)
    put(project_dir(main, shop) / "s1" / "subagents" / "agent-a1.jsonl",
        transcript(shop, "s1", [("user", "narwhalside errand", True)], "a1"), 0o600)
    put(project_dir(work, code) / "22222222-2222-4222-8222-222222222222.jsonl",
        transcript(code, "s2", [("user", "Book the flamingo venue", False)]), 0o600)
    put(project_dir(main, shop) / "memory" / "MEMORY.md", "- [tabs](tabs.md)\n")
    put(project_dir(main, shop) / "memory" / "tabs.md",
        memory_md("tabs", "Use tabs, not spaces", "Tabs always. Token %s" % GITHUB))
    put(project_dir(work, code) / "memory" / "invoices.md",
        memory_md("invoices", "Invoices go out on Fridays", "Send them on Friday."))
    servers = {"mcpServers": {
        "fakegraph": {"command": "npx", "args": ["-y", "graph-mcp", "--api-key", MCP_ARG], "env": {"GRAPH_KEY": ANTHROPIC}},
        "fakeremote": {"type": "http", "url": "https://mcp.example.com/sse?key=" + MCP_QUERY,
                       "headers": {"Authorization": "Bearer " + GITHUB}}}}
    put(home / ".claude.json", json.dumps(dict(servers, projects={str(shop): servers})), 0o600)
    put(home / "Library" / "LaunchAgents" / "com.fake.nightly.plist", plistlib.dumps({
        "Label": "com.fake.nightly", "ProgramArguments": ["/opt/fake/run", "--key=" + PLIST_KEY],
        "EnvironmentVariables": {"SERVICE": PLIST_KEY}, "StartInterval": 3600}))
    return home


def snapshot(root, skip=("lite",)):
    """{path: (type, mode, bytes or link target)} for everything under root but the data folder."""
    root, out = Path(root), {}
    for folder, dirs, files in os.walk(str(root)):
        if Path(folder) == root:
            dirs[:] = [d for d in dirs if d not in skip]
        for name in dirs + files:
            p = Path(folder) / name
            mode = p.lstat().st_mode
            kind = "link" if stat.S_ISLNK(mode) else "dir" if stat.S_ISDIR(mode) else "file"
            body = os.readlink(str(p)) if kind == "link" else p.read_bytes() if kind == "file" else b""
            out[str(p.relative_to(root))] = (kind, stat.S_IMODE(mode), body)
    return out


class HomeCase(unittest.TestCase):
    """Each test gets its own fake home, and os.environ holds nothing else."""
    messy = True
    maxDiff = 2000

    def setUp(self):
        root = os.path.realpath(tempfile.mkdtemp(prefix="lite-test-"))
        self.addCleanup(shutil.rmtree, root, True)
        self.root = Path(root)
        if self.messy:
            self.home = messy_home(root)
        else:
            self.home = self.root / "home"
            self.home.mkdir()
            stubs(root)
        patch = mock.patch.dict(os.environ, clean_env(self.home), clear=True)
        patch.start()
        self.addCleanup(patch.stop)
        self.data = self.home / "lite"

    def lite(self, *args, **kw):
        """Run bin/lite. Returns (exit code, stdout and stderr together)."""
        r = subprocess.run([str(KIT / "bin" / "lite")] + list(args), input=kw.get("stdin", "").encode("utf-8"),
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=clean_env(self.home),
                           cwd=str(kw.get("cwd", self.root)), timeout=180)
        return r.returncode, r.stdout.decode("utf-8", "replace")

    def same(self, before, after):
        """Compare two snapshots and name only the paths that differ."""
        diff = sorted("%s: %s" % (k, "added" if k not in before else "gone" if k not in after else "changed")
                      for k in set(before) | set(after) if before.get(k) != after.get(k))
        self.assertEqual([], diff)

    def no_secrets(self, blob, where):
        """Also looks for the longest plain run of each key, since a search index splits on punctuation."""
        blob = (blob if isinstance(blob, bytes) else blob.encode("utf-8")).lower()
        for i, s in enumerate(SECRETS):
            run = max(re.findall(r"[A-Za-z0-9]+", s), key=len)
            for part in (s, run):
                self.assertFalse(part.lower().encode() in blob, "SECRETS[%d] is in %s" % (i, where))

    def no_secrets_in_data(self):
        """Every file in the data folder, apart from exact backups and git's own packed files."""
        for p in self.data.rglob("*"):
            if p.is_file() and not {"backups", ".git"} & set(p.relative_to(self.data).parts):
                self.no_secrets(p.read_bytes(), str(p.relative_to(self.data)))
