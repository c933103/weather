"""Fetch inspectable ECMWF plots. No inference from availability or filenames."""
import concurrent.futures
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
        rec['error'] = str(err)[:160]
    return rec


def collect(cycles, folder):
    folder.mkdir(exist_ok=True, parents=True)
    items = list(requests_for(cycles))
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        rows = []
        for start in range(0, len(items), 60):
            block = items[start:start+60]
            # Probe each model and each map area before requesting every lead.
            sample = list(pool.map(lambda item: collect_one(item, folder), block[:12]))
            rows.extend(sample)
            if any('artifact' in r for r in sample[8:]):
                rows.extend(pool.map(lambda item: collect_one(item, folder), block[12:]))
    result = {'notice': 'Verify chart title, actual cycle, valid time, legend and geography. '
              'Missing or unavailable plots require direct retrieval. Wave legends are in the viewer.',
              'downloaded': sum('artifact' in r for r in rows), 'requests': rows}
    (folder/'charts.json').write_text(json.dumps(result, indent=2))
    return result


if __name__ == '__main__':
    from wnp_watch_collect import latest_cycles
    result = collect(latest_cycles(dt.datetime.now(dt.timezone.utc)), Path('output/wnp-watch/charts'))
    print('ECMWF PNGs retrieved for inspection:', result['downloaded'], '/', len(result['requests']))
