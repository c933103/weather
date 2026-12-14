"""Exercise the real CLI against a disposable bare file-only Git origin."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile
base=Path(__file__).resolve().parent
inputs=Path(sys.argv[1]).resolve()
scripts=Path(sys.argv[2]).resolve()
expected="e0c97c6b7e43b34d202c5ca74c4724832224f2e981b27e5fe63b1afcc3a6a9b7"
assert hashlib.sha256((inputs/"manifest.json").read_bytes()).hexdigest()==expected
from importlib.util import spec_from_file_location,module_from_spec
spec=spec_from_file_location("probe",base/"report-policy-probe.py")
probe=module_from_spec(spec);spec.loader.exec_module(probe)
with tempfile.TemporaryDirectory(prefix="guard-only-",dir=base) as td:
 root=Path(td); wk=root/'collector'; wk.mkdir(); remote=root/'remote.git'
 cfg=dict(os.environ,PYTHONPATH=str(scripts),GIT_ALLOW_PROTOCOL="file",
          GIT_CONFIG_NOSYSTEM="1",GIT_CONFIG_GLOBAL="/dev/null",GITHUB_OUTPUT=str(root/'out'))
 def call(argv,cwd=wk):
    return subprocess.check_output(argv,cwd=cwd,env=cfg,text=True,stderr=subprocess.PIPE)
 def git(*args):
    return call(['git',*args])
 git('init','-q','-b','data')
 git('init','-q','--bare',str(remote))
 git('config','user.name','Synthetic tests')
 git('config','user.email','test@example.invalid')
 git('remote','add','origin',str(remote))
 def push_cases(m):
    (wk/'latest/manifest.json').write_text(json.dumps(m))
    git('add','latest');git('commit','-qm','Synthetic replay')
    git('push','-q','origin','HEAD:refs/heads/data')
 def run(arm):
    (root/'out').unlink(missing_ok=True)
    stdout=call([sys.executable,str(base/arm/'backup_guard.py'),'--schedule','5 20 * * *','--created-at','2026-12-14T20:05:01Z'])
    binding,decision=(root/'out').read_text().splitlines()
    assert binding=='target_date_jst=2026-12-15'
    return {'proceed':decision=='proceed=true','reason':stdout.strip().split('is missing or invalid ')[-1].split('. Collecting ')[0] if 'is missing or invalid' in stdout else None}
 rows={}
 for name in ('usable_actual','cyclic_lack_of_if_components','metadata_true_data_missing','png_unadvertised','table4_unadvertised','companions_unavailable','checksum_broken'):
    shutil.rmtree(wk/'latest',ignore_errors=True);shutil.copytree(inputs,wk/'latest')
    m=json.loads((wk/'latest/manifest.json').read_bytes())
    # Ensure distinct commits when reverting to just the actual data.
    m['policy_fixture_case']=name
    if name in ('cyclic_lack_of_if_components','metadata_true_data_missing','checksum_broken'):
      p=wk/'latest/hong_kong.json'; rec=json.loads(p.read_bytes())
      hour=next(i for i,t in enumerate(rec['hourly']['time']) if probe.parse_time(t)==probe.parse_time(m['window_start_utc']))
      rec['hourly']['temperature_2m'][hour]=None; blob=probe.json_bytes(rec);p.write_bytes(blob)
      if name!='checksum_broken': m['files']['hong_kong']=probe.record(blob,'hong_kong.json')
      if name=='cyclic_lack_of_if_components':m['quality']['core_24h_ready']=False
    if name=='png_unadvertised': m['products'].pop('chart')
    if name=='table4_unadvertised':m['products'].pop('table4')
    if name=='companions_unavailable':
      for k in probe.COMPANION:m['products'].pop(k,None)
    push_cases(m)
    rows[name]={k:run(k) for k in ('baseline','candidate')}
    assert rows[name]['baseline']['proceed']==(name=='checksum_broken'),name
    assert rows[name]['candidate']['proceed']==(name not in ('usable_actual','companions_unavailable')),name
 print(json.dumps({'edition':'2026-12-15','synthetic_run_binding':'2026-12-14T20:05:01Z','tests':rows},indent=2))
