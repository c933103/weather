"""Verify edition-window tide normalization without credentials or network."""
from copy import deepcopy
import contextlib
import datetime as dt
import io
import hashlib
import json
import tempfile
import time
import urllib.error
from pathlib import Path
import sys
import subprocess
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET
from xml.parsers.expat import ExpatError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import collect

NS = 'urn:cwa:gov:tw:cwacommon:0.1'
START = dt.datetime(2026, 12, 15, 21, tzinfo=collect.UTC)
END = START + dt.timedelta(days=1)
# Read back from the official Tamsui HTML for the Dec 16 edition. The
# enclosing XML is a synthetic fixture based on CWA's public product example,
# not an authenticated response. Adjacent rows exercise window clipping.
ROWS = [
    ('2026-12-16T02:50:00+08:00', '滿潮', (80, 88, 272)),
    ('2026-12-16T09:03:00+08:00', '乾潮', (-114, -105, 78)),
    ('2026-12-16T15:35:00+08:00', '滿潮', (105, 113, 297)),
    ('2026-12-16T21:53:00+08:00', '乾潮', (-81, -72, 111)),
    ('2026-12-17T03:47:00+08:00', '滿潮', (77, 85, 269)),
    ('2026-12-17T05:00:00+08:00', '乾潮', (-70, -60, 122)),
]


def source_tree(rows=ROWS):
    node = ET.fromstring(f'''<cwaopendata xmlns="{NS}">
      <Dataid>F-A0021-001</Dataid><Sent>2026-12-16T00:07:03+08:00</Sent>
      <Resources><Resource><Metadata><Temporal>
      <StartTime>2026-12-16T00:00:00+08:00</StartTime>
      <EndTime>2027-01-16T00:00:00+08:00</EndTime></Temporal>
      <WeatherElements><WeatherElement><TagName>TideHeights</TagName>
      <Units>cm</Units></WeatherElement></WeatherElements></Metadata>
      <Data><TideForecasts><Location><LocationId>65000100</LocationId>
      <TimePeriods/></Location></TideForecasts></Data></Resource></Resources>
      </cwaopendata>''')
    def sub(parent, key, value=None):
        child = ET.SubElement(parent, f'{{{NS}}}{key}')
        if value is not None:
            child.text = str(value)
        return child
    periods = node.find('.//{*}TimePeriods')
    days = {}
    for instant, tide, values in rows:
        day = instant[:10]
        if day not in days:
            days[day] = sub(periods, 'Daily')
            sub(days[day], 'Date', day)
        event = sub(days[day], 'Time')
        sub(event, 'DateTime', instant)
        sub(event, 'Tide', tide)
        for k, v in zip(('AboveTWVD', 'AboveLocalMSL', 'AboveChartDatum'), values):
            field = event.find('{*}TideHeights')
            if field is None:
                field = sub(event, 'TideHeights')
            sub(field, k, v)
    return node


def sources(tree=None):
    if tree is None:
        tree = source_tree()
    return {'cwa/tamsui_tides': {'ok': False, 'http_status': 404},
            'cwa/tide_api': {'ok': True, 'response': ET.tostring(tree, encoding='unicode')},
            'cwa/tamsui_hourly_tide': {'ok': True, 'response': {'chart_data': [{'astron_tide': 8}]}}}


def select(data, start=START, end=END):
    # Replay the exact prior entry path when the selector is absent.
    if hasattr(collect, 'tamsui_extrema'):
        return collect.tamsui_extrema(data, start, end)
    return collect.cwa_tides(data['cwa/tamsui_tides'], start, end)


class TamsuiDatastoreTest(unittest.TestCase):
    def test_conflicting_identity_and_validity_metadata_fail_in_both_orders(self):
        for parent, field, value in (
            ('', 'Dataid', 'F-A9999-999'),
            ('', 'Sent', '2027-01-20T00:00:00+08:00'),
            ('Location', 'LocationId', '65000200'),
            ('Temporal', 'StartTime', '2026-12-17T22:00:00+08:00'),
            ('Temporal', 'EndTime', '2026-12-16T01:00:00+08:00'),
            ('WeatherElement', 'TagName', 'OtherHeights'),
            ('WeatherElement', 'Units', 'm'),
            ('Daily', 'Date', '2026-12-01'),
        ):
            for first in (True, False):
                with self.subTest(field=field, first=first):
                    root = source_tree()
                    where = root.find('.//{*}' + parent) if parent else root
                    duplicate = ET.Element(f'{{{NS}}}{field}')
                    duplicate.text = value
                    where.insert(0 if first else len(where), duplicate)
                    self.assertFalse(select(sources(root))['ready'])

    def test_unrelated_location_metadata_does_not_mask_good_tamsui(self):
        root = source_tree()
        where = root.find('.//{*}TideForecasts')
        other = ET.SubElement(where, f'{{{NS}}}Location')
        for ident in ('65000200', '65000300'):
            ET.SubElement(other, f'{{{NS}}}LocationId').text = ident
        self.assertTrue(select(sources(root))['ready'])

    def test_edition_replays_four_events_across_midnight(self):
        data = sources()
        original = deepcopy(data)
        result = select(data)
        self.assertTrue(result['ready'])
        self.assertEqual(result['event_source'], 'cwa/tide_api')
        self.assertFalse(result['hourly_ready'])
        e = result['events']
        self.assertEqual([row['time'][11:16] for row in e], ['01:03', '07:35', '13:53', '19:47'])
        self.assertEqual([row['kind'] for row in e], ['low', 'high', 'low', 'high'])
        self.assertEqual([(r['height_twvd'], r['height_local_msl'], r['height_chart_datum']) for r in e],
                         [(-114,-105,78),(105,113,297),(-81,-72,111),(77,85,269)])
        self.assertEqual(data, original)

    def test_source_issue_time_with_or_without_xml_declaration(self):
        for prolog in ('', '<?xml version="1.0" encoding="UTF-8"?>\n'):
            with self.subTest(prolog=bool(prolog)):
                data = sources()
                raw = data['cwa/tide_api']
                raw['response'] = prolog + raw['response']
                labelled = collect.source_freshness(raw, START, source_name='cwa/tide_api')
                self.assertEqual(labelled['issued_at_utc'], '2026-12-15T16:07:03+00:00')
                self.assertEqual(labelled['freshness'], {'status': 'current', 'age_hours': 4.88})
                self.assertTrue(select(data)['ready'])

    def test_source_issue_time_rejects_ambiguous_unzoned_or_wrong_product(self):
        for label in ('duplicate', 'wrong product', 'unzoned', 'malformed',
                      'unsuccessful', 'warning envelope', 'entity'):
            with self.subTest(label=label):
                root = source_tree()
                if label == 'duplicate':
                    ET.SubElement(root, f'{{{NS}}}Sent').text = '2026-12-16T01:05:00+08:00'
                elif label == 'wrong product':
                    root.find('{*}Dataid').text = 'W-C0033-001'
                elif label == 'unzoned':
                    root.find('{*}Sent').text = '2026-12-16T00:07:03'
                raw = sources(root)['cwa/tide_api']
                if label == 'malformed':
                    raw['response'] = raw['response'][:-1]
                elif label == 'unsuccessful':
                    raw['ok'] = False
                elif label == 'warning envelope':
                    raw['response'] = ('<?xml version="1.0"?><warning>'
                                       '<updated>2026-12-15T17:00:00Z</updated></warning>')
                elif label == 'entity':
                    raw['response'] = '<!DOCTYPE cwaopendata []>' + raw['response']
                labelled = collect.source_freshness(raw, START, source_name='cwa/tide_api')
                self.assertIsNone(labelled['issued_at_utc'])
                self.assertEqual(labelled['freshness']['status'], 'unverified')
                self.assertFalse(collect.tamsui_extrema({'cwa/tide_api': raw}, START, END)['ready'])

    def test_collector_serializes_tide_provenance_without_overriding_html(self):
        class Response(io.BytesIO):
            status = 200
            headers = {}

        real_datetime = dt.datetime

        class EditionClock(real_datetime):
            @classmethod
            def now(cls, tz=None):
                return START.astimezone(tz) if tz else START.replace(tzinfo=None)

        from test_cwa_public_municipal_mirror import rain

        data = sources()
        data['cwa/tamsui_tides'] = self.html_source(ROWS)

        for html_available in (False, True):
            with self.subTest(html_available=html_available):
                # At the 21Z edition clock this source is about 0.14h or 7.14h old.
                # A mistaken 36-hour global limit would accept the stale control.
                warning_sent = '2026-12-16T04:51:34+08:00' if html_available else '2026-12-15T21:51:34+08:00'
                warning = ('<?xml version="1.0"?>' + rain()['response'].replace(
                    '2023-10-10T03:51:34+08:00', warning_sent))

                def offline_get(req, timeout):
                    url = req.full_url
                    if url == warning_url:
                        return Response(warning.encode())
                    if html_available and url.startswith(self._tamsui_html_url):
                        return Response(data['cwa/tamsui_tides']['response'].encode())
                    raise urllib.error.HTTPError(url, 404, 'fixture', {}, io.BytesIO())

                def offline_file(token, start, end):
                    self.assertEqual(token, 'fixture-only-tide-token')
                    body = data['cwa/tide_api']['response'].encode()
                    xml, count, digest = collect.read_cwa_tide_file(
                        Response(body), time.monotonic() + 2)
                    return {'url': collect.CWA_TIDE_FILE_URL, 'ok': True, 'http_status': 200,
                            'response': xml, 'upstream_bytes': count, 'upstream_sha256': digest}

                with (patch.dict('os.environ', {'CWA_API_KEY': 'fixture-only-tide-token'}),
                      patch('collect.dt.datetime', EditionClock),
                      patch('collect.request_cwa_tide_file', side_effect=offline_file) as file_fetch,
                      tempfile.TemporaryDirectory() as directory,
                      patch('urllib.request.urlopen', side_effect=offline_get),
                      patch('collect.time.sleep'),
                      patch('coastal.collect_coastal', return_value={}),
                      patch('ncdr_river_relay.collect_wra_river_relay',
                            side_effect=ConnectionResetError('offline fixture')),
                      patch('collect.collect_tracks', return_value={'ok': False, 'status': 'unpublished'}),
                      contextlib.redirect_stdout(io.StringIO())):
                    day = dt.date(2026, 12, 16)
                    jobs = collect.build_jobs(day)
                    warning_url = jobs[collect.CWA_PUBLIC_MUNICIPAL_SOURCE][0]
                    self._tamsui_html_url = jobs['cwa/tamsui_tides'][0]
                    out = Path(directory)
                    raw = collect.collect(day, out)
                    manifest_text = (out / 'latest' / 'manifest.json').read_text()
                    manifest = json.loads(manifest_text)

                warning_source = manifest['source_status'][collect.CWA_PUBLIC_MUNICIPAL_SOURCE]
                self.assertEqual(warning_source['freshness']['status'],
                                 'current' if html_available else 'stale')
                self.assertEqual(warning_source['issued_at_utc'],
                                 dt.datetime.fromisoformat(warning_sent).astimezone(collect.UTC).isoformat())
                if html_available:
                    file_fetch.assert_not_called()
                    self.assertNotIn('cwa/tide_api', manifest['source_status'])
                else:
                    file_fetch.assert_called_once()
                    source = manifest['source_status']['cwa/tide_api']
                    self.assertEqual(source['issued_at_utc'], '2026-12-15T16:07:03+00:00')
                    self.assertEqual(source['freshness'], raw['sources']['cwa/tide_api']['freshness'])
                    self.assertEqual(raw['sources']['cwa/tide_api']['upstream_sha256'],
                                     hashlib.sha256(data['cwa/tide_api']['response'].encode()).hexdigest())
                self.assertNotIn('fixture-only-tide-token', json.dumps(raw))
                self.assertNotIn('fixture-only-tide-token', manifest_text)
                taipei = raw['cities']['Taipei']['astronomical_tide']
                self.assertEqual(taipei['event_source'],
                                 'cwa/tamsui_tides' if html_available else 'cwa/tide_api')
                self.assertTrue(taipei['ready'])
                self.assertNotIn('cwa/tide_api: stale source timestamp; not current evidence',
                                 manifest['quality']['reasons'])

    def test_source_freshness_does_not_qualify_the_tide_edition(self):
        root = source_tree()
        root.find('.//{*}LocationId').text = '65000200'
        raw = sources(root)['cwa/tide_api']
        labelled = collect.source_freshness(raw, START, source_name='cwa/tide_api')
        self.assertEqual(labelled['freshness']['status'], 'current')
        self.assertFalse(collect.tamsui_extrema({'cwa/tide_api': labelled}, START, END)['ready'])

    def test_datastore_rejects_ambiguous_event_fields_in_either_order(self):
        for tag in ('DateTime', 'Tide', 'TideHeights',
                    'AboveTWVD', 'AboveLocalMSL', 'AboveChartDatum'):
            for insert_first in (True, False):
                with self.subTest(tag=tag, insert_first=insert_first):
                    root = source_tree()
                    event = root.findall('.//{*}Time')[1]
                    parent = event if tag in ('DateTime', 'Tide', 'TideHeights') else event.find('{*}TideHeights')
                    clone = deepcopy(parent.find(f'{{*}}{tag}'))
                    changes = {'DateTime': '2026-12-16T09:04:00+08:00', 'Tide': '滿潮'}
                    if tag == 'TideHeights':
                        clone.find('{*}AboveLocalMSL').text = '1234'
                    else:
                        clone.text = changes.get(tag, '1234')
                    parent.insert(0 if insert_first else len(parent), clone)
                    self.assertFalse(select(sources(root))['ready'])

    def test_published_coastal_payload_keeps_datum_and_source_separate(self):
        import compute
        tides = select(sources())
        payload = compute.coastal_assessment({
            'astronomical_tide': tides,
            'coastal_forecast': {'datum': 'STOFS model reference only', 'ready': False},
        })
        output = payload['official_tide']
        self.assertEqual(output['events'], tides['events'])
        self.assertEqual(output['datum'], ['TWVD', 'local mean sea level', 'chart datum'])
        self.assertEqual(output['event_source'], 'cwa/tide_api')
        self.assertFalse(output['datum_compatible_with_stofs'])
        self.assertIsNone(payload['exceedance_over_model_tide_m'])
        self.assertNotIn('event_source', compute.coastal_assessment({})['official_tide'])

    def html_source(self, rows):
        body = []
        day = None
        for stamp, kind, heights in rows:
            values = [kind, stamp[11:16], *heights]
            if day != stamp[:10]:
                day = stamp[:10]
                values.insert(0, day[5:].replace('-', '/'))
            body.append('<tr>' + ''.join(f'<td>{v}</td>' for v in values) + '</tr>')
        return {'ok': True, 'response': '<table>' + ''.join(body) + '</table>'}

    def test_qualified_html_wins(self):
        data = sources()
        modified = list(ROWS)
        modified[1] = (*ROWS[1][:2], (-113, -104, 79))
        data['cwa/tamsui_tides'] = self.html_source(modified)
        result = select(data)
        self.assertTrue(result['ready'])
        self.assertEqual(result['event_source'], 'cwa/tamsui_tides')
        self.assertEqual(result['events'][0]['height_twvd'], -113)
        self.assertEqual(len(result['events']), 4)

    def test_datastore_requires_one_fresh_issuance_before_edition_cutoff(self):
        for ago, ready in ((dt.timedelta(hours=36), True),
                           (dt.timedelta(hours=36, seconds=1), False),
                           (dt.timedelta(days=10), False), (dt.timedelta(0), False)):
            with self.subTest(ago=ago):
                root = source_tree()
                root.find('{*}Sent').text = (START - ago).isoformat()
                self.assertEqual(select(sources(root))['ready'], ready)
        for field in ('Sent', 'Dataid'):
            root = source_tree()
            root.append(deepcopy(root.find(f'{{*}}{field}')))
            self.assertFalse(select(sources(root))['ready'])

    def test_three_genuine_extrema_at_report_hour(self):
        # Official district 65000100 issuance at Dec 17 00:07 Taipei.
        rows = [
            ('2026-12-18T04:52:00+08:00', '滿潮', (77, 85, 269)),
            ('2026-12-18T10:57:00+08:00', '乾潮', (-90, -81, 102)),
            ('2026-12-18T17:20:00+08:00', '滿潮', (99, 107, 291)),
            ('2026-12-18T23:46:00+08:00', '乾潮', (-103, -94, 89)),
            ('2026-12-19T06:03:00+08:00', '滿潮', (85, 93, 277)),
        ]
        start = START + dt.timedelta(days=2)
        end = start + dt.timedelta(days=1)
        root = source_tree(rows)
        root.find('{*}Sent').text = '2026-12-17T00:07:03+08:00'
        data = sources(root)
        xml = select(data, start, end)
        data['cwa/tamsui_tides'] = self.html_source(rows)
        html = select(data, start, end)
        self.assertEqual((xml['event_source'], html['event_source']),
                         ('cwa/tide_api', 'cwa/tamsui_tides'))
        self.assertEqual(len(xml['events']), 3)
        self.assertEqual(html['events'], xml['events'])
        self.assertEqual([event['height_local_msl'] for event in xml['events']],
                         [-81, 107, -94])

    def test_incomplete_html_cannot_suppress_fallback(self):
        for missing in ((0,), (1,), (2, 3), (4,), (5,)):
            with self.subTest(missing=missing):
                data = sources()
                data['cwa/tamsui_tides'] = self.html_source(
                    [row for i, row in enumerate(ROWS) if i not in missing])
                result = select(data)
                self.assertEqual(result['event_source'], 'cwa/tide_api')
                self.assertEqual(len(result['events']), 4)

    def test_duplicate_html_witness_or_event_cannot_suppress_fallback(self):
        for i in (0, 1, 5):
            with self.subTest(duplicated=i):
                data = sources()
                data['cwa/tamsui_tides'] = self.html_source((*ROWS[:i], ROWS[i], *ROWS[i:]))
                self.assertEqual(select(data)['event_source'], 'cwa/tide_api')

    def test_missing_xml_event_or_witness_does_not_make_partial_output(self):
        for missing in ((0,), (1,), (2, 3), (4,), (5,)):
            with self.subTest(missing=missing):
                malformed = [row for i, row in enumerate(ROWS) if i not in missing]
                data = sources(source_tree(malformed))
                data['cwa/tamsui_tides'] = self.html_source(malformed)
                result = select(data)
                self.assertEqual((result['ready'], result['events']), (False, []))
                self.assertIsNone(result['event_source'])

    def test_different_town_and_hourly_station_fail_closed(self):
        for value in ('09007010', '1102'):  # preview's real district + reference station
            node = source_tree()
            node.find('.//{*}LocationId').text = value
            self.assertFalse(select(sources(node))['ready'])

    def test_not_a_qualified_response(self):
        for field, value in (
            ('Dataid', 'F-A0021-002'), ('Units', 'm'), ('AboveTWVD', 'NA'),
            ('DateTime','2026-12-16T09:03:00'), ('Sent','2026-12-16T05:01:00+08:00'),
            ('EndTime','2026-12-17T04:59:00+08:00'), ('StartTime','2026-12-16T05:01:00+08:00'),
        ):
            with self.subTest(field=field):
                node = source_tree()
                target = node.findall(f'.//{{*}}{field}')
                index = int(field in ('AboveTWVD', 'DateTime'))
                target[index].text = value
                self.assertFalse(select(sources(node))['ready'])

    def test_missing_report_date_is_not_hidden(self):
        self.assertFalse(select(sources(source_tree(ROWS[:4])))['ready'])

    def test_duplicate_matching_time_collapses_but_conflict_fails(self):
        duplicated = list(ROWS)
        duplicated.insert(2, ROWS[1])
        self.assertEqual(len(select(sources(source_tree(duplicated)))['events']), 4)
        duplicated[2] = (*ROWS[1][:2], (-115, -105, 78))
        self.assertFalse(select(sources(source_tree(duplicated)))['ready'])

    def test_non_tide_response_cannot_become_ready(self):
        for invalid in ({'response': {}}, {'ok': True, 'response': '<broken>'},
                        {'ok': False, 'response': '<ok/>'}, None):
            data = sources()
            data['cwa/tide_api'] = invalid
            self.assertFalse(select(data)['ready'])

    def test_absent_key_does_not_request_or_replace_html(self):
        from unittest.mock import patch
        with patch.dict('os.environ', {}, clear=True):
            jobs = collect.build_jobs(START.date())
        self.assertNotIn('cwa/tide_api', jobs)
        self.assertIn('cwa/tamsui_tides', jobs)
        self.assertIn('cwa/tamsui_hourly_tide', jobs)

    def test_credentialed_job_requests_the_file_envelope(self):
        from unittest.mock import patch
        with patch.dict('os.environ', {'CWA_API_KEY': 'synthetic-fixture-only'}, clear=True):
            url, params, kind = collect.build_jobs(START.date())['cwa/tide_api']
        self.assertEqual(url, 'https://opendata.cwa.gov.tw/fileapi/v1/opendataapi/F-A0021-001')
        self.assertEqual(params, {'Authorization': 'synthetic-fixture-only'})
        self.assertEqual(kind, 'CWA_TIDE_XML')

    def test_official_rest_envelope_cannot_be_used_as_issued_file(self):
        # The observed REST envelope carries dates, but has no product issuance.
        body = ('<dataset><success>true</success><result><resource_id>F-A0021-001'
                '</resource_id></result><records><dataid>F-A0021-001</dataid>'
                '<TideForecasts><Location><LocationId>65000100</LocationId></Location>'
                '</TideForecasts></records></dataset>')
        raw = {'ok': True, 'response': body}
        self.assertFalse(select({'cwa/tide_api': raw})['ready'])
        self.assertIsNone(collect.source_freshness(
            raw, START, source_name='cwa/tide_api')['issued_at_utc'])

    def test_stream_retains_ambiguous_target_for_fail_closed_validation(self):
        root = source_tree()
        place = root.find('.//{*}Location')
        foreign = ET.Element(f'{{{NS}}}LocationId')
        foreign.text = '65000200'
        place.insert(0, foreign)
        xml = ET.tostring(root)
        class Response(io.BytesIO):
            headers = {}
        retained, size, digest = collect.read_cwa_tide_file(Response(xml), time.monotonic() + 2)
        self.assertEqual((size, digest), (len(xml), hashlib.sha256(xml).hexdigest()))
        self.assertIn('65000100', retained)
        self.assertIn('65000200', retained)
        self.assertFalse(select({'cwa/tide_api': {'ok': True, 'response': retained}})['ready'])

    def test_xml_redirect_closes_intermediate_before_following(self):
        from unittest.mock import Mock
        from email.message import Message
        class Clock(dt.datetime):
            @classmethod
            def now(cls, tz=None):
                return (START - dt.timedelta(minutes=30)).astimezone(tz)

        allowed = 'https://' + collect.CWA_FILE_HOST + '/tide.xml?signature=synthetic'
        for status in (301, 302, 303, 307, 308):
            for target in (allowed, 'https://invalid.example/tide.xml',
                           allowed + '&Authorization=fixture-only'):
                with self.subTest(status=status, target=target):
                    body = Mock()
                    body.read.side_effect = AssertionError('intermediate body drained')
                    headers = Message()
                    headers['Location'] = target
                    headers['Content-Length'] = '999999999'
                    calls = []
                    def respond(opener, request, **kwargs):
                        calls.append(request.full_url)
                        if len(calls) == 1:
                            request.timeout = kwargs['timeout']
                            return opener.error('http', request, body, status, 'redirect', headers)
                        self.assertTrue(body.close.called)
                        raise urllib.error.HTTPError(request.full_url, 403, 'denied', {}, io.BytesIO())
                    with (patch('collect.dt.datetime', Clock),
                          patch('urllib.request.OpenerDirector.open', respond),
                          patch('urllib.request.urlopen', side_effect=AssertionError('default opener'))):
                        result = collect._request_cwa_tide_file_inline('fixture-only', START, END)
                    body.close.assert_called_once()
                    body.read.assert_not_called()
                    self.assertEqual(calls[1:], [allowed] if target == allowed else [])
                    self.assertFalse(result['ok'])
                    self.assertNotIn('fixture-only', json.dumps(result))
                    self.assertNotIn('signature=', json.dumps(result))

    def test_file_http_boundary_records_checksum_and_rejects_partial(self):
        real_datetime = dt.datetime
        class EditionClock(real_datetime):
            @classmethod
            def now(cls, tz=None):
                return (START - dt.timedelta(minutes=55)).astimezone(tz)
        body = ET.tostring(source_tree())
        class Response(io.BytesIO):
            headers = {'Content-Length': str(len(body))}
            def __init__(self, status):
                super().__init__(body)
                self.status = status
        for status in (200, 206):
            with (self.subTest(status=status),
                  patch('collect.dt.datetime', EditionClock),
                  patch('urllib.request.OpenerDirector.open', return_value=Response(status)) as request):
                result = collect._request_cwa_tide_file_inline('fixture-only', START, END)
                req = request.call_args.args[0]
                self.assertEqual(collect.urllib.parse.urlsplit(req.full_url).path,
                                 '/fileapi/v1/opendataapi/F-A0021-001')
                self.assertNotIn('fixture-only', json.dumps(result))
                self.assertEqual(result['ok'], status == 200)
                if status == 200:
                    self.assertEqual(result['upstream_sha256'], hashlib.sha256(body).hexdigest())
                    self.assertEqual(result['issued_at_utc'], '2026-12-15T16:07:03+00:00')
                else:
                    self.assertIsNone(result['response'])

    def test_isolated_worker_respects_expired_window_and_hard_timeout(self):
        before = dt.datetime.now(collect.UTC)
        start = before + dt.timedelta(seconds=10)
        with patch('subprocess.run', side_effect=subprocess.TimeoutExpired('worker', 10)) as run:
            result = collect.request_cwa_tide_file('fixture-only', start, start + dt.timedelta(days=1))
            self.assertEqual(result['error']['code'], 'CWA_TIDE_WALL_DEADLINE')
            self.assertNotIn('fixture-only', json.dumps(result))
            self.assertLessEqual(run.call_args.kwargs['timeout'], 10)
            self.assertNotIn('fixture-only', str(run.call_args.args))
        with patch('subprocess.run') as run:
            result = collect.request_cwa_tide_file('fixture-only', before, start)
            self.assertEqual(result['error']['code'], 'CWA_TIDE_EDITION_CLOSED')
            run.assert_not_called()

    def test_stream_rejects_incomplete_or_oversize_file(self):
        class Response(io.BytesIO):
            def __init__(self, body, declared):
                super().__init__(body)
                self.headers = {'Content-Length': str(declared)} if declared is not None else {}
        body = ET.tostring(source_tree())
        for data, declared in ((body[:-6], len(body)), (body[:-6], None),
                               (body, collect.CWA_TIDE_FILE_MAX + 1),
                               (b'<!DOCTYPE tide>' + body, None)):
            with self.subTest(declared=declared):
                with self.assertRaises((ValueError, ExpatError)):
                    collect.read_cwa_tide_file(Response(data, declared), time.monotonic() + 2)


if __name__ == '__main__':
    unittest.main()
