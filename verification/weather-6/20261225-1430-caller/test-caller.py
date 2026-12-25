import ast, contextlib, datetime as dt, hashlib, io, json, os, pathlib, subprocess, sys, tempfile, time
from concurrent import futures
import ifs_cyclone as m
p=pathlib.Path(__file__).resolve().parent
source=p.joinpath('collect-candidate.py').read_text()
original=p.joinpath('collect-original.py').read_bytes()
assert hashlib.sha1(b'blob '+str(len(original)).encode()+b'\0'+original).hexdigest()=='0a5bdad1c8127161cc5f860b0f6f3568787e3aa8'
node=next(x for x in ast.parse(source).body if isinstance(x,ast.FunctionDef) and x.name=='collect')
with_node=next(x for x in node.body if isinstance(x,ast.With))
# Execute exact caller's scheduling and result/exception/manifest-source
# assignment statements, omitting unrelated provider work.
submit=[x for x in with_node.body if isinstance(x,ast.Assign) and isinstance(x.targets[0],ast.Name) and x.targets[0].id in ('ifs_deadline','ifs_cyclone_futures')]
harvest=next(x for x in with_node.body if isinstance(x,ast.For) and ast.unparse(x.iter)=='ifs_cyclone_futures.items()')
code=compile(ast.Module(body=submit+[harvest],type_ignores=[]),'<exact collector statements>','exec')
assert len(submit)==2
now=dt.datetime(2026,12,23,12,tzinfo=dt.timezone.utc)
base=p.parent/'project-0330/ecmwf'
fixtures={'oper':base/'realtime-ctl-2312.bufr','enfo':base/'archive-2312.bufr'}
url=lambda stream:f'{m.ORIGINS[0]}/{m.product_path(now,stream)}'
results=[]
with tempfile.TemporaryDirectory() as d:
  pathlib.Path(d,'sitecustomize.py').write_text("""import io,os,pathlib,time,json,urllib.request,urllib.error
class Response(io.BytesIO):
 status=200
 def __init__(self,b): super().__init__(b);self.headers={'Content-Length':str(len(b))}
def fetch(req,*a,**kw):
 v=json.loads(os.environ['ROUTES']).get(req.full_url,404)
 with open(os.environ['TRACE'],'a') as o: o.write(req.full_url+'\\n')
 if v=='stall': time.sleep(30)
 if isinstance(v,str): return Response(pathlib.Path(v).read_bytes())
 raise urllib.error.HTTPError(req.full_url,v if isinstance(v,int) else 404,'mock',{},None)
urllib.request.urlopen=fetch
""")
  os.environ['PYTHONPATH']=d+os.pathsep+os.environ['PYTHONPATH']
  os.environ['TRACE']=str(pathlib.Path(d,'trace'))
  cases=[('both-valid',5,{url(k):str(v) for k,v in fixtures.items()},'matched'),
         ('oper-stalled-ensemble-valid',4,{url('oper'):'stall',url('enfo'):str(fixtures['enfo'])},'incomplete'),
         ('both-stalled',.8,{url(k):'stall' for k in fixtures},'incomplete')]
  for name,budget,routes,expected in cases:
    os.environ['ROUTES']=json.dumps(routes);pathlib.Path(os.environ['TRACE']).write_text('')
    def iso_now():return dt.datetime.now(dt.timezone.utc).isoformat()
    root={'sources':{}}
    start=time.monotonic()
    with futures.ThreadPoolExecutor(max_workers=8) as pool, contextlib.redirect_stdout(io.StringIO()):
      ns=dict(pool=pool,now=now,time=time,IFS_CYCLONE_BUDGET=budget,IFS_CYCLONE_STREAMS=m.STREAMS,collect_tracks=m.collect_tracks,IFS_CYCLONE_PREFIX=m.SOURCE_PREFIX,root=root,json=json,iso_now=iso_now)
      exec(code,ns)
    elapsed=time.monotonic()-start
    coverage_sources={k:{'status':root['sources'][m.SOURCE_PREFIX+k]['status'],'cycle_utc':root['sources'][m.SOURCE_PREFIX+k].get('model_initialized_at_utc')} for k in m.STREAMS}
    states, coverage=m.stream_coverage(coverage_sources)
    assert coverage==expected and elapsed<budget+.4
    records={k:{'status':v['status'],'cycle':v.get('model_initialized_at_utc'),'sha':v['response'].get('sha256'),'message_count':v['response'].get('message_count'),'tracks':len(v['response'].get('tracks',[])),'attempts':v['attempts']} for k,v in root['sources'].items()}
    results.append(dict(case=name,budget=budget,elapsed=elapsed,coverage=coverage,states=states,receipts=records,requests=pathlib.Path(os.environ['TRACE']).read_text().splitlines()))
    print(name,coverage,states,round(elapsed,3),flush=True)
  assert results[0]['receipts'][m.SOURCE_PREFIX+'enfo']['sha']==hashlib.sha256(fixtures['enfo'].read_bytes()).hexdigest()
  assert results[0]['receipts'][m.SOURCE_PREFIX+'oper']['sha']==hashlib.sha256(fixtures['oper'].read_bytes()).hexdigest()
  assert results[1]['receipts'][m.SOURCE_PREFIX+'enfo']['sha']==results[0]['receipts'][m.SOURCE_PREFIX+'enfo']['sha']
  assert len(results[2]['requests'])==2
  # Worker oversize: lower output cap only for this test and supply genuine
  # payload. It must fail closed and never select an incomplete response.
  os.environ['ROUTES']=json.dumps({url('enfo'):str(fixtures['enfo'])})
  m.MAX_WORKER_OUTPUT_BYTES=1024
  attempt,payload=m._bounded_product_read(url('enfo'),now,'enfo',5,source='ecmwf_open_data')
  assert payload is None and attempt['status']=='unavailable' and 'exceeds limit' in attempt['detail']
  results.append(dict(case='oversize-worker-output',cap=1024,result=attempt))
  print('oversize-worker-output',attempt['detail'],flush=True)
  # Exercise the production-size cap itself, not just a lowered test cap.
  m.MAX_WORKER_OUTPUT_BYTES=32_000_000
  with pathlib.Path(d,'sitecustomize.py').open('a') as shim:
    shim.write("\nif os.environ.get('BIG_WORKER'):\n    for _ in range(600): os.write(1, b'x'*65536)\n")
  os.environ['BIG_WORKER']='1'
  started=time.monotonic()
  attempt,payload=m._bounded_product_read(url('enfo'),now,'enfo',5,source='ecmwf_open_data')
  assert payload is None and attempt['status']=='unavailable' and 'exceeds limit' in attempt['detail']
  results.append(dict(case='production-size-output-cap',cap=m.MAX_WORKER_OUTPUT_BYTES,elapsed=time.monotonic()-started,result=attempt))
  print('production-size-output-cap',attempt['detail'],flush=True)
  os.environ.pop('BIG_WORKER')
p.joinpath('caller-result.json').write_text(json.dumps(results,indent=2)+'\n')
