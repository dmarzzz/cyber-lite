"""The local page: who may open it, what it shows, and that file text cannot do anything in it."""
import http.client
import re
import sys
import threading
import time
import types
from datetime import date, timedelta
from unittest import mock

import lite
from fixtures import ANTHROPIC, HomeCase, put, repo, snapshot
from lite import core, page

EVIL = "<script>alert(1)</script>\"'><img src=x onerror=alert(1)>"


def task(area, slug, name, status="open", **more):
    return dict({"id": slug, "area": area, "name": name, "project": "", "status": status, "due": "", "created": "",
                 "updated": "", "body": "", "notes": []}, **more)


class Page(HomeCase):
    messy = False

    def setUp(self):
        super().setUp()
        core.ensure_private()
        areas = self.data / "areas"
        for slug, name, apart in (("shop", "Harbour Shop", "no"), ("clinic", "Hill Clinic", "yes"), ("fund", "Empty Fund", "no")):
            put(areas / slug / "area.md", core.render({"name": name, "paths": "~/" + slug, "apart": apart}, ""))
        put(self.data / "open.md", "# Waiting\n\n- Which %s folder?\n" % EVIL)
        self.repo = repo(self.home, self.home / "shop" / "lamps", {"a.txt": "a"})
        put(self.repo / "new.txt", "x")
        self.tasks = [
            task("shop", "fix", "Fix " + EVIL, "active", project="lamps", due=(date.today() - timedelta(2)).isoformat(),
                 notes=["2026-01-02 15:04: first", "2026-01-03 15:04: half done, next the " + EVIL]),
            task("clinic", "wait", "Wait for the form", "blocked"), task("shop", "old", "Old job", "done")]
        self.tasks += [task("shop", "n%d" % i, "Next job %d" % i) for i in range(5)]
        for t in self.tasks:
            t["path"] = put(areas / t["area"] / "tasks" / (t["id"] + ".md"), core.render(
                {"name": t["name"], "status": t["status"]}, "Detail of %s\nkey %s\n%s" % (t["id"], ANTHROPIC, EVIL)))
        self.projects = [{"id": i, "area": "shop", "name": i, "path": "~/shop/" + i, "status": "active", "exists": here,
                          "page": put(areas / "shop" / "projects" / (i + ".md"), core.render({"name": i, "never": "Never sell"}, EVIL))}
                         for i, here in (("lamps", True), ("gone", False))]
        self.use("tasks", tasks=lambda area=None, done=False: [t for t in self.tasks if done or t["status"] != "done"])
        self.use("projects", projects=lambda: self.projects)
        page._facts.clear()
        self.server = page.serve(0)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.cookie = self.ask("/?key=" + self.server.key, cookie="")[1]["Set-Cookie"].split(";")[0]

    def use(self, name, **functions):
        """Stand in for a module of the kit, so these tests only test the page."""
        module = types.ModuleType("lite." + name)
        vars(module).update(functions)
        for patch in (mock.patch.dict(sys.modules, {"lite." + name: module}), mock.patch.object(lite, name, module, create=True)):
            patch.start()
            self.addCleanup(patch.stop)

    def ask(self, path="/", method="GET", cookie=None, host=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        self.addCleanup(c.close)
        c.request(method, path, headers={"Cookie": self.cookie if cookie is None else cookie,
                                         "Host": host or "127.0.0.1:%d" % self.port})
        r = c.getresponse()
        return r.status, r.headers, r.read().decode("utf-8")

    def text(self, path="/"):
        code, _, body = self.ask(path)
        self.assertEqual(200, code, body)
        return body

    # Who may open it

    def test_only_this_mac_listens(self):
        self.assertEqual("127.0.0.1", self.server.server_address[0])

    def test_wrong_host_is_refused_even_with_the_key(self):
        for host in ("evil.example:%d" % self.port, "127.0.0.1", "localhost:1", "127.0.0.1:%d.evil.example" % self.port):
            for path in ("/", "/?key=" + self.server.key):
                code, headers, body = self.ask(path, host=host)
                self.assertEqual((403, None, "Wrong address."), (code, headers["Set-Cookie"], body))
        self.assertEqual(200, self.ask(host="localhost:%d" % self.port)[0])

    def test_key_is_needed_then_becomes_a_cookie(self):
        for cookie, path in (("", "/"), ("lite=" + "0" * 64, "/"), ("lite=" + self.server.key, "/"), ("", "/?key=wrong"),
                             ("", "/?key=%C3%A9"), ("", "/task/shop/fix")):
            code, _, body = self.ask(path, cookie=cookie)
            self.assertEqual(403, code)
            self.assertNotIn("Harbour", body)
        code, headers, _ = self.ask("/area/shop?key=" + self.server.key, cookie="")
        self.assertEqual((303, "/area/shop"), (code, headers["Location"]))
        for part in ("HttpOnly", "SameSite=Strict", "Path=/"):
            self.assertIn(part, headers["Set-Cookie"])
        self.assertNotIn(self.server.key, headers["Set-Cookie"])
        self.assertEqual("/evil.example", self.ask("//evil.example?key=" + self.server.key)[1]["Location"])

    def test_key_is_kept_and_private(self):
        path = self.data / "private" / "page-token"
        self.assertEqual(0o600, path.stat().st_mode & 0o777)
        self.assertEqual(self.server.key, page.token())

    def test_next_free_port(self):
        other = page.serve(self.port)
        self.addCleanup(other.server_close)
        self.assertGreater(other.server_address[1], self.port)

    def test_read_only(self):
        before = snapshot(self.home, skip=())
        for method in ("POST", "PUT", "DELETE", "PATCH", "OPTIONS"):
            self.assertEqual(501, self.ask(method=method)[0], method)
        code, headers, body = self.ask(method="HEAD")
        self.assertEqual((200, ""), (code, body))
        self.assertGreater(int(headers["Content-Length"]), 1000)
        for path in ("/", "/area/shop", "/task/shop/fix", "/project/shop/lamps"):
            self.text(path)
        self.same(before, snapshot(self.home, skip=()))

    # File text is not trusted

    def test_nothing_from_a_file_runs_and_no_key_shows(self):
        for path in ("/", "/area/shop", "/task/shop/fix", "/project/shop/lamps", "/search?q=%3Cscript%3Ealert(1)", "/area/%3Cscript%3E"):
            code, headers, body = self.ask(path)
            self.assertNotRegex(body, r"(?i)<(script|img)", path)
            self.assertNotIn(ANTHROPIC, body)
            self.assertNotRegex(body, r"(?i)(src|href)=\"?(https?:|//|javascript:)")
            policy = headers["Content-Security-Policy"]
            self.assertIn("default-src 'none'", policy)
            self.assertNotIn("unsafe", policy)
            self.assertEqual("no-store", headers["Cache-Control"])

    def test_address_never_opens_a_file(self):
        put(self.home / "secret.md", "wombat")
        for path in ("/task/shop/../../../../secret", "/task/shop/..%2F..%2F..%2F..%2Fsecret", "/area/..", "/task/clinic/fix",
                     "/project/shop/fix", "/open.md", "/private/page-token", "/area/shop/x", "/search?q=x&area=nope", "/task/shop/%00"):
            code, _, body = self.ask(path)
            self.assertEqual(404, code, path)
            self.assertNotIn("wombat", body)

    # What it shows

    def test_home(self):
        body = self.text()
        for words in ("Harbour Shop", "Hill Clinic", "Empty Fund", "Active: 1", "Blocked: 1", "half done, next", "2 days late",
                      "Next: 5", "2 more", "1 file<", "just now", "not on this Mac", "Wait for the form", "1 question",
                      "No tasks yet", "lite task add", "No projects yet", "cyber-lite is not set up"):
            self.assertIn(words, body)
        self.assertNotIn("Old job", body)
        self.assertNotIn("15:04: first", body)

    def test_area_task_and_project(self):
        body = self.text("/area/shop")
        for words in ("Old job", "Done: 1", "Next job 4", "Fix "):
            self.assertIn(words, body)
        self.assertNotIn("Wait for the form", body)
        self.assertIn("Detail of fix", self.text("/task/shop/fix"))
        self.assertIn("Never sell", self.text("/project/shop/lamps"))

    def test_first_day(self):
        self.tasks, self.projects = [], []
        for p in (self.data / "areas").glob("*/area.md"):
            p.unlink()
        (self.data / "open.md").unlink()
        self.assertIn("No areas yet. Run lite setup", self.text())

    def test_a_part_that_fails_is_named(self):
        self.use("tasks", tasks=mock.Mock(side_effect=RuntimeError("bad disk")))
        self.use("backup", config=lambda: {"last_good": 1}, problem=lambda: "the last good backup was long ago")
        body = self.text()
        self.assertIn("Could not read tasks: bad disk", body)
        self.assertIn("Backup: the last good backup was long ago", body)

    def test_backup_line(self):
        self.use("backup", config=lambda: {}, problem=lambda: "")
        self.assertIn("Backup: not set up yet", self.text())
        self.use("backup", config=lambda: {"last_good": time.time() - 7300}, problem=lambda: "")
        self.assertIn("Backup: last good copy 2 hours ago", self.text())

    def test_search_hides_areas_kept_apart(self):
        put(self.data / ".lite", "")
        put(self.data / "areas" / "clinic" / "memory" / "p.md", core.render({"name": "pangolin"}, "The pangolin closes in May"))
        put(self.data / "memory" / "g.md", core.render({"name": "giraffe"}, "Giraffe lamps ship on Monday"))
        self.assertIn("ship on Monday", self.text("/search?q=giraffe"))
        for path in ("/search?q=pangolin", "/search?q=pangolin&area=shop"):
            body = self.text(path)
            self.assertNotIn("closes in May", body)
            self.assertIn("kept apart: Hill Clinic", body)
        self.assertIn("closes in May", self.text("/search?q=pangolin&area=clinic"))
        self.assertIn('name="area" value="clinic"', self.text("/area/clinic"))
        self.assertIn("Type a few words", self.text("/search?q="))

    def test_slow_repos_do_not_hold_the_page(self):
        self.projects = [dict(self.projects[0], id="r%d" % i, name="r%d" % i, path="~/shop/r%d" % i) for i in range(60)]
        stop = threading.Event()
        self.addCleanup(stop.set)
        with mock.patch.object(page, "_look", lambda path: stop.wait(10) and {"note": "seen"}):
            start = time.time()
            body = self.text()
            self.assertLess(time.time() - start, 1)
            self.assertIn("still checking, reload", body)
            stop.set()
            deadline = time.time() + 5
            while page._running and time.time() < deadline:
                time.sleep(0.01)
            self.assertIn("seen", self.text())

    def test_git_runs_nothing_from_the_repo(self):
        put(self.repo / "hook.sh", "#!/bin/sh\ntouch '%s/ran'\n" % self.root, 0o755)
        with open(str(self.repo / ".git" / "config"), "a") as f:
            f.write("[core]\n\tfsmonitor = %s/hook.sh\n" % self.repo)
        self.assertRegex(page._look(str(self.repo))["subject"], "first")
        self.assertFalse((self.root / "ran").exists())


class Words(HomeCase):
    messy = False

    def test_dates(self):
        for days, words in ((0, "today"), (1, "tomorrow"), (4, "in 4 days"), (-1, "1 day late")):
            self.assertIn(words, page.due({"status": "open", "due": (date.today() + timedelta(days)).isoformat()}))
        self.assertEqual("soon &lt;b&gt;", page.due({"status": "open", "due": "soon <b>"}))
        self.assertTrue(re.match(r"\d\d \w{3} \d{4}$", page.ago("2020-01-02 10:00")))
