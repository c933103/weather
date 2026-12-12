"""Read one immutable, explicitly named dated weather fallback.

Transport and discovery are left to the caller. All corresponding output
bytes are verified before the caller can materialize any attachment.
"""
import datetime as dt
import json
import re

from read_bundle import report_product_entries, validate_calculated, verify_bytes

SCHEMA = 'east_asia_weather_dot_recovery_v1'
MAX_PRODUCT = 20 * 1024 * 1024
DATE = re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}')
RUN = re.compile(r'[0-9]{8}T[0-9]{6}Z-dot-0506')
SHA256 = re.compile(r'[0-9a-f]{64}')
JST = dt.timezone(dt.timedelta(hours=9))
UTC = dt.timezone.utc


def time(s):
    parsed = dt.datetime.fromisoformat(s)
    if parsed.tzinfo is None:
        raise ValueError('NAIVE_TIME')
    return parsed.astimezone(UTC)


def load_dated(day, run, load, as_of, max_age=dt.timedelta(hours=3)):
    if not DATE.fullmatch(day) or not RUN.fullmatch(run):
        raise ValueError('RECOVERY_PATH')
    prefix = f'recovery/{day}/{run}/'
    m = json.loads(load(prefix+'manifest.json', 2_000_000))
    if (m.get('schema') != SCHEMA or m.get('target_date_jst') != day
            or m.get('run_id') != run):
        raise ValueError('RECOVERY_IDENTITY')
    start = dt.datetime.combine(dt.date.fromisoformat(day), dt.time(6), JST)
    collected = time(m['collection_utc'])
    if (time(m['window_start_utc']) != start
            or time(m['window_end_utc']) != start+dt.timedelta(days=1)):
        raise ValueError('RECOVERY_WINDOW')
    if not dt.timedelta() <= start-collected <= max_age or collected > as_of:
        raise ValueError('RECOVERY_FRESHNESS')
    if run[:16] != collected.strftime('%Y%m%dT%H%M%SZ'):
        raise ValueError('RECOVERY_RUN_TIME')
    if (not re.fullmatch(r'[0-9a-f]{40}', m['collector_commit'])
            or 'workflow_run_id' not in m
            or not isinstance(m['quality'],dict)):
        raise ValueError('RECOVERY_PROVENANCE')
    products = m['products']
    if not collected <= time(products['prepared_at_utc']) <= as_of:
        raise ValueError('RECOVERY_PREPARATION')
    orig = m['source_raw_original']
    if not SHA256.fullmatch(orig['sha256']):
        raise ValueError('RECOVERY_RAW_DIGEST')

    def read_file(name, advertised=None):
        entry = m['files'][name]
        size = entry['bytes']
        if type(size) is not int or not 0 < size <= MAX_PRODUCT:
            raise ValueError('RECOVERY_SIZE')
        if not SHA256.fullmatch(entry['sha256']):
            raise ValueError('RECOVERY_DIGEST')
        if advertised and any(entry[k] != advertised[k] for k in ('bytes','sha256')):
            raise ValueError('RECOVERY_DUPLICATE_METADATA')
        blob = load(prefix+name, size+1)
        verify_bytes(blob, entry)
        return blob

    calculated = json.loads(read_file('calculated.json'))
    validate_calculated(calculated, dict(m, raw_artifact=orig))
    evidence = {}
    attachments = {}
    for key, entry, _ in report_product_entries(products):
        filename = entry['path'].removeprefix('latest/')
        blob = read_file(filename, entry)
        if key in ('validation','official_outlook'):
            product = json.loads(blob)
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


def choose(read_canonical, day, list_runs, load, as_of):
    """Canonical wins when valid. Fall back only on expected validation/I/O failures."""
    failures = []
    try:
        return 'canonical', read_canonical(), failures
    except (OSError, ValueError, KeyError, TypeError) as e:
        failures.append(('canonical', str(e)))
    names = sorted({n for n in list_runs(day) if RUN.fullmatch(n)}, reverse=True)[:10]
    for name in names:
        try:
            return name, load_dated(day, name, load, as_of), failures
        except (OSError, ValueError, KeyError, TypeError) as e:
            failures.append((name,str(e)))
    raise ValueError(f'NO_VALID_REPORT_SNAPSHOT: {failures}')
