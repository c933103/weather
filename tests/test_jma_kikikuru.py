import datetime as dt
from io import BytesIO
from pathlib import Path
import tempfile
import json
import sys
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import jma_kikikuru as jma
import read_kikikuru as reader


def png(colour):
    output = BytesIO()
    Image.new('RGBA', (256, 256), colour).save(output, format='PNG')
    return output.getvalue()


class InundationDisplayTests(unittest.TestCase):
    at = dt.datetime(2026, 12, 1, 20, 45, tzinfo=dt.timezone.utc)
    date = '2026-12-02'

    def fetch(self, url):
        if url == jma.INDEX:
            return json.dumps([
                dict(basetime=stamp, validtime=stamp, member=member, elements=['inund'])
                for stamp, member in (('20261201205000', 'immed0'),
                                      ('20261201203000', 'immed1'),
                                      ('20261201202000', 'none'))
            ]).encode()
        if '/20261201203000/immed1/20261201203000/surf/inund/10/' not in url:
            self.fail(f'unexpected request: {url}')
        if url.endswith('/909/403.png'):
            return png((170, 0, 170, 255))
        if url.endswith('/893/407.png'):
            return png((255, 255, 255, 0))
        self.fail(f'unexpected tile: {url}')

    def test_current_map_records_one_shaded_and_one_unshaded_location(self):
        record = jma.collect_display(self.at, self.fetch)
        self.assertEqual(record['target_date_jst'], self.date)
        self.assertEqual(record['analysis_at_utc'], '2026-12-01T20:30:00+00:00')
        self.assertEqual(record['cities']['tokyo_minato']['category'], '危険')
        self.assertEqual(record['cities']['takamatsu']['status'], 'unshaded')
        self.assertNotIn('category', record['cities']['takamatsu'])
        morning = self.at + dt.timedelta(minutes=15)
        self.assertEqual(jma.fresh_snapshot(record, self.date, morning), record)
        with self.assertRaisesRegex(ValueError, 'expired'):
            jma.fresh_snapshot(record, self.date, morning + dt.timedelta(minutes=30))

    def test_a_bad_tile_is_unavailable_without_discarding_other_point(self):
        def partial(url):
            return b'error page' if url.endswith('/893/407.png') else self.fetch(url)

        record = jma.collect_display(self.at, partial)
        self.assertEqual(record['cities']['tokyo_minato']['status'], 'shaded')
        self.assertEqual(record['cities']['takamatsu']['status'], 'unavailable')

    def test_morning_publication_requires_at_least_one_qualified_point(self):
        def stale(url):
            self.assertEqual(url, jma.INDEX)
            return json.dumps([dict(basetime='20261201180000',
                                    validtime='20261201180000',
                                    member='immed0', elements=['inund'])]).encode()

        def tiles_unavailable(url):
            if url == jma.INDEX:
                return self.fetch(url)
            raise OSError('no tile')

        def one_unavailable(url):
            return (b'not a PNG' if url.endswith('/893/407.png') else self.fetch(url))

        for fetch, want, statuses in (
            (stale, False, ()), (tiles_unavailable, False, ()),
            (one_unavailable, True, ('shaded', 'unavailable')),
            (self.fetch, True, ('shaded', 'unshaded')),
        ):
            with self.subTest(fetch=fetch.__name__), tempfile.TemporaryDirectory() as tmp:
                out = Path(tmp) / 'jma.json'
                collect = jma.collect_display
                with (patch.object(jma, 'dt', wraps=dt) as clock,
                      patch.object(jma, 'collect_display', lambda at: collect(at, fetch)),
                      patch.object(sys, 'argv', ['jma_kikikuru.py', '--morning', '--out', str(out)]),
                      patch('builtins.print')):
                    clock.datetime.now.return_value = self.at
                    jma.main()
                self.assertEqual(out.is_file(), want)
                if want:
                    cities = json.loads(out.read_bytes())['cities']
                    self.assertEqual(tuple(cities[k]['status'] for k in jma.CITY_KEYS), statuses)

    def test_morning_collector_does_not_publish_after_acquisition_crosses_cutoff(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / 'jma.json'
            started = self.at + dt.timedelta(minutes=14,seconds=59)
            completed = started + dt.timedelta(seconds=2)
            record = jma.collect_display(self.at, self.fetch)
            with (patch.object(jma, 'dt', wraps=dt) as clock,
                  patch.object(jma, 'collect_display', return_value=record),
                  patch.object(sys, 'argv', ['jma_kikikuru.py', '--morning', '--out', str(out)]),
                  patch('builtins.print')):
                clock.datetime.now.side_effect = (started, completed)
                jma.main()
            self.assertFalse(out.exists())

    def test_morning_collector_skips_at_six_without_leaving_a_snapshot(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / 'jma.json'
            with (patch.object(jma, 'dt', wraps=dt) as clock,
                  patch.object(jma, 'collect_display') as collect,
                  patch.object(sys, 'argv', ['jma_kikikuru.py', '--morning', '--out', str(out)]),
                  patch('builtins.print')):
                clock.datetime.now.return_value = self.at + dt.timedelta(minutes=15)
                jma.main()
            collect.assert_not_called()
            self.assertFalse(out.exists())


def recorded_point(key, stamp, status='unshaded', **extra):
    _, lat, lon, _ = jma.CITIES[key]
    x, y, _ = jma.tile_location(lat, lon)
    return dict(status=status, coordinates=[lat, lon],
                tile_url=f'{jma.ROOT}/{stamp}/immed0/{stamp}/surf/inund/{jma.ZOOM}/{x}/{y}.png',
                **extra)


class ReportIntakeTests(unittest.TestCase):
    at = dt.datetime(2026, 12, 2, 21, 0, tzinfo=dt.timezone.utc)
    day = '2026-12-03'
    repository = 'c933103/weather'
    commit = 'a' * 40
    ref_url = f'https://api.github.com/repos/{repository}/git/ref/heads/data-kikikuru'
    data_url = f'https://raw.githubusercontent.com/{repository}/{commit}/jma_inundation_current.json'

    def setUp(self):
        self.record = {
            'schema': jma.SCHEMA, 'target_date_jst': self.day,
            'analysis_at_utc': '2026-12-02T20:40:00+00:00',
            'collected_at_utc': '2026-12-02T20:45:00+00:00',
            'cities': {
                'tokyo_minato': recorded_point('tokyo_minato', '20261202204000',
                                              'shaded', category='警戒'),
                'takamatsu': recorded_point('takamatsu', '20261202204000'),
            },
        }

    def read(self, response, *, fallback=False):
        with patch.object(reader, 'fetch_json', side_effect=response) as fetch:
            result = reader.read_display(self.repository, self.day, self.at, live_fallback=fallback)
        expected = [self.ref_url] if isinstance(response[0], Exception) else [self.ref_url, self.data_url]
        self.assertEqual([call.args[0] for call in fetch.call_args_list], expected)
        return result

    def test_fresh_shaded_and_unshaded_use_the_pinned_snapshot(self):
        with patch.object(reader, 'collect_display') as collect:
            result = self.read([{'object': {'sha': self.commit}}, self.record], fallback=True)
        collect.assert_not_called()
        tokyo, takamatsu = result['cities'].values()
        self.assertEqual(tokyo['report_ja'], '東京港区（指定地点）警戒（05:40 JST解析）')
        self.assertEqual(tokyo['data_commit'], self.commit)
        self.assertEqual(takamatsu['report_ja'], '高松（指定地点）危険度の着色表示なし（05:40 JST解析）')
        self.assertNotIn('category', takamatsu)

    def test_expired_wrong_date_future_and_missing_publish_as_unavailable(self):
        ref = {'object': {'sha': self.commit}}
        for responses in (
            [ref, dict(self.record, analysis_at_utc='2026-12-02T20:00:00+00:00')],
            [ref, dict(self.record, target_date_jst='2026-12-02')],
            [ref, dict(self.record, collected_at_utc='2026-12-02T21:00:01+00:00')],
            [HTTPError(self.ref_url, 404, 'Not Found', {}, None)],
            [ref, HTTPError(self.data_url, 404, 'Not Found', {}, None)],
        ):
            with self.subTest(responses=responses):
                result = self.read(responses)
                self.assertIn('published_error', result)
                for point in result['cities'].values():
                    self.assertEqual(point['status'], 'unavailable')
                    self.assertIn('取得不可', point['report_ja'])
                    self.assertNotIn('data_commit', point)

    def test_partial_keeps_healthy_point_when_direct_read_fails(self):
        for takamatsu in (None, {'status': 'unavailable', 'reason': 'HTTP 404'},
                          {'status': 'shaded', 'category': 'unknown'}):
            with self.subTest(takamatsu=takamatsu):
                if takamatsu is None:
                    self.record['cities'].pop('takamatsu')
                else:
                    self.record['cities']['takamatsu'] = takamatsu
                with patch.object(reader, 'collect_display', side_effect=OSError('JMA timeout')) as collect:
                    result = self.read([{'object': {'sha': self.commit}}, self.record], fallback=True)
                collect.assert_called_once_with(self.at, cities=['takamatsu'])
                self.assertEqual(result['cities']['tokyo_minato']['data_commit'], self.commit)
                self.assertEqual(result['cities']['takamatsu']['status'], 'unavailable')
                self.assertEqual(result['direct_error'], 'JMA timeout')

    def test_partial_recovery_labels_each_point_source_and_its_analysis_time(self):
        direct = dict(self.record, analysis_at_utc='2026-12-02T20:50:00+00:00',
                      collected_at_utc=self.at.isoformat(),
                      cities={'takamatsu': recorded_point('takamatsu', '20261202205000')})
        self.record['cities'].pop('takamatsu')
        with patch.object(reader, 'collect_display', return_value=direct) as collect:
            result = self.read([{'object': {'sha': self.commit}}, self.record], fallback=True)
        collect.assert_called_once_with(self.at, cities=['takamatsu'])
        tokyo, takamatsu = result['cities'].values()
        self.assertEqual(tokyo['route'], 'github_sidecar')
        self.assertIn('05:40 JST', tokyo['report_ja'])
        self.assertEqual(takamatsu['route'], 'jma_direct')
        self.assertIn('05:50 JST', takamatsu['report_ja'])
        self.assertNotIn('data_commit', takamatsu)
        self.assertEqual(result['direct_snapshot'], direct)

    def test_crosswired_location_or_analysis_is_unavailable_not_a_shaded_claim(self):
        tokyo = self.record['cities']['tokyo_minato']
        wrong_location = recorded_point('takamatsu', '20261202204000', 'shaded', category='警戒')
        wrong_tile = dict(tokyo, tile_url=wrong_location['tile_url'])
        stale_tile = dict(tokyo, tile_url=tokyo['tile_url'].replace('20261202204000', '20261202203000'))
        invalid_host = dict(tokyo, tile_url=tokyo['tile_url'].replace('www.jma.go.jp', 'example.invalid'))
        missing_metadata = {'status': 'shaded', 'category': '警戒'}
        for wrong in (wrong_location, wrong_tile, stale_tile, invalid_host, missing_metadata):
            with self.subTest(wrong=wrong):
                self.record['cities']['tokyo_minato'] = wrong
                result = self.read([{'object': {'sha': self.commit}}, self.record])
                self.assertEqual(result['cities']['tokyo_minato']['status'], 'unavailable')
                self.assertNotIn('category', result['cities']['tokyo_minato'])
                self.assertEqual(result['cities']['takamatsu']['status'], 'unshaded')

    def test_direct_fallback_reports_only_validated_point_records(self):
        invalid = recorded_point('tokyo_minato', '20261202205000', 'shaded', category='危険')
        direct = dict(self.record, analysis_at_utc='2026-12-02T20:50:00+00:00',
                      collected_at_utc=self.at.isoformat(), cities={'takamatsu': invalid})
        self.record['cities'].pop('takamatsu')
        with patch.object(reader, 'collect_display', return_value=direct):
            result = self.read([{'object': {'sha': self.commit}}, self.record], fallback=True)
        self.assertEqual(result['cities']['takamatsu']['status'], 'unavailable')
        self.assertNotIn('category', result['cities']['takamatsu'])
        self.assertEqual(result['cities']['tokyo_minato']['status'], 'shaded')
        self.assertEqual(result['direct_snapshot']['cities']['takamatsu']['status'], 'unavailable')

    def test_direct_fallback_records_its_own_actual_start_and_finish(self):
        start = self.at + dt.timedelta(seconds=8)
        done = start + dt.timedelta(seconds=3)
        direct = dict(self.record, analysis_at_utc='2026-12-02T20:50:00+00:00',
                      collected_at_utc=start.isoformat(),
                      cities={'takamatsu': recorded_point('takamatsu', '20261202205000')})
        self.record['cities'].pop('takamatsu')
        with (patch.object(reader, 'fetch_json', side_effect=[{'object': {'sha': self.commit}}, self.record]),
              patch.object(reader, 'collect_display', return_value=direct) as collect):
            times = iter((start, done))
            result = reader.read_display(self.repository, self.day, self.at, live_fallback=True, clock=lambda:next(times))
        collect.assert_called_once_with(start, cities=['takamatsu'])
        self.assertEqual(result['cities']['takamatsu']['collected_at_utc'], start.isoformat())
        self.assertEqual(result['cities']['takamatsu']['collection_completed_at_utc'], done.isoformat())
        self.assertEqual(result['cities']['takamatsu']['collection_timing_status'], 'completed_recorded')

    def test_direct_recovery_never_reads_cross_date(self):
        at = self.at.replace(hour=14, minute=59, second=59)
        with (patch.object(reader, 'fetch_json', side_effect=OSError('failed')),
              patch.object(reader, 'collect_display') as collect):
            result = reader.read_display(self.repository, '2026-12-02', at, live_fallback=True,
                                         clock=lambda: at+dt.timedelta(seconds=1))
        collect.assert_not_called()
        self.assertIn('outside the edition date', result['direct_error'])
        self.assertEqual(result['cities']['takamatsu']['source_receipt_status'],'not_applicable')

    def test_connector_snapshot_uses_same_validation_without_a_new_ref_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            snapshot = Path(tmp) / 'snapshot.json'
            snapshot.write_text(json.dumps(self.record), encoding='utf-8')
            out = Path(tmp) / 'intake' / 'jma.json'
            with (patch.object(reader, 'fetch_json') as fetch,
                  patch.object(reader, 'dt', wraps=dt) as clock,
                  patch.object(sys, 'argv', ['read_kikikuru.py', '--target-date-jst', self.day,
                                             '--snapshot', str(snapshot), '--data-commit', self.commit,
                                             '--out', str(out)])):
                clock.datetime.now.return_value = self.at
                reader.main()
            fetch.assert_not_called()
            result = json.loads(out.read_bytes())
            self.assertEqual(result['cities']['tokyo_minato']['data_commit'], self.commit)


if __name__ == '__main__':
    unittest.main()
