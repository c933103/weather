"""Offline diagnostic, not production implementation."""
import datetime as dt, hashlib, json, os, pathlib, subprocess, sys, tempfile, time
import ifs_cyclone as m
p=pathlib.Path(__file__).resolve().parent
fixture=p.parent/'project-0330/ecmwf/archive-2312.bufr'
sha='49bdc9f435b0acc2244e62f59bb8f41826aa82176f877bfaa0bb04a07eb58d6b'
assert hashlib.sha256(fixture.read_bytes()).hexdigest()==sha
valid=dt.datetime(2026,12,23,12,tzinfo=dt.timezone.utc)
# Newest-first, same source eligibility/decoder checks. Archive allowance is
# charged only while archive work actually executes. One absolute caller
# deadline covers *all* reads and decoding, including archive subprocesses.
def compare(now, env, budget):
    start=time.monotonic(); cutoff=start+budget; archive_left=m.ARCHIVE_BUDGET_SECONDS
    attempts=[]; archive_allowed=True; selected=None; payload=None
    def read(url, cycle, limit, source):
        receipt=dict(url=url,http_status=None,status='unavailable',requested_cycle_utc=cycle.isoformat(),requested_model='ifs',source=source)
        if limit<=0: return {**receipt,'detail':'collector deadline exhausted before request','attempted':False},None
        try:
            sub=subprocess.run([sys.executable,str(p/'read-one.py'),url,cycle.isoformat()],env=env,capture_output=True,timeout=limit,check=True)
            a,b=json.loads(sub.stdout)
            return {**a,'source':source,'attempted':True},b
        except subprocess.TimeoutExpired:
            return {**receipt,'detail':'bounded read/decoder deadline exhausted','attempted':True},None
    for hr in (0,6,12,18):
        cycle=now-dt.timedelta(hours=hr); primaries=[]
        for origin in m.ORIGINS:
            if time.monotonic()>=cutoff: break
            a,b=read(f'{origin}/{m.product_path(cycle,"enfo")}',cycle,min(12,cutoff-time.monotonic()),'primary')
            attempts.append(a); primaries.append(a)
            if not m._archive_eligible(a): archive_allowed=False
            if b is not None or a['status']=='decoder_unavailable': selected,payload=a,b;break
        if selected is not None: break
        if time.monotonic()>=cutoff:
            attempts.append(dict(url=None,status='unavailable',detail='collector deadline exhausted; remaining sources not attempted',attempted=False,requested_cycle_utc=cycle.isoformat()))
            break
        if archive_allowed and len(primaries)==len(m.ORIGINS) and all(map(m._archive_eligible,primaries)):
            t=time.monotonic(); limit=min(archive_left,cutoff-t)
            a,b=read(m.archive_product_url(cycle),cycle,limit,'archive')
            attempts.append(a); archive_left-=time.monotonic()-t
            if b is not None or a['status']=='decoder_unavailable': selected,payload=a,b;break
            if not m._archive_eligible(a): archive_allowed=False
    if selected is None:
        rank={'malformed':3,'unavailable':2,'empty':1,'unpublished':0}
        selected=max(attempts,key=lambda a:rank.get(a['status'],-1))
    return dict(wall_seconds=round(time.monotonic()-start,3),budget_seconds=budget,archive_remaining_seconds=round(archive_left,3),status=selected['status'],cycle=selected['requested_cycle_utc'] if payload is not None else None,sha256=payload.get('sha256') if payload else None,message_count=payload.get('message_count') if payload else None,regional_tracks=len(payload['tracks']) if payload else 0,attempts=attempts)
with tempfile.TemporaryDirectory() as d:
    q=pathlib.Path(d)
    q.joinpath('sitecustomize.py').write_text("""import io,os,pathlib,time,urllib.request,urllib.error
class Response(io.BytesIO):
    status=200
    def __init__(self,b): super().__init__(b);self.headers={'Content-Length':str(len(b))}
def fetch(req,*a,**kw):
    u=req.full_url
    if u==os.environ['SLOW_PRIMARY']: time.sleep(float(os.environ['DELAY']))
    if os.environ.get('DENIED') and u==os.environ['DENIED']: raise urllib.error.HTTPError(u,403,'synthetic denied',{},None)
    if u==os.environ['VALID_URL']: return Response(pathlib.Path(os.environ['FIXTURE']).read_bytes())
    raise urllib.error.HTTPError(u,404,'synthetic missing',{},None)
urllib.request.urlopen=fetch
""")
    prior=valid+dt.timedelta(hours=6)
    valid_primary=f'{m.ORIGINS[0]}/{m.product_path(valid,"enfo")}'
    archive=m.archive_product_url(valid)
    env_base={**os.environ,'PYTHONPATH':d+os.pathsep+os.environ['PYTHONPATH'],'FIXTURE':str(fixture)}
    cases=[
      ('valid-prior-after-primary-stall',prior,valid_primary,archive,12.5,22,''),
      ('caller-cutoff-no-inferred-absence',prior,valid_primary,archive,12.5,3,''),
      ('valid-newest-slow-primary',valid,valid_primary,valid_primary,8,22,''),
      ('explicit-denial-no-archive',prior,valid_primary,archive,0,22,valid_primary),
    ]
    out=[]
    for name,cycle,slow,target,delay,budget,denied in cases:
        env={**env_base,'SLOW_PRIMARY':slow,'VALID_URL':target,'DELAY':str(delay),'DENIED':denied}
        res=compare(cycle,env,budget);res['case']=name;out.append(res)
        print(name, {k:v for k,v in res.items() if k!='attempts'}, flush=True)
    assert out[0]['sha256']==sha and out[0]['message_count']==51 and out[0]['regional_tracks']==12
    assert out[1]['status']=='unavailable' and out[1]['cycle'] is None and out[1]['wall_seconds']<3.4 and any(a['attempted']==False for a in out[1]['attempts'])
    assert out[2]['sha256']==sha and len(out[2]['attempts'])==1
    assert out[3]['cycle'] is None and not any(a.get('source')=='archive' and a['requested_cycle_utc']==valid.isoformat() for a in out[3]['attempts'])
    p.joinpath('result.json').write_text(json.dumps(out,indent=2)+'\n')
