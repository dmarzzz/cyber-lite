import json

from fixtures import HomeCase, put


class Guard(HomeCase):
    messy = False

    def setUp(self):
        super().setUp()
        for name, apart in (("shop", "yes"), ("farm", "no"), ("barn", "no")):
            put(self.home / name / "a.txt", "x")
            put(self.data / "areas" / name / "area.md", "---\nname: %s\npaths: ~/%s\napart: %s\n---\n" % (name, name, apart))

    def denied(self, cwd, tool, **given):
        code, out = self.lite("guard", stdin=json.dumps({"cwd": str(self.home / cwd), "tool_name": tool, "tool_input": given}))
        self.assertEqual(0, code)
        return "deny" in out

    def test_both_ways_and_only_where_asked(self):
        shop, farm = str(self.home / "shop" / "a.txt"), str(self.home / "farm" / "a.txt")
        self.assertTrue(self.denied("farm", "Read", file_path=shop))
        self.assertTrue(self.denied("shop", "Read", file_path=farm))
        self.assertTrue(self.denied("farm", "Grep", pattern="x", path=str(self.home / "shop")))
        self.assertTrue(self.denied("farm", "Glob", pattern="../shop/**/*.txt"))
        self.assertTrue(self.denied("farm", "Read", file_path=str(self.data / "areas" / "shop" / "tasks" / "t.md")))
        for command in ("cat ~/shop/a.txt", "cat ../shop/a.txt", 'grep x "$HOME/shop/a.txt"', "cd ../shop && ls"):
            self.assertTrue(self.denied("farm", "Bash", command=command), command)
        self.assertFalse(self.denied("farm", "Read", file_path=farm))
        self.assertFalse(self.denied("farm", "Read", file_path=str(self.home / "barn" / "a.txt")))
        self.assertFalse(self.denied("shop", "Bash", command="cat ./a.txt /etc/hosts"))
        self.assertFalse(self.denied(".", "Read", file_path=shop))

    def test_garbage_lets_work_go_on(self):
        self.assertEqual((0, ""), self.lite("guard", stdin="nonsense"))
