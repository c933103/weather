"""Official catalog fallback tests: recorded event values, synthetic transport."""
from copy import deepcopy
import datetime as dt
import json
import sys
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import collect
import compute
from test_tamsui_datastore import START, END, ROWS, sources
import test_tamsui_datastore as prior

PUBLIC = collect.CWA_TIDE_PUBLIC_SOURCE


def fixture():
    days = {}
    for date, tide, heights in ROWS:
        days.setdefault(date[:10], []).append({
            'DateTime': date, 'Tide': tide, 'TideHeights': dict(zip(
                collect.CWA_TIDE_DATUM_FIELDS.values(), heights))})
    loc = {'LocationId': '65000100', 'TimePeriods': {'Daily': [
        {'Date': k, 'Time': v} for k, v in days.items()]}}
    resource = {'Metadata': [{'Temporal': {'StartTime': '2026-12-16T00:00:00+08:00',
                    'EndTime': '2027-01-16T00:00:00+08:00'},
                    'WeatherElements': {'WeatherElement': {'TagName': 'TideHeights','Units': 'cm'}}}],
                'Data': {'TideForecasts': [{'Location': [loc]}]}}
    return {'cwaopendata': {'Dataid':'F-A0021-001','Status':'Actual','MsgType':'Issue','Scope':'Public',
                           'Sent':'2026-12-16T00:07:03+08:00','Resources':{'Resource':[resource]}}}


class PublicTideTest(unittest.TestCase):
    def test_redirect_closes_original_without_reading_body(self):
        for code in (301, 302, 303, 307, 308):
            for length in (None, '9999999999'):
                with self.subTest(code=code, length=length):
                    handler = collect.PublicRedirect()
                    handler.parent = Mock()
                    req = collect.urllib.request.Request('https://opendata.cwa.gov.tw/start')
                    req.timeout = 25
                    fp = Mock()
                    fp.read.side_effect = AssertionError('redirect body read')
                    dest = 'https://' + collect.CWA_FILE_HOST + '/tides'
                    headers = {'location': dest}
                    if length:
                        headers['content-length'] = length
                    getattr(handler, 'http_error_' + str(code))(req, fp, code, 'redirect', headers)
                    fp.read.assert_not_called()
                    fp.close.assert_called_once()
                    handler.parent.open.assert_called_once()
                    self.assertEqual(handler.parent.open.call_args.args[0].full_url, dest)
                    self.assertEqual(handler.parent.open.call_args.kwargs['timeout'], 25)

    def test_redirect_rejects_disallowed_host_and_limits_hops(self):
        handler = collect.PublicRedirect()
        handler.parent = Mock()
        for dest, error in [('https://example.org/other', collect.PublicResourceError),
                            ('/more', collect.urllib.error.HTTPError)]:
            with self.subTest(dest=dest):
                req = collect.urllib.request.Request('https://data.gov.tw/start')
                req.timeout = 25
                req.redirect_dict = {'https://data.gov.tw/a': 1, 'https://data.gov.tw/b': 1}
                fp = Mock()
                with self.assertRaises(error):
                    handler.http_error_302(req, fp, 302, 'redirect', {'location': dest})
                fp.read.assert_not_called()
                fp.close.assert_called_once()
                handler.parent.open.assert_not_called()

    def test_normalization_source_preference_and_compute(self):
        data = sources()
        doc = fixture()
        events, compact = collect._public_tide_qualified(doc, START, END, {})
        self.assertEqual(events, collect.cwa_tide_datastore(data['cwa/tide_api'], START, END))
        data[PUBLIC] = {'ok': True, 'response': compact}
        self.assertEqual(collect.tamsui_extrema(data, START, END)['event_source'], 'cwa/tide_api')
        data['cwa/tide_api'] = {'ok': False}
        tide = collect.tamsui_extrema(data, START, END)
        self.assertTrue(tide['ready'])
        self.assertEqual(tide['event_source'], PUBLIC)
        self.assertEqual(tide['events'], events)
        self.assertEqual(compute.coastal_assessment({'astronomical_tide': tide})['official_tide']['event_source'], PUBLIC)
        data['cwa/tamsui_tides'] = prior.TamsuiDatastoreTest().html_source(ROWS)
        self.assertEqual(collect.tamsui_extrema(data, START, END)['event_source'], 'cwa/tamsui_tides')

    def test_fail_closed(self):
        for defect in ('dataid', 'status', 'scope', 'sent', 'units', 'wrong district',
                       'duplicate district', 'missing day', 'duplicate date', 'repeat event',
                       'wrong type', 'wrong time', 'missing witness', 'bad height'):
            with self.subTest(defect=defect):
                doc = fixture()
                root = doc['cwaopendata']
                r = root['Resources']['Resource'][0]; m=r['Metadata'][0]
                locs = r['Data']['TideForecasts'][0]['Location']; daily=locs[0]['TimePeriods']['Daily']
                if defect=='dataid':root['Dataid']='F-A0021-002'
                elif defect=='status':root['Status']='Test'
                elif defect=='scope':root['Scope']='Private'
                elif defect=='sent':root['Sent']=(START-dt.timedelta(hours=36,seconds=1)).isoformat()
                elif defect=='units':m['WeatherElements']['WeatherElement']['Units']='m'
                elif defect=='wrong district':locs[0]['LocationId']='1102'
                elif defect=='duplicate district':locs.append(deepcopy(locs[0]))
                elif defect=='missing day':daily.pop(0)
                elif defect=='duplicate date':daily.append(deepcopy(daily[0]))
                elif defect=='repeat event':daily[0]['Time'].append(deepcopy(daily[0]['Time'][0]))
                elif defect=='wrong type':daily[0]['Time'][1]['Tide']='Other'
                elif defect=='wrong time':daily[0]['Time'][1]['DateTime']='2026-12-16T09:03:00'
                elif defect=='missing witness':daily[0]['Time'].pop(0)
                elif defect=='bad height':daily[0]['Time'][1]['TideHeights']['AboveTWVD']=True
                self.assertIsNone(collect.cwa_public_tide_events({'ok':True,'response':doc},START,END))

    def test_transport_and_order(self):
        good = prior.TamsuiDatastoreTest().html_source(ROWS)
        bad = {'ok':False}
        with patch.dict('os.environ',{'CWA_API_KEY':'never-disclose'},clear=True):
            self.assertIn(PUBLIC,collect.build_jobs(START.date()))
        for token in (True,False):
            self.assertIsNone(collect.next_tide_source('cwa/tamsui_tides',{'cwa/tamsui_tides':good},token,START,END))
            self.assertEqual(collect.next_tide_source('cwa/tamsui_tides',{'cwa/tamsui_tides':bad},token,START,END),'cwa/tide_api' if token else PUBLIC)
        self.assertIsNone(collect.next_tide_source('cwa/tide_api',sources(),True,START,END))
        self.assertEqual(collect.next_tide_source('cwa/tide_api',{'cwa/tide_api':bad},True,START,END),PUBLIC)
        self.assertIsNone(collect.next_tide_source(PUBLIC,{PUBLIC:bad},False,START,END))
        self.assertTrue(collect.replaced_tide_source('cwa/tide_api',PUBLIC))
        self.assertTrue(collect.replaced_tide_source('cwa/tamsui_tides',PUBLIC))
        self.assertFalse(collect.replaced_tide_source('cwa/tamsui_hourly_tide',PUBLIC))
        self.assertFalse(collect.replaced_tide_source('cwa/tamsui_tides',None))
        url='https://opendata.cwa.gov.tw/fileapi/v1/opendataapi/F-A0021-001?token=opaque'
        html=f'<a href="{url}">JSON</a>'
        self.assertEqual(collect.select_cwa_tide_catalog(html),url)
        for invalid in ('',html.replace('https:', 'http:'),html.replace('opendata.cwa.gov.tw','evil.example'),html+html.replace('opaque','other')):
            with self.assertRaises(ValueError):collect.select_cwa_tide_catalog(invalid)
        self.assertTrue(collect._cwa_public_redirect_allowed(url,'https://'+collect.CWA_FILE_HOST+'/x'))
        for badurl in ('https://evil.example/x','http://'+collect.CWA_FILE_HOST+'/x','https://user@'+collect.CWA_FILE_HOST+'/x','https://'+collect.CWA_FILE_HOST+':81/x'):
            self.assertFalse(collect._cwa_public_redirect_allowed(url,badurl))
        with self.assertRaises(ValueError):json.loads('{"x":1,"x":2}',object_pairs_hook=collect._cwa_json_pairs)

    def test_inline_only_retains_target_and_never_preserves_resource_query(self):
        url='https://opendata.cwa.gov.tw/fileapi/v1/opendataapi/F-A0021-001?Authorization=opaque'
        doc=fixture()
        # Probe with the historical issue window under a controlled clock.
        html=f'<a href="{url}">JSON</a>'.encode()
        with patch.object(collect.dt,'datetime', wraps=dt.datetime) as datetime_mock:
            datetime_mock.now.return_value=START-dt.timedelta(minutes=1)
            with patch.object(collect,'_retrieve_cwa_public',side_effect=[(html,200,'data.gov.tw'),(json.dumps(doc).encode(),200,collect.CWA_FILE_HOST)]) as retrieve:
                result=collect._request_cwa_public_tide_inline(START,END)
        self.assertTrue(result['ok'])
        self.assertEqual(retrieve.call_count,2)
        self.assertNotIn('opaque',json.dumps(result))
        self.assertEqual(len(collect.cwa_public_tide_events(result,START,END)),4)

    def test_isolated_worker_never_receives_private_key_and_has_wall_deadline(self):
        import subprocess
        start=dt.datetime.now(collect.UTC)+dt.timedelta(hours=1)
        end=start+dt.timedelta(days=1)
        with patch.dict('os.environ', {'CWA_API_KEY':'private-key'}, clear=True):
            with patch('subprocess.run', side_effect=subprocess.TimeoutExpired('test', 35)) as mock:
                result=collect.request_cwa_public_tide(start,end)
                kwargs=mock.call_args.kwargs
        self.assertEqual(result['error']['code'],'CWA_TIDE_PUBLIC_WALL_DEADLINE')
        self.assertNotIn('CWA_API_KEY',kwargs['env'])
        self.assertNotIn('private-key',kwargs['input'])
        self.assertLessEqual(kwargs['timeout'],35)
        self.assertEqual(collect.request_cwa_public_tide(start-dt.timedelta(hours=2),end)['error']['code'],'CWA_TIDE_EDITION_CLOSED')

if __name__=='__main__':
    unittest.main()
