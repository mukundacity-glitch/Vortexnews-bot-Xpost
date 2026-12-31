import json
from pathlib import Path
import tempfile
import types
import sys
import unittest
from unittest.mock import patch

try:
    from PIL import Image
    import post_drafts as p
except ModuleNotFoundError:
    p=None

@unittest.skipIf(p is None,"Post renderer requires requirements-posts.txt")
class PostDraftsTest(unittest.TestCase):
    def test_selection_filters_and_order(self):
        from datetime import datetime,timezone,timedelta
        now=datetime.now(timezone.utc); deadline=now+timedelta(hours=35)
        iso=deadline.isoformat()
        gw={"gw":1,"fpl_deadline_utc":iso,"finished":False,"matches":[{"home":"Alpha","away":"Beta"}]}
        calendar={"gameweeks":[gw],"timezone":"America/New_York"}
        bootstrap={"teams":[{"id":1,"name":"Alpha","short_name":"ALP","code":1},{"id":2,"name":"Beta","short_name":"BET","code":2}],
                   "elements":[{"id":i,"team":1,"status":"a","web_name":f"P{i}","now_cost":60,"selected_by_percent":own,"photo":f"{i}.jpg"} for i,own in enumerate([60,11,8,3,1,9],1)]}
        fake=types.SimpleNamespace(validate=lambda *a,**kw:{"start_gameweek":1,"target_deadline":iso,"freshness":{"current":True}},verify_metrics=lambda *a:None)
        with tempfile.TemporaryDirectory() as tmp,patch.dict(sys.modules,{"current":fake}):
            root=Path(tmp);(root/"metrics").mkdir()
            for name,values in [("xpts",[9,8,7,6,5,4]),("xmins",[80]*6)]:
                (root/"metrics"/f"{name}.json").write_text(json.dumps({"rows":[{"gameweek":1,"player_id":i,"coverage":"complete","value":v} for i,v in enumerate(values,1)]}))
            g,cap,diff,r=p.select_players(calendar,bootstrap,root,root,now)
            self.assertEqual([x["id"] for x in cap],[1,2,3])
            self.assertEqual([x["id"] for x in diff],[3,4,5])
            self.assertTrue(all(x["ownership"]<10 for x in diff))
            fake.validate=lambda *a,**kw:{"start_gameweek":1,"target_deadline":iso,"freshness":{"current":False}}
            with self.assertRaises(ValueError): p.select_players(calendar,bootstrap,root,root,now)

    def test_disabled_or_invalid_image_no_network(self):
        with patch.object(p,"urlopen") as fetch:
            self.assertIsNone(p.image_for("players",{"photo":"123.jpg"},False))
            self.assertIsNone(p.image_for("players",{"photo":"../wrong.jpg"}))
            self.assertIsNone(p.image_for("teams",{"team_code":"invalid"}))
            fetch.assert_not_called()

    def test_failed_image_no_substitute(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(p,"ROOT",Path(tmp)),patch.object(p,"urlopen",side_effect=OSError("network")):
            self.assertIsNone(p.image_for("players",{"photo":"123.jpg"}))
            self.assertFalse((Path(tmp)/"data/images/players/123.png").exists())

    def test_caption_override_rejects_short(self):
        with self.assertRaises(ValueError):
            p.caption_for("t24",1,[],{"caption_override":"Too short #FPL #FPLVortex #GW1"},Path("."),True)
