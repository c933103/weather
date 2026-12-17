# Tamsui #70: exact draft replay of missing terminal tide events

Evidence only. No draft, release, production, scheduler or authentication change. Source: `scripts/collect.py` at `ff3081de62254669867174e67e2ad9736eee865f` (Git blob `f6e6f4d71d998c1a0f6e909abd931e838fc373c0`). Official CWA archived F-A0021-001 district 65000100, issued 2026-12-17 00:07:02 Taipei, extracted `district-65000100.xml` in the [01:30 archive](../20261217-0130/README.md), SHA-256 `b8d5cfe710c062b9ffeb97e42958f5c7b04eb74e686daafa90019200b74c2f19`. The fixture HTML is generated from those same official rows using the source table's column layout; this is not an independent live HTML fetch or authenticated REST envelope. Exact draft functions under test: TableRows, cwa_tides, cwa_tide_datastore and tamsui_extrema.

At the Jan 1, 2027 05:00 Taipei 24-hour window, the intact district sequence gives +103/−107 cm local MSL. Removing the Jan 2 00:15 low gives a plausible but wrong −71 cm. Removing it and the preceding high also changes the reported high to +92 cm. Both exact draft parsers accepted each damaged feed. The candidate gate tested here requires the nearest readings on either side of the 24-hour window, alternation across them and an exploratory 12-hour maximum gap. It rejects the damaged inputs, preserves both genuine Dec 18 three- and Jan 1 four-event windows, falls through to valid XML if HTML is damaged and reports not ready when neither qualifies. Bookends are not returned as forecast events. Candidate acceptance depends on independent issuance and real source/envelope checks; do not promote 12 hours to a universal rule. Separate source-status and cutoff checks remain necessary.

## Reproduce
From the exact PR head checkout, extract a source slice into a temporary directory:
```python
from pathlib import Path
import re
s=Path("scripts/collect.py").read_text()
a=re.search(r"class TableRows[\s\S]*?(?=\ndef |^class )", s, re.M)[0]
b=re.search(r"def cwa_tides[\s\S]*?(?=\ndef all_city_hourly_tides_ready)", s)[0]
Path("/tmp/exact-tide-slice.py").write_text((a+"\n"+b).rstrip()+"\n")
```
Verify slice SHA-256 `730a4403976d271ab1f8279db34cc3f97807367b92da0eb810e11e5b792ffc04`. Save the following block as `replay.py`, then run `python replay.py /tmp/exact-tide-slice.py district-65000100.xml`. A fourth argument optionally saves the trial function set.

```python
import datetime as dt, json, re, sys, xml.etree.ElementTree as ET
from html import escape
from html.parser import HTMLParser
from pathlib import Path
from zoneinfo import ZoneInfo

n = '{urn:cwa:gov:tw:cwacommon:0.1}'
UTC = dt.timezone.utc
TZ = ZoneInfo('Asia/Taipei')
source = Path(sys.argv[1]).read_text()
raw = Path(sys.argv[2]).read_bytes()
env = dict(dt=dt, re=re, ET=ET, ZoneInfo=ZoneInfo, UTC=UTC, HTMLParser=HTMLParser)
exec(source, env)
patched = source
def replace(old, new, expected=1):
    global patched
    assert patched.count(old) == expected, old
    patched = patched.replace(old, new)

# This is a trial, not a deployment proposal. The 12 h limit is exploratory.
guard = '''
def continuity(events, start, end):
    grouped = {}
    for event in events:
        when = dt.datetime.fromisoformat(event['time'])
        if when in grouped:
            return False
        grouped[when] = event
    keys = sorted(grouped)
    prior = [k for k in keys if k < start]
    next_ = [k for k in keys if k >= end]
    if not prior or not next_:
        return False
    chain = [prior[-1], *[k for k in keys if start <= k < end], next_[0]]
    return all(grouped[k]['kind'] in ('high','low') for k in chain) and all(
        b-a <= dt.timedelta(hours=12) and grouped[a]['kind'] != grouped[b]['kind']
        for a,b in zip(chain,chain[1:]))
'''
patched = guard + '\n' + patched
old = next(block for block in re.findall(r"            if start <= t < end:\n(?: {16}[^\n]*\n)+", patched)
           if "events.append" in block)
replace(old, "\n".join(line[4:] for line in old.splitlines()[1:])+"\n")
replace("    events.sort(key=lambda v: v['time'])","    qualified = continuity(events, start, end)\n    events = [row for row in events if qualified and start <= dt.datetime.fromisoformat(row['time']) < end]\n    events.sort(key=lambda v: v['time'])")
replace("'ready': len(events)", "'ready': qualified and len(events)")
replace("            eligible.extend(x for x in resource.findall(path('Data', 'TideForecasts', 'Location'))\n                            if x.findtext(ns + 'LocationId') == CWA_TAMSUI_LOCATION_ID)", "            eligible.extend((x, stamp(temporal.findtext(ns+'StartTime')), stamp(temporal.findtext(ns+'EndTime'))) for x in resource.findall(path('Data', 'TideForecasts', 'Location')) if x.findtext(ns+'LocationId') == CWA_TAMSUI_LOCATION_ID)")
replace("        for row in eligible[0].findall", "        location, valid_start, valid_end = eligible[0]\n        for row in location.findall")
replace("            if date not in days:\n                continue\n", "            if date < (start.astimezone(taipei)-dt.timedelta(days=1)).date() or date > (end.astimezone(taipei)+dt.timedelta(days=1)).date():\n                continue\n")
replace("            seen_days.add(date)", "            if date in days:\n                seen_days.add(date)")
replace("            if date in seen_days or not times:", "            if (date in days and date in seen_days) or not times:")
replace("                if not start <= when < end:", "                if not valid_start <= when < valid_end:")
replace("                if when in by_time and by_time[when] != item:", "                if when in by_time:")
replace("        ordered = [by_time[k] for k in sorted(by_time)]", "        if not continuity(by_time.values(), start, end):\n            return None\n        ordered = [by_time[k] for k in sorted(by_time) if start <= k < end]")
fixed = dict(env)
exec(patched, fixed)

def local(s): return dt.datetime.fromisoformat(s).replace(tzinfo=TZ)
jan = local('2027-01-01T05:00')
dec = local('2026-12-18T05:00')
def fixtures(remove):
    root = ET.fromstring(raw)
    rows = []
    for row in root.findall('.//' + n + 'Daily'):
        day = row.findtext(n + 'Date')
        first = True
        for event in row.findall(n + 'Time'):
            stamp = dt.datetime.fromisoformat(event.findtext(n + 'DateTime')).astimezone(TZ)
            if stamp in remove:
                row.remove(event)
                continue
            # CWA's published table columns, projected from official XML; not a second independent live fetch.
            values = ([day[5:].replace('-','/')] if first else []) + [event.findtext(n+'Tide'), stamp.strftime('%H:%M')] + [
                event.findtext(n+'TideHeights/'+n+x) for x in ('AboveTWVD','AboveLocalMSL','AboveChartDatum')]
            if values[-3:] == [None,None,None]:
                    raise AssertionError(day)
            rows.append('<tr>' + ''.join('<td>'+escape(str(v))+'</td>' for v in values) + '</tr>')
            first = False
    return {'ok':True,'response':'<table>'+''.join(rows)+'</table>'}, {'ok':True,'response':ET.tostring(root,encoding='unicode')}

H='cwa/tamsui_tides'
X='cwa/tide_api'
cases=[
 ('jan_intact_html',jan,{H:set()},(103,-107),(103,-107),H),
 ('jan_intact_xml',jan,{X:set()},(103,-107),(103,-107),X),
 ('jan_one_html',jan,{H:{local('2027-01-02T00:15')}},(103,-71),None,None),
 ('jan_one_xml',jan,{X:{local('2027-01-02T00:15')}},(103,-71),None,None),
 ('jan_two_html',jan,{H:{local('2027-01-01T17:38'),local('2027-01-02T00:15')}},(92,-71),None,None),
 ('jan_two_xml',jan,{X:{local('2027-01-01T17:38'),local('2027-01-02T00:15')}},(92,-71),None,None),
 ('jan_primary_bad_backup_intact',jan,{H:{local('2027-01-02T00:15')},X:set()},(103,-71),(103,-107),X),
 ('jan_both_bad',jan,{H:{local('2027-01-02T00:15')},X:{local('2027-01-02T00:15')}},(103,-71),None,None),
 ('dec_three_html',dec,{H:set()},'three','three',H),
 ('dec_three_xml',dec,{X:set()},'three','three',X),
]
def check(result, expected):
    if expected is None:
        assert not result['ready'], result
        return None
    assert result['ready'], result
    ev = result['events']
    ans = (max(e['height_local_msl'] for e in ev if e['kind']=='high'),min(e['height_local_msl'] for e in ev if e['kind']=='low'))
    if expected=='three': assert len(ev)==3, result
    else: assert ans==expected, result
    return dict(rows=len(ev),maxmin=ans,source=result['event_source'])
out={}
for name,start,config,old,new,source_name in cases:
    inputs={k:fixtures(v)[k==X] for k,v in config.items()}
    stop=start+dt.timedelta(days=1)
    r=env['tamsui_extrema'](inputs,start,stop)
    p=fixed['tamsui_extrema'](inputs,start,stop)
    assert p['event_source']==source_name,p
    out[name]=dict(draft=check(r,old),trial=check(p,new))
print(json.dumps(out,ensure_ascii=False,indent=2))
if len(sys.argv)>3: Path(sys.argv[3]).write_text(patched)
```

## Observed result
```json
{
  "jan_intact_html": {
    "draft": {
      "rows": 4,
      "maxmin": [
        103,
        -107
      ],
      "source": "cwa/tamsui_tides"
    },
    "trial": {
      "rows": 4,
      "maxmin": [
        103,
        -107
      ],
      "source": "cwa/tamsui_tides"
    }
  },
  "jan_intact_xml": {
    "draft": {
      "rows": 4,
      "maxmin": [
        103,
        -107
      ],
      "source": "cwa/tide_api"
    },
    "trial": {
      "rows": 4,
      "maxmin": [
        103,
        -107
      ],
      "source": "cwa/tide_api"
    }
  },
  "jan_one_html": {
    "draft": {
      "rows": 3,
      "maxmin": [
        103,
        -71
      ],
      "source": "cwa/tamsui_tides"
    },
    "trial": null
  },
  "jan_one_xml": {
    "draft": {
      "rows": 3,
      "maxmin": [
        103,
        -71
      ],
      "source": "cwa/tide_api"
    },
    "trial": null
  },
  "jan_two_html": {
    "draft": {
      "rows": 2,
      "maxmin": [
        92,
        -71
      ],
      "source": "cwa/tamsui_tides"
    },
    "trial": null
  },
  "jan_two_xml": {
    "draft": {
      "rows": 2,
      "maxmin": [
        92,
        -71
      ],
      "source": "cwa/tide_api"
    },
    "trial": null
  },
  "jan_primary_bad_backup_intact": {
    "draft": {
      "rows": 3,
      "maxmin": [
        103,
        -71
      ],
      "source": "cwa/tamsui_tides"
    },
    "trial": {
      "rows": 4,
      "maxmin": [
        103,
        -107
      ],
      "source": "cwa/tide_api"
    }
  },
  "jan_both_bad": {
    "draft": {
      "rows": 3,
      "maxmin": [
        103,
        -71
      ],
      "source": "cwa/tamsui_tides"
    },
    "trial": null
  },
  "dec_three_html": {
    "draft": {
      "rows": 3,
      "maxmin": [
        107,
        -94
      ],
      "source": "cwa/tamsui_tides"
    },
    "trial": {
      "rows": 3,
      "maxmin": [
        107,
        -94
      ],
      "source": "cwa/tamsui_tides"
    }
  },
  "dec_three_xml": {
    "draft": {
      "rows": 3,
      "maxmin": [
        107,
        -94
      ],
      "source": "cwa/tide_api"
    },
    "trial": {
      "rows": 3,
      "maxmin": [
        107,
        -94
      ],
      "source": "cwa/tide_api"
    }
  }
}
```

## All scheduled windows in the same archived issue

Extended the exact-path test across the 30 complete 05:00 Taipei starts within this issuance. Both paths retained all 30 clean windows (four legitimate three-event windows, 26 four-event windows per path). Per path the trial rejected 116 one-event deletion scenarios and 146 adjacent-pair deletion scenarios, including overlapping windows using the same issuance. The exact draft accepted **112/116 singles and 138/146 pairs** in HTML and **60/116 singles and 138/146 pairs** in XML. Acceptance here means readiness after a deliberately incomplete forecast, not necessarily incorrect maxima/minima in every case. The larger trial confirms parser behavior in this archive, not independent weather samples. Append the block below to the reproducer to rerun the extended cases.

```python
stats = {}
def add(k): stats[k] = stats.get(k, 0) + 1
xmlroot=ET.fromstring(raw)
times=[dt.datetime.fromisoformat(t.text).astimezone(TZ) for t in xmlroot.findall('.//'+n+'Time/'+n+'DateTime')]
for i in range(30):
    start=local('2026-12-17T05:00')+dt.timedelta(days=i)
    stop=start+dt.timedelta(days=1)
    clean=[when for when in times if start<=when<stop]
    html,xml=fixtures(set())
    for label, src in [(H,html),(X,xml)]:
        baseline=env['tamsui_extrema']({label:src},start,stop)
        candidate=fixed['tamsui_extrema']({label:src},start,stop)
        assert baseline['events']==candidate['events'] and candidate['ready'], (start,label)
        add('clean_3' if len(clean)==3 else 'clean_4')
    for j, stamp in enumerate(times):
        for k in (1,2):
            segment=times[j:j+k]
            if len(segment)!=k or not any(start<=t<stop for t in segment):continue
            html,xml=fixtures(set(segment))
            for label,src in [(H,html),(X,xml)]:
                baseline=env['tamsui_extrema']({label:src},start,stop)
                trial=fixed['tamsui_extrema']({label:src},start,stop)
                assert not trial['ready'],(start,label,segment)
                add('reject_'+str(k))
                if baseline['ready']: add(('html' if label==H else 'xml')+'_old_accept_'+str(k))
print(json.dumps(stats,sort_keys=True))
```

```json
{"clean_3": 8, "clean_4": 52, "html_old_accept_1": 112, "html_old_accept_2": 138, "reject_1": 232, "reject_2": 292, "xml_old_accept_1": 60, "xml_old_accept_2": 138}
```
