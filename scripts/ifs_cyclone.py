"""ECMWF Open Data medium-range IFS tropical-cyclone trajectories."""
from __future__ import annotations

import datetime as dt
import hashlib
import http.client
import io
import json
import re
import subprocess
import selectors
import os
import sys
import time
import urllib.error
import urllib.request
from urllib.parse import unquote, urlsplit, urlunsplit
from pathlib import Path

UTC = dt.timezone.utc
STREAMS = ('oper', 'enfo')
SOURCE_PREFIX = 'ecmwf_opendata/cyclone_bufr_'
ORIGINS = ('https://data.ecmwf.int/forecasts',
           'https://ecmwf-forecasts.s3.eu-central-1.amazonaws.com')
ARCHIVE_ORIGIN = 'https://ecmwf-static-datasets.s3.amazonaws.com/tropical-cyclone-tracks'
ARCHIVE_BUDGET_SECONDS = 12
MAX_BYTES = 12_000_000
MAX_WORKER_OUTPUT_BYTES = 32_000_000
STREAM_BUDGET_SECONDS = 8 * 12 + ARCHIVE_BUDGET_SECONDS
REGION = 'western_north_pacific'


DECODED_STREAM_STATUSES = frozenset(('available', 'no_regional_tracks'))


def stream_coverage(sources):
    """Separate retrieval of any tracks from coverage of a matched cycle.

    An empty response is not evidence of a decoded zero. Compare normalized
    aware timestamps, not display strings, and do not infer a missing cycle.
    """
    statuses = {}
    cycles = []
    for stream in STREAMS:
        value = (sources or {}).get(stream) or {}
        statuses[stream] = value.get('status') or 'not_assessed'
        try:
            cycle = dt.datetime.fromisoformat(value.get('cycle_utc') or '')
        except (TypeError, ValueError):
            cycle = None
        cycles.append(cycle if cycle is not None and cycle.utcoffset() is not None else None)
    if any(status not in DECODED_STREAM_STATUSES for status in statuses.values()):
        return statuses, 'incomplete'
    if None in cycles:
        return statuses, 'unknown_cycles'
    return statuses, 'matched' if cycles[0] == cycles[1] else 'mixed_cycles'


# ECMWF assigns 70–99 within each member's own forecast; those codes
# do not designate a physical storm shared across members or cycles.
# https://confluence.ecmwf.int/pages/viewpage.action?pageId=51727210
def track_identifier_scope(storm_id):
    if not isinstance(storm_id, str):
        return 'unknown'
    match = re.fullmatch(r'([0-9]{2})[LECWABSUP]', storm_id)
    if not match or int(match[1]) == 0:
        return 'unknown'
    return 'forecast-member' if int(match[1]) >= 70 else 'warning-centre-designation'


def archive_hours(cycle, model="ifs"):
    return 360 if model == "aifs-ens" or cycle.hour in (0, 12) else 144


def _check_model_stream(model, stream):
    if not (model == 'ifs' and stream in STREAMS or model == 'aifs-ens' and stream == 'enfo'):
        raise ValueError('Unsupported cyclone model or stream')


def product_path(cycle, stream, model='ifs'):
    _check_model_stream(model, stream)
    return (f'{cycle:%Y%m%d/%Hz}/{model}/0p25/{stream}/'
            f'{cycle:%Y%m%d%H%M%S}-{archive_hours(cycle, model)}h-{stream}-tf.bufr')


def _frames(body):
    """Consume every byte, including the edition-4 section boundaries."""
    offset = 0
    frames = []
    while offset < len(body):
        if len(body) - offset < 8 or body[offset:offset + 4] != b'BUFR' or body[offset + 7] != 4:
            raise ValueError(f'Expected a BUFR edition-4 header at byte {offset}')
        length = int.from_bytes(body[offset + 4:offset + 7], 'big')
        end = offset + length
        if length < 45 or end > len(body) or body[end - 4:end] != b'7777':
            raise ValueError(f'Invalid BUFR length or end marker at byte {offset}')
        # Edition 4 Section 1, optional Section 2, Sections 3 and 4.
        sections = (22, 4, 7, 4) if body[offset + 17] & 0x80 else (22, 7, 4)
        cursor = offset + 8
        for minimum in sections:
            if cursor + 3 > end - 4:
                raise ValueError(f'Truncated BUFR section at byte {cursor}')
            size = int.from_bytes(body[cursor:cursor + 3], 'big')
            if size < minimum or cursor + size > end - 4:
                raise ValueError(f'Invalid BUFR section length at byte {cursor}')
            cursor += size
        if cursor != end - 4:
            raise ValueError(f'BUFR sections do not fill the message at byte {offset}')
        frames.append((offset, end))
        offset = end
    return frames


def _decode_message(ec, handle, cycle, stream, model):
    # AIFS ENS adds WMO 001030 (generating application); do not
    # relabel a bare IFS template or accept this wrapper on an IFS path.
    expected_descriptors = [1030, 316082] if model == 'aifs-ens' else [316082]
    if (ec.codes_get(handle, 'bufrHeaderCentre') != 98
            or ec.codes_get(handle, 'dataCategory') != 7
            or ec.codes_get(handle, 'masterTablesVersionNumber') < 35
            or ec.codes_get_array(handle, 'unexpandedDescriptors').tolist() != expected_descriptors):
        raise ValueError('Expected the requested ECMWF tropical-cyclone template 316082')
    header_time = dt.datetime(*(ec.codes_get(handle, 'typical' + field)
                                for field in ('Year', 'Month', 'Day', 'Hour', 'Minute', 'Second')),
                              tzinfo=UTC)
    if header_time != cycle:
        raise ValueError(f'BUFR cycle {header_time.isoformat()} differs from requested cycle')
    subsets = ec.codes_get(handle, 'numberOfSubsets')
    if subsets < 1 or (subsets > 1 and not ec.codes_get(handle, 'compressedData')):
        raise ValueError('Expected a single subset or compressed cyclone subsets')
    if stream == 'oper' and subsets != 1:
        raise ValueError('Expected one deterministic subset per oper message')
    ec.codes_set(handle, 'unpack', 1)
    if model == 'aifs-ens' and set(ec.codes_get_array(handle, 'generatingApplication')) != {1}:
        raise ValueError('Unexpected AIFS ENS generating application')

    def values(key):
        array = ec.codes_get_array(handle, key).tolist()
        # ecCodes returns one element for constants in compressed BUFR.
        if len(array) == 1:
            array *= subsets
        if len(array) != subsets:
            raise ValueError(f'{key} has {len(array)} values for {subsets} subsets')
        return [None if v in (ec.CODES_MISSING_LONG, ec.CODES_MISSING_DOUBLE) else v
                for v in array]

    for field in ('year', 'month', 'day', 'hour', 'minute'):
        if set(values(field)) != {getattr(cycle, field)}:
            raise ValueError(f'BUFR data {field} differs from requested cycle')

    storm_ids = {s.strip() for s in ec.codes_get_string_array(handle, 'stormIdentifier')}
    names = {s.strip() for s in ec.codes_get_string_array(handle, 'longStormName')}
    if len(storm_ids) != 1 or '' in storm_ids or len(names) != 1:
        raise ValueError('Expected one storm identifier and name per BUFR message')
    storm_id = storm_ids.pop()
    identities = list(zip(values('ensembleMemberNumber'), values('ensembleForecastType')))
    if (any(number is None or kind is None for number, kind in identities)
            or len(set(identities)) != subsets
            or (stream == 'oper' and identities[0][1] != 0)):
        raise ValueError(f'Invalid or duplicate member identity for {storm_id}')

    def significance(rank, allowed):
        key = f'#{rank}#meteorologicalAttributeSignificance'
        codes = values(key)
        if not set(codes) <= allowed:
            raise ValueError(f'Unexpected cyclone position significance in {key}: {set(codes)}')
        return codes

    def positions(rank):
        for lat, lon in zip(values(f'#{rank}#latitude'), values(f'#{rank}#longitude')):
            if (lat is not None and not -90 <= lat <= 90
                    or lon is not None and not -180 <= lon <= 180):
                raise ValueError(f'Invalid cyclone coordinates at position rank {rank}')
            yield lat, lon

    significance(1, {1})
    observed = set(positions(1))
    if len(observed) != 1:
        raise ValueError(f'Inconsistent reported centre for {storm_id}')
    observed_lat, observed_lon = observed.pop()
    members = [{'member_number': number, 'forecast_type': kind, 'points': []}
               for number, kind in identities]
    lead_hours = [0]

    def add_points(lead, rank, intensity_rank, centre_allowed):
        centres = significance(rank, centre_allowed)
        significance(rank + 1, {3})
        pressures = values(f'#{intensity_rank}#pressureReducedToMeanSeaLevel')
        winds = values(f'#{intensity_rank}#windSpeedAt10M')
        valid_at = (cycle + dt.timedelta(hours=lead)).isoformat()
        for member, centre, (lat, lon), pressure, (wind_lat, wind_lon), speed in zip(
                members, centres, positions(rank), pressures, positions(rank + 1), winds):
            member['points'].append({
                'lead_hours': lead, 'valid_at_utc': valid_at,
                'latitude': lat, 'longitude': lon, 'centre_significance': centre,
                'pressure_hpa': pressure / 100 if pressure is not None else None,
                'max_wind': {'latitude': wind_lat, 'longitude': wind_lon, 'speed_m_s': speed},
            })

    add_points(0, 2, 1, {4, 5})
    replication = set(values('delayedDescriptorReplicationFactor'))
    if len(replication) != 1 or None in replication:
        raise ValueError(f'Inconsistent forecast replication count for {storm_id}')
    for index in range(1, replication.pop() + 1):
        leads = set(values(f'#{index}#timePeriod'))
        if len(leads) != 1 or None in leads:
            raise ValueError(f'Missing or inconsistent forecast lead for {storm_id}')
        lead = leads.pop()
        if not lead_hours[-1] < lead <= archive_hours(cycle, model):
            raise ValueError(f'Invalid forecast lead {lead}h for {storm_id}')
        add_points(lead, 2 * index + 2, index + 1, {1})
        lead_hours.append(lead)

    return {'storm_id': storm_id, 'storm_name': names.pop() or None,
            'identifier_scope': track_identifier_scope(storm_id),
            'reported_centre': {'latitude': observed_lat, 'longitude': observed_lon},
            'lead_hours': lead_hours, 'members': members}


def decode_tracks(body, cycle, stream, model='ifs'):
    """Validate the archive and preserve its encoded records, not inferred systems."""
    import eccodes as ec

    _check_model_stream(model, stream)
    storms = []
    identities = set()
    for start, end in _frames(body):
        handle = None
        try:
            handle = ec.codes_new_from_message(body[start:end])
            storm = _decode_message(ec, handle, cycle, stream, model)
            current = {(storm['storm_id'], m['member_number'], m['forecast_type'])
                       for m in storm['members']}
            if identities & current:
                raise ValueError('Duplicate storm/member identity in archive')
            identities.update(current)
            storms.append(storm)
        except (ec.CodesInternalError, ValueError, OverflowError) as exc:
            raise ValueError(f'BUFR byte {start}: {exc}') from exc
        finally:
            if handle is not None:
                ec.codes_release(handle)
    return storms


def _in_region(storm):
    # Include W-basin systems and other trajectories with a position inside
    # the western North Pacific screen. Keep full tracks after selection.
    if storm['storm_id'].endswith('W'):
        return True

    def in_bounds(point):
        lat, lon = point['latitude'], point['longitude']
        return lat is not None and lon is not None and 0 <= lat <= 60 and 100 <= lon % 360 <= 180

    return in_bounds(storm['reported_centre']) or any(
        in_bounds(point) for member in storm['members'] for point in member['points'])


def _approved_product_url(url):
    """Keep product retrieval on the configured HTTPS provider origins."""
    try:
        parts = urlsplit(url)
        decoded_path = unquote(parts.path)
        return (not any(segment in ('.', '..') for segment in decoded_path.split('/'))
                and '\\' not in decoded_path and parts.scheme == 'https' and parts.username is None
                and parts.password is None and not parts.fragment
                and any(parts.netloc == origin.netloc
                        and parts.path.startswith(origin.path.rstrip('/') + '/')
                        for origin in map(urlsplit, (*ORIGINS, ARCHIVE_ORIGIN))))
    except (ValueError, TypeError):
        return False


def _safe_source_url(url):
    if not _approved_product_url(url):
        return None
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, '', ''))


class ProductResponseSizeError(ValueError):
    def __init__(self, final_url):
        super().__init__('BUFR response size differs from HTTP Content-Length')
        self.final_url = final_url


class ProductRedirectHandler(urllib.request.HTTPRedirectHandler):
    def http_error_302(self, req, fp, code, msg, headers):
        # urllib normally drains the intermediate body before following it.
        fp.close()
        with io.BytesIO() as empty:
            return super().http_error_302(req, empty, code, msg, headers)

    http_error_301 = http_error_303 = http_error_307 = http_error_308 = http_error_302

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not _approved_product_url(newurl):
            raise urllib.error.URLError('redirect outside approved ECMWF HTTPS origins')
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _fetch(url):
    if not _approved_product_url(url):
        raise urllib.error.URLError('initial URL outside approved ECMWF HTTPS origins')
    request = urllib.request.Request(url, headers={
        'User-Agent': 'EastAsiaWeatherDaily/3.0 (github.com/c933103/weather)',
        'Accept': 'application/octet-stream,*/*',
    })
    with urllib.request.build_opener(ProductRedirectHandler()).open(request, timeout=12) as response:
        final_url = _safe_source_url(response.geturl())
        if not final_url:
            raise urllib.error.URLError('response outside approved ECMWF HTTPS origins')
        body = response.read(MAX_BYTES + 1)
        size = response.headers.get('Content-Length')
        if (response.status == 200 and size is not None
                and len(body) <= MAX_BYTES and int(size) != len(body)):
            raise ProductResponseSizeError(final_url)
        return response.status, body, final_url


def _read_product(url, cycle, stream, model='ifs'):
    result = {'url': url, 'http_status': None, 'status': 'unavailable',
              'requested_cycle_utc': cycle.isoformat(), 'requested_model': model,
              'fetched_at_utc': dt.datetime.now(UTC).isoformat()}
    try:
        result['http_status'], body, result['final_url'] = _fetch(url)
    except ValueError as exc:
        if isinstance(exc, ProductResponseSizeError):
            result['final_url'] = exc.final_url
        return {**result, 'http_status': 200, 'status': 'malformed', 'detail': str(exc)}, None
    except urllib.error.HTTPError as exc:
        result['http_status'] = exc.code
        final_url = _safe_source_url(exc.geturl())
        if final_url:
            result['final_url'] = final_url
        exc.close()
    except (urllib.error.URLError, OSError, http.client.HTTPException) as exc:
        result['detail'] = str(exc)[:300]
    if result['http_status'] == 404:
        return {**result, 'status': 'unpublished'}, None
    if result['http_status'] != 200:
        return result, None
    if not body:
        return {**result, 'status': 'empty'}, None
    try:
        if len(body) > MAX_BYTES:
            raise ValueError('BUFR response exceeds download limit')
        storms = decode_tracks(body, cycle, stream, model)
    except ValueError as exc:
        return {**result, 'status': 'malformed', 'detail': str(exc)[:300]}, None
    except (ImportError, RuntimeError, OSError) as exc:
        return {**result, 'status': 'decoder_unavailable', 'detail': str(exc)[:300]}, None
    regional = [storm for storm in storms if _in_region(storm)]
    result['status'] = 'available' if regional else 'no_regional_tracks'
    return result, {
        'message_count': len(storms), 'sha256': hashlib.sha256(body).hexdigest(),
        'tracks': regional,
    }


def archive_product_url(cycle):
    """Modern ECMWF permanent IFS ensemble archive; not a separate oper source."""
    lead = archive_hours(cycle)
    end = cycle + dt.timedelta(hours=lead)
    return (f'{ARCHIVE_ORIGIN}/{cycle:%Y/%m}/ecm_wf_ifs-ens_od_enfo_tf_'
            f'{cycle:%Y%m%dT%H%M%SZ}_{end:%Y%m%dT%H%M%SZ}_{lead}h.bufr')


def _bounded_product_read(url, cycle, stream, timeout, *, source):
    """Enforce a wall-time limit across the network and decoder."""
    failure = {'url': url, 'http_status': None, 'status': 'unavailable',
               'requested_cycle_utc': cycle.isoformat(), 'requested_model': 'ifs',
               'fetched_at_utc': dt.datetime.now(UTC).isoformat()}
    if source == 'ecmwf_permanent_archive':
        failure['source'] = source
    if timeout <= 0:
        return {**failure, 'detail': 'Read deadline exhausted before request', 'attempted': False}, None
    try:
        # Capture only bounded data and stop the worker even if it continues
        # to produce output. One monotonic limit includes read + decoder.
        end = time.monotonic() + timeout
        argv = [sys.executable, str(Path(__file__).resolve()), '--read-product',
                url, cycle.isoformat(), stream]
        with subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as child:
            try:
                with selectors.DefaultSelector() as selector:
                    selector.register(child.stdout, selectors.EVENT_READ)
                    output = bytearray()
                    while True:
                        remaining = end - time.monotonic()
                        if remaining <= 0 or not selector.select(remaining):
                            raise subprocess.TimeoutExpired(argv, timeout)
                        chunk = os.read(child.stdout.fileno(), min(65536, MAX_WORKER_OUTPUT_BYTES + 1 - len(output)))
                        if not chunk:
                            break
                        output.extend(chunk)
                        if len(output) > MAX_WORKER_OUTPUT_BYTES:
                            raise ValueError('Product worker output exceeds limit')
                if child.wait(timeout=max(0, end-time.monotonic())):
                    raise subprocess.CalledProcessError(child.returncode, argv)
                attempt, payload = json.loads(output)
                if time.monotonic() >= end:
                    raise subprocess.TimeoutExpired(argv, timeout)
            finally:
                if child.poll() is None:
                    child.kill()
                    child.wait()
    except subprocess.TimeoutExpired:
        return {**failure, 'detail': 'Read wall-time budget exhausted', 'attempted': True}, None
    except (subprocess.SubprocessError, OSError, ValueError) as exc:
        return {**failure, 'detail': f'Product worker failed: {type(exc).__name__}: {str(exc)[:200]}', 'attempted': True}, None
    if source == 'ecmwf_permanent_archive':
        attempt['source'] = source
    return {**attempt, 'attempted': True}, payload


def _archive_eligible(attempt):
    """Do not switch archive channels after explicit access or rate-limit rejection."""
    code = attempt['http_status']
    return (code is None or code in (200, 404, 408, 500, 502, 503, 504)) and attempt['status'] in (
        'unavailable', 'unpublished', 'empty', 'malformed')


def collect_tracks(now, stream, *, deadline=None):
    """Use the newest usable cycle for this stream, with bounded mirror/walk-back."""
    now = now.astimezone(UTC)
    base = now.replace(hour=now.hour // 6 * 6, minute=0, second=0, microsecond=0)
    attempts = []
    selected = None
    decoded = None
    first_empty = None
    rate_limited = None
    archive_remaining = ARCHIVE_BUDGET_SECONDS
    cutoff = None
    archive_allowed = stream == 'enfo'
    for hours_back in (0, 6, 12, 18):
        cycle = base - dt.timedelta(hours=hours_back)
        primary = []
        for origin in ORIGINS:
            remaining = 12 if deadline is None else min(12, deadline - time.monotonic())
            attempt, payload = _bounded_product_read(f'{origin}/{product_path(cycle, stream)}', cycle, stream, remaining, source='ecmwf_open_data')
            attempts.append(attempt)
            primary.append(attempt)
            if not attempt.get('attempted', True):
                cutoff = attempt
                break
            if not _archive_eligible(attempt):
                archive_allowed = False
            if payload is not None:
                selected, decoded = attempt, payload
                break
            if attempt['status'] == 'decoder_unavailable':
                selected = attempt
                break
            if attempt['status'] == 'empty' and first_empty is None:
                first_empty = attempt
            if attempt['http_status'] == 429:
                rate_limited = attempt
            if first_empty is not None and rate_limited is not None:
                # Do not extend an empty-response search past a provider limit.
                selected = rate_limited
                break
        if selected is not None or cutoff is not None:
            break
        if archive_allowed and len(primary) == len(ORIGINS) and all(map(_archive_eligible, primary)):
            remaining = archive_remaining if deadline is None else min(archive_remaining, deadline-time.monotonic())
            if remaining > 0:
                t0 = time.monotonic()
                attempt, payload = _bounded_product_read(archive_product_url(cycle), cycle, stream, remaining, source='ecmwf_permanent_archive')
                archive_remaining -= time.monotonic() - t0
                attempts.append(attempt)
                if payload is not None or attempt['status'] == 'decoder_unavailable':
                    selected, decoded = attempt, payload
                    break
                if not _archive_eligible(attempt):
                    archive_allowed = False
            elif archive_remaining > 0 and deadline is not None:
                # The archive would otherwise be attempted; record its actual
                # identity without opening a connection after the deadline.
                cutoff, _ = _bounded_product_read(archive_product_url(cycle), cycle, stream, 0,
                                                   source='ecmwf_permanent_archive')
                attempts.append(cutoff)
                break
    if selected is None:
        # Zero bytes are not a decoded all-clear. Prefer any validated prior
        # cycle within the original bound, while retaining empty attempts.
        selected = cutoff if cutoff is not None else first_empty
    if selected is None:
        # A missing object cannot explain a different host/cycle failing to answer.
        priority = {'malformed': 2, 'unavailable': 1, 'unpublished': 0}
        selected = max((a for a in attempts if a['status'] != 'empty'),
                       key=lambda item: priority[item['status']])
    status = selected['status']
    ok = status in ('available', 'no_regional_tracks', 'empty')
    cycle_utc = selected['requested_cycle_utc'] if decoded is not None else None
    return {**selected, 'ok': ok, 'attempts': attempts,
            'model_initialized_at_utc': cycle_utc, 'issued_at_utc': None,
            'error': None if ok else {
                'code': 'IFS_CYCLONE_' + status.upper(), 'message': selected.get('detail')},
            'response': {'model': 'ecmwf_ifs_medium_range', 'stream': stream,
                         'region': REGION, 'cycle_utc': cycle_utc,
                         **(decoded or {'message_count': 0 if status == 'empty' else None,
                                        'tracks': []})}}


if __name__ == '__main__' and len(sys.argv) == 5 and sys.argv[1] == '--read-product':
    print(json.dumps(_read_product(sys.argv[2], dt.datetime.fromisoformat(sys.argv[3]).astimezone(UTC), sys.argv[4])))
elif __name__ == '__main__' and len(sys.argv) == 3 and sys.argv[1] == '--read-permanent-archive':
    cycle = dt.datetime.fromisoformat(sys.argv[2]).astimezone(UTC)
    print(json.dumps(_read_product(archive_product_url(cycle), cycle, 'enfo')))
