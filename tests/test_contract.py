import tempfile
import unittest
from pathlib import Path
from tools.check_calendar_contract import audit

class ContractTests(unittest.TestCase):
    def test_blocks_hardcoded_deadline_and_direct_api(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            p = root / "scheduler.py"
            p.write_text('deadline = "2030-11-02T12:00:00Z"\n')
            self.assertTrue(audit(root))
            p.write_text('URL = "https://fantasy.premierleague.com/api/fixtures/"\n')
            self.assertTrue(audit(root))
            p.write_text('from fpl_calendar import draft_metadata\ndef schedule_post(gw):\n return draft_metadata(gw, "T-3h")\n')
            self.assertFalse(audit(root))
