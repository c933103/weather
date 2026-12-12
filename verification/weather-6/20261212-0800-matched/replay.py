import datetime as dt,hashlib,json
from pathlib import Path
from unittest.mock import patch
import ifs_cyclone as c
root=Path(__file__).resolve().parent
z=dt.datetime(2026,12,12,tzinfo=dt.timezone.utc)
blobs={s:(root/f).read_bytes() for s,f in [('oper','oper.bufr'),('enfo','enfo-full.bufr')]}
def fetch(url):
 for s,b in blobs.items():
  if url.endswith(c.product_path(z,s)): return 200,b
 raise RuntimeError('unexpected fixture request')
with patch.object(c,'_fetch',side_effect=fetch):
 rows={s:c._read_product(c.ORIGINS[0]+'/'+c.product_path(z,s),z,s) for s in c.STREAMS}
reduced={}
for s,(req,payload) in rows.items():
 assert payload, (s,req)
 assert payload['sha256']==hashlib.sha256(blobs[s]).hexdigest()
 reduced[s]={**payload,'cycle_utc':req['requested_cycle_utc'],'status':req['status']}
status,coverage=c.stream_coverage(reduced)
out={}
for s,r in reduced.items():
 groups={}
 for t in r['tracks']:
  k=t['storm_id']; groups[k]=groups.get(k,0)+1
 out[s]={**{k:r[k] for k in ['status','cycle_utc','message_count','sha256']},'size':len(blobs[s]),'regional_ids':groups}
print(json.dumps({'coverage':coverage,'streams':out},indent=2,sort_keys=True))
