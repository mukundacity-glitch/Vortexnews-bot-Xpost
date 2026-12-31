import copy
import json
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

import fpl_calendar as f

SAMPLES = Path(__file__).parent / "fixtures"


class CalendarTests(unittest.TestCase):
    def setUp(self):
        self.b = json.loads((SAMPLES / "bootstrap.json").read_text())
        self.fixtures = json.loads((SAMPLES / "fixtures.json").read_text())
        self.zone = ZoneInfo("America/New_York")
        self.now = f.utc("2030-10-30T12:00:00Z")
        self.c = f.normalize(self.b, self.fixtures, self.zone, self.now)

    def test_dst_and_double_gameweek(self):
        a, b, c = self.c["gameweeks"]
        self.assertEqual(a["fpl_deadline_local"], "2030-11-02T08:00:00-04:00")
        self.assertEqual(b["fpl_deadline_local"], "2030-11-04T07:00:00-05:00")
        self.assertEqual(len(b["matches"]), 2)
        self.assertEqual(b["matches"][1]["home"], "Alpha")
        self.assertEqual(c["matches"], [])
        self.assertEqual(len(f.match_day_windows(2, self.c)), 2)

    def test_windows_are_deadline_not_kickoff(self):
        for gw in (1, 2, 3):
            windows = f.posting_windows(gw, self.c)
            d = f.utc(self.c["gameweeks"][gw-1]["fpl_deadline_utc"])
            for key, offset in f.WINDOWS.items():
                self.assertEqual(f.utc(windows[key]["scheduled_utc"]), d + timedelta(hours=offset))
        self.assertEqual(f.posting_windows(2, self.c)["T-48h"]["scheduled_local"], "2030-11-02T08:00:00-04:00")
        self.assertEqual(f.posting_windows(2, self.c)["T+0–24h"]["window_end_utc"], "2030-11-05T12:00:00Z")

    def test_next_skips_live_unfinished_gw(self):
        self.assertEqual(f.next_deadline(self.c, f.utc("2030-11-02T13:00:00Z"))["gw"], 2)
        self.assertEqual(f.hours_until_deadline(self.c, f.utc("2030-11-02T13:00:00Z")), 47)
        self.assertIsNone(f.next_deadline(self.c, f.utc("2030-11-11T12:00:00Z")))

    def test_metadata_and_expired_window(self):
        d = f.draft_metadata(1, "T-3h", self.c, now=self.now)
        self.assertEqual(d["gw"], 1)
        self.assertEqual(d["window"], "T-3h")
        self.assertEqual(d["fpl_deadline_utc"], "2030-11-02T12:00:00Z")
        with self.assertRaises(f.CalendarError):
            f.draft_metadata(1, "T-3h", self.c, now=f.utc("2030-11-02T10:00:00Z"))
        d = f.draft_metadata(1, "T+0–24h", self.c, now=f.utc("2030-11-02T13:00:00Z"))
        self.assertEqual(d["scheduled_utc"], "2030-11-02T13:00:00Z")

    def test_missing_or_late_deadline_fails(self):
        for bad in (None, "2030-11-02T15:00:00Z"):
            b = copy.deepcopy(self.b)
            b["events"][0]["deadline_time"] = bad
            with self.assertRaises(f.CalendarError): f.normalize(b, self.fixtures, self.zone, self.now)

    def test_overlap_warning_and_nonmonotonic_failure(self):
        fixtures = copy.deepcopy(self.fixtures)
        fixtures[0]["kickoff_time"] = "2030-11-04T15:00:00Z"
        with self.assertLogs("fpl_calendar", level="WARNING"):
            c = f.normalize(self.b, fixtures, self.zone, self.now)
        self.assertTrue(any("overlaps" in w for w in c["warnings"]))
        b = copy.deepcopy(self.b)
        b["events"][1]["deadline_time"] = b["events"][0]["deadline_time"]
        with self.assertRaises(f.CalendarError): f.normalize(b, self.fixtures, self.zone, self.now)

    def test_reschedule_flags_and_atomic_refresh(self):
        b = copy.deepcopy(self.b)
        b["events"][1]["deadline_time"] = "2030-11-04T13:00:00Z"
        new = f.normalize(b, self.fixtures, self.zone, self.now)
        changes = f.calendar_changes(self.c, new)
        self.assertEqual(changes[0]["gw"], 2)
        post = {"id": "p2", "status": "scheduled", **f.posting_windows(2, self.c)["T-3h"]}
        self.assertEqual(f.flagged_posts([post], new, changes)[0]["new_fpl_deadline_utc"], "2030-11-04T13:00:00Z")
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            with patch.object(f, "fetch_json", side_effect=[self.b, self.fixtures]):
                f.refresh(root, now=self.now)
            (root / "data/scheduled_posts.json").write_text(json.dumps([post]))
            with patch.object(f, "fetch_json", side_effect=[b, self.fixtures]):
                f.refresh(root, now=self.now + timedelta(hours=1))
            self.assertIn("deadline_changed", (root / "data/changes.log").read_text())
            self.assertIn("p2", (root / "data/reschedule_required.json").read_text())
            self.assertTrue((root / "data/raw/bootstrap-static.json").exists())
            saved = (root / "data/fpl_calendar.json").read_bytes()
            b["events"][1]["deadline_time"] = None
            with patch.object(f, "fetch_json", side_effect=[b, self.fixtures]):
                with self.assertRaises(f.CalendarError): f.refresh(root, now=self.now)
            self.assertEqual(saved, (root / "data/fpl_calendar.json").read_bytes())

    def test_cadence_and_rollover(self):
        self.assertFalse(f.refresh_due(self.c, self.now + timedelta(minutes=59)))
        self.assertTrue(f.refresh_due(self.c, self.now + timedelta(hours=1)))
        distant = f.normalize(self.b, self.fixtures, self.zone, self.now - timedelta(days=2))
        self.assertFalse(f.refresh_due(distant, self.now - timedelta(days=2) + timedelta(hours=5)))
        self.assertTrue(f.refresh_due(distant, self.now - timedelta(days=2) + timedelta(hours=6)))
        old = copy.deepcopy(self.c)
        for row in old["gameweeks"]: row["finished"] = True
        self.assertFalse(f.refresh_due(old, self.now + timedelta(hours=23)))
        self.assertTrue(f.refresh_due(old, self.now + timedelta(hours=24)))
        new = copy.deepcopy(self.c)
        for row in new["gameweeks"]:
            row["fpl_deadline_utc"] = f.stamp(f.utc(row["fpl_deadline_utc"]) + timedelta(days=365))
        self.assertEqual(f.calendar_changes(old, new)[0]["type"], "season_rollover")

    def test_stale_fails_and_config(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "config.yaml").write_text("timezone: Europe/London\n")
            self.assertEqual(f.timezone_from_config(root).key, "Europe/London")
            f._json_write(root / "data/fpl_calendar.json", self.c)
            with self.assertRaises(f.CalendarError): f.load_calendar(root, self.now)
            (root / "config.yaml").write_text("timezone: America/New_York\n")
            with self.assertRaises(f.CalendarError): f.load_calendar(root, self.now + timedelta(hours=1))

    def test_optional_image_setting(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            path = root / "config.yaml"
            self.assertTrue(f.read_config(root)["use_player_images"])
            path.write_text("timezone: America/New_York\nuse_player_images: false\n")
            self.assertFalse(f.read_config(root)["use_player_images"])
            self.assertEqual(f.timezone_from_config(root).key, "America/New_York")
            path.write_text("timezone: America/New_York\nuse_player_images: maybe\n")
            with self.assertRaises(f.CalendarError):
                f.read_config(root)

    def test_missing_kickoff_warning(self):
        data = copy.deepcopy(self.fixtures)
        data[0]["kickoff_time"] = None
        with self.assertLogs("fpl_calendar", level="WARNING"):
            c = f.normalize(self.b, data, self.zone, self.now)
        self.assertIsNone(c["gameweeks"][0]["matches"][0]["kickoff_utc"])
        self.assertEqual(f.match_day_windows(1, c), [])


if __name__ == "__main__": unittest.main()
