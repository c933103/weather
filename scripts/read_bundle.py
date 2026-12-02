#!/usr/bin/env python3
"""Read one dated, fresh, checksum-verified data-branch snapshot for 06:00."""
import argparse
import concurrent.futures as futures
import datetime as dt
import hashlib
import json
from pathlib import Path
import re
import urllib.request

from collect import CITIES, MANIFEST_SCHEMA, UTC, iso_now, parse_time
from jma_kikikuru import BRANCH as KIKIKURU_BRANCH, FILE as KIKIKURU_FILE
from jma_kikikuru import CITY_KEYS as KIKIKURU_CITIES, fresh_snapshot, unavailable

# The reader is pinned to the bundle's own collector commit by the 06:00
# run (never refreshed from floating main). A bundle whose manifest
# requires a newer reader than this is rejected, not misread.
READER_VERSION = 2
DEFAULT_MAX_AGE_HOURS = 3
ENVELOPE_KEYS = ('schema', 'target_date_jst', 'collection_utc', 'window_start_utc',
                 'window_end_utc', 'long_end_utc', 'chart_end_utc', 'collector_commit',
                 'workflow_run_id', 'quality')


def bundle_envelope(manifest):
    return {key: manifest[key] for key in ENVELOPE_KEYS}


def get_bytes(url, expected_size=None, *, timeout=30):
    # Regional member tracks can grow beyond the default download size.
    # Manifest-backed reads are still bounded and checked against the hash.
    if (expected_size is not None
            and (type(expected_size) is not int or not 0 <= expected_size <= 100 * 1024 * 1024)):
        raise ValueError('INVALID_DATASET_SIZE')
    with urllib.request.urlopen(urllib.request.Request(url, headers={
        'User-Agent': 'EastAsiaWeatherDaily/3.0', 'Accept': 'application/vnd.github+json'}), timeout=timeout) as response:
        return response.read(12_000_000 if expected_size is None else expected_size + 1)


def validate_manifest_identity(manifest, day):
    if manifest.get('schema') != MANIFEST_SCHEMA:
        raise ValueError('UNSUPPORTED_SCHEMA')
    if manifest.get('target_date_jst') != day:
        raise ValueError('WRONG_REPORT_DATE')
    if not all(key in manifest.get('files', {}) for key in [*CITIES, 'official']):
        raise ValueError('INCOMPLETE_FILE_MANIFEST')
    required = (manifest.get('reader') or {}).get('min_reader_version', 1)
    if required > READER_VERSION:
        raise ValueError(f'READER_TOO_OLD: bundle requires reader {required}, this is {READER_VERSION}')


def validate_manifest(manifest, day, now, max_age_hours):
    validate_manifest_identity(manifest, day)
    age = (now - parse_time(manifest['collection_utc'])).total_seconds()/3600
    if age < -0.1 or age > max_age_hours:
        raise ValueError(f'STALE_OR_FUTURE_COLLECTION: {age:.2f} hours')


def verify_bytes(blob, entry):
    if len(blob) != entry['bytes'] or hashlib.sha256(blob).hexdigest() != entry['sha256']:
        raise ValueError('DATASET_CHECKSUM_MISMATCH')


def validate_calculated(record, manifest):
    if record.get('schema') != 'east_asia_weather_calculated_v1':
        raise ValueError('UNSUPPORTED_CALCULATION_SCHEMA')
    for key in ('target_date_jst', 'collection_utc', 'window_start_utc', 'window_end_utc',
                'collector_commit', 'workflow_run_id'):
        if record.get(key) != manifest.get(key):
            raise ValueError(f'CALCULATION_IDENTITY_MISMATCH: {key}')
    if record.get('source_raw_sha256') != manifest['raw_artifact']['sha256']:
        raise ValueError('CALCULATION_INPUT_MISMATCH')


# Known report outputs. A legitimately absent optional product is not corrupt;
# but advertised bytes must be usable by both the morning reader and backup.
def report_product_entries(products):
    if not isinstance(products, dict):
        raise ValueError('INVALID_PRODUCT_MANIFEST')
    names = (
        ('chart', 'chart.png', None),
        ('chart_svg', 'chart.svg', None),
        ('chart_aifs', 'chart_aifs.png', 'report_aifs.png'),
        ('chart_aifs_svg', 'chart_aifs.svg', 'report_aifs.svg'),
        *((f'table{i}', f'table{i}.md', f'report_table{i}.md') for i in range(1, 5)),
        ('validation', 'validation.json', None),
    )
    for key, expected, output_name in names:
        if key.startswith('chart_aifs') and not products.get('chart_aifs_ready'):
            continue
        entry = products.get(key)
        if entry is None:
            continue
        if not isinstance(entry, dict) or entry.get('path') != f'latest/{expected}':
            raise ValueError(f'UNEXPECTED_{key.upper()}_PATH')
        yield key, entry, output_name


def verify_report_product(key, entry, load):
    blob = load(entry['path'])
    verify_bytes(blob, entry)
    if key == 'validation':
        record = json.loads(blob)
        if not isinstance(record, dict):
            raise ValueError('INVALID_VALIDATION_PRODUCT')
        return record
    return blob


def read_kikikuru(repository, day):
    try:
        ref_url = f'https://api.github.com/repos/{repository}/git/ref/heads/{KIKIKURU_BRANCH}'
        commit = json.loads(get_bytes(ref_url, timeout=4))['object']['sha']
        if not re.fullmatch(r'[0-9a-f]{40}', commit):
            raise ValueError('invalid JMA inundation data commit')
        url = f'https://raw.githubusercontent.com/{repository}/{commit}/{KIKIKURU_FILE}'
        snapshot = json.loads(get_bytes(url, timeout=4))
        return dict(fresh_snapshot(snapshot, day, dt.datetime.now(UTC)), data_commit=commit)
    except (AttributeError, KeyError, OSError, TypeError, ValueError) as exc:
        return {'target_date_jst': day, 'cities': {
            key: unavailable(str(exc)) for key in KIKIKURU_CITIES}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repository', default='c933103/weather')
    parser.add_argument('--target-date-jst', required=True)
    parser.add_argument('--max-age-hours', type=float, default=DEFAULT_MAX_AGE_HOURS)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--jma-only', action='store_true',
                        help='Read only the published JMA inundation display, independently of the forecast')
    args = parser.parse_args()
    if not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', args.repository):
        raise ValueError('INVALID_REPOSITORY')
    if args.jma_only:
        result = read_kikikuru(args.repository, args.target_date_jst)
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(result, ensure_ascii=False, separators=(',', ':')) + '\n',
                            encoding='utf-8')
        return
    # Pin all reads of the forecast bundle to one commit to avoid mixing adjacent runs.
    ref = json.loads(get_bytes(f'https://api.github.com/repos/{args.repository}/git/ref/heads/data'))
    commit = ref['object']['sha']
    if not re.fullmatch(r'[0-9a-f]{40}', commit):
        raise ValueError('INVALID_DATA_COMMIT')
    base = f'https://raw.githubusercontent.com/{args.repository}/{commit}/'
    manifest = json.loads(get_bytes(base+'latest/manifest.json'))
    validate_manifest(manifest, args.target_date_jst, dt.datetime.now(UTC), args.max_age_hours)
    bundle = bundle_envelope(manifest)
    bundle.update(data_commit=commit, loaded_at_utc=iso_now(), cities={}, sources={})
    def read_entry(key, entry):
        if not re.fullmatch(r'latest/[a-z_]+\.json', entry['path']):
            raise ValueError('UNEXPECTED_DATASET_PATH')
        blob = get_bytes(base+entry['path'], expected_size=entry['bytes'])
        verify_bytes(blob, entry)
        return key, json.loads(blob)
    with futures.ThreadPoolExecutor(max_workers=4) as pool:
        records = list(pool.map(lambda kv: read_entry(*kv), manifest['files'].items()))
    for key, record in records:
        if key == 'official':
            bundle['sources'] = record
        elif key == 'regional':
            bundle['regional_forecasts'] = record
        elif key == 'calculated':
            validate_calculated(record, manifest)
            bundle['calculated'] = record
        else:
            if record.get('key') != key:
                raise ValueError('CITY_IDENTITY_MISMATCH')
            bundle['cities'][CITIES[key][0]] = record
    bundle['products'] = manifest.get('products', {})
    for key, entry, output_name in report_product_entries(bundle['products']):
        value = verify_report_product(key, entry, lambda path: get_bytes(base+path))
        if key == 'validation':
            bundle[key] = value
            continue
        local = (args.out.with_suffix(Path(entry['path']).suffix) if output_name is None
                 else args.out.with_name(output_name))
        local.parent.mkdir(parents=True, exist_ok=True)
        local.write_bytes(value)
        bundle[f'{key}_local_path'] = str(local)
        bundle[f'{key}_url'] = base+entry['path']
    bundle['jma_inundation_current'] = read_kikikuru(args.repository, args.target_date_jst)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(bundle, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    print(json.dumps({'date': args.target_date_jst, 'data_commit': commit,
                      'quality': bundle['quality'], 'out': str(args.out)}))


if __name__ == '__main__':
    main()
