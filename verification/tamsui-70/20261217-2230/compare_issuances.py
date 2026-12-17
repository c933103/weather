import json,xml.etree.ElementTree as ET
from pathlib import Path
x=ET.parse('district-65000100.xml')
right={}
for t in x.findall('.//{*}Time'):
    stamp=t.findtext('{*}DateTime')[:16]
    if '2026-12-18T00:00' <= stamp < '2027-01-18T00:00':
        assert stamp not in right
        right[stamp]=[t.findtext('{*}Tide'),*(int(t.findtext('{*}TideHeights/{*}'+k)) for k in ('AboveTWVD','AboveLocalMSL','AboveChartDatum'))]
left={row[0]:row[1:] for row in json.loads(Path('prior-rows.json').read_text())}
common=set(left)&set(right)
summary=dict(previous=len(left),current=len(right),common=len(common),match=sum(left[k]==right[k] for k in common),old_only=sorted(set(left)-set(right)),new_only=sorted(set(right)-set(left)))
print(json.dumps(summary,indent=2))
assert (len(left),len(right),len(common),summary['match'])==(120,120,116,116)
