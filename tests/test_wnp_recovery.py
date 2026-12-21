import datetime as dt
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import watch_alerts as wa
import wnp_watch_charts as plots
from wnp_fields import select

NOW = dt.datetime(2026,12,21,2,tzinfo=dt.timezone.utc)
AB = 'ABPW10 PGTW 202000\nSUBJ/REISSUED/202000Z-210600ZDEC2026//\nWESTERN NORTH PACIFIC AREA'

class TestRecovery(unittest.TestCase):
    def test_basin(self):
        self.assertTrue(wa.validity(AB,NOW))
        self.assertFalse(wa.validity(AB,NOW+dt.timedelta(hours=4)))
        self.assertFalse(wa.validity(AB.replace('2026','2025'),NOW))
    def test_slots(self):
        def source(url):
            return dict(text='WTPN21 PGTW 202000 ALERT WILL BE REISSUED BY 212000Z',
                        last_modified='Sun, 20 Dec 2026 20:03:00 GMT')
        result=wa.harvest(source,NOW,AB)
        self.assertEqual(len(result['slots']),10)
        self.assertEqual(result['slots']['WTPN21']['classification'],'CHECK_TCFA_AND_SUPERSESSION')
        self.assertEqual(result['slots']['WTPN22']['classification'],'MISSING_OR_INVALID')
        self.assertFalse(result['rss']['parsed'])
        self.assertEqual(wa.classify('WTPN21',source(''),NOW+dt.timedelta(days=31)),'OLD_SLOT')
        self.assertEqual(wa.classify('WTPN21',{'text':source('')['text']},NOW),'UNDATED')
    def test_fields(self):
        row={'param':'tpg50','type':'ep','stream':'enfo','class':'od','date':'20261221','time':'0200','step':'0-24'}
        self.assertEqual(list(select([row],NOW)),[(24,row)])
        with self.assertRaises(ValueError):
            list(select([dict(row,date='20261220')],NOW))
    def test_quota(self):
        with tempfile.TemporaryDirectory() as d, patch.object(plots,'collect_one',return_value={'http_status':429,'error':'rate limited'}) as f:
            result=plots.collect([NOW,NOW-dt.timedelta(hours=12)],Path(d))
            self.assertEqual(f.call_count,1)
            self.assertEqual(result['downloaded'],0)
            self.assertEqual(result['planned'],120)
