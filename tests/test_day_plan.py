import copy
import unittest
from datetime import datetime, timedelta, timezone
import fpl_calendar as c

class DayPlanTest(unittest.TestCase):
    def setUp(self):
        self.d=datetime(2030,10,30,16,tzinfo=timezone.utc)
        def match(n,h):
            return {"home":f"H{h}", "away":f"A{h}", "kickoff_utc":c.stamp(self.d+timedelta(days=n,hours=h))}
        self.cal={"timezone":"America/New_York","gameweeks":[
            {"gw":5,"is_current":True,"finished":False,"fpl_deadline_utc":c.stamp(self.d),"matches":[match(0,2),match(2,2),match(2,5)]},
            {"gw":6,"is_current":False,"is_next":True,"finished":False,"fpl_deadline_utc":c.stamp(self.d+timedelta(days=5)),"matches":[]}]}
    def test_empty_day_and_dynamic_offset(self):
        self.assertEqual(c.day_post_plan(5,3,self.cal,now=self.d)["posts"],[])
        p=c.day_post_plan(5,2,self.cal,now=self.d)
        self.assertEqual([w["window"] for w in p["posts"]],["live","day_review","transfer_decision","recap"])
        self.assertEqual(p["scheduled_matches"],2)
        self.assertEqual(c.utc(p["posts"][-1]["scheduled_utc"]),self.d+timedelta(days=2,hours=31))
        self.assertTrue(p["posts"][2]["requires_completed_review"])
    def test_single_match_no_review_transfer(self):
        self.assertEqual([w["window"] for w in c.day_post_plan(5,0,self.cal,now=self.d)["posts"]],["live"])
    def test_dedup_and_expired(self):
        p=c.day_post_plan(5,2,self.cal,now=self.d)
        existing={**p["posts"][0],"status":"draft"}
        self.assertNotIn("live",[w["window"] for w in c.day_post_plan(5,2,self.cal,[existing],now=self.d)["posts"]])
        self.assertEqual(c.day_post_plan(5,2,self.cal,now=self.d+timedelta(days=10))["posts"],[])
    def test_fixture_move_flags_recap(self):
        new=copy.deepcopy(self.cal)
        new["gameweeks"][0]["matches"][-1]["kickoff_utc"]=c.stamp(self.d+timedelta(days=3,hours=5))
        changes=c.calendar_changes(self.cal,new)
        self.assertEqual(changes[0]["type"],"fixtures_changed")
        p=c.day_post_plan(5,2,self.cal,now=self.d)["posts"][-1]
        self.assertEqual(c.flagged_posts([{**p,"id":"recap","status":"scheduled"}],new,changes)[0]["reason"],"fixtures_changed")
    def test_deadline_anchor_ignores_flags(self):
        self.assertIsNone(c.matchday_gameweek(self.cal,self.d-timedelta(hours=1)))
        self.cal["gameweeks"][0]["is_current"]=False
        self.cal["gameweeks"][1]["is_current"]=True
        self.assertEqual(c.matchday_gameweek(self.cal,self.d)["gw"],5)
        self.cal["gameweeks"][0]["finished"]=True
        self.assertEqual(c.matchday_gameweek(self.cal,self.d+timedelta(hours=1))["gw"],5)
        self.assertEqual(c.matchday_gameweek(self.cal,self.d+timedelta(days=5))["gw"],6)
    def test_date_uses_fixture_event_even_with_misleading_flags(self):
        from datetime import date
        self.cal["gameweeks"][1]["fpl_deadline_utc"]=c.stamp(self.d+timedelta(days=2))
        self.cal["gameweeks"][1]["matches"]=[{"home":"C","away":"D",
            "kickoff_utc":c.stamp(self.d+timedelta(days=2,hours=3))}]
        day=(self.d+timedelta(days=2)).date()
        p=c.date_post_plans(day,self.cal, now=self.d)
        self.assertTrue(p["multiple_gameweeks"])
        self.assertEqual([(x["gw"],x["anchor"],x["scheduled_matches"]) for x in p["gameweeks"]],
                         [(5,"D+2",2),(6,"D+0",1)])
        self.assertEqual(c.date_post_plans(day+timedelta(days=1),self.cal,now=self.d)["gameweeks"],[])
    def test_finished_anchor_next_is_information_not_post(self):
        self.cal["gameweeks"][0]["finished"]=True
        self.cal["gameweeks"][1]["matches"]=[{"home":"C","away":"D",
            "kickoff_utc":c.stamp(self.d+timedelta(days=5,hours=2))}]
        p=c.day_post_plan(5,3,self.cal,now=self.d)
        self.assertEqual(p["posts"],[])
        self.assertEqual(p["next_fixture_gameweek"]["gw"],6)
        self.assertEqual(p["fpl_deadline_utc"],c.stamp(self.d))
