"""Offline benchmark on the official CWA XML captured Dec 16. Not production code.

Run only on the local verified source SHA-256
 a4ac7ef4e2dead27bf745aba4c5c246d055d602b14054e2a4d3ff6737ed6dcdc
or its local truncated prefix for the negative control. Never point at arbitrary XML.
Use PR #70 collector blob f6e6f4d71d998c1a0f6e909abd931e838fc373c0.
Median of 3 separate processes: full 0.6094 s / 171172 KiB peak RSS;
stream 0.4293 s / 23872 KiB peak RSS. Both report identical four events.
Full document 19,635,459 bytes; district-only evidence 106,929 bytes.
12,000,000-byte prefix fails final XML validation. Transfer is not reduced.
"""
import resource,time
t0=time.monotonic()
import hashlib,datetime as dt,os,pathlib,runpy,sys,xml.etree.ElementTree as E
draft,source,mode=sys.argv[1:]
m=runpy.run_path(draft)
start=dt.datetime.fromisoformat('2026-12-17T06:00:00+09:00')
n=m['CWA_TIDE_NAMESPACE']
if mode=='full':
 b=pathlib.Path(source).read_text()
else:
 sha=hashlib.sha256(); size=0
 class Meter:
  def read(self,k):
   global size
   c=f.read(k);size+=len(c)
   if size>24_000_000:raise ValueError('source ceiling')
   sha.update(c)
   return c
 locations=0; retained=0; seen=[]
 with open(source,'rb') as f:
  for event,x in E.iterparse(Meter(),events=('start','end')):
   if event=='start':
    seen.append(x)
    if len(seen)==1:root=x
    continue
   if x.tag==n+'Location' and [v.tag.removeprefix(n) for v in seen]==['cwaopendata','Resources','Resource','Data','TideForecasts','Location']:
    locations+=1
    if x.findtext(n+'LocationId')=='65000100':retained+=1
    else: seen[-2].remove(x)
   seen.pop()
 E.register_namespace('',n)
 b=E.tostring(root,encoding='unicode')
 print('source',size,sha.hexdigest(),'locations',locations,'retained',retained,'filtered_utf8_bytes',len(b.encode()))
z=m['tamsui_extrema']({'cwa/tide_api':{'ok':True,'response':b}},start,start+dt.timedelta(days=1))
print(z['ready'],z['event_source'],[(v['time'],v['kind'],v['height_twvd'],v['height_local_msl'],v['height_chart_datum']) for v in z['events']])
print('seconds',round(time.monotonic()-t0,4),'max_rss_kib',resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
