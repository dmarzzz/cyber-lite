"""Starts real Claude Code sessions against a fake local API, to see what each account actually loads.
No login, no network, no cost. Skipped if Claude Code is not installed."""
import http.server
import json
import os
import shutil
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path

LITE = str(Path(__file__).resolve().parent.parent / "bin" / "lite")
CLAUDE = shutil.which("claude") or os.path.expanduser("~/.local/bin/claude")


class FakeAPI(http.server.BaseHTTPRequestHandler):
    seen = []

    def do_POST(self):
        FakeAPI.seen.append(self.rfile.read(int(self.headers.get("Content-Length", 0))).decode("utf-8", "replace"))
        events = [
            {"type": "message_start", "message": {"id": "m", "type": "message", "role": "assistant", "model": "x", "content": [],
                                                  "stop_reason": None, "stop_sequence": None,
                                                  "usage": {"input_tokens": 1, "output_tokens": 1}}},
            {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
            {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "ok"}},
            {"type": "content_block_stop", "index": 0},
            {"type": "message_delta", "delta": {"stop_reason": "end_turn", "stop_sequence": None}, "usage": {"output_tokens": 1}},
            {"type": "message_stop"}]
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for e in events:
            self.wfile.write(("event: %s\ndata: %s\n\n" % (e["type"], json.dumps(e))).encode())

    def log_message(self, *a):
        pass


@unittest.skipUnless(os.access(CLAUDE, os.X_OK), "Claude Code is not installed")
class Sessions(unittest.TestCase):
    def test_a_correction_reaches_every_account_and_folder(self):
        home = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, str(home), True)
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakeAPI)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        for d in (".claude", ".claude-work", "one", "two"):
            (home / d).mkdir()
        (home / ".claude" / "CLAUDE.md").write_text("Their own rule stays.\n")
        (home / ".claude-work" / "settings.json").write_text("{}")
        env = {"HOME": str(home), "PATH": os.environ["PATH"], "USER": "tester"}

        def lite(*args):
            return subprocess.run([LITE] + list(args), env=env, cwd=str(home / "one"), stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, timeout=120).stdout.decode()
        (home / "lite" / "private").mkdir(parents=True)
        (home / "lite" / ".lite").write_text("")
        (home / "lite" / "private" / "answers.json").write_text(json.dumps(
            {"me": "Runs a bakery", "areas": [{"name": "Bakery", "paths": ["~/two"], "apart": False}]}))
        lite("setup", "--yes")
        lite("remember", "Always quote prices in teal shells", "--why", "they asked")
        lite("remember", "Ovens are serviced on Tuesdays", "--area", "Bakery")

        def session(folder, config=None):
            FakeAPI.seen = []
            e = dict(env, ANTHROPIC_BASE_URL="http://127.0.0.1:%d" % server.server_port, ANTHROPIC_API_KEY="not-a-key",
                     CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1")
            if config:
                e["CLAUDE_CONFIG_DIR"] = str(home / config)
            subprocess.run([CLAUDE, "-p", "--tools", "", "--no-session-persistence", "hello"], env=e, cwd=str(home / folder),
                           stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=90)
            return "\n".join(FakeAPI.seen)
        for config in (None, ".claude-work"):
            sent = session("two", config)
            self.assertIn("teal shells", sent, "correction did not load for %s" % config)
            self.assertIn("Their own rule stays", sent)
            self.assertIn("Bakery", sent)
            self.assertIn("serviced on Tuesdays", sent, "the session hook did not add the area notes for %s" % config)
        self.assertNotIn("serviced on Tuesdays", session("one"))


if __name__ == "__main__":
    unittest.main()
