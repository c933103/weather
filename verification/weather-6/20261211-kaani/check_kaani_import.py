"""Independent diagnostic for the retained ECMWF TC fixtures; not the live collector."""
import hashlib,json,math,subprocess,sys
from pathlib import Path
TGT='06B'
def run(*args):
 return subprocess.run(args,check=True,capture_output=True,text=True)
def read(path):
 b=path.read_bytes()
 if not b:return 'empty',[],None
 pos=0
 while pos<len(b):
  if b[pos:pos+4]!=b'BUFR' or b[pos+7:pos+8]!=b'\4':raise ValueError('Not BUFR edition 4')
  n=int.from_bytes(b[pos+4:pos+7],'big')
  if n<12 or b[pos+n-4:pos+n]!=b'7777':raise ValueError('Incomplete BUFR message')
  pos+=n
 head=json.loads(run('bufr_dump','-j','s',str(path)).stdout)['messages']
 raw=json.loads(run('bufr_dump','-j','f',str(path)).stdout)['messages']
 assert pos==len(b) and all(x['value'] in ('20261211','060000') for m in head for x in m[:40] if x['key'] in ('typicalDate','typicalTime'))
 return 'available',raw,hashlib.sha256(b).hexdigest()
def parse(records):
 storms=[i for i,v in enumerate(records) if v['key']=='stormIdentifier']+[len(records)]
 groups=[]
 for i,j in zip(storms,storms[1:]):
  r=records[i:j]
  if r[0]['value']!=TGT:continue
  h={x['key']:x['value'] for x in r[:11]}
  assert h['longStormName'].strip()=='KAANI'
  assert tuple(h[k] for k in ('year','month','day','hour','minute'))==(2026,12,11,6,0)
  mv=h['ensembleMemberNumber']; members=mv if isinstance(mv,list) else [mv]
  def vector(v):
   if isinstance(v,list):assert len(v)==len(members);return v
   return [v]*len(members)
  points=[]; hour=0
  for n,v in enumerate(r):
   if v['key']=='timePeriod': assert v['units']=='h';hour=v['value']
   if v['key']!='meteorologicalAttributeSignificance':continue
   vkey=[m['key'] for m in r[n+1:n+3]]; assert vkey==['latitude','longitude']
   for member,code,lat,lon in zip(members,vector(v['value']),vector(r[n+1]['value']),vector(r[n+2]['value']),strict=True):
    if lat is None or lon is None:continue
    if code in (1,3,4,5):
     assert -90<=lat<=90 and -180<=lon<=360
     points.append({'hour':hour,'code':code,'member':member,'lat':lat,'lon':lon})
  groups.append(dict(members=members,points=points))
 return groups
def distance(a,b):
 dlat,dlon=map(math.radians,(b[0]-a[0],b[1]-a[1])); la,lb=map(math.radians,(a[0],b[0]));
 return round(12742*math.asin(math.sqrt(math.sin(dlat/2)**2+math.cos(la)*math.cos(lb)*math.sin(dlon/2)**2)),1)
def main():
 out={}
 for stream in ('oper','enfo'):
  state,data,digest=read(Path(stream+'.bufr'));assert state=='available'
  groups=parse(data);assert len(groups)==1
  v=groups[0]; pts=v['points']
  cs=[x for x in pts if x['code']==1 and x['hour']>0]
  if stream=='oper':
   cur=next(x for x in pts if x['code']==5 and x['hour']==0)
   exact=next(x for x in cs if x['hour']==6)
   assert (cur['lat'],cur['lon'],exact['lat'],exact['lon'])==(2.4,72.7,2.2,72.1)
   pos={'model_analysis':cur,'model_plus_6h':exact,'analysis_vs_imd_0600_km':distance((cur['lat'],cur['lon']),(2.3,72.4)),'plus_6h_vs_imd_0600_advisory_forecast_km':distance((exact['lat'],exact['lon']),(2.4,71.9))}
  else:
   assert len(v['members'])==51 and len(set(v['members']))==51
   pos={'forecast_members_with_6h_centre':sorted({x['member'] for x in cs if x['hour']==6}),'analysis_centres_with_perturbation':len({x['member'] for x in pts if x['code']==4 and x['hour']==0})}
  ids=sorted({x['value'] for x in data if x['key']=='stormIdentifier'})
  out[stream]=dict(sha256=digest,payload_bytes=Path(stream+'.bufr').stat().st_size,ids=ids,labels=pos,centre_forecast_points=len(cs),last_nonmissing_forecast_hour=max(x['hour'] for x in cs))
 print(json.dumps(out,indent=2))
if __name__=='__main__':main()
