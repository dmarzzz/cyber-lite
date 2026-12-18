"""lite scan: finds what is there, says what it did not look at, changes nothing, shows no key."""
import json
import unittest

from fixtures import HomeCase, SECRETS, guard, real_home, snapshot
from lite import core, scan

KEYS = ["machine", "claude", "agents", "background", "telegram", "knowledge", "network", "projects", "tasks"]
STATUS = {"ok", "nothing found", "not looked at", "not allowed", "not installed"}


class Guard(unittest.TestCase):
    def test_real_home_is_refused(self):
        with self.assertRaises(RuntimeError):
            guard(real_home())


class Scan(HomeCase):
    def sections(self, **kw):
        self.report = scan.scan(**kw)
        return {s["key"]: s for s in self.report["sections"]}

    def test_every_section_says_what_it_checked(self):
        found = self.sections()
        self.assertEqual(set(KEYS), set(found))
        for key, s in found.items():
            self.assertTrue(s["checked"], key)
            self.assertIn(s["status"], STATUS, key)
            self.assertIsInstance(s["count"], int, key)
        for word in ("version", "when"):
            self.assertTrue(self.report[word])

    def test_finds_what_is_there(self):
        found = self.sections()
        text = {k: json.dumps(v, ensure_ascii=False) for k, v in found.items()}
        for key, word in (("claude", ".claude-work"), ("claude", "fakegraph"), ("claude", "fakeremote"),
                          ("background", "com.fake.nightly"), ("telegram", "tg-bot"), ("knowledge", "Second Brain")):
            self.assertIn(word, text[key], key)
        for key in ("claude", "background", "telegram", "knowledge", "projects"):
            self.assertEqual("ok", found[key]["status"], key)
            self.assertGreater(found[key]["count"], 0, key)

    def test_finds_account_in_folder_with_a_space(self):
        self.assertIn("Claude Accounts/third", json.dumps(self.sections()["claude"]))

    def test_projects(self):
        items = {p["name"]: p for p in self.sections()["projects"]["items"]}
        self.assertLessEqual({"shop", "empty", "agents-only"}, set(items))
        shop, agents = items["shop"], items["agents-only"]
        self.assertTrue(shop["dirty"])
        self.assertTrue(shop["claude_md"])
        self.assertFalse(shop["agents_md"])
        self.assertEqual("git.example.com", shop["remote_host"])
        self.assertIn("harbour lamps", shop["readme"])
        self.assertFalse(agents["dirty"])
        self.assertTrue(agents["agents_md"])
        self.assertEqual("github.com", agents["remote_host"])
        self.assertFalse(items["empty"]["last_commit"])

    def test_documents_only_when_allowed(self):
        self.sections()
        self.assertNotIn("hidden-repo", json.dumps(self.report))
        page = scan.to_markdown(self.report)
        self.assertTrue(any("Documents" in line and "not looked at" in line.lower() for line in page.splitlines()), page)
        self.assertIn("hidden-repo", json.dumps(self.sections(allow=["Documents"])))

    def test_changes_nothing_and_writes_no_data(self):
        before = snapshot(self.home, skip=())
        scan.scan()
        self.same(before, snapshot(self.home, skip=()))

    def test_no_secret_in_the_report(self):
        self.sections(allow=["Documents"])
        core.ensure_private()
        scan.save_report(self.report)
        for name in ("report.json", "report.md"):
            self.assertTrue((core.private() / name).exists())
        self.no_secrets_in_data()
        self.no_secrets(json.dumps(self.report), "the report")

    def test_command_line(self):
        before = snapshot(self.home)
        code, out = self.lite("scan")
        self.assertEqual(0, code, out)
        self.no_secrets(out, "lite scan output")
        self.no_secrets_in_data()
        self.same(before, snapshot(self.home))


class EmptyScan(HomeCase):
    messy = False

    def test_empty_home(self):
        report = scan.scan()
        status = {s["key"]: s["status"] for s in report["sections"]}
        self.assertEqual("nothing found", status["projects"])
        self.assertTrue(scan.to_markdown(report))


class Fixture(HomeCase):
    def test_secrets_are_planted(self):
        planted = b"".join(v[2] for v in snapshot(self.root).values() if v[0] == "file")
        for i, s in enumerate(SECRETS):
            self.assertIn(s.encode(), planted, i)
