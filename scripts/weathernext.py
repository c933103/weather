"""Optional WeatherNext 3 comparison via Open-Meteo, never a core forecast gate.

Hourly ensemble summaries are not individual members. No gust, snow/rain
partition, probability of accumulated precipitation, or member-extrema mean
is inferred. Google-direct real-time Weather Lab cyclone data is NOT ingested:
its terms are different from the Open-Meteo API offer.
"""
from datetime import date, datetime, time, timedelta, timezone
import math
import os
from zoneinfo import ZoneInfo

UTC = timezone.utc
MODEL = 'google_weathernext3_ensemble_mean'
URL = 'https://ensemble-api.open-meteo.com/v1/ensemble'
DOC = 'https://open-meteo.com/en/docs/google-weathernext3-api'
LICENCE = 'https://open-meteo.com/en/licence'
GOOGLE_TERMS = 'https://developers.google.com/weathernext/guides/disclaimers'
ATTRIBUTION = 'Google DeepMind/Google Research WeatherNext 3, via Open-Meteo.com'
# Units / broad physical sanity bounds, not climatological filters.
FIELDS = {
    'temperature_2m': ('°C', -100, 70),
    'temperature_2m_p10': ('°C', -100, 70),
    'temperature_2m_p90': ('°C', -100, 70),
    'dew_point_2m': ('°C', -110, 70),
    'pressure_msl': ('hPa', 800, 1100),
    'precipitation': ('mm', 0, 1000),
    'wind_speed_10m': ('m/s', 0, 150),
    'wind_direction_10m': ('°', 0, 360),
    'shortwave_radiation': ('W/m²', 0, 1500),
}
KEY = 'weathernext3'
CYCLONE_STATUS = {
    'status': 'not_enabled',
    'reason': 'Google-direct live data redistribution/access rights not confirmed; no operational machine-readable cyclone feed qualified.',
    'source': 'https://developers.google.com/weathernext/guides/weatherlab',
    'terms': GOOGLE_TERMS,
}


def jobs(cities):
    """Existing non-commercial API route; opt out without changing schedules."""
    if os.getenv('WEATHER_WEATHERNEXT3', '1') == '0':
        return {}
    return {
        f'{key}/{KEY}': (URL, {
            'latitude': lat, 'longitude': lon, 'timezone': 'GMT',
            'models': MODEL, 'hourly': ','.join(FIELDS),
            'forecast_days': 15 if key in ('hong_kong', 'tokyo_minato') else 9,
            'wind_speed_unit': 'ms', 'temperature_unit': 'celsius',
            'precipitation_unit': 'mm',
        }, False)  # one bounded request; never mix split responses/cycles
        for key, (_, lat, lon, _) in cities.items()
    }


def num(v):
    return type(v) in (int, float) and math.isfinite(v)


def stamp(v):
    if not isinstance(v, str):
        raise ValueError('expected ISO timestamp')
    t = datetime.fromisoformat(v.replace('Z', '+00:00'))
    if t.tzinfo is not None and t.utcoffset() != timedelta(0):
        raise ValueError('expected UTC')
    return t.replace(tzinfo=UTC)


def sanitize_source(source):
    """Make malformed optional provider JSON safe for strict raw serialization."""
    import json
    try:
        json.dumps(source, allow_nan=False)
    except (TypeError, ValueError, OverflowError):
        return {**{k: source.get(k) for k in ('url', 'fetched_at_utc', 'response_completed_at_utc', 'http_status')},
                'ok': False, 'response': None,
                'error': {'code': 'INVALID_NONFINITE_PAYLOAD'},
                'freshness': {'status': 'unverified', 'age_hours': None}}
    # Open-Meteo does not identify the forecast initialization in this API.
    # Even a well-formed provider response is not a verified single cycle.
    return {**source, 'issued_at_utc': None, 'model_initialized_at_utc': None,
            'freshness': {'status': 'unverified', 'age_hours': None}}


def morning_timing(record, report_start):
    """Fail closed if a morning response lacks independent completion evidence."""
    try:
        started = stamp(record['fetched_at_utc'])
        completed = stamp(record['response_completed_at_utc'])
    except (KeyError, TypeError, ValueError, OverflowError):
        return 'unverified_completion', None
    if completed < started:
        return 'unverified_completion', None
    if started < report_start - timedelta(hours=3) or completed >= report_start:
        return 'outside_morning_collection_window', None
    return None, completed


def normalize(source, lat, lon, report_start):
    """Retain only validated per-field arrays, with source timing and errors."""
    result = {
        'model': MODEL, 'provider': 'Open-Meteo', 'attribution': ATTRIBUTION,
        'licence': LICENCE, 'source_doc': DOC, 'source_url': source.get('url'),
        'fetched_at_utc': source.get('fetched_at_utc'),
        'response_completed_at_utc': source.get('response_completed_at_utc'),
        'model_initialized_at_utc': None,
        'initialization_note': 'Model cycle not identified by API; rolling valid-time series may span cycles; generationtime_ms is not a model initialization.',
        'nominal_members': 64, 'individual_members_available': False,
        'statistics': 'hourly ensemble summaries', 'hourly': {}, 'units': {},
        'field_errors': {},
    }
    if not source:
        return {**result, 'status': 'not_collected'}
    if not source.get('ok'):
        return {**result, 'status': 'missing', 'error': source.get('error')}
    timing, _ = morning_timing(source, report_start)
    if timing:
        return {**result, 'status': timing}
    try:
        body = source['response']
        if (not isinstance(body, dict) or body.get('error') is True
                or type(body.get('utc_offset_seconds')) is not int
                or body['utc_offset_seconds'] != 0):
            raise ValueError('invalid payload/UTC offset')
        xy = body.get('latitude'), body.get('longitude')
        if not all(num(v) for v in xy) or abs(xy[0]-lat) > .7 or abs(xy[1]-lon) > .7:
            raise ValueError('coordinate mismatch')
        hourly, units = body['hourly'], body['hourly_units']
        times = [stamp(t) for t in hourly['time']]
        if not times or any(t.minute or t.second or t.microsecond for t in times):
            raise ValueError('invalid hourly timestamps')
        if times != sorted(set(times)):
            raise ValueError('duplicate or unordered timestamps')
        result['hourly']['time'] = [t.isoformat() for t in times]
        result['returned_grid_cell'] = list(xy)
        for key, (unit, lo, hi) in FIELDS.items():
            values = hourly.get(key)
            if units.get(key) != unit or not isinstance(values, list) or len(values) != len(times):
                result['field_errors'][key] = 'missing field, length or unit mismatch'
                continue
            result['hourly'][key] = [float(v) if num(v) and lo <= v <= hi else None for v in values]
            result['units'][key] = unit
        low, high = [result['hourly'].get(k) for k in ('temperature_2m_p10', 'temperature_2m_p90')]
        if low is not None and high is not None:
            for i, (a, b) in enumerate(zip(low, high)):
                if a is None or b is None or a > b:
                    low[i] = high[i] = None
        return {**result, 'status': 'retrieved'}
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError) as exc:
        return {**result, 'hourly': {}, 'units': {}, 'status': 'invalid', 'error': str(exc)[:200]}


def summarize(record, city, start, day0, ifs):
    """Exactly matched windows; never use missing hours as zero."""
    base = {k: record.get(k) for k in (
        'model', 'status', 'source_url', 'fetched_at_utc', 'response_completed_at_utc',
        'model_initialized_at_utc',
        'initialization_note', 'attribution', 'licence', 'field_errors',
        'nominal_members', 'individual_members_available')}
    base['basis'] = 'extrema of hourly ensemble-mean series, not mean of member extrema'
    base['cycle_verified'] = False
    if record.get('status') != 'retrieved':
        return {**base, 'coverage': 'missing', 'error': record.get('error')}
    timing, completed = morning_timing(record, start)
    if timing:
        return {**base, 'status': timing, 'coverage': 'missing'}
    hourly = record['hourly']
    times = [stamp(t) for t in hourly['time']]
    ix = {t: i for i, t in enumerate(times)}

    def series(key, begin, count):
        vals = hourly.get(key)
        if vals is None:
            return None
        result = [vals[ix[t]] if t in ix else None
                  for t in (begin + timedelta(hours=h) for h in range(count))]
        return result if all(num(v) for v in result) else None

    def bounds(v):
        return {'minimum': min(v), 'maximum': max(v)} if v is not None else None

    temp = series('temperature_2m', start, 24)
    dew = series('dew_point_2m', start, 24)
    p = series('pressure_msl', start, 24)
    rain = series('precipitation', start+timedelta(hours=1), 24)
    wind = series('wind_speed_10m', start, 24)
    p10 = series('temperature_2m_p10', start, 24)
    p90 = series('temperature_2m_p90', start, 24)
    solar = series('shortwave_radiation', start+timedelta(hours=1), 24)
    result = {**base, 'coverage': 'complete' if all(v is not None for v in (temp,p,rain,wind))
              else 'partial',
              'window_start_utc': start.isoformat(),
              'window_end_utc': (start+timedelta(hours=24)).isoformat(),
              'temperature_c': bounds(temp), 'dewpoint_c': bounds(dew),
              'pressure_mean_hpa': sum(p)/24 if p is not None else None,
              'precipitation_total_mm': sum(rain) if rain is not None else None,
              'precipitation_1h_max_mm': max(rain) if rain is not None else None,
              'wind_mean_series_max_ms': max(wind) if wind is not None else None,
              'wind_mean_series_mean_ms': sum(wind)/24 if wind is not None else None,
              'temperature_hourly_p10_p90_mean_width_c':
                  sum(b-a for a,b in zip(p10,p90))/24 if p10 is not None and p90 is not None else None,
              'solar_preceding_hour_mean_max_wm2': max(solar) if solar is not None else None,
              'precipitation_basis': '(start,end] total liquid-equivalent ensemble mean',
              'unavailable': ['gusts','snowfall probability','member-based extrema','joint event probability',
                              'member mean WBGT / relative humidity']}

    def delta(key, stat, value):
        f = ifs.get(key) or {}
        return value-f[stat] if value is not None and f.get('ready') and num(f.get(stat)) else None

    result['difference_vs_ifs_high_c'] = delta('temperature_2m', 'maximum', max(temp) if temp is not None else None)
    result['difference_vs_ifs_low_c'] = delta('temperature_2m', 'minimum', min(temp) if temp is not None else None)
    result['difference_vs_ifs_precip_mm'] = delta('precipitation', 'total', result['precipitation_total_mm'])
    t7 = series('temperature_2m', start, 169)
    p7 = series('pressure_msl', start, 169)
    events = []
    if t7 is not None and p7 is not None:
        for i in range(24,169):
            td, pd = t7[i]-t7[i-24], p7[i]-p7[i-24]
            if td <= -5 and pd >= 5:
                events.append((td,pd,i))
    event = min(events, key=lambda e: (e[0],-e[1],e[2])) if events else None
    result['surge'] = {'coverage_complete': t7 is not None and p7 is not None,
                       'basis': 'same 24h interval in hourly ensemble means; not event probability',
                       'event': None}
    if event:
        td,pd,i = event
        result['surge']['event'] = {'temperature_change_c': td, 'pressure_change_hpa': pd,
                                    'start_utc': (start+timedelta(hours=i-24)).isoformat(),
                                    'end_utc': (start+timedelta(hours=i)).isoformat()}
    # Compare the existing 14-day charts without adding a fourth chart.
    # A first calendar-day window may begin before retrieval; call it unassessed.
    if city.get('key') in ('hong_kong','tokyo_minato'):
        tz = ZoneInfo(city['timezone'])
        daily = []
        for i in range(14):
            d = day0+timedelta(days=i)
            midnight = datetime.combine(d,time.min,tzinfo=tz).astimezone(UTC)
            noon = midnight+timedelta(hours=12)
            daytime = series('temperature_2m',midnight,24) if midnight >= completed else None
            night = series('temperature_2m',noon,24) if noon >= completed else None
            daily.append({'date':d.isoformat(),'high_c':max(daytime) if daytime is not None else None,
                          'noon_to_noon_low_c':min(night) if night is not None else None})
        result['outlook_14day'] = daily
    return result


def table1_note(comparison, city_order):
    if not comparison:
        return ''
    cities = comparison.get('cities', {})
    rows = []
    for name, label in city_order:
        v = cities.get(name, {})
        if v.get('status') != 'retrieved':
            rows.append(f'{label}未取得/未検証')
            continue
        t = v.get('temperature_c')
        rain, pressure, wind = (v.get(key) for key in (
            'precipitation_total_mm', 'pressure_mean_hpa', 'wind_mean_series_mean_ms'))
        metrics = [
            f"{t['minimum']:.1f}～{t['maximum']:.1f}℃" if t else '気温未評価',
            f'降水{rain:.1f}mm' if num(rain) else '降水未評価',
            f'平均海面気圧{pressure:.1f}hPa' if num(pressure) else '気圧未評価',
            f'平均風速{wind:.1f}m/s' if num(wind) else '風速未評価',
        ]
        deviations = []
        for tag, key, unit, threshold in (
            ('最高', 'difference_vs_ifs_high_c', '℃', 3),
            ('最低', 'difference_vs_ifs_low_c', '℃', 3),
            ('降水', 'difference_vs_ifs_precip_mm', 'mm', 5),
        ):
            diff = v.get(key)
            if num(diff) and abs(diff) >= threshold:
                deviations.append(f'{tag}{diff:+.1f}{unit}')
        suffix = f"（IFS差 {'・'.join(deviations)}）" if deviations else ''
        rows.append(f"{label} {'／'.join(metrics)}{suffix}")
    return ('WeatherNext 3参考（時別ENS平均の極値・初期時刻未確認）：'+'、'.join(rows)
            +'。データ：Google WeatherNext / [Open-Meteo](https://open-meteo.com/)（[CC BY 4.0](https://open-meteo.com/en/licence)・集計加工）')


def surge_note(comparison, city_order):
    if not comparison:
        return ''
    entries = []
    for name, label in city_order:
        s = (comparison.get('cities', {}).get(name, {}).get('surge') or {})
        e = s.get('event')
        if e:
            when = stamp(e['end_utc']).astimezone(ZoneInfo('Asia/Tokyo')).strftime('%m/%d %H:%M')
            entries.append(f"{label}{when} JST終了 {e['temperature_change_c']:+.1f}℃/{e['pressure_change_hpa']:+.1f}hPa")
        else:
            entries.append(f"{label}指標未成立" if s.get('coverage_complete') else f"{label}未評価")
    return '；WeatherNext 3参考（平均系列・確率ではない）：'+'、'.join(entries)
