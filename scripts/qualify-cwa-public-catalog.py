"""Temporary hosted qualification of the actual collector public tide path."""
import datetime as dt
import json
import os
from pathlib import Path
import collect
import sys

if (os.environ.get('GITHUB_REPOSITORY'), os.environ.get('GITHUB_REF'), os.environ.get('RUNNER_ENVIRONMENT'), os.environ.get('GITHUB_EVENT_NAME')) != ('c933103/weather','refs/heads/fix/cwa-tamsui-extrema-fallback-20261216','github-hosted','push'):
    raise SystemExit('wrong qualification scope')
now = dt.datetime.now(collect.UTC)
day = collect.collection_day(now,None,'workflow_dispatch')
start = dt.datetime.combine(day,dt.time(6),collect.JST).astimezone(collect.UTC)
end = start+dt.timedelta(days=1)
receipt={'head':os.getenv('GITHUB_SHA'),'start':start.isoformat(),'end':end.isoformat()}
code=2
try:
    # Forced missing HTML response: actual candidate selection and bounded worker.
    absent={'ok':False,'http_status':404}
    assert collect.next_tide_source('cwa/tamsui_tides',{'cwa/tamsui_tides':absent},False,start,end)==collect.CWA_TIDE_PUBLIC_SOURCE
    source=collect.request_cwa_public_tide(start,end)
    receipt['source']=source
    candidate=collect.tamsui_extrema({'cwa/tamsui_tides':absent,collect.CWA_TIDE_PUBLIC_SOURCE:source},start,end)
    receipt['candidate']=candidate
    live=collect.request('https://www.cwa.gov.tw/V8/C/M/Fishery/tide_30day_MOD/T500010.html',retries=0,timeout=12,record_completion=True)
    table=collect.cwa_tides(live,start,end)
    receipt['public_table_http']=live.get('http_status')
    receipt['public_table_events']=table.get('events')
    receipt['qualified']=bool(candidate['ready'] and table['ready'] and candidate['events']==table['events'] and candidate['event_source']==collect.CWA_TIDE_PUBLIC_SOURCE and dt.datetime.now(collect.UTC)<start)
    code=0 if receipt['qualified'] else 2
except Exception as exc:
    receipt['error_type']=type(exc).__name__
finally:
    out=Path('tide-diagnostic');out.mkdir(exist_ok=True)
    (out/'receipt.json').write_text(json.dumps(receipt,indent=2,ensure_ascii=False)+'\n')
sys.exit(code)
