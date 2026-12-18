"""Projects: pages, clone addresses without passwords, and starting work without touching unsaved changes."""
import os
import time
from unittest import mock

from fixtures import GITHUB, URL_PASSWORD, git, put, repo, snapshot
from lite import memory, projects, tasks
from test_tasks import Base, cli


class Projects(Base):
    def setUp(self):
        super().setUp()
        put(self.home / ".gitconfig", "[user]\n\tname = t\n\temail = t@localhost\n[init]\n\tdefaultBranch = main\n")
        seed = repo(self.home, self.root / "seed", {"README.md": "# Site\n\nSells harbour lamps.\n", "CLAUDE.md": "x\n"})
        self.far = self.root / "far" / "site.git"
        git(self.home, self.root, "clone", "-q", "--bare", str(seed), str(self.far))
        self.url = "file://%s" % self.far

    def add(self):
        p = projects.add(self.url, "acme")
        self.assertEqual(str(self.home / "acme" / "site"), p["path"])
        self.site = self.home / "acme" / "site"
        return p

    def git(self, *args):
        return git(self.home, self.site, *args).stdout.strip()

    def test_clean_remote(self):
        pw = URL_PASSWORD
        for given, want in ((("https://", "me:", pw, "@git.example.com/me/a.git"), "https://git.example.com/me/a.git"),
                            (("https://", GITHUB, "@github.com/me/a"), "https://github.com/me/a"),
                            (("https://", "me:", pw, "@x@", "h.example/a?key=", pw), "https://h.example/a"),
                            (("ssh://", "git:", pw, "@h.example:22/a"), "ssh://git@h.example:22/a"),
                            (("git:", pw, "@h.example:me/a"), "git@h.example:me/a"),
                            (("git@github.com:me/a.git",), "git@github.com:me/a.git"),
                            (("https://", "me:", pw, "/x@", "h.example/a"), ""), (("/srv/a.git",), "/srv/a.git"), (("",), "")):
            self.assertEqual(want, projects.clean_remote("".join(given)))

    def test_add(self):
        p = self.add()
        self.assertEqual(("acme", "site", self.url, "Sells harbour lamps.", "CLAUDE.md, README.md", True),
                         (p["area"], p["id"], p["remote"], p["description"], p["read"], p["exists"]))
        self.assertFalse(projects.add(str(self.site))["new"])
        other = repo(self.home, self.home / "shop" / "site", {"a": "b"}, "https://me:" + URL_PASSWORD + "@" + "h.example/a")
        p = projects.add(str(other))
        self.assertEqual(("shop", "site-2", "https://h.example/a"), (p["area"], p["id"], p["remote"]))
        self.no_secrets_in_data()
        for bad in (str(self.root), "no such thing", "/nope"):
            self.assertRaises(ValueError, projects.add, bad)
        self.assertRaises(ValueError, projects.add, self.url, "", str(self.site))  # inside another repo

    def test_old_page_and_set(self):
        memory.import_repos({"sections": [{"key": "projects", "items": [{"path": str(self.root / "seed"), "name": "seed"}]}]})
        p = projects.get("seed")
        self.assertEqual(("active", "", ""), (p["status"], p["check"], p["never"]))
        for command in ('test "a  b" = "a  b"', '"./my check"', "'a' && 'b'", "TOKEN=$MY_TOKEN make"):
            self.assertEqual(0, cli(projects, "set", "seed", "--check", command)[0])
            self.assertEqual(command, projects.get("seed")["check"])
        self.assertEqual(1, cli(projects, "set", "seed", "--check", "TOKEN=" + GITHUB + " make")[0])
        put(self.data / "areas" / "acme" / "projects" / "seed.md", "theirs\n")
        self.assertEqual(1, cli(projects, "set", "unsorted/seed", "--area", "acme")[0])
        self.assertEqual("shop", projects.update("unsorted/seed", area="shop", never="Never deploy.")["area"])
        self.assertEqual("theirs\n", (self.data / "areas" / "acme" / "projects" / "seed.md").read_text())

    def test_start_from_nothing(self):
        self.add()
        projects.update("site", check="cat README.md; pwd", never="Never deploy.")
        self.site.rename(self.root / "gone")
        code, out = cli(projects, "start", "site", "Sort", "lamps")
        self.assertEqual(0, code, out)
        for text in ("CLAUDE.md, README.md", "Never deploy.", "Sells harbour lamps", "Check passed."):
            self.assertIn(text, out)
        self.assertEqual("lite/sort-lamps", self.git("branch", "--show-current"))
        t = tasks.get("sort-lamps")
        self.assertEqual(("active", "site", "acme"), (t["status"], t["project"], t["area"]))
        self.assertIn("lite/sort-lamps", t["notes"][0])
        cli(projects, "start", "site", "Sort", "lamps")
        self.assertEqual("lite/sort-lamps-2", self.git("branch", "--show-current"))
        self.assertEqual(1, len(tasks.tasks()))
        self.assertNotIn("lite/", git(self.home, self.far, "branch").stdout)  # nothing was pushed

    def test_unsaved_changes_are_left_alone(self):
        self.add()
        for name in ("README.md", "new file.txt"):
            put(self.site / name, "mine\n")
            before = snapshot(self.site, skip=(".git",))
            code, out = cli(projects, "start", "site", "x")
            self.assertEqual(1, code)
            self.assertIn("unsaved changes", out)
            self.assertEqual("main", self.git("branch", "--show-current"))
            self.same(before, snapshot(self.site, skip=(".git",)))
            self.git("stash", "-u")
        self.assertEqual([], tasks.tasks())

    def test_ignored_files_and_loose_commits_are_safe(self):
        self.add()
        self.git("switch", "-q", "-c", "side")
        put(self.site / ".gitignore", "local.env\n")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "ignore")
        self.git("switch", "-q", "main")
        put(self.site / "local.env", "shared\n")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "tracked")
        self.git("switch", "-q", "side")
        put(self.site / "local.env", "mine\n")
        self.assertIn("would not switch", cli(projects, "start", "site", "x")[1])
        self.assertEqual("mine\n", (self.site / "local.env").read_text())
        self.git("switch", "-q", "--detach")
        self.git("commit", "-q", "--allow-empty", "-m", "loose")
        self.assertIn("on no branch", cli(projects, "start", "site", "y")[1])

    def test_base_and_no_network(self):
        self.add()
        self.git("commit", "-q", "--allow-empty", "-m", "not pushed")
        self.assertIn("from main.", cli(projects, "start", "site", "one")[1])
        self.assertEqual("not pushed", self.git("log", "-1", "--format=%s"))
        self.far.rename(self.root / "unplugged")
        code, out = cli(projects, "start", "site", "two")
        self.assertEqual(0, code)
        self.assertIn("Could not fetch", out)

    def test_check_fails_or_runs_too_long(self):
        self.add()
        projects.update("site", check="echo key %s; exit 3" % "$FAKE")
        with mock.patch.dict(os.environ, FAKE=GITHUB):
            code, out = cli(projects, "start", "site", "one")
        self.assertEqual(1, code)
        self.assertIn("exit code 3", out)
        self.no_secrets(out, "the output")
        self.assertEqual("active", tasks.get("one")["status"])
        projects.update("site", check="(sleep 3; touch late) & sleep 30")
        began = time.time()
        with mock.patch.object(projects, "CHECK_SECONDS", 1):
            self.assertIn("was stopped", cli(projects, "start", "site", "two")[1])
        self.assertLess(time.time() - began, 10)
        time.sleep(max(0, began + 5 - time.time()))
        self.assertFalse((self.site / "late").exists())
