from datetime import timedelta
from http.client import IncompleteRead
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from compute import compute_bundle
from ncdr_river_relay import ACTIVE, SOURCE_KEY, collect_wra_river_relay, positive_taipei_warnings
from official_hazards import summarize
from qualify_ncdr_wra import clock, parse_cap
from render_tables import _tokki_floor, render_tables
import test_ncdr_wra_qualification as qualification

T = qualification.T


class TestRelay(unittest.TestCase):
    def setUp(self):
        self.now = clock(T + '11:15:00+08:00')
        self.raw, self.url = qualification.TestHighWater().river(11)
        self.alert = parse_cap(self.raw, self.url, high_water=True)

    def snapshot(self, *pairs, stamp=None):
        updated = (stamp or self.now).isoformat()
        links = ''.join(f'<entry><link rel="alternate" href="{url}"/></entry>'
                        for _, url in pairs)
        feed = f'<feed xmlns="http://www.w3.org/2005/Atom"><updated>{updated}</updated>{links}</feed>'
        return {'ok': True, 'url': ACTIVE, 'fetched_at_utc': self.now.isoformat(),
                'response': {'feed_xml': feed, 'caps': {url: raw.decode() for raw, url in pairs}}}

    def summary(self, relay, primary=None):
        sources = {SOURCE_KEY: relay, 'wra/river_level_warning': primary}
        return summarize(sources, self.now.isoformat(),
                         (self.now + timedelta(days=1)).isoformat())

    def test_verified_alert_is_positive_only_caution_with_provenance(self):
        relay = self.snapshot((self.raw, self.url))
        row, = positive_taipei_warnings(relay, self.now)
        self.assertEqual((row['level'], row['source'], row['source_url']), ('三', SOURCE_KEY, self.url))
        taipei = self.summary(relay)['cities']['taipei']
        self.assertEqual(taipei['river_level']['status'], 'caution')
        self.assertEqual(taipei['river_level']['warnings'], [row])
        self.assertEqual(taipei['urban_inundation']['status'], 'missing')
        rendered = _tokki_floor({}, {}, taipei)
        self.assertIn('河川水位三級警戒（NCDR中継）', rendered)
        self.assertIn('河川水位警戒の網羅性未検証', rendered)

    def test_quiet_stale_or_wrong_location_never_upgrades_missing(self):
        ob = qualification.TestHighWater().river(11, code='6500600')
        for sample in (self.snapshot(), self.snapshot(ob),
                       self.snapshot((self.raw, self.url), stamp=self.now - timedelta(days=1))):
            with self.subTest(sample=sample):
                self.assertEqual(self.summary(sample)['cities']['taipei']['river_level'],
                                 {'status': 'missing', 'warnings': []})

    def test_complete_link_validation_and_cancellation(self):
        original = (self.raw, self.url)
        cancel = qualification.TestHighWater().river(12, mode='Cancel', prior=self.alert['key'])
        complete = self.snapshot(original, cancel)
        later = clock(T + '12:01:00+08:00')
        complete['fetched_at_utc'] = later.isoformat()
        complete['response']['feed_xml'] = complete['response']['feed_xml'].replace(
            self.now.isoformat(), later.isoformat())
        self.assertEqual(positive_taipei_warnings(complete, later), [])
        primary = {'ok': True, 'response': '<kml><Placemark><name>臺北市 河川水位二級警戒</name></Placemark></kml>'}
        report = summarize({SOURCE_KEY: complete, 'wra/river_level_warning': primary},
                           later.isoformat(), (later + timedelta(days=1)).isoformat())
        self.assertEqual(report['cities']['taipei']['river_level'],
                         {'status': 'unassessed', 'warnings': []})
        del complete['response']['caps'][cancel[1]]
        self.assertEqual(positive_taipei_warnings(complete, later), [])

    def test_placemark_cannot_mask_qualified_relay_or_claim_current_warning(self):
        relay = self.snapshot((self.raw, self.url))
        stale = self.snapshot((self.raw, self.url), stamp=self.now - timedelta(days=1))
        for label in ('臺北市 河川水位二級警戒', '新北市 河川水位二級警戒',
                      '臺北市 河川水位警戒'):
            with self.subTest(label=label):
                primary = {'ok': True, 'fetched_at_utc': self.now.isoformat(),
                           'response': f'<kml><Placemark><name>{label}</name></Placemark></kml>'}
                summary = self.summary(relay, primary)
                river = summary['cities']['taipei']['river_level']
                self.assertEqual(river['status'], 'caution')
                self.assertEqual(river['source'], SOURCE_KEY)
                self.assertEqual([w['level'] for w in river['warnings']], ['三'])
                evidence = summary['regional']['wra_river_level']['unverified_observations']
                self.assertEqual([x['name'] for x in evidence], [label])
                self.assertNotIn('二級', _tokki_floor({}, {}, summary['cities']['taipei']))
                for unavailable in (None, stale, self.snapshot()):
                    self.assertEqual(self.summary(unavailable, primary)['cities']['taipei']['river_level'],
                                     {'status': 'unassessed', 'warnings': []})

    def test_undated_empty_primary_does_not_mask_fresh_relay_positive(self):
        primary = {'ok': True, 'response': '<kml><Folder><name>目前無水位警示</name></Folder></kml>'}
        no_relay = self.summary(self.snapshot(), primary)['cities']['taipei']['river_level']
        self.assertEqual(no_relay, {'status': 'unassessed', 'warnings': []})
        relay = self.snapshot((self.raw, self.url))
        actual = self.summary(relay, primary)['cities']['taipei']['river_level']
        self.assertEqual(actual['status'], 'caution')
        self.assertEqual(actual['source'], SOURCE_KEY)
        self.assertEqual([w['level'] for w in actual['warnings']], ['三'])

    def test_compute_and_render_relay_as_of_report_or_later_acquisition(self):
        original = (self.raw, self.url)
        cancel = qualification.TestHighWater().river(12, mode='Cancel', prior=self.alert['key'])
        later_alert = qualification.TestHighWater().river(12)
        other = qualification.TestHighWater().river(11, code='6500600')

        def at(hm):
            return clock(T + hm + ':00+08:00')

        cases = (
            # Name, collection start, capture, edition, feed timestamp, CAPs, alert count.
            ('captured cancel', '11:50', '12:03', '12:10', '12:03', (original, cancel), 0),
            ('reversed CAP order', '11:50', '12:03', '12:10', '12:03', (cancel, original), 0),
            ('cancel in late capture', '11:40', '12:03', '11:55', '12:03', (original, cancel), 0),
            ('cancel absent from capture', '11:50', '11:59', '12:10', '11:59', (original,), 1),
            ('other city', '11:50', '12:03', '12:10', '12:03', (other,), 0),
            ('capture too late for collection', '09:45', '12:03', '12:10', '12:03', (original,), 0),
            ('producer aged out by edition', '11:50', '12:03', '12:10', '11:04', (original,), 0),
            ('expires at edition', '13:45', '14:05', '14:15', '14:05', (original,), 0),
            ('new after collection begins', '11:50', '12:09', '12:15', '12:09', (later_alert,), 1),
            ('positive late capture', '11:50', '12:09', '12:05', '12:09', (original,), 1),
        )
        for case, begin, fetched, edition, updated, caps, count in cases:
            with self.subTest(case=case):
                self.now = at(fetched)
                start = at(edition)
                raw = {
                    'cities': {}, 'quality': {}, 'target_date_jst': start.date().isoformat(),
                    'collection_utc': at(begin).isoformat(),
                    'window_start_utc': start.isoformat(),
                    'window_end_utc': (start + timedelta(days=1)).isoformat(),
                    'sources': {SOURCE_KEY: self.snapshot(*caps, stamp=at(updated))},
                }
                city = compute_bundle(raw)['official_hazards']['cities']['taipei']
                river = city['river_level']
                self.assertEqual(len(river['warnings']), count)
                rendered = _tokki_floor({}, {}, city)
                self.assertEqual('河川水位三級警戒（NCDR中継）' in rendered, bool(count))
                self.assertNotIn('警報なし', rendered)
                if count:
                    row = river['warnings'][0]
                    self.assertEqual(river['status'], 'caution')
                    self.assertEqual(clock(row['valid_at_utc']), max(at(begin), self.now, start))
                    self.assertEqual(clock(row['source_fetched_at_utc']), self.now)

    def test_report_keeps_taipei_warning_independent_of_numerical_city_rows(self):
        start = self.now + timedelta(minutes=5)
        relay = self.snapshot((self.raw, self.url))
        raw = {
            'target_date_jst': start.date().isoformat(),
            'collection_utc': self.now.isoformat(),
            'window_start_utc': start.isoformat(),
            'window_end_utc': (start + timedelta(days=1)).isoformat(),
            'quality': {},
            'sources': {SOURCE_KEY: relay},
            'cities': {},
        }
        calculated = compute_bundle(raw)
        self.assertEqual(calculated['official_hazards']['cities']['taipei']
                         ['river_level']['status'], 'caution')
        for rows in ({}, {'Taipei': {'key': 'taipei'}},
                     {'Takamatsu': {'key': 'taipei'}, 'Taipei': {'key': 'takamatsu'}}):
            with self.subTest(rows=rows):
                formatted_raw = dict(raw, cities=rows)
                _, table = render_tables(formatted_raw, calculated)
                tokki = next(x for x in table.splitlines() if x.startswith('| 特記 |'))
                _, label, hk, taipei, tokyo, takamatsu, _ = tokki.split('|')
                self.assertIn('河川水位三級警戒（NCDR中継）', taipei)
                self.assertIn('河川水位警戒の網羅性未検証', taipei)
                self.assertNotIn('河川水位三級警戒', hk + tokyo + takamatsu)

    def test_fetches_only_safe_bounded_relay_and_never_archive(self):
        snap = self.snapshot((self.raw, self.url))
        stamp = {'fetched_utc': snap['fetched_at_utc']}
        with patch('ncdr_river_relay.get', side_effect=[(snap['response']['feed_xml'].encode(), stamp),
                                                       (self.raw, stamp)]) as get:
            result = collect_wra_river_relay()
        self.assertEqual(result['response'], snap['response'])
        self.assertEqual([c.args[0] for c in get.call_args_list], [ACTIVE, self.url])
        self.assertTrue(all(c.kwargs['socket_timeout'] == 8 and c.kwargs['max_backoff'] == 10
                            for c in get.call_args_list))

    def test_partial_feed_or_cap_transport_failure_stays_unavailable(self):
        snap = self.snapshot((self.raw, self.url))
        stamp = {'fetched_utc': snap['fetched_at_utc']}
        feed = (snap['response']['feed_xml'].encode(), stamp)
        for exc in (ConnectionResetError('fixture reset'), IncompleteRead(b'', 4)):
            for outcomes in ([exc], [feed, exc]):
                with self.subTest(exc=type(exc), phase=len(outcomes)):
                    with patch('ncdr_river_relay.get', side_effect=outcomes):
                        result = collect_wra_river_relay()
                    self.assertFalse(result['ok'])
                    self.assertIsNone(result['response'])
                    self.assertEqual(result['error']['code'], 'NCDR_RIVER_NOT_QUALIFIED')

    def test_rejection_distinguishes_feed_freshness_from_bounded_fanout(self):
        # No CAP retrieval or positive result on any rejected feed, including
        # when both conditions apply. Numeric observations survive in the
        # error object retained by the manifest without storing failed XML.
        # Construct valid distinct archive identifiers independent of clock.
        urls = [ACTIVE.rsplit("/webapi/", 1)[0] +
                f"/Capstorage/WRA/2026/highWater/WRA_WaterLevelWarn_2026102311{i:02d}00_0000.cap"
                for i in range(5)]
        for n, delta, expected in (
                (1, timedelta(hours=-2), ("freshness outside window",)),
                (1, timedelta(minutes=6), ("freshness outside window",)),
                (5, timedelta(), ("retrieval limit exceeded",)),
                (5, timedelta(hours=-2), ("freshness outside window", "retrieval limit exceeded"))):
            with self.subTest(n=n, delta=delta):
                snap = self.snapshot(*[(self.raw, url) for url in urls[:n]], stamp=self.now + delta)
                stamp = {"fetched_utc": snap["fetched_at_utc"],
                         "http_date_utc": self.now.isoformat(), "http_age_seconds": 0,
                         "unrelated_header": "not-to-retain"}
                with patch("ncdr_river_relay.get", return_value=(snap["response"]["feed_xml"].encode(), stamp)) as get:
                    result = collect_wra_river_relay()
                self.assertEqual(get.call_count, 1)
                self.assertEqual(result["transport_receipt"],
                                 {"http_date_utc": self.now.isoformat(), "http_age_seconds": 0})
                self.assertFalse(result["ok"])
                self.assertIsNone(result["response"])
                self.assertEqual(result["error"]["code"], "NCDR_RIVER_NOT_QUALIFIED")
                message = result["error"]["message"]
                for text in expected:
                    self.assertIn(text, message)
                self.assertIn(f"age_seconds={int(-delta.total_seconds())}", message)
                self.assertIn(f"high_water_caps={n}; limit=4", message)
                self.assertEqual(positive_taipei_warnings(result, self.now), [])
