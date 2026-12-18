"""Memories, areas, the index cap, starter lessons, and copying Claude's own memories."""
from fixtures import GITHUB, HomeCase, put, snapshot
from lite import core, memory, scan


class Memory(HomeCase):
    def setUp(self):
        super().setUp()
        core.ensure_private()
        (self.data / "memory").mkdir()

    def index(self):
        return (self.data / "memory" / "INDEX.md").read_text(encoding="utf-8")

    def area(self, slug, path, apart="no"):
        put(self.data / "areas" / slug / "area.md",
            core.render({"name": slug.title(), "paths": path, "apart": apart}, "About " + slug))

    def test_remember(self):
        path = memory.remember("Use tabs. Key " + GITHUB, why="Asked twice", how="In every repo", name="Tabs please")
        meta, body = core.parse(path.read_text(encoding="utf-8"))
        self.assertEqual("correction", meta["type"])
        for word in ("Use tabs", "**Why:**", "Asked twice", "**How to apply:**", "In every repo"):
            self.assertIn(word, body)
        self.no_secrets_in_data()
        self.assertIn(path.name, self.index())

    def test_same_name_updates(self):
        one = memory.remember("Old fact", name="lamp", type="fact")
        two = memory.remember("New fact", name="lamp", type="fact")
        self.assertEqual(one, two)
        text = two.read_text(encoding="utf-8")
        self.assertIn("New fact", text)
        self.assertNotIn("Old fact", text)

    def test_names_cannot_leave_the_folder(self):
        path = memory.remember("x fact", name="../../../.claude/CLAUDE")
        self.assertEqual(self.data / "memory", path.parent)
        self.assertNotEqual("INDEX.md", memory.remember("y fact", name="INDEX").name.replace("index", "INDEX"))

    def test_index_never_passes_the_cap(self):
        for i in range(500):
            put(self.data / "memory" / ("long-%03d.md" % i), core.render(
                {"name": "long-%03d" % i, "description": "caf\u00e9 \u6f22 " * 60, "type": "fact"}, "body " * 50))
        size = memory.build_index()
        raw = (self.data / "memory" / "INDEX.md").read_bytes()
        self.assertEqual(len(raw), size)
        self.assertLessEqual(size, core.INDEX_CAP)
        self.assertGreater(size, core.INDEX_CAP // 4)
        raw.decode("utf-8")  # not cut in the middle of a letter

    def test_area_for_takes_the_longest_match(self):
        self.area("acme", "~/code, ~/other")
        self.area("shop", "~/code/shop", "yes")
        self.assertEqual("shop", memory.area_for(self.home / "code" / "shop" / "src")["slug"])
        self.assertEqual("acme", memory.area_for(self.home / "code" / "shopping")["slug"])
        self.assertIsNone(memory.area_for(self.home / "codex"))
        self.assertEqual({"acme": False, "shop": True}, {a["slug"]: a["apart"] for a in memory.areas()})

    def test_apart_area_shows_only_inside(self):
        self.area("shop", "~/code/shop", "yes")
        path = memory.remember("The pangolin deal is secret", name="pangolin deal", area="shop")
        self.assertEqual(self.data / "areas" / "shop" / "memory", path.parent)
        memory.build_index()
        self.assertNotIn("pangolin", self.index().lower())
        inside = memory.area_index(memory.area_for(self.home / "code" / "shop"))
        self.assertIn("pangolin", "\n".join(inside).lower())

    def test_deleted_starter_stays_deleted(self):
        memory.install_starter()
        lesson = self.data / "memory" / "zz-test-lesson.md"
        self.assertTrue(lesson.exists())
        self.assertFalse((self.data / "memory" / "README.md").exists())
        lesson.unlink()
        memory.install_starter()
        self.assertFalse(lesson.exists())

    def test_starter_keeps_your_edit(self):
        memory.install_starter()
        lesson = put(self.data / "memory" / "zz-test-lesson.md", "my own words\n")
        memory.install_starter()
        self.assertEqual("my own words\n", lesson.read_text())

    def test_take_copies_and_never_moves(self):
        before = snapshot(self.home)
        found = {c["name"]: c for c in memory.candidates()}
        self.assertEqual({"tabs", "invoices"}, set(found))
        self.assertEqual(2, len({c["config_dir"] for c in found.values()}))
        self.assertEqual("Invoices go out on Fridays", found["invoices"]["description"])
        ids = [c["id"] for c in found.values()]
        self.assertEqual(2, memory.take(ids))
        self.same(before, snapshot(self.home))
        kept = {p: p.read_bytes() for p in (self.data / "memory").glob("*.md") if p.name != "INDEX.md"}
        self.assertEqual(2, len(kept))
        self.no_secrets_in_data()
        for p in kept:
            p.write_text("edited\n")
        memory.take(ids + ["no-such-id"])
        for p in kept:
            self.assertEqual("edited\n", p.read_text())

    def test_import_repos_writes_only_missing_files(self):
        self.area("shop", "~/code/shop")
        report = scan.scan()
        memory.import_repos(report)
        page = self.data / "areas" / "shop" / "projects" / "shop.md"
        self.assertIn("harbour lamps", page.read_text(encoding="utf-8"))
        self.assertTrue((self.data / "areas" / "unsorted" / "projects" / "agents-only.md").exists())
        self.no_secrets_in_data()
        page.write_text("mine\n")
        memory.import_repos(report)
        self.assertEqual("mine\n", page.read_text())
