"""Faults an independent review found. Each stays fixed."""
import json
import os
import shutil

from fixtures import HomeCase, put, snapshot
from lite import core

COLON = ":"


class Review(HomeCase):
    messy = False

    def setUp(self):
        super().setUp()
        put(self.home / ".claude" / "CLAUDE.md", "mine\n")
        put(self.home / ".claude" / "settings.json", '{"model": "x"}\n')
        self.settings = self.home / ".claude" / "settings.json"
        self.before = snapshot(self.home)

    def test_memory_text_never_imports_a_file(self):
        self.lite("setup", "--yes")
        for text in ("see **@~/d/c.txt** now", "a [@~/d/c.txt](x) link", "run `cat @~/d/c.txt now`"):
            self.lite("remember", text)
        self.assertNotIn("@", (self.data / "memory" / "INDEX.md").read_text())

    def test_more_shapes_of_secrets(self):
        bot = "1234567890" + COLON + "AbCdEfGhIjKlMnOpQrStUvWxYz012345678"
        for text, hidden in (("https://api.telegram.org/bot%s/x" % bot, "AbCdEf"), ("TOK" + "EN" + COLON + " Bearer xyzzy", "xyzzy"),
                             ('pass' + 'word%s "three word phrase"' % COLON, "phrase")):
            self.assertNotIn(hidden, core.redact(text))

    def edit(self, change):
        s = json.loads(self.settings.read_text())
        change(s)
        self.settings.write_text(json.dumps(s))

    def test_undo_finds_the_hook_of_an_older_or_moved_kit(self):
        self.lite("setup", "--yes")

        def move(s):
            s["theme"] = "dark"
            s["hooks"]["SessionStart"][0]["hooks"][0]["command"] = '"/old/place/bin/lite" hook 2>/dev/null || true'
            s["permissions"]["allow"][0] = "Bash(/old/place/bin/lite search:*)"
        self.edit(move)
        self.lite("undo")
        self.assertEqual({"model": "x", "theme": "dark"}, json.loads(self.settings.read_text()))

    def test_setup_replaces_the_hook_of_a_moved_kit(self):
        self.lite("setup", "--yes")
        self.edit(lambda s: s["hooks"]["SessionStart"][0]["hooks"][0].update(command='"/old/bin/lite" hook 2>/dev/null || true'))
        self.lite("setup", "--yes")
        self.assertEqual(1, self.settings.read_text().count("bin/lite\\\" hook"))
        self.assertNotIn("/old/", self.settings.read_text())
        self.lite("undo")
        self.assertEqual({"model": "x"}, json.loads(self.settings.read_text()))

    def test_undo_keeps_trying_after_broken_json(self):
        self.lite("setup", "--yes")
        good = self.settings.read_text()
        self.settings.write_text(good + "}")
        code, out = self.lite("undo")
        self.assertEqual(1, code)
        self.assertIn("not valid JSON", out)
        self.settings.write_text(good)
        self.assertEqual(0, self.lite("undo")[0])
        self.same(self.before, snapshot(self.home))

    def test_undo_still_works_after_the_data_folder_was_deleted(self):
        self.lite("setup", "--yes")
        shutil.rmtree(str(self.data))
        self.assertEqual(0, self.lite("setup", "--yes")[0])
        self.lite("undo")
        self.assertEqual("mine\n", (self.home / ".claude" / "CLAUDE.md").read_text())
        self.assertEqual({"model": "x"}, json.loads(self.settings.read_text()))
        self.assertFalse(os.path.lexists(str(self.home / ".claude" / "skills" / "lite-setup")))

    def test_undo_before_setup_touches_nothing(self):
        put(self.data / "theirs.txt", "x")
        self.lite("undo")
        self.assertEqual(["theirs.txt"], os.listdir(str(self.data)))

    def test_hand_edits_survive_setup(self):
        put(self.home / "shop" / "a", "")
        self.data.mkdir()
        put(self.data / ".lite", "")
        put(self.data / "private" / "answers.json", json.dumps(
            {"me": "Baker", "open": ["one?"], "areas": [{"name": "Shop", "paths": ["~/shop"], "apart": False}]}))
        self.lite("setup", "--yes")
        area, open_, me = self.data / "areas/shop/area.md", self.data / "open.md", self.data / "memory/about-me.md"
        area.write_text(area.read_text().replace("apart: no", "apart: yes"))
        open_.write_text("# done\n")
        me.write_text(me.read_text() + "More.\n")
        kept = [p.read_text() for p in (area, open_, me)]
        self.lite("setup", "--yes")
        self.assertEqual(kept, [p.read_text() for p in (area, open_, me)])
