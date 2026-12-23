import collections, datetime as dt, json, sys
from pathlib import Path
import xml.etree.ElementTree as E
import collect

base = Path(sys.argv[1])
src = base.read_text()
root = E.fromstring(src)
dates = root.findall('.//{*}Daily')
def stamp(v): return dt.datetime.fromisoformat(v)
lower, upper = [stamp(root.findtext('.//{*}Temporal/{*}'+name)) for name in ('StartTime','EndTime')]
sent = root.find('{*}Sent')
assert sent is not None and sent.text
issued = stamp(sent.text)
day = dt.timedelta(days=1)
items = []
for date in dates:
    for node in date.findall('{*}Time'):
        time = stamp(node.findtext('{*}DateTime'))
        if lower <= time < upper:
            items.append((time,date,node))
stats = collections.Counter()
html = []
old_day = None
for time, _, node in items:
    vals = [node.findtext('{*}Tide'),time.strftime('%H:%M')] + [node.findtext('{*}TideHeights/{*}'+x) for x in ('AboveTWVD','AboveLocalMSL','AboveChartDatum')]
    if old_day != time.date():
        old_day = time.date()
        vals.insert(0,time.strftime('%m/%d'))
    html.append('<tr>'+''.join(f'<td>{v}</td>' for v in vals)+'</tr>')
html = {'ok': True, 'response':'<table>'+''.join(html)+'</table>'}

def structural_source(start):
    # Isolate coverage and boundary-witness checks from issuance freshness.
    # Production still receives and validates the untouched provider timestamp.
    sent.text = (start-dt.timedelta(hours=1)).isoformat()
    return E.tostring(root,encoding='unicode')

for i in range(31):
    s=lower+dt.timedelta(hours=5)+i*day
    t=s+day
    fresh_src=structural_source(s)
    if t > upper:
        assert collect.cwa_tide_datastore({'ok':True,'response':fresh_src},s,t) is None
        stats['outside_validity']+=1
        continue
    original=collect.cwa_tide_datastore({'ok':True,'response':src},s,t)
    issuance_qualified=s-dt.timedelta(hours=36) <= issued < s
    assert (original is not None) == issuance_qualified
    stats['original_issuance_qualified' if issuance_qualified else 'original_issuance_rejected']+=1
    want=[x for x in items if s<=x[0]<t]
    xml=collect.cwa_tide_datastore({'ok':True,'response':fresh_src},s,t)
    h=collect.cwa_tides(html,s,t)
    assert xml is not None and xml==h['events'] and h['ready']
    if issuance_qualified:
        assert original == xml
    assert [stamp(x['time']) for x in xml]==[x[0] for x in want]
    stats[f'complete_{len(xml)}_extrema']+=1
    for size in (1,2):
        for offset in range(len(items)-size+1):
            dropped=items[offset:offset+size]
            if not any(s <= time < t for time,_,_ in dropped): continue
            for _,date,node in dropped: date.remove(node)
            try:
                mutated=collect.cwa_tide_datastore({'ok':True,'response':E.tostring(root,encoding='unicode')},s,t)
                assert mutated is None,(s,size,offset,mutated)
                stats[f'rejected_missing_{size}']+=1
            finally:
                for _,date,node in dropped: date.append(node)
print(json.dumps(stats,sort_keys=True))
