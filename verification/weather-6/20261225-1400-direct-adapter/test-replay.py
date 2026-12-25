import datetime as dt, os, sys, pathlib, tempfile, json, time
import ifs_cyclone as m
p=pathlib.Path(__file__).resolve().parent
f=p.parent/'project-0330/ecmwf/archive-2312.bufr'
now=dt.datetime(2026,12,23,12,tzinfo=dt.timezone.utc); later=now+dt.timedelta(hours=6)
def url(c,stream='enfo',n=0): return f'{m.ORIGINS[n]}/{m.product_path(c,stream)}'
with tempfile.TemporaryDirectory() as d:
  pathlib.Path(d,'sitecustomize.py').write_text("""import io,os,pathlib,time,json,urllib.request,urllib.error
class Response(io.BytesIO):
 status=200
 def __init__(self,b): super().__init__(b);self.headers={'Content-Length':str(len(b))}
def fetch(req,*a,**kw):
 v=json.loads(os.environ['ROUTES']).get(req.full_url,404)
 with open(os.environ['TRACE'],'a') as o: o.write(req.full_url+'\\n')
 if v=='stall': time.sleep(30)
 if v=='valid': return Response(pathlib.Path(os.environ['FIXTURE']).read_bytes())
 if v=='empty': return Response(b'')
 raise urllib.error.HTTPError(req.full_url,v if isinstance(v,int) else 404,'mock',{},None)
urllib.request.urlopen=fetch
""")
  os.environ['PYTHONPATH']=d+os.pathsep+os.environ['PYTHONPATH'];os.environ['FIXTURE']=str(f)
  os.environ['TRACE']=str(pathlib.Path(d,'trace'))
  results=[]
  tests=[
 ('archive-after-newer-missing',later,'enfo',{m.archive_product_url(now):'valid'},8,'available'),
 ('empty-then-rate-limited',now,'enfo',{url(now):'empty',url(now,n=1):429,m.archive_product_url(now):'valid'},8,'unavailable'),
 ('all-empty-retained',now,'enfo',{url(now):'empty'},8,'empty'),
 ('no-archive-after-403',now,'enfo',{url(now):403,m.archive_product_url(now):'valid'},8,'unavailable'),
 ('cutoff-after-empty',now,'enfo',{url(now):'empty',url(now,n=1):'stall'},1.5,'unavailable'),
 ('oper-shared-cutoff',now,'oper',{url(now,'oper'):'stall'},0.8,'unavailable'),
 ('never-attempt-after-deadline',now,'enfo',{url(now):'valid'},0,'unavailable'),
 ('primary-valid',now,'enfo',{url(now):'valid'},8,'available')]
  for name,t,stream,routes,budget,status in tests:
    pathlib.Path(os.environ['TRACE']).write_text('')
    os.environ['ROUTES']=json.dumps(routes);start=time.monotonic()
    r=m.collect_tracks(t,stream,deadline=start+budget)
    observed=pathlib.Path(os.environ['TRACE']).read_text().splitlines()
    elapsed=time.monotonic()-start
    rec=dict(name=name,status=r['status'],cycle=r['model_initialized_at_utc'],message_count=r['response']['message_count'],regional_tracks=len(r['response']['tracks']),sha=r['response'].get('sha256'),attempts=r['attempts'],requests=observed,elapsed=elapsed,budget=budget)
    print(name, r['status'], len(observed),round(elapsed,3),flush=True)
    assert status==r['status'] and elapsed<budget+.4
    if status=='available': assert rec['sha']=='49bdc9f435b0acc2244e62f59bb8f41826aa82176f877bfaa0bb04a07eb58d6b' and rec['message_count']==51 and rec['regional_tracks']==12
    else: assert rec['cycle'] is None
    if name=='empty-then-rate-limited': assert rec['requests']==[url(now),url(now,n=1)]
    if name=='no-archive-after-403': assert not any(m.ARCHIVE_ORIGIN in q for q in observed)
    if name=='never-attempt-after-deadline': assert not observed
    if name=='primary-valid': assert len(observed)==1
    results.append(rec)
  # Sequential streams share a single caller deadline, not a fresh allowance each.
  os.environ['ROUTES']=json.dumps({url(now,'oper'):'stall',url(now):'valid'})
  pathlib.Path(os.environ['TRACE']).write_text('')
  start=time.monotonic(); deadline=start+0.8
  a=m.collect_tracks(now,'oper',deadline=deadline)
  b=m.collect_tracks(now,'enfo',deadline=deadline)
  observed=pathlib.Path(os.environ['TRACE']).read_text().splitlines()
  statuses, coverage=m.stream_coverage({k:{'status':v['status'], 'cycle_utc':v['model_initialized_at_utc']} for k,v in [('oper',a),('enfo',b)]})
  assert observed==[url(now,'oper')] and coverage=='incomplete' and not b['attempts'][0]['attempted']
  results.append(dict(name='shared-absolute-deadline',statuses=statuses,coverage=coverage,requests=observed,elapsed=time.monotonic()-start))
  print('shared-absolute-deadline',statuses,coverage,flush=True)
  p.joinpath('result.json').write_text(json.dumps(results,indent=2)+'\n')
