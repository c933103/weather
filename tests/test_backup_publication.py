from contextlib import chdir, redirect_stderr, redirect_stdout
from datetime import date
from io import StringIO
import hashlib
import json
import os
import shutil
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts'
sys.path.insert(0, str(SCRIPTS))
from backup_guard import BACKUP_CRON, scheduled_report_date
from collect import CITIES, MANIFEST_SCHEMA, collector_identity
from read_bundle import report_product_entries
import publish_data
from unittest.mock import patch


class BackupDateTests(unittest.TestCase):
    def test_observed_late_runs_keep_the_scheduled_jst_date(self):
        for created_at, day in (
            ('2026-11-20T20:05:00Z', date(2026, 11, 21)),
            ('2026-11-21T01:23:51Z', date(2026, 11, 21)),
            ('2026-11-17T02:52:41Z', date(2026, 11, 17)),
            ('2026-11-22T00:16:00Z', date(2026, 11, 22)),
            ('2026-11-22T08:05:00Z', date(2026, 11, 22)),
        ):
            with self.subTest(created_at=created_at):
                self.assertEqual(scheduled_report_date(BACKUP_CRON, created_at), day)

    def test_unbound_run_is_rejected(self):
        for created_at in ('2026-11-22T08:05:01Z', '2026-11-22T20:04:59Z'):
            with self.subTest(created_at=created_at), self.assertRaisesRegex(ValueError, '12-hour delay'):
                scheduled_report_date(BACKUP_CRON, created_at)
        with self.assertRaisesRegex(ValueError, 'Unknown backup schedule'):
            scheduled_report_date('0 20 * * *', '2026-11-22T00:16:00Z')


class CollectorProvenanceTests(unittest.TestCase):
    def test_local_revision_preserves_null_workflow_id(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(collector_identity('a' * 40), ('a' * 40, None))
            with self.assertRaisesRegex(ValueError, 'INVALID_LOCAL_COLLECTOR_COMMIT'):
                collector_identity('main')

    def test_actions_identity_cannot_be_replaced_by_local_flag(self):
        with patch.dict(os.environ, {'GITHUB_SHA': 'b' * 40, 'GITHUB_RUN_ID': '42',
                                     'GITHUB_ACTIONS': 'true'}, clear=True):
            self.assertEqual(collector_identity(), ('b' * 40, '42'))
            with self.assertRaisesRegex(ValueError, 'LOCAL_COLLECTOR_COMMIT_NOT_ALLOWED_IN_ACTIONS'):
                collector_identity('a' * 40)


class DataBranchTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.repo = root / 'collector'
        self.remote = root / 'remote.git'
        self.output = root / 'output'
        self.latest = self.output / 'latest'
        self.latest.mkdir(parents=True)
        self.outputs = root / 'guard-outputs'
        self.repo.mkdir()
        self.git('init', '--bare', str(self.remote))
        self.git('init')
        self.git('config', 'user.name', 'Weather test')
        self.git('config', 'user.email', 'weather@example.test')
        self.git('commit', '--allow-empty', '-m', 'Initial collector')
        self.git('remote', 'add', 'origin', str(self.remote))

    def git(self, *args):
        return subprocess.check_output(['git', *args], cwd=self.repo, text=True, stderr=subprocess.PIPE).strip()

    def run_script(self, script, *args, check=True):
        return subprocess.run([sys.executable, str(SCRIPTS / script), *args], cwd=self.repo,
                              env={**os.environ, 'GITHUB_OUTPUT': str(self.outputs)},
                              capture_output=True, text=True, check=check)

    def publish(self, check=True):
        return self.run_script('publish_data.py', '--output', str(self.output), check=check)

    def data_head(self):
        return self.git('--git-dir', str(self.remote), 'rev-parse', 'refs/heads/data')

    def guard(self, expected_proceed):
        self.outputs.unlink(missing_ok=True)
        self.run_script('backup_guard.py', '--schedule', BACKUP_CRON, '--created-at', '2026-11-22T00:16:00Z')
        self.assertEqual(self.outputs.read_text().splitlines(),
                         ['target_date_jst=2026-11-22', f'proceed={expected_proceed}'])

    def write_bundle(self, day='2026-11-22', revision=1, collection='2026-11-21T20:01:36+00:00', omit=None, local=False, complete=False):
        manifest = {'schema': MANIFEST_SCHEMA, 'target_date_jst': day, 'quality': {'ready': False},
                    'collection_utc': collection, 'collector_commit': '1' * 40 if local else 'collector',
                    'workflow_run_id': None if local else str(revision), 'window_start_utc': '2026-11-21T21:00:00+00:00',
                    'window_end_utc': '2026-11-22T21:00:00+00:00',
                    'chart_end_utc': '2026-11-27T21:00:00+00:00',
                    'long_end_utc': '2026-12-06T21:00:00+00:00', 'raw_artifact': {'sha256': 'raw'},
                    'files': {}}
        records = {key: {'key': key} for key in CITIES}
        records.update(official={}, regional={}, calculated={
            **{key: manifest[key] for key in ('target_date_jst', 'collection_utc', 'window_start_utc',
                                             'window_end_utc', 'collector_commit', 'workflow_run_id')},
            'schema': 'east_asia_weather_calculated_v1', 'source_raw_sha256': 'raw'})
        for key, record in records.items():
            blob = json.dumps(record).encode()
            (self.latest / f'{key}.json').write_bytes(blob)
            manifest['files'][key] = {'path': f'latest/{key}.json', 'bytes': len(blob),
                                      'sha256': hashlib.sha256(blob).hexdigest()}
        if omit:
            del manifest[omit]
        (self.latest / 'manifest.json').write_text(json.dumps(manifest), encoding='utf-8')
        if complete:
            self.add_calculated_core(collected=collection)

    def test_local_recovery_can_publish_without_an_actions_run_id(self):
        self.write_bundle(local=True, complete=True)
        self.publish()
        self.guard('false')
        manifest = json.loads(self.git('--git-dir', str(self.remote), 'show',
                                       f'{self.data_head()}:latest/manifest.json'))
        self.assertIsNone(manifest['workflow_run_id'])
        self.assertEqual(manifest['collector_commit'], '1' * 40)

    def test_local_recovery_identity_mismatch_leaves_latest_unchanged(self):
        self.write_bundle(local=True)
        self.publish()
        prior = self.data_head()
        manifest_path = self.latest / 'manifest.json'
        manifest = json.loads(manifest_path.read_bytes())
        calc_path = self.latest / 'calculated.json'
        calculated = json.loads(calc_path.read_bytes())
        calculated['collector_commit'] = None
        blob = json.dumps(calculated).encode()
        calc_path.write_bytes(blob)
        manifest['files']['calculated'] = self.product_entry(calc_path.name, blob)
        manifest_path.write_text(json.dumps(manifest), encoding='utf-8')
        result = self.publish(check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('CALCULATION_IDENTITY_MISMATCH: collector_commit', result.stderr)
        self.assertEqual(self.data_head(), prior)

    def test_local_recovery_without_revision_leaves_latest_unchanged(self):
        self.write_bundle(local=True)
        self.publish()
        prior = self.data_head()
        manifest_path = self.latest / 'manifest.json'
        manifest = json.loads(manifest_path.read_bytes())
        manifest['collector_commit'] = None
        manifest_path.write_text(json.dumps(manifest), encoding='utf-8')
        result = self.publish(check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('MISSING_OR_INVALID_LOCAL_COLLECTOR_COMMIT', result.stderr)
        self.assertEqual(self.data_head(), prior)

    def test_only_publication_for_the_intended_date_suppresses_backup(self):
        self.guard('true')
        self.write_bundle('2026-11-21')
        self.publish()
        self.guard('true')
        self.write_bundle(complete=True)
        self.publish()
        self.guard('false')

    def test_missing_or_corrupt_json_does_not_count_as_publication(self):
        for missing in (True, False):
            with self.subTest(missing=missing):
                self.write_bundle()
                record = self.latest / 'calculated.json'
                if missing:
                    record.unlink()
                else:
                    record.write_text('{}', encoding='utf-8')
                self.publish()
                self.guard('true')

    def publish_product_snapshot(self, products):
        path = self.latest / 'manifest.json'
        manifest = json.loads(path.read_bytes())
        manifest['products'] = {**manifest.get('products', {}), **products}
        path.write_text(json.dumps(manifest), encoding='utf-8')
        self.publish()

    @staticmethod
    def product_entry(name, blob):
        return {'path': f'latest/{name}', 'bytes': len(blob),
                'sha256': hashlib.sha256(blob).hexdigest()}

    def test_advertised_report_products_must_match_published_bytes(self):
        for key, name, blob in (
            ('chart', 'chart.png', b'chart-good'),
            ('chart_svg', 'chart.svg', b'<svg/>'),
            ('chart_aifs', 'chart_aifs.png', b'aifs-good'),
            ('table4', 'table4.md', b'valid outlook'),
            ('validation', 'validation.json', b'{"ready": false}'),
        ):
            with self.subTest(product=key):
                self.write_bundle(complete=True)
                product = self.latest / name
                product.write_bytes(blob)
                products = {key: self.product_entry(name, blob), 'chart_aifs_ready': True}
                self.publish_product_snapshot(products)
                self.guard('false')
                # Seed these separate published failures directly on the
                # disposable remote, without bypassing the real publisher.
                self.git('fetch', 'origin', 'data')
                self.git('switch', '--detach', 'FETCH_HEAD')
                published_product = self.repo / 'latest' / name
                published_product.write_bytes(b'x' * len(blob))
                self.git('commit', '-am', 'Damage a published fixture product')
                self.git('push', 'origin', 'HEAD:refs/heads/data')
                self.guard('true')
                published_product.unlink()
                self.git('commit', '-am', 'Remove a published fixture product')
                self.git('push', 'origin', 'HEAD:refs/heads/data')
                self.guard('true')

    def test_product_paths_and_validation_json_must_be_reader_compatible(self):
        self.write_bundle(complete=True)
        (self.latest / 'alternate.png').write_bytes(b'wrong path')
        self.publish_product_snapshot({'chart': self.product_entry('alternate.png', b'wrong path')})
        self.guard('true')
        payload = b'[]'
        (self.latest / 'validation.json').write_bytes(payload)
        self.publish_product_snapshot({'validation': self.product_entry('validation.json', payload)})
        self.guard('true')

    def test_explicit_product_unavailability_does_not_discard_partial_report(self):
        self.write_bundle(complete=True)
        self.publish_product_snapshot({'chart_ready': False, 'chart_aifs_ready': False,
                                       'tables_ready': False, 'outlook_ready': False})
        self.guard('false')

    def test_manual_partial_publication_cannot_leave_an_old_direct_chart_url(self):
        self.write_bundle(local=True)
        products = {'chart_ready': True, 'chart_aifs_ready': True}
        charts = {'chart': 'chart.png', 'chart_svg': 'chart.svg',
                  'chart_aifs': 'chart_aifs.png', 'chart_aifs_svg': 'chart_aifs.svg'}
        # Start with an honestly advertised edition, then simulate generating
        # the new data into the same directory while chart tools are absent.
        for key, name in charts.items():
            blob = f'prior edition {name}'.encode()
            (self.latest / name).write_bytes(blob)
            products[key] = self.product_entry(name, blob)
        self.publish_product_snapshot(products)
        self.write_bundle('2026-11-23', local=True, collection='2026-11-22T20:01:36+00:00')
        payload = b'current table'
        (self.latest / 'table1.md').write_bytes(payload)
        self.publish_product_snapshot({'chart_ready': False, 'chart_aifs_ready': False,
                                       'table1': self.product_entry('table1.md', payload)})
        head = self.data_head()
        names = self.git('--git-dir', str(self.remote), 'ls-tree', '--name-only',
                         f'{head}:latest').splitlines()
        self.assertTrue(set(charts.values()).isdisjoint(names), names)
        self.assertIn('table1.md', names)
        self.assertTrue(all((self.latest / name).exists() for name in charts.values()),
                        'publication must not delete the source or earlier snapshots')

    def test_explicitly_unavailable_charts_are_ignored_even_with_old_entries(self):
        for local in (True, False):
            with self.subTest(local=local):
                self.write_bundle(local=local, complete=True)
                blob = b'prior bytes named by retained entries'
                entries = {
                    'chart': self.product_entry('chart.png', blob),
                    'chart_svg': self.product_entry('chart.svg', blob),
                    'chart_aifs': self.product_entry('chart_aifs.png', blob),
                    'chart_aifs_svg': self.product_entry('chart_aifs.svg', blob),
                    'chart_ready': False,
                    'chart_aifs_ready': False,
                }
                for name in ('chart.png', 'chart.svg', 'chart_aifs.png', 'chart_aifs.svg'):
                    (self.latest / name).write_bytes(blob)
                self.publish_product_snapshot(entries)
                self.guard('false')
                self.assertEqual(list(report_product_entries(entries)), [])
                head = self.data_head()
                names = self.git('--git-dir', str(self.remote), 'ls-tree', '--name-only',
                                 f'{head}:latest').splitlines()
                self.assertFalse(any(n.startswith('chart') for n in names), names)
                staged = json.loads(self.git('--git-dir', str(self.remote), 'show',
                                             f'{head}:latest/manifest.json'))
                self.assertEqual(staged['products'], {'chart_ready': False, 'chart_aifs_ready': False,
                                                      'prepared_at_utc': staged['collection_utc']})
                original = json.loads((self.latest / 'manifest.json').read_bytes())
                self.assertEqual(original['products'], {**entries, 'prepared_at_utc': original['collection_utc']})

    def test_reader_required_envelope_fields_cannot_be_omitted(self):
        for key in ('chart_end_utc', 'long_end_utc'):
            with self.subTest(key=key):
                self.write_bundle(omit=key)
                self.publish()
                self.guard('true')

    def test_same_date_early_push_cannot_suppress_morning_backup(self):
        self.write_bundle(collection='2026-11-21T07:48:36+00:00')
        self.publish()
        self.guard('true')
        # A suitable primary remains suitable even when the backup starts
        # hours later. Test the exact inclusive reader-age boundary.
        self.write_bundle(collection='2026-11-21T17:59:59+00:00', complete=True)
        self.publish()
        self.guard('true')
        self.write_bundle(collection='2026-11-21T18:00:00+00:00', complete=True)
        self.publish()
        self.guard('false')

    def test_already_published_late_backup_does_not_repeat(self):
        self.write_bundle(collection='2026-11-22T00:15:00+00:00', complete=True)
        self.publish()
        self.guard('false')

    def test_future_collection_timestamp_does_not_suppress_backup(self):
        self.write_bundle(collection='2099-01-01T00:00:00+00:00')
        self.publish()
        self.guard('true')

    def test_older_candidate_cannot_overwrite_newer_data(self):
        self.write_bundle('2026-11-23')
        self.publish()
        head = self.data_head()
        self.guard('false')
        self.write_bundle()
        result = self.publish()
        self.assertIn('latest is already dated 2026-11-23', result.stdout)
        self.assertEqual(self.data_head(), head)

    def test_same_date_correction_and_later_report_can_publish(self):
        self.write_bundle()
        self.publish()
        head = self.data_head()
        self.write_bundle(revision=2)
        self.publish()
        corrected_head = self.data_head()
        self.assertNotEqual(corrected_head, head)
        self.write_bundle('2026-11-23')
        self.publish()
        self.assertNotEqual(self.data_head(), corrected_head)

    def test_older_same_day_local_recovery_preserves_newer_snapshot(self):
        self.write_bundle(collection='2026-11-21T21:10:00+00:00')
        self.publish()
        newer = self.data_head()
        # A later invocation can reuse an older, fully compatible local collection.
        self.write_bundle(local=True, collection='2026-11-22T05:55:00+09:00')
        result = self.publish()
        self.assertIn('same-date snapshot was collected later', result.stdout)
        self.assertEqual(self.data_head(), newer)

    def test_newer_same_day_local_recovery_may_publish(self):
        self.write_bundle(collection='2026-11-21T20:20:00+00:00')
        self.publish()
        earlier = self.data_head()
        self.write_bundle(local=True, collection='2026-11-22T06:10:00+09:00')
        self.publish()
        self.assertNotEqual(self.data_head(), earlier)

    def test_same_collection_local_chart_correction_may_publish(self):
        self.write_bundle(local=True)
        self.publish()
        prior = self.data_head()
        blob = b'checksum-bound SVG fixture'
        (self.latest / 'chart.svg').write_bytes(blob)
        self.publish_product_snapshot({'chart_svg': self.product_entry('chart.svg', blob)})
        self.assertNotEqual(self.data_head(), prior)

    def prepared_core(self, *, raw_ready=True, incomplete=None, revision=1, newer=False, local=False,
                      optional_air_missing=False, absent_calculated_cities=False):
        collected = '2026-11-21T20:20:00+00:00' if newer else '2026-11-21T20:04:00+00:00'
        self.write_bundle(revision=revision, collection=collected, local=local)
        self.add_calculated_core(collected=collected, raw_ready=raw_ready, incomplete=incomplete,
                                 optional_air_missing=optional_air_missing,
                                 absent_calculated_cities=absent_calculated_cities)

    def add_calculated_core(self, *, collected, raw_ready=True, incomplete=None,
                            optional_air_missing=False, absent_calculated_cities=False):
        manifest_path = self.latest / 'manifest.json'
        manifest = json.loads(manifest_path.read_bytes())
        if manifest['workflow_run_id'] is not None:
            manifest['collector_commit'] = 'c' * 40
        manifest['quality']['core_24h_ready'] = raw_ready
        manifest['raw_artifact'] = {'sha256': '0' * 64}
        manifest['products'] = {'prepared_at_utc': collected}
        path = self.latest / 'calculated.json'
        calc = json.loads(path.read_bytes())
        calc['collector_commit'] = manifest['collector_commit']
        calc['source_raw_sha256'] = manifest['raw_artifact']['sha256']
        calc['calculation_quality'] = {
            'ready': incomplete is None and not optional_air_missing,
            'cities': {city[0]: city[0] != incomplete and not optional_air_missing
                       for city in CITIES.values()},
        }
        if not absent_calculated_cities:
            range_fields = ('temperature_2m', 'apparent_temperature', 'relative_humidity_2m',
                            'pressure_msl', 'pressure_change_24h', 'wind_speed_10m',
                            'wind_gusts_10m', 'precipitation_probability', 'visibility',
                            'surface_temperature', 'snow_depth')
            calc['cities'] = {
                city[0]: {
                    **{key: {'ready': True, 'minimum': 0.0, 'maximum': 1.0} for key in range_fields},
                    **{key: {'ready': True, 'total': 0.0} for key in ('precipitation', 'rain', 'snowfall')},
                    'aqi': {'ready': not optional_air_missing},
                }
                for city in CITIES.values()
            }
            if incomplete:
                calc['cities'][incomplete]['pressure_change_24h'] = {'ready': False, 'valid_slots': 23}
        blob = json.dumps(calc).encode()
        path.write_bytes(blob)
        manifest['files']['calculated'] = self.product_entry(path.name, blob)
        manifest_path.write_text(json.dumps(manifest), encoding='utf-8')

    def test_hosted_partial_retry_does_not_replace_verified_prepared_snapshot(self):
        self.prepared_core()
        self.publish()
        before = self.data_head()
        self.prepared_core(raw_ready=False, revision=2, newer=True)
        result = self.publish()
        self.assertEqual(self.data_head(), before)
        self.assertIn('Retained complete prepared core', result.stdout)
        # Publication does not consume the unpublished bundle or its manifest.
        manifest = json.loads((self.latest / 'manifest.json').read_bytes())
        self.assertEqual(manifest['workflow_run_id'], '2')
        self.assertFalse(manifest['quality']['core_24h_ready'])

    def test_missing_air_quality_does_not_remove_prior_ifs_core_protection(self):
        self.prepared_core(optional_air_missing=True)
        self.publish()
        prior = self.data_head()
        self.prepared_core(raw_ready=False, revision=2, newer=True)
        self.publish()
        self.assertEqual(self.data_head(), prior)

    def test_success_flags_without_calculated_city_payload_cannot_replace_ifs_core(self):
        self.prepared_core()
        self.publish()
        prior = self.data_head()
        self.prepared_core(absent_calculated_cities=True, revision=2, newer=True)
        self.publish()
        self.assertEqual(self.data_head(), prior)

    def test_readable_partial_report_does_not_suppress_backup(self):
        self.prepared_core(raw_ready=False)
        self.publish()
        prior = self.data_head()
        self.guard('true')
        self.assertEqual(self.data_head(), prior)

    def test_raw_ready_without_actual_four_city_calculation_does_not_suppress_backup(self):
        self.prepared_core(absent_calculated_cities=True)
        self.publish()
        self.guard('true')

    def test_missing_preparation_time_does_not_suppress_backup(self):
        self.prepared_core()
        path = self.latest / 'manifest.json'
        manifest = json.loads(path.read_bytes())
        manifest['products'].pop('prepared_at_utc')
        path.write_text(json.dumps(manifest), encoding='utf-8')
        self.publish()
        self.guard('true')

    def test_complete_ifs_without_cams_does_not_dispatch_backup_again(self):
        self.prepared_core(optional_air_missing=True)
        self.publish()
        prior = self.data_head()
        self.guard('false')
        self.assertEqual(self.data_head(), prior)

    def test_local_raw_ready_but_incomplete_calculation_cannot_replace_complete_core(self):
        self.prepared_core()
        self.publish()
        before = self.data_head()
        self.prepared_core(incomplete='Takamatsu', local=True, newer=True)
        self.assertIn('Retained complete prepared core', self.publish().stdout)
        self.assertEqual(self.data_head(), before)

    def test_byte_invalid_replacement_cannot_overwrite_complete_core(self):
        self.prepared_core()
        self.publish()
        before = self.data_head()
        self.prepared_core(revision=2, newer=True)
        (self.latest / 'takamatsu.json').write_bytes(b'{ }')
        self.assertIn('Retained complete prepared core', self.publish().stdout)
        self.assertEqual(self.data_head(), before)

    def test_verified_later_core_can_replace_partial_and_then_accept_correction(self):
        self.prepared_core(raw_ready=False)
        self.publish()
        old = self.data_head()
        self.prepared_core(revision=2, newer=True)
        self.publish()
        complete = self.data_head()
        self.assertNotEqual(old, complete)
        self.prepared_core(revision=3, newer=True)
        self.publish()
        self.assertNotEqual(self.data_head(), complete)

    def test_damaged_claimed_complete_prior_does_not_block_verified_repair(self):
        self.prepared_core()
        (self.latest / 'takamatsu.json').write_bytes(b'{ }')
        self.publish()
        before = self.data_head()
        self.prepared_core(revision=2, newer=True)
        self.publish()
        self.assertNotEqual(self.data_head(), before)

    def test_unreadable_prior_git_size_cannot_authorize_overwrite(self):
        self.assert_prior_git_read_failure_retains_data('unknown size')

    def test_malformed_prior_git_metadata_cannot_authorize_overwrite(self):
        self.assert_prior_git_read_failure_retains_data('malformed metadata')

    def test_prior_blob_size_mismatch_cannot_authorize_overwrite(self):
        self.assert_prior_git_read_failure_retains_data('short read')

    def assert_prior_git_read_failure_retains_data(self, failure):
        self.prepared_core()
        self.publish()
        prior = self.data_head()
        self.prepared_core(raw_ready=False, revision=2, newer=True)
        original_git = publish_data.git
        observed = []

        def transient_git(*args, **kwargs):
            observed.append(args[0])
            result = original_git(*args, **kwargs)
            if args[0] == 'ls-tree' and args[-1] == 'latest/calculated.json':
                metadata, path = result.stdout.split(b'\t', 1)
                fields = metadata.split()
                if failure == 'unknown size':
                    fields[-1] = b'BAD'
                elif failure == 'malformed metadata':
                    fields.pop()
                else:
                    fields[-1] = str(int(fields[-1]) + 1).encode()
                result.stdout = b' '.join(fields) + b'\t' + path
            return result

        error = StringIO()
        try:
            with (patch.object(publish_data, 'git', side_effect=transient_git),
                  patch.object(sys, 'argv', ['publish_data.py', '--output', str(self.output)]),
                  chdir(self.repo), redirect_stderr(error), self.assertRaises(SystemExit) as exit):
                publish_data.main()
        finally:
            self.assertEqual(self.data_head(), prior)
        self.assertEqual(exit.exception.code, 1)
        self.assertIn('Cannot verify prior data', error.getvalue())
        self.assertIn('latest/calculated.json', error.getvalue())
        self.assertNotIn('worktree', observed)
        self.assertNotIn('push', observed)

        # Once Git reads are healthy again, a complete correction can publish.
        self.prepared_core(revision=3, newer=True)
        self.publish()
        self.assertNotEqual(self.data_head(), prior)

    def test_prepared_core_gate_does_not_replace_western_pacific_snapshot(self):
        self.prepared_core()
        self.publish()
        self.git('fetch','origin','data')
        self.git('switch','--detach','FETCH_HEAD')
        (self.repo / 'wnp-watch').mkdir()
        (self.repo / 'wnp-watch' / 'receipt.txt').write_text('independent track data')
        self.git('add','wnp-watch')
        self.git('commit','-m','Independent branch content')
        self.git('push','origin','HEAD:refs/heads/data')
        prior = self.data_head()
        self.prepared_core(raw_ready=False, revision=2, newer=True)
        self.publish()
        self.assertEqual(self.data_head(), prior)
        self.prepared_core(revision=3, newer=True)
        self.publish()
        current = self.data_head()
        self.assertNotEqual(current, prior)
        self.assertEqual(self.git('--git-dir', str(self.remote), 'show',
                         f'{current}:wnp-watch/receipt.txt'),'independent track data')


    def publish_with_competing_push(self, *, competing_latest=None, repeats=1,
                                     suppressed_receipt=False, reject=False, divergent=False):
        """Pause the normal push while a different Git client moves its target."""
        actual_git = publish_data.git
        pushes = []
        output = StringIO()

        def intercepted(*argv, **kwargs):
            if argv[:1] == ('push',):
                pushes.append(argv)
                if suppressed_receipt:
                    actual_git(*argv, **kwargs).check_returncode()
                    return subprocess.CompletedProcess(argv, 1, '', 'fixture: acknowledgement dropped')
                if reject:
                    return subprocess.CompletedProcess(argv, 1, '', 'fixture: remote permission denied')
                if divergent:
                    actual_git('push', '--force', 'origin', 'HEAD:refs/heads/data', cwd=self.repo)
                elif len(pushes) <= repeats:
                    peer = self.repo.parent / f'publisher-{len(pushes)}'
                    actual_git('clone', '-q', '-b', 'data', str(self.remote), str(peer), cwd=self.repo)
                    if competing_latest is not None:
                        shutil.copytree(competing_latest, peer / 'latest', dirs_exist_ok=True)
                    receipt = peer / 'wnp-watch' / f'run-{len(pushes)}.json'
                    receipt.parent.mkdir(exist_ok=True)
                    receipt.write_text('independent writer receipt', encoding='utf-8')
                    actual_git('add', '.', cwd=peer)
                    actual_git('-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.test',
                               'commit', '-m', 'Concurrent publisher', cwd=peer)
                    actual_git('push', 'origin', 'HEAD:refs/heads/data', cwd=peer)
            return actual_git(*argv, **kwargs)

        with chdir(self.repo), patch.object(publish_data, 'git', side_effect=intercepted), \
                patch.object(sys, 'argv', ['publish_data.py', '--output', str(self.output)]), \
                redirect_stdout(output):
            publish_data.main()
        return len(pushes), output.getvalue()

    def published_run(self):
        return json.loads(self.git('--git-dir', str(self.remote), 'show',
                                   f'{self.data_head()}:latest/manifest.json'))['workflow_run_id']

    def competing_forecast(self):
        self.prepared_core(revision=2)
        peer = self.repo.parent / 'competing-latest'
        shutil.copytree(self.latest, peer)
        return peer

    def test_publication_retry_preserves_two_forward_sibling_updates(self):
        self.prepared_core(revision=1)
        self.publish()
        self.prepared_core(revision=3, newer=True)
        pushes, _ = self.publish_with_competing_push(repeats=2)
        self.assertEqual(pushes, 3)
        self.assertEqual(self.published_run(), '3')
        for run in (1, 2):
            self.assertEqual(self.git('--git-dir', str(self.remote), 'show',
                                      f'{self.data_head()}:wnp-watch/run-{run}.json'),
                             'independent writer receipt')

    def test_publication_retry_is_bounded_when_sibling_writer_keeps_advancing(self):
        self.prepared_core(revision=1)
        self.publish()
        self.prepared_core(revision=3, newer=True)
        with redirect_stderr(StringIO()) as error, self.assertRaises(SystemExit):
            self.publish_with_competing_push(repeats=4)
        self.assertIn('no safe retry', error.getvalue())
        self.assertEqual(self.published_run(), '1')
        files = self.git('--git-dir', str(self.remote), 'ls-tree', '--name-only',
                         f'{self.data_head()}:wnp-watch').splitlines()
        self.assertEqual(files, ['run-1.json', 'run-2.json', 'run-3.json'])

    def test_publication_retry_retains_new_complete_forecast_instead_of_partial(self):
        self.prepared_core(revision=1, raw_ready=False)
        self.publish()
        peer = self.competing_forecast()
        self.prepared_core(revision=3, newer=True, raw_ready=False)
        pushes, message = self.publish_with_competing_push(competing_latest=peer)
        self.assertEqual(pushes, 1)
        self.assertIn('Retained complete prepared core', message)
        self.assertEqual(self.published_run(), '2')

    def test_publication_retry_never_reapplies_over_different_complete_forecast(self):
        self.prepared_core(revision=1)
        self.publish()
        peer = self.competing_forecast()
        self.prepared_core(revision=3, newer=True)
        with redirect_stderr(StringIO()) as error, self.assertRaises(SystemExit):
            self.publish_with_competing_push(competing_latest=peer)
        self.assertIn('changed the canonical forecast', error.getvalue())
        self.assertEqual(self.published_run(), '2')

    def test_publication_retry_does_not_follow_diverging_ref(self):
        self.prepared_core(revision=1)
        self.publish()
        self.prepared_core(revision=3, newer=True)
        with redirect_stderr(StringIO()) as error, self.assertRaises(SystemExit):
            self.publish_with_competing_push(divergent=True)
        self.assertIn('advance was not verified', error.getvalue())
        self.assertEqual(self.data_head(), self.git('rev-parse', 'HEAD'))

    def test_publication_accepts_exact_readback_after_lost_ack_without_retry(self):
        self.prepared_core(revision=1)
        self.publish()
        self.prepared_core(revision=3, newer=True)
        pushes, message = self.publish_with_competing_push(suppressed_receipt=True)
        self.assertEqual(pushes, 1)
        self.assertIn('independently observed', message)
        self.assertEqual(self.published_run(), '3')

    def test_publication_does_not_retry_unrecognized_remote_failure(self):
        self.prepared_core(revision=1)
        self.publish()
        self.prepared_core(revision=3, newer=True)
        before = self.data_head()
        with redirect_stderr(StringIO()) as error, self.assertRaises(SystemExit):
            self.publish_with_competing_push(reject=True)
        self.assertIn('no safe retry', error.getvalue())
        self.assertEqual(self.data_head(), before)

    def test_publication_of_identical_forecast_is_an_observed_noop(self):
        self.prepared_core(revision=1)
        self.publish()
        before = self.data_head()
        pushes, message = self.publish_with_competing_push(reject=True)
        self.assertEqual(pushes, 0)
        self.assertIn('Identical forecast already published', message)
        self.assertEqual(self.data_head(), before)

    def test_same_date_local_recovery_does_not_guess_published_timestamp(self):
        self.write_bundle(collection='2026-11-21T20:20:00')
        self.publish()
        prior = self.data_head()
        self.write_bundle(local=True)
        result = self.publish(check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Invalid collection timestamp', result.stderr)
        self.assertEqual(self.data_head(), prior)

    def test_malformed_published_manifest_blocks_replacement(self):
        self.write_bundle()
        self.publish()
        self.git('fetch', 'origin', 'data')
        self.git('switch', '--detach', 'FETCH_HEAD')
        manifest = self.repo / 'latest/manifest.json'
        bad = json.loads(manifest.read_bytes())
        bad['target_date_jst'] = '2026-02-30'
        manifest.write_text(json.dumps(bad), encoding='utf-8')
        self.git('commit', '-am', 'Break the published manifest')
        self.git('push', 'origin', 'HEAD:refs/heads/data')
        head = self.data_head()
        self.write_bundle('2026-11-23')
        result = self.publish(check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Cannot read the published manifest', result.stderr)
        self.assertEqual(self.data_head(), head)
