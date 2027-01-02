"""Offline regressions for the canonical and dated readers, using the same CLI fixture."""
import datetime as dt
import json
from pathlib import Path
import tempfile
import unittest

if __package__:
    from . import test_dated_recovery_reader as fixture
else:
    import test_dated_recovery_reader as fixture

DAY, RUN, NEWER, RAW = fixture.DAY, fixture.RUN, fixture.NEWER, fixture.RAW
packed, entry = fixture.packed, fixture.entry
LATEST = RAW + 'latest/'
NEW = RAW + f'recovery/{DAY}/{NEWER}/'
OLD = RAW + f'recovery/{DAY}/{RUN}/'


def replace_file(responses, prefix, manifest, key, name, blob):
    """Recompute BOTH metadata copies so failures cannot be attributed to hashes."""
    responses[prefix + name] = blob
    metadata = dict(entry(blob), path='latest/' + name)
    if key in ('validation', 'official_outlook', 'chart'):
        manifest['products'][key] = metadata
    if prefix != LATEST:
        manifest['files'][name] = entry(blob)
    elif key not in ('validation', 'official_outlook', 'chart'):
        manifest['files'][key] = metadata


def candidate(prefix):
    responses, files, _ = fixture.CLI().setup_responses()
    manifest = json.loads(files['manifest.json'])
    calc = json.loads(files['calculated.json'])
    if prefix == LATEST:
        manifest.update(schema=fixture.reader.MANIFEST_SCHEMA, files={},
                        products={'prepared_at_utc': manifest['products']['prepared_at_utc']},
                        raw_artifact=manifest.pop('source_raw_original'),
                        long_end_utc=fixture.WHEN.isoformat(), chart_end_utc=fixture.WHEN.isoformat())
        for key in [*fixture.reader.CITIES, 'official', 'regional']:
            record = {'key': key} if key in fixture.reader.CITIES else {}
            replace_file(responses, prefix, manifest, key, key + '.json', packed(record))
    else:
        for name, blob in files.items():
            responses[prefix + name] = blob
        manifest['run_id'] = NEWER
        manifest['collection_utc'] = calc['collection_utc'] = '2026-12-12T20:08:01+00:00'
    replace_file(responses, prefix, manifest, 'chart', 'chart.png', b'candidate chart')
    replace_file(responses, prefix, manifest, 'calculated', 'calculated.json', packed(calc))
    return responses, manifest


class RecoveryShapes(unittest.TestCase):
    def check_rejected(self, prefix, responses, manifest, reason):
        responses[prefix + 'manifest.json'] = packed(manifest)
        with tempfile.TemporaryDirectory() as tmp:
            report, calls = fixture.CLI().cli(tmp, responses, ref=False)
            self.assertEqual(report.get('recovery_run_id'), RUN)
            self.assertEqual(calls.count(fixture.REF_URL), 1)
            self.assertTrue(all(url in (fixture.REF_URL, fixture.DIR) or url.startswith(RAW)
                                for url in calls))
            if prefix == NEW:
                rejection = report['recovery_rejections'][0]
                self.assertEqual(rejection[:2], [NEWER, 'ValueError'])
                self.assertIn(reason, rejection[2])
            else:
                self.assertIn('ValueError: ' + reason, report['canonical_rejection'])
            self.assertEqual(Path(report['chart_local_path']).read_bytes(), responses[OLD+'chart.png'])
        if prefix == NEW:
            responses[fixture.DIR] = packed([fixture.item(NEWER)])
            with tempfile.TemporaryDirectory() as tmp:
                with self.assertRaisesRegex(ValueError, reason):
                    fixture.CLI().cli(tmp, responses)
                self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_positive_controls(self):
        for prefix in (LATEST, NEW):
            with self.subTest(prefix=prefix), tempfile.TemporaryDirectory() as tmp:
                responses, manifest = candidate(prefix)
                responses[prefix+'manifest.json'] = packed(manifest)
                report, calls = fixture.CLI().cli(tmp, responses)
                self.assertEqual(Path(report['chart_local_path']).read_bytes(), b'candidate chart')
                self.assertNotIn(OLD+'manifest.json', calls)
                self.assertEqual(fixture.DIR in calls, prefix == NEW)

    def test_nested_manifest(self):
        for prefix in (NEW, LATEST):
            file = 'calculated.json' if prefix == NEW else 'calculated'
            raw = 'source_raw_original' if prefix == NEW else 'raw_artifact'
            for path, value, reason in (
                (('quality',), [], 'INVALID_REPORT_QUALITY'),
                (('quality', 'ready'), 1, 'INVALID_REPORT_QUALITY'),
                (('source_status',), {'jma/test': None}, 'INVALID_SOURCE_STATUS'),
                (('products',), [], 'INVALID_RECOVERY_PRODUCTS_OBJECT' if prefix == NEW
                 else 'INVALID_PRODUCT_MANIFEST'),
                (('files',), [], 'INVALID_RECOVERY_FILES_OBJECT' if prefix == NEW
                 else 'INCOMPLETE_FILE_MANIFEST'),
                (('products', 'chart_ready'), 'false', 'INVALID_PRODUCT_FLAG'),
                (('products', 'chart'), [], 'UNEXPECTED_CHART_PATH'),
                (('products', 'chart', 'bytes'), 15.0, 'INVALID_FILE_METADATA'),
                (('files', file), None, 'INVALID_FILE_ENTRY'),
                ((raw,), [], 'INVALID_RAW_ARTIFACT'),
                ((raw, 'sha256'), [], 'INVALID_RAW_DIGEST'),
                (('collection_utc',), [], 'INVALID_RECOVERY_TIME' if prefix == NEW else 'INVALID_COLLECTION_TIME'),
            ):
                with self.subTest(prefix=prefix, path=path):
                    responses, manifest = candidate(prefix)
                    parent = manifest
                    for key in path[:-1]:
                        parent = parent[key]
                    parent[path[-1]] = value
                    self.check_rejected(prefix, responses, manifest, reason)

    def test_checksummed_json_records(self):
        for prefix in (NEW, LATEST):
            for key, record, reason in (
                ('calculated', {'cities': {'Taipei': []}}, 'INVALID_CALCULATED_CITIES'),
                ('calculated', {'calculation_quality': {'ready': 'false'}}, 'INVALID_CALCULATION_QUALITY'),
                ('calculated', {'official_hazards': []}, 'INVALID_OFFICIAL_HAZARDS'),
                ('calculated', {'official_hazards': {'regional': {'wra': []}}}, 'INVALID_HAZARD_RECORD'),
                ('calculated', {'official_hazards': {'cities': {'takamatsu': {'status': []}}}},
                 'INVALID_HAZARD_STATUS'),
                ('calculated', {'schema': 'other'}, 'UNSUPPORTED_CALCULATION_SCHEMA'),
                ('calculated', {'workflow_run_id': 'other'}, 'CALCULATION_IDENTITY_MISMATCH'),
                ('calculated', {'source_raw_sha256': '0'*64}, 'CALCULATION_INPUT_MISMATCH'),
                ('validation', {'target_date_jst': DAY, 'hazards': {'official_warnings': []}},
                 'INVALID_VALIDATION_RECORD'),
                ('official_outlook', {'target_date_jst': DAY,
                                      'schema': 'east_asia_official_temperature_outlook_v1',
                                      'jma': {'tokyo': {'daily': [None]}}}, 'INVALID_OUTLOOK_RECORD'),
            ):
                with self.subTest(prefix=prefix, key=key, reason=reason, fields=list(record)):
                    responses, manifest = candidate(prefix)
                    name = key+'.json'
                    if key == 'calculated':
                        record = dict(json.loads(responses[prefix+name]), **record)
                    if key == 'official_outlook':
                        record['collected_at_utc'] = manifest['collection_utc']
                    replace_file(responses, prefix, manifest, key, name, packed(record))
                    self.check_rejected(prefix, responses, manifest, reason)

    def test_non_object_product_falls_through(self):
        for key in ('calculated', 'validation', 'official_outlook'):
            for value in ([], None, False, 42, 'text'):
                with self.subTest(key=key, value=value):
                    responses, manifest = candidate(NEW)
                    replace_file(responses, NEW, manifest, key, key+'.json', packed(value))
                    self.check_rejected(NEW, responses, manifest, 'INVALID_RECOVERY_'+key.upper()+'_OBJECT')

    def test_omitted_id_is_not_explicit_null(self):
        for prefix in (NEW, LATEST):
            with self.subTest(prefix=prefix):
                responses, manifest = candidate(prefix)
                calc = json.loads(responses[prefix+'calculated.json'])
                del calc['workflow_run_id']
                replace_file(responses, prefix, manifest, 'calculated', 'calculated.json', packed(calc))
                self.check_rejected(prefix, responses, manifest, 'CALCULATION_IDENTITY_MISMATCH')

    def test_canonical_dataset_shapes(self):
        for key in ('official', 'regional', 'calculated', *fixture.reader.CITIES):
            with self.subTest(key=key):
                responses, manifest = candidate(LATEST)
                replace_file(responses, LATEST, manifest, key, key+'.json', b'[]')
                self.check_rejected(LATEST, responses, manifest, 'INVALID_CANONICAL_'+key.upper()+'_OBJECT')

    def test_partial_local_canonical_with_explicit_nulls(self):
        responses, manifest = candidate(LATEST)
        manifest['collector_commit'] = None
        calc = json.loads(responses[LATEST+'calculated.json'])
        calc.update(collector_commit=None, calculation_quality={'ready': False, 'cities': {'Taipei': False}},
                    cities={'Taipei': {'error': 'missing'}}, official_hazards={'status': 'missing'})
        replace_file(responses, LATEST, manifest, 'calculated', 'calculated.json', packed(calc))
        responses[LATEST+'manifest.json'] = packed(manifest)
        with tempfile.TemporaryDirectory() as tmp:
            report, calls = fixture.CLI().cli(tmp, responses)
            self.assertNotIn(fixture.DIR, calls)
            self.assertEqual(report['calculated'], calc)

    def test_bad_ref_stops_before_reading_snapshots(self):
        for ref in ([], {'object': []}, {'object': {'sha': []}}, {'object': {'sha': 'data'}}):
            with self.subTest(ref=ref), tempfile.TemporaryDirectory() as tmp:
                with self.assertRaisesRegex(ValueError, 'INVALID_DATA_'):
                    fixture.CLI().cli(tmp, {fixture.REF_URL: packed(ref)}, ref=False)
                self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_cutoff_and_corruption(self):
        for case, reason in [('late', 'RECOVERY_PREPARATION'), ('window', 'RECOVERY_WINDOW'),
                             ('digest', 'DATASET_CHECKSUM_MISMATCH'),
                             ('metadata', 'RECOVERY_DUPLICATE_METADATA'),
                             ('overflow', 'INVALID_RECOVERY_TIME')]:
            with self.subTest(case=case):
                responses, manifest = candidate(NEW)
                if case == 'late':
                    manifest['products']['prepared_at_utc'] = (fixture.WHEN+dt.timedelta(seconds=1)).isoformat()
                elif case == 'window':
                    manifest['window_end_utc'] = fixture.WHEN.isoformat()
                elif case == 'digest':
                    responses[NEW+'chart.png'] = b'X'*len(responses[NEW+'chart.png'])
                elif case == 'metadata':
                    manifest['products']['chart']['sha256'] = '0'*64
                else:
                    manifest['collection_utc'] = '0001-01-01T00:00:00+09:00'
                self.check_rejected(NEW, responses, manifest, reason)
