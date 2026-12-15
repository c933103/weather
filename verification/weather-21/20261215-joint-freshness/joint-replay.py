"""Use genuine CLI entrypoints over file-only origins with simulated deliveries."""
from contextlib import contextmanager
root_code=__import__('pathlib').Path(__file__).resolve().parent
# Only the deterministic preparation functions of the retained publisher replay.
inherited=(root_code/'replay-parent.py').read_text().split('\ncases = {',1)[0]
exec(compile(inherited, str(root_code/'replay-parent.py'), 'exec'), globals())
import read_bundle

def test_case(dir,name, publisher, guard, pri, inc, with_reader=False):
    home=dir/name/publisher;home.mkdir(parents=True)
    wk=home/'wk'; wk.mkdir(); bare=home/'origin.git'
    def git(*a):
        return call(['git',*a],wk)
    git('init','-q','-b','main');git('config','user.name','Paired replay')
    git('config','user.email','fixture@example.invalid');git('commit','-qm','seed','--allow-empty')
    call(['git','init','-q','--bare',bare]);git('remote','add','origin',str(bare))
    def get_head():
        return git('ls-remote','--heads','origin','refs/heads/data').split()[0]
    def seeded(params,path):
        return prepare(home/path,**params)
    def pub(path):
        return call([sys.executable,here/(publisher+'.py'),'--output',home/path],wk)
    def inspect_guard():
        out=home/'decision';out.unlink(missing_ok=True)
        cfg={**env,'GITHUB_OUTPUT':str(out)}
        p=subprocess.run([sys.executable,str(here/(guard+'.py')),'--schedule','5 20 * * *',
            '--created-at','2026-12-14T20:06:30Z'],cwd=wk,env=cfg,check=True,
            capture_output=True,text=True)
        target,status=out.read_text().splitlines()
        assert target=='target_date_jst=2026-12-15'
        return ('collect' if status=='proceed=true' else 'skip',
          next((reason for reason in ('COLLECTION_TOO_EARLY_FOR_REPORT','INCOMPLETE_REPORT_CORE')
                if reason in p.stdout),None))
    def reader(head=None):
        head=head or get_head()
        git('fetch','--quiet','origin','refs/heads/data')
        def loader(url,expected_size=None):
            if not url.startswith('fixture:///'):raise AssertionError(url)
            p=subprocess.run(['git','cat-file','blob',head+':'+url.removeprefix('fixture:///')],
              cwd=wk,env=env,check=True,capture_output=True)
            return p.stdout
        with mock_reader(loader):
            try:
                snapshot,outputs=read_bundle.read_canonical(head,'fixture:///','2026-12-15',
                    datetime.fromisoformat('2026-12-14T21:00:00+00:00'),3)
            except ValueError as e:
                return str(e).split(':')[0]
            return f'accepted:{len(outputs)}'
    seeded(pri,'anchor');pub('anchor')
    before=get_head()
    start_decision=inspect_guard()
    before_reader=reader() if with_reader else None
    seeded(inc,'incoming');pub('incoming')
    final=get_head()
    after_decision=inspect_guard()
    after_reader=reader() if with_reader else None
    return {'ref_changed':final!=before,'guard_before':start_decision,'guard_after':after_decision,
            **({'reader_before':before_reader,'reader_after':after_reader,'reader_at_retained_previous_commit':reader(before)} if with_reader else {})}

@contextmanager
def mock_reader(fn):
    old=read_bundle.get_bytes
    read_bundle.get_bytes=fn
    try:
        yield
    finally:
        read_bundle.get_bytes=old

# At 06:00 the last usable 03:00 (18:00 UTC) is inclusive. The fixture
# initial timestamp is 05:07:04.268474 JST. All moves are synthetic.
cases={
  'usable_full_precedes_partial': ({'minutes':-10},{'minutes':0,'weak':'hour'},False),
  'usable_partial_repaired_by_full': ({'minutes':-10,'weak':'hour'},{},False),
  'stale_complete_precedes_fresh_partial': ({'minutes':-137.1},{'minutes':0,'weak':'hour'},False),
  'inclusive_age_boundary_still_protected': ({'minutes':-127,'fine_seconds':-4.268474},{'weak':'hour'},False),
  'next_second_too_early_not_protected': ({'minutes':-127,'fine_seconds':-5.268474},{'weak':'hour'},False),
  'followup_after_cutoff': ({'minutes':-10},{'minutes':60},True),
  'collection_in_window_but_prepared_late': ({'minutes':-10},
      {'prepared_override':'2026-12-14T21:20:00+00:00'},True),
}
arms=('publisher-exact','publisher-previous','publisher-refined')
rows={}
with tempfile.TemporaryDirectory(dir=here) as temp:
 for name,(p,c,read) in cases.items():
   rows[name]={arm:test_case(Path(temp),name,arm,'guard-exact' if arm=='publisher-exact' else
       'backup_guard',p,c,read) for arm in arms}
for name in ('stale_complete_precedes_fresh_partial','next_second_too_early_not_protected'):
 a,b,c=map(rows[name].get,arms)
 assert b['ref_changed'] is False and c['ref_changed'] is True,(name,b,c)
 assert b['guard_before']==b['guard_after']==('collect','COLLECTION_TOO_EARLY_FOR_REPORT')
 assert c['guard_after']==('collect','INCOMPLETE_REPORT_CORE')
_,b,c=map(rows['inclusive_age_boundary_still_protected'].get,arms)
assert b['ref_changed'] is c['ref_changed'] is False and c['guard_after']==('skip',None)
_,b,c=map(rows['usable_full_precedes_partial'].get,arms)
assert b['ref_changed'] is c['ref_changed'] is False
a,b,c=map(rows['usable_partial_repaired_by_full'].get,arms)
assert a['guard_before']==('skip',None) and b['guard_before']==c['guard_before']==('collect','INCOMPLETE_REPORT_CORE')
assert b['ref_changed'] and c['ref_changed'] and c['guard_after']==('skip',None)
for timing in rows["followup_after_cutoff"].values():
    assert timing["reader_before"]=="accepted:10" and timing["reader_after"]=="STALE_OR_FUTURE_COLLECTION",timing
    assert timing["guard_after"]==("skip",None) and timing["ref_changed"],timing
    assert timing["reader_at_retained_previous_commit"]=="accepted:10"
for late_preparation in rows["collection_in_window_but_prepared_late"].values():
    assert late_preparation['reader_after']=="accepted:10" and late_preparation['ref_changed']
print(json.dumps(rows,indent=2))
