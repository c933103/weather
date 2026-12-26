import contextlib
import datetime as dt
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import collect
import ifs_cyclone as ifs
import read_bundle
from compute import compute_bundle
from prepare_report import prepare
from render_tables import _ecmwf_analysis, _ecmwf_values
from validate import build_validation

FIXTURES = Path(__file__).parent / 'fixtures' / 'ifs-cyclone'
CYCLE = dt.datetime(2026, 11, 21, tzinfo=dt.timezone.utc)
GENEVIEVE = dt.datetime(2020, 8, 22, tzinfo=dt.timezone.utc)


def capture(cycle, stream):
    return (FIXTURES / Path(ifs.product_path(cycle, stream)).name).read_bytes()


def point(member, lead):
    return next(p for p in member['points'] if p['lead_hours'] == lead)

def offline_archive(cycle, timeout):
    return {'url': ifs.archive_product_url(cycle), 'http_status': 404,
            'status': 'unpublished', 'requested_cycle_utc': cycle.isoformat(),
            'source': 'ecmwf_permanent_archive'}, None


# Selection policy tests retain the original transport fixtures and assertions.
# The real subprocess boundary is exercised by both full scheduled tests below.
@contextlib.contextmanager
def selection_fixture(*, side_effect=None, return_value=None, archive=offline_archive):
    iterator = iter(side_effect) if side_effect is not None and not callable(side_effect) else None
    def transport(url):
        value = side_effect(url) if callable(side_effect) else next(iterator) if iterator is not None else return_value
        if isinstance(value, BaseException):
            raise value
        return (*value, url)
    kwargs = {'side_effect': transport}
    def read(url, cycle, stream, timeout, *, source):
        if source == 'ecmwf_permanent_archive':
            attempt, payload = archive(cycle, timeout)
        else:
            attempt, payload = ifs._read_product(url, cycle, stream)
        return {**attempt, 'attempted': True}, payload
    with patch('ifs_cyclone._fetch', **kwargs) as fetch, patch('ifs_cyclone._bounded_product_read', side_effect=read):
        yield fetch

@contextlib.contextmanager
def worker_route_fixture(cycle, archive_selected, stalled=()):
    with tempfile.TemporaryDirectory() as directory:
        # Every worker HTTP call is handled by this fixture, never a network.
        shim = Path(directory) / 'sitecustomize.py'
        shim.write_text('''import io, json, os, pathlib, time, urllib.request, urllib.error
class Response(io.BytesIO):
    status=200
    def __init__(self,b,url):
        super().__init__(b);self.headers={'Content-Length':str(len(b))};self.url=url
    def geturl(self):return self.url
def fetch(req,*a,**kw):
    routes=json.loads(os.environ['IFS_TEST_ROUTES'])
    url=req.full_url
    with open(os.environ['IFS_TEST_TRACE'],'a') as out: out.write(url+'\\n')
    value=routes.get(url,404)
    if value=='stall': time.sleep(60)
    if value==200: return Response(b'',url)
    if isinstance(value,str): return Response(pathlib.Path(value).read_bytes(),url)
    raise urllib.error.HTTPError(url,value,'offline fixture',{},None)
urllib.request.OpenerDirector.open=lambda self,req,*a,**kw: fetch(req,*a,**kw)
''')
        routes={}
        recent=cycle.replace(hour=6)
        for origin in ifs.ORIGINS:
            for stream in ifs.STREAMS:
                routes[f'{origin}/{ifs.product_path(recent, stream)}']=200
                if not (archive_selected and stream=='enfo'):
                    routes[f'{origin}/{ifs.product_path(cycle, stream)}']=str(FIXTURES / Path(ifs.product_path(cycle, stream)).name)
        if archive_selected:
            routes[ifs.archive_product_url(cycle)]=str(FIXTURES / Path(ifs.product_path(cycle, 'enfo')).name)
        for stream in stalled:
            routes[f'{ifs.ORIGINS[0]}/{ifs.product_path(recent, stream)}']='stall'
        trace=Path(directory)/'trace'
        old=os.environ.get('PYTHONPATH','')
        with patch.dict(os.environ, {'PYTHONPATH':directory + os.pathsep + old, 'IFS_TEST_ROUTES':json.dumps(routes), 'IFS_TEST_TRACE':str(trace)}):
            yield trace


class ReportCountSemanticsTests(unittest.TestCase):
    def test_overlapping_provider_tracks_are_reported_as_records_not_storms(self):
        point = {'valid_at_utc': '2026-11-29T00:00:00+00:00',
                 'latitude': 6.9, 'longitude': 101.5}
        source = {'status': 'available', 'cycle_utc': CYCLE.isoformat(), 'tracks': [
            {'storm_id': storm_id, 'members': [{'member_number': 51, 'points': [point]}]}
            for storm_id in ('70W', '70B')
        ]}
        watch = {'ifs_cyclone_tracks': {'oper': source}}
        self.assertIn('抽出レコード2件', _ecmwf_values(watch))
        self.assertIn('別々の擾乱の数ではない', _ecmwf_analysis(watch))
        self.assertIn('警報との照合・EC46の進路は未検証', _ecmwf_analysis(watch))
        self.assertEqual([t['storm_id'] for t in source['tracks']], ['70W', '70B'])


    def test_positive_stream_preserves_partial_and_mixed_cycle_limits(self):
        cycle = '2026-12-11T12:00:00Z'
        measured = {'status': 'available', 'cycle_utc': cycle, 'tracks': []}
        cases = (
            ({'status': 'unavailable'}, 'incomplete', '両系統での確認は未完了', 'coverage incomplete'),
            ({'status': 'empty'}, 'incomplete', '応答0バイト', 'oper=empty'),
            ({'status': 'no_regional_tracks', 'cycle_utc': '2026-12-11T06:00:00Z'},
             'mixed_cycles', '基準時刻が異なる', 'different cycles'),
            ({'status': 'no_regional_tracks', 'cycle_utc': 'invalid'},
             'unknown_cycles', '基準時刻の一致は未確認', 'could not be verified'),
        )
        for oper, relation, table_limit, validation_limit in cases:
            with self.subTest(oper=oper):
                streams = {'oper': oper, 'enfo': measured}
                self.assertEqual(ifs.stream_coverage(streams)[1], relation)
                watch = {'ifs_cyclone_tracks': streams}
                self.assertIn('進路を取得', _ecmwf_analysis(watch))
                self.assertIn(table_limit, _ecmwf_analysis(watch))
                hazard = build_validation({}, {'cyclone_watch': watch})['hazards']['cyclone_verification']
                self.assertEqual(hazard['status'], 'caution')
                self.assertIn(validation_limit, hazard['detail'])

    def test_same_instant_and_two_decoded_zero_cycles_are_distinct(self):
        zero = {'status': 'no_regional_tracks', 'cycle_utc': '2026-12-11T12:00:00Z'}
        for other, relation in (
            ('2026-12-11T21:00:00+09:00', 'matched'),
            ('2026-12-11T06:00:00+00:00', 'mixed_cycles'),
            (None, 'unknown_cycles'),
        ):
            with self.subTest(other=other):
                streams = {'oper': zero, 'enfo': {**zero, 'cycle_utc': other}}
                self.assertEqual(ifs.stream_coverage(streams)[1], relation)
                text = _ecmwf_analysis({'ifs_cyclone_tracks': streams})
                self.assertIn('抽出された進路は0件', text)
                self.assertEqual('基準時刻が異なる' in text, relation == 'mixed_cycles')


class DecoderTests(unittest.TestCase):
    def test_source_distinguishes_member_local_id_from_designation(self):
        recent = ifs.decode_tracks(capture(CYCLE, 'enfo'), CYCLE, 'enfo')
        genesis = next(t for t in recent if t['storm_id'] == '70W')
        self.assertEqual(genesis['identifier_scope'], 'forecast-member')
        observed, = ifs.decode_tracks(
            (FIXTURES / 'tracks_12E_GENEVIEVE_2020082200.hres.bufr4').read_bytes(),
            GENEVIEVE, 'oper')
        self.assertEqual(observed['identifier_scope'], 'warning-centre-designation')
        self.assertEqual(ifs.track_identifier_scope('not an identifier'), 'unknown')
        self.assertEqual(ifs.track_identifier_scope('00W'), 'unknown')

    def test_native_aifs_short_cycle_wrapper_and_long_horizon(self):
        cycle = dt.datetime(2026, 11, 25, 6, tzinfo=dt.timezone.utc)
        sample = (FIXTURES / '20261125060000-360h-enfo-tf-aifs-sample.bufr').read_bytes()
        self.assertIn('/aifs-ens/0p25/enfo/', ifs.product_path(cycle, 'enfo', 'aifs-ens'))
        self.assertIn('-360h-', ifs.product_path(cycle, 'enfo', 'aifs-ens'))
        self.assertIn('-144h-', ifs.product_path(cycle, 'enfo', 'ifs'))
        system, = ifs.decode_tracks(sample, cycle, 'enfo', 'aifs-ens')
        self.assertEqual((system['storm_id'], len(system['members'])), ('74W', 35))
        self.assertEqual(system['lead_hours'][-1], 360)
        self.assertEqual(point(system['members'][0], 360)['valid_at_utc'],
                         '2026-12-10T06:00:00+00:00')
        with self.assertRaisesRegex(ValueError, 'template'):
            ifs.decode_tracks(sample, cycle, 'enfo')
        with self.assertRaisesRegex(ValueError, 'template'):
            ifs.decode_tracks(capture(CYCLE, 'enfo'), CYCLE, 'enfo', 'aifs-ens')
        with self.assertRaisesRegex(ValueError, 'differs from requested cycle'):
            ifs.decode_tracks(sample, cycle.replace(hour=12), 'enfo', 'aifs-ens')

    def test_live_xavier_message_counts_positions_and_member_types(self):
        oper = ifs.decode_tracks(capture(CYCLE, 'oper'), CYCLE, 'oper')
        enfo = ifs.decode_tracks(capture(CYCLE, 'enfo'), CYCLE, 'enfo')
        self.assertEqual((len(oper), len(enfo)), (9, 50))
        deterministic, ensemble = (next(t for t in rows if t['storm_id'] == '04P')
                                   for rows in (oper, enfo))
        self.assertEqual(deterministic['storm_name'], 'XAVIER')
        self.assertAlmostEqual(deterministic['reported_centre']['longitude'], -164.3)
        member, = deterministic['members']
        self.assertEqual((member['member_number'], member['forecast_type']), (51, 0))
        self.assertEqual(point(member, 0)['centre_significance'], 5)
        at_24 = point(member, 24)
        self.assertAlmostEqual(at_24['latitude'], -12.4)
        self.assertAlmostEqual(at_24['longitude'], -166.9)
        self.assertEqual(at_24['valid_at_utc'], '2026-11-22T00:00:00+00:00')
        self.assertEqual([(m['member_number'], m['forecast_type']) for m in ensemble['members']],
                         [(n, 4) for n in range(1, 51)] + [(51, 0)])
        self.assertEqual({point(m, 0)['centre_significance'] for m in ensemble['members']}, {4, 5})
        self.assertEqual(sum(point(m, 6)['latitude'] is None for m in ensemble['members']), 1)
        self.assertEqual(sum(point(m, 24)['latitude'] is None for m in ensemble['members']), 0)
        # The same control is delivered in both streams.
        self.assertEqual(at_24, point(ensemble['members'][-1], 24))
        # An uncompressed, single-member record may be a perturbed forecast.
        self.assertTrue(any(len(t['members']) == 1 and t['members'][0]['forecast_type'] == 4
                            for t in enfo))

    def test_historical_genevieve_distinguishes_observation_analysis_and_control(self):
        prefix = FIXTURES / 'tracks_12E_GENEVIEVE_2020082200'
        hres, = ifs.decode_tracks(prefix.with_suffix('.hres.bufr4').read_bytes(), GENEVIEVE, 'oper')
        ens, = ifs.decode_tracks(prefix.with_suffix('.ens.bufr4').read_bytes(), GENEVIEVE, 'enfo')
        self.assertEqual((hres['storm_id'], hres['storm_name']), ('12E', 'GENEVIEVE'))
        self.assertAlmostEqual(hres['reported_centre']['latitude'], 25.4)
        self.assertAlmostEqual(hres['reported_centre']['longitude'], -115.2)
        analysis = point(hres['members'][0], 0)
        self.assertAlmostEqual(analysis['latitude'], 26.3)
        self.assertAlmostEqual(analysis['longitude'], -116.3)
        self.assertEqual(analysis['pressure_hpa'], 1000)
        self.assertAlmostEqual(analysis['max_wind']['latitude'], 26.7)
        self.assertAlmostEqual(analysis['max_wind']['speed_m_s'], 15.9)
        self.assertEqual([(m['member_number'], m['forecast_type']) for m in ens['members']],
                         [(n, 4) for n in range(1, 51)] + [(51, 1), (52, 0)])
        self.assertEqual(sum(point(m, 24)['latitude'] is not None for m in ens['members']), 26)

    def test_short_cycles_with_variable_leads_and_nominal_filenames(self):
        cases = ((6, 'oper', 6, 6), (6, 'enfo', 33, 66),
                 (18, 'oper', 9, 12), (18, 'enfo', 29, 24))
        for hour, stream, count, shortest in cases:
            with self.subTest(hour=hour, stream=stream):
                cycle = CYCLE.replace(hour=hour)
                self.assertIn(f'/{hour:02d}z/ifs/0p25/{stream}/', ifs.product_path(cycle, stream))
                self.assertTrue(ifs.product_path(cycle, stream).endswith(f'-144h-{stream}-tf.bufr'))
                tracks = ifs.decode_tracks(capture(cycle, stream), cycle, stream)
                lengths = [t['lead_hours'][-1] for t in tracks]
                self.assertEqual((len(tracks), min(lengths), max(lengths)), (count, shortest, 144))
                for track in tracks:
                    self.assertEqual(track['lead_hours'],
                                     [p['lead_hours'] for p in track['members'][0]['points']])
        self.assertTrue(ifs.product_path(CYCLE.replace(hour=12), 'enfo').endswith('-360h-enfo-tf.bufr'))

    def test_malformed_framing_and_semantic_headers_fail_whole_archive(self):
        body = capture(CYCLE, 'oper')
        first_end = int.from_bytes(body[4:7], 'big')
        corrupt = {
            'HTML': b'<html>error</html>', 'leading bytes': b'junk' + body,
            'trailing bytes': body + b'junk', 'inter-message bytes': body[:first_end] + b'junk' + body[first_end:],
            'short header': body[:7], 'truncated second message': body[:first_end + 12],
            'bad terminator': body[:-1] + b'X', 'bad edition': body[:7] + b'\x03' + body[8:],
            'zero length': body[:4] + b'\0\0\0' + body[7:],
            'invalid section': body[:8] + b'\0\0\x03' + body[11:],
        }
        for case, data in corrupt.items():
            with self.subTest(case=case), self.assertRaises(ValueError):
                ifs.decode_tracks(data, CYCLE, 'oper')
        with self.assertRaisesRegex(ValueError, 'differs from requested cycle'):
            ifs.decode_tracks(body, CYCLE.replace(hour=12), 'oper')
        with self.assertRaisesRegex(ValueError, 'Duplicate storm/member'):
            ifs.decode_tracks(body + body, CYCLE, 'oper')
        # Alter only the raw descriptor, leaving the full framing intact.
        invalid_template = bytearray(body)
        section3 = 8 + int.from_bytes(body[8:11], 'big')
        if body[17] & 0x80:
            section3 += int.from_bytes(body[section3:section3 + 3], 'big')
        invalid_template[section3 + 8] ^= 1
        with self.assertRaisesRegex(ValueError, 'template'):
            ifs.decode_tracks(bytes(invalid_template), CYCLE, 'oper')


class CollectionTests(unittest.TestCase):
    def test_response_classification(self):
        cases = [
            ((404, b''), 'unpublished', False),
            (HTTPError('https://example.test', 404, 'missing', {}, None), 'unpublished', False),
            (TimeoutError('fixture timeout'), 'unavailable', False),
            ((429, b''), 'unavailable', False), ((503, b''), 'unavailable', False),
            ((200, b''), 'empty', True), ((200, b'<html>'), 'malformed', False),
            ((200, capture(CYCLE.replace(hour=6), 'oper')), 'no_regional_tracks', True),
        ]
        for response, status, ok in cases:
            def fetch(_):
                if isinstance(response, Exception):
                    raise response
                return response

            with self.subTest(status=status), selection_fixture(side_effect=fetch):
                now = CYCLE.replace(hour=6) if status == 'no_regional_tracks' else CYCLE
                result = ifs.collect_tracks(now, 'oper')
                self.assertEqual((result['status'], result['ok']), (status, ok))
                self.assertEqual(result['response']['tracks'], [])
                self.assertEqual(result['model_initialized_at_utc'],
                                 now.isoformat() if status == 'no_regional_tracks' else None)

    def test_empty_latest_keeps_walking_to_a_valid_dated_cycle(self):
        previous = CYCLE + dt.timedelta(hours=6)
        latest = previous + dt.timedelta(hours=6)
        bodies = {s: capture(previous, s) for s in ifs.STREAMS}

        for stream, body in bodies.items():
            with self.subTest(stream=stream):
                with selection_fixture(side_effect=[(200, b''), (404, b''), (200, body)]) as fetch:
                    result = ifs.collect_tracks(latest, stream)
                self.assertEqual(fetch.call_count, 3)
                self.assertEqual([a['status'] for a in result['attempts']][:2],
                                 ['empty', 'unpublished'])
                self.assertEqual(result['attempts'][0]['requested_cycle_utc'],
                                 latest.isoformat())
                self.assertEqual(result['model_initialized_at_utc'],
                                 previous.isoformat())
                self.assertEqual(result['response']['cycle_utc'], previous.isoformat())
                self.assertEqual(result['response']['tracks'],
                                 [t for t in ifs.decode_tracks(body, previous, stream)
                                  if ifs._in_region(t)])
                self.assertEqual(result['response']['sha256'], hashlib.sha256(body).hexdigest())

    def test_empty_without_valid_archive_remains_undecoded_and_bounded(self):
        with selection_fixture(side_effect=[(200, b'')] + [(404, b'')] * 7) as fetch:
            result = ifs.collect_tracks(CYCLE, 'oper')
        self.assertEqual(fetch.call_count, 8)
        self.assertEqual((result['status'], result['response']['cycle_utc']), ('empty', None))
        self.assertEqual(ifs.stream_coverage({'oper': result})[1], 'incomplete')

    def test_empty_extension_stops_on_provider_rate_limit(self):
        # These are simulated transport outcomes; no request leaves the process.
        with selection_fixture(side_effect=[(200, b''), (404, b''), (429, b'')]) as fetch:
            result = ifs.collect_tracks(CYCLE, 'oper')
        self.assertEqual(fetch.call_count, 3)
        self.assertEqual(result['status'], 'unavailable')
        self.assertEqual(result['http_status'], 429)
        self.assertEqual(result['attempts'][0]['status'], 'empty')
        self.assertIsNone(result['response']['cycle_utc'])

    def test_http_length_mismatch_detects_cleanly_truncated_archive(self):
        body = capture(CYCLE, 'oper')
        first_end = int.from_bytes(body[4:7], 'big')
        response = MagicMock()
        response.__enter__.return_value = response
        response.status = 200
        response.headers = {'Content-Length': str(len(body))}
        response.read.return_value = body[:first_end]
        response.geturl.return_value = f'{ifs.ORIGINS[0]}/{ifs.product_path(CYCLE, "oper")}'
        with patch('urllib.request.OpenerDirector.open', return_value=response), patch('ifs_cyclone._bounded_product_read', side_effect=lambda url,cycle,stream,timeout,source: ifs._read_product(url,cycle,stream)):
            result = ifs.collect_tracks(CYCLE, 'oper')
        self.assertEqual(result['status'], 'malformed')
        self.assertIn('Content-Length', result['error']['message'])
        self.assertEqual(result['final_url'], response.geturl.return_value)

    def test_mirror_walkback_and_mixed_failure(self):
        now = CYCLE.replace(hour=8)
        live = capture(CYCLE, 'oper')
        with selection_fixture(side_effect=[(404, b''), TimeoutError(),
                                                     (200, b'html'), (200, live)]) as fetch:
            result = ifs.collect_tracks(now, 'oper')
        self.assertEqual([a['status'] for a in result['attempts']],
                         ['unpublished', 'unavailable', 'malformed', 'available'])
        self.assertEqual(fetch.call_count, 4)
        self.assertIn(ifs.ORIGINS[1], result['url'])
        self.assertEqual(result['model_initialized_at_utc'], CYCLE.isoformat())
        self.assertEqual(result['response']['sha256'], hashlib.sha256(live).hexdigest())
        self.assertEqual([s['storm_id'] for s in result['response']['tracks']], ['70W'])
        with selection_fixture(side_effect=[TimeoutError()] + [(404, b'')] * 7):
            result = ifs.collect_tracks(now, 'oper')
        self.assertEqual(result['status'], 'unavailable')
        self.assertEqual(len(result['attempts']), 8)

    def test_valid_archive_without_regional_tracks_ends_walkback(self):
        cycle = CYCLE.replace(hour=6)
        with selection_fixture(return_value=(200, capture(cycle, 'oper'))) as fetch:
            result = ifs.collect_tracks(cycle, 'oper')
        fetch.assert_called_once()
        self.assertEqual(result['status'], 'no_regional_tracks')
        self.assertEqual(result['response']['message_count'], 6)
        self.assertEqual(result['response']['tracks'], [])

    def test_scheduled_entry_point_to_normalized_output(self):
        self._scheduled_entry_point_to_normalized_output(False)

    def test_scheduled_entry_point_preserves_archive_provenance(self):
        self._scheduled_entry_point_to_normalized_output(True)

    def test_scheduled_entry_point_retains_ensemble_on_stalled_oper(self):
        self._scheduled_entry_point_to_normalized_output(False, stalled=('oper',), budget=10)
 
    def test_scheduled_entry_point_records_both_stalls_as_incomplete(self):
        self._scheduled_entry_point_to_normalized_output(False, stalled=('oper','enfo'), budget=1.5)

    def _scheduled_entry_point_to_normalized_output(self, archive_selected, stalled=(), budget=108):
        class CollectionClock(dt.datetime):
            @classmethod
            def now(cls, tz=None):
                return CYCLE.replace(hour=9).astimezone(tz)

        def offline_source(url, params=None, **kwargs):
            outlook = ('ABPW10 PGTW 210900\n'
                       'SUBJ/SIGNIFICANT TROPICAL WEATHER ADVISORY FOR THE WESTERN AND SOUTH\n'
                       'PACIFIC OCEANS/210600Z-220600ZNOV2026//\n'
                       '1. WESTERN NORTH PACIFIC AREA (180 TO MALAY PENINSULA):\n'
                       'A. TROPICAL CYCLONE SUMMARY:\n'
                       '(1) TROPICAL STORM 31W (TEST) WAS LOCATED NEAR 20.0N 130.0E.\n'
                       'B. TROPICAL DISTURBANCE SUMMARY:\n')
            return {'ok': 'abpw' in url or url.endswith('wp3126web.txt'),
                    'http_status': 404, 'response': outlook if 'abpw' in url else None}

        guided = {'ok': True, 'response': {'samples': []}}
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory)
            with (patch.object(collect, 'dt', wraps=dt) as clock,
                  patch('urllib.request.urlopen',
                        side_effect=AssertionError('collector fixture attempted live HTTP')) as network,
                  patch('collect.request', side_effect=offline_source),
                  patch('ncdr_river_relay.get', side_effect=ConnectionResetError('offline relay fixture')),
                  patch('official_outlook.collect_hko_graphic', return_value={
                      'ok': False, 'http_status': None, 'response': None,
                      'error': {'code': 'OFFLINE_FIXTURE_NO_HKO_GRAPHIC'},
                  }) as hko_graphic,
                  worker_route_fixture(CYCLE, archive_selected, stalled) as worker_trace,
                  patch.object(collect,'IFS_CYCLONE_BUDGET',budget),
                  patch('coastal.collect_coastal', return_value={'ready': False}),
                  patch('collect.parse_warning_track', return_value=[{'test': True}]),
                  patch('collect.gfs_track_check', return_value=guided),
                  patch('collect.ecmwf_opendata_track_check', return_value=guided) as fallback,
                  contextlib.redirect_stdout(io.StringIO())):
                clock.datetime = CollectionClock
                started=time.monotonic()
                collect.collect(CYCLE.date(), out)
                collection_elapsed=time.monotonic()-started
                child_requests=worker_trace.read_text().splitlines()
                if stalled:
                    self.assertLess(collection_elapsed,budget+5)
                    for stream in stalled:
                        self.assertEqual([url for url in child_requests if '-'+stream+'-tf.bufr' in url],
                                         [f'{ifs.ORIGINS[0]}/{ifs.product_path(CYCLE.replace(hour=6), stream)}'])
                else:
                    self.assertGreaterEqual(len(child_requests),6)
                if archive_selected:
                    self.assertIn(ifs.archive_product_url(CYCLE),child_requests)
                else:
                    self.assertNotIn(ifs.archive_product_url(CYCLE),child_requests)
            # Source adapters can normalize HTTP exceptions instead of
            # propagating them, so assert on calls as well as raising.
            network.assert_not_called()
            self.assertCountEqual([call.args[0] for call in hko_graphic.call_args_list],
                                  ['max', 'min'])
            fallback.assert_called_once()
            with contextlib.redirect_stdout(io.StringIO()):
                prepare(out)
            manifest = json.loads((out / 'latest' / 'manifest.json').read_bytes())
            raw = json.loads((out / manifest['raw_artifact']['filename']).read_bytes())

            def offline_bundle(request, timeout):
                if request.full_url.endswith('/git/ref/heads/data'):
                    return io.BytesIO(json.dumps({'object': {'sha': 'a' * 40}}).encode())
                name = request.full_url.rsplit('/latest/', 1)[1]
                return io.BytesIO((out / 'latest' / name).read_bytes())

            bundle_path = out / 'local-readback.json'
            with (patch.object(read_bundle, 'dt', wraps=dt) as clock,
                  patch('urllib.request.urlopen', side_effect=offline_bundle),
                  patch.object(sys, 'argv', ['read_bundle.py', '--target-date-jst', '2026-11-21',
                                             '--out', str(bundle_path)]),
                  contextlib.redirect_stdout(io.StringIO())):
                clock.datetime = CollectionClock
                read_bundle.main()
            bundle = json.loads(bundle_path.read_bytes())
            official = bundle['sources']
            calculated = bundle['calculated']

        self.assertEqual(raw['sources']['ecmwf/cyclone_product']['http_status'], 404)
        watch = calculated['cyclone_watch']
        self.assertIn('ecmwf_opendata/cyclone_check_31w', watch['track_checks'])
        self.assertEqual({s['id'] for s in watch['systems']}, {'31W'})
        later = compute_bundle({**raw, 'window_start_utc': '2026-11-22T06:00:00+00:00'})
        late_watch = later['cyclone_watch']
        self.assertEqual(late_watch['advisory_status'], 'expired')
        self.assertEqual(late_watch['valid_until_utc'], '2026-11-22T06:00:00+00:00')
        self.assertEqual(late_watch['systems'], [])
        self.assertEqual(late_watch['ifs_cyclone_tracks'], watch['ifs_cyclone_tracks'])
        if stalled:
            for stream in stalled:
                name=ifs.SOURCE_PREFIX+stream
                rec=official[name]
                self.assertEqual(rec,raw['sources'][name])
                self.assertEqual(rec['status'],'unavailable')
                self.assertEqual(manifest['source_status'][name]['status'],'unavailable')
                self.assertIsNone(rec['model_initialized_at_utc'])
                self.assertIsNone(rec['response']['message_count'])
                self.assertEqual(rec['response']['tracks'],[])
                self.assertTrue(rec['attempts'][0]['attempted'])
                self.assertIn('wall-time budget',rec['attempts'][0]['detail'])
                self.assertFalse(rec['attempts'][-1]['attempted'])
            self.assertEqual(ifs.stream_coverage(watch['ifs_cyclone_tracks'])[1],'incomplete')
            if 'enfo' not in stalled:
                rec=official[ifs.SOURCE_PREFIX+'enfo']
                self.assertEqual(rec['status'],'available')
                self.assertEqual(rec['response']['sha256'],hashlib.sha256(capture(CYCLE,'enfo')).hexdigest())
                self.assertEqual(len(rec['response']['tracks']),16)
                self.assertEqual(watch['ifs_cyclone_tracks']['enfo']['tracks'],rec['response']['tracks'])
            print('FULL COLLECTOR STALL CONTROL',stalled,'seconds',round(collection_elapsed,3),
                  'requests',len(child_requests),'coverage',ifs.stream_coverage(watch['ifs_cyclone_tracks'])[1])
            return
        for stream, count in (('oper', 9), ('enfo', 50)):
            name = ifs.SOURCE_PREFIX + stream
            self.assertEqual(manifest['source_status'][name]['status'], 'available')
            self.assertEqual(official[name], raw['sources'][name])
            self.assertEqual([a['status'] for a in official[name]['attempts'][:2]],
                             ['empty', 'empty'])
            self.assertEqual(official[name]['attempts'][0]['requested_cycle_utc'],
                             CYCLE.replace(hour=6).isoformat())
            normalized = watch['ifs_cyclone_tracks'][stream]
            self.assertEqual((normalized['model'], normalized['message_count']),
                             ('ecmwf_ifs_medium_range', count))
            self.assertEqual(normalized['cycle_utc'], CYCLE.isoformat())
            self.assertEqual(normalized['tracks'], official[name]['response']['tracks'])
            expected_source = 'ecmwf_permanent_archive' if archive_selected and stream == 'enfo' else None
            self.assertEqual(normalized['source'], expected_source)
            self.assertEqual(manifest['source_status'][name]['source'], expected_source)
            self.assertEqual(manifest['source_status'][name]['url'], official[name]['url'])
            self.assertEqual(official[name]['final_url'], official[name]['url'])
            self.assertEqual(manifest['source_status'][name]['final_url'], official[name]['final_url'])
            self.assertEqual(normalized['final_url'], official[name]['final_url'])
            self.assertFalse({'04P', '12E'} & {s['storm_id'] for s in normalized['tracks']})
        ensemble = watch['ifs_cyclone_tracks']['enfo']['tracks']
        self.assertEqual(len(watch['ifs_cyclone_tracks']['oper']['tracks']), 1)
        self.assertEqual(len(ensemble), 16)
        self.assertIn('70C', {s['storm_id'] for s in ensemble})
        regional_storm = next(s for s in ensemble if s['storm_id'] == '70W')
        self.assertEqual(len(regional_storm['members']), 49)
        self.assertTrue(any(point(m, 0)['latitude'] is None for m in regional_storm['members']))
        self.assertIn('中期IFS BUFR', _ecmwf_analysis(watch))
        self.assertIn('IFS BUFR enfo 2026-11-21T00:00:00Z', _ecmwf_values(watch))
        self.assertEqual('ECMWF恒久アーカイブ' in _ecmwf_values(watch), archive_selected)
        self.assertEqual(build_validation(raw, calculated)['hazards']['cyclone_verification']['status'],
                         'caution')
