"""Read one immutable, explicitly named dated weather fallback.

Transport and discovery are left to the caller. All corresponding output
bytes are verified before the caller can materialize any attachment.
"""
import datetime as dt
import json
import re

from read_bundle import (parse_object, report_product_entries, validate_calculated,
                         validate_envelope_shapes, validate_evidence, validate_file_entry,
                         validate_raw_artifact, verify_bytes)

SCHEMA = 'east_asia_weather_dot_recovery_v1'
MAX_PRODUCT = 20 * 1024 * 1024
DATE = re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}')
RUN = re.compile(r'[0-9]{8}T[0-9]{6}Z-dot-0506')
JST = dt.timezone(dt.timedelta(hours=9))
UTC = dt.timezone.utc


def time(s):
    if not isinstance(s, str):
        raise ValueError('INVALID_RECOVERY_TIME')
    parsed = dt.datetime.fromisoformat(s)
    if parsed.tzinfo is None:
        raise ValueError('NAIVE_TIME')
    try:
        return parsed.astimezone(UTC)
    except OverflowError as exc:
        raise ValueError('INVALID_RECOVERY_TIME') from exc


def load_dated(day, run, load, as_of, max_age=dt.timedelta(hours=3)):
    if not DATE.fullmatch(day) or not RUN.fullmatch(run):
        raise ValueError('RECOVERY_PATH')
    prefix = f'recovery/{day}/{run}/'
    m = parse_object(load(prefix+'manifest.json', 2_000_000), 'INVALID_RECOVERY_MANIFEST_OBJECT')
    if (m.get('schema') != SCHEMA or m.get('target_date_jst') != day
            or m.get('run_id') != run):
        raise ValueError('RECOVERY_IDENTITY')
    validate_envelope_shapes(m)
    start = dt.datetime.combine(dt.date.fromisoformat(day), dt.time(6), JST)
    collected = time(m['collection_utc'])
    if (time(m['window_start_utc']) != start
            or time(m['window_end_utc']) != start+dt.timedelta(days=1)):
        raise ValueError('RECOVERY_WINDOW')
    if not dt.timedelta() <= start-collected <= max_age or collected > as_of:
        raise ValueError('RECOVERY_FRESHNESS')
    if run[:16] != collected.strftime('%Y%m%dT%H%M%SZ'):
        raise ValueError('RECOVERY_RUN_TIME')
    if not m['collector_commit'] or not re.fullmatch(r'[0-9a-f]{40}', m['collector_commit']):
        raise ValueError('RECOVERY_PROVENANCE')
    products = m['products']
    if not isinstance(products, dict):
        raise ValueError('INVALID_RECOVERY_PRODUCTS_OBJECT')
    files = m['files']
    if not isinstance(files, dict):
        raise ValueError('INVALID_RECOVERY_FILES_OBJECT')
    if not collected <= time(products['prepared_at_utc']) <= as_of:
        raise ValueError('RECOVERY_PREPARATION')
    orig = validate_raw_artifact(m.get('source_raw_original'))

    def read_file(name, advertised=None):
        entry = files[name]
        validate_file_entry(entry)
        size = entry['bytes']
        if size > MAX_PRODUCT:
            raise ValueError('RECOVERY_SIZE')
        if advertised and any(entry[k] != advertised[k] for k in ('bytes','sha256')):
            raise ValueError('RECOVERY_DUPLICATE_METADATA')
        blob = load(prefix+name, size+1)
        verify_bytes(blob, entry)
        return blob

    calculated = parse_object(read_file('calculated.json'), 'INVALID_RECOVERY_CALCULATED_OBJECT')
    validate_calculated(calculated, dict(m, raw_artifact=orig))
    evidence = {}
    attachments = {}
    for key, entry, _ in report_product_entries(products):
        filename = entry['path'].removeprefix('latest/')
        blob = read_file(filename, entry)
        if key in ('validation','official_outlook'):
            product = parse_object(blob, f'INVALID_RECOVERY_{key.upper()}_OBJECT')
            validate_evidence(key, product)
            if product.get('target_date_jst') != day:
                raise ValueError('RECOVERY_PRODUCT_DATE')
            if key == 'official_outlook' and (
                product.get('schema') != 'east_asia_official_temperature_outlook_v1'
                or time(product['collected_at_utc']) != collected
            ):
                raise ValueError('RECOVERY_OUTLOOK_IDENTITY')
            evidence[key] = product
        else:
            attachments[filename] = blob
    if not all(f'table{i}.md' in attachments for i in range(1,5)):
        raise ValueError('RECOVERY_MISSING_TABLE')
    return m, calculated, evidence, attachments


def read_recovery_at_commit(repository, commit, day, as_of, get_bytes, max_age):
    """Enumerate just this edition's recovery folders at an immutable data ref."""
    if not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', repository):
        raise ValueError('INVALID_REPOSITORY')
    if not re.fullmatch(r'[0-9a-f]{40}', commit):
        raise ValueError('INVALID_DATA_COMMIT')
    day = dt.date.fromisoformat(day).isoformat()
    listing = f'https://api.github.com/repos/{repository}/contents/recovery/{day}?ref={commit}'
    base = f'https://raw.githubusercontent.com/{repository}/{commit}/'
    entries = json.loads(get_bytes(listing, expected_size=2_000_000))
    if not isinstance(entries, list) or len(entries) >= 1000:
        raise ValueError('INVALID_OR_TRUNCATED_RECOVERY_LIST')
    names = {
        e['name'] for e in entries
        if isinstance(e, dict) and e.get('type') == 'dir'
        and isinstance(e.get('name'), str) and RUN.fullmatch(e['name'])
        and e.get('path') == f"recovery/{day}/{e['name']}"
    }
    errors = []
    for name in sorted(names, reverse=True)[:10]:
        try:
            def load(path, limit):
                return get_bytes(base + path, expected_size=limit - 1)

            manifest, calculated, evidence, blobs = load_dated(
                day, name, load, as_of, max_age)
        except (OSError, TypeError, KeyError, ValueError) as err:
            errors.append((name, type(err).__name__, str(err)))
            continue
        products = manifest['products']
        bundle = {
            key: manifest[key] for key in (
                'schema', 'target_date_jst', 'collection_utc', 'window_start_utc',
                'window_end_utc', 'collector_commit', 'workflow_run_id', 'quality')
        }
        bundle.update(data_commit=commit, recovery_run_id=name, edition_cutoff_utc=as_of.isoformat(),
                      snapshot_source='dated-recovery', calculated=calculated,
                      products=products, source_status=manifest.get('source_status', {}),
                      recovery_rejections=errors, **evidence)
        outputs = []
        for key, entry, output_name in report_product_entries(products):
            filename = entry['path'].removeprefix('latest/')
            if filename in blobs:
                outputs.append((key, f'recovery/{day}/{name}/{filename}', output_name,
                                blobs[filename]))
        return bundle, outputs
    raise ValueError(f'NO_VALID_DATED_RECOVERY: {errors}')
