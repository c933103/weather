# Rain warning cancellation at edition time — Dec 11 06:00 UTC follow-through

This extends the [original timing replay](20261211-edition-clock.md) on exact main `b117c4b3bcad37c5da206cbe22543f8e9678b029`; the same candidate patch was applied, with no new production-code change. All inputs are synthetic examples, not the contents of a real forecast.

Through `compute_bundle` and the Japanese warning text, main incorrectly printed one Taipei river warning in each of three cancelled cases: cancellation captured during collection, same with reversed Atom order, and a late-produced edition whose capture includes the cancellation. The candidate omitted all three (6/6 cases passed vs 3/6 on main). The warning is retained, with explicit validity time and incomplete-coverage language, if the capture did not include the later cancellation; the system cannot infer the unseen update. A distinct district and a late capture outside the original acquisition guard both remained unavailable rather than an all-clear.

Same-host full-suite comparison: 284 tests per arm, identical diagnostic names and totals (5 failures, 22 errors and 1 skip on each, including local Rscript/ecCodes dependency failures); only total duration differed in the comparison summaries. This is not a green gate. Preserve this regression in the normal test suite and re-run in the repo's supported environment before any delivery. No collector, generated edition, public site, or issue state changed.

Re-run with `WEATHER_ROOT` set to an exact main checkout or to a separate checkout with the previous patch applied:

```python
from datetime import timedelta
import json,os,sys
from pathlib import Path
root=Path(os.environ['WEATHER_ROOT'])
sys.path[:0]=[str(root/'scripts'),str(root/'tests')]
from test_ncdr_river_relay import TestRelay
from test_ncdr_wra_qualification import T,TestHighWater
from compute import compute_bundle
from qualify_ncdr_wra import clock
from ncdr_river_relay import SOURCE_KEY
from render_tables import _tokki_floor
t=TestRelay();t.setUp()
original=(t.raw,t.url)
cancel=TestHighWater().river(12,mode='Cancel',prior=t.alert['key'])
other=TestHighWater().river(11,code='6500600')
cases=[
 ('captured cancellation during collection','11:50','12:03','12:10',[original,cancel],0),
 ('same capture in reverse Atom order','11:50','12:03','12:10',[cancel,original],0),
 ('late capture includes cancellation','11:40','12:03','11:55',[original,cancel],0),
 ('cancellation not in captured feed','11:50','11:59','12:10',[original],1),
 ('capture contains a different district only','11:50','12:03','12:10',[other],0),
 ('late capture outside acquisition guard','09:45','12:03','12:10',[original],0),
]
dt=lambda hm:clock(T+hm+':00+08:00')
for name,start,capture,report,pairs,count in cases:
 t.now=dt(capture)
 end=dt(report)+timedelta(days=1)
 raw={'cities':{},'quality':{},'target_date_jst':dt(report).date().isoformat(),
      'window_start_utc':dt(report).isoformat(),'window_end_utc':end.isoformat(),
      'collection_utc':dt(start).isoformat(),'sources':{SOURCE_KEY:t.snapshot(*pairs)}}
 taipei=compute_bundle(raw)['official_hazards']['cities']['taipei']
 river=taipei['river_level'];rendered=_tokki_floor({},{},taipei)
 assert bool(river['warnings'])==('河川水位三級警戒' in rendered)
 assert '警報なし' not in rendered
 print(json.dumps(dict(case=name,actual=len(river['warnings']),expected=count,status=river['status'],printed=rendered,source_validity=[w.get('valid_at_utc') for w in river['warnings']]),ensure_ascii=False))
```
