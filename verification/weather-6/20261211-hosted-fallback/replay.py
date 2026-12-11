import copy,datetime as D,hashlib,json,sys
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile
from urllib.error import HTTPError
from ifs_cyclone import collect_tracks,STREAMS,SOURCE_PREFIX,product_path
from compute import compute_bundle
from render_tables import render_outlook
UTC=D.timezone.utc
b=Path(sys.argv[2])
sha=lambda a:hashlib.sha256(a).hexdigest()
with ZipFile(sys.argv[1]) as z:
 raw=json.loads(z.read('2026-12-12_raw.json'))
 published=z.read('latest/table4.md').decode()
 hosted=json.loads(z.read('latest/calculated.json'))
 now=D.datetime.fromisoformat(raw['collection_utc'])
 log={}
 for stream in STREAMS:
  actual=raw['sources'][SOURCE_PREFIX+stream]
  payload=(b/(stream+'.bufr')).read_bytes()
  assert sha(payload)==actual['response']['sha256']
  cycle=D.datetime.fromisoformat(actual['response']['cycle_utc'])
  trail=[]
  archived={item['url']: item['http_status'] for item in actual['attempts']}
  def fetch(url):
   trail.append(url)
   if url==actual['url']:return (200,payload)
   raise HTTPError(url,archived[url],'archived replay',{},None)
  with patch('ifs_cyclone._fetch',fetch):
   replay=collect_tracks(now,stream)
  assert replay['response']==actual['response']
  assert replay['status']==actual['status']
  assert replay['url']==actual['url']
  for new,old in zip(replay['attempts'],actual['attempts'],strict=True):
   assert all(new.get(k)==old.get(k) for k in ('url','http_status','status','requested_cycle_utc'))
  log[stream]={'status':replay['status'],'sha256':sha(payload),'messages':replay['response']['message_count'],'regional_records':len(replay['response']['tracks']),'attempts':trail,'archived_actual_attempts':actual.get('attempts')}
 base=compute_bundle(raw)
 outs=render_outlook(raw,base)
 def outlook_table4(o):
  if isinstance(o,(list,tuple)): return o[1]
  if isinstance(o,dict): return o.get('table4') or o.get('table4.md')
  raise ValueError(type(o))
 t=outlook_table4(outs)
 scope=lambda s:[x for x in s.splitlines() if x.startswith(('| ECMWF検証','| IFS中心・'))]
 assert scope(t)==scope(published)
 assert base['cyclone_watch']==hosted['cyclone_watch']
 assert len(scope(t))==6
 failure=copy.deepcopy(raw)
 bad=copy.deepcopy(failure['sources'][SOURCE_PREFIX+'enfo'])
 bad.update(status='unavailable',ok=False,response={})
 failure['sources'][SOURCE_PREFIX+'enfo']=bad
 rebuilt=outlook_table4(render_outlook(failure,compute_bundle(failure)))
 assert '中心の接近は判定できず' in rebuilt and '両系統での確認は未完了' in rebuilt
 assert '確認できた予報点に300km以内の中心なし' not in rebuilt
 print(json.dumps({'collection_utc':raw['collection_utc'],'target_edition':raw['target_date_jst'],'table4_full_equal':t==published,'rows':scope(t),'failure_rows':scope(rebuilt),'sources':log},ensure_ascii=False,indent=2))
