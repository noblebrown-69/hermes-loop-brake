"""Unit tests for the pure limiter (no Hermes needed)."""
from __future__ import annotations

import importlib.util
import sys
import unittest
from pathlib import Path

_P = Path(__file__).resolve().parents[1] / "hermes_loop_brake" / "limits.py"
_spec = importlib.util.spec_from_file_location("tcl_limits_under_test", _P)
L = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = L
_spec.loader.exec_module(L)

CFG = L.merged({})


def run(lim, calls, cfg=CFG, turn="t1", marker=L.STOP_MARKER):
    """calls: list of (tool, args, failed). Returns list of (ran, note_or_refusal)."""
    out = []
    for i, (tool, args, failed) in enumerate(calls):
        cid = f"c{i}"
        refusal = lim.before(turn, cid, tool, args, cfg)
        if refusal:
            out.append((False, refusal))
            continue
        out.append((True, lim.after(turn, cid, tool, args, failed, marker)))
    return out


class Normalize(unittest.TestCase):
    def test_identical_after_normalization(self):
        a = {"query": "  hermes   loop guard ", "limit": 5, "timestamp": "2026-12-07T10:00:00Z",
             "request_id": "r-1", "page_token": "abc"}
        b = {"limit": 5, "query": "hermes loop guard", "requestId": "r-2", "pageToken": "zzz", "ts": 1796665000}
        self.assertEqual(L.signature("web_search", a), L.signature("web_search", b))

    def test_iso_timestamp_inside_string_blanked(self):
        self.assertEqual(L.signature("x", {"q": "news at 2026-12-07T10:00:01"}),
                         L.signature("x", {"q": "news at 2026-12-07 11:30"}))

    def test_real_differences_kept(self):
        self.assertNotEqual(L.signature("web_search", {"query": "a"}), L.signature("web_search", {"query": "b"}))
        self.assertNotEqual(L.signature("read_file", {"path": "x"}), L.signature("search_files", {"path": "x"}))
        self.assertNotEqual(L.signature("read_file", {"path": "x", "offset": 1}),
                            L.signature("read_file", {"path": "x", "offset": 200}))

    def test_json_string_args(self):
        self.assertEqual(L.signature("t", '{"b": 1, "a": "x "}'), L.signature("t", {"a": "x", "b": 1}))


class RepeatStop(unittest.TestCase):
    def test_142_call_loop_stops_at_5(self):
        lim = L.Limiter()
        res = run(lim, [("web_search", {"query": "same thing", "request_id": f"r{i}"}, False) for i in range(142)])
        ran = [r for r in res if r[0]]
        self.assertEqual(len(ran), 5)
        self.assertIn("identical call 4", res[3][1])
        self.assertIn(L.STOP_MARKER, res[4][1])
        self.assertIn("called 5 times in a row", res[4][1])
        self.assertIn("what you tried (web_search x5)", res[4][1])
        self.assertTrue(all(not r[0] and "Not run" in r[1] for r in res[5:]))

    def test_different_failed_call_does_not_reset(self):
        lim = L.Limiter()
        A = ("read_file", {"path": "/a"}, False)
        res = run(lim, [A, A, A, ("terminal", {"command": "false"}, True), A, A])
        self.assertIn(L.STOP_MARKER, res[5][1])

    def test_different_successful_call_resets(self):
        lim = L.Limiter()
        A = ("read_file", {"path": "/a"}, False)
        res = run(lim, [A, A, A, ("terminal", {"command": "true"}, False), A, A, A])
        self.assertTrue(all(r[0] for r in res))
        self.assertFalse(any(r[1] and L.STOP_MARKER in r[1] for r in res))

    def test_identical_failures_count(self):
        lim = L.Limiter()
        res = run(lim, [("terminal", {"command": "curl x"}, True)] * 6)
        self.assertIn(L.STOP_MARKER, res[4][1])
        self.assertFalse(res[5][0])

    def test_pollers_exempt_and_configurable(self):
        lim = L.Limiter()
        res = run(lim, [("process_manage", {"action": "wait", "id": "p1"}, False)] * 12)
        self.assertTrue(all(r[0] for r in res))
        cfg = L.merged({"repeat_exempt": ["my_tool"]})
        res = run(L.Limiter(), [("my_tool", {}, False)] * 8, cfg=cfg)
        self.assertTrue(all(r[0] for r in res))

    def test_turns_are_isolated(self):
        lim = L.Limiter()
        A = ("web_search", {"query": "q"}, False)
        run(lim, [A] * 4, turn="t1")
        res = run(lim, [A] * 4, turn="t2")
        self.assertTrue(all(r[0] for r in res))


class Budget(unittest.TestCase):
    def test_fleet_default(self):
        self.assertEqual(CFG["max_calls_per_turn"], 400)
        self.assertEqual(CFG["repeat_limit"], 5)

    def test_demo_profile_two_call_budget(self):
        cfg = L.merged({"max_calls_per_turn": 2})
        res = run(L.Limiter(), [("web_search", {"query": f"q{i}"}, False) for i in range(5)], cfg=cfg)
        self.assertTrue(res[0][0] and res[1][0])
        self.assertIn(L.STOP_MARKER, res[1][1])
        self.assertIn("budget (2 calls)", res[1][1])
        self.assertTrue(all(not r[0] for r in res[2:]))

    def test_budget_counts_distinct_calls(self):
        cfg = L.merged({"max_calls_per_turn": 50})
        res = run(L.Limiter(), [("read_file", {"path": f"/f{i}"}, False) for i in range(60)], cfg=cfg)
        self.assertEqual(sum(r[0] for r in res), 50)
        self.assertIn(L.STOP_MARKER, res[49][1])

    def test_zero_disables(self):
        cfg = L.merged({"max_calls_per_turn": 0, "repeat_limit": 0})
        res = run(L.Limiter(), [("web_search", {"query": "q"}, False)] * 30, cfg=cfg)
        self.assertTrue(all(r[0] for r in res))

    def test_bad_settings_fall_back(self):
        self.assertEqual(L.merged({"max_calls_per_turn": "lots", "repeat_limit": None}), CFG)

    def test_new_settings_validated(self):
        m = L.merged({"use_core_halt": "yes", "log_retention_days": -3, "repeat_exempt": "x"})
        self.assertIs(m["use_core_halt"], True)          # non-bool ignored
        self.assertEqual(m["log_retention_days"], 0)     # negative clamps to 0 (= keep)
        self.assertEqual(m["repeat_exempt"], [])
        self.assertIs(L.merged({"use_core_halt": False})["use_core_halt"], False)

    def test_defaults_are_not_shared(self):
        L.merged({})["repeat_exempt"].append("x")
        self.assertEqual(L.merged({})["repeat_exempt"], [])


class NoMarkerMode(unittest.TestCase):
    """Stock Hermes: no terminal-stop marker. The plugin still stops the bot by refusing calls."""

    def test_stop_note_is_plain_and_complete(self):
        res = run(L.Limiter(), [("web_search", {"query": "same"}, False)] * 8, marker=None)
        self.assertEqual([r[0] for r in res], [True] * 5 + [False] * 3)
        note = res[4][1]
        self.assertNotIn("terminal-stop", note)
        self.assertIn("STOP: web_search was called 5 times in a row", note)
        self.assertIn("what you tried (web_search x5)", note)
        self.assertIn("short report", note)
        for refusal in (r[1] for r in res[5:]):
            self.assertIn("Not run", refusal)
            self.assertIn("Do not call any tool", refusal)
            self.assertIn("short report", refusal)

    def test_trip_kind_and_refusal_count(self):
        lim = L.Limiter()
        run(lim, [("web_search", {"query": "same"}, False)] * 8, marker=None)
        self.assertEqual(lim.kind("t1"), "repeat")
        self.assertEqual(lim.refused("t1"), 3)
        cfg = L.merged({"max_calls_per_turn": 2})
        lim = L.Limiter()
        run(lim, [("read_file", {"path": f"/f{i}"}, False) for i in range(4)], cfg=cfg, marker=None)
        self.assertEqual((lim.kind("t1"), lim.refused("t1")), ("budget", 2))
        self.assertIsNone(lim.kind("never-seen"))



def _code(src: str) -> dict:
    return {"code": src}


def _batch_loop(n: int, start_batch: int, start_var: int, comment: str) -> list[dict]:
    """n execute_code bodies that do the same three searches, differing only by counters."""
    out = []
    for i in range(n):
        b = start_batch + i
        v = start_var + 3 * i
        out.append(_code(
            "from hermes_tools import web_search, web_extract\n\n"
            f"# Batch {b}: {comment}\n"
            f'r{v} = web_search("Chicago budget deficit 2026 $880M credit downgrade")\n'
            f'print("=== CHICAGO BUDGET ===")\n'
            f'for item in r{v}.get("data",{{}}).get("web",[])[:3]:\n'
            f'    print(item.get("title", "?"))\n\n'
            f'r{v + 1} = web_search("Cuba blackout 2025 2026 grid collapse")\n'
            f'print("=== CUBA BLACKOUTS ===")\n'
            f'for item in r{v + 1}.get("data",{{}}).get("web",[])[:3]:\n'
            f'    print(item.get("title", "?"))\n\n'
            f'r{v + 2} = web_search("Cuba cigar rule US tourists buy airport")\n'
            f'print("=== CUBAN CIGAR RULE ===")\n'
            f'for item in r{v + 2}.get("data",{{}}).get("web",[])[:3]:\n'
            f'    print(item.get("title", "?"))\n'
        ))
    return out


class CounterNormalization(unittest.TestCase):
    """Batch labels and generated counter variables must not hide a repeat loop."""

    def _replay(self, bodies, turn="loop", cfg=None):
        cfg = cfg or L.merged({"max_calls_per_turn": 48, "repeat_limit": 5})
        lim = L.Limiter()
        res = run(lim, [("execute_code", body, False) for body in bodies], cfg=cfg, turn=turn)
        return lim, res

    def test_batch_n_and_rn_loop_stops_at_repeat_limit(self):
        bodies = _batch_loop(12, start_batch=5, start_var=13,
                             comment="Get the specific numbers from key receipts")
        raw = {body["code"] for body in bodies}
        self.assertEqual(len(raw), len(bodies), "fixture bodies must not be byte-identical")
        sigs = {L.signature("execute_code", body) for body in bodies}
        self.assertEqual(len(sigs), 1)
        lim, res = self._replay(bodies, turn="batch-a")
        ran = [r for r in res if r[0]]
        self.assertEqual(len(ran), 5)
        self.assertEqual(lim.kind("batch-a"), "repeat")
        self.assertTrue(all(not r[0] for r in res[5:]))

    def test_second_batch_loop_shape_stops_at_repeat_limit(self):
        bodies = _batch_loop(8, start_batch=1, start_var=1,
                             comment="Verify the three fresh angles with full URLs")
        sigs = {L.signature("execute_code", body) for body in bodies}
        self.assertEqual(len(sigs), 1)
        lim, res = self._replay(bodies, turn="batch-b")
        self.assertEqual(sum(1 for r in res if r[0]), 5)
        self.assertEqual(lim.kind("batch-b"), "repeat")

    def test_joined_batch_counters_match(self):
        a = _code('batch_1 = web_search("Chicago budget deficit 2026")\nprint(batch_1)\n')
        b = _code('batch_2 = web_search("Chicago budget deficit 2026")\nprint(batch_2)\n')
        self.assertEqual(L.signature("execute_code", a), L.signature("execute_code", b))

    def test_hash_comment_counters_match(self):
        base = 'r1 = web_search("Chicago budget deficit 2026")\nprint(r1)\n'
        a = _code("#1\n" + base)
        b = _code("#2\n" + base.replace("r1", "r4"))
        self.assertEqual(L.signature("execute_code", a), L.signature("execute_code", b))

    def test_attempt_and_underscore_counters_match(self):
        a = _code('attempt 1\nresult_1 = web_search("same query")\n')
        b = _code('attempt 2\nresult_2 = web_search("same query")\n')
        self.assertEqual(L.signature("execute_code", a), L.signature("execute_code", b))

    def test_distinct_calls_stay_distinct(self):
        pairs = [
            ("different web_search queries",
             ("web_search", {"query": "Chicago budget deficit 2026 $880M"}),
             ("web_search", {"query": "Cuba blackout 2025 2026 grid collapse"})),
            ("different execute_code queries",
             ("execute_code", _code('r1 = web_search("Chicago budget deficit 2026")\n')),
             ("execute_code", _code('r2 = web_search("Cuba blackout 2025 2026")\n'))),
            ("read_file offsets",
             ("read_file", {"path": "/tmp/notes.md", "offset": 1, "limit": 200}),
             ("read_file", {"path": "/tmp/notes.md", "offset": 200, "limit": 200})),
            ("report1.md vs report2.md",
             ("read_file", {"path": "/tmp/report1.md", "offset": 1}),
             ("read_file", {"path": "/tmp/report2.md", "offset": 1})),
            ("/f1 vs /f2",
             ("read_file", {"path": "/f1"}),
             ("read_file", {"path": "/f2"})),
            ("execute_code opening different files",
             ("execute_code", _code('print(open("/tmp/report1.md").read())\n')),
             ("execute_code", _code('print(open("/tmp/report2.md").read())\n'))),
            ("queries that differ by a year",
             ("web_search", {"query": "chicago budget 2025"}),
             ("web_search", {"query": "chicago budget 2026"})),
            ("quoted issue numbers",
             ("web_search", {"query": "issue #1 filing"}),
             ("web_search", {"query": "issue #2 filing"})),
        ]
        for name, left, right in pairs:
            with self.subTest(name):
                self.assertNotEqual(L.signature(*left), L.signature(*right))

    def test_paging_offsets_are_not_a_repeat_stop(self):
        pages = [("read_file", {"path": "/tmp/notes.md", "offset": off, "limit": 100}, False)
                 for off in (1, 101, 201, 301, 401, 501, 601, 701)]
        lim = L.Limiter()
        res = run(lim, pages, turn="pages")
        self.assertTrue(all(r[0] for r in res))
        self.assertIsNone(lim.kind("pages"))

    def test_distinct_searches_are_not_a_repeat_stop(self):
        searches = [("web_search", {"query": q}, False) for q in (
            "Chicago budget deficit 2026",
            "Cuba blackout 2025 2026",
            "Cuba cigar rule US tourists",
            "credit downgrade budget",
            "blackout frequency hours",
            "cigar rule airport",
        )]
        lim = L.Limiter()
        res = run(lim, searches, turn="search")
        self.assertTrue(all(r[0] for r in res))
        self.assertIsNone(lim.kind("search"))

    def test_distinct_execute_code_bodies_are_not_a_repeat_stop(self):
        codes = [
            ("execute_code", _code('r1 = web_search("Chicago budget deficit 2026")\n'), False),
            ("execute_code", _code('r2 = web_search("Cuba blackout 2025 2026")\n'), False),
            ("execute_code", _code('r3 = web_search("Cuba cigar rule US tourists")\n'), False),
            ("execute_code", _code('print(open("/tmp/a.md").read())\n'), False),
            ("execute_code", _code('print(open("/tmp/b.md").read())\n'), False),
            ("execute_code", _code('r4 = web_extract(["https://example.com/one"])\n'), False),
        ]
        lim = L.Limiter()
        res = run(lim, codes, turn="codes")
        self.assertTrue(all(r[0] for r in res))
        self.assertIsNone(lim.kind("codes"))

if __name__ == "__main__":
    unittest.main()
