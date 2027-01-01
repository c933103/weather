"""This is an historical mechanism replay, NOT a report delivery receipt."""
import copy,json,datetime as dt
from verify_consumer import verify,git
from jma_kikikuru import FILE,CITY_KEYS,INDEX
from annotate_kikikuru import add_points
from read_kikikuru import read_display,finalize_receipt
from pathlib import Path
from tempfile import TemporaryDirectory
day='2026-12-26'
rev='875fb3dfdd88846a32d2709b224e0a3901a7c345'
start=dt.datetime.fromisoformat('2026-12-26T05:59:58+09:00')
table='| | 香港 | 台北 | 東京港区 | 高松 |\n|---|---|---|---|---|\n| 特記 | 香港 | 台北 | ― | ― |\n'.encode()
def render(receipt):
    rec=json.dumps(receipt,ensure_ascii=False).encode()
    output,proof=add_points(table,rec,day)
    return [day,rev,rec,table,output,proof,output.decode()]
def reject(label,inputs):
    try: verify(*inputs)
    except ValueError as exc: print('REJECT',label,str(exc))
    else: raise AssertionError('unexpected acceptance: '+label)
with TemporaryDirectory() as d:
    f=Path(d)/FILE; f.write_bytes(git('show',rev+':'+FILE))
    rec=read_display('c933103/weather',day,start,snapshot=f,commit=rev)
    rec=finalize_receipt(rec,start,start+dt.timedelta(seconds=1))
    inputs=render(rec)
    result=verify(*inputs)
    print('CONTROL historical fallback, simulated consumer, not delivered:',json.dumps(result,sort_keys=True))
    assert not result['collection_in_window'] and result['index_sha256'] is None
    assert all(p['tile_sha256'] is None for p in result['points'].values())
    assert result['reader_phase']=='completed_by_cutoff'
    for seconds,phase in [(4,'crossed_cutoff'),(5,'started_after_cutoff')]:
        altered=copy.deepcopy(rec);altered=finalize_receipt(altered,start if seconds==4 else start+dt.timedelta(seconds=3),start+dt.timedelta(seconds=seconds))
        result=verify(*render(altered));assert result['reader_phase']==phase
        print('TIMING',phase)
    for k in CITY_KEYS:
        altered=copy.deepcopy(rec)
        altered['cities'][k]['data_commit']='f'*40
        reject('regenerated valid proof with wrong data revision at '+k,render(altered))
    q=copy.deepcopy(inputs);q[-1]=q[-1].replace('東京港区（','見出し（'); reject('one label lost',q)
    q=copy.deepcopy(inputs);a,b=q[5]['included_labels'].values()
    q[-1]=q[-1].replace(a,':::').replace(b,a).replace(':::',b);reject('label exchange',q)
    q=copy.deepcopy(inputs);q[-1]+=q[-1];reject('duplicate table',q)
    q=copy.deepcopy(inputs);q[-1]=q[-1].replace('東京港区 | 高松','高松 | 東京港区');reject('swapped header',q)
    q=copy.deepcopy(inputs);q[5]['receipt_sha256']='0'*64;reject('proof mismatch',q)
    q=copy.deepcopy(inputs);q[4]+=b' ';reject('changed output',q)
    q=copy.deepcopy(inputs);q[3]+=b' ';reject('changed original',q)
    q=copy.deepcopy(inputs);q[0]='2026-12-27';reject('wrong date',q)
    q=copy.deepcopy(inputs);q[1]='a'*7;reject('abbreviated revision',q)
    q=copy.deepcopy(inputs);q[1]=git('rev-parse','766cfb28').decode().strip();reject('not on the data branch',q)

# Exercise the recorded-receipt format wholly inside a throwaway Git repo.
# No fixture from this part is a real observation or a remote data commit.
import os,subprocess
def local(*cmd):
    subprocess.run(['git',*cmd],check=True,timeout=10)
base=os.getcwd()
with TemporaryDirectory() as tmp:
    original=json.loads(git("show",rev+':'+FILE))
    original.update(collection_completed_at_utc='2026-12-25T20:50:39+00:00',source_receipt_version=1,
                    index_receipt=dict(final_url=INDEX,sha256='1'*64))
    for no,k in enumerate(CITY_KEYS,2):
        c=original['cities'][k]
        c.update(tile_receipt=dict(final_url=c['tile_url'],sha256=str(no)*64))
    original['cities']['tokyo_minato'].update(status='shaded',category='注意')
    try:
        os.chdir(tmp)
        local('init','-q')
        f=Path(FILE);f.write_text(json.dumps(original)+'\n')
        local('add',FILE)
        local('-c','user.name=Fixture','-c','user.email=fixture@example.invalid','-c','commit.gpgsign=false','commit','-qm','Synthetic only')
        rev=git('rev-parse','HEAD').decode().strip()
        local('update-ref','refs/remotes/origin/data-kikikuru',rev)
        rec=finalize_receipt(read_display('c933103/weather',day,start,snapshot=f,commit=rev),start,start+dt.timedelta(seconds=2))
        result=verify(*render(rec))
        assert result['collection_in_window'] and result['index_sha256']=='1'*64
        assert result['points']['tokyo_minato']['status']=='shaded' and result['points']['takamatsu']['status']=='unshaded'
        print("CONTROL synthetic recorded source; two distinct point states, exact boundary")
        for k in CITY_KEYS:
            for key in ('tile_receipt','index_receipt'):
                altered=copy.deepcopy(rec)
                altered['cities'][k][key]=dict(altered['cities'][k][key],sha256='b'*64)
                reject('regenerated proof replacing '+key+' '+k,render(altered))
        altered=copy.deepcopy(rec)
        altered['cities']['tokyo_minato'].update(status='unshaded')
        del altered['cities']['tokyo_minato']['category']
        altered['cities']['tokyo_minato']['report_ja']=rec['cities']['tokyo_minato']['report_ja'].replace('注意','危険度の着色表示なし')
        reject('regenerated receipt clears a shaded point',render(altered))
        altered=copy.deepcopy(rec)
        pt=altered['cities']['tokyo_minato']
        del pt['data_commit']
        pt.update(route='jma_direct',collected_at_utc=start.isoformat(),collection_completed_at_utc=start.isoformat())
        reject('mixed direct and published routes are not ordinary two-point consumption',render(altered))
    finally:
        os.chdir(base)
print('END: fixtures only')
