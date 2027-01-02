"""Replay the Jan 2 selector against a local repository holding both data commits.

From a reviewed weather checkout and with network access only for the fetch:
    git fetch --depth=2 origin 97a50de53fe145f1dbb0c5612bc7c3f73f026a3c
    PYTHONPATH=scripts python3 verification/weather-60/replay_20270102.py .
Use the same script with PYTHONPATH pointing at the 766cfb28 scripts for the
before control. That version picks latest/ for the first row instead of the
dated directory. Row 2 should still read latest/, row 3 the dated directory.
The clock is injected for selection only. This is not proof of delivery.
"""
import datetime as dt
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest.mock import patch

import read_bundle as reader

if not __debug__:
    raise SystemExit('Run with assertions enabled')

data = Path(sys.argv[1]).resolve()
ref = '97a50de53fe145f1dbb0c5612bc7c3f73f026a3c'
old = '64179346f97a146ee13367e35b3c9db5ffe59ebf'
day = '2027-01-02'
prefix = f'recovery/{day}/20270101T200641Z-dot-0506/'
base = f'https://raw.githubusercontent.com/c933103/weather/{ref}/'
listing = f'https://api.github.com/repos/c933103/weather/contents/recovery/{day}?ref={ref}'

def git(*args):
    return subprocess.check_output(['git','-C',str(data), *args])

def load(name):
    return git('show',ref+':'+name)

def transport(url, expected_size=None):
    if url == listing:
        names = git('ls-tree','-d','--name-only',ref+':recovery/'+day).decode().splitlines()
        return json.dumps([dict(type='dir',name=n,path=f'recovery/{day}/'+n) for n in names]).encode()
    assert url.startswith(base)
    return load(url[len(base):])

assert git('rev-parse',ref+'^').decode().strip()==old
assert git('rev-parse',ref+':recovery/'+day)==git('rev-parse',old+':recovery/'+day)
m = json.loads(load('latest/manifest.json'))
assert m['workflow_run_id']=='53227547522'
assert m['collector_commit']=='766cfb28fd45a6103f81d611522569df29f8c9a7'
checked = set()
for entry in [*m['files'].values(), *m['products'].values()]:
    if isinstance(entry,dict) and 'path' in entry:
        reader.verify_bytes(load(entry['path']),entry)
        checked.add(entry['path'])
assert len(checked)==19
print('verified canonical members',len(checked))
class At(dt.datetime):
    @classmethod
    def now(cls,tz=None):
        return instant.astimezone(tz)

for stamp,dated in [('2027-01-02T01:34:00Z',True),('2027-01-02T01:34:00Z',False),('2027-01-01T21:00:00Z',True)]:
    instant = dt.datetime.fromisoformat(stamp)
    with tempfile.TemporaryDirectory() as t:
        out=Path(t)/'bundle.json'
        args=['read_bundle.py','--data-commit',ref,'--target-date-jst',day,'--out',str(out)]
        if dated:
            args.append('--dated-recovery')
        with patch.object(reader.dt,'datetime',At),patch.object(reader,'get_bytes',transport),patch.object(sys,'argv',args),patch('builtins.print'):
            reader.main()
        result=json.loads(out.read_text())
        path=prefix if 'recovery_run_id' in result else 'latest/'
        members=[k[:-11] for k in result if k.endswith('_local_path')]
        assert len(members)==10
        for k in members:
            name=result[k+'_url'].rsplit('/',1)[-1]
            assert result[k+'_url']==base+path+name
            assert Path(result[k+'_local_path']).read_bytes()==load(path+name)
        tab=Path(result['table2_local_path']).read_bytes()
        assert result['data_commit']==ref and not result['quality']['ready']
        print(stamp, dated, path, hashlib.sha256(tab).hexdigest(), result.get('canonical_rejection'))
        assert path == (prefix if dated else 'latest/'), 'unexpected forecast edition'
