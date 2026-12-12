#!/usr/bin/env python3
"""Official extended-temperature products, kept distinct from IFS/AIFS.

HKO publishes a daily probability graphic, not a documented numerical
probability API. Fetch and validate the actual image, but don't republish
the restricted source graphic in the public data branch or Actions logs.
An optional private local directory can retain the original bytes.
JMA publishes daily forecasts and five-day mean temperature guidance.
Never present the latter as daily extremes or as a forecaster-issued value.
"""
from __future__ import annotations
import csv
import datetime as dt
import hashlib
import io
import json
import math
import os
from pathlib import Path
import subprocess
import tempfile
from email.utils import parsedate_to_datetime
from urllib.request import Request
import urllib.request
from urllib.error import HTTPError
from zoneinfo import ZoneInfo

UTC = dt.timezone.utc
JST = ZoneInfo('Asia/Tokyo')
HKT = ZoneInfo('Asia/Hong_Kong')
HKO_PAGE = 'https://www.hko.gov.hk/en/probfcst/tempfcst.htm'
HKO_TERMS = 'https://www.hko.gov.hk/en/appweb/applink.htm'
HKO_DAILY = 'https://data.weather.gov.hk/weatherAPI/opendata/weather.php?dataType=fnd&lang=en'
JMA_PAGE = 'https://www.data.jma.go.jp/cpd/twoweek/'
JMA_ISSUED = JMA_PAGE + 'data/Latest/data_{station}.json'
JMA_GUIDANCE = 'https://www.data.jma.go.jp/risk/probability/guidance/download2w.php?2week_t_{station}.csv'
JMA_GUIDANCE_PAGE = 'https://www.data.jma.go.jp/risk/probability/guidance/csv_k2w.php'
STATIONS = {'tokyo': ('東京（気象庁観測点）', '44132', '47662', '130000'),
            'takamatsu': ('高松', '72086', '47891', '370000')}
GRAPH_FIELDS = {'max': 'ttmax', 'min': 'ttmin'}
DAYS = 14

def now_utc():
    return dt.datetime.now(UTC)

def timestamp(s):
    v = dt.datetime.fromisoformat(str(s).replace('Z', '+00:00'))
    if v.tzinfo is None:
        raise ValueError('timestamp has no timezone')
    return v.astimezone(UTC)

def number(v):
    if isinstance(v, bool) or v is None or str(v).strip() == '':
        return None
    try:
        x = float(v)
        return x if math.isfinite(x) and -90 <= x <= 65 else None
    except (ValueError, TypeError):
        return None

def good_age(issued, collected, hours=36):
    return -0.1 <= (collected - issued).total_seconds()/3600 <= hours

def day_list(target):
    d = dt.date.fromisoformat(target)
    return [(d+dt.timedelta(days=i)).isoformat() for i in range(DAYS)]

def hko_graph_url(kind, host='www.hko.gov.hk'):
    return f'https://{host}/probfcst/{GRAPH_FIELDS[kind]}_HKO_plume.png'

def collect_hko_graphic(kind, collected=None, private_dir=None, *, fetch=None):
    """Actual binary intake, signature/digest/freshness evidence, no public pixels."""
    from PIL import Image
    collected = collected or now_utc()
    if fetch is None:
        def fetch(url):
            with urllib.request.urlopen(Request(url, headers={
                'User-Agent': 'EastAsiaWeatherDaily/3.0 (github.com/c933103/weather)',
                'Accept': 'image/png', 'Cache-Control': 'no-cache',
            }), timeout=15) as response:
                return response.status, response.headers, response.read(4_000_001)
    attempts = []
    for host in ('www.hko.gov.hk', 'www.weather.gov.hk'):
        url = hko_graph_url(kind, host)
        try:
            status, headers, blob = fetch(url)
            if status != 200 or len(blob) > 4_000_000 or not blob.startswith(b'\x89PNG\r\n\x1a\n'):
                raise ValueError('unexpected HTTP response or non-PNG graphic')
            with Image.open(io.BytesIO(blob)) as im:
                width, height = im.size
                if not (300 <= width <= 5000 and 120 <= height <= 5000):
                    raise ValueError('unexpected graphic dimensions')
                im.verify()
            # The header is not a meteorological issue time. Never invent the
            # forecast dates: the original chart has its own printed axis.
            modified = None
            if headers.get('Last-Modified'):
                try:
                    modified = parsedate_to_datetime(headers['Last-Modified']).astimezone(UTC)
                except (TypeError, ValueError, OverflowError):
                    pass
            freshness = 'unverified'
            age = None
            if modified:
                age = (collected-modified).total_seconds()/3600
                freshness = 'current' if good_age(modified, collected) else 'stale'
            digest = hashlib.sha256(blob).hexdigest()
            if private_dir is not None:
                dest = Path(private_dir)
                dest.mkdir(parents=True, exist_ok=True)
                (dest/f'hko_extended_{kind}.png').write_bytes(blob)
            return {'ok': True, 'http_status': status, 'url': url,
                    'fetched_at_utc': now_utc().isoformat(), 'issued_at_utc': None,
                    'freshness': {'status': freshness, 'age_hours': age,
                                  'basis': 'HTTP Last-Modified, not verified issuance'},
                    'error': None, 'attempts': attempts,
                    'response': {'provider': 'Hong Kong Observatory',
                        'source_page': HKO_PAGE, 'source_url': url,
                        'kind': kind, 'format': 'PNG', 'bytes': len(blob),
                        'sha256': digest, 'width': width, 'height': height,
                        'last_modified_utc': modified.isoformat() if modified else None,
                        'valid_dates': 'native printed date axis; not numerically decoded',
                        'product': '14-day daily extreme probability graphic (±1°C)',
                        'redistribution': 'Original image not included in public bundle; retain only privately or link to source.',
                        'terms': HKO_TERMS}}
        except (OSError, ValueError, HTTPError) as exc:
            attempts.append({'url': url, 'error': str(exc)[:200]})
    return {'ok': False, 'http_status': None, 'url': hko_graph_url(kind),
            'fetched_at_utc': now_utc().isoformat(), 'issued_at_utc': None,
            'freshness': {'status': 'unverified', 'age_hours': None},
            'error': {'code': 'HKO_EXTENDED_GRAPHIC_UNAVAILABLE', 'message': str(attempts)},
            'response': None, 'attempts': attempts}

def parse_hko_daily(source, target, collected):
    if not source.get('ok') or not isinstance(source.get('response'), dict):
        return []
    doc = source['response']
    try:
        issue = timestamp(doc['updateTime'])
    except (KeyError, ValueError, TypeError):
        return []
    if not good_age(issue, collected):
        return []
    days = set(day_list(target))
    result = []
    for row in doc.get('weatherForecast', []):
        try:
            day = dt.datetime.strptime(row['forecastDate'], '%Y%m%d').date().isoformat()
            hi, lo = row['forecastMaxtemp'], row['forecastMintemp']
            high = number(hi['value']) if hi.get('unit') == 'C' else None
            low = number(lo['value']) if lo.get('unit') == 'C' else None
        except (ValueError, TypeError, KeyError):
            continue
        if day not in days or high is None or low is None or high < low:
            continue
        result.extend({'date': day, 'kind': k, 'value': v,
                       'method': 'daily', 'issued_at_utc': issue.isoformat(),
                       'source': HKO_DAILY}
                      for k,v in (('high',high),('low',low)))
    return result

def parse_jma_daily(source, target, collected, station):
    """Use explicit weekly max/min arrays; never guess order of short-term temps."""
    if not source.get('ok') or not isinstance(source.get('response'), list):
        return []
    days = set(day_list(target))
    entries = {}
    for product in source['response']:
        if not isinstance(product, dict):
            continue
        try:
            issue = timestamp(product['reportDatetime'])
        except (KeyError, ValueError, TypeError):
            continue
        if not good_age(issue, collected):
            continue
        for series in product.get('timeSeries', []):
            times = series.get('timeDefines', [])
            for area in series.get('areas', []):
                if str(area.get('area', {}).get('code')) != station:
                    continue
                if not ('tempsMax' in area and 'tempsMin' in area):
                    continue
                for i,t in enumerate(times):
                    try:
                        day = timestamp(t).astimezone(JST).date().isoformat()
                    except (ValueError, TypeError):
                        continue
                    if day not in days:
                        continue
                    for kind,field in (('high','tempsMax'),('low','tempsMin')):
                        val = area.get(field, [])
                        v = number(val[i]) if i < len(val) else None
                        if v is None:
                            continue
                        limits = []
                        for suffix in ('Lower','Upper'):
                            ar = area.get(field+suffix, [])
                            limits.append(number(ar[i]) if i < len(ar) else None)
                        lower,upper = limits
                        if lower is None or upper is None or not lower<=v<=upper:
                            lower=upper=None
                        key=(day,kind)
                        if key in entries and entries[key]['issued_at_utc'] >= issue.isoformat():
                            continue
                        entries[key]={'date':day,'kind':kind,'value':v,
                            'lower':lower,'upper':upper,'method':'daily',
                            'issued_at_utc':issue.isoformat(),'source':source.get('url')}
    # When both extremes exist, reject inconsistent pairs.
    bad={day for day in days if (day,'high') in entries and (day,'low') in entries
         and entries[(day,'high')]['value'] < entries[(day,'low')]['value']}
    return [v for (day,_),v in sorted(entries.items()) if day not in bad]

def parse_jma_issued(source, target, collected, station):
    """JMA two-week public website JSON; same dates and values as its table.

    wk1 = calendar-day extrema, wk2 = centered five-day means of extrema.
    reportDate is the website's product update, not an NWP initialization.
    The page updates today/wk1 at other hours as well as the daily 14:30
    two-week issuance, so do not infer the latter's minute from a later update.
    """
    doc = source.get('response')
    if not source.get('ok') or not isinstance(doc, dict):
        return [], [], None
    expected_url = JMA_ISSUED.format(station=station)
    if source.get('url') != expected_url:
        return [], [], None
    if 'No' in doc and str(doc['No']) != station:
        return [], [], None
    try:
        stamp = doc['reportDate']
        hour = int(stamp['hh'])
        minute = 30 if hour == 14 else 0
        issue = dt.datetime(int(stamp['yy']), int(stamp['mm']), int(stamp['dd']),
                            hour, minute, tzinfo=JST).astimezone(UTC)
    except (ValueError, KeyError, TypeError, OverflowError):
        return [], [], None
    if not good_age(issue, collected):
        return [], [], issue.isoformat()
    dates = set(day_list(target))
    # The official table refreshes daily forecast values at 05:00/11:00.
    # Its second-week series still has the previous 14:30 issuance's centres.
    week2_issue_day = issue.astimezone(JST).date() - dt.timedelta(days=1 if hour < 14 else 0)
    result = {}
    for group, method in (('wk1', 'daily'), ('wk2', 'official_5day')):
        entries = {}
        rows = doc.get(group)
        if not isinstance(rows, list):
            result[group] = []
            continue
        for row in rows:
            try:
                kind = {'2': 'high', '3': 'low'}.get(str(row['elem']))
                day = dt.date(int(row['yy']), int(row['mm']), int(row['dd']))
                value = number(row.get('fcst'))
                if kind is None or value is None or day.isoformat() not in dates:
                    continue
                # The official site prints wk2 at the centre of each ±2-day
                # interval. Reject unexpected dates and do not turn it daily.
                lead = (day - issue.astimezone(JST).date()).days
                if group == 'wk2' and not 8 <= (day-week2_issue_day).days <= 12:
                    continue
                if group == 'wk1' and not 0 <= lead <= 7:
                    continue
                item = {'date': day.isoformat(), 'kind': kind, 'value': value,
                        'method': method, 'source': expected_url,
                        'product_updated_at_utc': issue.isoformat(),
                        'forecast_rank': row.get('rank')}
                lower, upper = number(row.get('lower')), number(row.get('upper'))
                if lower is not None and upper is not None and lower <= value <= upper:
                    item['lower'], item['upper'] = lower, upper
                else:
                    item['lower'] = item['upper'] = None
                item['normal'] = number(row.get('nrm'))
                if group == 'wk2':
                    item['period_start'] = (day-dt.timedelta(days=2)).isoformat()
                    item['period_end'] = (day+dt.timedelta(days=2)).isoformat()
                entries[(item['date'],kind)] = item
            except (KeyError, TypeError, ValueError, OverflowError):
                continue
        bad = {day for day in dates if (day,'high') in entries and (day,'low') in entries
               and entries[(day,'high')]['value'] < entries[(day,'low')]['value']}
        result[group] = [v for (day,_),v in sorted(entries.items()) if day not in bad]
    return result['wk1'], result['wk2'], issue.isoformat()


def cdf_quantile(xs, probs, p):
    if not (len(xs)==len(probs) and probs[0]<=p<=probs[-1]):
        return None
    for i, v in enumerate(probs):
        if v>=p:
            if i==0 or v==probs[i-1]:
                return xs[i]
            return xs[i-1]+(xs[i]-xs[i-1])*(p-probs[i-1])/(v-probs[i-1])
    return None

def parse_jma_guidance(source, target, collected, station):
    """JMA public 5-day mean guidance CSV, absolute °C from anomaly+normal.
    Retain full CDF in raw CSV; no extrapolation of truncated distributions.
    Model initialization date is not the publication time.
    """
    if not source.get('ok') or not isinstance(source.get('response'), str):
        return [], None
    rows=list(csv.reader(io.StringIO(source['response'].lstrip('\ufeff'))))
    try:
        header=rows[0]
        init=dt.date(*map(int, header[:3]))
        xs=[float(x) for x in header[11:212]]
    except (ValueError, IndexError, TypeError):
        return [], None
    if len(xs)!=201 or any(abs(x-(-10+i/10))>1e-5 for i,x in enumerate(xs)):
        return [], None
    # At 05:00 JST the previous day's guidance (published ~09:30) is normal.
    if not 0 <= (collected.astimezone(JST).date()-init).days <= 2:
        return [], init.isoformat()
    dates=set(day_list(target))
    entries={}
    for row in rows[1:]:
        try:
            start=dt.date(*map(int,row[:3])); end=dt.date(*map(int,row[3:6]))
            if len(row)<215 or row[6].strip()!='5' or row[7].strip()!=station or row[9].strip()!='3':
                continue
            if end-start!=dt.timedelta(days=4) or start<=init:
                continue
            elem=row[8].strip()
            if elem not in ('2','3'):
                continue
            center=start+dt.timedelta(days=2)
            day=center.isoformat()
            if day not in dates:
                continue
            anomaly=int(row[10])/10; normal=int(row[214])/10
            if abs(anomaly)>40 or not -60<=normal<=55:
                continue
            v=number(anomaly+normal)
            if v is None:
                continue
            probs=[float(x) for x in row[11:212]]
            if len(probs)!=201 or any(not math.isfinite(p) or not 0<=p<=100 for p in probs) or any(b<a for a,b in zip(probs,probs[1:])):
                continue
            q10=cdf_quantile(xs,probs,10);q90=cdf_quantile(xs,probs,90)
            lower=round(normal+q10,2) if q10 is not None else None
            upper=round(normal+q90,2) if q90 is not None else None
            if lower is None or upper is None or not lower<=v<=upper:
                # A skewed CDF can place a mean outside central quantiles;
                # preserve valid interval without pretending the mean is median.
                if lower is None or upper is None or lower>upper:
                    lower=upper=None
            kind='high' if elem=='2' else 'low'
            key=(day,kind)
            if key in entries:
                continue
            entries[key]={'date':day,'kind':kind,'value':round(v,2),
                'lower':lower,'upper':upper,'method':'guidance_5day',
                'period_start':start.isoformat(),'period_end':end.isoformat(),
                'model_initial_date':init.isoformat(),'normal':normal,
                'anomaly':anomaly,'source':source.get('url') or JMA_GUIDANCE.format(station=station)}
        except (ValueError, IndexError, TypeError, OverflowError):
            continue
    bad={day for day in dates if (day,'high') in entries and (day,'low') in entries
         and entries[(day,'high')]['value']<entries[(day,'low')]['value']}
    return [v for (day,_),v in sorted(entries.items()) if day not in bad],init.isoformat()

# Weather icons are categorical summaries of issued official codes, using
# the same open emoji assets as the model charts (not provider artwork).
HKO_ICON = {
    50:'☀', 51:'🌤', 52:'🌤', 53:'🌦', 54:'🌦',
    60:'☁', 61:'☁', 62:'🌧', 63:'🌧', 64:'🌧', 65:'⛈',
    83:'🌫', 84:'🌫', 85:'🌫',
}
JMA_ICON = {
    **dict.fromkeys((100,), '☀'),
    **dict.fromkeys((101,110,111,132), '🌤'),
    **dict.fromkeys((102,103,112,113,114,120,121,122,126,127,128,129), '🌦'),
    **dict.fromkeys((104,105,106,107,115,116,117,118,124,160,170,181), '❄'),
    **dict.fromkeys((119,123,125,208,240), '⛈'),
    **dict.fromkeys((130,131,209), '🌫'),
    **dict.fromkeys((200,), '☁'),
    **dict.fromkeys((201,210,211), '⛅'),
    **dict.fromkeys((202,203,212,213,214,300,301,302,308,311,313), '🌧'),
    **dict.fromkeys((204,205,206,207,215,216,217,218,260,270,281,303,304,309,314,315,316,317,340,361,371,400,401,402,403,406,407,409,411,413,414,420,421,422,423,425,426,427,450), '❄'),
}

def official_weather(source, target, collected, agency):
    """Date-bound issued daily weather; JMA reliability means rain/no rain.
    Do not infer a temperature-confidence grade from PSR or JMA A/B/C.
    """
    result = {}
    if not source.get('ok'):
        return result
    doc = source.get('response')
    dates = set(day_list(target))
    if agency == 'hko' and isinstance(doc, dict):
        try:
            issue = timestamp(doc['updateTime'])
        except (KeyError, TypeError, ValueError):
            return result
        if not good_age(issue, collected):
            return result
        for row in doc.get('weatherForecast', []):
            try:
                day = dt.datetime.strptime(row['forecastDate'],'%Y%m%d').date().isoformat()
                code = int(row['ForecastIcon'])
            except (KeyError, TypeError, ValueError):
                continue
            if day not in dates:
                continue
            weather = str(row.get('forecastWeather',''))
            emoji = HKO_ICON.get(code)
            # HKO also uses icons such as "cool", "windy" or "dry".
            # Those do not identify sky/precipitation; use explicit issued
            # weather text instead, never invent a sky state from temperature.
            if not emoji:
                s = weather.lower()
                if 'thunder' in s: emoji = '⛈'
                elif 'snow' in s: emoji = '❄'
                elif 'rain' in s or 'shower' in s: emoji = '🌧'
                elif 'sunny intervals' in s or 'sunny periods' in s or 'bright periods' in s: emoji = '🌤'
                elif 'sunny' in s: emoji = '☀'
                elif 'cloudy' in s or 'overcast' in s: emoji = '☁'
                elif 'fog' in s or 'mist' in s: emoji = '🌫'
            result[day] = {'emoji':emoji,'code':code,'text':weather,
                'source':'HKO','issued_at_utc':issue.isoformat(),
                'psr':row.get('PSR')}
        return result
    if agency != 'jma' or not isinstance(doc, list):
        return result
    for product in doc:
        try:
            issue=timestamp(product['reportDatetime'])
        except (KeyError,TypeError,ValueError):
            continue
        if not good_age(issue,collected):
            continue
        stamp=issue.isoformat()
        for series in product.get('timeSeries',[]):
            for area in series.get('areas',[]):
                if str(area.get('area',{}).get('code'))!='130010':
                    continue
                codes=area.get('weatherCodes',[])
                reliabilities=area.get('reliabilities',[])
                weathers=area.get('weathers',[])
                for i,t in enumerate(series.get('timeDefines',[])):
                    try:
                        day=timestamp(t).astimezone(JST).date().isoformat()
                    except (TypeError,ValueError):
                        continue
                    if day not in dates:
                        continue
                    cell=result.setdefault(day,{})
                    if i<len(codes):
                        try:
                            code=int(codes[i])
                        except (TypeError,ValueError):
                            code=None
                        emoji=JMA_ICON.get(code)
                        if emoji and stamp>=cell.get('issued_at_utc',''):
                            cell.update(emoji=emoji,code=code,
                                        text=weathers[i] if i<len(weathers) else None,
                                        source='JMA',issued_at_utc=stamp)
                    if (i<len(reliabilities) and reliabilities[i] in ('A','B','C')
                            and stamp>=cell.get('reliability_issued_at_utc','')):
                        cell.update(reliability=reliabilities[i],
                                    reliability_issued_at_utc=stamp,
                                    reliability_basis='JMA precipitation occurrence')
    return result


def attach_chart_annotations(outlook, raw, calculated):
    """Bind official weather and the separate common IFS reference to this
    exact edition. IFS reference grades are not official forecast confidence.
    The IFS weather fallback is visibly starred; unsupported days stay —.
    """
    from chart_data import EMOJI_ASSETS, SITES, daily_icon, get_hourly
    target=outlook['target_date_jst']
    collected=timestamp(outlook['collected_at_utc'])
    sources=raw.get('sources',{})
    official={
        '香港（HKO）':official_weather(sources.get('hko/forecast',{}),target,collected,'hko'),
        '東京（JMA）':official_weather(sources.get('jma/tokyo_forecast',{}),target,collected,'jma'),
    }
    # Older recovery bundles can carry the normalized records separately.
    for label, existing in (('香港（HKO）',outlook['hko'].get('weather',{})),
                            ('東京（JMA）',outlook['jma']['tokyo'].get('weather',{}))):
        if not official[label]:
            official[label]=existing
    same_edition=(raw.get('target_date_jst')==target and
                  raw.get('collection_utc')==outlook['collected_at_utc'] and
                  calculated.get('target_date_jst')==target and
                  calculated.get('collection_utc')==outlook['collected_at_utc'] and
                  not raw.get('synthetic') and not raw.get('test_fixture'))
    grades=calculated.get('chart_confidence',{}) if same_edition else {}
    rows=[]
    for station,city in (('東京（JMA）','Tokyo Minato Ward'),('香港（HKO）','Hong Kong')):
        row=(raw.get('cities') or {}).get(city,{}) if same_edition else {}
        # Same checked series used by the model chart, not a live later edition.
        try:
            get_hourly(raw,city)
            model_ready=same_edition and bool(row)
        except (ValueError,TypeError,KeyError):
            model_ready=False
        for i,day in enumerate(outlook['dates']):
            actual=official[station].get(day,{})
            emoji=actual.get('emoji')
            source=actual.get('source') if emoji in EMOJI_ASSETS else None
            if not source and model_ready:
                emoji=daily_icon(row,dt.date.fromisoformat(day),SITES[city][1])
                if emoji in EMOJI_ASSETS: source='IFS'
            grade_rec=grades.get(city,{}).get(day,{})
            grade=grade_rec.get('grade') if grade_rec.get('basis')=='ensemble_spread' else None
            if grade not in ('高','中','低'): grade=None
            rows.append({'station':station,'date':day,'day_index':i,
                         'emoji':emoji if source else None,
                         'asset':EMOJI_ASSETS.get(emoji) if source else None,
                         'weather_source':source,'official_weather':actual,
                         'confidence_grade':grade,
                         'confidence_source':'IFS ensemble daily high spread (reference only)' if grade else None,
                         'confidence_evidence':grade_rec if grade else None,
                         'jma_reliability':actual.get('reliability') if station=='東京（JMA）' else None})
    outlook['chart_annotations']=rows
    return rows

def normalize(sources, target, collection):
    collected=timestamp(collection)
    out={'schema':'east_asia_official_temperature_outlook_v1','target_date_jst':target,
         'collected_at_utc':collection,'dates':day_list(target),
         'hko':{'source_page':HKO_PAGE,'source_terms':HKO_TERMS,
            'station':'香港天文台','daily':parse_hko_daily(sources.get('hko/forecast',{}),target,collected),
            'weather':official_weather(sources.get('hko/forecast',{}),target,collected,'hko'),
            'extended_graphics':{}},
         'jma':{},'limitations':[]}
    for k in ('max','min'):
        s=sources.get('hko/extended_'+k,{})
        out['hko']['extended_graphics'][k]={'ok':bool(s.get('ok')),
            'freshness':s.get('freshness'), 'fetched_at_utc':s.get('fetched_at_utc'),
            'evidence':s.get('response'),'error':s.get('error')}
    out['hko']['extended_ready']=all(x['ok'] and (x['freshness'] or {}).get('status')=='current'
                                   for x in out['hko']['extended_graphics'].values())
    out['limitations'].append('HKO 14-day temperature probabilities are source graphics, not daily point extrema. Native date axis and colour legend retained; no numerical values inferred from pixels.')
    for key,(label,amedas,station,prefecture) in STATIONS.items():
        src=sources.get('jma/'+('tokyo' if key=='tokyo' else 'kagawa')+'_forecast',{})
        daily=parse_jma_daily(src,target,collected,amedas)
        guidance,init=parse_jma_guidance(sources.get('jma/'+key+'_twoweek_guidance',{}),target,collected,station)
        issued_daily, issued_tail, updated = parse_jma_issued(
            sources.get('jma/'+key+'_twoweek_issued',{}), target, collected, station)
        # Latest weekly issuance wins; the two-week page can fill missing
        # first-week slots but its later page update is not a forecast issue.
        combined={(r['date'],r['kind']):r for r in issued_daily}
        combined.update({(r['date'],r['kind']):r for r in daily})
        daily=[r for _,r in sorted(combined.items())]
        last_day=max((r['date'] for r in daily),default=out['dates'][6])
        # Prefer the issued second-week product, never splice the model
        # guidance into a genuine issued series or substitute its spread.
        tail=[r for r in issued_tail if r['date']>last_day]
        if not tail:
            tail=[r for r in guidance if r['date']>last_day]
        out['jma'][key]={'station':label,'station_code':station,'daily':daily,
                        'guidance_5day':guidance,'issued_5day':issued_tail,'plot_5day':tail,
                        'guidance_initial_date':init,'source_page':JMA_PAGE,
                        'weather':official_weather(src,target,collected,'jma') if key=='tokyo' else {},
                        'issued_source':JMA_ISSUED.format(station=station),
                        'product_updated_at_utc':updated,
                        'guidance_page':JMA_GUIDANCE_PAGE,
                        'guidance_ready':bool(guidance),
                        'official_week2_ready':any(r['method']=='official_5day' for r in tail),
                        'note':'気象庁発表予報を優先。未取得時のみ別表示の数値ガイダンス（5日平均）。東京は港区の格子点ではなく東京の代表観測地点。'}
    out['limitations'].append('JMA website issued forecasts take precedence. CSV guidance is a distinct fallback; second-week values are five-day means of daily extrema, not individual daily forecasts.')
    return out

def build_plot_data(outlook):
    result=[]
    dates=outlook['dates']
    for station,records in [('香港（HKO）',outlook['hko']['daily']),
            ('東京（JMA）',outlook['jma']['tokyo']['daily']+outlook['jma']['tokyo']['plot_5day'])]:
        for method in ('daily','official_5day','guidance_5day'):
            for kind in ('high','low'):
                last=-100; segment=0
                rows=sorted((r for r in records if r['kind']==kind and r['method']==method and r['date'] in dates),key=lambda r:r['date'])
                for r in rows:
                    x=dates.index(r['date'])
                    if x!=last+1:segment+=1
                    last=x
                    # Calendar-day minimum belongs to the labelled date, but is
                    # drawn half a slot before it, as a visual convention.
                    # The same offset is schematic for a 5-day mean.
                    plot_x = x if kind == 'high' else x - 0.5
                    result.append(dict(r,station=station,x=x,plot_x=plot_x,
                                       group=f'{station}:{method}:{kind}:{segment}'))
    return result

def render(outlook, output):
    output=Path(output)
    data=build_plot_data(outlook)
    if not data:
        raise ValueError('no valid official temperature points')
    # Independent optional product: no effect on the two existing model charts.
    with tempfile.TemporaryDirectory(prefix='official-outlook-') as tmp:
        path=Path(tmp)/'data.json'
        annotations=outlook.get('chart_annotations')
        if annotations is None:
            annotations=attach_chart_annotations(outlook,{}, {})
        path.write_text(json.dumps({'dates':outlook['dates'],'points':data,'outlook':outlook,'annotations':annotations},ensure_ascii=False,allow_nan=False),encoding='utf-8')
        proc=subprocess.run([os.environ.get('WEATHER_RSCRIPT','Rscript'),str(Path(__file__).with_name('render_official_outlook.R')),str(path),str(output)],capture_output=True,text=True,timeout=120)
        if proc.returncode:
            raise RuntimeError('official outlook R renderer: '+(proc.stderr or proc.stdout)[-1000:])
    from PIL import Image
    with Image.open(output) as im:
        im.verify()
    if not output.with_suffix('.svg').is_file():
        raise ValueError('missing official chart SVG')
    return {'points':len(data),'stations':sorted(set(r['station'] for r in data)),
            'hko_daily_points':len(outlook['hko']['daily']),
            'annotation_counts':{'official_weather':sum(r['weather_source'] in ('HKO','JMA') for r in annotations),
                                 'ifs_weather_reference':sum(r['weather_source']=='IFS' for r in annotations),
                                 'ifs_confidence_reference':sum(r['confidence_grade'] is not None for r in annotations),
                                 'jma_precipitation_reliability':sum(r['jma_reliability'] is not None for r in annotations)},
            'hko_extended_ready':outlook['hko']['extended_ready'],
            'jma_guidance_ready':{k:r['guidance_ready'] for k,r in outlook['jma'].items()},
            'jma_official_week2_ready':{k:r['official_week2_ready'] for k,r in outlook['jma'].items()}}
