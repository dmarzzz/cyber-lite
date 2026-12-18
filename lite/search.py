"""Search over lite's memory, Claude's memories and past sessions. The index can be deleted at any time."""
import fcntl
import hashlib
import json
import os
import re
import sqlite3
import time
from pathlib import Path

from . import core, memory

SCHEMA = 2
CHUNK = 1500
TABLES = """
CREATE TABLE files(id INTEGER PRIMARY KEY, path TEXT UNIQUE, kind TEXT, boost REAL, mtime INTEGER, size INTEGER,
  offset INTEGER, tail TEXT, title TEXT, cwd TEXT);
CREATE TABLE chunks(id INTEGER PRIMARY KEY, file INTEGER, cwd TEXT, at TEXT);
CREATE INDEX chunks_file ON chunks(file);
CREATE VIRTUAL TABLE words USING fts5(title, text, tokenize='porter unicode61 remove_diacritics 2');
"""
BOOST = {"memory": 2.5, "task": 1.5, "system": 2.5, "claude-memory": 2.0, "project": 1.5, "instructions": 1.5, "session": 1.0}
COMMON = set("a an and are as at be by do does for from how i in is it my of on or our that the this to was we what "
             "when where which who why with you".split())


# The database

def _open(broken=0):
    """Open the index, making a new one if it is missing, old or broken. `broken` is the inode of a known bad file."""
    core.ensure_private()
    path = core.private() / "search.db"
    with open(str(core.private() / "search.lock"), "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        for last in (False, True):
            if path.exists() and path.stat().st_ino == broken:
                for end in ("", "-wal", "-shm"):
                    if os.path.exists(str(path) + end):
                        os.unlink(str(path) + end)
            os.close(os.open(str(path), os.O_CREAT | os.O_RDWR, 0o600))
            os.chmod(str(path), 0o600)
            db = sqlite3.connect(str(path), timeout=20, isolation_level=None)
            try:
                if path.stat().st_size == 0:
                    db.execute("PRAGMA journal_mode=WAL")
                    db.executescript("BEGIN;" + TABLES + "PRAGMA user_version=%d;COMMIT;" % SCHEMA)
                if db.execute("PRAGMA user_version").fetchone()[0] == SCHEMA:
                    db.execute("PRAGMA synchronous=NORMAL")
                    return db
                problem = sqlite3.DatabaseError("old index")
            except sqlite3.DatabaseError as e:
                problem = e
            db.close()
            if last or (str(problem) != "old index" and not _is_broken(problem)):
                raise problem
            broken = path.stat().st_ino


def _is_broken(e):
    return any(w in str(e) for w in ("malformed", "not a database", "no such", "corrupt", "vtable"))


def _use(work):
    """Run work(db). If the index turns out to be damaged, rebuild it and try once more."""
    broken = 0
    while True:
        db = _open(broken)
        try:
            return work(db)
        except sqlite3.DatabaseError as e:
            if broken or not _is_broken(e):
                raise
            broken = (core.private() / "search.db").stat().st_ino
        finally:
            db.close()


# What to index

def _sources():
    """Every file to index as (kind, path, cwd, stat): small files first, then sessions, newest first."""
    files, sessions, seen, root = [], [], set(), core.data()

    def add(into, kind, path, cwd=""):
        try:
            st = os.stat(str(path))
        except OSError:
            return
        if (st.st_dev, st.st_ino) not in seen:
            seen.add((st.st_dev, st.st_ino))
            into.append((kind, str(path), str(cwd), st))
    for kind, pattern in (("memory", "memory/*.md"), ("memory", "areas/*/memory/*.md"), ("system", "systems/*.md"),
                          ("project", "areas/*/area.md"), ("project", "areas/*/projects/*.md"), ("task", "areas/*/tasks/*.md")):
        for p in sorted(root.glob(pattern)):
            if p.name != "INDEX.md":
                add(files, kind, p)
    repos = [Path(str(i["path"])).expanduser() for i in
             memory.report_projects(core.read_json(core.private() / "report.json", {}))]
    for folder in core.config_dirs() + repos:
        for name in ("CLAUDE.md", "AGENTS.md"):
            add(files, "instructions", folder / name, folder)
    for config in core.config_dirs():
        for project in sorted((config / "projects").glob("*")):
            for p in sorted(project.glob("memory/*.md")):
                add(files, "claude-memory", p, project)  # the real folder is looked up when it is indexed
            for p in project.glob("*.jsonl"):
                add(sessions, "session", p)
    return files + sorted(sessions, key=lambda s: -s[3].st_mtime_ns)


def _clean(text):
    """Redact, drop endless unbroken runs (encoded files), and make the text safe to store."""
    text = re.sub(r"[!-~]{1000,}", "[long data]", text)
    return core.redact(text).encode("utf-8", "replace").decode("utf-8").replace("\0", "")


def _pieces(text):
    """Cut text into parts of about CHUNK characters, at a line or word end where there is one."""
    while len(text) > CHUNK * 1.3:
        at = max(text.rfind("\n", CHUNK // 2, CHUNK), 0) or max(text.rfind(" ", CHUNK // 2, CHUNK), 0) or CHUNK
        yield text[:at]
        text = text[at:].lstrip()
    if text.strip():
        yield text


def _said(entry):
    """(is this the user, text) for something typed or answered. Text is "" for everything else."""
    kind, message = entry.get("type"), entry.get("message")
    origin = entry.get("origin")
    if kind not in ("user", "assistant") or not isinstance(message, dict) or any(
            entry.get(k) for k in ("isMeta", "isSidechain", "isCompactSummary", "isVisibleInTranscriptOnly",
                                   "isApiErrorMessage", "toolUseResult")) or (
            isinstance(origin, dict) and origin.get("kind", "human") != "human"):
        return False, ""
    content = message.get("content")
    if isinstance(content, list):
        content = "\n".join(str(b.get("text") or "") for b in content if isinstance(b, dict) and b.get("type") == "text")
    text = content if isinstance(content, str) else ""
    if kind == "user":
        text = re.sub(r"<system-reminder>.*?(</system-reminder>|\Z)", "", text, flags=re.S).strip()
        if re.match(r"<(command-|local-command|task-notification|bash-)|\[Request interrupted|Caveat: The messages", text):
            text = ""
    return kind == "user", text.strip()


def _read_session(path, offset, deadline):
    """Read a transcript from a byte offset. Returns (chunks, new offset, title, first cwd, finished)."""
    chunks, parts, size, title, first, cwd, at, finished = [], [], 0, "", "", "", "", True

    def flush():
        if parts:
            chunks.extend((cwd, at, "", piece) for piece in _pieces("\n\n".join(parts)))
            del parts[:]
    with open(path, "rb") as f:
        f.seek(offset)
        for line in f:
            whole = line.endswith(b"\n")
            # Quotes inside text are escaped, so these only match real fields. Skips most bytes without parsing.
            if whole and (b'"tool_result"' in line or b'"text"' not in line and b'"user"' not in line):
                offset += len(line)
                continue
            try:
                entry = json.loads(line)
            except (ValueError, RecursionError):
                if not whole:
                    break  # still being written, read it next time
                entry = None
            offset += len(line)
            user, text = _said(entry) if isinstance(entry, dict) else (False, "")
            if text:
                text, here = _clean(text), str(entry.get("cwd") or cwd)
                if here != cwd or size > CHUNK or (user and size > CHUNK // 3):
                    flush()
                    size = 0
                if not parts:
                    cwd, at = here, str(entry.get("timestamp") or "")
                first = first or cwd
                title = title or (memory._cut(text, 100) if user else "")
                parts.append("> " + text if user else text)
                size += len(text)
            if deadline and time.monotonic() > deadline:
                finished = False
                break
    flush()
    return chunks, offset, title, first, finished


def _read_file(kind, path, cwd, mtime):
    """Returns (chunks, title, cwd, boost) for a Markdown file."""
    meta, body = core.parse(_clean(core.read(path)[:2000000]))
    title = meta.get("name") or Path(path).stem
    if kind == "instructions":
        title = Path(path).name + " in " + core.tilde(cwd)
    elif kind == "claude-memory":
        cwd = memory.project_cwd(cwd)
    elif kind == "project":
        cwd = str(Path(meta["path"]).expanduser()) if meta.get("path") else ""
    elif kind == "system" and meta.get("status", "").lower() == "retired":
        title += " (retired, do not use)"
    about = meta.get("description", "")
    text = body if body.startswith(about) else about + "\n\n" + body
    at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(mtime / 1e9))
    correction = meta.get("type") in ("correction", "feedback")
    return [(cwd, at, title, p) for p in _pieces(text or title)], title, cwd, BOOST[kind] * (1.3 if correction else 1)


# Indexing

def _tail(path, offset):
    """A mark of the bytes just before the offset, to tell a file that grew from one that was rewritten."""
    with open(path, "rb") as f:
        f.seek(max(0, offset - 256))
        return hashlib.sha1(f.read(min(offset, 256))).hexdigest()


def _forget(db, file_id):
    db.execute("DELETE FROM words WHERE rowid IN (SELECT id FROM chunks WHERE file=?)", (file_id,))
    db.execute("DELETE FROM chunks WHERE file=?", (file_id,))
    db.execute("DELETE FROM files WHERE id=?", (file_id,))


def _index(db, kind, path, cwd, st, deadline):
    """Index one file. Runs inside a transaction, and looks again in case another process just did it."""
    row = db.execute("SELECT id, mtime, size, offset, tail, title, cwd FROM files WHERE path=?", (path,)).fetchone()
    if row and row[1:3] == (st.st_mtime_ns, st.st_size):
        return True
    finished, boost, offset, tail, title = True, BOOST[kind], 0, "", ""
    if kind == "session":
        grew = row and st.st_size > row[3] and st.st_size != row[2] and _tail(path, row[3]) == row[4]
        chunks, offset, title, cwd, finished = _read_session(path, row[3] if grew else 0, deadline)
        tail = _tail(path, offset)
        if grew:
            title, cwd = row[5] or title, row[6] or cwd
    else:
        grew = False
        chunks, title, cwd, boost = _read_file(kind, path, cwd, st.st_mtime_ns)
    if row and not grew:
        _forget(db, row[0])
    values = (kind, boost, st.st_mtime_ns, st.st_size if finished else -1, offset, tail, title, cwd, path)
    if grew:
        file_id = row[0]
        db.execute("UPDATE files SET kind=?,boost=?,mtime=?,size=?,offset=?,tail=?,title=?,cwd=? WHERE path=?", values)
    else:
        file_id = db.execute("INSERT INTO files(kind,boost,mtime,size,offset,tail,title,cwd,path) "
                             "VALUES(?,?,?,?,?,?,?,?,?)", values).lastrowid
    for where, at, name, text in chunks:
        rowid = db.execute("INSERT INTO chunks(file,cwd,at) VALUES(?,?,?)", (file_id, where, at)).lastrowid
        db.execute("INSERT INTO words(rowid,title,text) VALUES(?,?,?)", (rowid, name, text))
    return finished


def refresh(budget=None):
    """Bring the index up to date, for at most `budget` seconds. Returns (files indexed, files left)."""
    deadline = time.monotonic() + budget if budget is not None else None

    def step(db, work):
        db.execute("BEGIN IMMEDIATE")
        try:
            result = work()
            db.execute("COMMIT")
            return result
        except BaseException:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise

    def work(db):
        found, done = _sources(), 0
        have = {r[0]: r[1:] for r in db.execute("SELECT path, mtime, size, id FROM files")}
        todo = [s for s in found if have.get(s[1], ())[:2] != (s[3].st_mtime_ns, s[3].st_size)]
        gone = set(have) - {s[1] for s in found}
        try:
            for path in gone:
                step(db, lambda: _forget(db, have[path][2]))
            for n, source in enumerate(todo):
                if deadline and time.monotonic() > deadline:
                    return done, len(todo) - n
                try:
                    if not step(db, lambda: _index(db, *source, deadline)):
                        return done, len(todo) - n
                    done += 1
                except OSError:
                    continue  # removed or unreadable since we listed it
        except sqlite3.OperationalError as e:
            if "locked" not in str(e) and "busy" not in str(e):
                raise
            return done, len(todo) - done  # another lite is indexing
        return done, 0
    return _use(work)


# Asking

def search(query, limit=8, area=None, everything=False, kind=None):
    """Best hits first. Areas kept apart stay hidden unless `area` names them or everything is True."""
    known = memory.areas()
    mine = memory.find_area(area, known)["slug"] if area else ""
    hidden = {a["slug"] for a in known if a["apart"] and a["slug"] != mine} if not everything else set()
    terms = list(dict.fromkeys(w for w in re.findall(r"\w+", query.lower()) if re.search(r"[^\W_]", w)))[:32]
    terms = ['"%s"' % w for w in ([w for w in terms if w not in COMMON] or terms)]
    root, cache = str(core.data() / "areas") + os.sep, {}
    private = {str(p) for p, _, _, where in memory.systems() if where in hidden}

    def slug(key, find):
        if key not in cache:
            a = find()
            cache[key] = a["slug"] if a else ""
        return cache[key]

    def is_hidden(path, *cwds):
        if not hidden:
            return False
        if path in private:
            return True
        if path.startswith(root) and path[len(root):].split(os.sep)[0] in hidden:
            return True
        if any(slug(p, lambda: memory.area_for(p, known)) in hidden for p in (os.path.dirname(path),) + cwds if p):
            return True
        m = re.search(r"/projects/([^/]+)/(?:memory/)?[^/]+$", path)
        return bool(m and not cwds[0] and slug("name:" + m.group(1),
                                              lambda: memory.project_area(m.group(1), "", known)) in hidden)

    def work(db):
        hits, per_file, texts = [], {}, set()
        for match in (" AND ".join(terms), " OR ".join(terms)):
            if not terms or len(hits) >= min(limit, 3):
                break  # only widen to any word when all words together found little
            rows = db.execute(
                "SELECT c.id, f.id, f.kind, f.path, f.title, c.at, c.cwd, f.cwd FROM words "
                "JOIN chunks c ON c.id=words.rowid JOIN files f ON f.id=c.file WHERE words MATCH ? AND (? IS NULL OR "
                "f.kind=?) ORDER BY bm25(words, 4.0, 1.0) * f.boost, c.at DESC", (match, kind, kind))
            for chunk, file_id, what, path, title, at, cwd, first in rows:
                if len(hits) >= limit:
                    break
                if per_file.get(file_id, 0) >= 2 or is_hidden(path, first, cwd):
                    continue
                text, snippet = db.execute("SELECT text, snippet(words, 1, '', '', ' ... ', 40) FROM words WHERE "
                                           "words MATCH ? AND rowid=?", (match, chunk)).fetchone()
                if text in texts:
                    continue  # a resumed session or a copied memory repeats the old one
                texts.add(text)
                per_file[file_id] = per_file.get(file_id, 0) + 1
                hits.append({"kind": what, "path": path, "title": title or "(no title)", "when": at,
                             "cwd": cwd or first, "snippet": " ".join(snippet.split())})
        return hits
    return _use(work)
