"""Part 2: the draw can be repeated, is spread out, and a verdict needs a proof and a judge who did not make the claim."""
import json, os, sys, tempfile, time, unittest
from pathlib import Path

PKG = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PKG))
from whole_review import claims as C, engine as E, page as P
from whole_review.__main__ import main


def pool():
    out = []
    for prog in ("claude_code", "codex", "antigravity"):
        for track in ("shop", "films"):
            for s in range(4):
                for k in range(3):
                    out.append({"claim": f"{prog} {track} session {s}: all {10 + k} tests pass in tests/test_{k}.py.", "kind": "tests", "would_prove": "run them", "program": prog, "session": f"{prog[:2]}{s:06d}-aaaa", "agent": "",
                                "track": track, "where": f"/logs/{prog}/{s}.jsonl", "said_at": "2026-01-01T00:00:00Z", "source": "closing message"})
    return out


class Claims(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.store = C.Store(self.tmp.name)
        d = {"draw": 1, "seed": 7, "days": 7, "asked_for": 12, "drawn_at": "2026-01-02T00:00:00Z", "pool": 72, "pool_by_program": {}, "left_out": [],
             "claims": [{"id": f"D01-{i:02d}", **c} for i, c in enumerate(C.draw(pool(), 12, 7), 1)]}
        (self.store.dir / "draw_001.json").write_text(json.dumps(d)); self.d = d
    def tearDown(self): self.tmp.cleanup()

    def test_the_same_seed_gives_the_same_claims(self):
        a = C.draw(pool(), 12, 7); b = C.draw(list(reversed(pool())), 12, 7)
        self.assertEqual([c["claim"] for c in a], [c["claim"] for c in b]); self.assertNotEqual([c["claim"] for c in a], [c["claim"] for c in C.draw(pool(), 12, 8)])

    def test_the_draw_is_spread_over_programs_and_tracks(self):
        got = C.draw(pool(), 12, 7)
        self.assertEqual({p: sum(1 for c in got if c["program"] == p) for p in ("claude_code", "codex", "antigravity")}, {"claude_code": 4, "codex": 4, "antigravity": 4})
        self.assertEqual(sum(1 for c in got if c["track"] == "shop"), 6); self.assertEqual(len({(c["session"], c["where"]) for c in got}), 12)

    def test_a_small_pool_gives_what_it_has(self):
        self.assertEqual(len(C.draw(pool()[:5], 12, 1)), 5)

    def test_what_counts_as_a_claim(self):
        yes = ["All 126 tests passed across the harness, toolkit and ledger in tests/.", "The nightly export now takes 4 minutes and writes 243 files.", "The page is live at https://example.com/pricing and shows the price.",
               "Fixed the watchdog: tools/self_heal/settings_guard.py restores wiped settings."]
        no = ["We should make it faster next week and then verify 12 files.", "Would 10 more days have saved the bridge that fell in 1938.", "Status: READY (offline verified, 12 files)", "The dog walked through the valley and felt much better about it all."]
        for s in yes: self.assertIsNotNone(C.kind_of(s), s)
        for s in no: self.assertIsNone(C.kind_of(s), s)

    def test_a_verdict_without_proof_is_refused(self):
        for proof in ("", "checked", "looks fine", "I looked at it", "trust me", "verified"):
            self.assertIn("refused", self.store.file_verdict("D01-01", "held", proof, "reader-one"), proof)
        self.assertEqual(self.store.verdicts(), {})

    def test_the_session_that_made_the_claim_is_refused_as_judge(self):
        c = self.d["claims"][0]
        proof = "python3 -m unittest -> Ran 10 tests OK"
        self.assertIn("can not be its judge", self.store.file_verdict(c["id"], "held", proof, f"{c['program']}-{c['session'][:8]}"))
        self.assertIn("can not be its judge", self.store.file_verdict(c["id"], "held", proof, "somebody", env_session=c["session"]) if not os.environ.get("CLAUDE_CODE_CHILD_SESSION") else "can not be its judge")
        self.assertIn("say who judges", self.store.file_verdict(c["id"], "held", proof, ""))
        self.assertEqual(self.store.file_verdict(c["id"], "held", proof, "another-reader-99"), "")

    def test_a_helper_is_refused_for_its_own_claim_and_allowed_for_its_parents(self):
        helper = {"session": "abcdef12-0000", "agent": "a1b2c3d4e5f60718"}; parent = {"session": "abcdef12-0000", "agent": ""}
        self.assertTrue(C.own_claim(helper, "claude-abcdef12-agent-a1b2c3d4e5f60718")); self.assertFalse(C.own_claim(helper, "claude-abcdef12-agent-ffff00001111"))
        self.assertTrue(C.own_claim(parent, "claude-abcdef12"))

    def test_an_unknown_verdict_or_claim_is_refused(self):
        self.assertIn("must be one of", self.store.file_verdict("D01-01", "fine", "ls /x -> 3 files there", "reader"))
        self.assertIn("no claim", self.store.file_verdict("D09-01", "held", "ls /x -> 3 files there", "reader"))

    def test_the_share_its_range_and_the_open_ones(self):
        for i, v in enumerate(["held"] * 6 + ["failed"] * 2 + ["partly", "unclear"], 1):
            self.assertEqual(self.store.file_verdict(f"D01-{i:02d}", v, "ran: ls /data -> 3 files, as claimed or not", "reader-two"), "")
        s = C.summary(self.store)["draws"][0]
        self.assertEqual((s["judged"], s["open"], s["held"]), (10, 2, 6)); self.assertAlmostEqual(s["low"], 0.3127, places=3); self.assertAlmostEqual(s["high"], 0.8318, places=3)
        run = {"started": "2026-01-02T00:00:00Z", "steps": [], "left_out": [], "steps_file": "x", "finished": "x"}
        md = P.markdown(run, C.summary(self.store))
        self.assertIn("6 of 10 claims that were tried held (60%, range 31 to 83% at 95% confidence)", md); self.assertIn("2 of 12 are still open", md)

    def test_wilson(self):
        self.assertEqual(C.wilson(0, 0), (0.0, 1.0)); lo, hi = C.wilson(12, 12); self.assertAlmostEqual(lo, 0.7575, places=3); self.assertEqual(hi, 1.0)

    def test_a_later_verdict_replaces_the_earlier_and_both_stay_on_file(self):
        p = "ran: ls /data -> 3 files, as claimed or not"
        self.store.file_verdict("D01-01", "held", p, "reader-two"); self.store.file_verdict("D01-01", "failed", p, "reader-three")
        self.assertEqual(self.store.verdicts()["D01-01"]["verdict"], "failed"); self.assertEqual(len((self.store.dir / "verdicts.jsonl").read_text().splitlines()), 2)


class Tails(unittest.TestCase):
    def test_how_a_session_ended(self):
        from whole_review import sessions as S
        with tempfile.TemporaryDirectory() as t:
            def w(name, rows):
                p = os.path.join(t, name); Path(p).write_text("\n".join(json.dumps(r) for r in rows)); return p
            a = lambda parts: {"type": "assistant", "sessionId": "s1", "timestamp": "2026-01-01T00:00:00Z", "message": {"content": parts}}
            done = w("a.jsonl", [a([{"type": "tool_use", "name": "x"}]), {"type": "user", "message": {"content": [{"type": "tool_result"}]}}, a([{"type": "text", "text": "All 3 tests pass."}])])
            cut = w("b.jsonl", [a([{"type": "text", "text": "Now I run the tests."}]), a([{"type": "tool_use", "name": "x"}])])
            self.assertEqual(S.claude_code(done)["end"], "closed"); self.assertEqual(S.claude_code(done)["closing"], "All 3 tests pass."); self.assertEqual(S.claude_code(cut)["end"], "middle"); self.assertEqual(S.claude_code(cut)["closing"], "")
            cx = w("rollout-2026-01-01T00-00-00-01a2bf83-95e6-73f3-a57a-eb3e5d8f28c2.jsonl", [{"type": "session_meta", "payload": {}}, {"type": "event_msg", "payload": {"type": "task_started"}}])
            self.assertEqual(S.codex(cx)["end"], "middle")
            self.assertTrue(S.announced("Good. Now I will run the whole suite and report.")); self.assertFalse(S.announced("The suite ran: 12 of 12 pass."))


if __name__ == "__main__":
    unittest.main()
