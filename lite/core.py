"""Shared pieces: where things are, safe file writes, frontmatter, redaction."""
import contextlib
import fcntl
import hashlib
import json
import os
import re
import subprocess
import tempfile
import unicodedata
from pathlib import Path

KIT = Path(__file__).resolve().parent.parent
VERSION = (KIT / "VERSION").read_text().strip()
INDEX_CAP = 8 * 1024


def home():
    return Path(os.environ["HOME"])


def data():
    """The data folder. ~/lite unless LITE_DATA or the kit's .data-dir says otherwise."""
    if os.environ.get("LITE_DATA"):
        return Path(os.environ["LITE_DATA"]).expanduser()
    note = KIT / ".data-dir"
    if note.exists():
        return Path(note.read_text().strip()).expanduser()
    return home() / "lite"


def private():
    return data() / "private"


def tilde(path):
    """Show a path with ~ in place of the home folder."""
    p, h = str(path), str(home())
    return "~" + p[len(h):] if p == h or p.startswith(h + "/") else p


def ensure_private():
    """Make the data folder skeleton. Mode 700, so other users on this Mac cannot read it."""
    for d in (data(), private()):
        d.mkdir(parents=True, exist_ok=True)
        os.chmod(str(d), 0o700)


def read(path, default=""):
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return default


def read_json(path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def write_bytes(path, content, mode=None):
    """Write through a temp file, so a crash never leaves half a file. Keeps the old mode."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if mode is None:
        mode = (path.stat().st_mode & 0o777) if path.exists() else 0o600
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".lite-")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(content)
        os.chmod(tmp, mode)
        os.replace(tmp, str(path))
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def write(path, text, mode=None):
    write_bytes(path, text.encode("utf-8"), mode)


def write_json(path, obj):
    write(path, json.dumps(obj, indent=2, ensure_ascii=False) + "\n")


def run(cmd, timeout=10, cwd=None, env=None, stdin=None):
    """Run a command. Returns (exit code, stdout, stderr). Never raises. 127 = not installed, 124 = timed out."""
    try:
        r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout,
                           cwd=str(cwd) if cwd else None, env=env,
                           **({"input": stdin.encode()} if stdin is not None else {"stdin": subprocess.DEVNULL}))
        return r.returncode, r.stdout.decode("utf-8", "replace"), r.stderr.decode("utf-8", "replace")
    except FileNotFoundError:
        return 127, "", "not installed"
    except subprocess.TimeoutExpired:
        return 124, "", "timed out"
    except OSError as e:
        return 126, "", str(e)


def config_dirs():
    """Every Claude config folder on this machine, ~/.claude first (listed even if missing)."""
    main = home() / ".claude"
    found = [main]
    marks = ("settings.json", ".claude.json", "projects", "CLAUDE.md")
    for p in sorted(home().glob(".claude*")):
        if p.is_dir() and any((p / m).exists() for m in marks):
            found.append(p)
    extra = [os.environ.get("CLAUDE_CONFIG_DIR", "")]
    for name in (".zshrc", ".zprofile", ".zshenv", ".bashrc", ".bash_profile", ".profile", ".config/fish/config.fish"):
        for quoted, plain in re.findall(r"CLAUDE_CONFIG_DIR[=\s]+(?:[\"']([^\"'\n]+)|((?:\\.|[^\"'\s;])+))", read(home() / name)):
            extra.append(quoted or re.sub(r"\\(.)", r"\1", plain))
    for e in extra:
        e = e.replace("${HOME}", str(home())).replace("$HOME", str(home()))
        p = Path(e).expanduser() if e and "$" not in e else None
        if p and p.is_dir():
            found.append(p)
    out, seen = [], set()
    for p in found:
        real = os.path.realpath(str(p))
        if real not in seen:
            seen.add(real)
            out.append(p)
    return out


def parse(text):
    """Split a Markdown file into (frontmatter dict, body). Flat `key: value` lines; one nested level is flattened."""
    m = re.match(r"\A---\n(.*?)\n---\n?(.*)\Z", text, re.S)
    if not m:
        return {}, text
    meta = {}
    for line in m.group(1).split("\n"):
        kv = re.match(r"\s*([\w-]+):\s*(.*)$", line)
        if kv and kv.group(2):
            meta[kv.group(1)] = kv.group(2).strip().strip("\"'")
    return meta, m.group(2).strip()


def one_line(text):
    """No character that any reader could take for a new line, so a value can never add a setting of its own."""
    return re.sub(r"[\x00-\x1f\x7f\x85\u2028\u2029]+", " ", str(text)).strip()


def render(meta, body):
    lines = ["%s: %s" % (k, one_line(v)) for k, v in meta.items() if v not in (None, "")]
    return "---\n" + "\n".join(lines) + "\n---\n\n" + body.strip() + "\n"


def slug(text):
    """A file name from any text. Letters a file name cannot carry leave a short code, so two names never become one."""
    plain = unicodedata.normalize("NFKD", text)
    plain = "".join(c for c in plain if not unicodedata.combining(c))
    out = re.sub(r"[^a-z0-9]+", "-", plain.lower()).strip("-")[:60].strip("-")
    if not out or any(ord(c) > 127 and unicodedata.category(c)[0] in "LNS" for c in plain):
        out = (out + "-" + hashlib.sha1(text.encode("utf-8", "replace")).hexdigest()[:6]).strip("-")
    return out


SECRET = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)"
    r"|\b(?:sk|pk|rk)[-_][A-Za-z0-9_-]{16,}"
    r"|\bgh[pousr]_[A-Za-z0-9]{20,}|\bgithub_pat_\w{20,}|\bglpat-[\w-]{16,}"
    r"|\bxox[abeprs]-[\w-]{10,}|\bAKIA[0-9A-Z]{16}\b|\bAIza[\w-]{30,}|\bya29\.[\w.-]{20,}"
    r"|(?<!\d)\d{8,10}:[A-Za-z0-9_-]{35}(?![\w-])"
    r"|\beyJ[\w-]{10,}\.[\w-]{10,}\.[\w-]+|\btskey-[\w-]{10,}"
    r"|(?<=://)[^/\s:@]+:[^/\s@]+(?=@)", re.S)
ASSIGNED = re.compile(
    r"(?i)([\w-]*(?:api[_-]?key|secret|token|passw(?:or)?d|passphrase|private[_-]?key)[\w-]*[\"']?\s*[:=]\s*)"
    r"(\"[^\"\n]{4,}\"?|'[^'\n]{4,}'?|(?:Bearer|Basic)\s+\S+|[^\s\"',;]{6,})")


def redact(text):
    """Blank out anything that looks like a key or password. Use on everything shown or stored."""
    return ASSIGNED.sub(r"\1[hidden]", SECRET.sub("[hidden]", text))


@contextlib.contextmanager
def locked():
    """One writer at a time, so two sessions never lose each other's notes."""
    ensure_private()
    with open(str(private() / "notes.lock"), "a") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield


def git_data(*args):
    return run(["git", "-c", "user.name=lite", "-c", "user.email=lite@localhost", "-c", "commit.gpgsign=false",
                "-C", str(data())] + list(args), timeout=60)


def save(message):
    """Commit the data folder locally. It has no remote."""
    if (data() / ".git").exists():
        git_data("add", "-A")
        if git_data("diff", "--cached", "--quiet")[0] == 1:
            git_data("commit", "-q", "-m", message)
