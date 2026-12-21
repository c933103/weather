"""Fetch inspectable ECMWF plots. No inference from availability or filenames."""
import time
import datetime as dt
import hashlib
import json
from pathlib import Path
from urllib.parse import urlencode, urlsplit, urljoin
import urllib.request

ROOT = 'https://charts.ecmwf.int/'
POINTS = {'prd': (21.75, 114.25), 'luzon': (20.5, 121.5),
          'taiwan': (24.75, 121.75), 'tokaido': (34.95, 138.4)}
AREAS = ('opencharts_south_east_asia_and_indonesia', 'opencharts_eastern_asia')


def requests_for(cycles):
    for cycle in cycles:
        stamp = cycle.strftime('%Y%m%d%H')
        for region, (lat, lon) in POINTS.items():
            for prefix in ('', 'aifs_ens_'):
                yield (f'{stamp}-{prefix or "ifs_"}{region}', prefix+'opencharts_meteogram',
                       dict(base_time=cycle, lat=lat, lon=lon, epsgram=prefix+'classical_10d'))
        for step in (12, 24, 36, 48, 60, 72, 96, 120, 144, 168, 192, 216, 240):
            for area in AREAS:
                for param in ('swhg4', 'swhg2'):
                    yield (f'{stamp}-{area}-{param}-{step}', 'medium-swh-probability',
                           dict(base_time=cycle, valid_time=cycle+dt.timedelta(hours=step),
                                projection=area, param=param))


def checked(url):
    p = urlsplit(url)
    if p.scheme != 'https' or not (p.hostname or '').endswith('.ecmwf.int'):
        raise ValueError('Unexpected chart origin')
    return url


class Redirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return super().redirect_request(req, fp, code, msg, headers, checked(newurl))


def read(url):
    with urllib.request.build_opener(Redirect).open(checked(url), timeout=8) as res:
        data = res.read(4_000_001)
        if len(data) > 4_000_000:
            raise ValueError('Oversize chart')
        return data


def collect_one(item, folder):
    name, product, params = item
    def query(fmt):
        return urlencode({k: v.strftime(fmt) if isinstance(v, dt.datetime) else v
                          for k, v in params.items()})
    url = ROOT+'opencharts-api/v1/products/'+product+'/?'+query('%Y-%m-%dT%H:%M:%SZ')
    rec = dict(api=url, viewer=ROOT+'products/'+product+'?'+query('%Y%m%d%H%M'),
               status='PENDING')
    try:
        data = read(url)
        if data.lstrip().startswith(b'{'):
            response = json.loads(data)
            link = response['data']['link']
            if isinstance(link, dict):
                link = link['href']
            rec['image_url'] = checked(urljoin(url, link))
            data = read(rec['image_url'])
        if not data.startswith(b'\x89PNG\r\n\x1a\n') or not data.endswith(b'IEND\xaeB`\x82'):
            raise ValueError('Expected PNG, check viewer manually')
        file = folder/(name+'.png')
        file.write_bytes(data)
        rec.update(status='PNG_REQUIRES_VISUAL_VERIFICATION', artifact=file.name,
                   sha256=hashlib.sha256(data).hexdigest())
    except Exception as err:
        rec['http_status'] = getattr(err, 'code', None)
        rec['error'] = str(err)[:160]
    return rec


def collect(cycles, folder):
    folder.mkdir(exist_ok=True, parents=True)
    blocks = [list(requests_for([cycle])) for cycle in cycles]
    rows = []
    deadline = time.monotonic()+220
    # Try one meteogram for each base time before expanding a cycle.
    # Serial requests prevent a missing new run exhausting the host quota.
    stopped = None
    def attempt(item):
        nonlocal stopped
        if stopped or time.monotonic()>=deadline:
            stopped = stopped or 'time budget'
            return False
        if rows:
            time.sleep(2)
        rec = collect_one(item,folder)
        rows.append(rec)
        if rec.get('http_status') in (403,429):
            stopped = rec['error']
        return 'artifact' in rec
    ok = {}
    for i in (0,1,8,10):
        for j,block in enumerate(blocks):
            ok[j,i] = attempt(block[i])
    for i in (2,3,4,5,6,7,9,11,*range(12,60)):
        for j,block in enumerate(blocks):
            probe = i%2 if i<8 else 8+2*((i-8)//2%2)
            if ok[j,probe]:
                attempt(block[i])
    result = {'notice': 'Verify chart title, actual cycle, valid time, legend and geography. '
              'Missing or unavailable plots require direct retrieval. Wave legends are in the viewer.',
              'stopped': stopped, 'planned': sum(map(len,blocks)), 'downloaded': sum('artifact' in r for r in rows), 'requests': rows}
    (folder/'charts.json').write_text(json.dumps(result, indent=2))
    return result


if __name__ == '__main__':
    from wnp_watch_collect import latest_cycles
    from wnp_fields import collect as collect_fields
    cycles=latest_cycles(dt.datetime.now(dt.timezone.utc))
    folder=Path('output/wnp-watch/charts')
    try:
        fields=collect_fields(cycles,folder)
        print('Decoded IFS probabilities:',[len(r['fields']) for r in fields['runs']],flush=True)
    except Exception as exc:
        print('Probability retrieval failed:',str(exc)[:160],flush=True)
    result = collect(cycles,folder)
    print('ECMWF PNGs retrieved for inspection:', result['downloaded'], '/', len(result['requests']))
