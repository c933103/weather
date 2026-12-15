"""Paired real publisher entry points; no providers, Actions run or remote network."""
from datetime import datetime, timedelta
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

here = Path(__file__).resolve().parent
fixture, scripts = map(lambda s: Path(s).resolve(), sys.argv[1:3])
sys.path.insert(0, str(scripts))
from collect import parse_time
assert sha256((fixture/'manifest.json').read_bytes()).hexdigest() == 'e0c97c6b7e43b34d202c5ca74c4724832224f2e981b27e5fe63b1afcc3a6a9b7'
env = dict(os.environ, GIT_ALLOW_PROTOCOL='file', GIT_CONFIG_NOSYSTEM='1',
           GIT_CONFIG_GLOBAL='/dev/null', PYTHONPATH=str(scripts))
def call(args, cwd=None):
    return subprocess.run([str(v) for v in args], cwd=cwd, env=env,
                          capture_output=True, text=True, check=True).stdout.strip()

def prepare(out, minutes=0, weak=None, day_delta=0, hosted=True, fine_seconds=0, prepared_override=None):
    latest = out/'latest'
    shutil.copytree(fixture, latest)
    m = json.loads((latest/'manifest.json').read_bytes())
    m['replay_delivery'] = out.name
    m['collection_utc'] = (datetime.fromisoformat(m['collection_utc']) +
                           timedelta(minutes=minutes, days=day_delta, seconds=fine_seconds)).isoformat()
    if hosted:
        m['workflow_run_id'] = '90000000001' # Synthetic identity only.
    else:
        m['products'].pop('official_outlook',None)
    if day_delta:
        m['target_date_jst'] = (datetime.fromisoformat(m['target_date_jst']) +
                                timedelta(days=day_delta)).date().isoformat()
        for key in ('window_start_utc','window_end_utc','chart_end_utc'):
            m[key] = (datetime.fromisoformat(m[key]) + timedelta(days=day_delta)).isoformat()
    def rewrite(key, data):
        p = latest/(key+'.json'); p.write_text(json.dumps(data, ensure_ascii=False))
        blob = p.read_bytes()
        m['files'][key].update(sha256=sha256(blob).hexdigest(), bytes=len(blob))
    calc = json.loads((latest/'calculated.json').read_bytes())
    for key in ('target_date_jst','collection_utc','window_start_utc','window_end_utc',
                'workflow_run_id'):
        calc[key] = m[key]
    rewrite('calculated',calc)
    if weak == 'hour':
        city = json.loads((latest/'hong_kong.json').read_bytes())
        index = next(i for i, h in enumerate(city['hourly']['time'])
                     if parse_time(h) == parse_time(m['window_start_utc']))
        city['hourly']['temperature_2m'][index] = None
        rewrite('hong_kong',city)
    elif weak == 'table':
        m['products'].pop('table4')
        (latest/'table4.md').unlink()
    elif weak == 'chart':
        m['products'].pop('chart')
    elif weak == 'companions':
        for k in ('chart_aifs','chart_aifs_svg','chart_official','chart_official_svg',
                  'official_outlook'):
            m['products'].pop(k,None)
    if 'official_outlook' in m['products']:
        op=latest/'official_outlook.json'
        look=json.loads(op.read_bytes())
        look['collected_at_utc']=m['collection_utc']
        look['target_date_jst']=m['target_date_jst']
        op.write_text(json.dumps(look,ensure_ascii=False))
        blob=op.read_bytes()
        m['products']['official_outlook'].update(sha256=sha256(blob).hexdigest(),bytes=len(blob))
    if prepared_override is not None:
        m['products']['prepared_at_utc']=prepared_override
    (latest/'manifest.json').write_text(json.dumps(m, ensure_ascii=False))
    return m

cases = {
 'complete_then_later_missing_ifs_hour': ({},{'minutes':8,'weak':'hour'}, True,False),
 'complete_then_later_missing_table': ({},{'minutes':8,'weak':'table'}, True,False),
 'complete_then_later_missing_base_chart': ({},{'minutes':8,'weak':'chart'}, True,False),
 'complete_then_later_local_missing_ifs_hour': ({},{'minutes':8,'weak':'hour','hosted':False},True,False),
 'newer_partial_then_earlier_qualified_local': ({'minutes':8,'weak':'table'},{'hosted':False},False,True),
 'newer_partial_then_earlier_complete': ({'minutes':8,'weak':'hour'},{},True,True),
 'complete_then_later_complete_without_optional_companions': ({},{'minutes':8,'weak':'companions'},True,True),
 'two_partial_hosted_preserve_legacy': ({'minutes':8,'weak':'table'},{'weak':'hour'},True,True),
 'complete_then_older_complete': ({'minutes':8},{},True,False),
 'complete_then_same_collection_correction': ({},{},True,True),
 'complete_then_new_day_partial': ({},{'day_delta':1,'weak':'table'},True,True),
 'new_day_then_previous_day': ({'day_delta':1},{},False,False),
 'no_latest_first_partial': (None,{'weak':'hour'},True,True),
}
rows={}
with tempfile.TemporaryDirectory(dir=here) as tmp:
 for name,(prior,incoming,old_want,new_want) in cases.items():
    rows[name]={}
    for arm,want in [('baseline',old_want),('candidate',new_want)]:
        root=Path(tmp)/name/arm; root.mkdir(parents=True)
        wk=root/'wk'; wk.mkdir(); bare=root/'remote.git'
        def git(*args):
            return call(['git',*args],wk)
        git('init','-q','-b','main')
        git('config','user.name','Replay')
        git('config','user.email','fixture@example.invalid')
        git('commit','-qm','seed','--allow-empty')
        call(['git','init','-q','--bare',bare])
        git('remote','add','origin',str(bare))
        def head():
            h=git('ls-remote','--heads','origin','refs/heads/data')
            return h.split()[0] if h else None
        def publish(output):
            return call([sys.executable,here/(arm+'.py'),'--output',output],wk)
        if prior is not None:
            prepare(root/'prior',**prior); publish(root/'prior')
        before=head()
        expected=prepare(root/'incoming',**incoming)
        outcome=publish(root/'incoming')
        after=head()
        actual=before!=after
        assert actual==want,(name,arm,outcome,before,after)
        git('fetch','--quiet','origin','refs/heads/data')
        got=json.loads(git('cat-file','blob',after+':latest/manifest.json'))
        if actual:
            assert got['collection_utc']==expected['collection_utc']
        else:
            assert before==after
        rows[name][arm]={'latest_changed':actual,'decision':(
            json.loads(outcome).get('decision','published') if outcome.startswith('{') else (
            'older_edition' if 'latest is already dated' in outcome else 'older_same_edition_collection'))}
 # Change the bare remote ref just after Git advertises its old value.
 root=Path(tmp)/'race'; root.mkdir()
 wk=root/'wk'; wk.mkdir(); bare=root/'remote.git'
 def git(*args):
     return call(['git',*args],wk)
 git('init','-q','-b','main')
 git('config','user.name','Race fixture')
 git('config','user.email','fixture@example.invalid')
 git('commit','-qm','seed','--allow-empty')
 call(['git','init','-q','--bare',bare])
 git('remote','add','origin',str(bare))
 def candidate(output):
     return [sys.executable,here/'candidate.py','--output',output]
 prepare(root/'prior'); call(candidate(root/'prior'),wk)
 old=git('ls-remote','origin','refs/heads/data').split()[0]
 git('fetch','--quiet','origin','refs/heads/data')
 git('checkout','-q','--detach',old)
 git('commit','-qm','Simultaneous remote writer','--allow-empty')
 competitor=git('rev-parse','HEAD')
 git('push','-q','origin','HEAD:refs/heads/race-fixture')
 hook=wk/'.git/hooks/pre-push'
 hook.write_text("#!/bin/sh\n" + f"git --git-dir='{bare}' update-ref refs/heads/data '{competitor}' '{old}'\n")
 hook.chmod(0o700)
 prepare(root/'incoming',minutes=8)
 rejected=subprocess.run([str(x) for x in candidate(root/'incoming')], cwd=wk,
                         env=env,text=True,capture_output=True)
 after=git('ls-remote','origin','refs/heads/data').split()[0]
 assert rejected.returncode and "CalledProcessError" in rejected.stderr and after==competitor
 assert len(git('worktree','list','--porcelain').split('worktree '))==2
 rows['concurrent_ref_advance']={'candidate_push_rejected':True,
    'competing_commit_preserved':True,'temporary_worktree_cleaned':True}
print(json.dumps(rows,indent=2))
