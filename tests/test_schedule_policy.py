import unittest
from datetime import datetime, timedelta, timezone
from schedule_policy import resolve_conflicts
from fpl_calendar import stamp

class ScheduleTests(unittest.TestCase):
    def setUp(self):
        self.now=datetime(2030,11,1,12,tzinfo=timezone.utc)
    def post(self,kind,h,expiry=48,gw=8):
        return {"gw":gw,"window":kind,"fpl_deadline_utc":stamp(self.now+timedelta(hours=50)),
                "scheduled_utc":stamp(self.now+timedelta(hours=h)),
                "expiry_utc":stamp(self.now+timedelta(hours=expiry))}
    def test_priority_collision_and_spacing(self):
        r=resolve_conflicts([self.post("live",3.5),self.post("T-3h",4),self.post("T-1h",6)],now=self.now)
        self.assertEqual([p["window"] for p in r["proposed"]],["T-3h","T-1h","live"])
        self.assertEqual(r["proposed"][-1]["scheduled_utc"],stamp(self.now+timedelta(hours=7.5)))
        self.assertTrue(r["valid"])
    def test_daily_cap_and_expiry(self):
        r=resolve_conflicts([self.post("T-3h",1),self.post("T-1h",3),self.post("live",5),
                             self.post("day_review",8,expiry=10)],now=self.now)
        self.assertEqual(len(r["proposed"]),3)
        self.assertEqual(r["conflicts"][-1]["status"],"skipped")
    def test_optional_suppressed_next_day(self):
        r=resolve_conflicts([self.post("transfer_decision",4),self.post("T-48h",28,gw=9)],now=self.now)
        self.assertEqual(r["conflicts"][-1]["status"],"skipped")
        self.assertIn("captain_or_differentials_on_day_or_next",r["conflicts"][-1]["reason"])
    def test_scorecard_moves_no_more_than_12h(self):
        r=resolve_conflicts([self.post("T-24h",4),self.post("recap",4.5)],now=self.now)
        self.assertEqual(r["conflicts"][-1]["status"],"moved")
        self.assertEqual(r["proposed"][-1]["scheduled_utc"],stamp(self.now+timedelta(hours=5.5)))
    def test_scorecard_unresolvable_blocks(self):
        r=resolve_conflicts([self.post("T-3h",1),self.post("T-1h",3),self.post("live",5),
                             self.post("recap",7,expiry=8)],now=self.now)
        self.assertTrue(r["blocked"])
        self.assertEqual(r["conflicts"][-1]["status"],"blocked_scorecard")
    def test_dst_day_cap(self):
        r=resolve_conflicts([self.post("T-3h",1),self.post("T-1h",3),self.post("live",5),
                             self.post("day_review",8)],now=self.now)
        self.assertTrue(r["valid"]); self.assertEqual(r["conflicts"][-1]["status"],"moved")

    def test_transfer_waits_for_review(self):
        r=resolve_conflicts([self.post("day_review",2),self.post("transfer_decision",3)],now=self.now)
        self.assertEqual(r["conflicts"][-1]["status"],"moved")
        self.assertEqual(r["proposed"][-1]["scheduled_utc"],stamp(self.now+timedelta(hours=3.5)))
    def test_transfer_without_review_is_skipped(self):
        r=resolve_conflicts([self.post("transfer_decision",3)],now=self.now)
        self.assertEqual(r["proposed"],[])
        self.assertIn("no_matching_day_review",r["conflicts"][-1]["reason"])
