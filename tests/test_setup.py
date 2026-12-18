"""The whole kit from outside, through bin/lite only: setup, setup again, undo, hook."""
import json
import re
import shutil
import time

from fixtures import END, HomeCase, MAIN_MD, SETTINGS, START, WORK_MD, git, put, snapshot

BLOCK = re.compile(re.escape(START).encode() + b".*?" + re.escape(END).encode(), re.S)


def without_block(raw):
    """Every reading of the file with the block cut out, with up to two line ends that came with it."""
    m = BLOCK.search(raw)
    if not m:
        return [raw]
    head, tail, out = raw[:m.start()], raw[m.end():], []
    for nl in (b"\r\n", b"\n"):
        for before in range(3):
            for after in range(3):
                if head.endswith(nl * before) and tail.startswith(nl * after):
                    out.append(head[:len(head) - len(nl * before)] + tail[len(nl * after):])
    return out


class Base(HomeCase):
    def setUp(self):
        super().setUp()
        self.claude = self.home / ".claude"
        self.before = snapshot(self.home)

    def ok(self, *args, **kw):
        code, out = self.lite(*args, **kw)
        self.assertEqual(0, code, out)
        self.assertNotIn("Traceback", out)
        self.no_secrets(out, "lite " + " ".join(args))
        return out

    def undone(self):
        self.ok("undo")
        self.same(self.before, snapshot(self.home))


class Setup(Base):
    def check_settings(self, path, old):
        new = json.loads(path.read_text(encoding="utf-8"))
        starts, was = new["hooks"].pop("SessionStart"), old.get("hooks", {}).pop("SessionStart", [])
        self.assertEqual(was, starts[:len(was)])
        self.assertEqual(1, len(starts) - len(was))
        self.assertIn("lite", json.dumps(starts[-1]))
        allow, had = new["permissions"].pop("allow"), old.get("permissions", {}).pop("allow", [])
        self.assertEqual(had, allow[:len(had)])
        self.assertGreaterEqual(len(allow) - len(had), 2)
        for key, value in old.items():
            self.assertEqual(value, new[key], key)

    def test_plan_changes_nothing(self):
        self.assertIn("CLAUDE.md", self.ok("setup", "--plan"))
        self.same(self.before, snapshot(self.home))

    def test_setup_adds_only_its_own_part(self):
        self.ok("setup", "--yes")
        raw = (self.claude / "CLAUDE.md").read_bytes()
        self.assertIn(MAIN_MD, without_block(raw))
        block = BLOCK.search(raw).group().decode("utf-8")
        self.assertTrue(raw.startswith(START.encode()), "the block is not at the top")
        self.assertLessEqual(len(block.splitlines()), 27)
        self.assertIn("lite/memory/INDEX.md", block)
        self.assertIn(WORK_MD, without_block((self.home / ".claude-work" / "CLAUDE.md").read_bytes()))
        self.check_settings(self.claude / "settings.json", json.loads(SETTINGS))
        self.check_settings(self.home / ".claude-work" / "settings.json", {})
        after = snapshot(self.home)
        mine = re.compile(r"^(\.claude|\.claude-work|Claude Accounts/third)/(CLAUDE\.md|settings\.json)$")
        for path, value in self.before.items():
            if not mine.match(path):
                self.assertEqual(value, after.get(path), path)
            self.assertEqual(value[1], after[path][1], "mode of " + path)
        self.assertEqual(0o700, self.data.stat().st_mode & 0o777)
        self.no_secrets_in_data()

    def reaches_main(self, folder):
        block = BLOCK.search((folder / "CLAUDE.md").read_bytes())
        self.assertTrue(block, "no block in %s" % folder.name)
        self.assertRegex(block.group().decode("utf-8"), r"(?m)^@(~|%s)/\.claude/CLAUDE\.md\s*$" % re.escape(str(self.home)))

    def test_every_account_reaches_the_main_one(self):
        self.ok("setup", "--yes")
        self.reaches_main(self.home / ".claude-work")

    def test_account_in_folder_with_a_space(self):
        self.ok("setup", "--yes")
        self.reaches_main(self.home / "Claude Accounts" / "third")

    def test_second_setup_changes_nothing(self):
        self.ok("setup", "--yes")
        first = snapshot(self.home)
        self.ok("setup", "--yes")
        self.same(first, snapshot(self.home))
        self.undone()

    def test_undo_restores_every_byte(self):
        self.ok("setup", "--yes")
        self.assertNotEqual(self.before, snapshot(self.home))
        self.undone()

    def test_undo_keeps_later_edits(self):
        self.ok("setup", "--yes")
        md, settings = self.claude / "CLAUDE.md", self.claude / "settings.json"
        md.write_bytes(md.read_bytes() + b"\nadded later\n")
        now = json.loads(settings.read_text(encoding="utf-8"))
        now["later"] = True
        now["hooks"]["Stop"].append({"hooks": [{"type": "command", "command": "echo later"}]})
        settings.write_text(json.dumps(now, indent=2))
        self.ok("undo")
        self.assertEqual(MAIN_MD + b"\nadded later\n", md.read_bytes())
        want = json.loads(SETTINGS)
        want["later"] = True
        want["hooks"]["Stop"].append({"hooks": [{"type": "command", "command": "echo later"}]})
        self.assertEqual(want, json.loads(settings.read_text(encoding="utf-8")))
        after = snapshot(self.home)
        for path in (".claude/CLAUDE.md", ".claude/settings.json"):
            after[path] = self.before[path]
        self.same(self.before, after)

    def test_linked_claude_md_is_not_written(self):
        md = self.claude / "CLAUDE.md"
        real = put(self.home / "dotfiles" / "CLAUDE.md", MAIN_MD)
        md.unlink()
        md.symlink_to(real)
        self.before = snapshot(self.home)
        self.assertIn(START, self.lite("setup", "--yes")[1])  # may exit 1, since something is left to do by hand
        self.assertTrue(md.is_symlink())
        self.assertEqual(MAIN_MD, real.read_bytes())
        self.undone()

    def test_tracked_claude_md_is_not_written(self):
        git(self.home, self.claude, "init", "-q")
        git(self.home, self.claude, "add", "CLAUDE.md")
        self.assertEqual(0, git(self.home, self.claude, "commit", "-q", "-m", "mine").returncode)
        self.before = snapshot(self.home)
        self.assertIn(START, self.lite("setup", "--yes")[1])  # may exit 1, since something is left to do by hand
        self.assertEqual(MAIN_MD, (self.claude / "CLAUDE.md").read_bytes())
        self.undone()

    def test_broken_settings_are_left_alone(self):
        bad = put(self.claude / "settings.json", '{"hooks": [,\n')
        self.before = snapshot(self.home)
        code, out = self.lite("setup", "--yes")
        self.assertNotIn("Traceback", out)
        self.assertIn("settings.json", out)
        self.assertEqual('{"hooks": [,\n', bad.read_text())
        self.undone()

    def test_someone_elses_lite_folder_is_refused(self):
        put(self.data / "thesis.txt", "mine\n")
        before = snapshot(self.home, skip=())
        code, out = self.lite("setup", "--yes")
        self.assertNotEqual(0, code, out)
        self.assertNotIn("Traceback", out)
        self.same(before, snapshot(self.home, skip=()))

    def test_push_to_github_is_refused(self):
        self.ok("setup", "--yes")
        # A stand-in for ssh lets the push reach a local folder, so this needs no network.
        bare = self.root / "bare.git"
        git(self.home, self.root, "init", "-q", "--bare", str(bare))
        ssh = {"GIT_SSH_COMMAND": str(put(self.root / "ssh", "#!/bin/sh\nexec git receive-pack '%s'\n" % bare, 0o755)),
               "GIT_SSH_VARIANT": "simple"}
        git(self.home, self.data, "remote", "add", "oops", "git@github.com:someone/data.git")
        r = git(self.home, self.data, "push", "oops", "HEAD:refs/heads/main", **ssh)
        self.assertNotEqual(0, r.returncode, r.stdout)
        self.assertEqual("", git(self.home, bare, "for-each-ref").stdout)
        r = git(self.home, self.data, "push", "--no-verify", "oops", "HEAD:refs/heads/main", **ssh)
        self.assertEqual(0, r.returncode, "the stand-in itself is broken: " + r.stdout)


class Hook(Base):
    def setUp(self):
        super().setUp()
        self.ok("setup", "--yes")

    def hook(self, cwd, stdin=None):
        event = {"session_id": "s", "transcript_path": "", "cwd": str(cwd), "hook_event_name": "SessionStart",
                 "source": "startup"}
        times = []
        for _ in range(3):  # best of three, so a busy Mac does not fail the test
            start = time.time()
            out = self.ok("hook", cwd=cwd, stdin=json.dumps(event) if stdin is None else stdin)
            times.append(time.time() - start)
        self.assertLess(min(times), 1.0)
        self.assertLessEqual(len(out.splitlines()), 10, out)
        return out

    def test_silent_when_all_is_well(self):
        self.assertEqual("", self.hook(self.root))

    def test_short_inside_an_area(self):
        put(self.data / "areas" / "shop" / "area.md", "---\nname: Shop\npaths: ~/code/shop\napart: yes\n---\n")
        for i in range(40):
            put(self.data / "areas" / "shop" / "memory" / ("m%d.md" % i),
                "---\nname: m%d\ndescription: lamp %d\ntype: fact\n---\n\nlamp\n" % (i, i))
        self.assertIn("lamp", self.hook(self.home / "code" / "shop"))

    def test_says_when_something_broke(self):
        put(self.claude / "CLAUDE.md", MAIN_MD)
        self.assertNotEqual("", self.hook(self.root).strip())

    def test_garbage_in(self):
        for junk in ("", "not json {", "[]", "null", '{"cwd": 5}', "\x00\x01"):
            self.hook(self.root, junk)

    def test_survives_a_missing_data_folder(self):
        shutil.rmtree(str(self.data))
        self.hook(self.root)


class EmptyHome(Base):
    messy = False

    def test_fresh_mac(self):
        self.ok("setup", "--yes")
        self.assertIn(START, (self.claude / "CLAUDE.md").read_text(encoding="utf-8"))
        self.assertTrue((self.claude / "settings.json").exists())
        first = snapshot(self.home)
        self.ok("setup", "--yes")
        self.same(first, snapshot(self.home))
        self.undone()
