"""Offline fixtures for official outlook provenance, windows, and rendering."""
import datetime as dt
import csv
import io
import json
import hashlib
import os
from pathlib import Path
import sys
import tempfile
import unittest
from PIL import Image
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from official_outlook import (JMA_ISSUED, normalize, build_plot_data,
    parse_jma_issued, parse_jma_guidance, collect_hko_graphic, render, UTC,
    official_weather, attach_chart_annotations)
from read_bundle import report_product_entries, verify_report_product

NOW=dt.datetime(2026,12,9,20,tzinfo=UTC)
DAY='2026-12-10'

def issued(station='47662'):
    return {'ok':True,'url':JMA_ISSUED.format(station=station),
            'response':{'No':int(station),'reportDate':{'yy':2026,'mm':12,'dd':9,'hh':14},
                'wk1':[{'yy':2026,'mm':12,'dd':d,'elem':e,'fcst':v}
                       for d in (10,11,16) for e,v in ((2,14),(3,6))],
                'wk2':[{'yy':2026,'mm':12,'dd':d,'elem':e,'fcst':v,'rank':0}
                       for d in range(17,22) for e,v in ((2,12),(3,4))]}}

class OfficialOutlookTests(unittest.TestCase):
    def test_daily_and_five_day_windows(self):
        d,t,stamp=parse_jma_issued(issued(),DAY,NOW,'47662')
        self.assertEqual(len(d),6)
        self.assertEqual(len(t),10)
        self.assertEqual(t[0]['period_start'],'2026-12-15')
        self.assertEqual(t[0]['period_end'],'2026-12-19')
        self.assertEqual(t[0]['date'],'2026-12-17')
        self.assertEqual(t[0]['method'],'official_5day')
        self.assertEqual(stamp,'2026-12-09T05:30:00+00:00')
        self.assertEqual(parse_jma_issued(issued(),DAY,NOW,'47891'),([],[],None))

    def test_morning_page_update_keeps_all_five_previous_issue_centres(self):
        s=issued()
        s['response']['reportDate'].update(dd=10,hh=5)
        s['response']['wk2'][0].update(lower=10,upper=14,nrm=11.8)
        d,w,stamp=parse_jma_issued(s,DAY,NOW,'47662')
        self.assertEqual(len(w),10)
        self.assertEqual(w[0]['date'],'2026-12-17')
        self.assertEqual(w[0]['period_start'],'2026-12-15')
        self.assertEqual(w[0]['lower'],10)
        self.assertEqual(w[0]['upper'],14)
        self.assertEqual(w[0]['normal'],11.8)
        self.assertEqual(stamp,'2026-12-09T20:00:00+00:00')
        s['response']['wk2'][0]['lower']=15
        self.assertIsNone(parse_jma_issued(s,DAY,NOW,'47662')[1][0]['lower'])

    def test_stale_and_invalid_values(self):
        s=issued()
        s['response']['wk2'][0]['fcst']=-9999
        self.assertEqual(len(parse_jma_issued(s,DAY,NOW,'47662')[1]),9)
        self.assertEqual(parse_jma_issued(s,DAY,NOW+dt.timedelta(days=3),'47662')[1],[])

    def test_guidance_csv(self):
        b=io.StringIO(); w=csv.writer(b)
        w.writerow([2026,12,9]+['']*8+[f'{-10+i/10:.1f}' for i in range(201)])
        p=[max(0,min(100,i-50)) for i in range(201)]
        w.writerow([2026,12,15,2026,12,19,5,47662,2,3,-20]+p+[0,0,140])
        records,init=parse_jma_guidance({'ok':True,'response':b.getvalue()},DAY,NOW,'47662')
        self.assertEqual(init,'2026-12-09')
        self.assertEqual(records[0]['date'],'2026-12-17')
        self.assertEqual(records[0]['value'],12)
        self.assertEqual(records[0]['method'],'guidance_5day')
        self.assertLess(records[0]['lower'],records[0]['upper'])

    def test_hko_png_validation(self):
        b=io.BytesIO(); Image.new('RGBA',(984,523),'white').save(b,format='PNG')
        blob=b.getvalue()
        def fetch(url): return 200,{'Last-Modified':'Wed, 09 Dec 2026 04:05:00 GMT'},blob
        r=collect_hko_graphic('min',NOW,fetch=fetch)
        self.assertTrue(r['ok'])
        self.assertEqual(r['response']['sha256'],hashlib.sha256(blob).hexdigest())
        self.assertEqual(r['freshness']['status'],'current')
        self.assertIsNone(r['issued_at_utc'])
        self.assertNotIn('content',r['response'])

    def test_plot_no_cross_window_or_missing_day_join(self):
        s={'jma/tokyo_twoweek_issued':issued()}
        o=normalize(s,DAY,NOW.isoformat())
        self.assertTrue(o['jma']['tokyo']['official_week2_ready'])
        self.assertEqual(len(o['dates']),14)
        p=[r for r in build_plot_data(o) if r['kind']=='high']
        self.assertEqual([r['x'] for r in p],[0,1,6,7,8,9,10,11])
        self.assertNotEqual(p[1]['group'],p[2]['group'])
        self.assertNotEqual(p[2]['group'],p[3]['group'])
        lows=[r for r in build_plot_data(o) if r['kind']=='low']
        self.assertEqual([r['plot_x'] for r in lows],[-.5,.5,5.5,6.5,7.5,8.5,9.5,10.5])
        self.assertEqual([r['plot_x'] for r in p],[r['x'] for r in p])
        self.assertNotEqual(lows[2]['group'],lows[3]['group'])


    def test_official_weather_and_reference_provenance(self):
        hk={'ok':True,'response':{'updateTime':'2026-12-09T17:00:00+08:00',
            'weatherForecast':[{'forecastDate':'20261210','ForecastIcon':92,
                                'forecastWeather':'Sunny intervals. Cool.','PSR':'Low'}]}}
        jm={'ok':True,'response':[
            {'reportDatetime':'2026-12-09T17:00:00+09:00','timeSeries':[{
                'timeDefines':['2026-12-10T00:00:00+09:00'],
                'areas':[{'area':{'code':'130010'},'weatherCodes':['203'],'reliabilities':['B']}]}]},
            {'reportDatetime':'2026-12-10T05:00:00+09:00','timeSeries':[{
                'timeDefines':['2026-12-10T05:00:00+09:00'],
                'areas':[{'area':{'code':'130010'},'weatherCodes':['200']}]}]}]}
        h=official_weather(hk,DAY,NOW,'hko')
        j=official_weather(jm,DAY,NOW,'jma')
        self.assertEqual(h[DAY]['emoji'],'🌤')
        self.assertEqual(h[DAY]['psr'],'Low')
        self.assertEqual(j[DAY]['emoji'],'☁')
        self.assertEqual(j[DAY]['reliability'],'B')
        sources={'hko/forecast':hk,'jma/tokyo_forecast':jm}
        o=normalize(sources,DAY,NOW.isoformat())
        raw={'target_date_jst':DAY,'collection_utc':NOW.isoformat(),'sources':sources}
        calc={'target_date_jst':DAY,'collection_utc':NOW.isoformat(),'chart_confidence':{
            'Hong Kong':{DAY:{'grade':'高','basis':'ensemble_spread','members':51}}}}
        rows=attach_chart_annotations(o,raw,calc)
        self.assertEqual(len(rows),28)
        self.assertEqual(rows[0]['weather_source'],'JMA')
        self.assertEqual(rows[0]['jma_reliability'],'B')
        self.assertIsNone(rows[0]['confidence_grade'])
        self.assertEqual(rows[14]['weather_source'],'HKO')
        self.assertEqual(rows[14]['confidence_grade'],'高')
        self.assertIn('reference only',rows[14]['confidence_source'])
        self.assertIsNone(rows[15]['confidence_grade'])
        calc['collection_utc']='wrong edition'
        self.assertIsNone(attach_chart_annotations(o,raw,calc)[14]['confidence_grade'])

    def test_official_product_manifest_optional_and_checksum_bound(self):
        self.assertEqual(list(report_product_entries({'chart_official_ready':False})),[])
        data=json.dumps(normalize({},DAY,NOW.isoformat())).encode()
        e={'path':'latest/official_outlook.json','bytes':len(data),
           'sha256':hashlib.sha256(data).hexdigest()}
        self.assertEqual(verify_report_product('official_outlook',e,lambda _:data)['target_date_jst'],DAY)
        with self.assertRaisesRegex(ValueError,'DATASET_CHECKSUM_MISMATCH'):
            verify_report_product('official_outlook',e,lambda _:data+b' ')

    def test_render_official_png_svg(self):
        o=normalize({'jma/tokyo_twoweek_issued':issued(),
                     'jma/takamatsu_twoweek_issued':issued('47891')},DAY,NOW.isoformat())
        self.assertTrue(o['jma']['takamatsu']['daily'])
        self.assertTrue(o['jma']['takamatsu']['plot_5day'])
        self.assertEqual({r['station'] for r in build_plot_data(o)},{'東京（JMA）'})
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/'chart_official.png'
            cov=render(o,p)
            self.assertEqual(cov['points'],16)
            self.assertTrue(p.is_file())
            self.assertTrue(p.with_suffix('.svg').is_file())
            with Image.open(p) as im:
                self.assertEqual(im.size,(3400,1224))
            svg=p.with_suffix('.svg').read_text(encoding='utf-8')
            self.assertIn('14日間気温予報',svg)
            self.assertIn('5日平均',svg)
            self.assertNotIn('高松',svg)
            self.assertEqual(cov['stations'],['東京（JMA）'])

if __name__=='__main__': unittest.main()
