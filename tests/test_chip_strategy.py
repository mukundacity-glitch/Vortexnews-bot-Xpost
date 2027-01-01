import unittest
from datetime import datetime,timedelta,timezone
from pathlib import Path
from unittest.mock import patch
import fpl_calendar as c
from schedule_policy import chip_strategy_candidate,resolve_conflicts
from chip_strategy_preview import content_from_chip_export,caption_for,render,ROOT

class ChipTests(unittest.TestCase):
    def setUp(self):
        self.now=datetime(2030,11,1,12,tzinfo=timezone.utc)
        self.cal={"timezone":"America/New_York","gameweeks":[
            {"gw":n,"finished":n<5,"fpl_deadline_utc":c.stamp(self.now+timedelta(days=n-4)),
             "matches":[{"home":"A","away":"B","kickoff_utc":c.stamp(self.now+timedelta(days=n-4,hours=2))}]}
            for n in range(1,9)]}
        self.export={"data":{"status":"ready","start_gameweek":5,"first_half_end":4,
             "rules":"two_half_pools_one_chip_per_gameweek","windows":[
             {"chip":name,"half":2,"expires_after":8,"available":True,"remaining_gameweeks":[5,6,7,8],
              "recommended_gameweek":6,"expected_gain":99.0 if name in {"wildcard","free_hit"} else 4.2,"status":"ready"}
              for name in ["bench_boost","triple_captain","wildcard","free_hit"]]}}
    def test_pool_and_no_unverified_gain(self):
        p=content_from_chip_export(5,self.cal,self.export)
        self.assertEqual(p["half"],2);self.assertIn("GW8",p["pool_heading"])
        self.assertEqual(p["cards"][2]["value"],"NOT RANKED");self.assertIsNone(p["cards"][2]["target"])
        self.assertIn("choose one",p["outlook"][1][1])
        first=self.export["data"];first["start_gameweek"]=4
        for w in first["windows"]:w.update(half=1,expires_after=4,remaining_gameweeks=[4],recommended_gameweek=4)
        p=content_from_chip_export(4,self.cal,self.export)
        self.assertEqual(p["pool_heading"],"USE OR LOSE UNUSED FIRST-HALF CHIPS")
    def test_duplicate_chip_strategy_and_lower_priority(self):
        row=self.cal["gameweeks"][4]
        p=chip_strategy_candidate(row,self.cal,self.now)
        self.assertIsNotNone(p)
        self.assertIsNone(chip_strategy_candidate(row,self.cal,self.now,posts=[{**p,"status":"published"}]))
        high={**p,"window":"live","expiry_utc":c.stamp(c.utc(p["scheduled_utc"])+timedelta(hours=2))}
        report=resolve_conflicts([p,high],now=self.now)
        self.assertEqual(report["conflicts"][0]["status"],"kept")
        self.assertEqual(report["conflicts"][1]["status"],"moved")
    def test_caption_and_render_integrity(self):
        p=content_from_chip_export(5,self.cal,self.export)
        cap=caption_for(p,{"last_30_captions":[],"history_verified":True})
        self.assertTrue(270<=len(cap)<=280)
        if not (ROOT/"FPL_VORTEX_X_Template_Light.png").exists():self.skipTest("Base not locally available")
        players=[{"id":1,"name":"Example A","xpts":5.1,"fixtures":["ABC (H)"]},{"id":2,"name":"Example B","xpts":4.9,"fixtures":["DEF (A)"]}]
        with patch("chip_strategy_preview.image_for",return_value=None):
            out,meta=render(p,self.cal["gameweeks"][4],players,{"forecast_sha256":"synthetic","run_id":0},{"window":"chip_strategy"},cap)
        self.assertTrue(out.exists());self.assertTrue(meta["preview_only"])
        out.unlink();out.with_suffix(".json").unlink()
