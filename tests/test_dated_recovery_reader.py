"""Exercise the morning CLI with production-shaped ref, directory and raw responses."""
import datetime as dt
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))

import read_bundle as reader
from dated_recovery import SCHEMA, read_recovery_at_commit

DAY = '2026-12-13'
WHEN = dt.datetime(2026, 12, 12, 21, tzinfo=dt.timezone.utc)
RUN = '20261212T200711Z-dot-0506'
NEWER = '20261212T200801Z-dot-0506'
REF = 'a' * 40
RAW = f'https://raw.githubusercontent.com/c933103/weather/{REF}/'
REF_URL = 'https://api.github.com/repos/c933103/weather/git/ref/heads/data'
DIR = f'https://api.github.com/repos/c933103/weather/contents/recovery/{DAY}?ref={REF}'


def packed(value):
    return json.dumps(value).encode()


def entry(blob):
    return {'bytes': len(blob), 'sha256': hashlib.sha256(blob).hexdigest()}


def item(name, kind='dir'):
    return {'type': kind, 'name': name, 'path': f'recovery/{DAY}/{name}',
            'download_url': 'https://example.invalid/must-not-use'}


class Now(dt.datetime):
    @classmethod
    def now(cls, tz=None):
        return WHEN.astimezone(tz)


class CLI(unittest.TestCase):
    def setup_responses(self, actual=None):
        base = dict(target_date_jst=DAY, collection_utc='2026-12-12T20:07:11+00:00',
                    window_start_utc=WHEN.isoformat(),
                    window_end_utc=(WHEN + dt.timedelta(days=1)).isoformat(),
                    collector_commit='b' * 40, workflow_run_id=None)
        calculated = packed(dict(base, schema='east_asia_weather_calculated_v1',
                                 source_raw_sha256='c' * 64, official_hazards={'status': 'unassessed'}))
        products = {f'table{i}': f'table{i}.md' for i in range(1, 5)}
        for stem in ('chart', 'chart_aifs', 'chart_official'):
            products[stem] = f'{stem}.png'
        files = {name: (b'sample ' + name.encode()) for name in products.values()}
        files['calculated.json'] = calculated
        records = {name: entry(blob) for name, blob in files.items()}
        products = {k: dict(records[v], path=f'latest/{v}') for k, v in products.items()}
        products.update(prepared_at_utc='2026-12-12T20:21:00Z',
                        chart_aifs_ready=True, chart_official_ready=True)
        files['manifest.json'] = packed(dict(
            base, schema=SCHEMA, run_id=RUN, quality={'ready': False},
            products=products, files=records, source_raw_original={'sha256': 'c' * 64}))
        if actual is not None:
            files = {p.name: p.read_bytes() for p in actual.iterdir() if p.is_file()}
        responses = {REF_URL: packed({'object': {'sha': REF}}),
                     DIR: packed([item(NEWER), item(RUN), item('report-correction-20261212'),
                                  item('20261212T205959Z-dot-0506', 'file')]),
                     RAW+'latest/manifest.json': packed({'schema': reader.MANIFEST_SCHEMA,
                                                          'target_date_jst': '2026-12-12'}),
                     RAW+f'recovery/{DAY}/{NEWER}/manifest.json': b'{broken'}
        responses.update({RAW+f'recovery/{DAY}/{RUN}/{name}': blob for name, blob in files.items()})
        return responses, files, base

    def cli(self, directory, responses, dated=True, ref=True):
        out = Path(directory)/'report_raw.json'
        calls = []
        def get(url, expected_size=None):
            calls.append(url)
            if url not in responses:
                raise OSError(url)
            b = responses[url]
            return b if expected_size is None else b[:expected_size+1]

        args = ['read_bundle.py', '--target-date-jst', DAY, '--out', str(out)]
        if dated:
            args += ['--dated-recovery']
        if ref:
            args += ['--data-commit', REF]
        with patch.object(sys, 'argv', args), patch.object(reader, 'get_bytes', side_effect=get), \
             patch.object(reader.dt, 'datetime', Now):
            reader.main()
        return json.loads(out.read_text()), calls

    def test_stale_canonical_newer_malformed_and_verified_files(self):
        response, files, _ = self.setup_responses()
        with tempfile.TemporaryDirectory() as tmp:
            report, calls = self.cli(tmp, response, ref=False)
            self.assertEqual(calls[:3], [REF_URL, RAW+'latest/manifest.json', DIR])
            self.assertEqual(report['recovery_run_id'], RUN)
            self.assertEqual(report['recovery_rejections'][0][0], NEWER)
            self.assertIn('WRONG_REPORT_DATE', report['canonical_rejection'])
            self.assertFalse(report['quality']['ready'])
            self.assertIsNone(report['workflow_run_id'])
            for k, n in [('chart', 'chart.png'), ('chart_aifs', 'chart_aifs.png'),
                         ('chart_official', 'chart_official.png'), ('table1', 'table1.md'),
                         ('table2','table2.md'), ('table3','table3.md'), ('table4','table4.md')]:
                self.assertEqual(Path(report[k+'_local_path']).read_bytes(), files[n])
                self.assertEqual(report[k+'_url'], RAW+f'recovery/{DAY}/{RUN}/{n}')

    def test_valid_json_wrong_shape_in_newer_manifest_falls_through(self):
        for malformed in ([], [1, 2], None, True, 21, 'not an object'):
            with self.subTest(value=malformed), tempfile.TemporaryDirectory() as tmp:
                response, files, _ = self.setup_responses()
                response[RAW+f'recovery/{DAY}/{NEWER}/manifest.json'] = packed(malformed)
                report, calls = self.cli(tmp, response)
                self.assertEqual(report['recovery_run_id'], RUN)
                self.assertEqual(report['recovery_rejections'][0],
                                 [NEWER, 'ValueError', 'INVALID_RECOVERY_MANIFEST_OBJECT'])
                self.assertEqual(Path(report['chart_local_path']).read_bytes(), files['chart.png'])

    def test_non_object_canonical_manifest_falls_through(self):
        response, _, _ = self.setup_responses()
        response[RAW+'latest/manifest.json'] = b'[]'
        with tempfile.TemporaryDirectory() as tmp:
            report, calls = self.cli(tmp, response)
            self.assertIn('INVALID_MANIFEST_OBJECT', report['canonical_rejection'])
            self.assertEqual(report['recovery_run_id'], RUN)

    def test_recovery_calculation_and_validation_require_object_shapes(self):
        for file, key, expected in (
            ('calculated.json', None, 'INVALID_RECOVERY_CALCULATED_OBJECT'),
            ('validation.json', 'validation', 'INVALID_RECOVERY_VALIDATION_OBJECT'),
            ('official_outlook.json', 'official_outlook', 'INVALID_RECOVERY_OFFICIAL_OUTLOOK_OBJECT'),
        ):
            with self.subTest(file=file), tempfile.TemporaryDirectory() as tmp:
                response, _, _ = self.setup_responses()
                prefix = RAW+f'recovery/{DAY}/{RUN}/'
                manifest = json.loads(response[prefix+'manifest.json'])
                blob = b'[]'
                manifest['files'][file] = entry(blob)
                if key:
                    manifest['products'][key] = dict(entry(blob), path=f'latest/{file}')
                if key == 'official_outlook':
                    manifest['products']['outlook_ready'] = True
                response[prefix+file] = blob
                response[prefix+'manifest.json'] = packed(manifest)
                with self.assertRaisesRegex(ValueError, expected):
                    self.cli(tmp, response)
                self.assertFalse(list(Path(tmp).iterdir()))

    def canonical(self, **changes):
        response, _, base = self.setup_responses()
        canonical = dict(base, schema=reader.MANIFEST_SCHEMA,
                         long_end_utc=WHEN.isoformat(), chart_end_utc=WHEN.isoformat(),
                         quality={'ready': False}, files={})
        for key in [*reader.CITIES, 'official']:
            name = 'latest/'+key+'.json'
            blob = packed({'key':key})
            canonical['files'][key] = dict(entry(blob), path=name)
            response[RAW+name] = blob
        canonical.update(changes)
        response[RAW+'latest/manifest.json'] = packed(canonical)
        return response

    def test_canonical_wins_without_discovery(self):
        response = self.canonical()
        with tempfile.TemporaryDirectory() as tmp:
            report, calls = self.cli(tmp, response)
        self.assertNotIn(DIR, calls)
        self.assertNotIn(REF_URL, calls)
        self.assertNotIn('recovery_run_id', report)
        self.assertFalse(report['quality']['ready'])

    def test_late_canonical_collection_cannot_displace_morning_recovery(self):
        late = WHEN + dt.timedelta(hours=4, minutes=12)
        response = self.canonical(collection_utc=late.isoformat())
        with patch(__name__+'.WHEN', late), tempfile.TemporaryDirectory() as tmp:
            report, calls = self.cli(tmp, response)
            self.assertEqual(report['recovery_run_id'], RUN)
            self.assertIn(DIR, calls)
            self.assertNotIn(RAW+'latest/official.json', calls)
        with patch(__name__+'.WHEN', late), tempfile.TemporaryDirectory() as tmp:
            report, calls = self.cli(tmp, response, dated=False)
            self.assertNotIn(DIR, calls)
            self.assertEqual(report['collection_utc'], late.isoformat())

    def test_canonical_time_limits_at_edition_boundary(self):
        moment = WHEN + dt.timedelta(minutes=2)
        for key, value in [
                ('collection_utc', '2026-12-13T06:00:00.001+09:00'),
                ('collection_utc', '2026-12-12T20:59:00'),
                ('products', ['malformed']),
                ('window_start_utc', '2026-12-12T20:00:00Z'),
                ('window_end_utc', '2026-12-13T20:00:00Z')]:
            response = self.canonical(**{key: value})
            with self.subTest(key=key, value=value), patch(__name__+'.WHEN', moment), \
                    tempfile.TemporaryDirectory() as tmp:
                report, _ = self.cli(tmp, response)
                self.assertEqual(report['recovery_run_id'], RUN)

    def test_late_invalid_or_unproven_preparation_falls_through_before_fetch(self):
        for stamp in ('2026-12-12T21:00:00.001Z', '2026-12-12T20:07:10Z',
                      '2026-12-12T20:30:00', 'bad', 0, None):
            products = dict(table1=dict(entry(b'late'), path='latest/table1.md'))
            if stamp is not None:
                products['prepared_at_utc'] = stamp
            response = self.canonical(products=products)
            response[RAW+'latest/table1.md'] = b'late'
            with self.subTest(stamp=stamp), tempfile.TemporaryDirectory() as tmp:
                report, calls = self.cli(tmp, response)
                self.assertEqual(report['recovery_run_id'], RUN)
                self.assertNotIn(RAW+'latest/table1.md', calls)
                self.assertNotEqual(Path(report['table1_local_path']).read_bytes(), b'late')

    def test_timely_canonical_is_preferred_even_during_late_replay(self):
        response = self.canonical(products={'prepared_at_utc': '2026-12-13T06:00:00+09:00'})
        with patch(__name__+'.WHEN', WHEN+dt.timedelta(hours=4)), \
                tempfile.TemporaryDirectory() as tmp:
            report, calls = self.cli(tmp, response)
            self.assertNotIn(DIR, calls)
            self.assertNotIn('recovery_run_id', report)

    def test_early_read_cannot_use_unprepared_canonical_or_recovery(self):
        response = self.canonical(products={'prepared_at_utc': '2026-12-12T20:20:00Z'})
        with patch(__name__+'.WHEN', WHEN-dt.timedelta(minutes=41)), \
                tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(ValueError, 'NO_VALID_DATED_RECOVERY'):
                self.cli(tmp, response)
            self.assertFalse(list(Path(tmp).iterdir()))

    def test_disabled_keeps_canonical_error(self):
        response, _, _ = self.setup_responses()
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(ValueError, 'WRONG_REPORT_DATE'):
                self.cli(tmp, response, dated=False)
            self.assertFalse(list(Path(tmp).iterdir()))

    def test_corrupt_required_output_creates_no_attachments(self):
        response, _, _ = self.setup_responses()
        response[RAW+f'recovery/{DAY}/{RUN}/chart.png'] = b'corrupt'
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(ValueError, 'DATASET_CHECKSUM_MISMATCH'):
                self.cli(tmp, response)
            self.assertFalse(list(Path(tmp).iterdir()))

    def test_bad_pin_never_touches_transport(self):
        with self.assertRaisesRegex(ValueError,'INVALID_DATA_COMMIT'):
            read_recovery_at_commit('c933103/weather','data',DAY,WHEN,
                                    lambda *_a, **_k: self.fail(),dt.timedelta(hours=3))

    def test_real_retained_edition(self):
        import os
        path = os.getenv('WEATHER60_RETAINED_FIXTURE')
        if not path:
            self.skipTest('Optional immutable Dec 13 source capture not supplied')
        response, files, _ = self.setup_responses(Path(path))
        with tempfile.TemporaryDirectory() as tmp:
            report, calls = self.cli(tmp, response)
            products = sum(1 for k in report if k.endswith('_local_path'))
            self.assertEqual(products, 10)
            for key in ('chart','chart_aifs','chart_official'):
                self.assertTrue(Path(report[key+'_local_path']).read_bytes().startswith(b'\x89PNG'))
            hazards = report['calculated']['official_hazards']
            self.assertEqual(hazards['regional']['wra_urban_inundation']['status'], 'unassessed')
            self.assertEqual(hazards['regional']['wra_river_level']['status'], 'unassessed')
            self.assertEqual(hazards['cities']['takamatsu']['status'],'caution')


if __name__ == '__main__':
    unittest.main()
