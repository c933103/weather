#!/usr/bin/env python3
"""Extract only the Tamsui forecast from an authenticated, pinned previous
edition's official production Actions archive; no network or credential use.
"""
from __future__ import annotations
import argparse,datetime as dt,hashlib,json,re,zipfile
from pathlib import Path
from read_tamsui_retained import (JST,UTC,parse_timestamp,parse_forecast,select_edition,require)

def extract(archive:Path,receipt:dict,edition:dt.date):
    cutoff=dt.datetime.combine(edition,dt.time(6),JST).astimezone(UTC)
    require(receipt.get('repository')=='c933103/weather','unexpected repository')
    r=receipt['workflow_run']; a=receipt['artifact']; w=a['workflow_run']
    require(r['path']=='.github/workflows/collect.yml' and r['name']=='Collect and compute East Asia forecast' and r['head_branch']=='main' and r['event'] in ('schedule','workflow_dispatch') and r['status']=='completed' and r['conclusion']=='success','not successful scheduled/manual production collection')
    rid=str(r['id']);head=r['head_sha']
    require(re.fullmatch(r'[0-9]{1,20}',rid) and re.fullmatch(r'[0-9a-f]{40}',head),'invalid run or collector identity')
    require(w['id']==r['id'] and w['head_sha']==head and w['head_branch']=='main' and w['repository_id']==w['head_repository_id']==1449198441,'artifact/run repository binding failure')
    require(a['name']=='weather-raw-'+rid and a['expired'] is False,'incorrect/expired artifact')
    start,updated,created=(parse_timestamp(r['created_at']),parse_timestamp(r['updated_at']),parse_timestamp(a['created_at']))
    require(start<=created<=updated<=cutoff,'artifact not available before cutoff')
    require(0<archive.stat().st_size==a['size_in_bytes']<=20_000_000,'artifact length/bound failed')
    raw_archive=archive.read_bytes()
    require(a['digest']=='sha256:'+hashlib.sha256(raw_archive).hexdigest(),'artifact digest mismatch')
    prior=edition-dt.timedelta(days=1)
    raw_name=prior.isoformat()+'_raw.json'
    with zipfile.ZipFile(archive) as z:
        for name,limit in [(raw_name,24_000_000),('latest/manifest.json',512_000)]:
            members=[i for i in z.infolist() if i.filename==name]
            require(len(members)==1 and 0<members[0].file_size<=limit,'missing/duplicate/oversized expected member')
        raw=z.read(raw_name); manifest=json.loads(z.read('latest/manifest.json'))
    require(manifest.get('schema')=='east_asia_weather_raw_v3' and manifest.get('target_date_jst')==prior.isoformat() and manifest.get('collector_commit')==head and str(manifest.get('workflow_run_id'))==rid,'prior edition manifest binding failure')
    m=manifest['raw_artifact']
    require(m.get('name')==a['name'] and m.get('filename')==raw_name and m.get('bytes')==len(raw) and m.get('sha256')==hashlib.sha256(raw).hexdigest(),'raw member digest mismatch')
    obj=json.loads(raw)
    prior_start=dt.datetime.combine(prior,dt.time(6),JST).astimezone(UTC)
    for d in (obj,manifest):
        require(d.get('schema')=='east_asia_weather_raw_v3' and d.get('target_date_jst')==prior.isoformat() and d.get('collector_commit')==head and str(d.get('workflow_run_id'))==rid,'raw/manifest run binding failure')
        require(parse_timestamp(d['window_start_utc'])==prior_start and parse_timestamp(d['window_end_utc'])==cutoff,'previous report window mismatch')
    s=obj['sources']['cwa/tamsui_tides']; del obj
    require(isinstance(s.get('response'),str),'no retained public source')
    html=s['response'].encode('utf-8')
    require(len(html)<=512_000,'retained HTML bound exceeded')
    fetched=parse_timestamp(s['fetched_at_utc'])
    require(start<=fetched<=created,'source fetch outside recorded workflow')
    meta={k:s[k] for k in ('url','method','ok','http_status','response_content_type','last_modified_header','fetched_at_utc','issued_at_utc','freshness')}
    meta.update(html_sha256=hashlib.sha256(html).hexdigest(),html_bytes=len(html))
    forecast=select_edition(parse_forecast(html,meta),edition)
    return forecast|{'provenance':{'previous_source_edition_jst':prior.isoformat(),'workflow_run_id':rid,'collector_commit':head,'artifact_id':a['id'],'artifact_sha256':a['digest'].removeprefix('sha256:'),'raw_sha256':m['sha256'],'public_html_sha256':meta['html_sha256'],'public_html_utf8_bytes':len(html)}}

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--archive',required=True,type=Path);p.add_argument('--receipt',required=True,type=Path)
    p.add_argument('--edition',required=True,type=dt.date.fromisoformat)
    args=p.parse_args()
    print(json.dumps(extract(args.archive,json.loads(args.receipt.read_text()),args.edition),ensure_ascii=False,indent=2))
