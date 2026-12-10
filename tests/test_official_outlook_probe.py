"""Temporary live source confirmation: public JMA issued two-week JSON."""
import datetime as dt
import json
from urllib.request import urlopen,Request
import unittest
from official_outlook import JMA_ISSUED,parse_jma_issued,UTC

class TestLiveIssued(unittest.TestCase):
    def test_jma_issued_live(self):
        now=dt.datetime.now(UTC)
        day=(now+dt.timedelta(hours=9)).date().isoformat()
        for station in ('47662','47891'):
            url=JMA_ISSUED.format(station=station)
            try:
                with urlopen(Request(url,headers={'User-Agent':'EastAsiaWeatherDaily/3.0'}),timeout=15) as r:
                    body=json.loads(r.read(2000000))
                print('JMA_ISSUED_LIVE',station,'keys',list(body),'report',body.get('reportDate'),
                      'wk1',body.get('wk1',[])[:2],'wk2',body.get('wk2',[])[:4],flush=True)
                a,b,t=parse_jma_issued({'ok':True,'url':url,'response':body},day,now,station)
                print('JMA_ISSUED_PARSED',station,len(a),len(b),t,flush=True)
                self.assertTrue(b)
            except Exception as e:
                print('JMA_ISSUED_ERROR',station,str(e),flush=True)
                raise
