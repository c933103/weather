import datetime as dt, hashlib, json, math, subprocess, sys
from pathlib import Path
import read_bundle as reader
import collect
b, orig = map(Path, sys.argv[1:3]); old,new=sys.argv[3:5]
base = b/'readback'
now = dt.datetime.fromisoformat('2026-12-14T21:00:00+00:00')
seen={}
def hash_bytes(x): return hashlib.sha256(x).hexdigest()
def filesystem_bytes(url, expected_size=None):
    prefix, name = url.split('://', 1)
    assert prefix == 'local'
    payload = (base/name).read_bytes()
    assert expected_size is None or len(payload) == expected_size
    seen[name] = hash_bytes(payload)
    return payload
reader.get_bytes=filesystem_bytes
actual, outputs = reader.read_canonical(new, 'local://', '2026-12-15', now, 3)
assert actual.get('workflow_run_id') is None and len(actual['cities'])==4
assert not actual['quality']['ready'] and all(actual['quality'][k] for k in ('core_24h_ready','air_24h_ready','gfs_24h_ready'))
baseline_manifest = json.loads(subprocess.check_output(['git','-C',str(b/'offline.git'),'show',f'{old}:latest/manifest.json']))
assert baseline_manifest['target_date_jst']=='2026-12-09'
for name,h in seen.items():
    assert h==hash_bytes((orig/name).read_bytes()),name
assert len(seen)==20,len(seen)
assert {x[1] for x in outputs}=={f'latest/table{i}.md' for i in range(1,5)}|{f'latest/chart{v}.{s}' for v in ('','_official','_aifs') for s in ('png','svg')}
raw=json.loads((orig/'2026-12-15_raw.json').read_bytes())
m=json.loads((orig/'latest/manifest.json').read_bytes())
assert m['collector_commit']==raw['collector_commit']=='366fe88e146486d736932ff45f2b1b307ca4a2e9'
assert hash_bytes((orig/'2026-12-15_raw.json').read_bytes())=='5c3d03b17918e318225d9765d44b0499efac3a36c4d712578a8446dc3e42af6d'
assert now == dt.datetime.fromisoformat(m['window_start_utc'])
stamp=lambda t:dt.datetime.fromisoformat(t.replace('Z','+00:00')).replace(tzinfo=dt.timezone.utc) if len(t)<=19 else dt.datetime.fromisoformat(t.replace('Z','+00:00')).astimezone(dt.timezone.utc)
expected=[now+dt.timedelta(hours=i) for i in range(24)]
counts={}
stamps={}
for city in ('hong_kong','taipei','tokyo_minato','takamatsu'):
    y=json.loads((base/'latest'/f'{city}.json').read_bytes())
    counts[city]={};stamps[city]={}
    for model,group,count in [('ifs','hourly',24),('gfs','gfs',8),('air','raw_air_quality',15)]:
        data=y[group]; ts=[stamp(t) for t in data['time']]; ix=[i for i,t in enumerate(ts) if t in set(expected)]
        assert [ts[i] for i in ix]==expected,(city,model)
        variables=[k for k,v in data.items() if isinstance(v,list) and k!='time' and len(v)==len(ts)]
        assert len(variables)==count,(city,model,variables)
        assert all(type(data[k][i]) in (float,int) and math.isfinite(data[k][i]) for k in variables for i in ix)
        at=raw['sources'][city+'/'+model]
        assert at['ok'] and [v['http_status'] for v in at['attempts']]==[200], (city,model)
        counts[city][model]=len(ix)*count
        stamps[city][model]=round(at['elapsed_seconds'],3)
print(json.dumps({'baseline':old,'baseline_canonical_edition':baseline_manifest['target_date_jst'],'local_replay_commit':new,'collection':actual['collection_utc'],'core_values':sum(sum(x.values()) for x in counts.values()),'files_verified':len(seen),'attached_products':len(outputs),'raw_attempt_elapsed_seconds':stamps,'hashes':seen},indent=2))
