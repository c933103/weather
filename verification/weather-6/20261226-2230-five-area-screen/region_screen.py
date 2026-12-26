"""Prototype centre-only screen against conservative non-official envelopes.
Do not infer winds, rainfall, sea state, or probability from these distances.
The geometries are screening envelopes, NOT official maritime/land boundaries.
"""
from datetime import datetime, timedelta, timezone
from math import radians, degrees, sin, cos, atan2, asin, sqrt, isfinite
import json

# (south,north,west,east), union per area. Offshore Taiwan-related locations
# included as geography, not sovereignty claims. Deliberately broad envelopes.
REGIONS = {
 'prd': ((20.5,24.7,111.0,116.7),),
 'taiwan': ((20.7,26.7,117.5,123.5),(20.2,21.3,116.0,117.4),(9.8,11.0,113.7,115.0)),
 'luzon': ((17.5,23.2,117.0,126.0),),
 'belt': ((32.5,37.0,134.0,142.0),(32.0,35.7,130.0,135.5),(31.4,34.5,129.5,132.2)),
 'ogasawara': ((23.5,28.0,139.5,143.5),),
}
RADIUS=6371.0088

def time(s): return datetime.fromisoformat(s.replace('Z','+00:00'))
def angle(lon): return (lon+180)%360-180

def hav(a,b,c,d):
 a,b,c,d=map(radians,(a,b,c,d)); h=sin((a-c)/2)**2+cos(a)*cos(c)*sin((b-d)/2)**2
 return 2*RADIUS*asin(sqrt(max(0,min(1,h))))

def box_distance(lat,lon,box):
 s,n,w,e=box
 # West/east are non-wrapping intervals around East Asia. On the sphere,
 # minimum along a parallel is same longitude if inside else nearest end;
 # minimum along a meridian occurs at atan2(sin(phi),cos(phi)*cos(dlon)).
 lon=angle(lon)
 if s<=lat<=n and w<=lon<=e:return 0.0
 candidates=[]
 for y in (s,n):
  for x in (w,e, lon if w<=lon<=e else w): candidates.append(hav(lat,lon,y,x))
 for x in (w,e):
  phi,delta=radians(lat),radians(angle(x-lon))
  y=max(s,min(n,degrees(atan2(sin(phi),cos(phi)*cos(delta)))))
  candidates.extend(hav(lat,lon,k,x) for k in (s,n,y))
 return min(candidates)

def distance(lat,lon,boxes):return min(box_distance(lat,lon,b) for b in boxes)

def eligible(p):
 return isinstance(p.get('latitude'),(float,int)) and isinstance(p.get('longitude'),(float,int)) and isfinite(p['latitude']) and isfinite(p['longitude']) and -90<=p['latitude']<=90 and abs(p['longitude'])<=360 and p.get('valid_at_utc') and isinstance(p.get('lead_hours'),(int,float))

def samples(points, as_of, max_gap=6):
 """Original samples plus 1h linear interpolants only for adjacent native
 six-hour valid points. Missing coordinate breaks interpolation; never bridge.
 Exact times not claiming physical continuity. Further segment refinement needed.
 """
 prev=None
 for p in points:
  if not eligible(p):prev=None;continue
  t=time(p['valid_at_utc']); lat=p['latitude'];lon=angle(p['longitude'])
  if prev:
   pt,plat,plon,plead=prev; gap=(t-pt).total_seconds()/3600
   # Require time and lead alignment; native missing points cannot be skipped.
   if 0<gap<=max_gap and gap==p['lead_hours']-plead:
    for h in range(1,int(gap)):
     stamp=pt+timedelta(hours=h)
     if stamp>=as_of:
      f=h/gap; yield (stamp,plat+(lat-plat)*f,angle(plon+angle(lon-plon)*f),'interpolated')
  if t>=as_of and p['lead_hours']>0:yield (t,lat,lon,'actual')
  prev=(t,lat,lon,p['lead_hours'])

def screen(streams,as_of,regions=REGIONS):
 out={}
 for stream,record in streams.items():
  status=record.get('status'); tracks=(record.get('tracks') or []) if status=='available' else []
  r={key:{'nearest':None,'members_with_300km_sample':set()} for key in regions}
  ids=set(); pairs=0; native=0; evaluated=0; member_ids=set(); valid_perturbed=set()
  for storm in tracks:
   sid=storm['storm_id'];ids.add(sid)
   for m in storm['members']:
    member=m['member_number']; member_ids.add(member);pairs+=1
    p=m['points']; native+=sum(bool(eligible(v)) for v in p)
    for t,y,x,kind in samples(p,as_of):
     evaluated+=1
     if stream=='enfo' and isinstance(member,int) and 1<=member<=50:valid_perturbed.add(member)
     for key,boxes in regions.items():
      d=distance(y,x,boxes); item=r[key]
      candidate={'km':d,'time_utc':t.isoformat(),'storm_id':sid,'member':member,'lat':y,'lon':x,'kind':kind}
      if item['nearest'] is None or d<item['nearest']['km']:item['nearest']=candidate
      if d<=300:item['members_with_300km_sample'].add(member)
  for v in r.values():v['members_with_300km_sample']=sorted(v['members_with_300km_sample'])
  out[stream]={'status':status,'capture_cycle':record.get('cycle_utc'),'identifiers':sorted(ids),'candidate_member_records':pairs,'valid_native':native,'evaluated_points':evaluated,'represented_members':sorted(member_ids),'perturbed_with_valid_future_point':sorted(valid_perturbed),'regions':r,'denominator_verified':False,'wind_footprint':'unassessed','rainfall':'unassessed','marine':'unassessed'}
 return out

if __name__=='__main__':
 import sys
 raw=json.load(open(sys.argv[1])); print(json.dumps(screen(raw['cyclone_watch']['ifs_cyclone_tracks'],time(raw['window_start_utc'])),indent=2,ensure_ascii=False))
