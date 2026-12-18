"""lite doctor: is everything in place? Says what it checked, not only what broke."""
import json
import os
import sqlite3
import tempfile
from pathlib import Path

from . import changes, core


def problems():
    """Fast checks the session hook can run every time."""
    d, bad = core.data(), []
    state = core.read_json(d / "installed.json")
    if not state or not state.get("changes"):
        return ["cyber-lite is not set up. Run %s setup" % core.tilde(changes.LITE)]
    for r in state["changes"]:
        p = Path(r["path"])
        if r["kind"] == "block" and changes.START not in core.read(p):
            bad.append("%s no longer loads your memory" % core.tilde(p))
        elif r["kind"] == "settings" and changes.hook_command() not in json_text(p):
            bad.append("%s lost the session check, or is not valid JSON" % core.tilde(p))
        elif r["kind"] == "link" and not p.exists():
            bad.append("%s is missing" % core.tilde(p))
    index = d / "memory" / "INDEX.md"
    if not index.exists():
        bad.append("the memory index is missing")
    elif index.stat().st_size > core.INDEX_CAP:
        bad.append("the memory index is over its size limit")
    if os.stat(str(d)).st_mode & 0o077:
        bad.append("other users on this Mac can open %s" % core.tilde(d))
    if "[remote" in core.read(d / ".git" / "config"):
        bad.append("%s has a git remote. It should have none" % core.tilde(d))
    return bad


def json_text(path):
    """Every string in a JSON file, joined, so quoting does not matter."""
    def walk(x):
        if isinstance(x, dict):
            return [s for v in x.values() for s in walk(v)]
        if isinstance(x, list):
            return [s for v in x for s in walk(v)]
        return [x] if isinstance(x, str) else []
    return "\n".join(walk(core.read_json(path, {})))


def claude_path():
    for d in os.environ.get("PATH", "").split(":") + [str(core.home() / ".local/bin"), str(core.home() / ".claude/local"),
                                                     "/opt/homebrew/bin", "/usr/local/bin"]:
        if d and os.access(os.path.join(d, "claude"), os.X_OK):
            return os.path.join(d, "claude")
    return None


def prove():
    """Ask a fresh session in an empty folder, in each account, what it knows."""
    claude, index = claude_path(), core.read(core.data() / "memory" / "INDEX.md")
    names = [l.split("](")[1].split(")")[0] for l in index.splitlines() if l.startswith("- [") and "](" in l]
    if not claude or not names:
        return [(False, "cannot ask Claude: " + ("no memories yet" if claude else "the claude command was not found"))]
    out = []
    for d in core.config_dirs():
        env = {k: v for k, v in os.environ.items()
               if k not in ("ANTHROPIC_API_KEY", "CLAUDE_CONFIG_DIR") and not k.startswith("CLAUDE")}
        if d != core.home() / ".claude":
            env["CLAUDE_CONFIG_DIR"] = str(d)
        with tempfile.TemporaryDirectory() as empty:
            code, text, err = core.run(
                [claude, "-p", "--tools", "", "--strict-mcp-config", "--no-session-persistence", "--output-format", "json",
                 "From your instructions only. First line: the file name of the last entry in your memory index. "
                 "Then in at most four short lines: who I am, my areas, and the systems I run. Say so if one is not listed."],
                timeout=180, cwd=empty, env=env)
        try:
            r = json.loads(text)
            said, failed = str(r.get("result", "")), r.get("is_error")
        except ValueError:
            said, failed = err or text, True
        if failed or code:
            out.append((False, "%s could not be asked: %s" % (core.tilde(d), core.redact(said.strip())[:200])))
        else:
            ok = names[-1].rsplit("/", 1)[-1].replace(".md", "") in said
            out.append((ok, "%s %s\n      %s" % (core.tilde(d), "knows your memory:" if ok else "does NOT know your memory:",
                                                core.redact(said.strip()).replace("\n", "\n      "))))
    return out


def main(with_proof=False):
    bad = problems()
    checks = [(False, b) for b in bad]
    if not bad:
        n = len(core.read_json(core.data() / "installed.json")["changes"])
        checks.append((True, "all %d changes are in place. Claude accounts covered: %d" % (n, len(core.config_dirs()))))
        size = (core.data() / "memory" / "INDEX.md").stat().st_size
        checks.append((True, "the memory index is %.1f KB of %d KB" % (size / 1024, core.INDEX_CAP // 1024)))
        checks.append((True, "%s is private and has no remote" % core.tilde(core.data())))
    try:
        db = sqlite3.connect("file:%s?mode=ro" % (core.private() / "search.db"), uri=True)
        ok = db.execute("pragma quick_check").fetchone()[0] == "ok"
        checks.append((ok, "search opens" if ok else "search is damaged. Delete private/search.db and search again"))
        db.close()
    except sqlite3.Error:
        checks.append((False, "search has not been built yet. Run any search to build it"))
    claude = claude_path()
    checks.append((bool(claude), "Claude Code is installed" if claude else "the claude command was not found"))
    for b in changes.plan()[1]:
        checks.append((False, "%s was left alone: %s" % (core.tilde(b["path"]), b["reason"])))
    waiting = [l for l in core.read(core.data() / "open.md").splitlines() if l.startswith("- ") and "Nothing right now" not in l]
    if with_proof:
        checks += prove()
    for ok, text in checks:
        print("%s  %s" % ("ok " if ok else "FIX", text))
    if waiting:
        print("--   %d questions are waiting in %s/open.md" % (len(waiting), core.tilde(core.data())))
    return 0 if all(ok for ok, _ in checks) else 1
