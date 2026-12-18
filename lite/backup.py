"""lite backup: an encrypted copy of the data folder, made with restic. Only the user holds the key.

Moving to a new Mac, or after losing the old one. Do this BEFORE `lite setup`, while ~/lite does not exist yet:
  1. brew install restic, get the kit, and plug in the drive if the backup is on one.
  2. In the Terminal app: lite backup restore ~/lite --from DEST    (DEST as given to setup. Asks for the key)
  3. lite setup                      connects Claude on this Mac to the restored folder
  4. lite backup setup DEST          asks for the same key, then carries on with the same backup
Leave out FOLDER to list the copies, and add --id ID to take an older one.
"""
import argparse
import contextlib
import fcntl
import getpass
import hashlib
import json
import os
import platform
import re
import secrets
import shutil
import stat
import sys
import tempfile
import time
from pathlib import Path

from . import core

TAG, SERVICE, FOLDER, VOLUMES = "cyber-lite", "cyber-lite-backup", "cyber-lite-backup", "/Volumes"
LETTERS = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0 O 1 I, which are easy to mix up
CLOUD = {"s3": ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"), "b2": ("B2_ACCOUNT_ID", "B2_ACCOUNT_KEY")}
HOUR, DAY = 3600, 86400
REASONS = {10: "there is no backup at that place", 11: "another program is using the backup", 12: "the key does not open it",
           124: "it took too long and was stopped", 127: "restic is not installed. Run: brew install restic",
           3: "some files could not be read"}


UNREACHABLE = re.compile(r"(?i)timed? ?out|too long|unreachable|no route|refused|reset by peer|no such host|not resolve|"
                         r"unexpected EOF|connection (?:closed|lost)|network|ssh exited|unable to (?:start|open).*(?:sftp|ssh)")


class Stop(Exception):
    """Something the user should read. The message is the whole story."""


class Away(Stop):
    """The drive is not plugged in. Calm, not a failure."""


def config():
    c = core.read_json(core.private() / "backup.json")
    return c if isinstance(c, dict) and c.get("repo") else {}


def note(cfg, **new):
    cfg.update(new)
    core.write_json(core.private() / "backup.json", cfg)


# Where it goes

def present(repo):
    """False when a folder destination is not there right now, such as a drive that is not plugged in."""
    if not repo.startswith("/"):
        return True
    place = Path(repo).parent
    if repo.startswith(VOLUMES + "/") and not os.path.ismount(os.path.join(VOLUMES, place.relative_to(VOLUMES).parts[0])):
        return False  # a leftover empty folder here must not be filled in the drive's place
    return place.is_dir()


def destination(dest):
    """Check what the user typed and return the address restic uses."""
    remote = re.match(r"(sftp|s3|b2):", dest)
    place = Path(os.path.realpath(os.path.expanduser(dest)))
    if "github" in (dest if remote else dest + str(place)).lower():
        raise Stop("Backups never go to GitHub. Choose a drive, your own Mac mini or your own storage bucket.")
    if dest.startswith("sftp:"):
        if not re.match(r"^sftp:(?:\w[\w.-]*@)?\w[\w.-]*:[^\s:]+$", dest):
            raise Stop("Write it like this: sftp:you@mac-mini:/Users/Shared/backup")
        return dest
    if remote:
        if "@" in dest or "?" in dest or not re.match(r"^(s3:(https://)?[\w.-]+(:\d+)?/\S+|b2:[\w.-]+(:\S+)?)$", dest):
            raise Stop("Write it like this, without any key in it: s3:s3.amazonaws.com/bucket or b2:bucket:folder")
        return dest
    repo = str(place if place.name == FOLDER else place / FOLDER)
    if not present(repo):
        raise Away("%s is not there. If it is a drive, plug it in first." % core.tilde(Path(repo).parent))
    for p in [Path(repo)] + list(Path(repo).parents):
        if p.exists() and core.data().exists() and os.path.samefile(str(p), str(core.data())):
            raise Stop("That is inside the data folder itself. Choose somewhere else, best on another disk.")
        if (p / ".git").exists():
            raise Stop("%s is a git repo, so a backup there could be pushed. Choose another folder." % core.tilde(p))
    return repo


# The key. It lives in the Keychain and the user's password manager, and is never in a command line or a file.

def account(repo, what="key"):
    return "%s-%s" % (what, hashlib.sha256(repo.encode()).hexdigest()[:12])


def stored(repo, what="key"):
    code, out, _ = core.run(["security", "find-generic-password", "-s", SERVICE, "-a", account(repo, what), "-w"], timeout=20)
    return out.strip() if code == 0 else ""


def store(repo, value, what="key"):
    if re.search(r"[\s\"'\\]", value) or not value:
        raise Stop("That key is empty or has characters a key cannot have.")
    core.run(["security", "-i"], timeout=20, stdin='add-generic-password -U -s %s -a %s -l "%s" -w "%s"\n'
             % (SERVICE, account(repo, what), SERVICE, value))
    if stored(repo, what) != value:
        raise Stop("The key could not be saved in the Keychain. Nothing was backed up.")


def typed_key():
    raw = re.sub(r"[\s-]", "", getpass.getpass("Backup key (nothing shows while you type): ")).upper()
    return "-".join(raw[i:i + 4] for i in range(0, len(raw), 4))


def person_only():
    if "CLAUDECODE" in os.environ or not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise Stop("Open the Terminal app and run this yourself, so the key never passes through Claude.")


def cloud_keys(repo, ask=False):
    """The bucket's own sign-in, as {variable: value}."""
    out = {}
    for name in CLOUD.get(repo[:2] if repo[2:3] == ":" else "", ()):
        out[name] = getpass.getpass("%s (nothing shows while you type): " % name).strip() if ask else stored(repo, name)
    return out


# Running restic

def restic(repo, key, *args, timeout=120, cloud=None):
    found = shutil.which("restic") or next((p for p in ("/opt/homebrew/bin/restic", "/usr/local/bin/restic")
                                            if os.access(p, os.X_OK)), "restic")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("RESTIC_", "AWS_", "B2_"))}
    env.update(cloud_keys(repo) if cloud is None else cloud, RESTIC_PASSWORD=key)
    cmd = [found, "-r", repo, "-o", "sftp.args=-o BatchMode=yes -o ConnectTimeout=15 -o ServerAliveInterval=15"]
    cmd += ["--cache-dir", str(core.private() / "restic-cache")] if core.private().is_dir() else ["--no-cache"]
    code, out, err = core.run(cmd + list(args), timeout=timeout, env=env)
    if code == 11:  # a run that was killed leaves a lock. This clears only locks whose owner is gone
        core.run(cmd + ["unlock"], timeout=120, env=env)
        code, out, err = core.run(cmd + list(args), timeout=timeout, env=env)
    return code, out, err


def must(result, doing):
    code, out, err = result
    if code:
        lines = [l for l in err.strip().splitlines() if l.strip()]
        for i, l in enumerate(lines):
            if l.startswith("{"):
                with contextlib.suppress(ValueError, AttributeError):
                    lines[i] = json.loads(l).get("message") or l
        detail = ([l for l in lines if l.startswith("Fatal")] or lines or ["no reason given"])[-1]
        raise Stop("%s failed: %s" % (doing, REASONS.get(code) or core.redact(detail)[:300]))
    return out


def has_backup(repo, cloud=None):
    """Is there a restic backup at this address? Asked with a wrong key on purpose."""
    result = restic(repo, "not-the-key", "cat", "config", cloud=cloud)
    if result[0] not in (0, 10, 12):
        if repo.startswith("sftp:"):
            print("Check that this works without asking for a password: ssh %s" % repo.split(":")[1])
        must(result, "Reaching %s" % repo)
    return result[0] != 10


def copies(repo, key, cloud=None):
    """This kit's snapshots, oldest first."""
    out = must(restic(repo, key, "snapshots", "--tag", TAG, "--json", "--no-lock", cloud=cloud), "Reading the backup")
    return sorted(json.loads(out) or [], key=lambda s: s["time"])


def source():
    return os.path.realpath(str(core.data()))  # restic would save only the link if this were one


def skipped(rel):
    """Not backed up: the search index, which can be rebuilt, restic's cache, and lock files."""
    return bool(re.match(r"private/(search\.db[^/]*|restic-cache|[^/]*\.lock)$|\.git/index\.lock$", rel))


def fingerprints(root):
    """{path: ((kind, mode, content hash), change marks)} for everything that gets backed up."""
    out = {}
    for folder, dirs, files in os.walk(root):
        rel = os.path.relpath(folder, root)
        for name in list(dirs) + files:
            path, r = os.path.join(folder, name), os.path.normpath(os.path.join(rel, name))
            if skipped(r):
                if name in dirs:
                    dirs.remove(name)
                continue
            try:
                s = os.lstat(path)
                if stat.S_ISLNK(s.st_mode):
                    what = ("link", 0, os.readlink(path))
                elif stat.S_ISDIR(s.st_mode):
                    what = ("folder", stat.S_IMODE(s.st_mode), "")
                elif stat.S_ISREG(s.st_mode):
                    h = hashlib.sha256()
                    with open(path, "rb") as f:
                        for part in iter(lambda: f.read(1 << 20), b""):
                            h.update(part)
                    what = ("file", stat.S_IMODE(s.st_mode), h.hexdigest())
                else:
                    continue
            except OSError:
                what, s = ("unreadable", 0, ""), None
            out[r] = (what, s and what[0] == "file" and (s.st_mtime_ns, s.st_ctime_ns, s.st_size))
    return out


@contextlib.contextmanager
def only_one():
    core.ensure_private()
    with open(str(core.private() / "backup.lock"), "a") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise BlockingIOError
        yield


def snapshot(repo, key, host, cloud=None):
    """Make one copy. Returns its id."""
    root = source()
    plain = re.sub(r"([\\*?\[])", r"\\\1", root)
    args = ["backup", "--quiet", "--json", "--tag", TAG, "--host", host]
    for pattern in ("private/search.db*", "private/restic-cache", "private/*.lock", ".git/index.lock"):
        args += ["--exclude", plain + "/" + pattern]
    for _ in range(2):  # a file that vanished halfway is gone the second time
        result = restic(repo, key, *(args + [root]), timeout=6 * HOUR, cloud=cloud)
        if result[0] != 3:
            break
    return json.loads(must(result, "The backup").strip().splitlines()[-1])["snapshot_id"]


def prune(cfg, key):
    """Thin out old copies, at most once a week. A failure here does not spoil the backup that was just made."""
    if time.time() - cfg.get("last_prune", 0) < 7 * DAY:
        return
    code, _, err = restic(cfg["repo"], key, "forget", "--quiet", "--tag", TAG, "--keep-daily", "14", "--keep-weekly", "8",
                          "--keep-monthly", "12", "--prune", timeout=2 * HOUR)
    if code:
        note(cfg, prune_error=REASONS.get(code) or core.redact(err.strip())[-300:])
    else:
        note(cfg, last_prune=int(time.time()), prune_error="")


def put_back(repo, key, copy, folder, cloud=None):
    must(restic(repo, key, "restore", "%s:%s" % (copy["id"], copy["paths"][0]), "--target", str(folder), "--verify", "--quiet",
                timeout=6 * HOUR, cloud=cloud), "Restoring")


def prove(repo, key, host, cloud=None):
    """Make a copy, restore it into an empty temporary folder and compare it with the live files. Returns what was done."""
    before = fingerprints(source())
    made = snapshot(repo, key, host, cloud)
    after = fingerprints(source())
    steady = {p for p in before if before[p] == after.get(p)}
    temp = os.path.realpath(tempfile.mkdtemp(prefix="lite-restore-"))
    try:
        copy = next(s for s in copies(repo, key, cloud) if s["id"] == made)
        put_back(repo, key, copy, temp, cloud)
        got = fingerprints(temp)
    finally:
        for folder, _, _ in os.walk(temp):
            os.chmod(folder, 0o700)
        shutil.rmtree(temp, ignore_errors=True)
    wrong = sorted(p for p in steady if p not in got or got[p][0] != before[p][0])
    if wrong:
        raise Stop("The test restore does NOT match: %d differ, such as %s" % (len(wrong), wrong[0]))
    moved = len((set(before) | set(after) | set(got)) - steady)
    text = "Restored it into an empty folder: all %d files match byte for byte." % sum(before[p][0][0] == "file" for p in steady)
    if moved:
        text += ("\n%d changed while the backup ran, so they have no fixed version to compare with. "
                 "restic checked those against its own checksums." % moved)
    return text


# Commands

def setup(dest):
    person_only()
    if not core.data().is_dir():
        raise Stop("There is nothing to back up yet. Run lite setup first. To get a backup back: lite backup restore --help")
    repo = destination(dest)
    with only_one():
        old, host = config(), platform.node() or "mac"
        cloud = cloud_keys(repo, ask=True)
        exists, key = has_backup(repo, cloud), stored(repo)
        if exists:
            if not key or restic(repo, key, "cat", "config", cloud=cloud)[0] == 12:
                print("There is already a backup here. Type its key, the one you saved in your password manager.")
                key = typed_key()
            have = copies(repo, key, cloud)
            if have and old.get("repo") != repo:
                print("It holds %d copies, the newest from %s on %s.\nIf you want that data on this Mac, stop here and restore it "
                      "first: lite backup restore --help" % (len(have), have[-1]["time"][:16].replace("T", " "), have[-1]["hostname"]))
                if input("Add this Mac's folder to it? Type yes: ").strip().lower() != "yes":
                    raise Stop("Stopped. Nothing was changed.")
        else:
            if key:
                print("The key you saved earlier for this place will be used again.")
            else:
                key = "-".join("".join(secrets.choice(LETTERS) for _ in range(4)) for _ in range(8))
                print("This is your backup key. It is shown only this once:\n\n    %s\n\nSave it in your password manager now. "
                      "If you lose it, the backup is lost. Nobody can recover it." % key)
            for left in (2, 1, 0):
                if input("When it is saved, type the last group of the key: ").strip().upper() == key[-4:]:
                    break
                print("That is not the last group." + (" Try again." if left else ""))
            else:
                raise Stop("Stopped. Nothing was backed up. Run this again when you can save the key.")
        store(repo, key)
        for name, value in cloud.items():
            store(repo, value, name)
        if not exists:
            must(restic(repo, key, "init", "--quiet"), "Making the backup")
        print("Making the first backup, then a test restore. This can take a while.", flush=True)
        print(prove(repo, key, host))
        now = int(time.time())
        note({}, repo=repo, host=host, set_up=now, last_try=now, last_good=now, last_error="", last_prune=now)
    print("Backup is set up: %s" % core.tilde(repo))
    if old and old["repo"] != repo:
        print("The earlier backup at %s was left in place and no longer gets new copies." % core.tilde(old["repo"]))
    if repo.startswith("/") and os.stat(repo).st_dev == os.stat(source()).st_dev:
        print("This folder is on the same disk as your data. It only helps if another app copies it off this Mac.")


def chosen():
    cfg = config()
    if not cfg:
        raise Stop("No backup is set up. In the Terminal app, run: lite backup setup DEST")
    return cfg


def ready():
    cfg = chosen()
    if not present(cfg["repo"]):
        raise Away("The backup drive is not plugged in. The backup runs again once it is.")
    key = stored(cfg["repo"])
    if not key:
        raise Stop("The backup key is not in this Mac's Keychain. In the Terminal app, run: lite backup setup DEST")
    return cfg, key


def run_now(check=False):
    """One backup, with the outcome written down either way. Returns what to say."""
    with only_one():
        cfg = config()
        try:
            cfg, key = ready()
            note(cfg, last_try=int(time.time()))
            if check:
                said = prove(cfg["repo"], key, cfg["host"])
                must(restic(cfg["repo"], key, "check", timeout=HOUR), "Checking the older copies")
            else:
                snapshot(cfg["repo"], key, cfg["host"])
                said = "Backed up to %s" % core.tilde(cfg["repo"])
        except Away:
            raise
        except Exception as e:  # whatever went wrong, it must show up in problem()
            if cfg and not present(cfg["repo"]):
                raise Away("The backup drive was unplugged before the backup finished.")
            if cfg and not cfg["repo"].startswith("/") and UNREACHABLE.search(str(e)):
                note(cfg, last_miss=str(e)[:300])
                raise Away("%s cannot be reached right now. The backup tries again later." % cfg["repo"])
            if cfg:
                note(cfg, last_error=str(e) if isinstance(e, Stop) else core.redact(repr(e))[:300])
            raise
        note(cfg, last_good=int(time.time()), last_error="", last_miss="")
        prune(cfg, key)
    return said


def restore(folder, source_dest="", wanted=""):
    if source_dest:
        repo = destination(source_dest)
        key, cloud = stored(repo), cloud_keys(repo)
        if not key or not all(cloud.values()):
            person_only()
            key, cloud = key or typed_key(), cloud_keys(repo, ask=True)
    else:
        cfg, key = ready()
        repo, cloud = cfg["repo"], None
    target = Path(os.path.abspath(os.path.expanduser(folder))) if folder else None
    if target and os.path.lexists(str(target)) and not (target.is_dir() and not any(target.iterdir())):
        raise Stop("%s is not an empty folder. Choose a new or empty one." % core.tilde(target))
    have = copies(repo, key, cloud)
    if not folder:
        for s in have:
            print("%s  %s  %s" % (s["id"][:8], s["time"][:16].replace("T", " "), s["hostname"]))
    have = [s for s in have if s["id"].startswith(wanted)]
    if not have:
        raise Stop("There is no such copy in this backup.")
    if not folder:
        return
    if not present(str(target / "x")) and str(target).startswith(VOLUMES + "/"):
        raise Away("That drive is not plugged in.")
    if len({s["hostname"] for s in have}) > 1:
        raise Stop("This backup holds copies from more than one Mac: %s.\nRun the same without a folder to list them, "
                   "then choose one with --id." % ", ".join(sorted({s["hostname"] for s in have})))
    target.parent.mkdir(parents=True, exist_ok=True)
    part = Path(tempfile.mkdtemp(prefix=".lite-restore-", dir=str(target.parent)))  # moved into place only when complete
    try:
        put_back(repo, key, have[-1], part, cloud)
        if source_dest:  # these describe the old Mac, not this one
            for name in ("private/backup.json", "installed.json", "private/report.json", "private/report.md"):
                with contextlib.suppress(FileNotFoundError):
                    (part / name).unlink()
        os.chmod(str(part), 0o700)
        if target.exists():
            target.rmdir()
        os.rename(str(part), str(target))
    finally:
        shutil.rmtree(str(part), ignore_errors=True)
    print("Restored the copy from %s into %s" % (have[-1]["time"][:16].replace("T", " "), core.tilde(target)))


def ago(then):
    hours = int(max(0, time.time() - then) // HOUR)
    return "%d days ago" % (hours // 24) if hours >= 48 else "%d hours ago" % hours if hours else "less than an hour ago"


def status():
    cfg = chosen()
    print("Goes to:    %s\nLast good:  %s" % (core.tilde(cfg["repo"]), ago(cfg.get("last_good", 0))))
    if not present(cfg["repo"]):
        print("Right now:  the drive is not plugged in")
    for label, name in (("Last error: ", "last_error"), ("Last try could not reach it: ", "last_miss"), ("Old copies could not be thinned out: ", "prune_error")):
        if cfg.get(name):
            print(label + cfg[name])


def off():
    cfg = chosen()
    with only_one():
        (core.private() / "backup.json").unlink()
        shutil.rmtree(str(core.private() / "restic-cache"), ignore_errors=True)
    print("Backups are off. The copies at %s were left there, and the key is still in your Keychain as %s.\n"
          "Delete them yourself if you want them gone." % (core.tilde(cfg["repo"]), SERVICE))


def due():
    """Is it time for `backup now`? Once a day, and not again within an hour of a failed try."""
    cfg, now = config(), time.time()
    return bool(cfg and present(cfg["repo"]) and now - cfg.get("last_good", 0) > 20 * HOUR and now - cfg.get("last_try", 0) > HOUR)


def problem():
    """Empty, or one plain sentence for the session hook. Reads one small file, so it is fast."""
    cfg = config()
    if cfg.get("last_error"):
        return "the last backup did not work: %s" % cfg["last_error"].splitlines()[0]
    if cfg and time.time() - cfg.get("last_good", 0) > 3 * DAY:
        why = "Run: lite backup now" if present(cfg["repo"]) else "Plug in the backup drive, then run: lite backup now"
        return "the last good backup was %s. %s" % (ago(cfg.get("last_good", 0)), why)
    return ""


def add_parser(sub):
    doc = {"description": __doc__, "formatter_class": argparse.RawDescriptionHelpFormatter}
    p = sub.add_parser("backup", help="keep an encrypted copy that only you can open", **doc)
    s = p.add_subparsers(dest="action", metavar="ACTION")
    s.required = True
    s.add_parser("setup", help="choose where it goes and get your key. Run this yourself in Terminal").add_argument(
        "dest", metavar="DEST", help="a folder on a drive, sftp:you@mac-mini:/folder, s3:address/bucket or b2:bucket:folder")
    s.add_parser("now", help="back up now").add_argument("--quiet", action="store_true", help="say nothing")
    s.add_parser("check", help="back up, restore into an empty folder and compare")
    r = s.add_parser("restore", help="put a copy into an empty folder", **doc)
    r.add_argument("folder", nargs="?", default="", metavar="FOLDER", help="leave out to list the copies")
    r.add_argument("--from", dest="source", default="", metavar="DEST", help="where the backup is, on a Mac that has none set up")
    r.add_argument("--id", default="", help="an older copy")
    s.add_parser("status", help="when it last worked")
    s.add_parser("off", help="stop backing up. Leaves the copies and the key")


def main(args):
    quiet = getattr(args, "quiet", False)
    try:
        if args.action in ("now", "check"):
            said = run_now(args.action == "check")
            if not quiet:
                print(said)
        elif args.action == "restore":
            restore(args.folder, args.source, args.id)
        elif args.action == "setup":
            setup(args.dest)
        else:
            {"status": status, "off": off}[args.action]()
        return 0
    except BlockingIOError:
        if not quiet:
            print("Another backup is running. Nothing was started.")
        return 0 if args.action == "now" else 1
    except (KeyboardInterrupt, EOFError):
        print("\nStopped.")
        return 1
    except Stop as e:
        if not quiet:
            print(e)
        return 0 if isinstance(e, Away) and args.action == "now" else 1
