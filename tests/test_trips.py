"""trips.py: log writing, bounded reading, summaries, per-profile limits (temp folders only)."""
from __future__ import annotations

import datetime
import json
import unittest

from helpers import PLUGIN, TmpRoot, needs_hermes_yaml, sub


def ts(day: datetime.date, hms="10:00:00"):
    return f"{day.isoformat()}T{hms}"


class Roots(TmpRoot):
    def setUp(self):
        super().setUp()
        self.t = sub("trips")

    def test_root_of_default_and_named_profile(self):
        home = self.profile("alpha")
        self.assertEqual(self.t.hermes_root(self.root).resolve(), self.root.resolve())
        self.assertEqual(self.t.hermes_root(home).resolve(), self.root.resolve())
        self.assertEqual(self.t.profile_name(self.root), "default")
        self.assertEqual(self.t.profile_name(home), "alpha")
        # the trip log is the profile's own, never the shared root's
        self.assertEqual(self.t.log_dir(home), home / "logs" / PLUGIN)
        self.assertEqual(self.t.log_dir(self.root), self.root / "logs" / PLUGIN)
        self.assertNotEqual(self.t.log_dir(home), self.t.hermes_root(home) / "logs" / PLUGIN)


class Writing(TmpRoot):
    def setUp(self):
        super().setUp()
        self.t = sub("trips")

    def test_record_lands_under_the_running_profile_home(self):
        home = self.profile("alpha")
        self.t.record(home, "stop", "web_search", "turn-1", "web_search was called 5 times in a row.", "repeat")
        self.assertFalse((self.root / "logs").exists(), "the default root must stay untouched")
        files = list((home / "logs" / PLUGIN).glob("*.jsonl"))
        self.assertEqual(len(files), 1)
        rec = json.loads(files[0].read_text())
        self.assertEqual((rec["profile"], rec["event"], rec["tool"], rec["kind"]),
                         ("alpha", "stop", "web_search", "repeat"))
        self.assertEqual(set(rec), {"ts", "profile", "event", "kind", "tool", "turn", "detail"})

    def test_record_never_raises(self):
        blocker = self.root / "logs"
        blocker.write_text("a file where a folder must go")
        self.t.record(self.root, "stop", "x", "t", "d")  # no exception

    def test_detail_is_one_clipped_line(self):
        self.t.record(self.root, "stop", "t", "turn", "line one\nline two " + "x" * 500)
        rec = json.loads(next((self.root / "logs" / PLUGIN).glob("*.jsonl")).read_text())
        self.assertNotIn("\n", rec["detail"])
        self.assertLessEqual(len(rec["detail"]), 200)

    def test_prune_removes_only_old_day_files(self):
        d = self.root / "logs" / PLUGIN
        d.mkdir(parents=True)
        today = datetime.date(2026, 12, 7)
        for name in ("2026-10-01.jsonl", "2026-12-01.jsonl", "2026-12-07.jsonl", "notes.txt", "2026-99-99.jsonl"):
            (d / name).write_text("{}\n")
        removed = self.t.prune(d, 30, today)
        self.assertEqual(removed, 1)
        self.assertEqual(sorted(p.name for p in d.iterdir()),
                         ["2026-12-01.jsonl", "2026-12-07.jsonl", "2026-99-99.jsonl", "notes.txt"])
        self.assertEqual(self.t.prune(d, 0, today), 0)


class Reading(TmpRoot):
    def setUp(self):
        super().setUp()
        self.t = sub("trips")
        self.today = datetime.date.today()

    def _recs(self):
        t0, y = self.today, self.today - datetime.timedelta(days=1)
        return [
            {"ts": ts(y), "profile": "alpha", "event": "stop", "kind": "repeat", "tool": "web_search", "detail": "web_search was called 5 times in a row with the same arguments."},
            {"ts": ts(t0, "09:00:00"), "profile": "alpha", "event": "stop", "tool": "read_file", "detail": "the per-turn tool budget (3 calls) is used up."},
            {"ts": ts(t0, "09:00:01"), "profile": "alpha", "event": "refused", "tool": "read_file", "detail": "Not run"},
            {"ts": ts(t0, "09:00:02"), "profile": "alpha", "event": "refused", "tool": "read_file", "detail": "Not run"},
            {"ts": ts(t0, "11:00:00"), "profile": "default", "event": "stop", "kind": "budget", "tool": "terminal", "detail": "the per-turn tool budget (400 calls) is used up."},
        ]

    def test_summary_counts_per_profile_and_kind(self):
        self.write_log(self.today.isoformat(), self._recs()[1:])
        self.write_log((self.today - datetime.timedelta(days=1)).isoformat(), self._recs()[:1])
        s = self.t.summarize(self.root, days=7)
        self.assertEqual(s["total_trips"], 3)
        per = {r["profile"]: r for r in s["per_profile"]}
        self.assertEqual((per["alpha"]["trips"], per["alpha"]["repeat"], per["alpha"]["budget"], per["alpha"]["refused"]), (2, 1, 1, 2))
        self.assertEqual((per["default"]["trips"], per["default"]["budget"]), (1, 1))
        self.assertEqual(s["per_profile"][0]["profile"], "alpha")  # most trips first
        self.assertEqual([r["tool"] for r in s["recent"]], ["terminal", "read_file", "web_search"])  # newest first
        self.assertEqual(s["recent"][1]["kind"], "budget")  # inferred from an old-style record without "kind"

    def test_window_excludes_old_days(self):
        self.write_log((self.today - datetime.timedelta(days=10)).isoformat(), self._recs()[:1])
        self.assertEqual(self.t.summarize(self.root, days=7)["total_trips"], 0)
        self.assertEqual(self.t.summarize(self.root, days=30)["total_trips"], 1)

    def test_garbage_lines_are_skipped(self):
        d = self.root / "logs" / PLUGIN
        d.mkdir(parents=True)
        (d / f"{self.today.isoformat()}.jsonl").write_text("not json\n[1,2]\n{}\n" + json.dumps(self._recs()[1]) + "\n")
        self.assertEqual(len(self.t.read_events(self.root)), 1)

    def test_big_log_is_read_from_the_tail_only(self):
        d = self.root / "logs" / PLUGIN
        d.mkdir(parents=True)
        filler = json.dumps({"ts": ts(self.today), "profile": "p", "event": "refused", "tool": "t", "detail": "x" * 150}) + "\n"
        with open(d / f"{self.today.isoformat()}.jsonl", "w") as f:
            f.write(filler * 12000)  # ~2.3 MB, well past the tail window
            f.write(json.dumps(self._recs()[1]) + "\n")
        events = self.t.read_events(self.root, max_events=100000)
        self.assertLess(len(events), 12001)
        self.assertEqual(events[-1]["tool"], "read_file")
        self.assertEqual(self.t.summarize(self.root)["total_trips"], 1)

    def test_no_log_folder_is_empty_not_an_error(self):
        self.assertEqual(self.t.summarize(self.root), {"days": 7, "total_trips": 0, "per_profile": [], "recent": []})


class TwoProfiles(TmpRoot):
    """Logs are per profile: reading one home never returns another profile's trips."""

    def setUp(self):
        super().setUp()
        self.t = sub("trips")
        self.alpha = self.profile("alpha")
        self.t.record(self.root, "stop", "terminal", "t1", "the per-turn tool budget (400 calls) is used up.", "budget")
        self.t.record(self.alpha, "stop", "web_search", "t2", "web_search was called 5 times in a row.", "repeat")

    def test_one_home_returns_only_its_own_trips(self):
        s = self.t.summarize(self.root)
        self.assertEqual([r["profile"] for r in s["per_profile"]], ["default"])
        self.assertEqual([r["tool"] for r in s["recent"]], ["terminal"])
        s = self.t.summarize(self.alpha)
        self.assertEqual([r["profile"] for r in s["per_profile"]], ["alpha"])
        self.assertEqual([e["tool"] for e in self.t.read_events(self.alpha)], ["web_search"])

    def test_several_homes_merge_only_when_asked(self):
        s = self.t.summarize([self.root, self.alpha])
        self.assertEqual(sorted(r["profile"] for r in s["per_profile"]), ["alpha", "default"])
        self.assertEqual(s["total_trips"], 2)

    @needs_hermes_yaml
    def test_limits_for_reads_one_profile_only(self):
        (self.alpha / "config.yaml").write_text("plugins:\n  entries:\n    loop-brake:\n      settings: {max_calls_per_turn: 2}\n")
        row = self.t.limits_for(self.alpha)
        self.assertEqual((row["profile"], row["max_calls_per_turn"]), ("alpha", 2))


class Limits(TmpRoot):
    def setUp(self):
        super().setUp()
        self.t = sub("trips")

    @needs_hermes_yaml
    def test_limits_per_profile_with_overrides(self):
        (self.root / "config.yaml").write_text("plugins:\n  enabled: [loop-brake]\n")
        self.profile("alpha", "plugins:\n  enabled: [loop-brake]\n  entries:\n    loop-brake:\n      settings: {max_calls_per_turn: 2}\n")
        self.profile("beta", "plugins:\n  enabled: []\n")
        self.profile("broken", ": : not yaml [")
        (self.root / "profiles" / "no-config").mkdir()
        rows = {r["profile"]: r for r in self.t.limits_per_profile(self.root)}
        self.assertEqual(set(rows), {"default", "alpha", "beta", "broken"})
        self.assertEqual((rows["default"]["max_calls_per_turn"], rows["default"]["repeat_limit"], rows["default"]["enabled"]), (400, 5, True))
        self.assertEqual((rows["alpha"]["max_calls_per_turn"], rows["alpha"]["override"]), (2, ["max_calls_per_turn"]))
        self.assertIs(rows["beta"]["enabled"], False)
        self.assertEqual(rows["broken"]["max_calls_per_turn"], 400)
        self.assertIsNone(rows["broken"]["enabled"])

    @needs_hermes_yaml
    def test_zero_means_off(self):
        self.profile("w", "plugins:\n  entries:\n    loop-brake:\n      settings: {max_calls_per_turn: 0, repeat_limit: 0}\n")
        row = next(r for r in self.t.limits_per_profile(self.root) if r["profile"] == "w")
        self.assertEqual((row["max_calls_per_turn"], row["repeat_limit"]), (0, 0))


if __name__ == "__main__":
    unittest.main()
