"""Read the official HKO 256 km / 3 km radar product for a specified cutoff.

The provider JSON contains JavaScript assignment strings, *not* asset URLs.
Parse only the documented range0 grammar; no script execution. Save the
unchanged JPEG privately for the report; do not publish image bytes by default.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import io
import json
from pathlib import Path
import re
import subprocess
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler
from PIL import Image

HKT = dt.timezone(dt.timedelta(hours=8))
UTC = dt.timezone.utc
HOSTS = ('www.hko.gov.hk', 'www.weather.gov.hk')
BASE_PATH = '/wxinfo/radars/'
INDEX_LIMIT = 256_000
IMAGE_LIMIT = 4_000_000
DEFAULT_MAX_AGE_MINUTES = 30
VARIANTS = ('nradar', 'iradar')

class RadarError(ValueError):
    pass

def parse_index(raw: bytes, variant: str):
    if variant not in VARIANTS:
        raise RadarError('invalid variant')
    if len(raw) > INDEX_LIMIT:
        raise RadarError('oversized index')
    try:
        rows = json.loads(raw)['radar']['range0']['image']
    except (KeyError, TypeError, ValueError) as exc:
        raise RadarError('invalid radar index schema') from exc
    if not isinstance(rows, list) or not 1 <= len(rows) <= 128:
        raise RadarError('invalid image entries')
    grammar = re.compile(r'picture\[0\]\[(\d{1,3})\]="(rad_256_png/2d256'
                         + variant + r'_(\d{12})\.jpg)";')
    items, indexes, seen = [], set(), set()
    for row in rows:
        match = grammar.fullmatch(row) if isinstance(row, str) else None
        if not match:
            raise RadarError('unexpected 256 km assignment; refusing to evaluate')
        index, path, stamp = match.groups()
        try:
            observation = dt.datetime.strptime(stamp, '%Y%m%d%H%M').replace(tzinfo=HKT)
        except ValueError as exc:
            raise RadarError('invalid observation timestamp') from exc
        if observation.minute % 6 or int(index) in indexes or observation in seen:
            raise RadarError('invalid cadence or duplicate frame')
        indexes.add(int(index))
        seen.add(observation)
        items.append((observation, path))
    return sorted(items, reverse=True)

def eligible_frames(items, cutoff: dt.datetime, max_age_minutes: int):
    if cutoff.tzinfo is None or not 0 < max_age_minutes <= 120:
        raise RadarError('timezone-aware cutoff and bounded maximum age required')
    return [(stamp, path) for stamp, path in items
            if dt.timedelta(0) <= cutoff - stamp <= dt.timedelta(minutes=max_age_minutes)]

class SameHostRedirect(HTTPRedirectHandler):
    max_redirections = 2

    def http_error_302(self, req, fp, code, msg, headers):
        fp.close()
        # Preserve urllib's hop and location handling without draining the body.
        with io.BytesIO() as empty:
            return super().http_error_302(req, empty, code, msg, headers)

    http_error_301 = http_error_303 = http_error_307 = http_error_308 = http_error_302

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        old, new = urlsplit(req.full_url), urlsplit(newurl)
        if (new.scheme != 'https' or new.hostname != old.hostname or
                new.netloc != new.hostname or new.path != old.path or not new.path.startswith(BASE_PATH)):
            raise RadarError('unexpected radar redirect')
        return super().redirect_request(req, fp, code, msg, headers, newurl)

def _fetch_response(url: str, limit: int, timeout: float, expected_type: str):
    parsed = urlsplit(url)
    if (parsed.scheme != 'https' or parsed.netloc not in HOSTS or
            not parsed.path.startswith(BASE_PATH)):
        raise RadarError('non-official radar URL')
    request = Request(url, headers={'Accept': expected_type, 'User-Agent': 'weather-radar-reader/1'})
    with build_opener(SameHostRedirect()).open(request, timeout=timeout) as response:
        if response.status != 200 or response.headers.get_content_type() != expected_type:
            raise RadarError('unexpected radar response')
        payload = response.read(limit + 1)
        if len(payload) > limit:
            raise RadarError('oversized radar response')
        return payload, {k: response.headers.get(k) for k in ('Date', 'Last-Modified', 'Content-Type')}

def _fetch_worker(url, limit, timeout, expected_type):
    try:
        payload, headers = _fetch_response(url, int(limit), float(timeout), expected_type)
    except HTTPError as exc:
        exc.close()
        print(json.dumps({'http_status': exc.code}))
    except RadarError as exc:
        print(json.dumps({'error': str(exc)}))
    except OSError:
        print(json.dumps({'transport_error': True}))
    else:
        sys.stdout.buffer.write(json.dumps({'headers': headers}).encode() + b'\n')
        sys.stdout.buffer.write(payload)

def fetch(url: str, limit: int, timeout: float, expected_type: str):
    # The worker's bounded output contains only JSON metadata and the final
    # capped response. The parent deadline also covers DNS and response headers.
    try:
        result = subprocess.run(
            [sys.executable, str(Path(__file__).resolve()), '_fetch_worker',
             url, str(limit), str(timeout), expected_type],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            timeout=timeout, check=True,
        )
    except subprocess.TimeoutExpired as exc:
        raise TimeoutError('radar request budget exhausted') from exc
    except subprocess.CalledProcessError as exc:
        raise RadarError('radar download worker failed') from exc
    metadata, separator, payload = result.stdout.partition(b'\n')
    if not separator or len(payload) > limit:
        raise RadarError('invalid radar download worker response')
    info = json.loads(metadata)
    if 'http_status' in info:
        status = info['http_status']
        raise HTTPError(url, status, f'HTTP {status}', {}, None)
    if info.get('transport_error'):
        raise URLError('radar request failed')
    if 'error' in info:
        raise RadarError(info['error'])
    return payload, info['headers']

def verify_image(raw: bytes):
    if len(raw) > IMAGE_LIMIT:
        raise RadarError('oversized radar image')
    try:
        with Image.open(io.BytesIO(raw)) as img:
            if img.format != 'JPEG' or img.size != (577, 400):
                raise RadarError('unexpected radar image format/dimensions')
            img.verify()
        with Image.open(io.BytesIO(raw)) as img:
            img.load()
            if img.mode != 'RGB':
                raise RadarError('unexpected radar image mode')
    except (OSError, SyntaxError) as exc:
        raise RadarError('invalid or truncated JPEG') from exc
    return (577, 400)

def collect(cutoff, *, max_age_minutes=DEFAULT_MAX_AGE_MINUTES, variant='nradar',
            timeout=10, budget_seconds=45, transport=fetch):
    if variant not in VARIANTS:
        raise RadarError('invalid variant')
    if cutoff.tzinfo is None or not 0 < max_age_minutes <= 120:
        raise RadarError('timezone-aware cutoff and bounded maximum age required')
    if not 0 < timeout <= 30 or not 0 < budget_seconds <= 120:
        raise RadarError('invalid network budget')
    end = time.monotonic()+budget_seconds
    def remaining():
        seconds=end-time.monotonic()
        if seconds<=0:
            raise TimeoutError('radar request budget exhausted')
        return min(timeout,seconds)
    attempts = []
    direct_hosts = []
    requested_images = set()

    def attempt_image(host, stamp, path, *, index_meta=None):
        route = 'indexed' if index_meta is not None else 'direct_cadence'
        url = 'https://' + host + BASE_PATH + path
        if url in requested_images:
            return None
        requested_images.add(url)
        try:
            image, headers = transport(url, IMAGE_LIMIT, remaining(), 'image/jpeg')
            dims = verify_image(image)
            remaining()
        except HTTPError as exc:
            attempts.append({'host':host,'stage':'image','source_route':route,
                             'observation_hkt':stamp.isoformat(),'error':f'HTTP {exc.code}'})
            if exc.code in (401,403,429):
                raise RadarError('provider refused request; no mirror retry') from exc
            return None
        except (RadarError, URLError, OSError) as exc:
            attempts.append({'host':host,'stage':'image','source_route':route,
                             'observation_hkt':stamp.isoformat(),'error':type(exc).__name__})
            return None
        evidence = index_meta or {'index_url':None, 'index_sha256':None, 'index_headers':None}
        return image, {'status':'qualified', 'product':'HKO 256 km radar, 3 km height',
                       'variant':variant,'observation_hkt':stamp.isoformat(),
                       'cutoff_hkt':cutoff.astimezone(HKT).isoformat(),
                       'age_minutes_at_cutoff':(cutoff-stamp).total_seconds()/60,
                       'retrieved_utc':dt.datetime.now(UTC).isoformat(),
                       **evidence, 'source_route':route,
                       'timestamp_check':'image_visual_check_required',
                       'image_time_source':'provider_index' if index_meta is not None else 'cadence_filename',
                       'image_url':url,'image_headers':headers,
                       'image_sha256':hashlib.sha256(image).hexdigest(),'image_bytes':len(image),
                       'image_dimensions':list(dims),'attempts':attempts,
                       'redistribution':'private report only; public checkpoint metadata only'}

    for host in HOSTS:
        if time.monotonic()>=end:break
        prefix = 'https://' + host + BASE_PATH
        index_url = prefix + f'temp_json/{variant}_img.json?{int(time.time()*1000)}'
        try:
            raw, index_headers = transport(index_url, INDEX_LIMIT, remaining(), 'application/json')
            items = eligible_frames(parse_index(raw, variant), cutoff, max_age_minutes)
            remaining()
        except HTTPError as exc:
            attempts.append({'host':host,'stage':'index','error':f'HTTP {exc.code}'})
            if exc.code in (401,403,429):
                raise RadarError('provider refused request; no mirror retry') from exc
            if exc.code >= 500:
                direct_hosts.append(host)
            continue
        except (URLError, OSError) as exc:
            attempts.append({'host':host,'stage':'index','error':type(exc).__name__})
            direct_hosts.append(host)
            continue
        except RadarError as exc:
            # Invalid index content is not a transport outage.
            attempts.append({'host':host,'stage':'index','error':type(exc).__name__})
            continue
        if not items:
            attempts.append({'host':host,'stage':'index','error':'no frame within cutoff window'})
            continue
        evidence = {'index_url':index_url.split('?')[0], 'index_sha256':hashlib.sha256(raw).hexdigest(),
                    'index_headers':index_headers}
        for stamp, path in items[:3]:
            if time.monotonic()>=end:break
            result=attempt_image(host, stamp, path, index_meta=evidence)
            if result is not None:
                return result

    # Only transport failure qualifies a host for this bounded alternative;
    # do not retry a refusal, malformed index or a valid empty/stale list.
    # The provider publishes 6-minute timestamps; calculate at most 3 known
    # filenames no newer than cutoff, across host/date boundaries.
    if direct_hosts:
        local=cutoff.astimezone(HKT)
        aligned=local.replace(minute=local.minute-local.minute%6,second=0,microsecond=0)
        for offset in range(3):
            stamp=aligned-dt.timedelta(minutes=6*offset)
            if cutoff-stamp>dt.timedelta(minutes=max_age_minutes):
                break
            path=f'rad_256_png/2d256{variant}_{stamp:%Y%m%d%H%M}.jpg'
            for host in direct_hosts:
                if time.monotonic()>=end:break
                result=attempt_image(host,stamp,path)
                if result is not None:
                    return result
            if time.monotonic()>=end:break
    if time.monotonic()>=end:
        attempts.append({'stage':'budget','error':'request budget exhausted'})
    return None, {'status':'unavailable','product':'HKO 256 km radar, 3 km height',
                  'variant':variant,'cutoff_hkt':cutoff.astimezone(HKT).isoformat(),
                  'attempts':attempts}

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--at',required=True,help='ISO8601 cutoff with timezone, e.g. 2026-12-26T05:00:00+08:00')
    p.add_argument('--out',required=True,type=Path,help='new private output directory')
    p.add_argument('--variant',choices=VARIANTS,default='nradar')
    p.add_argument('--max-age-minutes',type=int,default=DEFAULT_MAX_AGE_MINUTES)
    a=p.parse_args()
    cutoff=dt.datetime.fromisoformat(a.at)
    if cutoff.tzinfo is None:
        p.error('cutoff must include timezone')
    if cutoff > dt.datetime.now(UTC):
        p.error('cutoff must not be in future')
    if a.out.exists():
        p.error('output directory must not exist')
    a.out.mkdir(parents=True)
    try:
        image, meta=collect(cutoff,max_age_minutes=a.max_age_minutes,variant=a.variant)
    except RadarError as exc:
        image,meta=None,{'status':'unavailable','error':str(exc),'cutoff_hkt':cutoff.astimezone(HKT).isoformat()}
    if image is not None:
        (a.out/'hko_radar.jpg').write_bytes(image)
    (a.out/'hko_radar.json').write_text(json.dumps(meta,indent=2)+'\n')
    print(json.dumps(meta,indent=2))
    return 0 if image is not None else 1

if __name__=='__main__':
    if sys.argv[1:2] == ['_fetch_worker']:
        _fetch_worker(*sys.argv[2:])
    else:
        raise SystemExit(main())
