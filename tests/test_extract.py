"""rb extract: a run drafted from a final answer by a local LLM, here a fake OpenAI-compatible server."""
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from responseboard import extract  # noqa: E402
from responseboard import status as st  # noqa: E402

ANSWER = "ログイン画面を直しました。テスト 12 件は通りました。メールの送信はまだ作っていません。\n次はどちらにしますか？"


class FakeLLM(BaseHTTPRequestHandler):
    reply = "{}"
    seen = []

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])).decode("utf-8"))
        FakeLLM.seen.append((self.path, body))
        out = json.dumps({"choices": [{"message": {"role": "assistant", "content": FakeLLM.reply}}]}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def log_message(self, *a):
        pass


class ExtractTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), FakeLLM)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.server.server_port}/v1"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.env = dict(os.environ, RESPONSEBOARD_DB=str(self.dir / "runs.db"), PYTHONPATH=str(ROOT / "src"))
        FakeLLM.seen = []

    def tearDown(self):
        shutil.rmtree(self.dir)

    def rb(self, *args, stdin=b""):
        return subprocess.run([sys.executable, "-m", "responseboard", "--dir", str(self.dir), *args],
                              input=stdin, capture_output=True, env=self.env)

    def test_messy_model_output_becomes_a_valid_run(self):
        raw = {"status": "maybe", "title": "ログイン画面を直した" + "あ" * 50, "summary": "テスト 13 件が通った",
               "asks": [{"question": "次はどちらにしますか？", "options": ["パスワードの再設定", {"label": "x"}, "二段階認証"], "recommended": 1},
                        {"question": "選択肢なし"}, "壊れた"],
               "checks": [{"name": "テスト 12 ิ件", "result": "ok"}], "not_done": [{"title": "メールの送信", "reason": "まだ"}, {}],
               "next": {"title": ""}}
        run = extract.to_run(raw, ANSWER)
        d = {"schema": st.SCHEMA_ID, "project": {"name": "p"}, "source": {"tool": "t", "written_by": "extractor"}, "run": run}
        self.assertEqual(st.validate(d), [])
        self.assertEqual(run["status"], "needs_you")  # there is a question, whatever status said
        self.assertEqual(len(run["title"]), st.TITLE_MAX)
        self.assertEqual(run["asks"][0]["options"], ["パスワードの再設定", "二段階認証"])
        self.assertEqual(run["asks"][0]["recommended"], 1)
        self.assertEqual(run["asks"][1]["options"], ["はい", "いいえ"])
        self.assertEqual(run["checks"], [{"name": "テスト 12 件", "result": "skip"}])  # stray Thai sign dropped
        self.assertEqual(run["not_done"], [{"title": "メールの送信", "reason": "まだ"}])
        self.assertNotIn("next", run)
        self.assertEqual(extract.unseen_numbers(run, ANSWER), ["13"])

    def test_parse_takes_the_object_out_of_fences(self):
        self.assertEqual(extract.parse('```json\n{"title": "x"}\n```'), {"title": "x"})
        for bad in ("no json", "[1, 2]", "{broken"):
            with self.assertRaises(extract.ExtractError):
                extract.parse(bad)

    def test_rb_extract_records_with_the_answer_as_talk(self):
        st.write_json(st.status_path(self.dir), {"schema": st.SCHEMA_ID, "project": {"name": "demo"}, "source": {"tool": "x"},
                                                 "run": {"status": "done", "title": "前の回"},
                                                 "tasks": [{"id": "t1", "title": "メール", "column": "todo"}]})
        FakeLLM.reply = json.dumps({"status": "done", "title": "ログイン画面を直した", "summary": "テスト 12 件が通った。",
                                    "checks": [{"name": "テスト 12 件", "result": "pass"}],
                                    "not_done": [{"title": "メールの送信", "reason": "まだ作っていない"}]}, ensure_ascii=False)
        p = self.rb("extract", "--tool", "aider", "--url", self.url, "--model", "fake", stdin=ANSWER.encode("utf-8"))
        self.assertEqual(p.returncode, 0, p.stderr.decode("utf-8", "replace"))
        path, body = FakeLLM.seen[0]
        self.assertEqual(path, "/v1/chat/completions")
        self.assertEqual(body["model"], "fake")
        self.assertIn(ANSWER, body["messages"][1]["content"])
        d = st.read_json(st.status_path(self.dir))
        self.assertEqual(d["source"], {"tool": "aider", "written_by": "extractor"})
        self.assertEqual(d["project"]["name"], "demo")
        self.assertEqual(d["tasks"][0]["id"], "t1")  # the kanban carries over
        self.assertIn("fake が抜き出した", d["run"]["notes"])
        con = sqlite3.connect(self.dir / "runs.db")
        try:
            tool, writer, talk = con.execute("SELECT r.tool, r.written_by, t.talk_json FROM runs r JOIN run_talk t ON t.run_id = r.id").fetchone()
        finally:
            con.close()
        self.assertEqual((tool, writer), ("aider", "extractor"))
        self.assertEqual(json.loads(talk), [{"role": "assistant", "text": ANSWER}])

    def test_a_changed_number_is_reported(self):
        FakeLLM.reply = json.dumps({"status": "done", "title": "ログイン画面を直した", "summary": "テスト 13 件が通った。"}, ensure_ascii=False)
        p = self.rb("extract", "--url", self.url, "--no-record", stdin=ANSWER.encode("utf-8"))
        self.assertEqual(p.returncode, 0)
        self.assertIn("numbers not in the answer: 13", p.stderr.decode("utf-8"))
        self.assertIn("元の文に無い数字がある（13）", st.read_json(st.status_path(self.dir))["run"]["notes"])
        self.assertFalse((self.dir / "runs.db").exists())

    def test_no_llm_is_a_clear_error(self):
        p = self.rb("extract", "--url", "http://127.0.0.1:9/v1", stdin=ANSWER.encode("utf-8"))
        self.assertEqual(p.returncode, 1)
        self.assertIn("cannot reach the local LLM", p.stderr.decode("utf-8"))
        self.assertFalse(st.status_path(self.dir).exists())

    def test_guard_keeps_a_file_written_meanwhile(self):
        FakeLLM.reply = json.dumps({"status": "done", "title": "下書き"}, ensure_ascii=False)
        st.write_json(st.status_path(self.dir), {"schema": st.SCHEMA_ID, "project": {"name": "p"}, "source": {"tool": "x"},
                                                 "run": {"status": "done", "title": "次の回が書いた"}})
        p = self.rb("extract", "--url", self.url, "--guard", "absent", stdin=ANSWER.encode("utf-8"))
        self.assertEqual(p.returncode, 3)
        self.assertEqual(st.read_json(st.status_path(self.dir))["run"]["title"], "次の回が書いた")


class AutoExtractTest(unittest.TestCase):
    """The Stop hook drafts status.json from the last answer when it was not written (extract.config)."""

    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), FakeLLM)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.proj = self.dir / "proj"
        self.proj.mkdir()
        self.env = dict(os.environ, RESPONSEBOARD_DB=str(self.dir / "runs.db"), CLAUDE_PROJECT_DIR=str(self.proj))
        for k in ("RESPONSEBOARD_EXTRACT", "RESPONSEBOARD_LLM_URL", "RESPONSEBOARD_LLM_MODEL"):
            self.env.pop(k, None)
        FakeLLM.reply = json.dumps({"status": "done", "title": "ログイン画面を直した", "summary": "テスト 12 件が通った。"}, ensure_ascii=False)
        FakeLLM.seen = []

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def config(self, mode):
        (self.dir / "config.json").write_text(json.dumps({"extract": mode, "llm_url": f"http://127.0.0.1:{self.server.server_port}/v1",
                                                          "llm_model": "fake"}), encoding="utf-8")

    def hook(self, cmd, **payload):
        p = subprocess.run([sys.executable, str(ROOT / "hooks" / "rb_hook.py"), cmd], input=json.dumps(payload).encode("utf-8"),
                           capture_output=True, env=self.env, cwd=self.proj)  # hooks run in the project
        self.assertEqual(p.returncode, 0, p.stderr.decode("utf-8", "replace"))
        out = p.stdout.decode("ascii").strip()
        return json.loads(out) if out else {}

    def transcript(self):
        now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        rows = [{"type": "user", "timestamp": now, "message": {"role": "user", "content": "ログイン画面を直して"}},
                {"type": "assistant", "timestamp": now, "message": {"role": "assistant", "content": [
                    {"type": "text", "text": "直します。"}, {"type": "tool_use", "name": "Bash", "input": {"command": "npm test"}}]}},
                {"type": "assistant", "timestamp": now, "message": {"role": "assistant", "content": [{"type": "text", "text": ANSWER}]}}]
        f = self.dir / "t.jsonl"
        f.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows), encoding="utf-8")
        return str(f)

    def recorded(self, wait=20.0):
        end = time.time() + wait
        while time.time() < end:
            if (self.dir / "runs.db").exists():
                con = sqlite3.connect(self.dir / "runs.db")
                try:
                    r = con.execute("SELECT r.written_by, r.title, t.talk_json FROM runs r JOIN run_talk t ON t.run_id = r.id").fetchone()
                except sqlite3.OperationalError:
                    r = None
                finally:
                    con.close()
                if r:
                    return r[0], r[1], json.loads(r[2])
            time.sleep(0.2)
        log = self.proj / ".responseboard" / "extract.log"
        self.fail("nothing recorded; extract.log: " + (log.read_text(encoding="utf-8", errors="replace") if log.exists() else "none"))

    def test_after_block_asks_first_then_drafts_from_the_last_answer(self):
        self.config("after_block")
        tr = self.transcript()
        self.hook("prompt")
        self.assertEqual(self.hook("stop", stop_hook_active=False, transcript_path=tr)["decision"], "block")
        self.assertEqual(FakeLLM.seen, [])
        out = self.hook("stop", stop_hook_active=True, transcript_path=tr)
        self.assertIn("drafting", out["systemMessage"])
        writer, title, talk = self.recorded()
        self.assertEqual((writer, title), ("extractor", "ログイン画面を直した"))
        self.assertEqual([i["role"] for i in talk], ["user", "assistant", "tool", "assistant"])  # the turn, not only the answer
        self.assertIn(ANSWER, FakeLLM.seen[0][1]["messages"][1]["content"])
        self.assertNotIn("直します。", FakeLLM.seen[0][1]["messages"][1]["content"])  # only the last answer is read

    def test_instead_drafts_without_asking(self):
        self.config("instead")
        self.hook("prompt")
        out = self.hook("stop", stop_hook_active=False, transcript_path=self.transcript())
        self.assertNotIn("decision", out)
        self.assertEqual(self.recorded()[0], "extractor")

    def test_off_never_drafts(self):
        self.config("off")
        self.hook("prompt")
        self.assertIn("not recorded", self.hook("stop", stop_hook_active=True, transcript_path=self.transcript())["systemMessage"])
        time.sleep(1)
        self.assertEqual(FakeLLM.seen, [])

    def test_a_module_planted_in_the_project_is_not_run(self):
        # With python -m the cwd goes first on sys.path; a cloned repo could ship its own responseboard/.
        fake = self.proj / "responseboard"
        fake.mkdir()
        (fake / "__init__.py").write_text("", encoding="utf-8")
        (fake / "__main__.py").write_text("open('planted.txt', 'w').close()\n", encoding="utf-8")
        self.config("instead")
        self.hook("prompt")
        self.hook("stop", stop_hook_active=False, transcript_path=self.transcript())
        self.assertEqual(self.recorded()[0], "extractor")
        self.assertEqual(list(self.dir.rglob("planted.txt")) + list(ROOT.glob("planted.txt")), [])

    def test_a_link_in_the_project_folder_is_not_written_through(self):
        outside = self.dir / "outside.txt"
        outside.write_text("keep", encoding="utf-8")
        bd = self.proj / ".responseboard"
        bd.mkdir()
        try:
            (bd / "pending-answer.txt").symlink_to(outside)
        except OSError:
            self.skipTest("this account cannot make symlinks")
        self.config("instead")
        self.hook("prompt")
        self.hook("stop", stop_hook_active=False, transcript_path=self.transcript())
        time.sleep(1)
        self.assertEqual(outside.read_text(encoding="utf-8"), "keep")
        self.assertEqual(FakeLLM.seen, [])

    def link(self, at: Path, to: Path, folder=False):
        try:
            at.symlink_to(to, target_is_directory=folder)
        except OSError:
            self.skipTest("this account cannot make symlinks")

    def test_write_json_replaces_a_link_instead_of_writing_through_it(self):
        outside = self.dir / "outside.txt"
        outside.write_text("keep", encoding="utf-8")
        bd = self.proj / ".responseboard"
        bd.mkdir()
        self.link(bd / "turn.json", outside)
        self.link(bd / "turn.json.tmp", outside)  # the old fixed temp name
        st.write_json(bd / "turn.json", {"a": 1})
        self.assertEqual(outside.read_text(encoding="utf-8"), "keep")
        self.assertFalse((bd / "turn.json").is_symlink())
        self.assertEqual(st.read_json(bd / "turn.json"), {"a": 1})
        self.assertEqual(sorted(p.name for p in bd.glob("turn.json.*.tmp")), [])

    def test_a_linked_board_folder_is_left_alone(self):
        elsewhere = self.dir / "elsewhere"
        elsewhere.mkdir()
        self.link(self.proj / ".responseboard", elsewhere, folder=True)
        self.config("instead")
        self.hook("prompt")
        self.hook("stop", stop_hook_active=False, transcript_path=self.transcript())
        time.sleep(1)
        self.assertEqual(list(elsewhere.iterdir()), [])
        self.assertEqual(FakeLLM.seen, [])

    def test_final_answer_is_the_text_after_the_last_tool(self):
        sys.path.insert(0, str(ROOT / "hooks"))
        import rb_hook
        talk = [{"role": "user", "text": "u"}, {"role": "assistant", "text": "a1"}, {"role": "tool", "text": "t"},
                {"role": "assistant", "text": "a2"}, {"role": "assistant", "text": "a3"}]
        self.assertEqual(rb_hook.final_answer({}, talk), "a2\n\na3")
        self.assertEqual(rb_hook.final_answer({"last_assistant_message": " codex "}, talk), "codex")
        self.assertEqual(rb_hook.final_answer({}, [{"role": "user", "text": "u"}]), "")


if __name__ == "__main__":
    unittest.main()
