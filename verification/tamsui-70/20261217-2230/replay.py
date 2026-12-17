import ast,copy,datetime as dt,hashlib,json,sys,xml.etree.ElementTree as ET
from html.parser import HTMLParser
from pathlib import Path
from zoneinfo import ZoneInfo
UTC=dt.timezone.utc
src=Path(sys.argv[1]).read_bytes()
head=ast.parse(src)
names={'TableRows','_qualified_tamsui_window','cwa_tides','cwa_tide_datastore','tamsui_extrema'}
pick=[n for n in head.body if getattr(n,'name',None) in names or isinstance(n,ast.Assign) and any(getattr(t,'id','').startswith('CWA_TIDE_') or getattr(t,'id','')=='CWA_TAMSUI_LOCATION_ID' for t in n.targets)]
exec(compile(ast.Module(body=pick,type_ignores=[]),sys.argv[1],'exec'),globals())
raw=Path(sys.argv[2]).read_bytes()
root=ET.fromstring(raw)
ns=CWA_TIDE_NAMESPACE
p=lambda *tags:'/'.join(ns+tag for tag in tags)
res,=root.findall(p('Resources','Resource'))
data=res.find(ns+'Data')
group,=[g for g in data.findall(ns+'TideForecasts') if any(e.findtext(ns+'LocationId')=='65000100' for e in g.findall(ns+'Location'))]
location,=[e for e in group.findall(ns+'Location') if e.findtext(ns+'LocationId')=='65000100']
for g in data.findall(ns+'TideForecasts'):
    if g is not group: data.remove(g)
for child in list(group):
    if child is not location: group.remove(child)
ET.register_namespace('',ns[1:-1])
fixture=ET.tostring(root,encoding='unicode')
if len(sys.argv)>3: Path(sys.argv[3]).write_text(fixture)
z=ZoneInfo('Asia/Taipei')
t0=dt.datetime.fromisoformat(res.findtext(p('Metadata','Temporal','StartTime')))
t1=dt.datetime.fromisoformat(res.findtext(p('Metadata','Temporal','EndTime')))
fmt=lambda t: dt.datetime.fromisoformat(t)
events=[e for e in location.findall(p('TimePeriods','Daily','Time')) if t0<=fmt(e.findtext(ns+'DateTime'))<t1]
expect=[dict(time=fmt(e.findtext(ns+'DateTime')).astimezone(UTC).isoformat(),
    kind={'滿潮':'high','乾潮':'low'}[e.findtext(ns+'Tide')],
    **{key:int(e.findtext(p('TideHeights',field))) for key,field in CWA_TIDE_DATUM_FIELDS.items()}) for e in events]
src_obj=lambda x:{'cwa/tamsui_tides':{'ok':False,'status':404},'cwa/tide_api':{'ok':True,'response':x}}
base=dt.datetime.combine(t0.date(),dt.time(5),z)
run=[]
for i in range((t1-base).days+1):
    start=base+dt.timedelta(days=i); end=start+dt.timedelta(days=1)
    obj=tamsui_extrema(src_obj(fixture),start,end)
    inside=[e for e in expect if start<=fmt(e['time'])<end]
    if end<=t1:
        assert obj['event_source']=='cwa/tide_api' and obj['events']==inside
    else:
        assert not obj['ready']
    run.append([start.isoformat(),obj['ready'],len(obj['events'])])
report_start=base; stop=base+dt.timedelta(days=1)
res0=tamsui_extrema(src_obj(raw.decode()),report_start,stop)
assert res0==tamsui_extrema(src_obj(fixture),report_start,stop) and res0['ready'] and not res0['hourly_ready']
count={'single':[0,0],'adjacent_pair':[0,0]}
for day in range(30):
    start=base+dt.timedelta(days=day); end=start+dt.timedelta(days=1)
    times=[e['time'] for e in expect if start<=fmt(e['time'])<end]
    for key,remove in [('single',[(t,) for t in times]),('adjacent_pair',list(zip(times,times[1:])))]:
        for cut in remove:
            cloned=copy.deepcopy(root)
            for e in cloned.findall(p('Resources','Resource','Data','TideForecasts','Location','TimePeriods','Daily')):
                for ev in e.findall(ns+'Time'):
                    if fmt(ev.findtext(ns+'DateTime')).astimezone(UTC).isoformat() in cut:
                        e.remove(ev)
            trial=tamsui_extrema(src_obj(ET.tostring(cloned,encoding='unicode')),start,end)
            count[key][0]+=1
            count[key][1]+=int(not trial['ready'])
assert all(a==b for a,b in count.values())
r=dict(sent=root.findtext(ns+'Sent'),identifier=root.findtext(ns+'Identifier'),validity=[t0.isoformat(),t1.isoformat()],full_file_sha256=hashlib.sha256(raw).hexdigest(),district_fixture_sha256=hashlib.sha256(fixture.encode()).hexdigest(),event_count=len(expect),runs=run,mutation_total_and_rejected=count,actual_report=res0['events'])
# For replay against the saved single-location fixture, the source digest is expected to be the fixture's.
print(json.dumps(r,ensure_ascii=False,indent=2))
