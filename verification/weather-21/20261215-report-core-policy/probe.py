"""Offline design check for weather #21. Does not invoke or edit the publisher."""
from copy import deepcopy
from datetime import timedelta
from pathlib import Path
import hashlib
import json
import sys

from collect import AIR_FIELDS, CITIES, CORE_FIELDS, GFS_FIELDS, audit_hourly, audit_long, parse_time
from read_bundle import validate_calculated, validate_manifest_identity, verify_bytes

GROUPS = (('hourly', CORE_FIELDS), ('gfs', GFS_FIELDS), ('raw_air_quality', AIR_FIELDS))
COMPANION = ('chart_aifs', 'chart_aifs_svg', 'official_outlook', 'chart_official', 'chart_official_svg')
PRODUCTS = ('chart', 'table1', 'table2', 'table3', 'table4')
METADATA = ('core_24h_ready', 'gfs_24h_ready', 'air_24h_ready', 'chart_320h_ready')
PREPARED = ('calculation_ready', 'chart_ready', 'tables_ready', 'outlook_ready')


def record(content, path):
    return {'path': 'latest/' + path, 'bytes': len(content), 'sha256': hashlib.sha256(content).hexdigest()}


def json_bytes(obj):
    return json.dumps(obj, allow_nan=False, ensure_ascii=False).encode()


def inspect(manifest, blobs):
    """Prototype completeness only. Production provenance and race checks remain external."""
    tests = {}
    proposed = parse_time(manifest['window_start_utc'])
    end = parse_time(manifest['chart_end_utc'])
    present = manifest['products']
    # Do not mark historical ready=False just because warning/specialist data
    # failed; exact masks below state what this design promises.
    tests['metadata'] = all(manifest['quality'].get(k) is True for k in METADATA)
    tests['preparation'] = all(present.get(k) is True for k in PREPARED)
    tests['24h_report_window'] = parse_time(manifest['window_end_utc']) == proposed + timedelta(hours=24)

    def checked(entry, filename):
        if entry['path'] != 'latest/' + filename:
            raise ValueError('path mismatch')
        result = blobs[filename]
        verify_bytes(result, entry)
        return result

    for city in CITIES:
        try:
            data = json.loads(checked(manifest['files'][city], city + '.json'))
            if not isinstance(data, dict) or data.get('key') != city:
                raise ValueError('city mismatch')
            for group, fields in GROUPS:
                tests[f'{city}.{group}'] = audit_hourly(data.get(group), fields, proposed)['ready']
            tests[f'{city}.previous_pressure'] = audit_hourly(
                data.get('hourly'), ['pressure_msl'], proposed - timedelta(hours=24))['ready']
            tests[f'{city}.preceding_intervals'] = audit_hourly(data.get('hourly'),
                ['precipitation', 'rain', 'snowfall', 'wind_gusts_10m', 'precipitation_probability'],
                proposed + timedelta(hours=1))['ready']
            if city in ('hong_kong', 'tokyo_minato'):
                tests[f'{city}.chart'] = audit_long(data.get('chart_hourly', {}), proposed, end)['ready']
        except (KeyError, ValueError, TypeError, AttributeError, OverflowError):
            tests[f'{city}.structure_and_integrity'] = False
    try:
        result = json.loads(checked(manifest['files']['calculated'], 'calculated.json'))
        validate_calculated(result, manifest)
        flags = result['calculation_quality']
        tests['calculation'] = flags.get('ready') is True and all(flags['cities'].get(name) is True for name, *_ in CITIES.values())
    except (KeyError, ValueError, TypeError, AttributeError):
        tests['calculation'] = False
    for product in PRODUCTS:
        filename = product + ('.png' if product == 'chart' else '.md')
        try:
            content = checked(present[product], filename)
            tests[product] = content.startswith(b'\x89PNG\r\n\x1a\n') if product == 'chart' else bool(content.strip())
        except (KeyError, ValueError, TypeError):
            tests[product] = False
    return sorted(k for k, ok in tests.items() if not ok)


def transition(prior, candidate):
    if prior is None:
        return 'retain_first_partial_or_complete'
    prev, pbad = prior
    curr, cbad = candidate
    pd, cd = prev['target_date_jst'], curr['target_date_jst']
    if cd < pd:
        return 'retain_dated_only'
    if cd == pd and not pbad and cbad:
        return 'retain_dated_only'
    if cd == pd and pbad and not cbad:
        return 'promote_repair'
    if cd == pd and parse_time(curr['collection_utc']) < parse_time(prev['collection_utc']):
        return 'retain_dated_only'
    return 'promote'


def main():
    folder = Path(sys.argv[1])
    m0 = json.loads((folder / 'manifest.json').read_bytes())
    validate_manifest_identity(m0, m0['target_date_jst'])
    names = [k + '.json' for k in (*CITIES, 'calculated')] + [
        'chart.png', 'table1.md', 'table2.md', 'table3.md', 'table4.md']
    b0 = {k: (folder/k).read_bytes() for k in names}
    tests = [('actual_core_complete_hazards_partial', m0, b0, [])]

    def add(name, mutation, expected):
        m, b = deepcopy(m0), dict(b0)
        mutation(m, b)
        tests.append((name, m, b, expected))

    def change_city(m, b, key, update):
        name = key + '.json'
        c = json.loads(b[name])
        update(c)
        b[name] = json_bytes(c)
        m['files'][key] = record(b[name], name)

    def lose_value(group, field):
        def change(c):
            at = next(i for i, t in enumerate(c[group]['time']) if parse_time(t) == parse_time(m0['window_start_utc']))
            c[group][field][at] = None
        return change

    add('honest_incomplete_core', lambda m,b: (m['quality'].__setitem__('core_24h_ready', False),
        change_city(m,b,'hong_kong',lose_value('hourly','temperature_2m'))),
        ['metadata','hong_kong.hourly'])
    add('false_green_core_with_valid_rehash',
        lambda m,b: change_city(m,b,'hong_kong',lose_value('hourly','temperature_2m')), ['hong_kong.hourly'])
    add('missing_gfs',
        lambda m,b: change_city(m,b,'hong_kong',lose_value('gfs','temperature_2m')), ['hong_kong.gfs'])
    add('missing_air',
        lambda m,b: change_city(m,b,'hong_kong',lose_value('raw_air_quality','us_aqi')), ['hong_kong.raw_air_quality'])
    add('missing_required_main_png', lambda m,b: m['products'].pop('chart'), ['chart'])
    add('missing_required_table4', lambda m,b: m['products'].pop('table4'), ['table4'])
    add('false_green_for_calculation',
        lambda m,b: rewrite_calculation(m,b), ['calculation'])
    add('optional_companions_absent',
        lambda m,b: [m['products'].pop(k, None) for k in COMPANION], [])
    add('chart_data_cut_short',
        lambda m,b: change_city(m,b,'hong_kong',lambda c: c.__setitem__('chart_hourly',{})),
        ['hong_kong.chart'])
    rows = {}
    for name, m, b, wanted in tests:
        bad = inspect(m,b)
        assert bad == sorted(wanted), (name, bad, wanted)
        rows[name] = {'missing': bad, 'backup_needed_for_same_edition': bool(bad)}
    complete = (m0, [])
    partial = (m0, ['hong_kong.hourly'])
    later = m0 | {'collection_utc': (parse_time(m0['collection_utc']) + timedelta(minutes=15)).isoformat()}
    future = later | {'target_date_jst': '2026-12-16'}
    transitions = {
        'complete_to_later_partial_same_edition': (complete,(later,partial[1]),'retain_dated_only'),
        'partial_to_earlier_complete_same_edition': ((later,partial[1]),complete,'promote_repair'),
        'complete_to_complete_same_edition': (complete,(later,[]),'promote'),
        'complete_to_new_edition_partial': (complete,(future,partial[1]),'promote'),
        'new_edition_to_older_complete': ((future,partial[1]),complete,'retain_dated_only'),
        'first_edition_partial_visible': (None,partial,'retain_first_partial_or_complete'),
    }
    for name, (prior,candidate,wanted) in transitions.items():
        assert transition(prior,candidate) == wanted, name
    print(json.dumps({'edition': m0['target_date_jst'],'collector':m0['collector_commit'],
        'manifest_sha256':hashlib.sha256((folder/'manifest.json').read_bytes()).hexdigest(),
        'global_ready':m0['quality']['ready'], 'coverage_controls':rows,
        'promotion_controls':{k:x[-1] for k,x in transitions.items()}},indent=2))


def rewrite_calculation(m,b):
    name = 'calculated.json'
    body = json.loads(b[name])
    body['calculation_quality']['cities']['Hong Kong'] = False
    b[name] = json_bytes(body)
    m['files']['calculated'] = record(b[name], name)


if __name__ == '__main__':
    main()
