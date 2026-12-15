"""Guard-only candidate for weather #21."""
from datetime import timedelta
import json
from collect import AIR_FIELDS, CITIES, CORE_FIELDS, GFS_FIELDS, audit_hourly, audit_long, parse_time
from read_bundle import validate_calculated, verify_bytes

GROUPS = (('hourly', CORE_FIELDS), ('gfs', GFS_FIELDS), ('raw_air_quality', AIR_FIELDS))
COMPANION = ('chart_aifs', 'chart_aifs_svg', 'official_outlook', 'chart_official', 'chart_official_svg')
PRODUCTS = ('chart', 'table1', 'table2', 'table3', 'table4')
METADATA = ('core_24h_ready', 'gfs_24h_ready', 'air_24h_ready', 'chart_320h_ready')
PREPARED = ('calculation_ready', 'chart_ready', 'tables_ready', 'outlook_ready')


def check_report_core(manifest, blobs):
    """Check numerical, calculation, and base presentation completeness after identity checks."""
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

