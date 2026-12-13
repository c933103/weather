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


def get_bytes(url, expected_size=None):
    # Regional member tracks can grow beyond the default download size.
    # Manifest-backed reads are still bounded and checked against the hash.
    if (expected_size is not None
            and (type(expected_size) is not int or not 0 <= expected_size <= 100 * 1024 * 1024)):
        raise ValueError('INVALID_DATASET_SIZE')
    with urllib.request.urlopen(urllib.request.Request(url, headers={
        'User-Agent': 'EastAsiaWeatherDaily/3.0', 'Accept': 'application/vnd.github+json'}), timeout=30) as response:
        return response.read(12_000_000 if expected_size is None else expected_size + 1)


def parse_object(blob, invalid):
    value = json.loads(blob)
    if not isinstance(value, dict):
        raise ValueError(invalid)
    return value


def validate_manifest_identity(manifest, day):
    if not isinstance(manifest, dict):
        raise ValueError('INVALID_MANIFEST_OBJECT')
    if manifest.get('schema') != MANIFEST_SCHEMA:
        raise ValueError('UNSUPPORTED_SCHEMA')
    if manifest.get('target_date_jst') != day:
        raise ValueError('WRONG_REPORT_DATE')
    files = manifest.get('files')
    if not isinstance(files, dict) or not all(key in files for key in [*CITIES, 'official']):
        raise ValueError('INCOMPLETE_FILE_MANIFEST')
    reader = manifest.get('reader')
    if reader is None:
        reader = {}
    if not isinstance(reader, dict):
        raise ValueError('INVALID_READER_REQUIREMENT')
    required = reader.get('min_reader_version', 1)
    if type(required) is not int or required < 1:
        raise ValueError('INVALID_READER_REQUIREMENT')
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


CHART_PRODUCTS = {
    'chart': ('chart.png', None), 'chart_svg': ('chart.svg', None),
    'chart_aifs': ('chart_aifs.png', 'report_aifs.png'),
    'chart_aifs_svg': ('chart_aifs.svg', 'report_aifs.svg'),
    'chart_official': ('chart_official.png', 'report_official.png'),
    'chart_official_svg': ('chart_official.svg', 'report_official.svg'),
}


def chart_product_enabled(products, key):
    # Older manifests did not have the main chart flag. Keep their explicit
    # entries usable; an explicit false now wins if stale metadata survives.
    if key.startswith('chart_official'):
        return bool(products.get('chart_official_ready'))
    return (bool(products.get('chart_aifs_ready')) if key.startswith('chart_aifs')
            else products.get('chart_ready') is not False)


# Known report outputs. A legitimately absent optional product is not corrupt;
# but advertised bytes must be usable by both the morning reader and backup.
def report_product_entries(products):
    if not isinstance(products, dict):
        raise ValueError('INVALID_PRODUCT_MANIFEST')
    names = (
        *((key, *values) for key, values in CHART_PRODUCTS.items()),
        *((f'table{i}', f'table{i}.md', f'report_table{i}.md') for i in range(1, 5)),
        ('validation', 'validation.json', None),
        ('official_outlook', 'official_outlook.json', None),
    )
    for key, expected, output_name in names:
        if key in CHART_PRODUCTS and not chart_product_enabled(products, key):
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
    if key in ('validation', 'official_outlook'):
        record = parse_object(blob, 'INVALID_VALIDATION_PRODUCT')
        if key == 'official_outlook' and record.get('schema') != 'east_asia_official_temperature_outlook_v1':
            raise ValueError('INVALID_OFFICIAL_OUTLOOK_SCHEMA')
        return record
    return blob


def read_canonical(commit, base, day, now, max_age_hours):
    manifest = json.loads(get_bytes(base+'latest/manifest.json'))
    validate_manifest(manifest, day, now, max_age_hours)
    bundle = bundle_envelope(manifest)
    bundle.update(data_commit=commit, loaded_at_utc=iso_now(), cities={}, sources={})
    def read_entry(key, entry):
        if not re.fullmatch(r'latest/[a-z_]+\.json', entry['path']):
            raise ValueError('UNEXPECTED_DATASET_PATH')
        blob = get_bytes(base+entry['path'], expected_size=entry['bytes'])
        verify_bytes(blob, entry)
        return key, parse_object(blob, f'INVALID_CANONICAL_{key.upper()}_OBJECT')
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
    outputs = []
    for key, entry, output_name in report_product_entries(bundle['products']):
        value = verify_report_product(key, entry, lambda path: get_bytes(base+path))
        if key in ('validation', 'official_outlook'):
            if key == 'official_outlook' and (
                    value.get('target_date_jst') != manifest['target_date_jst'] or
                    value.get('collected_at_utc') != manifest['collection_utc']):
                raise ValueError('OFFICIAL_OUTLOOK_IDENTITY_MISMATCH')
            bundle[key] = value
            continue
        outputs.append((key, entry['path'], output_name, value))
    return bundle, outputs


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repository', default='c933103/weather')
    parser.add_argument('--target-date-jst', required=True)
    parser.add_argument('--max-age-hours', type=float, default=DEFAULT_MAX_AGE_HOURS)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--dated-recovery', action='store_true',
                        help='Read a verified same-edition recovery if canonical fails.')
    parser.add_argument('--data-commit', help='Read an explicit immutable data commit.')
    args = parser.parse_args()
    if not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', args.repository):
        raise ValueError('INVALID_REPOSITORY')
    day = dt.date.fromisoformat(args.target_date_jst)
    if day.isoformat() != args.target_date_jst or not 0 < args.max_age_hours <= 24:
        raise ValueError('INVALID_EDITION_OPTIONS')
    now = dt.datetime.now(UTC)
    if args.data_commit is None:
        ref = json.loads(get_bytes(f'https://api.github.com/repos/{args.repository}/git/ref/heads/data'))
        commit = ref['object']['sha']
    else:
        commit = args.data_commit
    if not re.fullmatch(r'[0-9a-f]{40}', commit):
        raise ValueError('INVALID_DATA_COMMIT')
    base = f'https://raw.githubusercontent.com/{args.repository}/{commit}/'
    try:
        bundle, outputs = read_canonical(commit, base, day.isoformat(), now, args.max_age_hours)
    except (OSError, ValueError, KeyError, TypeError) as canonical_error:
        if not args.dated_recovery:
            raise
        from dated_recovery import JST, read_recovery_at_commit

        cutoff = min(now, dt.datetime.combine(day, dt.time(6), JST))
        bundle, outputs = read_recovery_at_commit(
            args.repository, commit, day.isoformat(), cutoff, get_bytes,
            dt.timedelta(hours=args.max_age_hours))
        bundle['canonical_rejection'] = f'{type(canonical_error).__name__}: {canonical_error}'
        bundle['loaded_at_utc'] = iso_now()
    for key, path, output_name, value in outputs:
        local = (args.out.with_suffix(Path(path).suffix) if output_name is None
                 else args.out.with_name(output_name))
        local.parent.mkdir(parents=True, exist_ok=True)
        local.write_bytes(value)
        bundle[f'{key}_local_path'] = str(local)
        bundle[f'{key}_url'] = base+path
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(bundle, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
    print(json.dumps({'date': args.target_date_jst, 'data_commit': commit,
                      'quality': bundle['quality'], 'out': str(args.out)}))


if __name__ == '__main__':
    main()
