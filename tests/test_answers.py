"""What the user decided, and what happens when they change their mind. Mostly: kept apart means kept apart."""
import json
import os

from fixtures import HomeCase, memory_md, project_dir, put


class Answers(HomeCase):
    def setUp(self):
        super().setUp()
        self.shop = self.home / "code" / "shop"
        self.shop.mkdir(parents=True, exist_ok=True)
        self.data = self.home / "lite"

    def setup(self, expect=0, **answers):
        put(self.data / ".lite", "")
        put(self.data / "private" / "answers.json", json.dumps(answers))
        code, out = self.lite("setup", "--yes")
        self.assertNotIn("Traceback", out)
        self.assertEqual(expect, code, out)
        return out

    def area(self, apart=True, paths=("~/code/shop",), **more):
        return dict({"name": "Shop", "paths": list(paths), "apart": apart}, **more)

    def index(self):
        return (self.data / "memory" / "INDEX.md").read_text()

    def test_names_that_lose_letters_stay_two_areas(self):
        self.setup(areas=[self.area(name="\U0001F680"), dict(name="\U0001F3A8", paths=[], apart=False)])
        self.assertEqual(2, len(list((self.data / "areas").glob("*/area.md"))))

    def test_remember_inside_an_apart_area_stays_there(self):
        self.setup(areas=[self.area()])
        self.lite("remember", "Margins are forty percent", cwd=self.shop)
        self.assertNotIn("forty", self.index())
        self.assertIn("forty", self.lite("search", "margins", cwd=self.shop)[1])
        self.assertNotIn("forty", self.lite("search", "margins")[1])

    def test_old_sessions_stay_hidden_after_the_folder_moves(self):
        folder = project_dir(self.home / ".claude", self.shop)
        put(folder / "s.jsonl", json.dumps({"type": "user", "cwd": str(self.shop), "timestamp": "2026-01-01T00:00:00Z",
                                            "message": {"role": "user", "content": "the walrus invoice"}}) + "\n")
        self.setup(areas=[self.area()])
        os.rename(str(self.shop), str(self.home / "code" / "store"))
        self.setup(areas=[self.area(paths=["~/code/store"])])
        self.assertNotIn("walrus invoice", self.lite("search", "walrus")[1])
        self.assertIn("walrus invoice", self.lite("search", "walrus", cwd=self.home / "code" / "store")[1])

    def test_memories_move_when_an_area_becomes_apart(self):
        put(project_dir(self.home / ".claude", self.shop) / "memory" / "price.md",
            memory_md("price", "Walrus pricing is secret sauce", "Walrus pricing is secret sauce"))
        found = [l.split()[0] for l in self.lite("import")[1].splitlines() if " price" in l]
        self.setup(areas=[self.area(apart=False)], take=found)
        self.assertIn("Walrus", self.index())
        self.setup(areas=[self.area(apart=True)], take=found)
        self.assertNotIn("Walrus", self.index())

    def test_a_system_of_an_apart_area_is_not_shared(self):
        self.setup(areas=[self.area()], systems=[{"name": "Till", "choice": "read", "description": "walrus till", "area": "Shop"}])
        self.assertNotIn("walrus till", self.index())
        self.assertNotIn("walrus till", self.lite("search", "walrus")[1])
        self.assertIn("walrus till", self.lite("search", "walrus", cwd=self.shop)[1])

    def test_rename_and_retire_and_new_words(self):
        one = {"name": "Notes", "choice": "read", "description": "d", "how": "old way"}
        self.setup(areas=[self.area()], systems=[one])
        self.setup(areas=[self.area(name="Store", was="Shop")], systems=[dict(one, how="new way", status="retired")])
        self.assertEqual(["store"], [p.parent.name for p in (self.data / "areas").glob("*/area.md")])
        self.assertIn("new way", (self.data / "systems" / "notes.md").read_text())
        self.assertIn("retired, do not use", self.index())

    def test_bad_answers_stop_before_anything_changes(self):
        put(self.data / ".lite", "")
        for bad in ("{broken", "[]", '{"areas": [{"name": "A", "paths": "~/code"}]}', '{"areas": [{"paths": []}]}',
                    '{"areas": [{"name": "A", "paths": ["~"]}]}', '{"areas": [{"name": "A", "apart": "no"}]}',
                    '{"open": "text"}', '{"systems": [{"name": "A", "choice": "maybe"}]}', '{"areas": "x"}'):
            put(self.data / "private" / "answers.json", bad)
            code, out = self.lite("setup", "--yes")
            self.assertNotIn("Traceback", out)
            self.assertEqual(1, code, bad)
            self.assertFalse((self.data / "installed.json").exists(), bad)
        self.setup(areas=[{"name": "A", "paths": None}], systems=[{"name": "B", "description": None}], open=None)
