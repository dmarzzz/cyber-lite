"""lite backup, with the real restic against temporary folders and a fake Keychain. Never the real one."""
import argparse
import contextlib
import io
import json
import os
import pty
import re
import select
import shutil
import subprocess
import sys
import time
import unittest
from unittest import mock

from fixtures import HomeCase, KIT, clean_env, put, snapshot

from lite import backup, core

RESTIC = next((p for p in (shutil.which("restic"), "/opt/homebrew/bin/restic", "/usr/local/bin/restic")
               if p and os.access(p, os.X_OK)), None)
KEY = re.compile(r"(?:[A-Z2-9]{4}-){7}[A-Z2-9]{4}")
DRIVER = """import argparse, sys
sys.path.insert(0, %r)
from lite import backup
p = argparse.ArgumentParser(); backup.add_parser(p.add_subparsers())
sys.exit(backup.main(p.parse_args(["backup"] + sys.argv[1:])))
""" % str(KIT)
# Stands in for the Keychain. Writes down its arguments, and keeps entries in a file outside the fake home.
SECURITY = """#!/usr/bin/python3
import json, os, shlex, sys
root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
open(root + "/argv.log", "a").write("security " + " ".join(sys.argv[1:]) + "\\n")
path = root + "/keychain.json"
items = json.load(open(path)) if os.path.exists(path) else {}
def opt(a, name): return a[a.index(name) + 1]
if sys.argv[1:] == ["-i"]:
    for line in sys.stdin:
        a = shlex.split(line)
        assert a[0] == "add-generic-password"
        items[opt(a, "-s") + "/" + opt(a, "-a")] = opt(a, "-w")
    json.dump(items, open(path, "w"))
elif sys.argv[1] == "find-generic-password":
    k = opt(sys.argv, "-s") + "/" + opt(sys.argv, "-a")
    if k not in items: sys.exit(44)
    print(items[k])
else: sys.exit(1)
"""


class BackupCase(HomeCase):
    messy = False

    def setUp(self):
        super().setUp()
        put(self.root / "stubs" / "security", SECURITY, 0o755)
        self.assertEqual(str(self.root / "stubs" / "security"), shutil.which("security"))
        self.drive = self.root / "drive"
        self.drive.mkdir()
        self.repo = str(self.drive / "cyber-lite-backup")
        put(self.data / "memory" / "INDEX.md", "- one\n")
        put(self.data / "private" / "mail" / "a b.txt", "caf\u00e9", 0o600)
        put(self.data / "private" / "search.db", "rebuildable")
        put(self.data / "private" / "search.lock", "")
        put(self.data / "areas" / "shop" / "yarn.lock", "kept")
        put(self.data / "run.sh", "#!/bin/sh\n", 0o750)
        (self.data / "empty").mkdir()
        os.symlink("run.sh", str(self.data / "link"))

    def real_restic(self, extra=""):
        if not RESTIC:
            self.skipTest("restic is not installed")
        put(self.root / "stubs" / "restic", '#!/bin/sh\necho "restic $@" >> "%s/argv.log"\n%s\nexec "%s" "$@"\n'
            % (self.root, extra, RESTIC), 0o755)

    def keychain(self):
        return core.read_json(self.root / "keychain.json", {})

    def call(self, *args):
        p = argparse.ArgumentParser()
        backup.add_parser(p.add_subparsers())
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = backup.main(p.parse_args(["backup"] + list(args)))
        return code, out.getvalue()

    def ok(self, *args):
        code, out = self.call(*args)
        self.assertEqual(0, code, out)
        return out

    def terminal(self, args, answers, **env):
        """Run in a real pseudo terminal. answers = [(text to wait for, reply or function of the screen)]."""
        pid, fd = pty.fork()
        if pid == 0:
            os.execve(sys.executable, [sys.executable, "-c", DRIVER] + list(args), dict(clean_env(self.home), **env))
        screen, seen, end, answers = "", 0, time.time() + 120, list(answers)
        while time.time() < end:
            if select.select([fd], [], [], 0.2)[0]:
                try:
                    part = os.read(fd, 65536)
                except OSError:
                    break
                if not part:
                    break
                screen += part.decode("utf-8", "replace")
            if answers and answers[0][0] in screen[seen:]:
                seen = len(screen)
                reply = answers.pop(0)[1]
                time.sleep(0.2)  # getpass turns echo off and drops what was typed before that
                os.write(fd, ((reply(screen) if callable(reply) else reply) + "\n").encode())
        else:
            os.kill(pid, 9)
        os.close(fd)
        code = os.waitpid(pid, 0)[1]
        self.assertEqual([], [a[0] for a in answers], screen)
        return (os.WEXITSTATUS(code) if os.WIFEXITED(code) else -1), screen

    def set_up(self, dest=None):
        self.real_restic()
        code, screen = self.terminal(["setup", dest or str(self.drive)], [("last group", lambda s: KEY.search(s).group()[-4:])])
        self.assertEqual(0, code, screen)
        self.key = KEY.search(screen).group()
        return screen

    def config(self, **new):
        cfg = core.read_json(self.data / "private" / "backup.json", {})
        if new:
            cfg.update(new)
            core.write_json(self.data / "private" / "backup.json", cfg)
        return cfg


class WithRestic(BackupCase):
    def test_setup_then_the_whole_life(self):
        screen = self.set_up()
        self.assertEqual(1, len(KEY.findall(screen)))
        self.assertIn("match byte for byte", screen)
        self.assertIn("the backup is lost", screen)
        self.assertEqual([self.key], list(self.keychain().values()))
        self.assertEqual("", backup.problem())
        self.assertFalse(backup.due())
        # The key is in no command line and no file under the home folder or on the drive, nor is any plain text
        self.assertNotIn(self.key, core.read(self.root / "argv.log"))
        self.assertIn("restic -r", core.read(self.root / "argv.log"))
        for folder in (self.home, self.drive):
            for p in folder.rglob("*"):
                if p.is_file():
                    self.assertNotIn(self.key.encode(), p.read_bytes(), str(p))
        self.assertFalse([p for p in self.drive.rglob("*") if p.is_file() and b"caf\xc3\xa9" in p.read_bytes()])

        put(self.data / "new.md", "later")
        self.assertEqual("", self.ok("now", "--quiet"))
        before = snapshot(self.data, skip=())
        target = self.root / "out" / "lite"
        self.ok("restore", str(target))
        for p in ("private/search.db", "private/search.lock", "private/backup.lock"):
            before.pop(p)
        before = {p: v for p, v in before.items() if not p.startswith("private/restic-cache")}
        after = snapshot(target, skip=())
        for side in (before, after):  # written after each run, so the copy holds the one before
            side.pop("private/backup.json")
        self.same(before, after)
        self.assertEqual(0o700, target.stat().st_mode & 0o777)

        code, out = self.call("restore", str(target))
        self.assertEqual(1, code)
        self.assertIn("not an empty folder", out)
        self.assertIn("match byte for byte", self.ok("check"))
        self.assertIn("less than an hour", self.ok("status"))
        self.assertEqual(3, len(self.ok("restore").strip().splitlines()))
        out = self.ok("off")
        self.assertIn("left there", out)
        self.assertEqual([self.key], list(self.keychain().values()))
        self.assertTrue(os.path.exists(self.repo + "/config"))
        self.assertEqual(("", False), (backup.problem(), backup.due()))

    def test_new_mac_asks_for_the_key_and_makes_none(self):
        self.set_up()
        (self.root / "keychain.json").unlink()
        shutil.rmtree(str(self.data))
        code, screen = self.terminal(["restore", str(self.data), "--from", str(self.drive)],
                                     [("Backup key", self.key.lower().replace("-", " "))])
        self.assertEqual(0, code, screen)
        self.assertNotIn(self.key.lower()[:9], screen.lower().replace(" ", "-"))
        self.assertEqual("caf\u00e9", core.read(self.data / "private" / "mail" / "a b.txt"))
        self.config(repo="/elsewhere/cyber-lite-backup")
        code, screen = self.terminal(["setup", str(self.drive)], [("Backup key", "WRNG-" * 7 + "WRNG")])
        self.assertEqual(1, code)
        self.assertIn("the key does not open it", screen)
        self.assertEqual({}, self.keychain())
        code, screen = self.terminal(["setup", str(self.drive)], [("Backup key", self.key), ("Type yes", "yes")])
        self.assertEqual(0, code, screen)
        self.assertIsNone(KEY.search(screen))
        self.assertEqual([self.key], list(self.keychain().values()))

    def test_the_new_mac_steps_in_the_readme(self):
        self.real_restic()
        shutil.rmtree(str(self.data))
        put(self.home / ".claude" / "CLAUDE.md", "old mac\n")
        self.lite("setup", "--yes")
        self.lite("remember", "Walrus rule")
        self.set_up()
        (self.root / "keychain.json").unlink()
        shutil.rmtree(str(self.data))
        shutil.rmtree(str(self.home / ".claude"))
        put(self.home / ".claude" / "CLAUDE.md", "new mac\n")
        code, screen = self.terminal(["restore", str(self.data), "--from", str(self.drive)], [("Backup key", self.key)])
        self.assertEqual(0, code, screen)
        self.assertEqual("", backup.problem())
        self.assertNotIn("No such", self.lite("setup", "--yes")[1])
        self.assertIn("Walrus", core.read(self.data / "memory" / "INDEX.md"))
        self.assertIn("cyber-lite:start", core.read(self.home / ".claude" / "CLAUDE.md"))
        self.lite("undo")
        self.assertEqual("new mac\n", core.read(self.home / ".claude" / "CLAUDE.md"))

    def test_a_restore_that_stops_halfway_leaves_nothing(self):
        self.real_restic()
        self.set_up()
        with mock.patch.object(backup, "put_back", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            backup.restore(str(self.root / "back"))
        self.assertEqual([], [n for n in os.listdir(str(self.root)) if "back" in n or "restore" in n])

    def test_wrong_last_group_stops_before_anything_exists(self):
        self.real_restic()
        code, screen = self.terminal(["setup", str(self.drive)], [("last group", "0000")] * 3)
        self.assertEqual(1, code)
        self.assertIn("Nothing was backed up", screen)
        self.assertEqual(({}, {}, []), (self.keychain(), self.config(), os.listdir(str(self.drive))))

    def test_files_that_change_meanwhile_do_not_fail_the_check_but_damage_does(self):
        self.set_up()
        real = backup.snapshot

        def busy(*a):
            put(self.data / "run.sh", "changed while it ran")
            made = real(*a)
            put(self.data / "memory" / "INDEX.md", "changed after it was read")
            return made
        with mock.patch.object(backup, "snapshot", busy):
            out = self.ok("check")
        self.assertIn("2 changed while the backup ran", out)
        real_back = backup.put_back

        def damaged(repo, key, copy, folder, cloud=None):
            real_back(repo, key, copy, folder, cloud)
            put(backup.Path(folder) / "run.sh", "damaged", 0o750)
        with mock.patch.object(backup, "put_back", damaged):
            code, out = self.call("check")
        self.assertEqual(1, code)
        self.assertIn("run.sh", out)
        self.assertIn("does NOT match", backup.problem())

    def test_missing_drive_is_calm_for_three_days(self):
        self.set_up()
        self.drive.rename(self.root / "unplugged")
        code, out = self.call("now")
        self.assertEqual(0, code)
        self.assertIn("not plugged in", out)
        self.assertEqual(("", False), (backup.problem(), backup.due()))
        self.assertFalse(self.drive.exists())
        self.config(last_good=int(time.time()) - 4 * 86400)
        self.assertIn("4 days ago. Plug in", backup.problem())
        self.drive.mkdir()  # another drive with the same name
        self.assertTrue(self.config(last_try=0) and backup.due())
        self.assertEqual(1, self.call("now")[0])
        self.assertIn("no backup at that place", backup.problem())
        self.assertEqual([], os.listdir(str(self.drive)))

    def test_failures_are_recorded_and_clear(self):
        self.set_up()
        put(self.data / "locked.txt", "x", 0o000)
        self.assertEqual((1, ""), self.call("now", "--quiet"))
        self.assertIn("could not be read", backup.problem())
        (self.data / "locked.txt").unlink()
        self.ok("now")
        self.assertEqual("", backup.problem())
        (self.root / "keychain.json").unlink()
        self.assertEqual(1, self.call("now")[0])
        self.assertIn("not in this Mac's Keychain", backup.problem())

    def test_two_runs_do_not_overlap(self):
        self.set_up()
        with backup.only_one():
            self.assertIn("Another backup is running", self.ok("now"))
            self.assertEqual("", self.ok("now", "--quiet"))

    def test_prune_is_weekly_and_only_ours(self):
        self.set_up()
        env = dict(os.environ, RESTIC_PASSWORD=self.key)
        for tag, day in [("theirs", "01"), ("theirs", "01"), ("cyber-lite", "01"), ("cyber-lite", "01"),
                         ("cyber-lite", "01")]:
            subprocess.run([RESTIC, "-r", self.repo, "backup", "-q", "--no-cache", "--tag", tag, "--host", self.config()["host"], "--time",
                            "2026-03-%s 10:00:00" % day, str(self.data)], env=env, check=True, stdout=subprocess.DEVNULL)
        self.ok("now")
        self.assertNotIn(" forget ", core.read(self.root / "argv.log"))
        self.config(last_prune=1)
        self.ok("now")
        rows = json.loads(subprocess.run([RESTIC, "-r", self.repo, "snapshots", "--json", "--no-cache"], env=env,
                                         check=True, stdout=subprocess.PIPE).stdout)
        tags = [(r["tags"][0], r["time"][:7]) for r in rows]
        self.assertEqual(2, tags.count(("theirs", "2026-03")))
        self.assertEqual(2, tags.count(("cyber-lite", "2026-03")))  # of three: restic also keeps the very oldest
        self.assertEqual("", self.config()["prune_error"])

    def test_sftp_never_asks(self):
        server = "/usr/libexec/sftp-server"
        if not os.path.exists(server):
            self.skipTest("no sftp-server here")
        put(self.root / "stubs" / "ssh", '#!/bin/sh\necho "ssh $@" >> "%s/argv.log"\nexec %s\n' % (self.root, server), 0o755)
        self.set_up("sftp:me@mini:%s/far" % self.drive)
        self.assertTrue((self.drive / "far" / "config").exists())
        self.assertRegex(core.read(self.root / "argv.log"), r"ssh .*BatchMode=yes")
        self.ok("now")

    def test_odd_folder_names_and_a_linked_data_folder(self):
        real = self.home / "my [data]* here"
        self.data.rename(real)
        os.symlink(str(real), str(self.data))
        self.set_up()
        self.ok("restore", str(self.root / "out"))
        self.assertTrue((self.root / "out" / "run.sh").exists())
        self.assertFalse((self.root / "out" / "private" / "search.db").exists())


class WithoutRestic(BackupCase):
    def test_setup_needs_a_person_at_a_terminal(self):
        code, out = self.call("setup", str(self.drive))
        self.assertEqual(1, code)
        self.assertIn("Open the Terminal app", out)
        code, screen = self.terminal(["setup", str(self.drive)], [], CLAUDECODE="1")
        self.assertEqual(1, code)
        self.assertIn("Open the Terminal app", screen)
        self.assertIsNone(KEY.search(screen))
        self.assertFalse((self.root / "argv.log").exists())

    def test_destinations(self):
        (self.home / "code" / ".git").mkdir(parents=True)
        (self.home / "code" / "sub").mkdir()
        os.symlink(str(self.data), str(self.home / "sneaky"))
        for bad in (self.data, self.data / "private", self.home / "sneaky", self.home / "code", self.home / "code" / "sub",
                    self.root / "missing", "/Volumes/NoSuchDrive-lite", "sftp:git@" + "github.com:/x", "s3:github.example/x",
                    "sftp:-oProxyCommand=x:/y", "s3:https://id:pw" + "@host/bucket", "b2:", "rest:http://x/"):
            with self.assertRaises(backup.Stop, msg=str(bad)):
                backup.destination(str(bad))
        self.assertFalse(os.path.exists("/Volumes/NoSuchDrive-lite"))
        self.assertEqual(self.repo, backup.destination(str(self.drive)))
        for good in ("sftp:me@mini:/Users/Shared/b", "s3:s3.amazonaws.com/bucket/x", "s3:https://h.example/b", "b2:bucket:x"):
            self.assertEqual(good, backup.destination(good))

    def test_leftover_mount_folder_is_not_a_drive(self):
        with mock.patch.object(backup, "VOLUMES", str(self.root)):
            self.assertFalse(backup.present(self.repo))
            with mock.patch("os.path.ismount", return_value=True):
                self.assertTrue(backup.present(self.repo))

    def test_bucket_keys_go_to_the_keychain_and_the_environment_only(self):
        put(self.root / "stubs" / "restic", '#!/bin/sh\necho "restic $@" >> "%s/argv.log"\n'
            'echo "$AWS_ACCESS_KEY_ID $AWS_SECRET_ACCESS_KEY $RESTIC_PASSWORD $RESTIC_REPOSITORY"\n' % self.root, 0o755)
        repo = "s3:s3.amazonaws.com/bucket"
        with mock.patch("getpass.getpass", side_effect=["fakeid", "fake/pw+x="]):
            for name, value in backup.cloud_keys(repo, ask=True).items():
                backup.store(repo, value, name)
        with mock.patch.dict(os.environ, RESTIC_REPOSITORY="other", AWS_ACCESS_KEY_ID="other"):
            self.assertEqual("fakeid fake/pw+x= k", backup.restic(repo, "k", "version")[1].strip())
        self.assertNotIn("fake", core.read(self.root / "argv.log"))

    def test_missing_restic_says_how_to_get_it(self):
        with mock.patch("shutil.which", return_value=None), mock.patch("os.access", return_value=False):
            with self.assertRaisesRegex(backup.Stop, "brew install restic"):
                backup.has_backup(self.repo)


if __name__ == "__main__":
    unittest.main()
