import tempfile,unittest,json
from pathlib import Path
from datetime import datetime,timezone,timedelta
import fpl_calendar as cal

class LiveWatchlistTest(unittest.TestCase):
    def build(self,deadline,kickoff):
        return {"timezone":"America/New_York","gameweeks":[{"gw":7,"finished":False,"fpl_deadline_utc":deadline.isoformat(),"matches":[{"kickoff_utc":kickoff.isoformat(),"home":"Alpha","away":"Beta"}]}]}
    def test_same_day_deadline_not_kickoff(self):
        d=datetime(2026,8,15,16,tzinfo=timezone.utc)
        w,m=cal.live_watchlist_window(7,self.build(d,d+timedelta(hours=2)),now=d-timedelta(hours=3))
        self.assertEqual(cal.utc(w['scheduled_utc']),d+timedelta(hours=1))
        self.assertEqual(cal.utc(w['kickoff_utc']),d+timedelta(hours=2))
    def test_next_day_uses_local_match_date_and_dst(self):
        d=datetime(2026,10,31,17,tzinfo=timezone.utc);k=datetime(2026,11,1,17,tzinfo=timezone.utc)
        w,_=cal.live_watchlist_window(7,self.build(d,k),now=d-timedelta(hours=3))
        self.assertEqual(w['scheduled_local'],'2026-11-01T11:00:00-05:00')
        self.assertEqual(w['match_date'],'2026-11-01')
    def test_no_backdating(self):
        d=datetime(2026,8,15,16,tzinfo=timezone.utc)
        with self.assertRaises(cal.CalendarError):
            cal.live_watchlist_window(7,self.build(d,d+timedelta(hours=2)),now=d+timedelta(hours=1,minutes=1))
    def test_label_config_compatible(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'config.yaml';p.write_text('timezone: America/New_York\nuse_player_images: false\nlabel_total:\napproval_mode: true\n')
            c=cal.read_config(Path(tmp));self.assertEqual(c['label_order']['live'],5);self.assertIsNone(c['label_total']);self.assertTrue(c['approval_mode']);self.assertFalse(c['use_player_images'])
            p.write_text('timezone: America/New_York\nlabel_total: 10\nlabel_order: '+json.dumps({'t48':1,'t24':2,'t3':3,'t1':4,'live':5,'day_review':6,'transfer_decision':7,'buy_or_roll':8,'recap':9,'chip_strategy':10})+'\n')
            self.assertEqual(cal.read_config(Path(tmp))['label_total'],10)
if __name__=='__main__':unittest.main()



