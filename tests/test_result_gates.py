import copy,unittest
from datetime import datetime,timedelta,timezone
import fpl_calendar as c
from result_gates import final_day_fixtures,scorecard_ready

class ResultsTest(unittest.TestCase):
    def setUp(self):
        self.d=datetime(2030,1,1,16,tzinfo=timezone.utc)
        self.f=[{"event":1,"id":i,"team_h":1,"team_a":2,
                 "kickoff_time":c.stamp(self.d+timedelta(hours=i*2)),
                 "finished":True} for i in (1,2)]
        self.b={"teams":[{"id":1,"name":"A"},{"id":2,"name":"B"}],
                "events":[{"id":1,"finished":True,"data_checked":True}]}
        self.row={"gw":1,"matches":[{"home":"A","away":"B","kickoff_utc":f["kickoff_time"]} for f in self.f]}
        self.cal={"gameweeks":[self.row]}
        self.w={"gw":1,"eligible":True,"scheduled_matches":2,"matches":self.row["matches"]}
        self.end=self.d+timedelta(hours=6)
    def test_hold_live_or_before_expected_end(self):
        with self.assertRaisesRegex(ValueError,"expected end"):
            final_day_fixtures(self.w,self.b,self.f,self.end-timedelta(minutes=5))
        self.f[-1].update(finished=False,finished_provisional=True)
        with self.assertRaisesRegex(ValueError,"not all matches"):
            final_day_fixtures(self.w,self.b,self.f,self.end)
    def test_added_fixture_detected(self):
        self.f.append({**self.f[-1],"id":3,"kickoff_time":c.stamp(self.end)})
        with self.assertRaisesRegex(ValueError,"moved or added"):
            final_day_fixtures(self.w,self.b,self.f,self.end+timedelta(hours=2))
    def test_scorecard_late_fixture_and_final_timestamp(self):
        later=copy.deepcopy(self.cal)
        later["gameweeks"][0]["matches"][-1]["kickoff_utc"]=c.stamp(self.end+timedelta(days=1))
        with self.assertRaisesRegex(ValueError,"fixtures changed"):
            scorecard_ready(1,self.cal,later,self.b,self.f,self.end,final_completion_observed_utc=self.end)
        self.b["events"][0]["data_checked"]=False
        with self.assertRaisesRegex(ValueError,"final FPL results"):
            scorecard_ready(1,self.cal,self.cal,self.b,self.f,self.end,final_completion_observed_utc=self.end)
        self.b["events"][0]["data_checked"]=True
        self.assertEqual(scorecard_ready(1,self.cal,self.cal,self.b,self.f,self.end,final_completion_observed_utc=self.end),c.stamp(self.end+timedelta(hours=24)))
