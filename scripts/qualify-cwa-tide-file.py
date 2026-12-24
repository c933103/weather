#!/usr/bin/env python3
"""Read-only current ordinary pre-publication Tamsui tide witness.

Uses only the existing scoped CWA credential in the existing collector's
bounded File API function. Never print/store the credential, signed URL,
response body or unfiltered error. No publication or other provider calls.
"""
import datetime as dt
import json
import os
from pathlib import Path
import sys

import collect

EXPECTED_REPO='c933103/weather'
EXPECTED_REF='refs/heads/fix/cwa-tamsui-extrema-fallback-20261216'
PUBLIC_URL='https://www.cwa.gov.tw/V8/C/M/Fishery/tide_30day_MOD/T500010.html'
SAFE_CODES={'CWA_TIDE_EDITION_CLOSED','CWA_TIDE_UNQUALIFIED','CWA_TIDE_HTTP','CWA_TIDE_TRANSFER_OR_XML','CWA_TIDE_WALL_DEADLINE','CWA_TIDE_WORKER_FAILED'}
FIELDS=('time','kind','height_twvd','height_local_msl','height_chart_datum')

def safe_source(s):
    status=s.get('http_status')
    error=(s.get('error') or {}).get('code')
    return {'ok':s.get('ok') is True,
            'http_status':status if isinstance(status,int) else None,
            'error_code':error if error in SAFE_CODES else ('OTHER' if error else None)}

def events(rows):
    if not rows:return []
    result=[]
    for row in rows:
        timestamp=dt.datetime.fromisoformat(row['time'])
        if not timestamp.utcoffset()==dt.timedelta(0) or row['kind'] not in ('high','low'):raise ValueError('unexpected event identity')
        heights=[row[k] for k in FIELDS[2:]]
        if any(type(x)!=int for x in heights):raise ValueError('unexpected event value')
        result.append(dict(zip(FIELDS,[timestamp.isoformat(),row['kind'],*heights])))
    if len({r['time'] for r in result})!=len(result):raise ValueError('duplicate events')
    return sorted(result,key=lambda r:r['time'])

def compare(public,api,fallback):
    a=events(public.get('events')) if public.get('ready') else []
    b=events(api)
    c=events(fallback.get('events')) if fallback.get('ready') else []
    exact=bool(a and b and a==b)
    return {'public_events':a,'file_api_events':b,'fallback_events':c,
            'same_public_and_file_api':exact,'same_fallback_and_file_api':bool(b and b==c),
            'fallback_selected':fallback.get('event_source')=='cwa/tide_api',
            'qualified':bool(exact and b==c and fallback.get('event_source')=='cwa/tide_api')}

def selftest():
    a=dict(time='2026-12-24T22:00:00+00:00',kind='high',height_twvd=123,height_local_msl=100,height_chart_datum=200)
    b=dict(a,time='2026-12-25T04:00:00+00:00',kind='low',height_twvd=-50,height_local_msl=-70,height_chart_datum=30)
    p={'ready':True,'events':[a,b]}
    f={'ready':True,'event_source':'cwa/tide_api','events':[b,a]}
    assert compare(p,[a,b],f)['qualified']
    for code in ('height_twvd','height_local_msl','height_chart_datum','kind','time'):
        changed=dict(a)
        changed[code]=('2026-12-24T22:01:00+00:00' if code=='time' else 'low' if code=='kind' else changed[code]+1)
        assert not compare(p,[changed,b],f)['qualified']
    assert not compare({'ready':False},[a,b],f)['qualified']
    assert not compare(p,[a,b],dict(f,event_source='cwa/tamsui_tides'))['qualified']
    assert safe_source({'ok':False,'response':'not printed','error':{'code':'untrusted','message':'not retained'}})=={'ok':False,'http_status':None,'error_code':'OTHER'}
    print('Exact three-datum, event identity, missing public/fallback and redaction controls passed.')

def write(out,receipt):
    out.write_text(json.dumps(receipt,ensure_ascii=False,indent=2)+'\n')

def run():
    if os.getenv('GITHUB_REPOSITORY')!=EXPECTED_REPO or os.getenv('GITHUB_REF')!=EXPECTED_REF or os.getenv('GITHUB_EVENT_NAME')!='push' or os.getenv('RUNNER_ENVIRONMENT')!='github-hosted':
        raise RuntimeError('wrong diagnostic scope')
    out=Path('tide-diagnostic');out.mkdir(exist_ok=True)
    result=out/'receipt.json'
    now=dt.datetime.now(collect.UTC)
    day=collect.collection_day(now,None,'workflow_dispatch')
    start=dt.datetime.combine(day,dt.time(6),collect.JST).astimezone(collect.UTC)
    end=start+dt.timedelta(hours=24)
    receipt={'scope':'ordinary upcoming 06:00 JST pre-publication tide fallback only; no daily collection or publication',
             'started_at_utc':now.isoformat(),'collector_commit':os.getenv('GITHUB_SHA'),'report_day_jst':day.isoformat(),
             'window_start_utc':start.isoformat(),'window_end_utc':end.isoformat(),'qualified':False}
    key=os.getenv('CWA_API_KEY')
    receipt['credential_available']=bool(key)
    write(result,receipt)
    if not start>now:
        receipt['reason']='EDITION_NOT_OPEN';write(result,receipt);return 2
    try:
        # Public source and configured File API are ordinary official reads.
        # No token is passed to the public request.
        public=collect.request(PUBLIC_URL,retries=0,timeout=12,record_completion=True)
        pub=collect.cwa_tides(public,start,end)
        receipt['public']=safe_source(public)
        receipt['public_events']=events(pub.get('events')) if pub.get('ready') else []
        receipt['public_ready']=bool(pub.get('ready'))
        if not key:
            receipt['reason']='EXISTING_CWA_CREDENTIAL_UNAVAILABLE'
            write(result,receipt)
            print('File API not contacted; public table ready:',receipt['public_ready'],'public status:',receipt['public']['http_status'])
            return 2
        api=collect.request_cwa_tide_file(key,start,end)
        receipt['file']=safe_source(api)
        for field in ('issued_at_utc','fetched_at_utc','response_completed_at_utc'):
            v=api.get(field)
            if isinstance(v,str):
                stamp=dt.datetime.fromisoformat(v)
                if stamp.utcoffset() is not None:receipt['file'][field]=stamp.astimezone(collect.UTC).isoformat()
        v=api.get('upstream_bytes')
        if isinstance(v,int) and v>0:receipt['file']['upstream_bytes']=v
        v=api.get('upstream_sha256')
        if isinstance(v,str) and len(v)==64 and all(c in '0123456789abcdef' for c in v):receipt['file']['upstream_sha256']=v
        official=collect.cwa_tide_datastore(api,start,end)
        forced=collect.tamsui_extrema({'cwa/tamsui_tides':{'ok':False},'cwa/tide_api':api},start,end)
        receipt.update(compare(pub,official,forced))
        receipt['completed_at_utc']=dt.datetime.now(collect.UTC).isoformat()
        if dt.datetime.now(collect.UTC)>=start:
            receipt['qualified']=False;receipt['reason']='EDITION_CLOSED'
        if not receipt['qualified'] and 'reason' not in receipt:receipt['reason']='SOURCE_OR_COMPARISON_UNQUALIFIED'
        write(result,receipt)
        print('Qualification:',receipt['qualified'],'file status:',receipt['file']['http_status'],'public status:',receipt['public']['http_status'])
        return 0 if receipt['qualified'] else 2
    except Exception:
        # Never serialize exception strings or raw response values.
        receipt['qualified']=False;receipt['reason']='DIAGNOSTIC_EXCEPTION';write(result,receipt)
        return 2

if __name__=='__main__':
    if sys.argv[1:]==['--self-test']:selftest()
    elif sys.argv[1:]==['run']:sys.exit(run())
    else:sys.exit(2)
