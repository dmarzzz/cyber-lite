"""Search over memories, projects, systems, instructions and past sessions."""
from fixtures import HomeCase, put, snapshot
from lite import core, memory, search


class Search(HomeCase):
    def setUp(self):
        super().setUp()
        core.ensure_private()
        (self.data / "memory").mkdir()
        put(self.data / ".lite", "")  # the mark that this folder belongs to the kit
        put(self.data / "areas" / "shop" / "area.md",
            core.render({"name": "Shop", "paths": "~/code/shop", "apart": "yes"}, ""))
        put(self.data / "systems" / "graph.md", core.render(
            {"name": "Graph", "choice": "use", "status": "active", "description": "wallaby graph"}, "Ask it."))
        memory.remember("The pangolin deal closes in May", name="pangolin", area="shop")
        memory.remember("Giraffe lamps ship on Monday", name="giraffe", type="fact")

    def hits(self, query, **kw):
        return search.search(query, **kw)

    def test_finds_each_kind(self):
        search.refresh()
        for query, kind in (("giraffe", "memory"), ("wallaby", "system"), ("flamingo", "session"),
                            ("invoices", "claude-memory"), ("metric units", "instructions")):
            found = self.hits(query, everything=True)
            self.assertIn(kind, [h["kind"] for h in found], query)
            self.assertLessEqual({"kind", "path", "title", "when", "cwd", "snippet"}, set(found[0]))
            self.assertEqual({kind}, {h["kind"] for h in self.hits(query, everything=True, kind=kind)})

    def test_sessions_hold_what_was_said(self):
        search.refresh()
        for word in ("zeppelin", "marmalade"):
            self.assertTrue(self.hits(word, everything=True, kind="session"), word)
        self.assertFalse(self.hits("quokkathought", everything=True), "thinking is indexed")

    def test_refresh_counts_and_follows_changes(self):
        done, left = search.refresh()
        self.assertGreater(done, 5)
        self.assertEqual(0, left)
        self.assertEqual((0, 0), search.refresh())
        (self.data / "memory" / "giraffe.md").unlink()
        search.refresh()
        self.assertFalse(self.hits("giraffe", kind="memory"))

    def test_no_time_left_is_not_an_error(self):
        self.assertGreater(search.refresh(budget=0)[1], 0)

    def test_limit(self):
        for i in range(12):
            put(self.data / "memory" / ("okapi-%d.md" % i), core.render({"name": "okapi %d" % i, "type": "fact"}, "okapi fact %d" % i))
        search.refresh()
        self.assertEqual(8, len(self.hits("okapi")))
        self.assertEqual(3, len(self.hits("okapi", limit=3)))

    def test_odd_queries_do_not_break(self):
        search.refresh()
        for q in ('"', "'", "giraffe's", "gir*", "*", "(", ")", "a AND", "NOT", "NEAR(a b)", "-x", "title:x", "c++", "",
                  "   ", "a/b.c", "^a", "{}", "\u6f22\u5b57", "x" * 5000, "\x00", "%_"):
            self.assertIsInstance(self.hits(q), list, repr(q))
        self.assertTrue(self.hits('"giraffe" (lamps)?'))

    def test_apart_area(self):
        code, out = self.lite("search", "pangolin", cwd=self.home)
        self.assertEqual(0, code, out)
        self.assertNotIn("closes in May", out)
        self.assertFalse(self.hits("pangolin"))
        self.assertTrue(self.hits("pangolin", everything=True))
        inside = self.lite("search", "pangolin", cwd=self.home / "code" / "shop")[1]
        self.assertIn("pangolin", inside.lower())
        self.assertIn("closes in May", inside)

    def test_sessions_from_an_apart_area_are_hidden_too(self):
        search.refresh()
        self.assertFalse(self.hits("zeppelin"))
        self.assertTrue(self.hits("flamingo"))

    def test_no_secret_and_no_change(self):
        before = snapshot(self.home)
        search.refresh()
        self.no_secrets_in_data()  # search.db and any file beside it
        for word in ("permits", "password", "aws", "key", "tabs token"):
            code, out = self.lite("search", word, "--all")
            self.assertEqual(0, code, out)
            self.no_secrets(out, "lite search " + word)
        self.same(before, snapshot(self.home))
