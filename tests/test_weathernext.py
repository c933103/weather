import datetime as dt
import os
import json
import urllib.error
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import weathernext as wn
import collect


class WeatherNextTests(unittest.TestCase):
    def setUp(self):
        self.start = dt.datetime(2026,12,13,21,tzinfo=dt.timezone.utc)
        self.city = {'key':'hong_kong','timezone':'Asia/Hong_Kong','latitude':22.29,'longitude':114.17}
        n = 169
        self.hourly = {'time':[(self.start+dt.timedelta(hours=i)).isoformat() for i in range(n)]}
        self.hourly.update({k:[v]*n for k,v in {
            'temperature_2m':20,'temperature_2m_p10':18,'temperature_2m_p90':22,
            'dew_point_2m':10,'pressure_msl':1010,'precipitation':1,
            'wind_speed_10m':3,'wind_direction_10m':90,'shortwave_radiation':100}.items()})
        self.source = {'ok':True,'fetched_at_utc':(self.start-dt.timedelta(hours=1)).isoformat(),
                       'response_completed_at_utc':(self.start-dt.timedelta(minutes=59)).isoformat(),
                       'response':{'utc_offset_seconds':0,'latitude':22.29,'longitude':114.17,
                                   'elevation':15,
                                   'hourly':self.hourly,
                                   'hourly_units':{k:v[0] for k,v in wn.FIELDS.items()}}}

    def normalized(self):
        return wn.normalize(self.source,22.29,114.17,self.start)

    def summary(self):
        return wn.summarize(self.normalized(),self.city,self.start,dt.date(2026,12,14),
                            {'temperature_2m':{'ready':True,'maximum':23,'minimum':18}})

    def test_exact_hour_window_and_ensemble_mean(self):
        self.hourly['precipitation'][0]=999
        self.hourly['precipitation'][24]=4
        s=self.summary()
        self.assertEqual(s['coverage'],'complete')
        self.assertEqual(s['precipitation_total_mm'],27)
        self.assertEqual(s['temperature_c'],{'minimum':20,'maximum':20})
        self.assertEqual(s['difference_vs_ifs_high_c'],-3)
        self.assertEqual(s['temperature_hourly_p10_p90_mean_width_c'],4)
        self.assertFalse(s['cycle_verified'])
        self.assertFalse(s['individual_members_available'])
        self.assertIsNone(s['outlook_14day'][0]['high_c'])
        self.assertIsNone(s['outlook_14day'][-1]['high_c'])

    def test_missing_final_accumulation_and_units(self):
        self.hourly['precipitation'][24]=None
        self.source['response']['hourly_units']['wind_speed_10m']='km/h'
        s=self.summary()
        self.assertEqual(s['coverage'],'partial')
        self.assertIsNone(s['precipitation_total_mm'])
        self.assertIsNone(s['wind_mean_series_max_ms'])

    def test_same_24_hour_surge_only(self):
        self.hourly['temperature_2m'][24]=14
        self.hourly['pressure_msl'][48]=1016
        self.assertIsNone(self.summary()['surge']['event'])
        self.hourly['pressure_msl'][24]=1016
        e=self.summary()['surge']['event']
        self.assertEqual(e['temperature_change_c'],-6)
        self.assertEqual(e['pressure_change_hpa'],6)
        self.assertEqual(e['end_utc'],(self.start+dt.timedelta(hours=24)).isoformat())

    def test_missing_hours_duplicate_and_late_fetch(self):
        self.hourly['temperature_2m'][100]=None
        self.assertFalse(self.summary()['surge']['coverage_complete'])
        self.hourly['time'][1]=self.hourly['time'][0]
        self.assertEqual(self.normalized()['status'],'invalid')
        self.source['response_completed_at_utc']=(self.start+dt.timedelta(minutes=1)).isoformat()
        self.assertEqual(self.normalized()['status'],'outside_morning_collection_window')

    def test_request_body_finishes_at_or_after_cutoff(self):
        initial = self.start - dt.timedelta(seconds=1)
        body = json.dumps(self.source['response']).encode()

        class Response:
            status = 200
            headers = {}
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def read(self, limit):
                # Exercise the actual request reader, not a synthetic completed result.
                clock[0] = finished
                return body

        for offset, expected in [(-1, 'retrieved'),
                                 (0, 'outside_morning_collection_window'),
                                 (1, 'outside_morning_collection_window')]:
            finished = self.start + dt.timedelta(seconds=offset)
            clock = [initial]
            with self.subTest(offset=offset), patch.object(collect, 'iso_now', side_effect=lambda: clock[0].isoformat()), \
                    patch.object(collect.urllib.request, 'urlopen', return_value=Response()):
                source = collect.request('https://example.invalid', retries=0, record_completion=True)
            self.assertEqual(source['response_completed_at_utc'], finished.isoformat())
            self.assertEqual(source['fetched_at_utc'], initial.isoformat())
            self.assertEqual(wn.normalize(wn.sanitize_source(source),22.29,114.17,self.start)['status'], expected)

        clock = [initial]
        with patch.object(collect, 'iso_now', side_effect=lambda: clock[0].isoformat()), \
                patch.object(collect.time, 'sleep'), patch.object(collect.urllib.request, 'urlopen',
                    side_effect=[urllib.error.URLError('temporary'), Response()]):
            source = collect.request('https://example.invalid', retries=1, record_completion=True)
        first, second = source['attempts']
        self.assertNotIn('response_completed_at_utc', first)
        self.assertEqual(second['response_completed_at_utc'], finished.isoformat())
        self.assertEqual(wn.normalize(source,22.29,114.17,self.start)['status'],
                         'outside_morning_collection_window')

    def test_missing_bad_or_reversed_completion_and_legacy_normalized(self):
        record = self.normalized()
        record.pop('response_completed_at_utc')
        self.assertEqual(wn.summarize(record,self.city,self.start,dt.date(2026,12,14),{})['status'],
                         'unverified_completion')
        self.source.pop('response_completed_at_utc')
        self.assertEqual(self.normalized()['status'], 'unverified_completion')
        for value in ('invalid', (self.start-dt.timedelta(hours=2)).isoformat()):
            self.source['response_completed_at_utc'] = value
            self.assertEqual(self.normalized()['status'], 'unverified_completion')

    def test_table_displays_low_and_precipitation_disagreement(self):
        record = self.summary()
        record['difference_vs_ifs_high_c'] = 1.4
        record['difference_vs_ifs_low_c'] = 5
        record['difference_vs_ifs_precip_mm'] = 7.6
        s = wn.table1_note({'cities': {'Hong Kong': record}}, [('Hong Kong', '香港'), ('Taipei','台北')])
        for visible in ('最低+5.0℃', '降水+7.6mm', '平均海面気圧1010.0hPa',
                        '平均風速3.0m/s', '台北未取得/未検証'):
            self.assertIn(visible, s)
        self.assertNotIn('最高+1.4℃', s)

    def test_percentile_order_and_optional_failure(self):
        self.hourly['temperature_2m_p10'][0]=25
        self.assertIsNone(self.summary()['temperature_hourly_p10_p90_mean_width_c'])
        self.assertEqual(wn.normalize({},22.29,114.17,self.start)['status'],'not_collected')
        self.hourly['temperature_2m'][0]=float('nan')
        self.assertFalse(wn.sanitize_source(self.source)['ok'])

    def test_malformed_optional_provider_payload(self):
        # Valid JSON is not necessarily a valid forecast object. An optional
        # response with mixed list entries must not reach the core freshness parser.
        self.source['response'] = [{'reportDatetime':'bad'}, 7]
        retained = wn.sanitize_source(self.source)
        self.assertEqual(retained['freshness']['status'],'unverified')
        self.assertIsNone(retained['issued_at_utc'])
        self.assertEqual(wn.normalize(retained,22.29,114.17,self.start)['status'],'invalid')

    def test_radiation_matched_interval_and_direct_fallback(self):
        self.hourly['shortwave_radiation'][0] = 999
        self.hourly['direct_radiation'] = [50]*169
        s = self.summary()
        self.assertAlmostEqual(s['solar_24h_energy_mj_m2'], 8.64)
        self.assertAlmostEqual(s['direct_24h_energy_mj_m2'], 4.32)
        self.assertAlmostEqual(s['diffuse_24h_energy_mj_m2'], 4.32)
        self.hourly['direct_radiation'][24] = 150
        s = self.summary()
        self.assertIsNone(s['direct_24h_energy_mj_m2'])
        self.assertFalse(s['wbgt_approximation']['ready'])
        self.assertEqual(s['coverage'], 'complete')
        with patch('weathernext.os.getenv',return_value='1'):
            params = wn.jobs({'hong_kong':('Hong Kong',22.29,114.17,'Asia/Hong_Kong')})['hong_kong/weathernext3'][1]
        calls = []
        def request(url, p, **kwargs):
            calls.append(p)
            return {'http_status':400,'ok':False,'error':{'code':'HTTP_ERROR'}} if len(calls)==1 else {'http_status':200,'ok':True}
        res = wn.request_with_radiation_fallback(request,wn.URL,params,retries=1)
        self.assertTrue(res['ok'])
        self.assertNotIn('direct_radiation',calls[1]['hourly'].split(','))
        self.assertEqual(res['radiation_request_rejected']['http_status'],400)

    def test_wbgt_hourly_mean_input_diagnostic(self):
        # Complete 25 meteorological endpoints and 24 radiation intervals.
        # Zero radiation at every hour is a synthetic shade/night control:
        # tests solver plumbing, not a claim of real conditions.
        self.hourly['shortwave_radiation'] = [0]*169
        self.hourly['direct_radiation'] = [0]*169
        s = self.summary()['wbgt_approximation']
        self.assertTrue(s['ready'],s)
        self.assertTrue(s['not_member_mean'])
        self.assertTrue(s['not_instantaneous'])
        self.assertEqual(len(s['hourly']),24)
        self.assertTrue(0 < s['minimum'] < 20)
        self.hourly['temperature_2m'][24] = None
        self.assertFalse(self.summary()['wbgt_approximation']['ready'])

    def test_jobs_and_rights(self):
        c={'hong_kong':('Hong Kong',22.29,114.17,'Asia/Hong_Kong'),
           'taipei':('Taipei',25.03,121.56,'Asia/Taipei')}
        with patch.dict(os.environ,{'WEATHER_WEATHERNEXT3':'1'}):
            jobs=wn.jobs(c)
        self.assertEqual(len(jobs),2)
        self.assertEqual(jobs['hong_kong/weathernext3'][1]['models'],wn.MODEL)
        self.assertEqual(jobs['hong_kong/weathernext3'][1]['forecast_days'],15)
        self.assertEqual(jobs['taipei/weathernext3'][1]['forecast_days'],9)
        self.assertEqual(jobs['taipei/weathernext3'][1]['wind_speed_unit'],'ms')
        with patch.dict(os.environ,{'WEATHER_WEATHERNEXT3':'0'}):
            self.assertEqual(wn.jobs(c),{})
        self.assertEqual(wn.CYCLONE_STATUS['status'],'not_enabled')


if __name__ == '__main__':
    unittest.main()
