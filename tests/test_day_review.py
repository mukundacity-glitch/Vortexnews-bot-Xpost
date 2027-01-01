import unittest
from datetime import datetime,timedelta,timezone
import fpl_calendar as cal
class DayWindowTests(unittest.TestCase):
    def test_offsets_and_counts(self):
        d=datetime(2026,8,1,16,tzinfo=timezone.utc)
        times=[d+timedelta(hours=2),d+timedelta(days=1,hours=2),d+timedelta(days=1,hours=5),d+timedelta(days=3,hours=4)]
        c={"timezone":"America/New_York","gameweeks":[{"gw":5,"finished":False,"fpl_deadline_utc":d.isoformat(),"matches":[{"home":"A","away":"B","kickoff_utc":t.isoformat()} for t in times]}]}
        w=cal.matchday_post_windows(5,c)
        self.assertEqual([x['anchor'] for x in w],["D+0","D+0","D+1","D+1","D+3","D+3"])
        self.assertFalse(w[1]['eligible']);self.assertTrue(w[3]['eligible']);self.assertFalse(w[5]['eligible'])
        self.assertEqual(cal.utc(w[2]['scheduled_utc']),times[1]-timedelta(hours=1))
        self.assertEqual(cal.utc(w[3]['scheduled_utc']),times[2]+timedelta(hours=2))
        self.assertEqual(w[3]['slot'],2)
if __name__=='__main__':unittest.main()

class ReviewResultTests(unittest.TestCase):
    def setUp(self):
        try:
            from day_review_preview import review_data
        except ModuleNotFoundError:
            self.skipTest("Renderer dependencies not installed")
        self.review=review_data
        self.d=datetime(2026,8,1,16,tzinfo=timezone.utc)
        self.b={'teams':[{'id':1,'name':'Alpha','code':1},{'id':2,'name':'Beta','code':2}],
                'elements':[{'id':21,'web_name':'One','team':1,'photo':'21.jpg'},{'id':22,'web_name':'Two','team':2,'photo':'22.jpg'}],
                'events':[{'id':5,'data_checked':False}]}
        self.fixtures=[{'id':31,'event':5,'team_h':1,'team_a':2,'kickoff_time':(self.d+timedelta(hours=2)).isoformat(),'finished':True,'finished_provisional':True},
                       {'id':32,'event':5,'team_h':2,'team_a':1,'kickoff_time':(self.d+timedelta(hours=5)).isoformat(),'finished':True}]
        self.window={'eligible':True,'scheduled_matches':2,'gw':5,'matches':[{'home':'Alpha','away':'Beta','kickoff_utc':self.fixtures[0]['kickoff_time']},{'home':'Beta','away':'Alpha','kickoff_utc':self.fixtures[1]['kickoff_time']}]}
        self.picks={'picks':[{'element':21,'position':1,'multiplier':2},{'element':22,'position':2,'multiplier':1}],'entry_history':{'event':5,'points':15}}
        self.live={'elements':[{'id':21,'explain':[{'fixture':31,'stats':[{'points':6}]}]},{'id':22,'explain':[{'fixture':32,'stats':[{'points':2}]},{'fixture':99,'stats':[{'points':100}]}]}]}
    def test_completed_fixture_only_and_provisional(self):
        r=self.review(self.window,self.b,self.fixtures,self.picks,self.live,self.d+timedelta(hours=7))
        self.assertEqual(r['best']['points'],6);self.assertEqual(r['worst']['points'],2);self.assertTrue(r['provisional'])
        self.assertEqual(r['points_so_far'],15)
    def test_one_match_completed_skips(self):
        self.fixtures[0]['finished']=False
        self.fixtures[0]['finished_provisional']=True
        with self.assertRaisesRegex(ValueError,'not all matches officially finished'):
            self.review(self.window,self.b,self.fixtures,self.picks,self.live,self.d+timedelta(hours=7))
    def test_moved_fixture_skips(self):
        self.fixtures[0]['kickoff_time']=(self.d+timedelta(hours=3)).isoformat()
        with self.assertRaisesRegex(ValueError,'Fixture moved'):
            self.review(self.window,self.b,self.fixtures,self.picks,self.live,self.d+timedelta(hours=7))

