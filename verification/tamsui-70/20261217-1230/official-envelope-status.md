# Tamsui XML status gate on the genuine district issuance

The previous [synthetic envelope replay](https://github.com/c933103/weather/blob/c24e0e6e87aea28342376eb5c237c900d4ba48d6/verification/tamsui-70/20261216-1530/datastore-envelope-replay.py) motivated this follow-up. This time the data under test are the Dec 17 00:07:02 Taipei official CWA issuance, Tamsui district 65000100, restored from the [prior district archive](https://github.com/c933103/weather/tree/15d44eb3f9c7beae0e92e574f79d2e7497dc832e/verification/tamsui-70/20261217-0130). The genuine file had Actual/Issue/Public. Only individual envelope fields were varied. The CWA [field dictionary](https://opendata.cwa.gov.tw/opendatadoc/CWB_Data_Dictionary_V1.1.pdf#page=5) distinguishes Actual from Exercise/System/Test/Draft, and Issue/Update from Cancel.

On exact draft ff3081de62254669867174e67e2ad9736eee865f, all eight nonqualifying mutations produce three tides for the December 18 06:00 JST report window. A scratch Actual + Issue/Update guard rejects all eight, retains all three original extrema and datums on the authentic Issue, and retains them on a synthetic Update. This tests envelope classification, not whether the publisher emits updates for this product, the authenticated REST response, whether an earlier issued file is still valid following cancellation, or the separately documented window-completeness and transport gates. No collector or PR head change.

## Reproduce

Extract district-65000100.xml from the pinned archive. Use lines 916–1021 from the [exact collector](https://github.com/c933103/weather/blob/ff3081de62254669867174e67e2ad9736eee865f/scripts/collect.py#L916-L1021), with Git blob f6e6f4d71d998c1a0f6e909abd931e838fc373c0, as exact-collect-slice.py. Save the following as probe.py and run with Python 3:

```python
# python probe.py exact-collect-slice.py district-65000100.xml
import datetime as dt, sys, xml.etree.ElementTree as ET, re, json, hashlib
from pathlib import Path
from zoneinfo import ZoneInfo
src=Path(sys.argv[1]).read_text().split('def tamsui_extrema',1)[0]
raw=Path(sys.argv[2]).read_bytes()
n='{urn:cwa:gov:tw:cwacommon:0.1}'
orig=ET.fromstring(raw)
a=dt.datetime.fromisoformat('2026-12-18T06:00:00+09:00')
b=a+dt.timedelta(days=1)
def parser(code):
 env={'dt':dt,'UTC':dt.timezone.utc,'ZoneInfo':ZoneInfo,'ET':ET}
 exec(code,env)
 return env['cwa_tide_datastore']
line="        if (root.tag != ns + 'cwaopendata' or root.findtext(ns + 'Dataid') != 'F-A0021-001'"
assert src.count(line)==1
fixed=parser(src.replace(line,line+"\n                or root.findtext(ns + 'Status') != 'Actual'\n                or root.findtext(ns + 'MsgType') not in ('Issue', 'Update')"))
baseline=parser(src)
cases=[('actual_issue','Status','Actual',True),('actual_update','MsgType','Update',True),
       ('exercise','Status','Exercise',False),('system','Status','System',False),
       ('test','Status','Test',False),('draft','Status','Draft',False),
       ('cancel','MsgType','Cancel',False),('absent_status','Status',None,False),
       ('absent_msg_type','MsgType',None,False),('unknown_msg_type','MsgType','Unknown',False)]
result={}
for label,tag,value,expected in cases:
 root=ET.fromstring(raw)
 elem=root.find(n+tag); assert elem is not None
 if value is None: root.remove(elem)
 else: elem.text=value
 body=ET.tostring(root,encoding='unicode')
 r1=baseline(dict(ok=True,response=body),a,b)
 r2=fixed(dict(ok=True,response=body),a,b)
 assert len(r1)==3 and (r2 is not None)==expected
 if expected: assert r1==r2
 result[label]={'draft_events':len(r1),'guarded_events':len(r2 or [])}
print(json.dumps({'district_fixture_sha256':hashlib.sha256(raw).hexdigest(),'edition':a.isoformat(),'results':result},indent=2))
```

```json
{
  "district_fixture_sha256": "b8d5cfe710c062b9ffeb97e42958f5c7b04eb74e686daafa90019200b74c2f19",
  "edition": "2026-12-18T06:00:00+09:00",
  "results": {
    "actual_issue": {
      "draft_events": 3,
      "guarded_events": 3
    },
    "actual_update": {
      "draft_events": 3,
      "guarded_events": 3
    },
    "exercise": {
      "draft_events": 3,
      "guarded_events": 0
    },
    "system": {
      "draft_events": 3,
      "guarded_events": 0
    },
    "test": {
      "draft_events": 3,
      "guarded_events": 0
    },
    "draft": {
      "draft_events": 3,
      "guarded_events": 0
    },
    "cancel": {
      "draft_events": 3,
      "guarded_events": 0
    },
    "absent_status": {
      "draft_events": 3,
      "guarded_events": 0
    },
    "absent_msg_type": {
      "draft_events": 3,
      "guarded_events": 0
    },
    "unknown_msg_type": {
      "draft_events": 3,
      "guarded_events": 0
    }
  }
}
```
