"""Offline replay of Weather #70 draft ff3081de62254669867174e67e2ad9736eee865f.
The parser and baseline test fixture are copied from this exact GitHub patch.
The Tamsui fixture is synthetic XML, not an authenticated upstream response.
Government product documentation: https://opendata.cwa.gov.tw/dataset/observation/F-A0021-001
Run: python3 datastore-envelope-replay.py (standard library; no network).
"""
import datetime as dt
import xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo
from copy import deepcopy
UTC = dt.timezone.utc
CWA_TIDE_NAMESPACE = '{urn:cwa:gov:tw:cwacommon:0.1}'
CWA_TAMSUI_LOCATION_ID = '65000100'
CWA_TIDE_DATUM_FIELDS = {
    'height_twvd': 'AboveTWVD',
    'height_local_msl': 'AboveLocalMSL',
    'height_chart_datum': 'AboveChartDatum',
}


def cwa_tide_datastore(source, start, end):
    """Normalize only the official town-level product, never hourly station 1102.

    Missing dates, conflicting entries, an incorrect unit/datum or an
    unrecognized upstream response leave the fallback unqualified.
    """
    if not isinstance(source, dict) or source.get('ok') is not True:
        return None
    body = source.get('response')
    if not isinstance(body, str) or '<!DOCTYPE' in body or '<!ENTITY' in body:
        return None
    ns = CWA_TIDE_NAMESPACE

    def stamp(value):
        result = dt.datetime.fromisoformat(value.replace('Z', '+00:00'))
        if result.utcoffset() is None:
            raise ValueError('CWA date is missing timezone')
        return result.astimezone(UTC)

    taipei = ZoneInfo('Asia/Taipei')
    day = start.astimezone(taipei).date()
    days = set()
    while day <= (end - dt.timedelta(microseconds=1)).astimezone(taipei).date():
        days.add(day)
        day += dt.timedelta(days=1)

    try:
        root = ET.fromstring(body)
        if (root.tag != ns + 'cwaopendata' or root.findtext(ns + 'Dataid') != 'F-A0021-001'
                or stamp(root.findtext(ns + 'Sent', '')) > start):
            return None
        path = lambda *tags: '/'.join(ns + tag for tag in tags)
        eligible = []
        for resource in root.findall(path('Resources', 'Resource')):
            temporal = resource.find(path('Metadata', 'Temporal'))
            if temporal is None:
                continue
            if not (stamp(temporal.findtext(ns + 'StartTime', '')) <= start
                    and stamp(temporal.findtext(ns + 'EndTime', '')) >= end):
                continue
            units = [e.findtext(ns + 'Units') for e in resource.findall(path('Metadata', 'WeatherElements', 'WeatherElement'))
                     if e.findtext(ns + 'TagName') == 'TideHeights']
            if units != ['cm']:
                continue
            eligible.extend(x for x in resource.findall(path('Data', 'TideForecasts', 'Location'))
                            if x.findtext(ns + 'LocationId') == CWA_TAMSUI_LOCATION_ID)
        if len(eligible) != 1:
            return None
        seen_days = set()
        by_time = {}
        for row in eligible[0].findall(path('TimePeriods', 'Daily')):
            date = dt.date.fromisoformat(row.findtext(ns + 'Date', ''))
            if date not in days:
                continue
            times = row.findall(ns + 'Time')
            if date in seen_days or not times:
                return None
            seen_days.add(date)
            for event in times:
                when = stamp(event.findtext(ns + 'DateTime', ''))
                if when.astimezone(taipei).date() != date:
                    return None
                if not start <= when < end:
                    continue
                kind = {'滿潮': 'high', '乾潮': 'low'}.get(event.findtext(ns + 'Tide'))
                if kind is None:
                    return None
                values = {key: int(event.findtext(path('TideHeights', field), ''))
                          for key, field in CWA_TIDE_DATUM_FIELDS.items()}
                item = {'time': when.isoformat(), 'kind': kind, **values}
                if when in by_time and by_time[when] != item:
                    return None
                by_time[when] = item
        ordered = [by_time[k] for k in sorted(by_time)]
        if seen_days != days or {row['kind'] for row in ordered} != {'high', 'low'}:
            return None
        if any(a['kind'] == b['kind'] for a, b in zip(ordered, ordered[1:])):
            return None
        return ordered
    except (ValueError, ET.ParseError, AttributeError, OverflowError):
        return None



NS = 'urn:cwa:gov:tw:cwacommon:0.1'
START = dt.datetime(2026, 12, 15, 21, tzinfo=UTC)
END = START + dt.timedelta(days=1)
# Read back from the official Tamsui HTML for the Dec 16 edition. The
# enclosing XML is a synthetic fixture based on CWA's public product example,
# not an authenticated response. Adjacent rows exercise window clipping.
ROWS = [
    ('2026-12-16T02:50:00+08:00', '滿潮', (80, 88, 272)),
    ('2026-12-16T09:03:00+08:00', '乾潮', (-114, -105, 78)),
    ('2026-12-16T15:35:00+08:00', '滿潮', (105, 113, 297)),
    ('2026-12-16T21:53:00+08:00', '乾潮', (-81, -72, 111)),
    ('2026-12-17T03:47:00+08:00', '滿潮', (77, 85, 269)),
    ('2026-12-17T05:00:00+08:00', '乾潮', (-70, -60, 122)),
]


def source_tree(rows=ROWS):
    node = ET.fromstring(f'''<cwaopendata xmlns="{NS}">
      <Dataid>F-A0021-001</Dataid><Sent>2026-12-16T00:07:03+08:00</Sent>
      <Resources><Resource><Metadata><Temporal>
      <StartTime>2026-12-16T00:00:00+08:00</StartTime>
      <EndTime>2027-01-16T00:00:00+08:00</EndTime></Temporal>
      <WeatherElements><WeatherElement><TagName>TideHeights</TagName>
      <Units>cm</Units></WeatherElement></WeatherElements></Metadata>
      <Data><TideForecasts><Location><LocationId>65000100</LocationId>
      <TimePeriods/></Location></TideForecasts></Data></Resource></Resources>
      </cwaopendata>''')
    def sub(parent, key, value=None):
        child = ET.SubElement(parent, f'{{{NS}}}{key}')
        if value is not None:
            child.text = str(value)
        return child
    periods = node.find('.//{*}TimePeriods')
    days = {}
    for instant, tide, values in rows:
        day = instant[:10]
        if day not in days:
            days[day] = sub(periods, 'Daily')
            sub(days[day], 'Date', day)
        event = sub(days[day], 'Time')
        sub(event, 'DateTime', instant)
        sub(event, 'Tide', tide)
        for k, v in zip(('AboveTWVD', 'AboveLocalMSL', 'AboveChartDatum'), values):
            field = event.find('{*}TideHeights')
            if field is None:
                field = sub(event, 'TideHeights')
            sub(field, k, v)
    return node


def sources(tree=None):
    if tree is None:
        tree = source_tree()
    return {'cwa/tamsui_tides': {'ok': False, 'http_status': 404},
            'cwa/tide_api': {'ok': True, 'response': ET.tostring(tree, encoding='unicode')},
            'cwa/tamsui_hourly_tide': {'ok': True, 'response': {'chart_data': [{'astron_tide': 8}]}}}



def check(tree, expected):
    received = cwa_tide_datastore(sources(tree)['cwa/tide_api'], START, END)
    assert (len(received) if received is not None else None) == expected, received
    if received is not None:
        return received

def add_field(root, name, text):
    ET.SubElement(root, f'{{{NS}}}{name}').text = text

base = source_tree()
add_field(base, 'Status', 'Actual')
add_field(base, 'MsgType', 'Issue')
check(base, 4)
test_product = deepcopy(base)
test_product.find('{*}Status').text = 'Test'
check(test_product, 4)
cancel_message = deepcopy(base)
cancel_message.find('{*}MsgType').text = 'Cancel'
check(cancel_message, 4)
duplicate_event = deepcopy(base)
day = duplicate_event.find('.//{*}Daily')
day.append(deepcopy(day.findall('{*}Time')[1]))
check(duplicate_event, 4)
conflict_event = deepcopy(duplicate_event)
conflict_event.find('.//{*}Daily').findall('{*}Time')[-1].find('.//{*}AboveTWVD').text = '0'
check(conflict_event, None)
datums = deepcopy(base)
event = datums.find('.//{*}Daily').findall('{*}Time')[1]
add_field(event.find('{*}TideHeights'), 'AboveLocalMSL', '0')
assert check(datums, 4)[0]['height_local_msl'] == -105
two = deepcopy(base)
day = two.find('.//{*}Daily')
for row in day.findall('{*}Time')[1:3]:
    day.remove(row)
check(two, 2)
print('seven exact draft XML replays passed; accepted Test, Cancel, duplicate row, duplicate datum field and paired loss; rejected conflicting duplicate row')
