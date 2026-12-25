import contextlib,datetime as dt,hashlib,json,os,pathlib,sys,tempfile,time
from unittest.mock import patch
import ifs_cyclone as m
p=pathlib.Path(__file__).resolve().parent
fixture=p.parent/'project-0330/ecmwf/archive-2312.bufr'
assert hashlib.sha256(fixture.read_bytes()).hexdigest()=='49bdc9f435b0acc2244e62f59bb8f41826aa82176f877bfaa0bb04a07eb58d6b'
now=dt.datetime(2026,12,23,12,tzinfo=dt.timezone.utc); old=now-dt.timedelta(hours=6)
# All live mirrors simulated HTTP 404; child archive worker uses real decoder and
# known byte-identical archived/realtime dataset for earlier cycle. No network.
with tempfile.TemporaryDirectory() as d:
  q=pathlib.Path(d)
  q.joinpath('sitecustomize.py').write_text('''import io,os,pathlib,time,urllib.request,urllib.error\nclass Response(io.BytesIO):\n    status=200\n    def __init__(self,b): super().__init__(b); self.headers={'Content-Length':str(len(b))}\ndef fetch(req,*a,**kw):\n    u=req.full_url\n    if u==os.environ['EARLIER_URL']: raise urllib.error.HTTPError(u,404,'synthetic unavailable',{},None)\n    if u==os.environ['NEWEST_URL']:\n        time.sleep(float(os.environ['NEWEST_DELAY']))\n        return Response(pathlib.Path(os.environ['ARCHIVE_FIXTURE']).read_bytes())\n    raise urllib.error.HTTPError(u,404,'synthetic unavailable',{},None)\nurllib.request.urlopen=fetch\n''')
  src=m._archive_read
  output=[]
  for delay in [8,0]:
    for policy in ['stock','experimental-per-attempt-6s']:
      env={'PYTHONPATH':d+os.pathsep+os.environ['PYTHONPATH'],'ARCHIVE_FIXTURE':str(fixture),'EARLIER_URL':m.archive_product_url(old),'NEWEST_URL':m.archive_product_url(now),'NEWEST_DELAY':str(delay)}
      def limited(c,t): return src(c,min(t,6))
      start=time.monotonic()
      with patch.dict(os.environ, env),patch.object(m,'_fetch',return_value=(404,b'')), (patch.object(m,'_archive_read',side_effect=limited) if policy!='stock' else contextlib.nullcontext()):
          result=m.collect_tracks(now,'enfo')
      elapsed=time.monotonic()-start
      entry={'policy':policy,'newest_delay_seconds':delay,'wall_seconds':round(elapsed,3),'status':result['status'],'selected_cycle':result['response']['cycle_utc'],'source':result.get('source'),'sha256':result['response'].get('sha256'),'messages':result['response'].get('message_count'),'regional_tracks':len(result['response']['tracks']),'attempts':[{k:a.get(k) for k in ('url','status','http_status','detail','requested_cycle_utc','source')} for a in result['attempts']]}
      output.append(entry); print(json.dumps({k:v for k,v in entry.items() if k!='attempts'}),flush=True)
  assert output[1]['selected_cycle'] is None and output[0]['sha256']=='49bdc9f435b0acc2244e62f59bb8f41826aa82176f877bfaa0bb04a07eb58d6b', output
  assert output[2]['sha256']==output[3]['sha256']==output[0]['sha256'],output
  assert all(x['wall_seconds']<14 for x in output),output
  p.joinpath('replay-slow-valid-result.json').write_text(json.dumps(output,indent=2)+'\n')
