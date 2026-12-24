"""Probe only the agency's explicitly published low-volume JSON file resource; no credentials or production writes."""
import datetime as dt,hashlib,html.parser,json,os,re,sys,urllib.parse,urllib.request
from pathlib import Path
import collect
CATALOG='https://data.gov.tw/dataset/7038'
class Links(html.parser.HTMLParser):
    def __init__(self):super().__init__();self.links=[];self.current=None
    def handle_starttag(self,tag,attrs):
        if tag=='a':self.current=[dict(attrs).get('href',''),'']
    def handle_data(self,data):
        if self.current is not None:self.current[1]+=data
    def handle_endtag(self,tag):
        if tag=='a' and self.current is not None:self.links.append(self.current);self.current=None
def select(doc):
    parser=Links();parser.feed(doc)
    urls=set()
    for href,txt in parser.links:
        u=urllib.parse.urljoin(CATALOG,href);p=urllib.parse.urlparse(u)
        if 'JSON' in txt.upper() and p.scheme=='https' and p.hostname=='opendata.cwa.gov.tw' and not p.username and not p.password and p.port in (443,None) and 'F-A0021-001' in u.upper():urls.add(u)
    if len(urls)!=1:raise ValueError('public resource ambiguous or missing')
    return urls.pop()
class PublicResourceError(ValueError):
    def __init__(self,reason,host=None,scheme=None): self.reason=reason;self.host=host;self.scheme=scheme
CWA_FILE_HOST='cwaopendata.s3.ap-northeast-1.amazonaws.com'
def redirected_allowed(old,new):
    a=urllib.parse.urlsplit(old);b=urllib.parse.urlsplit(new)
    if b.scheme!='https' or b.username or b.password or b.port not in (443,None):return False
    return ((a.hostname,b.hostname)==('opendata.cwa.gov.tw',CWA_FILE_HOST)
            or a.hostname==b.hostname=='data.gov.tw')
class PublicRedirect(urllib.request.HTTPRedirectHandler):
    max_redirections=2
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        if not redirected_allowed(req.full_url,newurl):
            n=urllib.parse.urlsplit(newurl)
            raise PublicResourceError('redirect_host',n.hostname if n.hostname and re.fullmatch(r'[a-z0-9.-]{1,120}',n.hostname) else None,n.scheme)
        return super().redirect_request(req,fp,code,msg,headers,newurl)
def retrieve(url,limit):
    opener=urllib.request.build_opener(PublicRedirect())
    with opener.open(urllib.request.Request(url,headers={'User-Agent':'weather-public-data-qualification/1'}),timeout=25) as r:
        old=urllib.parse.urlsplit(url);new=urllib.parse.urlsplit(r.geturl())
        if (old.scheme,old.hostname)!=(new.scheme,new.hostname) and not redirected_allowed(url,r.geturl()):
            raise PublicResourceError('redirect_host',new.hostname if new.hostname and re.fullmatch(r'[a-z0-9.-]{1,120}',new.hostname) else None,new.scheme)
        b=r.read(limit+1)
        if len(b)>limit:raise PublicResourceError('body_limit')
        return b,r.status,new.hostname
def summarize(doc):
    found=[];issued=[];envelopes=[];count=0
    def walk(x,path=()):
        nonlocal count
        if isinstance(x,list):
            for v in x:walk(v,path)
        elif isinstance(x,dict):
            count+=1
            if x.get('Dataid',x.get('dataid')) in ('F-A0021-001','A0021-001'):
                envelopes.append({k:v for k,v in x.items() if k in ('Dataid','dataid','Status','status','MsgType','msgType','Scope','scope','Sent','sent') and isinstance(v,str) and len(v)<=80})
            for name in ('Sent','sent','IssueTime','issueTime'):
                v=x.get(name)
                if isinstance(v,str):
                    try:
                        t=dt.datetime.fromisoformat(v.replace('Z','+00:00'))
                        if t.tzinfo:issued.append({'name':name,'time':t.isoformat()})
                    except ValueError:pass
            if str(x.get('LocationId',x.get('locationId','')))=='65000100':
                # Record only the schema and normalized Tamsui public events, never opaque payload values.
                days=[]; shapes=set()
                def daywalk(y):
                    if isinstance(y,list):
                        for item in y:daywalk(item)
                    elif isinstance(y,dict):
                        shapes.add(tuple(sorted(k for k in y if re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,60}',k))))
                        date=y.get('Date',y.get('date'))
                        if isinstance(date,str) and re.fullmatch(r'20\d\d-\d\d-\d\d',date):
                            days.append({'date':date,'fields':sorted(k for k in y if re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,60}',k))})
                        for item in y.values():daywalk(item)
                daywalk(x)
                found.append({'locationId':'65000100','fields':sorted(k for k in x if re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,60}',k)),'days':days,'nested_shapes':[list(x) for x in sorted(shapes)]})
            for k,v in x.items():
                if isinstance(v,(dict,list)):walk(v,path)
    walk(doc)
    return {'root_fields':sorted(k for k in doc if re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,60}',k)) if isinstance(doc,dict) else [],'object_count':count,'issued':issued,'envelopes':envelopes,'tamsui':found}
def strict_pairs(pairs):
    result={}
    for k,v in pairs:
        if k in result:raise ValueError('duplicate JSON key')
        result[k]=v
    return result
def repeat(x):
    if isinstance(x,dict):return [x]
    if isinstance(x,list) and all(isinstance(y,dict) for y in x):return x
    raise ValueError('invalid repeated element')
def objects_at(node,*path):
    nodes=repeat(node)
    for key in path:
        nxt=[]
        for item in nodes:
            nxt.extend(repeat(item[key]))
        nodes=nxt
    return nodes
def one_at(node,*path):
    things=objects_at(node,*path)
    if len(things)!=1:raise ValueError('expected singleton metadata element')
    return things[0]
def sanitized_path_shapes(doc):
    paths=[]
    def walk(node,path):
        if isinstance(node,list):
            for x in node:walk(x,path+('[]',))
        elif isinstance(node,dict):
            if str(node.get('LocationId'))=='65000100':
                paths.append({'kind':'target_location','path':list(path)})
            if 'Temporal' in node and 'WeatherElements' in node:
                paths.append({'kind':'resource_metadata','path':list(path),
                              'fields':sorted(k for k in node if re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,60}',k))})
            for k,v in node.items():
                if isinstance(v,(dict,list)) and re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,60}',k):walk(v,path+(k,))
    walk(doc,())
    return paths
def as_int(v):
    if type(v)==int:return v
    if isinstance(v,str) and re.fullmatch(r'-?\d+',v):return int(v)
    raise ValueError('invalid height')
def stamp(v):
    return collect._cwa_tide_timestamp(v)
def events_qualified(doc,start,end,trace):
    r=doc['cwaopendata']
    trace['stage']='envelope'
    if not isinstance(r,dict) or r['Dataid']!='F-A0021-001' or r['Status']!='Actual' or r['MsgType']!='Issue' or r['Scope']!='Public':return None
    issued=stamp(r['Sent']);trace['issued_at_utc']=issued.isoformat()
    if not start-dt.timedelta(hours=36)<=issued<start:return None
    trace['stage']='resource'
    eligible=[]
    for resource in objects_at(r,'Resources','Resource'):
        locations=[x for x in objects_at(resource,'Data','TideForecasts','Location') if str(x.get('LocationId'))=='65000100']
        if not locations:continue
        metadata=one_at(resource,'Metadata')
        trace['metadata_fields']=sorted(k for k in metadata if re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{0,60}',k))
        trace['stage']='temporal'
        temporal=one_at(metadata,'Temporal')
        vs=stamp(temporal['StartTime']);ve=stamp(temporal['EndTime'])
        trace['valid_start_utc']=vs.isoformat();trace['valid_end_utc']=ve.isoformat()
        if not vs<=start<end<=ve:continue
        trace['stage']='units'
        elements=objects_at(metadata,'WeatherElements','WeatherElement')
        units=[x['Units'] for x in elements if x.get('TagName')=='TideHeights']
        trace['tide_units']=units if all(isinstance(x,str) and len(x)<10 for x in units) else []
        if units!=['cm']:continue
        eligible.extend((x,vs,ve) for x in locations)
    trace['eligible_resource_locations']=len(eligible)
    if len(eligible)!=1:return None
    loc,vs,ve=eligible[0];trace['stage']='daily'
    tz=collect.ZoneInfo('Asia/Taipei')
    day=start.astimezone(tz).date();last=(end-dt.timedelta(microseconds=1)).astimezone(tz).date()
    required=set()
    while day<=last:required.add(day);day+=dt.timedelta(days=1)
    first_neighbor=min(required)-dt.timedelta(days=1);last_neighbor=max(required)+dt.timedelta(days=1)
    seen_days=set();out={}
    for daily in objects_at(loc,'TimePeriods','Daily'):
        date=dt.date.fromisoformat(daily['Date'])
        if not first_neighbor<=date<=last_neighbor:continue
        times=repeat(daily['Time'])
        if date in seen_days or not times:return None
        seen_days.add(date)
        for event in times:
            when=stamp(event['DateTime'])
            if when.astimezone(tz).date()!=date:return None
            if not vs<=when<ve:continue
            kind={'滿潮':'high','乾潮':'low'}.get(event['Tide'])
            if kind is None:return None
            heights=one_at(event,'TideHeights')
            row={'time':when.isoformat(),'kind':kind,**{k:as_int(heights[v]) for k,v in collect.CWA_TIDE_DATUM_FIELDS.items()}}
            if when in out:return None
            out[when]=row
    trace['seen_days']=sorted(x.isoformat() for x in seen_days)
    if not required<=seen_days:return None
    trace['stage']='bracket'
    return collect._qualified_tamsui_window(out.values(),start,end)
def compare_catalog(body,receipt):
    now=dt.datetime.now(collect.UTC);day=collect.collection_day(now,None,'workflow_dispatch')
    start=dt.datetime.combine(day,dt.time(6),collect.JST).astimezone(collect.UTC);end=start+dt.timedelta(hours=24)
    receipt.update(report_day_jst=day.isoformat(),window_start_utc=start.isoformat(),window_end_utc=end.isoformat(),qualified=False)
    if not now<start:receipt['qualification_reason']='EDITION_CLOSED';return False
    trace={};receipt['qualification_trace']=trace
    doc=json.loads(body,object_pairs_hook=strict_pairs)
    receipt['schema_paths']=sanitized_path_shapes(doc)
    events=events_qualified(doc,start,end,trace)
    if not events:receipt['qualification_reason']='OFFICIAL_JSON_UNQUALIFIED';return False
    receipt['catalog_events']=events
    public=collect.request('https://www.cwa.gov.tw/V8/C/M/Fishery/tide_30day_MOD/T500010.html',retries=0,timeout=12,record_completion=True)
    public_events=collect.cwa_tides(public,start,end)
    receipt['public_table_http']=public.get('http_status')
    receipt['public_table_ready']=public_events.get('ready') is True
    receipt['public_table_events']=public_events.get('events') if public_events.get('ready') else []
    receipt['qualified']=bool(receipt['public_table_events']==events and dt.datetime.now(collect.UTC)<start)
    if not receipt['qualified']:receipt['qualification_reason']='PUBLIC_TABLE_MISMATCH_OR_EDITION_CLOSED'
    return receipt['qualified']
def run():
    if os.getenv('GITHUB_REPOSITORY')!='c933103/weather' or os.getenv('GITHUB_REF')!='refs/heads/fix/cwa-tamsui-extrema-fallback-20261216' or os.getenv('RUNNER_ENVIRONMENT')!='github-hosted' or os.getenv('GITHUB_EVENT_NAME')!='push':raise RuntimeError('wrong diagnostic scope')
    out=Path('tide-diagnostic');out.mkdir(exist_ok=True)
    receipt={'scope':'public official catalog JSON resource only; not authenticated XML File API qualification','time_utc':dt.datetime.now(dt.timezone.utc).isoformat(),'head':os.getenv('GITHUB_SHA')}
    step='catalog';code=2
    try:
        b,status,host=retrieve(CATALOG,3*1024*1024);receipt['catalog_http']=status;receipt['catalog_sha256']=hashlib.sha256(b).hexdigest()
        step='select';resource=select(b.decode('utf-8'));receipt['public_resource_selected']=True
        step='resource';b,status,host=retrieve(resource,32*1024*1024);receipt['resource_http']=status;receipt['resource_final_host']=host;receipt['resource_bytes']=len(b);receipt['resource_sha256']=hashlib.sha256(b).hexdigest()
        step='schema';receipt['schema']=summarize(json.loads(b));step='qualify';code=0 if compare_catalog(b,receipt) else 2
    except Exception as e:
        # No raw provider body, URL query, token, or exception message.
        receipt['failure_stage']=step;receipt['error_type']=type(e).__name__
        if isinstance(getattr(e,'code',None),int):receipt['http_error']=e.code
        if isinstance(e,PublicResourceError):receipt.update(public_resource_error=e.reason,redirect_host=e.host,redirect_scheme=e.scheme)
    (out/'receipt.json').write_text(json.dumps(receipt,indent=2)+'\n')
    print('Public catalog qualification transport/schema',code==0,'stage',step)
    return code
def selftest():
    d='<a href="https://opendata.cwa.gov.tw/file/F-A0021-001?token=public">JSON</a>'
    assert select(d).endswith('token=public')
    for invalid in ('',d.replace('https:','http:'),d.replace('opendata.cwa.gov.tw','example.com'),d+d.replace('token=public','token=two')):
        try:select(invalid)
        except ValueError:pass
        else:raise AssertionError('unqualified link accepted')
    s=summarize({'Sent':'2026-12-24T12:00:00+08:00','Location':[{'LocationId':'65000100','Date':'2026-12-25','Secret':'no'}, {'LocationId':'I02900','Date':'2026-12-25'}]})
    assert s['tamsui'][0]['days'][0]['date']=='2026-12-25' and len(s['tamsui'])==1 and 'no' not in json.dumps(s)
    assert redirected_allowed('https://opendata.cwa.gov.tw/fileapi','https://'+CWA_FILE_HOST+'/Forecast/file?signed=example')
    for url in ('http://'+CWA_FILE_HOST+'/x','https://'+CWA_FILE_HOST+'.example.com/x','https://untrusted.example/x','https://user@'+CWA_FILE_HOST+'/x','https://'+CWA_FILE_HOST+':81/x'):
        assert not redirected_allowed('https://opendata.cwa.gov.tw/fileapi',url)
    try:json.loads('{"x":1,"x":2}',object_pairs_hook=strict_pairs)
    except ValueError:pass
    else:raise AssertionError('duplicate JSON key accepted')
    for invalid in (True,1.5,'2.0','-1cm',None):
        try:as_int(invalid)
        except ValueError:pass
        else:raise AssertionError('bad height accepted')
    assert as_int('-17')==-17 and as_int(5)==5
    # Two UTC-day window brackets with actual signed cm integer fields.
    import copy
    st=dt.datetime.fromisoformat('2026-12-24T21:00:00+00:00');en=st+dt.timedelta(days=1)
    def fake(day,hour,tide):
        return {'DateTime':f'{day}T{hour:02}:00:00+08:00','Tide':tide,'TideHeights':{'AboveTWVD':'-20','AboveLocalMSL':'-8','AboveChartDatum':'199'}}
    def day(d,ts):return {'Date':d,'Time':[fake(d,h,t) for h,t in ts]}
    loc={'LocationId':'65000100','TimePeriods':{'Daily':[day('2026-12-24',[(22,'滿潮')]),day('2026-12-25',[(4,'乾潮'),(10,'滿潮'),(16,'乾潮'),(22,'滿潮')]),day('2026-12-26',[(4,'乾潮'),(10,'滿潮')])]}}
    resource={'Metadata':{'Temporal':{'StartTime':'2026-12-24T00:00:00+08:00','EndTime':'2027-01-24T00:00:00+08:00'},'WeatherElements':{'WeatherElement':[{'TagName':'TideHeights','Units':'cm'}]}},'Data':{'TideForecasts':{'Location':[loc]}}}
    testdoc={'cwaopendata':{'Dataid':'F-A0021-001','Status':'Actual','MsgType':'Issue','Scope':'Public','Sent':'2026-12-24T00:07:03+08:00','Resources':{'Resource':[resource]}}}
    result=events_qualified(testdoc,st,en,{})
    assert result is not None and len(result)==4 and result[0]['height_twvd']==-20
    for change in ('bad_id','stale','wrong_unit','missing_day','duplicate','wrong_kind'):
        t=copy.deepcopy(testdoc);r=t['cwaopendata'];q=r['Resources']['Resource'][0];l=q['Data']['TideForecasts']['Location'][0]
        if change=='bad_id':l['LocationId']='I02900'
        if change=='stale':r['Sent']='2026-12-22T00:00:00+08:00'
        if change=='wrong_unit':q['Metadata']['WeatherElements']['WeatherElement'][0]['Units']='m'
        if change=='missing_day':l['TimePeriods']['Daily'].pop(1)
        if change=='duplicate':l['TimePeriods']['Daily'][1]['Time'].append(l['TimePeriods']['Daily'][1]['Time'][0])
        if change=='wrong_kind':l['TimePeriods']['Daily'][1]['Time'][1]['Tide']='unknown'
        assert events_qualified(t,st,en,{}) is None,change
    wrapped=copy.deepcopy(testdoc)
    root=wrapped['cwaopendata'];resource=root['Resources']['Resource'][0]
    resource['Data']=[resource['Data']]
    resource['Metadata']=[resource['Metadata']]
    root['Resources']=[root['Resources']]
    assert events_qualified(wrapped,st,en,{})==result
    resource['Metadata']*=2
    try:events_qualified(wrapped,st,en,{})
    except ValueError:pass
    else:raise AssertionError('duplicate metadata accepted')
    print('Catalog identity, ambiguity, station identity, strict array wrappers, official issue/units, coverage, time/datum rejection and exact bracket controls passed.')
if __name__=='__main__':
    if sys.argv[1:]==['--self-test']:selftest()
    elif sys.argv[1:]==['run']:sys.exit(run())
    else:sys.exit(2)
