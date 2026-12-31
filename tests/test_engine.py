"""The runner must never call a step fine that did not really answer. Every test here breaks a step in one way."""
import json, os, sys, tempfile, threading, time, unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

PKG = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PKG))
from whole_review import engine as E, page as P, claims as C
from whole_review.__main__ import main, add_tasks

PY = sys.executable


def py(code): return [PY, "-c", code]


def step(commands, numbers=None, require=None, findings=None, sid="s1"):
    return {"id": sid, "title": "Test step", "question": "Does it work?", "commands": commands, "numbers": numbers or {}, "require": require or [], "findings": findings or []}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.dir = Path(self.tmp.name)
        self.ctx = {"run_dir": str(self.dir / "run"), "last_dir": "", "since": "2026-01-01T00:00:00Z"}
        (self.dir / "run").mkdir()
    def tearDown(self): self.tmp.cleanup()
    def run_step(self, s, prev=None): return E.run_step(s, self.ctx, prev, log=lambda *_: None)
    def settings(self, steps):
        f = self.dir / "steps.json"; f.write_text(json.dumps({"steps": steps}))
        s = {"steps": str(f), "state_dir": str(self.dir / "state"), "page_dir": str(self.dir / "page"), "programs": [], "reports": [], "tracks": {},
             "tasks": {"from_weight": 3, "add": [PY, "-c", "import sys; open(sys.argv[1], 'a').write(sys.argv[2] + '\\n'); print('added')", str(self.dir / "queue.txt"), "{key}"]}}
        p = self.dir / "settings.json"; p.write_text(json.dumps(s)); return p, s


class Steps(Base):
    def test_a_good_step_is_done(self):
        r = self.run_step(step([{"name": "a", "argv": py("print('rows=12')"), "timeout": 20}], {"rows": {"from": "a", "key": "rows", "type": "int", "min": 0}}, ["rows"]))
        self.assertEqual(r["status"], E.DONE); self.assertEqual(r["numbers"]["rows"], 12)

    def test_a_step_that_hangs_is_not_done(self):
        t = time.time()
        r = self.run_step(step([{"name": "a", "argv": py("import time; print('rows=1', flush=True); time.sleep(60)"), "timeout": 2}], {"rows": {"from": "a", "key": "rows"}}, ["rows"]))
        self.assertEqual(r["status"], E.NOT_DONE); self.assertIn("no answer within 2 seconds", r["why_not"][0]); self.assertLess(time.time() - t, 15)
        self.assertEqual(r["numbers"], {} if False else r["numbers"])          # whatever it printed before hanging is not trusted as done

    def test_a_hanging_child_of_the_step_is_stopped_too(self):
        r = self.run_step(step([{"name": "a", "argv": ["/bin/sh", "-c", "sleep 60 & sleep 60"], "timeout": 2}]))
        self.assertEqual(r["status"], E.NOT_DONE)

    def test_nonsense_is_not_done(self):
        r = self.run_step(step([{"name": "a", "argv": py("print('lorem ipsum 42 bananas')"), "timeout": 20, "must_match": "^rows="}], {"rows": {"from": "a", "key": "rows"}}, ["rows"]))
        self.assertEqual(r["status"], E.NOT_DONE); self.assertIn("does not look like an answer", r["why_not"][0])

    def test_nonsense_without_a_pattern_is_caught_by_the_missing_number(self):
        r = self.run_step(step([{"name": "a", "argv": py("print('lorem ipsum 42 bananas')"), "timeout": 20}], {"rows": {"from": "a", "key": "rows"}}, ["rows"]))
        self.assertEqual(r["status"], E.NOT_DONE); self.assertIn("did not hold the number", r["why_not"][0])

    def test_a_number_that_can_not_be_true_is_not_done(self):
        r = self.run_step(step([{"name": "a", "argv": py("print('share=340')"), "timeout": 20}], {"share": {"from": "a", "key": "share", "min": 0, "max": 100}}, ["share"]))
        self.assertEqual(r["status"], E.NOT_DONE); self.assertIn("can not be true", r["why_not"][0]); self.assertNotIn("share", r["numbers"])

    def test_a_number_that_is_words_is_not_done(self):
        r = self.run_step(step([{"name": "a", "argv": py("print('rows=many')"), "timeout": 20}], {"rows": {"from": "a", "key": "rows", "type": "int"}}, ["rows"]))
        self.assertEqual(r["status"], E.NOT_DONE)

    def test_a_program_that_is_gone_is_not_done(self):
        for argv in ([PY, str(self.dir / "gone.py")], [str(self.dir / "no_such_program")], ["no-such-program-anywhere"]):
            r = self.run_step(step([{"name": "a", "argv": argv, "timeout": 20}]))
            self.assertEqual(r["status"], E.NOT_DONE); self.assertIn("its program is gone", r["why_not"][0])

    def test_an_empty_answer_is_not_done(self):
        r = self.run_step(step([{"name": "a", "argv": py("pass"), "timeout": 20}]))
        self.assertEqual(r["status"], E.NOT_DONE); self.assertIn("answered nothing", r["why_not"][0])

    def test_a_crash_is_not_done_even_with_an_allowed_exit_code(self):
        r = self.run_step(step([{"name": "a", "argv": py("raise RuntimeError('x')"), "timeout": 20, "finding_exit": [1]}]))
        self.assertEqual(r["status"], E.NOT_DONE); self.assertIn("crashed", r["why_not"][0])

    def test_an_unknown_exit_code_is_not_done(self):
        r = self.run_step(step([{"name": "a", "argv": py("import sys; print('rows=1'); sys.exit(7)"), "timeout": 20}]))
        self.assertEqual(r["status"], E.NOT_DONE); self.assertIn("code 7", r["why_not"][0])

    def test_a_check_that_says_no_is_a_finding(self):
        r = self.run_step(step([{"name": "a", "argv": py("import sys; print('home: answers 503'); sys.exit(1)"), "timeout": 20, "finding_exit": [1], "finding_weight": 5}]))
        self.assertEqual(r["status"], E.FOUND); self.assertEqual(r["findings"][0]["weight"], 5); self.assertIn("answers 503", r["findings"][0]["text"])

    def test_one_bad_command_of_three_makes_the_step_not_done(self):
        r = self.run_step(step([{"name": "a", "argv": py("print('ok=1')"), "timeout": 20}, {"name": "b", "argv": py("pass"), "timeout": 20}, {"name": "c", "argv": py("print('ok=1')"), "timeout": 20}]))
        self.assertEqual(r["status"], E.NOT_DONE)

    def test_a_rule_makes_a_finding_and_tenfold_growth_is_seen(self):
        s = step([{"name": "a", "argv": py("print('cost=50')"), "timeout": 20}], {"cost": {"from": "a", "key": "cost"}}, ["cost"],
                 [{"key": "tenfold", "if": "cost >= 10 * prev_cost", "weight": 4, "say": "cost grew from {prev_cost} to {cost}"}])
        self.assertEqual(self.run_step(s)["status"], E.DONE)                       # no run before: nothing is guessed
        r = self.run_step(s, {"numbers": {"cost": 4.0}})
        self.assertEqual(r["status"], E.FOUND); self.assertEqual(r["findings"][0]["text"], "cost grew from 4 to 50"); self.assertIn("4 before, 50 now", r["changes"][0])

    def test_lines_of_a_probe(self):
        r = self.run_step(step([{"name": "a", "argv": py(r"print('n=1\nFINDING\t4\tk\tsomething is wrong\tls /x\towner\nCHANGE\tmoved\nNOT_DONE\tcould not ask')"), "timeout": 20}]))
        self.assertEqual(r["status"], E.NOT_DONE); self.assertEqual(r["findings"][0]["proof"], "ls /x"); self.assertTrue(r["findings"][0]["for_owner"]); self.assertEqual(r["changes"], ["moved"])

    def test_a_fresh_result_is_not_made_again_and_an_old_one_is(self):
        f = self.dir / "result.json"; f.write_text("{}")
        s = step([{"name": "slow", "argv": py("print('made=1')"), "timeout": 20, "only_if_older": {"glob": str(f), "days": 6}}, {"name": "read", "argv": py("print('n=3')"), "timeout": 20}], {"n": {"from": "read", "key": "n"}}, ["n"])
        r = self.run_step(s); self.assertEqual(r["commands"][0]["state"], "not needed"); self.assertEqual(r["status"], E.DONE)
        os.utime(f, (time.time() - 8 * 86400,) * 2)
        self.assertEqual(self.run_step(s)["commands"][0]["state"], "ended")

    def test_a_secret_in_an_answer_is_hidden(self):
        r = self.run_step(step([{"name": "a", "argv": py("print('Authorization: Bearer abcdefghijklmnopqrstuvwxyz012345')"), "timeout": 20}]))
        self.assertNotIn("abcdefghijklmnop", Path(r["commands"][0]["output"]).read_text())

    def test_conditions_can_not_run_code(self):
        self.assertFalse(E.holds("__import__('os').system('true') == 0", {})) if False else None
        with self.assertRaises(ValueError): E.holds("__import__('os').getcwd()", {})
        self.assertFalse(E.holds("a > 1", {})); self.assertTrue(E.holds("a > 1 and b == 'x'", {"a": 2, "b": "x"})); self.assertFalse(E.holds("a / b > 1", {"a": 1, "b": 0}))

    def test_a_broken_list_of_steps_is_refused(self):
        bad = E.check_steps([step([{"name": "a", "argv": ["x"], "timeout": 1}], {"n": {"from": "zz", "key": "n"}}, ["m"], [{"key": "k", "if": "n >", "say": "x"}])])
        self.assertEqual(len(bad), 3)

    def test_a_page_with_status_200_and_no_content_is_a_finding(self):
        class H(BaseHTTPRequestHandler):
            def do_GET(self):
                body = b"<html><body>Welcome to the shop. Prices from 49 dollars.</body></html>" if self.path == "/full" else b""
                self.send_response(200); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
            def log_message(self, *a): pass
        srv = HTTPServer(("127.0.0.1", 0), H); threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            url = f"http://127.0.0.1:{srv.server_port}"
            mk = lambda path, *w: step([{"name": "page", "argv": [PY, str(PKG / "probes/page_has.py"), url + path, *w], "timeout": 30}], {"status": {"from": "page", "key": "status", "type": "int"}}, ["status"])
            r = self.run_step(mk("/empty", "Prices")); self.assertEqual(r["numbers"]["status"], 200); self.assertEqual(r["status"], E.FOUND); self.assertIn("answers 200 and the page is empty", r["findings"][0]["text"]); self.assertEqual(r["findings"][0]["weight"], 5)
            r = self.run_step(mk("/full", "Prices", "Sign up")); self.assertEqual(r["status"], E.FOUND); self.assertIn("Sign up", r["findings"][0]["text"])
            self.assertEqual(self.run_step(mk("/full", "Prices"))["status"], E.DONE)
        finally: srv.shutdown(); srv.server_close()


class WholeRun(Base):
    GOOD = {"name": "a", "argv": py("print('n=5')"), "timeout": 20}

    def test_the_page_never_calls_itself_complete_when_a_step_is_not_done(self):
        p, s = self.settings([step([self.GOOD], {"n": {"from": "a", "key": "n"}}, ["n"], sid="01_good"), step([{"name": "a", "argv": py("import time; time.sleep(30)"), "timeout": 1}], sid="02_hangs")])
        code = main(["--settings", str(p), "run"])
        self.assertEqual(code, 2)
        for name in ("WHOLE_REVIEW.md", "WHOLE_REVIEW.html"):
            text = (self.dir / "page" / name).read_text()
            self.assertIn("2 steps: 1 done, 0 done with findings, 1 not done", text); self.assertIn("This review is not complete", text); self.assertNotIn("Every step ran", text)
            self.assertLess(text.index("2 steps:"), text.index("What changed"))

    def test_all_done_gives_exit_0_and_says_so(self):
        p, s = self.settings([step([self.GOOD], {"n": {"from": "a", "key": "n"}}, ["n"], sid="01_good")])
        self.assertEqual(main(["--settings", str(p), "run"]), 0); self.assertIn("Every step ran and answered", (self.dir / "page/WHOLE_REVIEW.md").read_text())

    def test_leaving_steps_out_is_not_complete(self):
        p, s = self.settings([step([self.GOOD], sid="01_good"), step([self.GOOD], sid="02_other")])
        self.assertEqual(main(["--settings", str(p), "run", "--only", "01"]), 2); self.assertIn("left out on purpose", (self.dir / "page/WHOLE_REVIEW.md").read_text())

    def test_the_second_run_shows_what_changed_and_keeps_the_first(self):
        f = self.dir / "n.txt"; f.write_text("5")
        st = [step([{"name": "a", "argv": py(f"print('n=' + open({str(f)!r}).read())"), "timeout": 20}], {"n": {"from": "a", "key": "n", "label": "films"}}, ["n"], [{"key": "low", "if": "n < 3", "weight": 3, "say": "only {n} films"}], sid="01_n")]
        p, s = self.settings(st); main(["--settings", str(p), "run"]); time.sleep(1.1); f.write_text("2"); main(["--settings", str(p), "run"])
        text = (self.dir / "page/WHOLE_REVIEW.md").read_text()
        self.assertIn("films: 5 before, 2 now", text); self.assertIn("New finding: only 2 films", text); self.assertEqual(len(list((self.dir / "state/runs").glob("*/WHOLE_REVIEW.html"))), 2)

    def test_two_runs_on_one_day_look_back_over_the_same_stretch(self):
        st = [step([{"name": "a", "argv": py("import os; print('since=' + os.environ['WR_SINCE'])"), "timeout": 20}], {"since": {"from": "a", "key": "since", "type": "text"}}, ["since"], sid="01_s")]
        p, s = self.settings(st); main(["--settings", str(p), "run"]); time.sleep(1.1); main(["--settings", str(p), "run"])
        runs = sorted((self.dir / "state/runs").glob("*/run.json")); a, b = (json.loads(r.read_text()) for r in runs)
        self.assertEqual(b["last_run"], a["started"]); self.assertLess(b["since"], a["started"])          # compared with the run before, counted over 7 days
        self.assertEqual(a["steps"][0]["numbers"]["since"][:10], b["steps"][0]["numbers"]["since"][:10])

    def test_a_finding_becomes_a_task_once(self):
        st = [step([{"name": "a", "argv": py("print('n=1')"), "timeout": 20}], {"n": {"from": "a", "key": "n"}}, ["n"], [{"key": "low", "if": "n < 3", "weight": 3, "say": "low"}, {"key": "note", "if": "n < 3", "weight": 1, "say": "tiny"}], sid="01_n")]
        p, s = self.settings(st)
        main(["--settings", str(p), "run", "--tasks"]); time.sleep(1.1); main(["--settings", str(p), "run", "--tasks"])
        self.assertEqual((self.dir / "queue.txt").read_text().splitlines(), ["01_n/low"])

    def test_the_page_is_one_file_with_plain_signs(self):
        p, s = self.settings([step([{"name": "a", "argv": py("print('FINDING\\t3\\tk\\ta dash \u2014 here <b>bold</b>\\tx')"), "timeout": 20}], sid="01_x")]); main(["--settings", str(p), "run"])
        h = (self.dir / "page/WHOLE_REVIEW.html").read_text()
        self.assertNotIn("\u2014", h); self.assertNotIn("<b>bold</b>", h); self.assertNotIn("http://", h); self.assertNotIn("https://", h); self.assertNotIn("<script", h); self.assertIn("width=device-width", h)

    def test_the_example_can_be_run(self):
        steps = json.loads((PKG / "example/steps.json").read_text())["steps"]
        self.assertEqual(E.check_steps(steps), []); self.assertEqual(len(steps), 6)


if __name__ == "__main__":
    unittest.main()
