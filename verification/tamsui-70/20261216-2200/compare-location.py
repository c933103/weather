"""Read-only cross-check of the official CWA F-A0021-001 Dec 17 issue."""
from collections import Counter
from hashlib import sha256
from pathlib import Path
import sys
import xml.etree.ElementTree as ET
p = Path(sys.argv[1])
assert sha256(p.read_bytes()).hexdigest() == 'a4ac7ef4e2dead27bf745aba4c5c246d055d602b14054e2a4d3ff6737ed6dcdc'
root=ET.parse(p).getroot()
q=lambda x: '{urn:cwa:gov:tw:cwacommon:0.1}'+x
series={}
for key in ('65000100','I02900'):
 location, = [x for x in root.iter(q('Location')) if x.findtext(q('LocationId'))==key]
 days=location.find(q('TimePeriods')).findall(q('Daily'))
 events=[(t.findtext(q('DateTime')), t.findtext(q('Tide')), *(t.find(q('TideHeights')).findtext(q(k)) for k in ('AboveTWVD','AboveLocalMSL','AboveChartDatum'))) for d in days for t in d.findall(q('Time'))]
 assert len(days)==32 and len(events)==124
 assert len(set(t[0] for t in events))==124
 counts=Counter(len(d.findall(q('Time'))) for d in days)
 assert counts=={4:28,3:4}
 print(key,location.findtext(q('LocationName')),location.findtext(q('Latitude')),location.findtext(q('Longitude')), len(events), counts)
 print('three-event dates:',[d.findtext(q('Date')) for d in days if len(d.findall(q('Time')))==3])
 series[key]=events
assert series['65000100']==series['I02900']
print('124/124 tuples equal across the distinct forecast IDs for this issuance only.')
