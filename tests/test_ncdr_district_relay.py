"""Offline Weather #23 replay through collection, the official bundle and Table 2."""
from contextlib import redirect_stdout
from datetime import timedelta
from http.client import IncompleteRead
import io
import json
from pathlib import Path
import sys
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from collect import collect_wra_sources, compact_official
from compute import compute_bundle
import ncdr_river_relay as relay
from ncdr_river_relay import ACTIVE, DISTRICT_KEY as D, SOURCE_KEY as R
from qualify_ncdr_wra import ROOT, SENDER, clock, parse_cap
from render_tables import render_tables
import test_ncdr_wra_qualification as fixtures

flood = fixtures.fixture
river = fixtures.TestHighWater().river
RESERVOIR = ROOT + '/Capstorage/WRA/2026/ReservoirDis/WRA_ReservoirDis_20260604110000_0000.cap'
KML = {'ok': True, 'response': '<kml><Folder><name>目前無淹水警示</name></Folder></kml>'}


def at(hms):
    return clock(fixtures.T + hms + '+08:00')


def taipei_cell(raw, calc):
    _, table = render_tables(raw, calc)
    row = next(line for line in table.splitlines() if line.startswith('| 特記 |'))
    _, _, hk, taipei, tokyo, takamatsu, _ = row.split('|')
    assert '淹水' not in hk + tokyo + takamatsu
    return taipei


class TestDistrictRelay(unittest.TestCase):
    def setUp(self):
        self.now = at('13:20:00')
        self.original = flood(11)
        self.update = flood(12, mode='Update', prior=parse_cap(*self.original)['key'], code='6300800')
        self.cancel = flood(13, mode='Cancel', prior=parse_cap(*self.update)['key'], code='6300800')

    def capture(self, *pairs, stamp=None, errors=None, enabled=True, cap_time=None, hook=None):
        docs = {url: body for body, url in pairs}
        links = ''.join(f'<entry><link rel="alternate" href="{url}"/></entry>' for _, url in pairs)
        updated = (stamp or self.now).isoformat()
        atom = (f'<feed xmlns="http://www.w3.org/2005/Atom"><updated>{updated}</updated>'
                f'{links}</feed>').encode()
        attempts = []

        def get(url, *, high_water, is_cap=False, **kwargs):
            attempts.append(url)
            if url == ACTIVE:
                self.assertFalse(is_cap)
                return atom, {'fetched_utc': self.now.isoformat(), 'http_age_seconds': 3, 'cookie': 'private'}
            self.assertTrue(is_cap)
            self.assertEqual(high_water, '/highWater/' in url)
            if hook:
                hook(url)
            if url in (errors or {}):
                raise errors[url]
            return docs[url], {'fetched_utc': (cap_time or self.now).isoformat()}

        sources = {'wra/inundation_warning': KML, 'wra/river_level_warning': {'ok': False}}
        with (patch.object(relay, 'get', side_effect=get),
              patch.object(relay, 'DISTRICT_QUALIFIED', enabled), redirect_stdout(io.StringIO())):
            collect_wra_sources(sources)
        self.assertEqual(attempts.count(ACTIVE), 1)
        self.assertEqual(attempts[0], ACTIVE)
        self.assertNotIn('private', json.dumps(sources))
        self.calls = attempts[1:]
        return sources

    def report(self, sources, *, edition=None, begin=None, enabled=True):
        start = edition or self.now
        raw = {'cities': {}, 'quality': {}, 'target_date_jst': start.date().isoformat(),
               'collection_utc': (begin or self.now).isoformat(), 'window_start_utc': start.isoformat(),
               'window_end_utc': (start + timedelta(days=1)).isoformat(),
               'sources': json.loads(json.dumps(compact_official(sources)))}
        with patch.object(relay, 'DISTRICT_QUALIFIED', enabled):
            calc = compute_bundle(raw)
            city = calc['official_hazards']['cities']['taipei']
            cell = taipei_cell(raw, calc)
        self.assertNotIn('警報なし', cell)
        self.assertNotIn('警戒なし', cell)
        self.assertIn('未検証', cell)
        self.last = raw, calc
        return city['urban_inundation'], city['river_level'], cell

    def test_default_gate_blocks_intake_raw_replay_and_precomputed_table(self):
        self.assertIs(relay.DISTRICT_QUALIFIED, False)
        baseline = self.capture(self.original, river(11), enabled=False)
        self.assertNotIn(D, baseline)
        self.assertEqual(self.calls, [river(11)[1]])
        mixed = self.capture(self.original, river(11))
        self.assertEqual(mixed[R], baseline[R])
        self.report(mixed)
        self.assertNotIn('淹水二級', taipei_cell(*self.last))
        urban, water, cell = self.report(mixed, enabled=False)
        self.assertEqual(urban, {'status': 'unassessed', 'warnings': []})
        self.assertEqual(len(water['warnings']), 1)
        self.assertIn('淹水情報未検証', cell)
        self.assertIn('河川水位三級警戒', cell)

    def test_one_immutable_capture_mixed_products_no_numerical_rows(self):
        sources = self.capture(self.original, river(11), self.original, (b'', RESERVOIR),
                               cap_time=at('13:20:03'))
        self.assertCountEqual(self.calls, [self.original[1], river(11)[1]])
        self.assertIs(sources[R]['response']['feed_xml'], sources[D]['response']['feed_xml'])
        self.assertEqual(sources[R]['fetched_at_utc'], sources[D]['fetched_at_utc'])
        urban, water, cell = self.report(sources)
        self.assertEqual((urban['status'], water['status']), ('caution', 'caution'))
        self.assertEqual(urban['relay_state'], 'taipei_warning_verified')
        row, = urban['warnings']
        self.assertEqual((row['geocode'], row['source'], row['source_url']),
                         ('6300600', D, self.original[1]))
        self.assertEqual(row['detail'], 'conditional inundation warning')
        self.assertEqual(clock(row['atom_fetched_at_utc']), self.now)
        self.assertEqual(clock(row['source_fetched_at_utc']), at('13:20:03'))
        self.assertEqual(clock(row['valid_at_utc']), at('13:20:03'))
        self.assertEqual(clock(row['effective_utc']), at('11:15:00'))
        self.assertEqual(clock(row['valid_to_utc']), at('14:15:00'))
        for text in ('臺北市大同區 淹水二級警戒', '条件付き', '水利署CAP・NCDR中継', self.original[1],
                     '台北時間 2026-06-04 11:15:00～2026-06-04 14:15:00',
                     '淹水警戒の網羅性未検証', '河川水位三級警戒（NCDR中継）'):
            self.assertIn(text, cell)
        raw, calc = self.last
        self.assertEqual(calc['official_hazards']['regional']['wra_urban_inundation']['primary_status'],
                         'unassessed')
        with patch.object(relay, 'DISTRICT_QUALIFIED', True):
            swapped = {'Takamatsu': {'key': 'taipei'}, 'Taipei': {'key': 'takamatsu'}}
            self.assertEqual(taipei_cell(dict(raw, cities=swapped), calc), cell)

    def test_stale_and_future_feed_reject_both_before_cap_io(self):
        for delta in (-3601, 301):
            with self.subTest(delta=delta):
                sources = self.capture(self.original, river(11), stamp=self.now + timedelta(seconds=delta))
                self.assertFalse(self.calls)
                for key in (R, D):
                    self.assertIsNone(sources[key]['response'])
                    self.assertIn('freshness outside window', sources[key]['error']['message'])
                    self.assertEqual(sources[key]['transport_receipt'], {'http_age_seconds': 3})
                urban, water, cell = self.report(sources)
                self.assertEqual(urban['relay_state'], 'unassessed')
                self.assertFalse(water['warnings'])
                self.assertIn('淹水情報未検証', cell)

    def test_overflow_either_way_never_truncates(self):
        for product, key, other in ((flood, D, river(11)), (river, R, self.original)):
            with self.subTest(key=key):
                sources = self.capture(other, *(product(h) for h in range(11, 16)))
                self.assertEqual(self.calls, [other[1]])
                self.assertIsNone(sources[key]['response'])
                self.assertIn('retrieval limit exceeded', sources[key]['error']['message'])
                urban, water, _ = self.report(sources)
                self.assertEqual((len(urban['warnings']), len(water['warnings'])),
                                 (0, 1) if key == D else (1, 0))

    def test_full_four_plus_four_reserved_workers(self):
        # Each lane must start two tasks before any one can finish.
        gate = threading.Barrier(4, timeout=3)
        seen = []
        def rendezvous(url):
            seen.append('/highWater/' in url)
            gate.wait()
        pairs = [product(h) for product in (river, flood) for h in range(10, 14)]
        sources = self.capture(*pairs, hook=rendezvous)
        self.assertEqual(seen[:4].count(True), 2)
        self.assertEqual(len(self.calls), 8)
        for key in (R, D):
            self.assertEqual(len(sources[key]['response']['caps']), 4)

    def test_timeout_or_partial_body_discards_only_affected_product(self):
        for key, bad in ((R, river(12)), (D, self.update)):
            for error in (TimeoutError(), IncompleteRead(b'partial')):
                with self.subTest(key=key, error=error):
                    sources = self.capture(river(11), self.original, bad, errors={bad[1]: error})
                    self.assertIsNone(sources[key]['response'])
                    urban, water, _ = self.report(sources)
                    self.assertEqual((len(urban['warnings']), len(water['warnings'])),
                                     (0, 1) if key == D else (1, 0))

    def test_deadline_does_not_wait_for_stalled_product_or_lose_sibling(self):
        release = threading.Event()
        stalled = threading.Event()
        finished = threading.Event()
        def block(url):
            if url == self.original[1]:
                stalled.set()
                release.wait(3)
                finished.set()
        try:
            with patch.object(relay, 'CAP_BUDGET_SECONDS', 0.25):
                sources = self.capture(self.original, river(11), hook=block)
            self.assertTrue(stalled.is_set())
            self.assertFalse(finished.is_set())
            self.assertIn('deadline', sources[D]['error']['message'])
            self.assertIsNone(sources[D]['response'])
            self.assertEqual(len(self.report(sources)[1]['warnings']), 1)
        finally:
            release.set()
            finished.wait(3)

    def test_reference_chain_in_reverse_order(self):
        before = self.capture(self.update, self.original)
        urban, _, cell = self.report(before)
        self.assertEqual([w['geocode'] for w in urban['warnings']], ['6300800'])
        self.assertIn('臺北市文山區', cell)
        self.assertNotIn('大同區', cell)
        after = self.capture(self.cancel, self.original, self.update, river(11))
        urban, water, cell = self.report(after)
        self.assertEqual(urban['relay_state'], 'no_taipei_warning_in_sample')
        self.assertFalse(urban['warnings'])
        self.assertEqual(len(water['warnings']), 1)
        self.assertIn('淹水情報未検証', cell)
        self.assertNotIn('淹水二級', cell)

    def test_report_expiry_freshness_and_late_capture(self):
        sources = self.capture(self.original)
        for hms, count in (('14:14:59', 1), ('14:15:00', 0)):
            urban, _, _ = self.report(sources, edition=at(hms))
            self.assertEqual(len(urban['warnings']), count)
        old = self.capture(self.original, stamp=at('12:30:00'))
        self.assertEqual(self.report(old, edition=at('13:30:01'))[0]['relay_state'], 'unassessed')
        self.assertEqual(self.report(sources, begin=at('11:19:59'))[0]['relay_state'], 'unassessed')
        urban, _, _ = self.report(sources, edition=at('13:00:00'), begin=at('12:50:00'))
        self.assertEqual(clock(urban['warnings'][0]['valid_at_utc']), self.now)
        self.now = at('11:14:59')
        self.assertFalse(self.report(self.capture(self.original))[0]['warnings'])

    def test_empty_reservoir_and_other_county_are_never_an_all_clear(self):
        for pairs in ((), ((b'', RESERVOIR),), (flood(11, code='6500600'),)):
            with self.subTest(pairs=len(pairs)):
                sources = self.capture(*pairs)
                self.assertNotIn(RESERVOIR, self.calls)
                urban, water, cell = self.report(sources)
                self.assertEqual(urban['relay_state'], 'no_taipei_warning_in_sample')
                self.assertEqual(urban['status'], 'unassessed')
                self.assertFalse(urban['warnings'] or water['warnings'])
                self.assertIn('淹水情報未検証', cell)

    def test_wrong_product_issuer_status_scope_and_invalid_payload_fail_closed(self):
        body, url = self.update
        for invalid in (body.replace(b'Flood</value>', b'ReservoirDis</value>'),
                        body.replace(SENDER.encode(), b'untrusted'), body.replace(b'Actual', b'Test'),
                        body.replace(b'Public', b'Private'), body.replace(b'cap:1.2', b'cap:1.1'),
                        b'<?xml version="1.0" encoding="nonsense"?><alert/>',
                        b'bad xml', b'x' * (relay.MAX_CAP_SIZE + 1)):
            with self.subTest(prefix=invalid[:12]):
                sources = self.capture(self.original, (invalid, url), river(11))
                self.assertIsNone(sources[D]['response'])
                urban, water, _ = self.report(sources)
                self.assertEqual(urban['relay_state'], 'unassessed')
                self.assertEqual(len(water['warnings']), 1)

    def test_geography_conflict_keeps_independent_warning_until_exact_cancel(self):
        crossed = flood(11, code='6300400', caption='臺北市中正區')
        valid = flood(12, code='6300800')
        cancel = flood(13, mode='Cancel', prior=parse_cap(*crossed)['key'])
        urban, _, cell = self.report(self.capture(crossed, valid))
        self.assertEqual(urban['relay_state'], 'unassessed_geography')
        self.assertEqual(urban['district_conflict_count'], 1)
        self.assertIn('対象区に未確認情報あり', cell)
        self.assertIn('文山區', cell)
        self.assertNotIn('中正區', cell)
        urban, _, _ = self.report(self.capture(cancel, crossed, valid))
        self.assertEqual(urban['relay_state'], 'taipei_warning_verified')

    def test_missing_or_corrupt_persisted_cap_cannot_resurrect_cancelled_alert(self):
        for damage in ('caps', 'cap_fetched_utc', 'bad_xml', 'wrong_event'):
            with self.subTest(damage=damage):
                sources = self.capture(self.original, self.update, self.cancel, river(11))
                data = sources[D]['response']
                if damage in ('caps', 'cap_fetched_utc'):
                    del data[damage][self.cancel[1]]
                elif damage == 'bad_xml':
                    data['caps'][self.cancel[1]] = '<'
                else:
                    data['caps'][self.cancel[1]] = self.cancel[0].decode().replace(
                        'Flood</value>', 'ReservoirDis</value>')
                urban, water, cell = self.report(sources)
                self.assertFalse(urban['warnings'])
                self.assertEqual(urban['relay_state'], 'unassessed')
                self.assertEqual(len(water['warnings']), 1)
                self.assertNotIn('淹水二級', cell)

    def test_bad_shared_capture_never_fetches_caps_or_keeps_payload(self):
        for data in (b'<feed/>', b'<?xml version="1.0" encoding="nonsense"?><feed/>',
                     b'x' * (relay.MAX_FEED_SIZE + 1)):
            with (self.subTest(size=len(data)), patch.object(relay, 'DISTRICT_QUALIFIED', True),
                  patch.object(relay, 'get', return_value=(data, {'fetched_utc': self.now.isoformat()})) as get):
                sources = relay.collect_wra_relays()
                get.assert_called_once()
                self.assertEqual(get.call_args.kwargs['max_bytes'], relay.MAX_FEED_SIZE)
                for key in (R, D):
                    self.assertFalse(sources[key]['ok'])
                    self.assertIsNone(sources[key]['response'])

    def test_transport_read_bound_and_retry_cutoff(self):
        from qualify_ncdr_wra import get
        with patch('qualify_ncdr_wra.build_opener') as opener:
            response = opener.return_value.open.return_value.__enter__.return_value
            response.headers.get_content_type.return_value = 'application/cap+xml'
            response.status = 200
            response.read.return_value = b'x' * (relay.MAX_CAP_SIZE + 1)
            with self.assertRaisesRegex(ValueError, 'payload too large'):
                get(self.original[1], is_cap=True, max_bytes=relay.MAX_CAP_SIZE)
            response.read.assert_called_once_with(relay.MAX_CAP_SIZE + 1)
        with (patch('qualify_ncdr_wra.build_opener') as opener,
              patch('qualify_ncdr_wra.time.monotonic', return_value=99.5),
              patch('qualify_ncdr_wra.time.sleep') as sleep):
            opener.return_value.open.side_effect = TimeoutError()
            with self.assertRaisesRegex(TimeoutError, 'outside deadline'):
                get(self.original[1], is_cap=True, deadline=100)
            opener.return_value.open.assert_called_once()
            self.assertEqual(opener.return_value.open.call_args.kwargs['timeout'], 0.5)
            sleep.assert_not_called()

    def test_distinct_same_level_district_notices_and_validity_across_midnight(self):
        first, url = self.original
        first = first.replace(b'11:15:00', b'13:19:57').replace(
            b'2026-06-04T14:15:00', b'2026-06-05T00:02:30')
        urban, water, cell = self.report(self.capture((first, url), flood(12, code='6300800')))
        self.assertEqual(len(urban['warnings']), 2)
        self.assertFalse(water['warnings'])
        self.assertEqual(cell.count('淹水二級警戒'), 2)
        self.assertIn('臺北市文山區', cell)
        self.assertIn('臺北市大同區', cell)
        self.assertIn('2026-06-04 13:19:57～2026-06-05 00:02:30', cell)
        self.assertIn('河川水位情報未検証', cell)

    def test_unexpected_optional_adapter_failure_cannot_erase_river(self):
        baseline = self.capture(river(11), enabled=False)
        expected = self.report(baseline, enabled=False)[1]
        sources = self.capture(river(11), self.original, errors={self.original[1]: Exception('private')})
        self.assertEqual(self.report(sources)[1], expected)
        sources = self.capture(river(11), self.original)
        with patch.object(relay, 'taipei_flood_assessment', side_effect=RuntimeError('failure')):
            urban, water, _ = self.report(sources)
        self.assertEqual(water, expected)
        self.assertEqual(urban['relay_state'], 'unassessed')
        self.assertNotIn('district_conflict_count', urban)
