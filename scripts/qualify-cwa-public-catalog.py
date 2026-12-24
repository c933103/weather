"""Probe only the agency's explicitly published low-volume JSON file resource; no credentials or production writes."""
import datetime as dt,hashlib,html.parser,json,os,re,sys,urllib.parse,urllib.request
from pathlib import Path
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
def run():
    if os.getenv('GITHUB_REPOSITORY')!='c933103/weather' or os.getenv('GITHUB_REF')!='refs/heads/fix/cwa-tamsui-extrema-fallback-20261216' or os.getenv('RUNNER_ENVIRONMENT')!='github-hosted' or os.getenv('GITHUB_EVENT_NAME')!='push':raise RuntimeError('wrong diagnostic scope')
    out=Path('tide-diagnostic');out.mkdir(exist_ok=True)
    receipt={'scope':'public official catalog JSON resource only; not authenticated XML File API qualification','time_utc':dt.datetime.now(dt.timezone.utc).isoformat(),'head':os.getenv('GITHUB_SHA')}
    step='catalog';code=2
    try:
        b,status,host=retrieve(CATALOG,3*1024*1024);receipt['catalog_http']=status;receipt['catalog_sha256']=hashlib.sha256(b).hexdigest()
        step='select';resource=select(b.decode('utf-8'));receipt['public_resource_selected']=True
        step='resource';b,status,host=retrieve(resource,32*1024*1024);receipt['resource_http']=status;receipt['resource_final_host']=host;receipt['resource_bytes']=len(b);receipt['resource_sha256']=hashlib.sha256(b).hexdigest()
        step='schema';receipt['schema']=summarize(json.loads(b));code=0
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
    print('Catalog identity, ambiguity, station identity, bounded explicit redirect and data minimization controls passed.')
if __name__=='__main__':
    if sys.argv[1:]==['--self-test']:selftest()
    elif sys.argv[1:]==['run']:sys.exit(run())
    else:sys.exit(2)
