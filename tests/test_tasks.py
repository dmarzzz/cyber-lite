"""Tasks: short names, notes, order, moving between areas, and areas that are kept apart."""
import argparse
import contextlib
import io
import os

from fixtures import GITHUB, HomeCase, put
from lite import core, projects, tasks


def cli(module, *argv):
    """Run one command through its own parser, as cli.py does. Returns (exit code, output)."""
    parser = argparse.ArgumentParser()
    module.add_parser(parser.add_subparsers(dest="cmd"))
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = module.main(parser.parse_args([module.__name__.split(".")[-1][:-1]] + list(argv)))
    return code, out.getvalue()


class Base(HomeCase):
    messy = False

    def setUp(self):
        super().setUp()
        core.ensure_private()
        self.addCleanup(os.chdir, os.getcwd())
        for slug, apart in (("acme", "no"), ("shop", "yes")):
            (self.home / slug).mkdir()
            put(self.data / "areas" / slug / "area.md",
                core.render({"name": slug.title(), "paths": "~/" + slug, "apart": apart}, ""))
        os.chdir(str(self.root))


class Tasks(Base):
    def test_add_and_read_back(self):
        t = tasks.add('Paint the "big" lamp "red"', "Two coats.\n\nKey " + GITHUB, due="2026-01-09")
        self.assertEqual(("unsorted", "open", "2026-01-09", []), (t["area"], t["status"], t["due"], t["notes"]))
        self.assertEqual('Paint the "big" lamp "red"', tasks.get("paint")["name"])
        self.assertIn("Two coats.", t["body"])
        self.no_secrets_in_data()
        for bad in ("tomorrow", "2026-02-30"):
            self.assertRaises(ValueError, tasks.add, "x", due=bad)
        self.assertRaises(ValueError, tasks.add, "  ")
        self.assertRaises(ValueError, tasks.add, "x", project="nope")
        self.assertRaises(ValueError, tasks.get, "")

    def test_long_name_keeps_the_text(self):
        start = "Go through every lamp in the warehouse and write down the colour and the state of each one "
        one, two = tasks.add(start + "by Friday", "Bring a torch."), tasks.add(start + "by Monday")
        self.assertLessEqual(len(one["name"]), 80)
        self.assertEqual(start + "by Friday\n\nBring a torch.", one["body"])
        self.assertNotEqual(one["id"], two["id"])
        self.assertEqual(one["id"], tasks.add(start + "by Friday", "Bring a torch.")["id"])
        long = tasks.add("Fix the lamp order: " + "it sorts by colour but must sort by price " * 3)
        self.assertEqual("Fix the lamp order", long["name"])

    def test_same_name(self):
        one = tasks.add("Fix lamp")
        two = tasks.add("fix LAMP", "The brass one", due="2026-01-01")
        self.assertEqual((one["id"], False, "2026-01-01"), (two["id"], two["new"], two["due"]))
        self.assertIn("The brass one", two["notes"][0])
        self.assertEqual(1, len(tasks.add("Fix lamp", "The brass one")["notes"]))
        tasks.set_status(one["id"], "done")
        self.assertTrue(tasks.add("Fix lamp")["new"])
        self.assertEqual("fix-lamp", tasks.get("fix-lamp")["id"])

    def test_order(self):
        for name, due in (("later", ""), ("due two", "2026-02-02"), ("due one", "2026-01-01"), ("stuck", ""),
                          ("busy", ""), ("over", "")):
            tasks.add(name, due=due)
        for id, status in (("stuck", "blocked"), ("busy", "active"), ("over", "done")):
            tasks.set_status(id, status)
        self.assertEqual(["busy", "stuck", "due-one", "due-two", "later"], [t["id"] for t in tasks.tasks()])
        self.assertEqual("over", tasks.tasks(done=True)[-1]["id"])
        self.assertRaises(ValueError, tasks.get, "due")

    def test_notes_and_edits_keep_the_rest(self):
        t = tasks.add("Lamp", "Body\n\n## Notes\n\nmy own heading")
        put(t["path"], t["path"].read_text().replace("status:", "mine: keep\nstatus:"))
        tasks.set_status("lamp", "active", "one\ntwo")
        t = tasks.set_status("lamp", "blocked", "three")
        self.assertIn("my own heading", t["body"])
        self.assertEqual(["one two", "three"], [n[18:] for n in t["notes"]])
        t = tasks.edit("lamp", name="Big lamp", body="New body", due="2026-03-03")
        self.assertEqual(("lamp", "Big lamp", "New body", 2), (t["id"], t["name"], t["body"], len(t["notes"])))
        self.assertEqual("", tasks.edit("lamp", due="")["due"])
        self.assertIn("mine: keep\n", t["path"].read_text())
        tasks.edit("lamp", name="word " * 30)
        self.assertIn("New body", tasks.get("lamp")["body"])

    def test_move_never_overwrites(self):
        t = tasks.add("Lamp", "mine", area="acme")
        other = put(self.data / "areas" / "shop" / "tasks" / "lamp.md", "---\nname: Other\n---\n\ntheirs\n")
        self.assertRaises(ValueError, tasks.get, "lamp")
        moved = tasks.edit("acme/lamp", area="shop")
        self.assertEqual(("shop", "lamp-2", "mine"), (moved["area"], moved["id"], moved["body"]))
        self.assertIn("theirs", other.read_text())
        self.assertFalse(t["path"].exists())
        self.assertRaises(ValueError, tasks.edit, "lamp-2", area="nowhere")

    def test_areas_kept_apart(self):
        for area in ("acme", "shop", "unsorted"):
            tasks.add("In " + area, area=area)

        def seen(folder, *args):
            os.chdir(str(folder))
            return {a for a in ("acme", "shop", "unsorted") if "in-" + a in cli(tasks, "list", *args)[1]}
        self.assertEqual({"acme", "shop", "unsorted"}, seen(self.root))
        self.assertEqual({"shop"}, seen(self.home / "shop"))
        self.assertEqual({"acme", "unsorted"}, seen(self.home / "acme"))
        self.assertEqual(1, cli(tasks, "list", "--area", "shop")[0])
        self.assertEqual(1, cli(tasks, "show", "in-shop")[0])
        self.assertEqual("acme", tasks.add("Here")["area"])

    def test_command(self):
        self.assertIn("No open tasks", cli(tasks)[1])
        cli(tasks, "add", "Fix", "lamp", "--body", "brass")
        self.assertIn("active", cli(tasks, "start", "fix")[1])
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertRaises(SystemExit, cli, tasks, "stop", "fix")
        self.assertIn("open", cli(tasks, "stop", "fix", "--note", "half done, next the glass")[1])
        self.assertIn("next the glass", cli(tasks, "show", "fix")[1])
        cli(tasks, "done", "fix")
        self.assertIn("done", cli(tasks, "stop", "fix", "--note", "late thought")[1])
        self.assertNotIn("fix-lamp", cli(tasks, "list")[1])
        self.assertIn("fix-lamp", cli(tasks, "list", "--all")[1])
        self.assertEqual(1, cli(tasks, "edit", "fix")[0])

    def test_project_gives_the_area(self):
        put(self.data / "areas" / "shop" / "projects" / "site.md", "---\nname: Site\npath: ~/shop/site\n---\n")
        t = tasks.add("Fix", project="site")
        self.assertEqual(("shop", "site"), (t["area"], t["project"]))
        self.assertIn("fix", cli(projects, "show", "site")[1])
        os.chdir(str(self.home / "acme"))
        self.assertEqual(1, cli(tasks, "add", "Other", "--project", "site")[0])
