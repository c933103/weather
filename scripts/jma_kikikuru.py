#!/usr/bin/env python3
"""Collect the current JMA inland-inundation map display at two report points."""
import argparse
import datetime as dt
from io import BytesIO
import json
import math
from pathlib import Path
import re
import urllib.error
import urllib.request

from collect import CITIES, JST, UTC, parse_time

MAP = 'https://www.jma.go.jp/bosai/risk/#elements:inund'
ROOT = 'https://www.jma.go.jp/bosai/jmatile/data/risk'
INDEX = f'{ROOT}/targetTimes.json'
SCHEMA = 'jma_inundation_display_v1'
BRANCH = 'data-kikikuru'
FILE = 'jma_inundation_current.json'
CITY_KEYS = ('tokyo_minato', 'takamatsu')
MAX_AGE = dt.timedelta(hours=1)
ZOOM = 10  # The public inundation layer uses even tile zooms.
PIXELS = 256
CATEGORIES = {
    (242, 231, 0, 255): '注意',
    (255, 40, 0, 255): '警戒',
    (170, 0, 170, 255): '危険',
    (12, 0, 12, 255): '災害切迫',
}


def download(url):
    req = urllib.request.Request(url, headers={'User-Agent': 'EastAsiaWeatherDaily/3.0'})
    for attempt in range(2):
        try:
            with urllib.request.urlopen(req, timeout=10) as response:
                return response.read(262_145)
        except urllib.error.HTTPError as exc:
            if attempt or exc.code < 500:
                raise
        except OSError:
            if attempt:
                raise


def tile_location(latitude, longitude):
    scale = 2 ** ZOOM
    east = (longitude + 180) / 360 * scale
    south = (1 - math.asinh(math.tan(math.radians(latitude))) / math.pi) / 2 * scale
    x, y = math.floor(east), math.floor(south)
    return x, y, (int((east - x) * PIXELS), int((south - y) * PIXELS))


def tile_display(data, pixel):
    from PIL import Image

    with Image.open(BytesIO(data)) as image:
        if image.format != 'PNG' or image.size != (PIXELS, PIXELS):
            raise ValueError('unexpected map tile format')
        colour = image.convert('RGBA').getpixel(pixel)
    if colour[3] == 0:
        return {'status': 'unshaded'}
    if colour not in CATEGORIES:
        raise ValueError('unrecognized inundation colour')
    return {'status': 'shaded', 'category': CATEGORIES[colour]}


def latest_frame(index, at):
    frames = []
    for frame in index:
        if 'inund' not in frame.get('elements', ()):
            continue
        stamp = frame.get('basetime', '')
        member = frame.get('member') or 'none'
        if (stamp != frame.get('validtime') or not re.fullmatch(r'[0-9]{14}', stamp)
                or not re.fullmatch(r'none|immed[0-9]+', member)):
            continue
        try:
            analysis = dt.datetime.strptime(stamp, '%Y%m%d%H%M%S').replace(tzinfo=UTC)
        except ValueError:
            continue
        if dt.timedelta() <= at - analysis < MAX_AGE:
            frames.append((analysis, stamp, member))
    if not frames:
        raise ValueError('no fresh inundation map time')
    return max(frames, key=lambda frame: frame[0])


def unavailable(reason):
    return {'status': 'unavailable', 'reason': reason}


def collect_display(at, fetch=download, *, cities=CITY_KEYS):
    record = {
        'schema': SCHEMA,
        'source': MAP,
        'attribution': '気象庁「浸水キキクル」を加工して作成',
        'collected_at_utc': at.isoformat(),
        'target_date_jst': at.astimezone(JST).date().isoformat(),
        'cities': {},
    }
    try:
        analysis, stamp, member = latest_frame(json.loads(fetch(INDEX)), at)
    except (AttributeError, OSError, TypeError, ValueError) as exc:
        record['cities'] = {key: unavailable(str(exc)) for key in cities}
        return record
    record['analysis_at_utc'] = analysis.isoformat()
    for key in cities:
        _, lat, lon, _ = CITIES[key]
        x, y, pixel = tile_location(lat, lon)
        url = f'{ROOT}/{stamp}/{member}/{stamp}/surf/inund/{ZOOM}/{x}/{y}.png'
        try:
            city = tile_display(fetch(url), pixel)
        except (OSError, ValueError) as exc:
            city = unavailable(str(exc))
        record['cities'][key] = dict(city, coordinates=[lat, lon], tile_url=url)
    return record


def point_matches_analysis(city, key, analysis):
    _, lat, lon, _ = CITIES[key]
    coords, url = city.get('coordinates'), city.get('tile_url')
    if coords != [lat, lon] or not isinstance(url, str):
        return False
    x, y, _ = tile_location(lat, lon)
    stamp = analysis.astimezone(UTC).strftime('%Y%m%d%H%M%S')
    prefix = f'{ROOT}/{stamp}/'
    suffix = f'/{stamp}/surf/inund/{ZOOM}/{x}/{y}.png'
    return bool(re.fullmatch(re.escape(prefix) + r'(?:none|immed[0-9]+)' +
                             re.escape(suffix), url))


def fresh_snapshot(record, day, at):
    if record.get('schema') != SCHEMA or record.get('target_date_jst') != day:
        raise ValueError('wrong JMA inundation snapshot')
    cities = record['cities']
    if not isinstance(cities, dict):
        raise ValueError('invalid JMA inundation points')
    checked = {}
    for key in CITY_KEYS:
        if key not in cities:
            continue
        city = cities[key]
        status = city.get('status') if isinstance(city, dict) else None
        if (status not in ('shaded', 'unshaded', 'unavailable') or
                (status == 'shaded' and city.get('category') not in CATEGORIES.values())):
            city = unavailable('invalid JMA inundation point')
        checked[key] = city
    collected = parse_time(record['collected_at_utc'])
    if collected > at or collected.astimezone(JST).date().isoformat() != day:
        raise ValueError('wrong JMA inundation collection time')
    if 'analysis_at_utc' in record:
        analysis = parse_time(record['analysis_at_utc'])
        if not (analysis <= collected <= at and at - analysis < MAX_AGE):
            raise ValueError('expired or future JMA inundation map time')
    elif any(city['status'] != 'unavailable' for city in checked.values()):
        raise ValueError('JMA inundation map time missing')
    if 'analysis_at_utc' in record:
        checked = {
            key: (city if city['status'] == 'unavailable' or
                  point_matches_analysis(city, key, analysis)
                  else unavailable('JMA point or tile does not match its analysis'))
            for key, city in checked.items()
        }
    return dict(record, cities=checked)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--morning', action='store_true')
    args = parser.parse_args()
    now = dt.datetime.now(UTC)
    if args.morning and not dt.time(5, 45) <= now.astimezone(JST).time() < dt.time(6):
        print('Skipping the JMA inundation refresh outside the 05:45–06:00 JST window.')
        return
    record = collect_display(now)
    if args.morning:
        checked = fresh_snapshot(record, now.astimezone(JST).date().isoformat(), now)
        if not any(point['status'] in ('shaded', 'unshaded')
                   for point in checked['cities'].values()):
            print('Skipping publication: no usable JMA inundation point.')
            return
        record = checked
    args.out.write_text(json.dumps(record, ensure_ascii=False) + '\n',
                        encoding='utf-8')


if __name__ == '__main__':
    main()
