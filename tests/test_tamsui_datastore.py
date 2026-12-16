"""Verify edition-window tide normalization without credentials or network."""
from copy import deepcopy
import datetime as dt
from pathlib import Path
import sys
import unittest
import xml.etree.ElementTree as ET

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

    def test_existing_html_wins(self):
        data = sources()
        data['cwa/tamsui_tides'] = {'ok': True, 'response': '''<table><tr><td>12/16</td><td>乾潮</td><td>09:03</td><td>-113</td><td>-104</td><td>79</td></tr><tr><td>滿潮</td><td>15:35</td><td>105</td><td>113</td><td>297</td></tr></table>'''}
        result = select(data)
        self.assertTrue(result['ready'])
        self.assertEqual(result.get('event_source', 'cwa/tamsui_tides'), 'cwa/tamsui_tides')
        self.assertEqual(result['events'][0]['height_twvd'], -113)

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

    def test_credentialed_job_requests_singular_tamsui_xml(self):
        from unittest.mock import patch
        with patch.dict('os.environ', {'CWA_API_KEY': 'synthetic-fixture-only'}, clear=True):
            url, params, kind = collect.build_jobs(START.date())['cwa/tide_api']
        self.assertTrue(url.endswith('/F-A0021-001'))
        self.assertEqual(params['format'], 'XML')
        self.assertEqual(params['LocationName'], '新北市淡水區')


if __name__ == '__main__':
    unittest.main()
