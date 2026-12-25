import contextlib,datetime as dt,hashlib,json,os,pathlib,sys,tempfile,time
from unittest.mock import patch
import ifs_cyclone as m
p=pathlib.Path(__file__).resolve().parent
fixture=p.parent/'project-0330/ecmwf/archive-2312.bufr'
sha='49bdc9f435b0acc2244e62f59bb8f41826aa82176f877bfaa0bb04a07eb58d6b'
assert hashlib.sha256(fixture.read_bytes()).hexdigest()==sha
now=dt.datetime(2026,12,23,18,tzinfo=dt.timezone.utc); old=now-dt.timedelta(hours=6)
# Experimental *diagnostic clock*: exclude only primary-read elapsed time from the
# archive lane's own deadline. Not a deployment recommendation: total wall time
# may be longer and the top-level collector cutoff has not been evaluated.
class ArchiveClock:
    def __init__(self): self.excluded=0
    def monotonic(self): return time.monotonic()-self.excluded
results=[]
with tempfile.TemporaryDirectory() as d:
 q=pathlib.Path(d)
 q.joinpath('sitecustomize.py').write_text('''import io,os,pathlib,urllib.request,urllib.error\nclass Response(io.BytesIO):\n    status=200\n    def __init__(self,b): super().__init__(b); self.headers={'Content-Length':str(len(b))}\ndef fetch(req,*a,**kw):\n    u=req.full_url\n    if u==os.environ['EARLIER_URL']: return Response(pathlib.Path(os.environ['ARCHIVE_FIXTURE']).read_bytes())\n    raise urllib.error.HTTPError(u,404,'synthetic missing',{},None)\nurllib.request.urlopen=fetch\n''')
 env={'PYTHONPATH':d+os.pathsep+os.environ['PYTHONPATH'],'ARCHIVE_FIXTURE':str(fixture),'EARLIER_URL':m.archive_product_url(old)}
 for delay,code in [(12,404),(0,404),(0,403)]:
  for policy in ['stock','diagnostic-archive-only-clock']:
   clock=ArchiveClock(); counts={'primary':0,'archive':0}; real_archive=m._archive_read
   def primary_fetch(url):
    counts['primary']+=1
    start=time.monotonic()
    if old.strftime('%Y%m%d/%Hz') in url and url.startswith(m.ORIGINS[0]):
      time.sleep(delay)
    clock.excluded+=time.monotonic()-start
    return (code if old.strftime('%Y%m%d/%Hz') in url else 404),b''
   def archive_fetch(c,t):
    counts['archive']+=1
    return real_archive(c,t)
   start=time.monotonic()
   with patch.dict(os.environ,env),patch.object(m,'_fetch',side_effect=primary_fetch),patch.object(m,'_archive_read',side_effect=archive_fetch),(patch.object(m,'time',clock) if policy!='stock' else contextlib.nullcontext()):
     result=m.collect_tracks(now,'enfo')
   entry={'policy':policy,'prior_primary_delay_seconds':delay,'prior_primary_code':code,'wall_seconds':round(time.monotonic()-start,3),'counts':counts,'status':result['status'],'cycle':result['response']['cycle_utc'],'sha256':result['response'].get('sha256'),'message_count':result['response'].get('message_count'),'regional_tracks':len(result['response']['tracks']),'attempts':[{k:a.get(k) for k in ('url','status','http_status','detail','requested_cycle_utc','source')} for a in result['attempts']]}
   print(json.dumps({k:v for k,v in entry.items() if k!='attempts'}),flush=True);results.append(entry)
assert results[0]['cycle'] is None and results[1]['sha256']==sha,results
assert results[2]['sha256']==results[3]['sha256']==sha,results
assert results[4]['cycle'] is None and results[5]['cycle'] is None,results
assert results[4]['counts']['archive']==results[5]['counts']['archive']==1,results
p.joinpath('replay-primary-contention-result.json').write_text(json.dumps(results,indent=2)+'\n')
