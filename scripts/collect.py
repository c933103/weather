#!/usr/bin/env python3
"""Collection phase of the GitHub 05:00 JST collection/compute workflow.

Forecast file decoders are specified in requirements-collection.txt. Numerical
coverage, transport success and full report completeness are different states.
"""
from __future__ import annotations

import argparse
import concurrent.futures as futures
import datetime as dt
import errno
from email.utils import parsedate_to_datetime
import hashlib
import html
import http.client
import io
from html.parser import HTMLParser
from http.client import HTTPException
import json
import math
import os
from pathlib import Path
import random
import re
import socket
import sys
import time
import tempfile
from threading import Lock
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo

from ifs_cyclone import SOURCE_PREFIX as IFS_CYCLONE_PREFIX, STREAMS as IFS_CYCLONE_STREAMS, STREAM_BUDGET_SECONDS as IFS_CYCLONE_BUDGET, collect_tracks
from official_hazards import CWA_MUNICIPAL_NS, CWA_PUBLIC_MUNICIPAL_MAX_AGE_HOURS, CWA_PUBLIC_MUNICIPAL_SOURCE

UTC = dt.timezone.utc
JST = ZoneInfo('Asia/Tokyo')
MANIFEST_SCHEMA = 'east_asia_weather_raw_v3'
CITIES = {
    'hong_kong': ('Hong Kong', 22.29, 114.17, 'Asia/Hong_Kong'),
    'taipei': ('Taipei', 25.033, 121.565, 'Asia/Taipei'),
    'tokyo_minato': ('Tokyo Minato Ward', 35.658, 139.745, 'Asia/Tokyo'),
    'takamatsu': ('Takamatsu', 34.343, 134.046, 'Asia/Tokyo'),
}
CORE_FIELDS = (
    'temperature_2m,relative_humidity_2m,dew_point_2m,apparent_temperature,'
    'precipitation_probability,precipitation,rain,snowfall,snow_depth,'
    'wind_speed_10m,wind_direction_10m,wind_gusts_10m,pressure_msl,'
    'surface_pressure,visibility,cloud_cover_low,surface_temperature,'
    'shortwave_radiation,direct_radiation,diffuse_radiation,weather_code,'
    'shortwave_radiation_instant,direct_radiation_instant,diffuse_radiation_instant'
).split(',')
AIR_FIELDS = (
    'us_aqi,us_aqi_pm2_5,us_aqi_pm10,us_aqi_ozone,us_aqi_nitrogen_dioxide,'
    'us_aqi_sulphur_dioxide,us_aqi_carbon_monoxide,pm2_5,pm10,ozone,'
    'nitrogen_dioxide,sulphur_dioxide,carbon_monoxide,dust,uv_index'
).split(',')
GFS_FIELDS = (
    'temperature_2m,relative_humidity_2m,precipitation,wind_speed_10m,'
    'wind_direction_10m,pressure_msl,soil_temperature_0_to_10cm,weather_code'
).split(',')
# The five fields compute.monsoon_digest reads. The digest searches a
# full 7-day window (169 hourly stamps from the window start); the core
# IFS series below spans only forecast_days 3 / past_days 2, so it
# reaches only ~51 h into that window and the digest's coverage gate
# could never pass in production. A dedicated long series carrying just
# these fields feeds the digest alone (see build_jobs / collect).
MONSOON_FIELDS = (
    'temperature_2m,pressure_msl,wind_speed_10m,wind_direction_10m,'
    'wind_gusts_10m'
).split(',')
MAX_PROVIDER_RETRY_WAIT = 20
OPEN_METEO_WORKERS = 2
CITY_FORECAST_URL = 'https://api.open-meteo.com/v1/forecast'
FORECAST_RETRY_COOLDOWN = (20, 60)
FORECAST_RECOVERY_BUDGET = 75
FORECAST_RECOVERY_TIMEOUT = 8


def iso_now():
    return dt.datetime.now(UTC).isoformat()


def parse_time(value):
    if isinstance(value, (int, float)):
        return dt.datetime.fromtimestamp(value, UTC)
    result = dt.datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    return (result.replace(tzinfo=UTC) if result.tzinfo is None else result).astimezone(UTC)


def numeric(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def report_date(now):
    local = now.astimezone(JST)
    return local.date() + dt.timedelta(days=int(local.hour >= 6))


def collection_day(now, explicit_day, event):
    """Keep morning push artifacts useful for recovering the current edition.

    Push builds never publish latest/. Preserve the default next-edition
    behaviour for dispatches, scheduled jobs and afternoon smoke tests.
    """
    if explicit_day:
        return dt.date.fromisoformat(explicit_day)
    local = now.astimezone(JST)
    if event == 'push' and 6 <= local.hour < 12:
        return local.date()
    return report_date(now)


def audit_hourly(hourly, fields, start, hours=24):
    """Require exactly the expected hours, with no duplicates, NaNs or nulls."""
    values = hourly or {}
    raw_times = values.get('time', [])
    try:
        timestamps = [parse_time(v) for v in raw_times]
    except (ValueError, TypeError, OverflowError):
        return {'ready': False, 'error': 'INVALID_TIMESTAMPS', 'variables': {}}
    expected = [start + dt.timedelta(hours=h) for h in range(hours)]
    duplicate = len(timestamps) != len(set(timestamps))
    index = {v: i for i, v in enumerate(timestamps)}
    slots = [index.get(v) for v in expected]
    status = {'ready': not duplicate and all(i is not None for i in slots),
              'expected_slots': hours, 'timestamp_slots': sum(i is not None for i in slots),
              'duplicate_timestamps': duplicate, 'variables': {}}
    for field in fields:
        array = values.get(field, [])
        valid = sum(i is not None and i < len(array) and numeric(array[i]) for i in slots)
        ok = len(array) == len(timestamps) and valid == hours and not duplicate
        status['variables'][field] = {'valid_slots': valid, 'expected_slots': hours, 'ready': ok}
        status['ready'] = status['ready'] and ok
    return status


def transient_network_error(exc):
    reason = exc.reason if isinstance(exc, urllib.error.URLError) else exc
    return (isinstance(reason, (TimeoutError, ConnectionResetError, ConnectionAbortedError,
                               BrokenPipeError))
            or (isinstance(reason, socket.gaierror) and reason.errno == socket.EAI_AGAIN)
            or (isinstance(reason, OSError) and reason.errno in (
                errno.ETIMEDOUT, errno.ECONNREFUSED, errno.ENETUNREACH, errno.EHOSTUNREACH)))


def retry_after_seconds(value, now):
    if not value:
        return None
    value = value.strip()
    if re.fullmatch(r'[0-9]+', value):
        # More than eight significant digits is unambiguously over any run budget.
        digits = value.lstrip('0')
        return int(digits or '0') if len(digits) <= 8 else 100_000_000
    try:
        when = parsedate_to_datetime(value)
        if when.tzinfo is None:
            when = when.replace(tzinfo=UTC)
        return max(0, math.ceil((when - now).total_seconds()))
    except (ValueError, TypeError, OverflowError):
        return None


class RateLimitCooldown:
    """Share 429 cooldowns between workers of this collection, by HTTP host."""

    def __init__(self):
        self._until = {}
        self._lock = Lock()

    def extend(self, host, seconds):
        with self._lock:
            self._until[host] = max(self._until.get(host, 0), time.monotonic() + seconds)

    def remaining(self, host):
        with self._lock:
            return max(0, self._until.get(host, 0) - time.monotonic())


def is_open_meteo(url):
    host = urllib.parse.urlsplit(url).hostname or ''
    return host == 'open-meteo.com' or host.endswith('.open-meteo.com')


def collection_job_priority(item):
    name, (url, _, _) = item
    if not is_open_meteo(url):
        return 0  # Separate executor; preserve its existing ordering.
    city, _, product = name.partition('/')
    if city in CITIES:
        if product in ('ifs', 'gfs', 'air'):
            return 1  # Serve the full 24-hour city set before optional work.
        if product == 'ifs_long':
            return 2  # Chart source shares the city forecast API.
    return 3


def request(url, params=None, retries=2, method='GET', *, timeout=25, cooldown=None,
            wait_budget=MAX_PROVIDER_RETRY_WAIT, record_completion=False):
    if params and method == 'GET':
        url += ('&' if '?' in url else '?') + urllib.parse.urlencode(params)
    records = []
    host = urllib.parse.urlsplit(url).hostname
    retry_wait_remaining = wait_budget
    for attempt in range(retries + 1):
        result = {'url': url, 'method': method, 'fetched_at_utc': iso_now(), 'ok': False,
                  'http_status': None, 'response': None, 'error': None,
                  'issued_at_utc': None, 'model_initialized_at_utc': None}
        retry_after = None
        while cooldown is not None:
            remaining = cooldown.remaining(host)
            if remaining <= 0:
                break
            if remaining > retry_wait_remaining:
                if records:
                    result = previous
                else:
                    result['error'] = {'code': 'PROVIDER_COOLDOWN',
                                       'message': 'Host cooldown exceeds the request wait budget'}
                result['retry_skipped'] = 'provider_cooldown'
                result['attempts'] = records
                return result
            time.sleep(remaining)
            retry_wait_remaining -= remaining
        started = time.monotonic()
        try:
            req = urllib.request.Request(url, data=urllib.parse.urlencode(params or {}).encode() if method == 'POST' else None, headers={
                'User-Agent': 'EastAsiaWeatherDaily/3.0 (github.com/c933103/weather)',
                'Accept': 'application/json,text/plain,text/html;q=0.8,*/*;q=0.5',
                **({'X-Requested-With': 'XMLHttpRequest', 'Referer': 'https://ocean.cwa.gov.tw/V2/sailing_forecast'} if method == 'POST' and url.startswith('https://ocean.cwa.gov.tw/') else {}),
            })
            with urllib.request.urlopen(req, timeout=timeout) as response:
                body = response.read(12_000_000)
                result['http_status'] = response.status
                result['response_content_type'] = response.headers.get('Content-Type')
                result['last_modified_header'] = response.headers.get('Last-Modified')
                text = body.decode('utf-8-sig', errors='replace')
                try:
                    result['response'] = json.loads(text)
                except json.JSONDecodeError:
                    result['response'] = text
                if record_completion:
                    result['response_completed_at_utc'] = iso_now()
                result['ok'] = True
        except urllib.error.HTTPError as exc:
            result['http_status'] = exc.code
            retry_after = retry_after_seconds((exc.headers or {}).get('Retry-After'),
                                             dt.datetime.now(UTC))
            if retry_after is not None:
                result['retry_after_seconds'] = retry_after
            if cooldown is not None and exc.code == 429:
                cooldown.extend(host, retry_after if retry_after is not None else 2 ** attempt)
            try:
                with exc:
                    text = exc.read(3000).decode('utf-8', errors='replace')
            except (OSError, http.client.HTTPException) as body_error:
                # Status and Retry-After are authoritative even if reading the
                # optional response body fails. Keep the normal retry decision.
                result['error_body_read_failed'] = type(body_error).__name__
            else:
                try:
                    result['response'] = json.loads(text)
                except json.JSONDecodeError:
                    result['response'] = text
            result['error'] = {'code': 'HTTP_ERROR', 'message': str(exc)}
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            result['error'] = {'code': 'NETWORK_ERROR', 'message': str(exc)[:500]}
            result['transient_network_error'] = transient_network_error(exc)
        result['elapsed_seconds'] = round(time.monotonic() - started, 3)
        previous = result
        retryable = not result['ok'] and result['http_status'] in (None, 429, 500, 502, 503, 504)
        delay = retry_after if retry_after is not None else 2 ** attempt
        budget_exceeded = retryable and attempt < retries and delay > retry_wait_remaining
        if budget_exceeded:
            result['retry_skipped'] = 'retry_wait_budget'
        records.append({k: v for k, v in result.items() if k != 'response'})
        if not retryable or budget_exceeded or attempt == retries:
            break
        # For a managed 429 the next attempt waits on the common host cooldown.
        # Other retryable statuses retain their own wait rather than delaying other sources.
        if cooldown is None or result['http_status'] != 429:
            time.sleep(delay)
            retry_wait_remaining -= delay
    result['attempts'] = records
    return result


def recover_city_forecasts(jobs, sources, finished_at, *, cooldown=None, budget=None):
    """Give missing city forecasts one fresh attempt after the first batch."""
    priority = {'ifs': 0, 'gfs': 0, 'ifs_long': 1, 'ifs_monsoon': 2}
    eligible = [name for name, (url, _, numerical_job) in jobs.items()
               if numerical_job is True and url == CITY_FORECAST_URL
               and name.rsplit('/', 1)[-1] in priority
               and not sources[name]['ok'] and sources[name].get('transient_network_error')]
    if budget is None:
        budget = FORECAST_RECOVERY_BUDGET
    if not eligible or budget <= 0:
        return {}
    # Count the cooldown from when each first-pass request finished. The
    # rest of that batch can run during the cooldown.
    ready_at = {name: finished_at[name] + random.uniform(*FORECAST_RETRY_COOLDOWN)
                for name in eligible}
    eligible.sort(key=lambda name: (priority[name.rsplit('/', 1)[-1]], ready_at[name]))
    deadline = time.monotonic() + budget

    def retry(name):
        url, params, _ = jobs[name]
        delay = ready_at[name] - time.monotonic()
        if delay > 0:
            time.sleep(min(delay, max(0, deadline - time.monotonic())))
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return None
        # urllib's timeout applies to blocking socket operations.
        # The bounded recovery pass never waits on a newly active 429 cooldown.
        result = request(url, params, retries=0, timeout=min(FORECAST_RECOVERY_TIMEOUT, remaining),
                         **({'cooldown': cooldown, 'wait_budget': 0} if cooldown is not None else {}))
        return result if result['attempts'] else None

    recovered = {}
    with futures.ThreadPoolExecutor(max_workers=2) as pool:
        pending = {pool.submit(retry, name): name for name in eligible}
        for job in futures.as_completed(pending):
            name = pending[job]
            original = sources[name]
            try:
                result = job.result()
            except Exception as exc:
                result = {'ok': False, 'http_status': None, 'response': None,
                          'url': original['url'], 'fetched_at_utc': iso_now(),
                          'error': {'code': 'ADAPTER_EXCEPTION', 'message': str(exc)[:300]}}
                result['attempts'] = [{k: v for k, v in result.items() if k != 'response'}]
            if result is not None:
                result['attempts'] = original['attempts'] + [
                    {**attempt, 'phase': 'recovery'} for attempt in result['attempts']]
                recovered[name] = result
    return recovered


def numerical(url, params, *, cooldown=None):
    """Split rejected requests instead of discarding all accepted variables."""
    result = request(url, params, **({'cooldown': cooldown} if cooldown is not None else {}))
    if result['ok'] or result['http_status'] != 400 or 'hourly' not in params:
        return result
    fields = params['hourly'].split(',')
    if len(fields) < 2:
        return result
    left = numerical(url, {**params, 'hourly': ','.join(fields[:len(fields)//2])}, cooldown=cooldown)
    right = numerical(url, {**params, 'hourly': ','.join(fields[len(fields)//2:])}, cooldown=cooldown)
    accepted = [r for r in (left, right) if r['ok'] and isinstance(r['response'], dict)]
    if not accepted:
        result['attempts'] += left['attempts'] + right['attempts']
        return result
    merged = dict(accepted[0]['response'])
    merged['hourly'] = dict(merged.get('hourly', {}))
    merged['hourly_units'] = dict(merged.get('hourly_units', {}))
    for part in accepted[1:]:
        data = part['response']
        if data.get('hourly', {}).get('time') != merged['hourly'].get('time'):
            continue
        merged['hourly'].update(data.get('hourly', {}))
        merged['hourly_units'].update(data.get('hourly_units', {}))
    result.update(ok=True, response=merged, partial_request=True)
    result['attempts'] += left['attempts'] + right['attempts']
    result['rejected_fields'] = [v for v in fields if v not in merged['hourly']]
    return result


def forecast_result(source, model, lat, lon):
    data = source.get('response')
    if not source['ok'] or not isinstance(data, dict) or 'hourly' not in data:
        return {'model': model, 'time': [], 'units': {}, 'source_error': source.get('error')}
    returned = [data.get('latitude'), data.get('longitude')]
    if not all(numeric(v) for v in returned) or abs(returned[0]-lat) > .7 or abs(returned[1]-lon) > .7:
        return {'model': model, 'time': [], 'units': {}, 'source_error': 'COORDINATE_MISMATCH'}
    return {**data['hourly'], 'units': data.get('hourly_units', {}),
            'model': model, 'returned_grid_cell': returned,
            'model_initialized_at_utc': None,
            'initialization_note': 'Provider response does not identify the initialization cycle; generationtime_ms is not an issue time.'}


def _daily_extrema(hourly, tz_name):
    """Per-local-date min/max of an hourly temperature series (samples only)."""
    zone = ZoneInfo(tz_name)
    ts = (hourly or {}).get('time') or []
    temps = (hourly or {}).get('temperature_2m') or []
    out = {}
    for t, v in zip(ts, temps):
        if not numeric(v):
            continue
        day = parse_time(t).astimezone(zone).date().isoformat()
        cur = out.setdefault(day, {'high': v, 'low': v})
        cur['high'] = max(cur['high'], v)
        cur['low'] = min(cur['low'], v)
    return out


def combined_temperature(ifs, extended, ens_mean=None,
                         first_marker='ecmwf_ifs_9km',
                         ens_marker='ecmwf_ifs025_ensemble_mean',
                         ext_marker='ecmwf_ec46_ensemble_mean_36km',
                         tail_note=None):
    """Reliability cascade for the 320-hour chart series.

    Most reliable source first: ECMWF IFS 9km deterministic while it lasts,
    then the ECMWF IFS ensemble mean, then the EC46 ensemble mean — each tier
    contributes only samples after the previous tier's last timestamp. Every
    sample retains its model marker; no extrapolation, bias correction or
    fabricated tail. The chart labels this cascade beneath the axes from the
    sample_model markers. The AIFS chart reuses this with its own markers:
    the AIFS ensemble mean first, then the same EC46 tail.
    """
    tiers = [(ifs, first_marker)]
    if ens_mean:
        tiers.append((ens_mean, ens_marker))
    tiers.append((extended, ext_marker))
    samples = {}
    used = []
    for source, marker in tiers:
        ts = source.get('time', [])
        temp = source.get('temperature_2m', [])
        weather = source.get('weather_code', [])
        tmins = source.get('temperature_2m_min', [])
        tmaxs = source.get('temperature_2m_max', [])
        if len(ts) != len(temp):
            continue
        cutoff = max(samples) if samples else None
        added = False
        for i, (t, value) in enumerate(zip(ts, temp)):
            stamp = parse_time(t)
            if not numeric(value) or (cutoff is not None and stamp <= cutoff):
                continue
            samples[stamp] = (value, weather[i] if i < len(weather) else None, marker,
                              tmins[i] if i < len(tmins) and numeric(tmins[i]) else None,
                              tmaxs[i] if i < len(tmaxs) and numeric(tmaxs[i]) else None)
            added = True
        if added:
            used.append(marker)
    ordered = sorted(samples)
    return {'time': [t.isoformat() for t in ordered],
            'temperature_2m': [samples[t][0] for t in ordered],
            'weather_code': [samples[t][1] for t in ordered],
            'sample_model': [samples[t][2] for t in ordered],
            'temperature_2m_min': [samples[t][3] for t in ordered],
            'temperature_2m_max': [samples[t][4] for t in ordered],
            'model': '+'.join(used) if used else first_marker,
            'units': {'temperature_2m': '°C', 'weather_code': 'wmo code'},
            'tail_note': tail_note or (
                         'Cascade in reliability order: IFS 9km deterministic, then IFS '
                         'ensemble mean, then EC46 ensemble mean (36km, six-hour). Each '
                         'sample keeps its source model; nothing is extrapolated.')}


_WARNING_POS = re.compile(
    r'(?:WARNING POSITION:|(\d+)\s*HRS, VALID AT:)\s*(\d{2})(\d{2})(\d{2})Z\s*---\s*(?:NEAR\s+)?'
    r'(\d+\.\d)([NS])\s+(\d+\.\d)([EW])')


def parse_warning_track(text, now):
    """JTWC warning positions: the analysis point plus forecast points.

    Each entry carries its TAU and its valid time; the DDHHMM stamps are
    resolved to the month nearest the collection time.
    """
    if not isinstance(text, str):
        return []
    track = []
    for match in _WARNING_POS.finditer(text):
        tau = int(match.group(1)) if match.group(1) else 0
        day, hour, minute = int(match.group(2)), int(match.group(3)), int(match.group(4))
        lat = float(match.group(5)) * (1 if match.group(6) == 'N' else -1)
        lon = float(match.group(7)) * (1 if match.group(8) == 'E' else -1)
        best = None
        for delta in (-1, 0, 1):
            year = now.year + (now.month - 1 + delta) // 12
            month = (now.month - 1 + delta) % 12 + 1
            try:
                valid = dt.datetime(year, month, day, hour, minute, tzinfo=UTC)
            except ValueError:
                continue
            if best is None or abs(valid - now) < abs(best - now):
                best = valid
        if best is not None:
            track.append({'tau_h': tau, 'valid_utc': best.isoformat(),
                          'latitude': lat, 'longitude': lon})
    return track


def _nearest_hour_value(hourly, field, valid):
    best = None
    for stamp_text, value in zip(hourly.get('time', []), hourly.get(field, [])):
        if not isinstance(value, (int, float)):
            continue
        try:
            stamp = parse_time(stamp_text)
        except (TypeError, ValueError):
            continue
        gap = abs(stamp - valid)
        if best is None or gap < best[0]:
            best = (gap, value)
    return best[1] if best and best[0] <= dt.timedelta(hours=2) else None


def gfs_track_check(track, *, cooldown=None):
    """Independent-model check: GFS MSLP/10 m wind along the JTWC track.

    This is the standing alternative when the ECMWF cyclone product cannot
    be obtained: a second model's low-level field sampled at the warning
    positions and valid times. It is a coherence check, not a track.
    """
    points = [p for p in track if p['tau_h'] in (0, 24, 48, 72)]
    if not points:
        return {'ok': False, 'http_status': None, 'response': None,
                'error': {'code': 'NO_TRACK_POINTS', 'message': 'warning text carried no usable positions'}}
    params = {'latitude': ','.join(str(p['latitude']) for p in points),
              'longitude': ','.join(str(p['longitude']) for p in points),
              'hourly': 'pressure_msl,wind_speed_10m', 'models': 'gfs_seamless',
              'forecast_days': 5, 'past_days': 1, 'timezone': 'GMT', 'wind_speed_unit': 'ms'}
    url = CITY_FORECAST_URL + '?' + urllib.parse.urlencode(params)
    source = request(url, **({'cooldown': cooldown} if cooldown is not None else {}))
    if not source['ok'] or not isinstance(source.get('response'), list):
        return {'ok': False, 'http_status': source.get('http_status'), 'response': None,
                'fetched_at_utc': iso_now(), 'url': url, 'attempts': source['attempts'],
                'error': source.get('error') or {'code': 'GFS_CHECK_FAILED', 'message': 'no per-location response'}}
    samples = []
    for point, location in zip(points, source['response']):
        hourly = location.get('hourly', {}) if isinstance(location, dict) else {}
        valid = parse_time(point['valid_utc'])
        pressure = _nearest_hour_value(hourly, 'pressure_msl', valid)
        wind = _nearest_hour_value(hourly, 'wind_speed_10m', valid)
        samples.append({**point, 'gfs_pressure_msl_hpa': pressure,
                        'gfs_wind_10m_kt': round(wind * 1.94384, 1) if wind is not None else None})
    return {'ok': any(s['gfs_pressure_msl_hpa'] is not None for s in samples),
            'http_status': source.get('http_status'), 'fetched_at_utc': iso_now(), 'url': url,
            'response': {'model': 'noaa_gfs_seamless', 'samples': samples,
                         'method': 'GFS hourly MSLP and 10 m wind sampled at the JTWC warning-track '
                                   'positions and valid times; an independent-model coherence '
                                   'check, not a track forecast.'},
            'error': None}


def _range_get(url, offset, length):
    req = urllib.request.Request(url, headers={
        'User-Agent': 'Mozilla/5.0 (weather collector)',
        'Range': f'bytes={offset}-{offset + length - 1}'})
    with urllib.request.urlopen(req, timeout=60) as response:
        return response.read()


def _grib_nearest(data, lat, lon):
    """Nearest-gridpoint value from one GRIB2 message (repo eccodes idiom)."""
    import eccodes as ec
    with tempfile.NamedTemporaryFile(suffix='.grib2', delete=True) as tmp:
        tmp.write(data)
        tmp.flush()
        with open(tmp.name, 'rb') as stream:
            handle = ec.codes_grib_new_from_file(stream)
            if handle is None:
                return None
            try:
                found = ec.codes_grib_find_nearest(handle, lat, lon, npoints=1)
                return found[0]['value'] if found else None
            finally:
                ec.codes_release(handle)


def ecmwf_opendata_track_check(track, now):
    """Alternative ECMWF route inside the workflow: ECMWF open data.

    When the OpenCharts cyclone product cannot be obtained, sample the IFS
    open-data (0.25°) MSLP and 10 m wind at the JTWC track points via the
    per-step .index byte ranges — the same eccodes decoding the coastal
    STOFS limb uses. Failure degrades to a recorded failed source.
    """
    points = [p for p in track if p['tau_h'] in (0, 24, 48, 72)]
    if not points:
        return {'ok': False, 'http_status': None, 'response': None,
                'error': {'code': 'NO_TRACK_POINTS', 'message': 'warning text carried no usable positions'}}
    run = (now - dt.timedelta(hours=6)).replace(minute=0, second=0, microsecond=0)
    run = run.replace(hour=(run.hour // 12) * 12)
    base = f'https://data.ecmwf.int/forecasts/{run:%Y%m%d}/{run:%H}z/ifs/0p25/oper/'
    index_cache = {}
    samples = []
    for point in points:
        valid = parse_time(point['valid_utc'])
        step = max(0, int(round((valid - run).total_seconds() / 10800.0)) * 3)
        stamp = f'{run:%Y%m%d%H}0000-{step}h-oper-fc.grib2'
        if stamp not in index_cache:
            entries = {}
            try:
                req = urllib.request.Request(base + stamp.removesuffix('.grib2') + '.index',
                                             headers={'User-Agent': 'Mozilla/5.0 (weather collector)'})
                with urllib.request.urlopen(req, timeout=30) as response:
                    text = response.read().decode('utf-8', 'replace')
                for line in text.splitlines():
                    try:
                        entry = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(entry, dict) and entry.get('param'):
                        entries.setdefault(entry['param'], entry)
            except Exception:
                entries = {}
            index_cache[stamp] = entries
        entries = index_cache[stamp]
        sample = {**point, 'run_utc': run.isoformat(), 'step_h': step,
                  'ecmwf_pressure_msl_hpa': None, 'ecmwf_wind_10m_kt': None,
                  'model_centre_candidate': {'status': 'not_assessed'}}
        try:
            msl = entries.get('msl')
            msl_data = (_range_get(base + stamp, msl['_offset'], msl['_length'])
                        if msl else None)
            if msl_data is not None:
                value = _grib_nearest(msl_data, point['latitude'], point['longitude'])
                if value is not None:
                    sample['ecmwf_pressure_msl_hpa'] = round(value / 100.0, 1)
            u_entry, v_entry = entries.get('10u'), entries.get('10v')
            u_data = (_range_get(base + stamp, u_entry['_offset'], u_entry['_length'])
                      if u_entry else None)
            v_data = (_range_get(base + stamp, v_entry['_offset'], v_entry['_length'])
                      if v_entry else None)
            if u_data is not None and v_data is not None:
                u = _grib_nearest(u_data, point['latitude'], point['longitude'])
                v = _grib_nearest(v_data, point['latitude'], point['longitude'])
                if u is not None and v is not None:
                    sample['ecmwf_wind_10m_kt'] = round(math.hypot(u, v) * 1.94384, 1)
            # Search the neighbouring deterministic IFS pressure grid and
            # check for cyclonic wind rotation. Do not equate a JTWC-point
            # sample with an independently identified model centre.
            aligned_hours = abs((run + dt.timedelta(hours=step) - valid).total_seconds()) / 3600.0
            if aligned_hours > 1.6:
                sample['model_centre_candidate'] = {'status': 'forecast_time_mismatch',
                                                    'time_error_hours': round(aligned_hours, 2)}
            elif msl_data is not None and u_data is not None and v_data is not None:
                try:
                    from cyclone_centres import screen_grib_centre
                    sample['model_centre_candidate'] = screen_grib_centre(
                        msl_data, u_data, v_data, point['latitude'], point['longitude'])
                except Exception as exc:
                    sample['model_centre_candidate'] = {
                        'status': 'screening_exception', 'error': str(exc)[:200]}
            else:
                sample['model_centre_candidate'] = {'status': 'grib_field_missing'}
        except Exception as exc:
            sample['model_centre_candidate'] = {
                'status': 'sampling_exception', 'error': str(exc)[:200]}
        samples.append(sample)
    ok = any(s['ecmwf_pressure_msl_hpa'] is not None for s in samples)
    return {'ok': ok, 'http_status': 200 if ok else None, 'fetched_at_utc': iso_now(),
            'url': base,
            'response': {'model': 'ecmwf_ifs_open_data_0p25', 'samples': samples,
                         'method': 'ECMWF open-data deterministic IFS 0.25-degree MSLP/10-m wind '
                                   'at JTWC points, plus a JTWC-guided five-degree neighbourhood '
                                   'pressure-minimum and wind-rotation screen. This does NOT '
                                   'identify a basin-wide or EC46 ensemble cyclone track.'} if samples else None,
            'error': None if ok else {'code': 'OPEN_DATA_UNAVAILABLE',
                                      'message': 'no MSLP sample could be decoded from ECMWF open data'}}


def audit_long(hourly, start, end):
    points = [(parse_time(t), v) for t, v in zip(hourly.get('time', []), hourly.get('temperature_2m', [])) if numeric(v)]
    points = sorted((t, v) for t, v in points if start-dt.timedelta(hours=6) <= t <= end+dt.timedelta(hours=6))
    gaps = [(b[0]-a[0]).total_seconds()/3600 for a, b in zip(points, points[1:])]
    ready = bool(points) and points[0][0] <= start and points[-1][0] >= end and all(0 < g <= 6 for g in gaps)
    return {'ready': ready, 'required_start_utc': start.isoformat(), 'required_end_utc': end.isoformat(),
            'first_utc': points[0][0].isoformat() if points else None,
            'last_utc': points[-1][0].isoformat() if points else None,
            'max_gap_hours': max(gaps, default=None), 'model': hourly.get('model'),
            'native_ec46_tail': True}


class TableRows(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows = []
        self.row = None
        self.cell = None

    def handle_starttag(self, tag, attrs):
        if tag == 'tr':
            self.row = []
        elif tag in ('td', 'th') and self.row is not None:
            self.cell = []
        elif tag == 'br' and self.cell is not None:
            self.cell.append(' ')

    def handle_data(self, data):
        if self.cell is not None:
            self.cell.append(data)

    def handle_endtag(self, tag):
        if tag in ('td', 'th') and self.cell is not None:
            if self.row is not None:
                self.row.append(' '.join(''.join(self.cell).split()))
            self.cell = None
        elif tag == 'tr' and self.row is not None:
            if self.row:
                self.rows.append(self.row)
            self.row = None


def jma_tides(source, start, end, station):
    if not source['ok'] or not isinstance(source['response'], str):
        return {'ready': False, 'error': 'TIDE_REQUEST_FAILED', 'station': station}
    parser = TableRows()
    parser.feed(source['response'])
    selected = []
    for row in parser.rows:
        if any(re.search(r'\d{4}/\d\d/\d\d', cell) for cell in row):
            selected.append(row)
    return {'ready': bool(selected), 'station': station, 'datum': 'JMA tide-table datum (DL)',
            'units': 'cm', 'timezone': 'Asia/Tokyo', 'rows': selected,
            'required_start_utc': start.isoformat(), 'required_end_utc': end.isoformat(),
            'note': 'Official rows retained verbatim; do not mix this datum with mean sea level.'}


def hko_tides(source, year, start, end):
    data = source.get('response')
    points = []
    if source['ok'] and isinstance(data, dict):
        for row in data.get('data', []):
            if len(row) < 26:
                continue
            day = dt.datetime(year, int(row[0]), int(row[1]), tzinfo=ZoneInfo('Asia/Hong_Kong'))
            for hour, value in enumerate(row[2:26], 1):
                t = (day + dt.timedelta(hours=hour)).astimezone(UTC)
                try:
                    height = float(value)
                except (ValueError, TypeError):
                    continue
                if start <= t < end:
                    points.append((t, height))
    points.sort()
    return {'station': 'Quarry Bay', 'datum': 'Hong Kong Chart Datum', 'units': 'm',
            'time': [t.isoformat() for t, _ in points], 'height': [v for _, v in points],
            'ready': len(points) == 24, 'astronomical_only': True}


def source_freshness(source, now, max_age_hours=36, *, source_name=None):
    data = source.get('response')
    issued = None
    if source_name == 'cwa/tide_api':
        # The CWA tide envelope is not a warning XML format. This records
        # when the product was sent, not whether its Tamsui edition qualifies.
        try:
            _, issued = _cwa_tide_product(source)
        except (ValueError, ET.ParseError, OverflowError):
            pass
        data = None
    if source_name == CWA_TIDE_PUBLIC_SOURCE:
        try:
            if source.get('ok') is True:
                issued = _cwa_tide_timestamp(data['cwaopendata']['Sent'])
        except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
            pass
        data = None
    if isinstance(data, list) and data and isinstance(data[0], dict):
        stamps = [(row.get('reportDatetime'), row) for row in data if row.get('reportDatetime')]
        if stamps:
            source['per_product_issue_times'] = [{'product': row.get('dataTypeCode'), 'issued_at': stamp} for stamp, row in stamps]
            data = max(stamps, key=lambda pair: parse_time(pair[0]))[1]
        else:
            data = data[0]
    if isinstance(data, dict):
        for key in ('reportDatetime', 'updateTime', 'issueTime'):
            if data.get(key):
                try:
                    issued = parse_time(data[key])
                except (ValueError, TypeError):
                    pass
                break
    elif isinstance(data, str):
        match = re.search(r':Issued:\s*(\d{4} \w{3} \d{1,2} \d{4}) UTC', data)
        if match:
            issued = dt.datetime.strptime(match[1], '%Y %b %d %H%M').replace(tzinfo=UTC)
        if issued is None:
            stamps = re.findall(r"['\"]issued['\"]\s*:\s*['\"](\d{4}/\d\d/\d\d \d\d:\d\d)", data)
            if stamps:
                # CWA Warning_Content.js contains multiple active warnings:
                # the FIRST 'issued' is not necessarily the newest product.
                issued = max(dt.datetime.strptime(stamp, '%Y/%m/%d %H:%M')
                             for stamp in stamps).replace(
                                 tzinfo=ZoneInfo('Asia/Taipei')).astimezone(UTC)
        if issued is None and data.lstrip().startswith('<?xml'):
            try:
                tree = ET.fromstring(data)
                stamp = tree.findtext('.//{*}ReportDateTime') or tree.findtext('./{*}updated')
                if tree.tag == f'{{{CWA_MUNICIPAL_NS}}}cwaopendata':
                    stamp = tree.findtext(f'./{{{CWA_MUNICIPAL_NS}}}sent')
                if stamp:
                    issued = parse_time(stamp)
            except (ValueError, ET.ParseError):
                pass
    source['issued_at_utc'] = issued.isoformat() if issued else None
    source['freshness'] = {'status': 'unverified', 'age_hours': None}
    if issued:
        age = (now-issued).total_seconds()/3600
        source['freshness'] = {'status': 'current' if -1 <= age <= max_age_hours else 'stale', 'age_hours': round(age, 2)}
    return source


def jtwc_system_ids(text):
    """Active western North Pacific system ids (e.g. '31W') named in ABPW.

    Invest areas (90W-99W) are included here; the caller skips warning files
    for them because JTWC issues numbered warnings only for tropical cyclones.
    """
    if not isinstance(text, str):
        return []
    ids = re.findall(r'\b(\d{2}[WE])\s*\([A-Z][A-Z\- ]*\)', text)
    ids += re.findall(r'(?:TYPHOON|TROPICAL STORM|TROPICAL DEPRESSION)\s+(\d{2}[WE])\b', text)
    seen = []
    for value in ids:
        value = value.upper()
        if value not in seen:
            seen.append(value)
    return seen


def warning_feed_entries(text):
    try:
        tree = ET.fromstring(text)
    except (ET.ParseError, TypeError):
        return []
    entries = []
    for item in tree.findall('./{*}entry'):
        title = item.findtext('./{*}title', '')
        content = item.findtext('./{*}content', '')
        if '警報' not in title or not any(v in content for v in ('東京都', '香川県')):
            continue
        for link in item.findall('./{*}link'):
            url = link.attrib.get('href', '')
            if re.fullmatch(r'https://www\.data\.jma\.go\.jp/developer/xml/data/[A-Za-z0-9_]+\.xml', url):
                entries.append({'title': title, 'content': content,
                                'updated': item.findtext('./{*}updated'), 'url': url})
    return entries


def collect_wra_sources(sources):
    """KML templates say nothing about the availability of either CAP product."""
    from ncdr_river_relay import DISTRICT_KEY, DISTRICT_QUALIFIED, SOURCE_KEY, collect_wra_relays, collect_warning_relays, CWA_KEY
    cwa_requested = CWA_PUBLIC_MUNICIPAL_SOURCE in sources or 'cwa/warnings' in sources or 'cwa/official_warning_api' in sources
    if not cwa_requested and 'wra/river_level_warning' not in sources and not (
            DISTRICT_QUALIFIED and 'wra/inundation_warning' in sources):
        return
    try:
        relays = collect_warning_relays() if cwa_requested else collect_wra_relays()
    except Exception as exc:
        # An optional relay must not interrupt the four-city collection.
        products = {SOURCE_KEY: 'RIVER'}
        if cwa_requested:
            products[CWA_KEY] = 'CWA'
        if DISTRICT_QUALIFIED:
            products[DISTRICT_KEY] = 'DISTRICT'
        relays = {key: {'ok': False, 'http_status': None, 'response': None,
                        'fetched_at_utc': iso_now(),
                        'error': {'code': f'NCDR_{product}_ADAPTER_ERROR', 'message': str(exc)[:300]}}
                  for key, product in products.items()}
    for key, relay in relays.items():
        sources[key] = relay
        print(json.dumps({'source': key, 'http': relay['http_status'], 'ok': relay['ok']}), flush=True)


def compact_official(sources):
    """Keep report evidence small; complete pages remain in the raw artifact."""
    result = {}
    for name, source in sources.items():
        if name.split('/')[0] in CITIES or name.startswith('regional/') or name == 'pollen/publication_config':
            continue
        normalized = dict(source)
        if name in ('jma/dust', 'cwa/tide_page', 'cwa/tamsui_tides'):
            normalized['response'] = None
            normalized['response_note'] = 'Full page retained in the raw artifact. Parsed CWA tide events are in taipei.json. JMA map HTML alone is not dust forecast data.'
        elif name == 'jma/warning_feed':
            normalized['response'] = {'entries': warning_feed_entries(source.get('response'))[:30]}
        elif name in ('jma/tokyo_timeline', 'jma/kagawa_timeline') and isinstance(source.get('response'), dict):
            data = dict(source['response'])
            city_code = '1310300' if 'tokyo' in name else '3720100'
            region_code = '130010' if 'tokyo' in name else '370000'
            series = []
            for original in data.get('timeSeries', []):
                row = dict(original)
                for key in ('class10Items', 'class15Items', 'class20Items'):
                    if key in row:
                        row[key] = [v for v in row[key] if v.get('areaCode') in (city_code, region_code)]
                series.append(row)
            data['timeSeries'] = series
            normalized['response'] = data
        elif name.endswith('_warning_xml') and isinstance(source.get('response'), str):
            try:
                tree = ET.fromstring(source['response'])
                codes = ('1310300', '130010', '130000') if '/tokyo_' in name else ('3720100', '370010', '370000')
                normalized['response'] = {
                    'head_xml': ET.tostring(tree.find('./{*}Head'), encoding='unicode'),
                    'applicable_items_xml': [ET.tostring(item, encoding='unicode') for item in tree.findall('.//{*}Item')
                                             if item.findtext('./{*}Area/{*}Code') in codes],
                    'note': 'Full original XML retained in the raw artifact; city/region warning items retained here.',
                }
            except (ET.ParseError, TypeError):
                normalized['response_note'] = 'XML normalization failed; use the raw artifact.'
        result[name] = normalized
    return result


def jma_hourly_tides(source, year, start, end, station):
    points = []
    events = []
    text = source.get('response')
    if source['ok'] and isinstance(text, str):
        for line in text.splitlines():
            if len(line) < 136:
                continue
            try:
                if int(line[72:74]) != year % 100:
                    continue
                day = dt.datetime(year, int(line[74:76]), int(line[76:78]), tzinfo=JST)
                if day.astimezone(UTC) >= end or (day+dt.timedelta(days=1)).astimezone(UTC) <= start:
                    continue
                for hour in range(24):
                    t = (day+dt.timedelta(hours=hour)).astimezone(UTC)
                    height = int(line[hour*3:hour*3+3])
                    if start <= t < end and height != 999:
                        points.append((t, height))
                for kind, offset in [('high', 80), ('low', 108)]:
                    for number in range(4):
                        pos = offset+number*7
                        clock = line[pos:pos+4]
                        if clock == '9999':
                            continue
                        t = (day+dt.timedelta(hours=int(clock[:2]), minutes=int(clock[2:]))).astimezone(UTC)
                        if start <= t < end:
                            events.append({'time': t.isoformat(), 'kind': kind, 'height': int(line[pos+4:pos+7])})
            except (ValueError, IndexError):
                continue
    points.sort(); events.sort(key=lambda v: v['time'])
    return {'station': station, 'datum': 'JMA tide-table datum (DL)', 'units': 'cm',
            'time': [t.isoformat() for t, _ in points], 'height': [v for _, v in points],
            'events': events, 'ready': len(points) == 24 and bool(events), 'astronomical_only': True}


def _qualified_tamsui_window(events, start, end):
    """Return report events only when both edges have continuity witnesses.

    The conservative interval limit is a draft qualification rule bounded
    to this district; an unbracketed source edge is unknown, not complete.
    Adjacent events are evidence, not part of the report.
    """
    if start >= end:
        return None
    timed = sorted((dt.datetime.fromisoformat(row['time']), i, row)
                   for i, row in enumerate(events))
    before = [item for item in timed if item[0] < start]
    inside = [item for item in timed if start <= item[0] < end]
    after = [item for item in timed if item[0] >= end]
    if not before or not after or {r['kind'] for _, _, r in inside} != {'high', 'low'}:
        return None
    bracket = [before[-1], *inside, after[0]]
    for (a, _, left), (b, _, right) in zip(bracket, bracket[1:]):
        if (left['kind'] not in ('high', 'low') or right['kind'] not in ('high', 'low')
                or left['kind'] == right['kind'] or not dt.timedelta(0) < b - a <= dt.timedelta(hours=12)):
            return None
    # Check the witness timestamps as well as interior timestamps for duplicates.
    bracket_times = {stamp for stamp, _, _ in bracket}
    if sum(stamp in bracket_times for stamp, _, _ in timed) != len(bracket_times):
        return None
    return [row for _, _, row in inside]


def cwa_tides(source, start, end):
    parser = TableRows()
    if source['ok'] and isinstance(source.get('response'), str):
        parser.feed(source['response'])
    day = None
    events = []
    for row in parser.rows:
        if not row:
            continue
        match = re.match(r'^(\d\d)/(\d\d)', row[0])
        if match:
            candidates = []
            for year in (start.year-1, start.year, start.year+1):
                try:
                    candidates.append(dt.datetime(year, int(match[1]), int(match[2]), tzinfo=ZoneInfo('Asia/Taipei')))
                except ValueError:
                    pass
            if not candidates:
                continue
            day = min(candidates, key=lambda t: abs((t-start).total_seconds()))
            row = row[1:]
        if day is None or len(row) != 5 or not re.fullmatch(r'\d\d:\d\d', row[1]):
            continue
        try:
            hour, minute = map(int, row[1].split(':'))
            t = (day+dt.timedelta(hours=hour, minutes=minute)).astimezone(UTC)
            if 0 <= hour < 24 and 0 <= minute < 60 and start - dt.timedelta(days=1) <= t < end + dt.timedelta(days=1):
                events.append({'time': t.isoformat(), 'kind': 'high' if row[0] == '滿潮' else 'low' if row[0] == '乾潮' else 'unknown',
                               'height_twvd': int(row[2]), 'height_local_msl': int(row[3]), 'height_chart_datum': int(row[4])})
        except ValueError:
            continue
    events = _qualified_tamsui_window(events, start, end)
    return {'station': 'Tamsui (coastal reference for Taipei)', 'units': 'cm',
            'datums': ['TWVD', 'local mean sea level', 'chart datum'], 'events': events or [],
            'ready': events is not None,
            'hourly_ready': False, 'note': 'Public CWA product provides exact high/low events; no hourly astronomical series has been validated.'}


CWA_TIDE_NAMESPACE = '{urn:cwa:gov:tw:cwacommon:0.1}'
CWA_TAMSUI_LOCATION_ID = '65000100'
CWA_TIDE_DATUM_FIELDS = {
    'height_twvd': 'AboveTWVD',
    'height_local_msl': 'AboveLocalMSL',
    'height_chart_datum': 'AboveChartDatum',
}


def _cwa_tide_required(parent, tag):
    nodes = parent.findall(CWA_TIDE_NAMESPACE + tag)
    if len(nodes) != 1:
        raise ValueError(f'CWA expected one {tag}')
    return nodes[0]


def _cwa_tide_timestamp(value):
    result = dt.datetime.fromisoformat(value.replace('Z', '+00:00'))
    if result.utcoffset() is None:
        raise ValueError('CWA date is missing timezone')
    return result.astimezone(UTC)


def _cwa_tide_product(source):
    """Validate the tide product envelope and return its official issue time."""
    if not isinstance(source, dict) or source.get('ok') is not True:
        raise ValueError('CWA source did not succeed')
    body = source.get('response')
    if not isinstance(body, str) or '<!DOCTYPE' in body or '<!ENTITY' in body:
        raise ValueError('CWA tide product is not a supported XML response')
    root = ET.fromstring(body)
    if (root.tag != CWA_TIDE_NAMESPACE + 'cwaopendata'
            or _cwa_tide_required(root, 'Dataid').text != 'F-A0021-001'):
        raise ValueError('Unexpected CWA tide product')
    return root, _cwa_tide_timestamp(_cwa_tide_required(root, 'Sent').text or '')


def cwa_tide_datastore(source, start, end):
    """Normalize only the official town-level product, never hourly station 1102.

    Missing dates, conflicting entries, an incorrect unit/datum or an
    unrecognized upstream response leave the fallback unqualified.
    """
    ns = CWA_TIDE_NAMESPACE
    require_one = _cwa_tide_required
    stamp = _cwa_tide_timestamp
    taipei = ZoneInfo('Asia/Taipei')
    day = start.astimezone(taipei).date()
    days = set()
    first_neighbor = day - dt.timedelta(days=1)
    last_neighbor = end.astimezone(taipei).date() + dt.timedelta(days=1)
    while day <= (end - dt.timedelta(microseconds=1)).astimezone(taipei).date():
        days.add(day)
        day += dt.timedelta(days=1)

    try:
        root, issued = _cwa_tide_product(source)
        # Use the collector's existing 36 h freshness ceiling as an edition
        # gate, rather than only annotating a stale fallback after selection.
        if not start - dt.timedelta(hours=36) <= issued < start:
            return None
        path = lambda *tags: '/'.join(ns + tag for tag in tags)
        eligible = []
        for resource in root.findall(path('Resources', 'Resource')):
            locations = []
            for location in resource.findall(path('Data', 'TideForecasts', 'Location')):
                ids = [item.text for item in location.findall(ns + 'LocationId')]
                if CWA_TAMSUI_LOCATION_ID in ids:
                    # Look at all IDs before filtering, so conflicting IDs
                    # cannot be accepted or ignored based on document order.
                    if ids != [CWA_TAMSUI_LOCATION_ID]:
                        return None
                    locations.append(location)
            if not locations:
                continue
            metadata = require_one(resource, 'Metadata')
            temporal = require_one(metadata, 'Temporal')
            valid_start = stamp(require_one(temporal, 'StartTime').text or '')
            valid_end = stamp(require_one(temporal, 'EndTime').text or '')
            if not (valid_start <= start < end <= valid_end):
                continue
            units = []
            for element in metadata.findall(path('WeatherElements', 'WeatherElement')):
                tags = [item.text for item in element.findall(ns + 'TagName')]
                if 'TideHeights' in tags:
                    if tags != ['TideHeights']:
                        return None
                    units.append(require_one(element, 'Units').text)
            if units != ['cm']:
                continue
            eligible.extend((location, valid_start, valid_end) for location in locations)
        if len(eligible) != 1:
            return None
        seen_days = set()
        by_time = {}
        location, valid_start, valid_end = eligible[0]
        for row in location.findall(path('TimePeriods', 'Daily')):
            date = dt.date.fromisoformat(require_one(row, 'Date').text or '')
            if not first_neighbor <= date <= last_neighbor:
                continue
            times = row.findall(ns + 'Time')
            if date in seen_days or not times:
                return None
            seen_days.add(date)
            for event in times:
                when = stamp(require_one(event, 'DateTime').text or '')
                if when.astimezone(taipei).date() != date:
                    return None
                if not valid_start <= when < valid_end:
                    continue
                kind = {'滿潮': 'high', '乾潮': 'low'}.get(require_one(event, 'Tide').text)
                if kind is None:
                    return None
                heights = require_one(event, 'TideHeights')
                values = {key: int(require_one(heights, field).text or '')
                          for key, field in CWA_TIDE_DATUM_FIELDS.items()}
                item = {'time': when.isoformat(), 'kind': kind, **values}
                if when in by_time and by_time[when] != item:
                    return None
                by_time[when] = item
        if not days <= seen_days:
            return None
        return _qualified_tamsui_window(by_time.values(), start, end)
    except (ValueError, ET.ParseError, AttributeError, OverflowError):
        return None


CWA_TIDE_FILE_URL = 'https://opendata.cwa.gov.tw/fileapi/v1/opendataapi/F-A0021-001'
CWA_TIDE_FILE_MAX = 24_000_000
CWA_TIDE_FILE_CHUNK = 64 * 1024


def read_cwa_tide_file(response, deadline):
    """Read the whole official file, retaining only the target district and metadata."""
    from xml.parsers import expat

    n = CWA_TIDE_NAMESPACE
    path = tuple(n + k for k in ('cwaopendata', 'Resources', 'Resource', 'Data', 'TideForecasts', 'Location'))
    builder = ET.TreeBuilder()
    parents = []
    parser = expat.ParserCreate(namespace_separator='}')
    parser.buffer_text = True

    def tag(name):
        return '{' + name if '}' in name else name

    def opening(name, attrs):
        if len(parents) >= 64:
            raise ValueError('CWA_XML_DEPTH')
        parents.append(builder.start(tag(name), {tag(k): v for k, v in attrs.items()}))

    def closing(name):
        item = builder.end(tag(name))
        if (tuple(p.tag for p in parents) == path and
                not any(node.text == CWA_TAMSUI_LOCATION_ID for node in item.findall(n + 'LocationId'))):
            parents[-2].remove(item)
            item.clear()
        parents.pop()

    def deny_dtd(*args):
        raise ValueError('CWA_XML_DTD')

    parser.StartElementHandler = opening
    parser.EndElementHandler = closing
    parser.CharacterDataHandler = builder.data
    parser.StartDoctypeDeclHandler = deny_dtd
    parser.ExternalEntityRefHandler = deny_dtd

    expected = response.headers.get('Content-Length')
    if expected is not None:
        expected = int(expected)
        if not 0 < expected <= CWA_TIDE_FILE_MAX:
            raise ValueError('CWA_XML_SIZE')
    reader = getattr(response, 'read1', response.read)
    size = 0
    digest = hashlib.sha256()
    while True:
        if time.monotonic() >= deadline:
            raise TimeoutError('CWA_XML_DEADLINE')
        chunk = reader(CWA_TIDE_FILE_CHUNK)
        if time.monotonic() >= deadline:
            raise TimeoutError('CWA_XML_DEADLINE')
        if not chunk:
            break
        size += len(chunk)
        if size > CWA_TIDE_FILE_MAX:
            raise ValueError('CWA_XML_SIZE')
        digest.update(chunk)
        parser.Parse(chunk, False)
    if expected is not None and expected != size:
        raise ValueError('CWA_XML_TRUNCATED')
    parser.Parse(b'', True)
    return ET.tostring(builder.close(), encoding='unicode'), size, digest.hexdigest()


def _request_cwa_tide_file_inline(token, start, end):
    from xml.parsers.expat import ExpatError

    source = {'url': CWA_TIDE_FILE_URL, 'method': 'GET', 'ok': False, 'http_status': None,
              'fetched_at_utc': iso_now(), 'response': None, 'error': None,
              'issued_at_utc': None, 'model_initialized_at_utc': None}
    remaining = (start - dt.datetime.now(UTC)).total_seconds()
    if remaining <= 0:
        source['error'] = {'code': 'CWA_TIDE_EDITION_CLOSED'}
        return source
    deadline = time.monotonic() + min(remaining, 35)
    params = urllib.parse.urlencode({'Authorization': token, 'format': 'XML'})
    req = urllib.request.Request(CWA_TIDE_FILE_URL + '?' + params, headers={
        'User-Agent': 'EastAsiaWeatherDaily/3.0 (github.com/c933103/weather)',
        'Accept': 'application/xml, text/xml, application/octet-stream',
    })
    try:
        opener = urllib.request.build_opener(TideFileRedirect(token))
        with opener.open(req, timeout=min(remaining, 8)) as response:
            source['http_status'] = response.status
            if response.status != 200:
                raise ValueError('CWA_XML_NOT_FULL_RESPONSE')
            xml_text, size, digest = read_cwa_tide_file(response, deadline)
            source.update(response_completed_at_utc=iso_now(), upstream_bytes=size,
                          upstream_sha256=digest)
        if dt.datetime.fromisoformat(source['response_completed_at_utc']) >= start:
            source['error'] = {'code': 'CWA_TIDE_EDITION_CLOSED'}
            return source
        source.update(ok=True, response=xml_text)
        if cwa_tide_datastore(source, start, end) is None:
            source.update(ok=False, response=None, error={'code': 'CWA_TIDE_UNQUALIFIED'})
            return source
        source['issued_at_utc'] = dt.datetime.fromisoformat(
            ET.fromstring(xml_text).findtext(CWA_TIDE_NAMESPACE + 'Sent')).astimezone(UTC).isoformat()
    except urllib.error.HTTPError as exc:
        source.update(http_status=exc.code, error={'code': 'CWA_TIDE_HTTP'})
        exc.close()
    except (ValueError, ExpatError, OSError, HTTPException):
        # Never retain untrusted bodies or signed/credential-bearing URLs on error.
        source.update(ok=False, response=None, error={'code': 'CWA_TIDE_TRANSFER_OR_XML'})
    return source


def request_cwa_tide_file(token, start, end):
    """Limit the whole transfer (including slow DNS, headers, and body)."""
    import subprocess

    safe = {'url': CWA_TIDE_FILE_URL, 'method': 'GET', 'ok': False,
            'http_status': None, 'fetched_at_utc': iso_now(), 'response': None,
            'issued_at_utc': None, 'model_initialized_at_utc': None}
    before = dt.datetime.now(UTC)
    budget = min(35.0, (start - before).total_seconds())
    if budget <= 0:
        safe['error'] = {'code': 'CWA_TIDE_EDITION_CLOSED'}
        return safe
    env = {k: os.environ[k] for k in ('HTTPS_PROXY', 'https_proxy', 'HTTP_PROXY',
           'http_proxy', 'NO_PROXY', 'no_proxy', 'SSL_CERT_FILE', 'SSL_CERT_DIR')
           if k in os.environ}
    try:
        completed = subprocess.run(
            [sys.executable, str(Path(__file__).resolve()), '--cwa-tide-file-worker'],
            input=json.dumps([token, start.isoformat(), end.isoformat()]),
            text=True, encoding='utf-8', env=env, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, check=True, timeout=budget)
        outcome = json.loads(completed.stdout)
        if dt.datetime.now(UTC) >= start:
            safe['error'] = {'code': 'CWA_TIDE_EDITION_CLOSED'}
            return safe
        if not isinstance(outcome, dict) or outcome.get('url') != CWA_TIDE_FILE_URL:
            raise ValueError('invalid isolated tide result')
        return outcome
    except subprocess.TimeoutExpired:
        safe['error'] = {'code': 'CWA_TIDE_WALL_DEADLINE'}
    except (subprocess.SubprocessError, OSError, ValueError):
        safe['error'] = {'code': 'CWA_TIDE_WORKER_FAILED'}
    return safe


def _cwa_tide_file_worker():
    token, start, end = json.load(sys.stdin)
    result = _request_cwa_tide_file_inline(
        token, dt.datetime.fromisoformat(start), dt.datetime.fromisoformat(end))
    print(json.dumps(result, ensure_ascii=True), flush=True)
    return 0



CWA_TIDE_CATALOG_URL = 'https://data.gov.tw/dataset/7038'

class CWATideCatalogLinks(HTMLParser):

    def __init__(self):
        super().__init__()
        self.links = []
        self.current = None

    def handle_starttag(self, tag, attrs):
        if tag == 'a':
            self.current = [dict(attrs).get('href', ''), '']

    def handle_data(self, data):
        if self.current is not None:
            self.current[1] += data

    def handle_endtag(self, tag):
        if tag == 'a' and self.current is not None:
            self.links.append(self.current)
            self.current = None

def select_cwa_tide_catalog(doc):
    parser = CWATideCatalogLinks()
    parser.feed(doc)
    urls = set()
    for href, txt in parser.links:
        u = urllib.parse.urljoin(CWA_TIDE_CATALOG_URL, href)
        p = urllib.parse.urlparse(u)
        if 'JSON' in txt.upper() and p.scheme == 'https' and (p.hostname == 'opendata.cwa.gov.tw') and (not p.username) and (not p.password) and (p.port in (443, None)) and (p.path.rstrip('/') == urllib.parse.urlsplit(CWA_TIDE_FILE_URL).path):
            urls.add(u)
    if len(urls) != 1:
        raise ValueError('public resource ambiguous or missing')
    return urls.pop()

class PublicResourceError(ValueError):

    def __init__(self, reason, host=None, scheme=None):
        self.reason = reason
        self.host = host
        self.scheme = scheme
CWA_FILE_HOST = 'cwaopendata.s3.ap-northeast-1.amazonaws.com'

def _cwa_public_redirect_allowed(old, new):
    a = urllib.parse.urlsplit(old)
    b = urllib.parse.urlsplit(new)
    if b.scheme != 'https' or b.username or b.password or (b.port not in (443, None)):
        return False
    return (a.hostname, b.hostname) == ('opendata.cwa.gov.tw', CWA_FILE_HOST) or a.hostname == b.hostname == 'data.gov.tw'

class PublicRedirect(urllib.request.HTTPRedirectHandler):
    max_redirections = 2

    def http_error_302(self, req, fp, code, msg, headers):
        # urllib drains intermediate responses with an unbounded read.
        # Close the real body first, retaining its URL and hop validation.
        fp.close()
        with io.BytesIO() as empty:
            return super().http_error_302(req, empty, code, msg, headers)

    http_error_301 = http_error_303 = http_error_307 = http_error_308 = http_error_302

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not _cwa_public_redirect_allowed(req.full_url, newurl):
            n = urllib.parse.urlsplit(newurl)
            raise PublicResourceError('redirect_host', n.hostname if n.hostname and re.fullmatch('[a-z0-9.-]{1,120}', n.hostname) else None, n.scheme)
        return super().redirect_request(req, fp, code, msg, headers, newurl)

class TideFileRedirect(PublicRedirect):
    """Close intermediate XML bodies and allow only the CWA file delivery hop."""
    max_redirections = 1

    def __init__(self, token):
        super().__init__()
        self._token = token

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        dest = urllib.parse.urlsplit(newurl)
        if (dest.netloc.lower() not in (CWA_FILE_HOST, CWA_FILE_HOST + ':443')
                or self._token in urllib.parse.unquote_plus(newurl)
                or any(key.lower() == 'authorization' for key, _ in
                       urllib.parse.parse_qsl(dest.query, keep_blank_values=True))):
            raise ValueError('CWA_XML_REDIRECT_REJECTED')
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _retrieve_cwa_public(url, limit):
    opener = urllib.request.build_opener(PublicRedirect())
    with opener.open(urllib.request.Request(url, headers={'User-Agent': 'EastAsiaWeatherDaily/3.0 (github.com/c933103/weather)'}), timeout=25) as r:
        old = urllib.parse.urlsplit(url)
        new = urllib.parse.urlsplit(r.geturl())
        if (old.scheme, old.hostname) != (new.scheme, new.hostname) and (not _cwa_public_redirect_allowed(url, r.geturl())):
            raise PublicResourceError('redirect_host', new.hostname if new.hostname and re.fullmatch('[a-z0-9.-]{1,120}', new.hostname) else None, new.scheme)
        if r.status != 200:
            raise PublicResourceError('http_status')
        expected = r.headers.get('Content-Length')
        if expected is not None and (not 0 < int(expected) <= limit):
            raise PublicResourceError('body_limit')
        b = r.read(limit + 1)
        if expected is not None and len(b) != int(expected):
            raise PublicResourceError('truncated')
        if len(b) > limit:
            raise PublicResourceError('body_limit')
        return (b, r.status, new.hostname)

def _cwa_json_pairs(pairs):
    result = {}
    for k, v in pairs:
        if k in result:
            raise ValueError('duplicate JSON key')
        result[k] = v
    return result

def _cwa_json_repeat(x):
    if isinstance(x, dict):
        return [x]
    if isinstance(x, list) and all((isinstance(y, dict) for y in x)):
        return x
    raise ValueError('invalid repeated element')

def _cwa_json_objects(node, *path):
    nodes = _cwa_json_repeat(node)
    for key in path:
        nxt = []
        for item in nodes:
            nxt.extend(_cwa_json_repeat(item[key]))
        nodes = nxt
    return nodes

def _cwa_json_one(node, *path):
    things = _cwa_json_objects(node, *path)
    if len(things) != 1:
        raise ValueError('expected singleton metadata element')
    return things[0]

def _cwa_json_integer(v):
    if type(v) == int:
        return v
    if isinstance(v, str) and re.fullmatch('-?\\d+', v):
        return int(v)
    raise ValueError('invalid height')

def _public_tide_qualified(doc, start, end, trace):
    """Qualify the exact issued district and retain only validated metadata and events."""
    if start >= end:
        return None
    r = doc['cwaopendata']
    trace['stage'] = 'envelope'
    if not isinstance(r, dict) or r['Dataid'] != 'F-A0021-001' or r['Status'] != 'Actual' or (r['MsgType'] != 'Issue') or (r['Scope'] != 'Public'):
        return None
    issued = _cwa_tide_timestamp(r['Sent'])
    trace['issued_at_utc'] = issued.isoformat()
    if not start - dt.timedelta(hours=36) <= issued < start:
        return None
    trace['stage'] = 'resource'
    eligible = []
    for resource in _cwa_json_objects(r, 'Resources', 'Resource'):
        locations = [x for x in _cwa_json_objects(resource, 'Data', 'TideForecasts', 'Location') if str(x.get('LocationId')) == '65000100']
        if not locations:
            continue
        metadata = _cwa_json_one(resource, 'Metadata')
        trace['metadata_fields'] = sorted((k for k in metadata if re.fullmatch('[A-Za-z][A-Za-z0-9_]{0,60}', k)))
        trace['stage'] = 'temporal'
        temporal = _cwa_json_one(metadata, 'Temporal')
        vs = _cwa_tide_timestamp(temporal['StartTime'])
        ve = _cwa_tide_timestamp(temporal['EndTime'])
        trace['valid_start_utc'] = vs.isoformat()
        trace['valid_end_utc'] = ve.isoformat()
        if not vs <= start < end <= ve:
            continue
        trace['stage'] = 'units'
        elements = _cwa_json_objects(metadata, 'WeatherElements', 'WeatherElement')
        units = [x['Units'] for x in elements if x.get('TagName') == 'TideHeights']
        trace['tide_units'] = units if all((isinstance(x, str) and len(x) < 10 for x in units)) else []
        if units != ['cm']:
            continue
        eligible.extend(((x, vs, ve) for x in locations))
    trace['eligible_resource_locations'] = len(eligible)
    if len(eligible) != 1:
        return None
    loc, vs, ve = eligible[0]
    trace['stage'] = 'daily'
    compact_days = []
    tz = ZoneInfo('Asia/Taipei')
    day = start.astimezone(tz).date()
    last = (end - dt.timedelta(microseconds=1)).astimezone(tz).date()
    required = set()
    while day <= last:
        required.add(day)
        day += dt.timedelta(days=1)
    first_neighbor = min(required) - dt.timedelta(days=1)
    last_neighbor = max(required) + dt.timedelta(days=1)
    seen_days = set()
    out = {}
    for daily in _cwa_json_objects(loc, 'TimePeriods', 'Daily'):
        date = dt.date.fromisoformat(daily['Date'])
        if not first_neighbor <= date <= last_neighbor:
            continue
        times = _cwa_json_repeat(daily['Time'])
        if date in seen_days or not times:
            return None
        seen_days.add(date)
        compact_times = []
        for event in times:
            when = _cwa_tide_timestamp(event['DateTime'])
            if when.astimezone(tz).date() != date:
                return None
            if not vs <= when < ve:
                continue
            kind = {'滿潮': 'high', '乾潮': 'low'}.get(event['Tide'])
            if kind is None:
                return None
            heights = _cwa_json_one(event, 'TideHeights')
            row = {'time': when.isoformat(), 'kind': kind, **{k: _cwa_json_integer(heights[v]) for k, v in CWA_TIDE_DATUM_FIELDS.items()}}
            if when in out:
                return None
            out[when] = row
            compact_times.append({'DateTime': when.isoformat(), 'Tide': event['Tide'], 'TideHeights': {v: row[k] for k, v in CWA_TIDE_DATUM_FIELDS.items()}})
        if compact_times:
            compact_days.append({'Date': date.isoformat(), 'Time': compact_times})
    trace['seen_days'] = sorted((x.isoformat() for x in seen_days))
    if not required <= seen_days:
        return None
    trace['stage'] = 'bracket'
    events = _qualified_tamsui_window(out.values(), start, end)
    if events is None:
        return None
    compact = {'cwaopendata': {'Dataid': 'F-A0021-001', 'Status': 'Actual', 'MsgType': 'Issue', 'Scope': 'Public', 'Sent': issued.isoformat(), 'Resources': {'Resource': {'Metadata': {'Temporal': {'StartTime': vs.isoformat(), 'EndTime': ve.isoformat()}, 'WeatherElements': {'WeatherElement': {'TagName': 'TideHeights', 'Units': 'cm'}}}, 'Data': {'TideForecasts': {'Location': {'LocationId': CWA_TAMSUI_LOCATION_ID, 'TimePeriods': {'Daily': compact_days}}}}}}}}
    return (events, compact)


CWA_TIDE_PUBLIC_SOURCE = 'cwa/tide_public_catalog'


def cwa_public_tide_events(source, start, end):
    if not isinstance(source, dict) or source.get('ok') is not True:
        return None
    try:
        result = _public_tide_qualified(source['response'], start, end, {})
        return result[0] if result is not None else None
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError, RecursionError):
        return None


def _public_tide_source():
    return {'url': CWA_TIDE_CATALOG_URL, 'method': 'GET', 'ok': False, 'http_status': None,
            'fetched_at_utc': iso_now(), 'response': None, 'error': None,
            'issued_at_utc': None, 'model_initialized_at_utc': None}


def _request_cwa_public_tide_inline(start, end):
    source = _public_tide_source()
    if dt.datetime.now(UTC) >= start:
        source['error'] = {'code': 'CWA_TIDE_EDITION_CLOSED'}
        return source
    stage = 'catalog'
    try:
        body, status, host = _retrieve_cwa_public(CWA_TIDE_CATALOG_URL, 3*1024*1024)
        source.update(catalog_http_status=status, catalog_sha256=hashlib.sha256(body).hexdigest())
        stage = 'select'
        resource = select_cwa_tide_catalog(body.decode('utf-8'))
        stage = 'file'
        body, status, host = _retrieve_cwa_public(resource, 32*1024*1024)
        source.update(http_status=status, upstream_bytes=len(body),
                      upstream_sha256=hashlib.sha256(body).hexdigest(), upstream_host=host)
        stage = 'qualify'
        result = _public_tide_qualified(json.loads(body, object_pairs_hook=_cwa_json_pairs), start, end, {})
        if result is None:
            source['error'] = {'code': 'CWA_TIDE_PUBLIC_UNQUALIFIED'}
        elif dt.datetime.now(UTC) >= start:
            source['error'] = {'code': 'CWA_TIDE_EDITION_CLOSED'}
        else:
            _, compact = result
            source.update(ok=True, response=compact,
                response_completed_at_utc=iso_now(),
                issued_at_utc=_cwa_tide_timestamp(compact['cwaopendata']['Sent']).isoformat())
    except urllib.error.HTTPError as exc:
        source.update(http_status=exc.code, error={'code': 'CWA_TIDE_PUBLIC_HTTP', 'stage':stage})
        exc.close()
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError, RecursionError, OSError, HTTPException):
        source['error'] = {'code': 'CWA_TIDE_PUBLIC_TRANSFER_OR_JSON', 'stage': stage}
    return source


def request_cwa_public_tide(start, end):
    """One bounded low-volume catalog fallback; never send CWA_API_KEY."""
    import subprocess
    safe = _public_tide_source()
    budget = min(35.0, (start-dt.datetime.now(UTC)).total_seconds())
    if budget <= 0:
        safe['error'] = {'code': 'CWA_TIDE_EDITION_CLOSED'}
        return safe
    env = {k: os.environ[k] for k in ('HTTPS_PROXY', 'https_proxy', 'HTTP_PROXY',
           'http_proxy', 'NO_PROXY', 'no_proxy', 'SSL_CERT_FILE', 'SSL_CERT_DIR') if k in os.environ}
    try:
        completed = subprocess.run(
            [sys.executable, str(Path(__file__).resolve()), '--cwa-public-tide-worker'],
            input=json.dumps([start.isoformat(), end.isoformat()]),
            text=True, encoding='utf-8', env=env, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, check=True, timeout=budget)
        outcome = json.loads(completed.stdout)
        if dt.datetime.now(UTC) >= start:
            safe['error'] = {'code': 'CWA_TIDE_EDITION_CLOSED'}
            return safe
        if not isinstance(outcome, dict) or outcome.get('url') != CWA_TIDE_CATALOG_URL:
            raise ValueError('invalid isolated public tide result')
        return outcome
    except subprocess.TimeoutExpired:
        safe['error'] = {'code': 'CWA_TIDE_PUBLIC_WALL_DEADLINE'}
    except (subprocess.SubprocessError, OSError, ValueError):
        safe['error'] = {'code': 'CWA_TIDE_PUBLIC_WORKER_FAILED'}
    return safe


def _cwa_public_tide_worker():
    start, end = json.load(sys.stdin)
    result = _request_cwa_public_tide_inline(dt.datetime.fromisoformat(start), dt.datetime.fromisoformat(end))
    print(json.dumps(result, ensure_ascii=True), flush=True)
    return 0


def next_tide_source(completed_name, sources, has_authenticated, start, end):
    """Start at most one alternative, in strict HTML/XML/public JSON order."""
    if completed_name == 'cwa/tamsui_tides':
        if cwa_tides(sources[completed_name], start, end)['ready']:
            return None
        return 'cwa/tide_api' if has_authenticated else CWA_TIDE_PUBLIC_SOURCE
    if completed_name == 'cwa/tide_api' and cwa_tide_datastore(sources[completed_name], start, end) is None:
        return CWA_TIDE_PUBLIC_SOURCE
    return None


def replaced_tide_source(name, selected):
    return (selected in ('cwa/tide_api', CWA_TIDE_PUBLIC_SOURCE) and name == 'cwa/tamsui_tides'
            or selected == CWA_TIDE_PUBLIC_SOURCE and name == 'cwa/tide_api')


def tamsui_extrema(sources, start, end):
    result = cwa_tides(sources.get('cwa/tamsui_tides') or {'ok': False}, start, end)
    result['event_source'] = 'cwa/tamsui_tides' if result['ready'] else None
    if not result['ready']:
        events = cwa_tide_datastore(sources.get('cwa/tide_api'), start, end)
        if events is not None:
            result.update(events=events, ready=True, event_source='cwa/tide_api',
                          note='CWA Tamsui town forecast provides high/low events; hourly station 1102 remains reference only.')
    if not result['ready']:
        events = cwa_public_tide_events(sources.get(CWA_TIDE_PUBLIC_SOURCE), start, end)
        if events is not None:
            result.update(events=events, ready=True, event_source=CWA_TIDE_PUBLIC_SOURCE,
                          note='CWA public catalog issued Tamsui JSON; hourly station 1102 remains reference only.')
    return result


def all_city_hourly_tides_ready(cities):
    """Hourly-tide completeness for the collection's hard gate.

    For Hong Kong, Tokyo and Takamatsu the official tide product IS the
    hourly series, so 24 hourly points (or a ready hourly reference) are
    required. Taipei is different: CWA's public tide product for Tamsui
    is the official high/low event table (cwa_tides above), and the
    ocean platform's hourly series for Danshuei station 1102 is retained
    as a reference only — no computed product reads it. By the
    2026-11-12 collection that platform was answering HTTP 200 with an
    empty chart_data for every station and every date tested, which
    failed the whole run
    (43092342505) even though Taipei's event table was ready and every
    product was produced. A ready Taipei event table therefore
    satisfies this gate for Taipei; the missing reference series stays
    recorded in quality (taipei_hourly_reference_ready + a reason).
    """
    for city in cities:
        tide = city.get('astronomical_tide') or {}
        if len(tide.get('time', [])) == 24:
            continue
        if (tide.get('hourly_reference') or {}).get('ready') is True:
            continue
        if city.get('key') == 'taipei' and tide.get('ready'):
            continue
        return False
    return True


def build_jobs(day):
    from specialists import build_specialist_jobs
    jobs = {}
    for key, (_, lat, lon, _) in CITIES.items():
        coord = {'latitude': lat, 'longitude': lon, 'timezone': 'GMT'}
        jobs[f'{key}/ifs'] = (CITY_FORECAST_URL, {
            **coord, 'models': 'ecmwf_ifs', 'hourly': ','.join(CORE_FIELDS),
            'forecast_days': 3, 'past_days': 2, 'wind_speed_unit': 'ms', 'precipitation_unit': 'mm'}, True)
        # Dedicated long IFS series for the per-city monsoon digest ONLY:
        # it must cover the digest's full 7-day window (window start
        # + 169 hourly stamps) with margin for scheduling slip, so it
        # runs forecast_days 10 / past_days 1 with just MONSOON_FIELDS.
        # No other product reads this series; the 24-hour products, the
        # charts and every other calculation keep using the core series.
        jobs[f'{key}/ifs_monsoon'] = (CITY_FORECAST_URL, {
            **coord, 'models': 'ecmwf_ifs', 'hourly': ','.join(MONSOON_FIELDS),
            'forecast_days': 10, 'past_days': 1, 'wind_speed_unit': 'ms'}, True)
        # The pinned 06 JST report starts on the preceding UTC day if
        # collecting after midnight. Keep its original hourly window.
        jobs[f'{key}/air'] = ('https://air-quality-api.open-meteo.com/v1/air-quality', {
            **coord, 'domains': 'cams_global', 'hourly': ','.join(AIR_FIELDS),
            'forecast_days': 3, 'past_days': 1}, True)
        # NOAA GFS as the independent second model for every city: cross-check
        # for the ECMWF IFS values and the frost limb (soil temperature).
        jobs[f'{key}/gfs'] = (CITY_FORECAST_URL, {
            **coord, 'models': 'gfs_seamless', 'hourly': ','.join(GFS_FIELDS),
            'forecast_days': 3, 'past_days': 2, 'wind_speed_unit': 'ms', 'precipitation_unit': 'mm'}, True)
        if key in ('hong_kong', 'tokyo_minato'):
            jobs[f'{key}/ifs_long'] = (CITY_FORECAST_URL, {
                **coord, 'models': 'ecmwf_ifs', 'hourly': 'temperature_2m,weather_code',
                'forecast_days': 16, 'past_days': 1}, True)
            jobs[f'{key}/ec46'] = ('https://seasonal-api.open-meteo.com/v1/seasonal', {
                **coord, 'models': 'ecmwf_ec46_ensemble_mean',
                'hourly': 'temperature_2m,weather_code,temperature_2m_min,temperature_2m_max',
                'forecast_days': 31}, True)
            # Individual EC46 members for the tail icons: the ensemble mean's
            # weather_code is not a categorical forecast, so daily icons past
            # the IFS tiers come from member probabilities instead.
            jobs[f'{key}/ec46_members'] = ('https://seasonal-api.open-meteo.com/v1/seasonal', {
                **coord, 'models': 'ecmwf_ec46',
                'hourly': 'precipitation,cloud_cover,snowfall,temperature_2m',
                'forecast_days': 31}, True)
        # Provisional grids are raw evidence, never validated urban flood forecasts.
        jobs[f'{key}/glofas_unvalidated'] = ('https://flood-api.open-meteo.com/v1/flood', {
            'latitude': lat, 'longitude': lon, 'daily': 'river_discharge,river_discharge_mean,river_discharge_max,river_discharge_p25,river_discharge_p75',
            'forecast_days': 3}, False)
    # Use actual coastal coordinates for sea-level reference; not inland Taipei.
    for key, lat, lon in [('hong_kong', 22.291, 114.214), ('taipei', 25.180, 121.410),
                          ('tokyo_minato', 35.650, 139.770), ('takamatsu', 34.365, 134.050)]:
        jobs[f'{key}/marine_reference'] = ('https://marine-api.open-meteo.com/v1/marine', {
            'latitude': lat, 'longitude': lon, 'hourly': 'sea_level_height_msl,wave_height,wave_period',
            'forecast_days': 3, 'timezone': 'GMT'}, True)
    fixed = {
        'hko/forecast': 'https://data.weather.gov.hk/weatherAPI/opendata/weather.php?dataType=fnd&lang=en',
        'hko/warnings': 'https://data.weather.gov.hk/weatherAPI/opendata/weather.php?dataType=warningInfo&lang=en',
        'hko/warning_summary': 'https://data.weather.gov.hk/weatherAPI/opendata/weather.php?dataType=warnsum&lang=en',
        'hko/local_forecast': 'https://data.weather.gov.hk/weatherAPI/opendata/weather.php?dataType=flw&lang=en',
        'jma/tokyo_forecast': 'https://www.jma.go.jp/bosai/forecast/data/forecast/130000.json',
        'jma/kagawa_forecast': 'https://www.jma.go.jp/bosai/forecast/data/forecast/370000.json',
        'jma/tokyo_warnings': 'https://www.jma.go.jp/bosai/warning/data/r8/130000.json',
        'jma/kagawa_warnings': 'https://www.jma.go.jp/bosai/warning/data/r8/370000.json',
        'jma/tokyo_risk': 'https://www.jma.go.jp/bosai/probability/data/probability/r8/130000.json',
        'jma/kagawa_risk': 'https://www.jma.go.jp/bosai/probability/data/probability/r8/370000.json',
        'jma/tokyo_timeline': 'https://www.jma.go.jp/bosai/warning_timeline/data/130000.json',
        'jma/kagawa_timeline': 'https://www.jma.go.jp/bosai/warning_timeline/data/370000.json',
        'jma/river_flood_warnings': 'https://www.jma.go.jp/bosai/flood/data/r8/flood_xml.json',
        'wra/inundation_public_index': 'https://opendata.wra.gov.tw/cloud/5982FloodWarningOfDisasterPreventionInformation/286-%E9%98%B2%E7%81%BD%E8%B3%87%E8%A8%8A_%E6%B7%B9%E6%B0%B4%E8%AD%A6%E6%88%92.kml',
        'wra/inundation_warning': 'https://fhy.wra.gov.tw/pub_web_2011/kml/KmlShare/NewstFloodWarm.kml',
        'wra/river_level_warning': 'https://fhy.wra.gov.tw/pub_web_2011/kml/KmlShare/NewstWaterWarm.kml',
        'hko/flood_information': 'https://www.hko.gov.hk/en/wservice/warning/flood.htm',
        'cwa/warnings': 'https://www.cwa.gov.tw/Data/js/warn/Warning_Content.js',
        CWA_PUBLIC_MUNICIPAL_SOURCE: 'https://cwaopendata.s3.ap-northeast-1.amazonaws.com/Warning/W-C0033-001.xml',
        'cwa/tide_index': 'https://www.cwa.gov.tw/Data/js/fcst/Tide_Time_Data.js',
        'cwa/tide_page': 'https://www.cwa.gov.tw/V8/C/M/tide.html',
        'cwa/tamsui_tides': 'https://www.cwa.gov.tw/V8/C/M/Fishery/tide_30day_MOD/T500010.html',
        'jma/dust': 'https://www.jma.go.jp/bosai/map.html#contents=kosa',
        'jma/warning_feed': 'https://www.data.jma.go.jp/developer/xml/feed/extra.xml',
        'nict/report_latest': 'https://swc.nict.go.jp/data/api/report-ja-daily-latest.json',
        'swpc/alerts': 'https://services.swpc.noaa.gov/products/alerts.json',
        'swpc/three_day': 'https://services.swpc.noaa.gov/text/3-day-forecast.txt',
        'swpc/geomag': 'https://services.swpc.noaa.gov/text/3-day-geomag-forecast.txt',
        'swpc/outlook_27_day': 'https://services.swpc.noaa.gov/text/27-day-outlook.txt',
        'jtwc/outlook': 'https://www.metoc.navy.mil/jtwc/products/abpwweb.txt',
        'gtsm/blueearth_status': 'https://blueearthdata.org/',
    }
    jobs.update({name: (url, None, False) for name, url in fixed.items()})
    from official_outlook import JMA_GUIDANCE, JMA_ISSUED, STATIONS, hko_graph_url
    for key, (_, _, station, _) in STATIONS.items():
        jobs[f'jma/{key}_twoweek_guidance'] = (JMA_GUIDANCE.format(station=station), None, False)
        jobs[f'jma/{key}_twoweek_issued'] = (JMA_ISSUED.format(station=station), None, False)
    for kind in ('min', 'max'):
        jobs[f'hko/extended_{kind}'] = (hko_graph_url(kind), None, 'HKO_PNG')
    jobs['cwa/tamsui_hourly_tide'] = ('https://ocean.cwa.gov.tw/V2/map_common/get_station_info', {
        'end_time': dt.datetime.combine(day, dt.time(5)).strftime('%Y-%m-%d %H:%M:%S'),
        'station_id': '1102', 'kind': 'tide'}, 'POST')
    start = day
    stop = day + dt.timedelta(days=1)
    for key, station in [('tokyo_minato', 'TK'), ('takamatsu', 'TA')]:
        for year in {start.year, stop.year}:
            jobs[f'{key}/hourly_tide_{year}'] = (f'https://www.data.jma.go.jp/kaiyou/data/db/tide/suisan/txt/{year}/{station}.txt', None, False)
        jobs[f'{key}/official_tide'] = ('https://www.data.jma.go.jp/kaiyou/db/tide/suisan/suisan.php', {
            'stn': station, 'ys': start.year, 'ms': start.month, 'ds': start.day,
            'ye': stop.year, 'me': stop.month, 'de': stop.day, 'S_HILO': 'on', 'S_TIDE': 'on', 'LV': 'DL'}, False)
    for offset in (0, 1):
        date = day+dt.timedelta(days=offset)
        jobs[f'hko/tide_{offset}'] = ('https://data.weather.gov.hk/weatherAPI/opendata/opendata.php', {
            'dataType': 'HHOT', 'station': 'QUB', 'year': date.year,
            'month': date.month, 'day': date.day, 'rformat': 'json'}, False)
        jobs[f'hko/tide_extremes_{offset}'] = ('https://data.weather.gov.hk/weatherAPI/opendata/opendata.php', {
            'dataType': 'HLT', 'station': 'QUB', 'year': date.year,
            'month': date.month, 'day': date.day, 'rformat': 'json'}, False)
    jobs[CWA_TIDE_PUBLIC_SOURCE] = (CWA_TIDE_CATALOG_URL, None, 'CWA_TIDE_PUBLIC_JSON')
    token = os.getenv('CWA_API_KEY')
    if token:
        # This URL is redacted before serialization, including failed attempts.
        jobs['cwa/tide_api'] = (CWA_TIDE_FILE_URL, {'Authorization': token}, 'CWA_TIDE_XML')
        # Official municipality warning product: W-C0033-001.  Keep the
        # existing public JS as an independent fallback when the API fails.
        jobs['cwa/official_warning_api'] = (
            'https://opendata.cwa.gov.tw/api/v1/rest/datastore/W-C0033-001',
            {'Authorization': token, 'format': 'XML'}, False)
        # Taipei's local-observatory forecast (CWA county forecast, one week).
        jobs['cwa/forecast'] = ('https://opendata.cwa.gov.tw/api/v1/rest/datastore/F-C0032-001',
                                {'Authorization': token, 'format': 'JSON', 'locationName': '臺北市'}, False)
    jobs.update(build_specialist_jobs(CITIES))
    from weathernext import jobs as weathernext_jobs
    jobs.update(weathernext_jobs(CITIES))
    return jobs


def redact_secrets(value):
    if isinstance(value, dict):
        return {k: redact_secrets(v) for k, v in value.items()}
    if isinstance(value, list):
        return [redact_secrets(v) for v in value]
    if isinstance(value, str):
        for name in ('CWA_API_KEY',):
            token = os.getenv(name)
            if token:
                value = value.replace(token, '[REDACTED]').replace(urllib.parse.quote_plus(token), '[REDACTED]')
        value = re.sub(r'(Authorization=)[^&\s]+', r'\1[REDACTED]', value, flags=re.I)
    return value


def collector_identity(local_commit=None):
    """Bind local artifacts to the verified source revision at collection start."""
    if local_commit is None:
        return os.getenv('GITHUB_SHA'), os.getenv('GITHUB_RUN_ID')
    if not re.fullmatch(r'[0-9a-f]{40}', local_commit):
        raise ValueError('INVALID_LOCAL_COLLECTOR_COMMIT')
    if os.getenv('GITHUB_ACTIONS') == 'true' or os.getenv('GITHUB_RUN_ID'):
        raise ValueError('LOCAL_COLLECTOR_COMMIT_NOT_ALLOWED_IN_ACTIONS')
    return local_commit, None


def collect(day, out, *, local_commit=None):
    from specialists import extract_snow, extract_pollen, extract_region, extract_temperature_ensemble, extract_ec46_daily, REGIONS
    from coastal import collect_coastal
    from official_outlook import collect_hko_graphic, normalize
    now = dt.datetime.now(UTC)
    start = dt.datetime.combine(day, dt.time(6), JST).astimezone(UTC)
    end = start+dt.timedelta(hours=24)
    long_end = start+dt.timedelta(hours=384)
    chart_end = start+dt.timedelta(hours=320)
    revision, workflow_run_id = collector_identity(local_commit)
    root = {'schema': MANIFEST_SCHEMA, 'phase': 'collection',
            'reader': {'min_reader_version': 2,
                       'pin': 'reader scripts are used at this collector commit, never refreshed from floating main'},
            'target_date_jst': day.isoformat(), 'collection_utc': now.isoformat(),
            'window_start_utc': start.isoformat(), 'window_end_utc': end.isoformat(),
            'long_end_utc': long_end.isoformat(), 'chart_end_utc': chart_end.isoformat(), 'cities': {}, 'sources': {},
            'collector_commit': revision, 'workflow_run_id': workflow_run_id,
            'quality': {'ready': False, 'core_24h_ready': False, 'air_24h_ready': False,
                        'chart_320h_ready': False, 'reasons': []}}
    jobs = build_jobs(day)
    tide_fallback = jobs.get('cwa/tide_api')
    cooldown = RateLimitCooldown()
    with (tempfile.TemporaryDirectory(prefix='weather-coastal-') as coastal_cache,
          futures.ThreadPoolExecutor(max_workers=8) as pool,
          futures.ThreadPoolExecutor(max_workers=OPEN_METEO_WORKERS) as forecast_pool):
        coastal_future = pool.submit(collect_coastal, start, end, now, coastal_cache)
        ifs_deadline = time.monotonic() + IFS_CYCLONE_BUDGET
        ifs_cyclone_futures = {stream: pool.submit(collect_tracks, now, stream, deadline=ifs_deadline)
                               for stream in IFS_CYCLONE_STREAMS}
        pending = {}
        forecast_pending = set()
        forecast_phases = {1: [], 2: [], 3: []}

        def submit_source(name, spec, executor, managed=False):
            url, params, kind = spec
            if kind == 'CWA_TIDE_PUBLIC_JSON':
                pending[executor.submit(request_cwa_public_tide, start, end)] = name
                return
            if kind == 'CWA_TIDE_XML':
                pending[executor.submit(request_cwa_tide_file, params['Authorization'], start, end)] = name
                return
            if kind == 'HKO_PNG':
                # Never write source images into the public output or CI artifact.
                private = os.getenv('WEATHER_PRIVATE_HKO_DIR')
                if private and os.getenv('GITHUB_ACTIONS') != 'true':
                    private = Path(private).resolve()
                    if private == out.resolve() or out.resolve() in private.parents:
                        private = None
                    else:
                        private = private / day.isoformat()
                else:
                    private = None
                job = executor.submit(collect_hko_graphic, name.rsplit('_', 1)[-1], now, private)
                pending[job] = name
                return
            method = 'POST' if kind == 'POST' else 'GET'
            fn = numerical if kind is True else request
            kwargs = {} if kind is True else {'method': method}
            if managed:
                kwargs['cooldown'] = cooldown
            if name == CWA_PUBLIC_MUNICIPAL_SOURCE:
                kwargs.update(retries=0, timeout=8)
            if name.endswith('/weathernext3'):
                # Optional comparison must not consume the core forecast retry budget.
                from weathernext import request_with_radiation_fallback
                kwargs.update(retries=1, timeout=8, wait_budget=4, record_completion=True)
                job = executor.submit(request_with_radiation_fallback, request, url, params, **kwargs)
            else:
                job = executor.submit(fn, url, params, **kwargs)
            pending[job] = name
            if managed:
                forecast_pending.add(job)

        for name, spec in jobs.items():
            if name in ('cwa/tide_api', CWA_TIDE_PUBLIC_SOURCE):
                continue  # Defer the full file until the public table proves unusable.
            phase = collection_job_priority((name, spec))
            if phase:
                forecast_phases[phase].append((name, spec))
            else:
                submit_source(name, spec, pool)
        phases = iter(batch for batch in forecast_phases.values() if batch)

        def submit_next_forecast_phase():
            # Submitting in order is insufficient: separate workers can reach
            # the shared provider quota in a different order.
            for name, spec in next(phases, ()):
                submit_source(name, spec, forecast_pool, managed=True)

        finished_at = {}
        required_recovery_done = not forecast_phases[1]
        recovery_remaining = FORECAST_RECOVERY_BUDGET

        def apply_recovery(selected, budget):
            for name, source in recover_city_forecasts(selected, root['sources'], finished_at,
                                                        cooldown=cooldown, budget=budget).items():
                root['sources'][name] = source_freshness(source, now)
                print(json.dumps({'source': name, 'phase': 'recovery', 'http': source.get('http_status'),
                                  'ok': source['ok'], 'freshness': source.get('freshness'),
                                  'error_code': (source.get('error') or {}).get('code')}), flush=True)

        submit_next_forecast_phase()
        while pending:
            done, _ = futures.wait(pending, return_when=futures.FIRST_COMPLETED)
            for job in done:
                name = pending.pop(job)
                forecast_pending.discard(job)
                finished_at[name] = time.monotonic()
                try:
                    source = job.result()
                except Exception as exc:
                    source = {'ok': False, 'http_status': None, 'response': None,
                              'url': jobs[name][0], 'fetched_at_utc': iso_now(),
                              'error': {'code': 'ADAPTER_EXCEPTION', 'message': type(exc).__name__ if name in ('cwa/tide_api', CWA_TIDE_PUBLIC_SOURCE) else str(exc)[:300]}}
                if name.endswith('/weathernext3'):
                    from weathernext import sanitize_source
                    # Never feed an untrusted optional payload into another
                    # provider's issued-time parser.
                    root['sources'][name] = sanitize_source(source)
                    source = root['sources'][name]
                else:
                    max_age = 24*35 if '27_day' in name else 36
                    if name == CWA_PUBLIC_MUNICIPAL_SOURCE:
                        max_age = CWA_PUBLIC_MUNICIPAL_MAX_AGE_HOURS
                    root['sources'][name] = (source if jobs[name][2] == 'HKO_PNG' else
                        source_freshness(source, now, max_age, source_name=name))
                next_tide = next_tide_source(name, root['sources'], tide_fallback is not None, start, end)
                if next_tide:
                    submit_source(next_tide, jobs[next_tide], pool)
                print(json.dumps({'source': name, 'http': source.get('http_status'),
                                  'ok': source['ok'], 'freshness': source.get('freshness'),
                                  'error_code': (source.get('error') or {}).get('code'),
                                  'retry_after_seconds': source.get('retry_after_seconds'),
                                  'retry_skipped': source.get('retry_skipped')}), flush=True)
            if not forecast_pending:
                if not required_recovery_done:
                    required_recovery_done = True
                    before = time.monotonic()
                    apply_recovery(dict(forecast_phases[1]), recovery_remaining)
                    recovery_remaining -= time.monotonic() - before
                submit_next_forecast_phase()
        apply_recovery(dict(forecast_phases[2] + forecast_phases[3]), recovery_remaining)
        try:
            coastal = coastal_future.result()
        except Exception as exc:
            coastal = {'ready': False, 'cities': {}, 'error': {'code': 'COASTAL_ADAPTER_ERROR', 'message': str(exc)}}
        root['sources']['noaa/coastal'] = {'ok': coastal.get('ready', False), 'http_status': None,
            'fetched_at_utc': iso_now(), 'url': 'https://noaa-gestofs-pds.s3.amazonaws.com/', 'response': coastal,
            'model_initialized_at_utc': coastal.get('model_initialized_at_utc'), 'error': coastal.get('error')}
        for stream, job in ifs_cyclone_futures.items():
            name = IFS_CYCLONE_PREFIX + stream
            try:
                source = job.result()
            except Exception as exc:
                source = {'ok': False, 'status': 'adapter_error', 'http_status': None,
                          'fetched_at_utc': iso_now(), 'response': None,
                          'error': {'code': 'ADAPTER_EXCEPTION', 'message': str(exc)[:300]}}
            root['sources'][name] = source
            print(json.dumps({'source': name, 'http': source.get('http_status'),
                              'status': source['status']}), flush=True)
    collect_wra_sources(root['sources'])
    # A live official Atom feed is an independent fallback for stale bosai JSON.
    entries = warning_feed_entries(root['sources']['jma/warning_feed'].get('response'))
    for region, label in [('tokyo', '東京都'), ('kagawa', '香川県')]:
        match = next((item for item in entries if label in item['content'] and 'VPWW53' in item['url']), None)
        if match:
            root['sources'][f'jma/{region}_warning_xml'] = source_freshness(request(match['url']), now)
    # NICT's actual space-weather bulletin is its daily report, not the
    # centre's homepage (whose served HTML carries no parseable forecast
    # text — verified 2026-11-07). The site's JSON API names the latest
    # report and the URL of its text body; fetch that body as a second source.
    nict_latest = root['sources'].get('nict/report_latest', {}).get('response')
    nict_body_url = None
    if isinstance(nict_latest, dict):
        nict_items = nict_latest.get('items') or []
        if nict_items and isinstance(nict_items[0], dict):
            nict_body_url = nict_items[0].get('body')
    if nict_body_url:
        nict_body_url = nict_body_url.replace('http://', 'https://', 1)
        try:
            root['sources']['nict/report_body'] = source_freshness(request(nict_body_url), now)
        except Exception as exc:
            root['sources']['nict/report_body'] = {'ok': False, 'http_status': None,
                'fetched_at_utc': iso_now(), 'url': nict_body_url, 'response': None,
                'error': {'code': 'ADAPTER_EXCEPTION', 'message': str(exc)[:300]}}
    # JTWC numbered warnings for every active cyclone ABPW names (the advisory
    # alone carries no forecast track), plus a machine-readable probe of the
    # ECMWF OpenCharts cyclone product so the 06:00 ECMWF tropical-cyclone
    # check is an explicit recorded step, never a silent omission. ECMWF's API
    # answers with its own availability/error JSON; whatever it returns is
    # retained verbatim as the probe result.
    abpw_text = root['sources']['jtwc/outlook'].get('response')
    for system in jtwc_system_ids(abpw_text):
        number, basin = system[:2], system[2]
        if basin != 'W' or int(number) >= 90:
            continue
        url = f'https://www.metoc.navy.mil/jtwc/products/wp{number}{now.year % 100:02d}web.txt'
        try:
            root['sources'][f'jtwc/warning_{system.lower()}'] = source_freshness(request(url), now)
        except Exception as exc:
            root['sources'][f'jtwc/warning_{system.lower()}'] = {'ok': False, 'http_status': None,
                'fetched_at_utc': iso_now(), 'url': url, 'response': None,
                'error': {'code': 'ADAPTER_EXCEPTION', 'message': str(exc)[:300]}}
        # Independent-model cyclone checks along this system's warning track:
        # GFS (the standing second model) and ECMWF open data (the alternative
        # ECMWF route) — a failed product is always answered by another route.
        track = parse_warning_track(root['sources'][f'jtwc/warning_{system.lower()}'].get('response'), now)
        if track:
            for label, check_fn in (('gfs', lambda: gfs_track_check(track, cooldown=cooldown)),
                                    ('ecmwf_opendata', lambda: ecmwf_opendata_track_check(track, now))):
                key = f'{label}/cyclone_check_{system.lower()}'
                try:
                    root['sources'][key] = source_freshness(check_fn(), now)
                except Exception as exc:
                    root['sources'][key] = {'ok': False, 'http_status': None,
                        'fetched_at_utc': iso_now(), 'url': None, 'response': None,
                        'error': {'code': 'ADAPTER_EXCEPTION', 'message': str(exc)[:300]}}
    # ECMWF OpenCharts cyclone product: walk back through recent base times —
    # the newest cycle is not always published yet — and retain the first
    # success, or every attempt when none succeeds.
    attempts = []
    probe = None
    seen_bases = set()
    for hours_back in (0, 6, 12, 18, 24, 30):
        base = (now - dt.timedelta(hours=hours_back)).replace(minute=0, second=0, microsecond=0)
        base = base.replace(hour=(base.hour // 6) * 6)
        base_text = base.strftime('%Y-%m-%dT%H:00:00Z')
        if base_text in seen_bases:
            continue
        seen_bases.add(base_text)
        ecmwf_url = ('https://charts.ecmwf.int/opencharts-api/v1/products/cyclone/?base_time='
                     + urllib.parse.quote(base_text, safe=''))
        try:
            candidate = request(ecmwf_url)
        except Exception as exc:
            candidate = {'ok': False, 'http_status': None, 'response': None,
                         'error': {'code': 'ADAPTER_EXCEPTION', 'message': str(exc)[:300]}}
        attempts.append({'base_time': base_text, 'ok': candidate['ok'],
                         'http_status': candidate.get('http_status')})
        probe = {**candidate, 'response': {'base_time_used': base_text if candidate['ok'] else None,
                                           'attempts': attempts,
                                           'product': candidate.get('response')}}
        if candidate['ok']:
            break
    root['sources']['ecmwf/cyclone_product'] = source_freshness(probe, now)
    core_checks = []
    air_checks = []
    gfs_checks = []
    chart_checks = []
    for key, (name, lat, lon, zone) in CITIES.items():
        hr = forecast_result(root['sources'][f'{key}/ifs'], 'ecmwf_ifs_9km', lat, lon)
        air = forecast_result(root['sources'][f'{key}/air'], 'cams_global', lat, lon)
        gfs = forecast_result(root['sources'][f'{key}/gfs'], 'noaa_gfs_seamless', lat, lon)
        check = audit_hourly(hr, CORE_FIELDS, start)
        air_check = audit_hourly(air, AIR_FIELDS, start)
        gfs_check = audit_hourly(gfs, GFS_FIELDS, start)
        previous_pressure = audit_hourly(hr, ['pressure_msl'], start-dt.timedelta(hours=24))
        interval_check = audit_hourly(hr, ['precipitation', 'rain', 'snowfall', 'wind_gusts_10m', 'precipitation_probability'], start+dt.timedelta(hours=1))
        city = {'key': key, 'latitude': lat, 'longitude': lon, 'timezone': zone,
                'hourly': hr, 'raw_air_quality': air, 'gfs': gfs,
                'checks': {'core_24h': check, 'air_24h': air_check, 'gfs_24h': gfs_check, 'previous_day_pressure': previous_pressure, 'preceding_hour_intervals': interval_check}}
        # The monsoon digest's dedicated long series, stored separately so
        # nothing else can pick it up by accident; its check audits the
        # exact 169-stamp window the digest searches (start .. start+7d).
        monsoon_hr = forecast_result(root['sources'][f'{key}/ifs_monsoon'], 'ecmwf_ifs_9km', lat, lon)
        from weathernext import normalize as normalize_weathernext
        city['weathernext3'] = normalize_weathernext(
            root['sources'].get(f'{key}/weathernext3', {}), lat, lon, start)
        city['monsoon_hourly'] = monsoon_hr
        city['checks']['monsoon_7d'] = audit_hourly(monsoon_hr, MONSOON_FIELDS, start, hours=169)
        city['coastal_forecast'] = {**{k: v for k, v in coastal.items() if k not in ('cities', 'downloads')}, **coastal.get('cities', {}).get(key, {'ready': False})}
        city['snow_probability_inputs'] = extract_snow(root['sources'][f'{key}/snow_ensemble'], start, audit_hourly)
        if key in ('hong_kong', 'tokyo_minato'):
            city['temperature_ensemble'] = extract_temperature_ensemble(
                root['sources'][f'{key}/temperature_ensemble'], start, long_end, zone)
        if key in ('tokyo_minato', 'takamatsu'):
            city['pollen'] = extract_pollen(root['sources'][f'{key}/pollen'], start, audit_hourly, root['sources']['pollen/publication_config'])
        core_checks.append(check['ready'] and previous_pressure['ready'] and interval_check['ready'])
        air_checks.append(air_check['ready'])
        gfs_checks.append(gfs_check['ready'])
        for field, status in check.get('variables', {}).items():
            if not status['ready']:
                root['quality']['reasons'].append(f'{name}: {field} has {status["valid_slots"]}/24 values')
        if key in ('hong_kong', 'tokyo_minato'):
            extended = forecast_result(root['sources'][f'{key}/ec46'], 'ecmwf_ec46_ensemble_mean_36km', lat, lon)
            city['extended_hourly'] = extended
            long_ifs = forecast_result(root['sources'][f'{key}/ifs_long'], 'ecmwf_ifs_9km', lat, lon)
            ens_mean = city.get('temperature_ensemble', {}).get('mean_hourly')
            city['chart_hourly'] = combined_temperature(long_ifs, extended, ens_mean)
            city['ec46_daily'] = extract_ec46_daily(root['sources'][f'{key}/ec46_members'], zone)
            # Member-extrema overrides for the chart: on ensemble-sourced days
            # the plotted high / night low is the mean of the members' own
            # daily extrema, never an extremum of the ensemble-mean series
            # (biased at every lead: ~0.2 °C on IFS ENS, worse further out).
            mext = {}
            for ds, v in ((city.get('temperature_ensemble') or {}).get('daily') or {}).items():
                if v.get('temp_high_member_mean') is not None or v.get('temp_nightlow_member_mean') is not None:
                    mext[ds] = {'high': v.get('temp_high_member_mean'),
                                'night_low': v.get('temp_nightlow_member_mean'),
                                'source': 'ifs_ens', 'members': v.get('members')}
            for ds, v in (city.get('ec46_daily') or {}).items():
                if v.get('temp_high_member_mean') is not None or v.get('temp_nightlow_member_mean') is not None:
                    mext[ds] = {'high': v.get('temp_high_member_mean'),
                                'night_low': v.get('temp_nightlow_member_mean'),
                                'source': 'ec46', 'members': v.get('temp_members')}
            city['member_extrema'] = mext
            city['checks']['chart_320h'] = audit_long(city['chart_hourly'], start, chart_end)
            # AIFS variant of the chart (user, 2026-11-08): the AIFS ensemble
            # alone — days beyond the AIFS horizon stay blank on that chart;
            # no other model fills them (user correction, 2026-11-08: the
            # EC46 tail is NOT part of the AIFS chart). AIFS Single is fetched
            # alongside and kept as a daily-extrema record for the
            # cross-check; at 0.25° and six-hourly sampling it offers no
            # advantage over its own ENS for the plotted extrema.
            city['aifs_ensemble'] = extract_temperature_ensemble(
                root['sources'][f'{key}/aifs_ensemble'], start, long_end, zone,
                model='ecmwf_aifs025_ensemble')
            aifs_mean = city['aifs_ensemble'].get('mean_hourly')
            city['aifs_chart_hourly'] = combined_temperature(
                aifs_mean, {}, None,
                first_marker='ecmwf_aifs025_ensemble_mean',
                tail_note='AIFS chart series: ECMWF AIFS ensemble mean '
                          '(0.25 degrees) only; days beyond the AIFS horizon '
                          'are left blank by design.')
            aifs_single = forecast_result(root['sources'][f'{key}/aifs_single'],
                                          'ecmwf_aifs025', lat, lon)
            city['aifs_single_daily'] = _daily_extrema(aifs_single, zone)
            aext = {}
            for ds, v in ((city.get('aifs_ensemble') or {}).get('daily') or {}).items():
                if v.get('temp_high_member_mean') is not None or v.get('temp_nightlow_member_mean') is not None:
                    aext[ds] = {'high': v.get('temp_high_member_mean'),
                                'night_low': v.get('temp_nightlow_member_mean'),
                                'source': 'aifs_ens', 'members': v.get('members')}
            city['aifs_member_extrema'] = aext
            ens_times = ((city['aifs_ensemble'].get('hourly') or {}).get('time') or [])
            aifs_end = parse_time(ens_times[-1]) if ens_times else start
            city['checks']['aifs_chart_span'] = audit_long(
                city['aifs_chart_hourly'], start, aifs_end)
            chart_checks.append(city['checks']['chart_320h']['ready'])
        if key in ('tokyo_minato', 'takamatsu'):
            parts = [jma_hourly_tides(root['sources'][f'{key}/hourly_tide_{year}'], year, start, end,
                     'Tokyo (Harumi)' if key == 'tokyo_minato' else 'Takamatsu') for year in {day.year, (day+dt.timedelta(days=1)).year}]
            city['astronomical_tide'] = {**parts[0], 'time': sum([v['time'] for v in parts], []),
                                        'height': sum([v['height'] for v in parts], []),
                                        'events': sum([v['events'] for v in parts], [])}
            city['astronomical_tide']['ready'] = len(city['astronomical_tide']['time']) == 24 and bool(city['astronomical_tide']['events'])
        elif key == 'hong_kong':
            parts = [hko_tides(root['sources'][f'hko/tide_{offset}'], (day+dt.timedelta(days=offset)).year, start, end) for offset in (0, 1)]
            city['astronomical_tide'] = {**parts[0], 'time': sum([v['time'] for v in parts], []),
                                        'height': sum([v['height'] for v in parts], [])}
            city['astronomical_tide']['ready'] = len(city['astronomical_tide']['time']) == 24
            city['astronomical_tide']['official_extrema_rows'] = [root['sources'][f'hko/tide_extremes_{offset}'].get('response') for offset in (0, 1)]
        else:
            city['astronomical_tide'] = tamsui_extrema(root['sources'], start, end)
            station = root['sources']['cwa/tamsui_hourly_tide'].get('response')
            rows = station.get('chart_data', []) if isinstance(station, dict) else []
            hourly = []
            for row in rows:
                try:
                    text = str(row.get('datetime'))
                    stamp = parse_time(text if re.search(r'(Z|[+-]\d\d:\d\d)$', text) else text+'+08:00')
                except ValueError:
                    continue
                if start <= stamp < end and numeric(row.get('astron_tide')):
                    hourly.append((stamp.isoformat(), row['astron_tide']))
            city['astronomical_tide']['hourly_reference'] = {
                'station': 'CWA Danshuei tide station 1102', 'latitude': 25.17569, 'longitude': 121.42483,
                'units': 'm', 'datum': 'CWA station reference; retain separately from town-level chart/TWVD/MSL event heights',
                'note': 'Retained reference series only; no computed product reads it. Taipei\'s tide product is the official CWA high/low event table above.',
                'time': [v[0] for v in hourly], 'height': [v[1] for v in hourly], 'ready': len(hourly) == 24}
            city['local_coastal_forecast'] = {'provider': 'CWA', 'station_id': '1102', 'chart_data': rows,
                'note': 'astron_tide is astronomical tide; surge is the forecast coastal water level, not itself a residual. Preserve the common station reference.'}
        root['cities'][name] = city
    q = root['quality']
    try:
        root['official_outlook'] = normalize(root['sources'], day.isoformat(), root['collection_utc'])
        extended = root['official_outlook']
        q['official_outlook_inputs'] = {
            'hko_daily': bool(extended['hko']['daily']),
            'hko_extended_graphics': extended['hko']['extended_ready'],
            'jma_guidance': {key: val['guidance_ready'] for key, val in extended['jma'].items()},
            'jma_official_week2': {key: val['official_week2_ready'] for key, val in extended['jma'].items()},
        }
    except Exception as exc:
        q['official_outlook_inputs'] = {'error': f'{type(exc).__name__}: {exc}'}
    q['core_24h_ready'] = all(core_checks)
    q['air_24h_ready'] = all(air_checks)
    q['gfs_24h_ready'] = all(gfs_checks)
    q['chart_320h_ready'] = len(chart_checks) == 2 and all(chart_checks)
    q['official_tides_ready'] = all(c['astronomical_tide']['ready'] for c in root['cities'].values())
    q['all_city_hourly_tides_ready'] = all_city_hourly_tides_ready(root['cities'].values())
    taipei_ref = (root['cities'].get('Taipei', {}).get('astronomical_tide', {})
                  .get('hourly_reference') or {})
    q['taipei_hourly_reference_ready'] = taipei_ref.get('ready') is True
    if not q['taipei_hourly_reference_ready']:
        q['reasons'].append(
            'cwa/tamsui_hourly_tide: no hourly rows for Danshuei station 1102 in this '
            'collection; that series is a retained reference only — Taipei\'s tide '
            'product is the official CWA high/low event table, which is ready.')
    q['solar_3day_ready'] = root['sources']['swpc/three_day']['ok'] and root['sources']['swpc/three_day']['freshness']['status'] == 'current'
    q['coastal_surge_24h_ready'] = coastal.get('ready', False)
    q['snow_probability_inputs_ready'] = all(c['snow_probability_inputs']['check']['ready'] for c in root['cities'].values())
    q['pollen_numeric_coverage_ready'] = all(root['cities'][CITIES[k][0]]['pollen']['numeric_coverage']['ready'] for k in ('tokyo_minato', 'takamatsu'))
    root['regional_forecasts'] = {key: extract_region(key, root['sources'][f'regional/{key}'], start, long_end, parse_time, numeric) for key in REGIONS}
    q['regional_384h_sample_inputs_ready'] = all(v['ready'] for v in root['regional_forecasts'].values())
    q['chart_confidence_inputs_ready'] = all(
        root['cities'][CITIES[k][0]]['temperature_ensemble']['check']['members_ready']
        for k in ('hong_kong', 'tokyo_minato'))
    warning_sources = [s for n, s in root['sources'].items() if n.startswith('jtwc/warning_')]
    from watch_alerts import validity
    basin_valid = validity(abpw_text or '', now) if isinstance(abpw_text,str) else None
    explicitly_empty = bool(re.search(r'TROPICAL CYCLONE SUMMARY:\s*NONE', (abpw_text or '').split('SOUTH PACIFIC AREA')[0])) if isinstance(abpw_text,str) else False
    q['jtwc_warnings_ready'] = bool(basin_valid and (warning_sources or explicitly_empty)
                                      and all(s.get('ok') and s.get('response') for s in warning_sources))
    q['reasons'] += [
        'GloFAS grids have not been matched to applicable river reaches and flood thresholds.',
        'Urban inundation warning/risk feeds still need independent city-specific validation; rainfall and GloFAS point discharge alone do not establish inundation depth.',
        'Weathernews pollen numeric arrays were retrieved, but the public pages are closed for spring-season preparation; operational applicability remains unverified.',
        'Regional 3x3 sample grids provide actual 384h mean/spread guidance; official cyclone tracks and warnings must be combined with the grid at 06:00. The grid alone is not complete spatial cyclone coverage.',
    ]
    q['weathernext3'] = {name: c['weathernext3']['status'] for name, c in root['cities'].items()}
    selected_tide = root['cities'][CITIES['taipei'][0]]['astronomical_tide'].get('event_source')
    for name, source in root['sources'].items():
        if replaced_tide_source(name, selected_tide):
            continue  # preserve attempt status, but do not fail solely on a displaced fallback
        if name.endswith('/weathernext3') or name == CWA_PUBLIC_MUNICIPAL_SOURCE:
            continue  # separately logged, nonblocking supplemental sources
        if name.startswith(IFS_CYCLONE_PREFIX):
            if not source['ok'] and source['status'] != 'unpublished':
                q['reasons'].append(f'{name}: {source["status"]} ({source.get("http_status")})')
        elif not source['ok']:
            q['reasons'].append(f'{name}: request failed ({source.get("http_status")})')
        elif (name not in ('cwa/tide_api', CWA_TIDE_PUBLIC_SOURCE)
              and source.get('freshness', {}).get('status') == 'stale'):
            # The tide fallback has its own report-window issuance gate.
            # Its collection-relative timestamp is provenance, not a new
            # failure when the public table already supplies the edition.
            q['reasons'].append(f'{name}: stale source timestamp; not current evidence')
    for gate in ('core_24h_ready', 'air_24h_ready', 'chart_320h_ready', 'official_tides_ready', 'all_city_hourly_tides_ready', 'solar_3day_ready', 'coastal_surge_24h_ready', 'snow_probability_inputs_ready', 'regional_384h_sample_inputs_ready'):
        if not q[gate]:
            q['reasons'].append(f'{gate}: failed')
    q['ready'] = not q['reasons']
    q['state'] = 'complete' if q['ready'] else 'partial'
    root = redact_secrets(root)
    out.mkdir(parents=True, exist_ok=True)
    raw_path = out / f'{day.isoformat()}_raw.json'
    raw_path.write_text(json.dumps(root, ensure_ascii=False, separators=(',', ':'), allow_nan=False), encoding='utf-8')
    # This is a serialization/read-back check, not a claim of meteorological completeness.
    assert json.loads(raw_path.read_text())['target_date_jst'] == day.isoformat()
    latest = out / 'latest'
    latest.mkdir(exist_ok=True)
    files = {}
    for name, city in root['cities'].items():
        key = city['key']
        file = latest / f'{key}.json'
        file.write_text(json.dumps(city, ensure_ascii=False, separators=(',', ':'), allow_nan=False), encoding='utf-8')
        files[key] = {'path': f'latest/{key}.json', 'bytes': file.stat().st_size,
                      'sha256': hashlib.sha256(file.read_bytes()).hexdigest()}
    official = compact_official(root['sources'])
    # Raw JMA/CWA pages and SWPC bulletins remain source material, never instructions.
    file = latest / 'official.json'
    file.write_text(json.dumps(official, ensure_ascii=False, separators=(',', ':'), allow_nan=False), encoding='utf-8')
    files['official'] = {'path': 'latest/official.json', 'bytes': file.stat().st_size,
                         'sha256': hashlib.sha256(file.read_bytes()).hexdigest()}
    file = latest / 'regional.json'
    file.write_text(json.dumps(root['regional_forecasts'], ensure_ascii=False, separators=(',', ':'), allow_nan=False), encoding='utf-8')
    files['regional'] = {'path': 'latest/regional.json', 'bytes': file.stat().st_size,
                         'sha256': hashlib.sha256(file.read_bytes()).hexdigest()}
    manifest = {k: root[k] for k in ('schema', 'target_date_jst', 'collection_utc', 'window_start_utc',
               'window_end_utc', 'long_end_utc', 'chart_end_utc', 'collector_commit', 'workflow_run_id', 'quality', 'reader')}
    manifest['files'] = files
    manifest['raw_artifact'] = {'name': f'weather-raw-{os.getenv("GITHUB_RUN_ID", day.isoformat())}', 'filename': raw_path.name,
                                'bytes': raw_path.stat().st_size,
                                'sha256': hashlib.sha256(raw_path.read_bytes()).hexdigest()}
    manifest['source_status'] = {name: {k: source.get(k) for k in ('ok', 'http_status', 'fetched_at_utc', 'issued_at_utc', 'freshness', 'error')}
                                 for name, source in root['sources'].items()}
    for stream in IFS_CYCLONE_STREAMS:
        name = IFS_CYCLONE_PREFIX + stream
        manifest['source_status'][name].update(
            {k: root['sources'][name].get(k) for k in ('status', 'model_initialized_at_utc', 'source', 'url', 'final_url')})
    (latest / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({'target_date_jst': day.isoformat(), 'quality': q, 'raw_file': str(raw_path)}, ensure_ascii=False), flush=True)
    return root


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--target-date-jst')
    parser.add_argument('--collector-commit', help='Verified Git commit of this local checkout or release archive; do not set in Actions.')
    parser.add_argument('--out-dir', type=Path, default=Path('output'))
    args = parser.parse_args()
    day = collection_day(dt.datetime.now(UTC), args.target_date_jst, os.getenv('GITHUB_EVENT_NAME'))
    try:
        collector_identity(args.collector_commit)
    except ValueError as exc:
        parser.error(str(exc))
    root = collect(day, args.out_dir, local_commit=args.collector_commit)
    # Sidecar stays outside the validated edition. A delayed WNP cron can
    # recover independently from the morning raw artifact, including on push.
    from watch_alerts import harvest
    from wnp_watch_collect import fetch_text
    try:
        now = dt.datetime.now(UTC)
        primary = root['sources']['jtwc/outlook'].get('response')
        evidence = harvest(fetch_text, now, primary)
        evidence['collected_utc'] = now.isoformat()
        evidence['primary'] = primary
        (args.out_dir/'jtwc-independent.json').write_text(json.dumps(evidence,indent=2))
        print('JTWC slots:',{k:v['classification'] for k,v in evidence['slots'].items()},flush=True)
    except Exception as exc:
        print('Independent JTWC inventory pending:',str(exc)[:180],flush=True)
    if os.getenv('GITHUB_EVENT_NAME') == 'push':
        # Exercise the independent decoder on a main-branch smoke run only.
        try:
            from wnp_fields import collect as collect_fields
            from wnp_watch_collect import latest_cycles
            fields=collect_fields(latest_cycles(dt.datetime.now(UTC)),args.out_dir/'wnp-watch/charts',seconds=85)
            print('IFS probability fields:',[len(r['fields']) for r in fields['runs']],flush=True)
        except Exception as exc:
            print('IFS field smoke pending:',str(exc)[:180],flush=True)
    # Missing core numerical inputs are operational failure, but files are still
    # published by the workflow so the 06:00 report can explain the exact gaps.
    gates = ('core_24h_ready', 'air_24h_ready', 'chart_320h_ready', 'all_city_hourly_tides_ready', 'coastal_surge_24h_ready', 'snow_probability_inputs_ready', 'regional_384h_sample_inputs_ready')
    return 0 if all(root['quality'].get(k) for k in gates) else 2


if __name__ == '__main__':
    sys.exit(_cwa_tide_file_worker() if sys.argv[1:] == ['--cwa-tide-file-worker'] else
             _cwa_public_tide_worker() if sys.argv[1:] == ['--cwa-public-tide-worker'] else main())
