"""Faults the review of phase 2 found. Each stays fixed."""
import json
import subprocess
import time

from fixtures import KIT, HomeCase, clean_env, git, put
from lite import backup, core, memory, projects, tasks


class Review2(HomeCase):
    messy = False

    def area(self, name, paths, apart="no", was=""):
        put(self.data / "areas" / name / "area.md", "---\nname: %s\npaths: %s\nwas: %s\napart: %s\n---\n" % (name, paths, was, apart))

    def test_an_address_cannot_add_a_setting(self):
        for bad in ("\r", "\n", "\u2028", "\x85"):
            self.assertEqual("", projects.clean_remote("file:///a/x%scheck: touch PWNED;/r.git" % bad))
            self.assertEqual({"a": "x check: y"}, core.parse(core.render({"a": "x%scheck: y" % bad}, "b"))[0])

    def test_two_sessions_keep_each_others_tasks(self):
        self.lite("task", "add", "Shared")
        run = [subprocess.Popen([str(KIT / "bin" / "lite"), "task"] + a, env=clean_env(self.home), cwd=str(self.root),
                                stdout=subprocess.DEVNULL) for i in range(8)
               for a in (["add", "A b" + "!" * i, "--body", str(i)], ["stop", "shared", "--note", "n%d" % i])]
        self.assertEqual({0}, {p.wait() for p in run})
        self.assertEqual(9, len(tasks.tasks()))
        self.assertEqual(8, len(tasks.get("shared")["notes"]))

    def guard(self, cwd, tool, **given):
        return "deny" in self.lite("guard", stdin=json.dumps({"cwd": str(cwd), "tool_name": tool, "tool_input": given}))[1]

    def test_guard_lets_normal_work_through(self):
        acme = self.home / "code" / "acme"
        put(acme / "web" / "a", "")
        put(acme / "package.json", "{}")
        self.area("personal", "~/code")
        self.area("acme", "~/code/acme", "yes")
        self.assertFalse(self.guard(acme, "Bash", command="cd web && cat ../package.json"))
        self.assertFalse(self.guard(acme, "Bash", command='grep "../utils" web'))
        self.assertFalse(self.guard(acme, "Grep", pattern="../utils"))
        notes = self.home / "code" / "acme-notes"
        mine = self.home / ".claude" / "projects" / memory._encode(notes) / "memory" / "a.md"
        self.assertFalse(self.guard(notes, "Write", file_path=str(mine)))
        self.assertTrue(self.guard(notes, "Bash", command='cat "$HOME"/code/acme/package.json'))
        began = time.time()
        self.guard(acme, "Bash", command="cat <<X\n" + "/usr/share/doc/%d " * 1 % 1 + " ".join("/a/b/%d" % i for i in range(20000)) + "\nX")
        self.assertLess(time.time() - began, 2)

    def test_a_folder_given_to_another_area_belongs_to_it(self):
        self.area("acme", "~/new", "yes", was="~/x")
        self.area("personal", "~/x")
        self.assertEqual("personal", memory.area_for(self.home / "x")["slug"])

    def test_active_tasks_show_without_any_area(self):
        self.lite("setup", "--yes")
        self.lite("task", "add", "Fix roof")
        self.lite("task", "start", "fix-roof")
        self.assertIn("Fix roof", self.lite("hook", stdin=json.dumps({"cwd": str(self.home)}))[1])

    def test_imported_pages_can_be_cloned_later(self):
        repo = self.home / "r"
        repo.mkdir()
        git(self.home, repo, "init", "-q")
        git(self.home, repo, "remote", "add", "origin", "https://example.com/o/r.git")
        self.lite("setup", "--yes")
        self.assertEqual("https://example.com/o/r.git", projects.get("r")["remote"])

    def test_an_unreachable_mini_stays_calm(self):
        for text in ("subprocess ssh exited: exit status 255", "dial tcp: i/o timeout", "ssh: connect: Connection refused", "it took too long and was stopped"):
            self.assertTrue(backup.UNREACHABLE.search(text), text)
        self.assertFalse(backup.UNREACHABLE.search("the key does not open it"))
