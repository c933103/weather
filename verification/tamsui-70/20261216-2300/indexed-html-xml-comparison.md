# Tamsui HTML view vs official file, Dec 16 23:00 UTC slot

The [indexed CWA Tamsui timetable](https://www.cwa.gov.tw/V8/C/M/Fishery/tide_30day_MOD/T500010.html) returned 31 local dates December 17, 2026 through January 16, 2027. All 120 events exactly match the district 65000100 in the Dec 17 [official structured XML](https://data.gov.tw/dataset/7038): local time, high/low, TWVD, local MSL and chart datum in cm. XML additionally contains four January 17 events beyond the indexed page; neither a whole-product equality nor coverage outside the stated issuance window is claimed. December 19 and 26 and January 1 and 10 genuinely contain three events each. The indexed page verified source equivalence, not live HTTP availability or markup: direct terminal GET and cloud browser both got an HTTP 404, and the candidate HTML parser has not been tested against those raw bytes. No credentials stored, no collector run, publication, or PR change.

Use these factual tuples as indexed-table.json and the unmodified XML described in the earlier checkpoint; run `python compare.py FULL-FILE.xml`. Source view extracted at 23:02 UTC. No page prose or markup retained.

```json
{"12/17":[["滿潮","03:47",77,85,269],["乾潮","09:56",-101,-92,91],["滿潮","16:25",102,109,293],["乾潮","22:48",-89,-81,102]],"12/18":[["滿潮","04:52",77,85,269],["乾潮","10:57",-90,-81,102],["滿潮","17:20",99,107,291],["乾潮","23:46",-103,-94,89]],"12/19":[["滿潮","06:03",85,93,277],["乾潮","12:05",-82,-74,109],["滿潮","18:18",99,107,291]],"12/20":[["乾潮","00:44",-120,-112,71],["滿潮","07:12",99,107,291],["乾潮","13:13",-79,-70,112],["滿潮","19:15",101,109,293]],"12/21":[["乾潮","01:41",-141,-132,51],["滿潮","08:16",117,124,308],["乾潮","14:18",-79,-71,112],["滿潮","20:11",105,113,297]],"12/22":[["乾潮","02:36",-162,-153,30],["滿潮","09:15",134,142,325],["乾潮","15:19",-81,-72,111],["滿潮","21:04",110,118,301]],"12/23":[["乾潮","03:29",-179,-170,12],["滿潮","10:10",147,155,338],["乾潮","16:15",-83,-74,109],["滿潮","21:54",115,123,307]],"12/24":[["乾潮","04:20",-192,-183,0],["滿潮","11:00",154,162,346],["乾潮","17:06",-84,-75,107],["滿潮","22:43",120,128,312]],"12/25":[["乾潮","05:09",-197,-188,-5],["滿潮","11:48",155,163,347],["乾潮","17:54",-86,-77,105],["滿潮","23:31",123,131,315]],"12/26":[["乾潮","05:58",-195,-187,-3],["滿潮","12:33",152,159,343],["乾潮","18:40",-89,-80,102]],"12/27":[["滿潮","00:20",123,131,314],["乾潮","06:46",-186,-178,5],["滿潮","13:18",145,153,336],["乾潮","19:26",-93,-85,98]],"12/28":[["滿潮","01:09",118,126,310],["乾潮","07:34",-171,-162,21],["滿潮","14:03",136,143,327],["乾潮","20:14",-98,-89,94]],"12/29":[["滿潮","02:02",109,117,301],["乾潮","08:24",-149,-141,42],["滿潮","14:50",125,133,316],["乾潮","21:06",-102,-94,89]],"12/30":[["滿潮","03:00",97,105,289],["乾潮","09:18",-125,-116,67],["滿潮","15:40",112,120,304],["乾潮","22:03",-106,-97,86]],"12/31":[["滿潮","04:07",85,93,277],["乾潮","10:19",-99,-91,92],["滿潮","16:35",99,107,291],["乾潮","23:05",-109,-100,83]],"01/01":[["滿潮","05:25",84,92,276],["乾潮","11:35",-79,-71,112],["滿潮","17:38",95,103,287]],"01/02":[["乾潮","00:15",-115,-107,76],["滿潮","06:43",83,91,275],["乾潮","12:50",-66,-57,126],["滿潮","18:42",85,93,276]],"01/03":[["乾潮","01:19",-121,-113,70],["滿潮","07:57",89,97,281],["乾潮","14:02",-61,-52,131],["滿潮","19:43",79,87,271]],"01/04":[["乾潮","02:18",-129,-120,63],["滿潮","08:59",98,106,290],["乾潮","15:03",-62,-53,130],["滿潮","20:38",79,87,270]],"01/05":[["乾潮","03:09",-137,-128,55],["滿潮","09:50",107,115,298],["乾潮","15:54",-66,-57,126],["滿潮","21:26",81,89,273]],"01/06":[["乾潮","03:52",-145,-136,47],["滿潮","10:31",114,122,305],["乾潮","16:36",-71,-62,121],["滿潮","22:06",86,94,278]],"01/07":[["乾潮","04:30",-151,-143,40],["滿潮","11:06",118,126,310],["乾潮","17:11",-75,-66,117],["滿潮","22:42",93,100,284]],"01/08":[["乾潮","05:04",-157,-148,35],["滿潮","11:37",122,130,314],["乾潮","17:42",-79,-71,112],["滿潮","23:15",99,107,291]],"01/09":[["乾潮","05:36",-160,-151,32],["滿潮","12:06",125,133,317],["乾潮","18:10",-84,-76,107],["滿潮","23:47",105,112,296]],"01/10":[["乾潮","06:06",-161,-152,31],["滿潮","12:35",127,135,319],["乾潮","18:39",-89,-81,102]],"01/11":[["滿潮","00:20",108,116,300],["乾潮","06:38",-158,-149,33],["滿潮","13:04",128,136,320],["乾潮","19:09",-95,-86,97]],"01/12":[["滿潮","00:55",109,117,301],["乾潮","07:10",-152,-143,40],["滿潮","13:35",127,135,319],["乾潮","19:42",-100,-91,92]],"01/13":[["滿潮","01:32",108,116,299],["乾潮","07:46",-142,-133,50],["滿潮","14:08",124,132,316],["乾潮","20:19",-105,-96,87]],"01/14":[["滿潮","02:15",103,111,294],["乾潮","08:25",-128,-119,64],["滿潮","14:46",118,126,310],["乾潮","21:02",-110,-101,82]],"01/15":[["滿潮","03:04",95,103,287],["乾潮","09:10",-110,-101,82],["滿潮","15:29",109,117,301],["乾潮","21:51",-113,-104,78]],"01/16":[["滿潮","04:03",87,95,279],["乾潮","10:05",-90,-81,102],["滿潮","16:20",98,105,289],["乾潮","22:48",-117,-109,74]]}
```

```python
from hashlib import sha256
import datetime as dt, json
from pathlib import Path
import sys
import xml.etree.ElementTree as ET
p=Path(sys.argv[1])
assert sha256(p.read_bytes()).hexdigest()=='a4ac7ef4e2dead27bf745aba4c5c246d055d602b14054e2a4d3ff6737ed6dcdc'
q=lambda k:'{urn:cwa:gov:tw:cwacommon:0.1}'+k
loc,=[n for n in ET.parse(p).getroot().iter(q('Location')) if n.findtext(q('LocationId'))=='65000100']
rows={}
for daily in loc.find(q('TimePeriods')).findall(q('Daily')):
 date=dt.date.fromisoformat(daily.findtext(q('Date'))).strftime('%m/%d')
 for e in daily.findall(q('Time')):
  ts=dt.datetime.fromisoformat(e.findtext(q('DateTime')))
  kind=e.findtext(q('Tide'))
  dh=e.find(q('TideHeights'))
  rows.setdefault(date,[]).append([kind,ts.strftime('%H:%M'),*(int(dh.findtext(q(x))) for x in ['AboveTWVD','AboveLocalMSL','AboveChartDatum'])])
html=json.load(open('indexed-table.json'))
d={k:(v,rows.get(k)) for k,v in html.items() if rows.get(k)!=v}
n=sum(map(len,html.values()));m=sum(map(len,rows.values()))
print(json.dumps({'date_blocks_html':len(html),'date_blocks_xml':len(rows),'events_html':n,'events_xml':m,'missing_dates_in_html':sorted(set(rows)-set(html)), 'mismatched_date_blocks':d},ensure_ascii=False))
assert not d and list(html)==list(rows)[:-1] and n==120 and m==124
```
