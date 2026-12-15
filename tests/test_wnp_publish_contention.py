from __future__ import annotations

import gzip
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / '.github/workflows/wnp-watch-sources.yml'
PACKER = ROOT / 'scripts/wnp_watch_handoff.py'
REAL_GIT = shutil.which('git')
FILES = ('wnp-watch/latest.json', 'wnp-watch/latest.json.gz')
RAW = 'output/wnp-watch/evidence.json'
BASE = '35375bd3b385dfe4e7e249d1978ec35dcdcd85bf'


def run(args, cwd, check=True, env=None):
    return subprocess.run(args, cwd=cwd, text=True, capture_output=True, check=check, env=env)


def git(cwd, *args, check=True):
    return run([REAL_GIT, *args], cwd, check=check).stdout.strip()


def git_bytes(cwd, *args):
    return subprocess.check_output([REAL_GIT, *args], cwd=cwd)


def commit(repo, msg):
    git(repo, 'add', '.')
    git(repo, '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.test',
        'commit', '-m', msg)
    return git(repo, 'rev-parse', 'HEAD')


def receipt_env(sha, runid, attempt):
    repo = 'c933103/weather'
    return dict(os.environ, GITHUB_REPOSITORY=repo, GITHUB_EVENT_NAME='schedule',
                GITHUB_SHA=sha, GITHUB_RUN_ID=str(runid), GITHUB_RUN_ATTEMPT=str(attempt),
                GITHUB_SERVER_URL='https://github.com',
                GITHUB_WORKFLOW_REF=f'{repo}/.github/workflows/wnp-watch-sources.yml@refs/heads/main')


def test_input(number):
    return dict(schema='wnp-watch-source-handoff/v1',
                collected_at_utc=f'2026-12-14T20:{number:02}:00+00:00',
                assessment_status='not-assessed', regions={},
                jtwc={'status':'not-checked'}, ecmwf={'ifs_cyclone': {}}, observation_number=number)


def write_and_pack(repo, data, packer, sha, runid, attempt):
    src = repo / f'input-{runid}.json'
    src.write_text(json.dumps(data), encoding='utf-8')
    run(['python3', str(packer), '--github-actions', '--source', str(src),
         '--output', str(repo/'wnp-watch')], repo, env=receipt_env(sha, runid, attempt))
    src.unlink()


class WorkflowContention(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.remote = self.root/'remote.git'
        self.collector = self.root/'collector'
        self.peer = self.root/'peer'
        self.worktree = self.root/'wnp-publish'
        self.archive = self.root/'evidence-artifact-simulation.json'
        git(self.root, 'init', '--bare', str(self.remote))
        git(self.root, 'init', '--initial-branch=data', str(self.peer))
        git(self.peer, 'remote', 'add', 'origin', str(self.remote))
        latest = self.peer/'latest'
        latest.mkdir()
        (latest/'manifest.json').write_text('forecast-before')
        write_and_pack(self.peer, test_input(10), PACKER, BASE, 10, 1)
        self.initial = commit(self.peer, 'Prior forecast and WNP pair')
        git(self.peer, 'push', 'origin', 'HEAD:refs/heads/data')
        git(self.root, 'init', str(self.collector))
        git(self.collector, 'remote', 'add', 'origin', str(self.remote))
        scripts = self.collector/'scripts'
        scripts.mkdir()
        shutil.copyfile(PACKER, scripts/'wnp_watch_handoff.py')
        self.checkout = commit(self.collector, 'Pinned packer fixture checkout')
        raw = self.collector/RAW
        raw.parent.mkdir(parents=True)
        raw.write_text(json.dumps(test_input(20)), encoding='utf-8')
        shutil.copyfile(raw, self.archive)
        text = WORKFLOW.read_text().split('      - name: Publish a distinct watch-source snapshot on data branch\n', 1)[1]
        self.shell = '\n'.join(line[10:] for line in text.splitlines()[1:]).replace(
            '/tmp/wnp-publish', str(self.worktree))
    def live(self, path, binary=False):
        args = ('--git-dir', str(self.remote), 'show', f'refs/heads/data:{path}')
        return git_bytes(self.root, *args) if binary else git(self.root, *args)

    def assert_live_pair(self, runid, attempt, *, expected_data=None):
        index = json.loads(self.live(FILES[0]))
        zipped = self.live(FILES[1], binary=True)
        data = gzip.decompress(zipped)
        expected = index['payload']
        self.assertEqual(index['publication']['run_id'], str(runid))
        self.assertEqual(index['publication']['run_attempt'], str(attempt))
        self.assertEqual(index['assessment_status'], 'not-assessed')
        self.assertEqual(hashlib.sha256(data).hexdigest(), expected['sha256'])
        self.assertEqual(hashlib.sha256(zipped).hexdigest(), expected['compressed_sha256'])
        self.assertEqual((len(data), len(zipped)), (expected['uncompressed_bytes'], expected['compressed_bytes']))
        if expected_data is not None:
            self.assertEqual(data, expected_data)

    def competitor(self, kind):
        f = self
        if kind == 'forecast':
            (f.peer/'latest/manifest.json').write_text('forecast-after')
            dated = f.peer/'recovery/2026-12-15'
            dated.mkdir(parents=True)
            (dated/'receipt.json').write_text('native fallback receipt')
        elif kind == 'wnp':
            write_and_pack(f.peer, test_input(30), PACKER, f.checkout, 30, 1)
        return commit(f.peer, kind)

    def collect(self, before='', substitution=None):
        f = self
        script = self.shell.replace('if publish_once "$prepared"', before+'\nif publish_once "$prepared"', 1)
        if substitution:
            old,new = substitution
            self.assertEqual(script.count(old), 1)
            script=script.replace(old,new,1)
        return run(['bash','-euo','pipefail','-c',script],f.collector,check=False,
                   env=receipt_env(f.checkout,20,2))

    def test_no_contention_publishes_exact_evidence(self):
        result = self.collect()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_live_pair(20, 2, expected_data=self.archive.read_bytes())

    def test_unrelated_forecast_race(self):
        f = self
        winner = self.competitor('forecast')
        result=self.collect(f'"{REAL_GIT}" -C "{f.peer}" push origin HEAD:refs/heads/data')
        self.assertEqual(result.returncode,0,result.stderr)
        f.assert_live_pair(20,2,expected_data=f.archive.read_bytes())
        self.assertEqual(f.live('latest/manifest.json'),'forecast-after')
        self.assertEqual(f.live('recovery/2026-12-15/receipt.json'),'native fallback receipt')
        self.assertEqual(git(f.root,'--git-dir',str(f.remote),'rev-parse','refs/heads/data^'),winner)

    def test_keeps_competing_wnp(self):
        f=self
        winner=self.competitor('wnp')
        result=self.collect(f'"{REAL_GIT}" -C "{f.peer}" push origin HEAD:refs/heads/data')
        self.assertEqual(result.returncode,1)
        f.assert_live_pair(30,1)
        self.assertEqual(git(f.root,'--git-dir',str(f.remote),'rev-parse','refs/heads/data'),winner)

    def test_lost_ack_reads_back_without_another_commit(self):
        f=self
        result=self.collect(substitution=('git push origin "${attempt}:refs/heads/data" || true',
                  '( git push origin "${attempt}:refs/heads/data"; exit 1 ) || true'))
        self.assertEqual(result.returncode,0,result.stderr)
        f.assert_live_pair(20,2,expected_data=f.archive.read_bytes())
        self.assertEqual(git(f.root,'--git-dir',str(f.remote),'rev-parse','refs/heads/data^'),f.initial)
        self.assertEqual(result.stdout.count('WNP source handoff verified'),1)

    def test_remote_observation_failure_does_not_blindly_retry(self):
        f=self
        result=self.collect(substitution=('git fetch origin refs/heads/data || return 2','false || return 2'))
        self.assertEqual(result.returncode,1)
        self.assertIn('refusing to retry',result.stderr)
        f.assert_live_pair(20,2,expected_data=f.archive.read_bytes())
        self.assertEqual(git(f.root,'--git-dir',str(f.remote),'rev-parse','refs/heads/data^'),f.initial)


    def test_second_forward_race_does_not_overwrite_later_commit_or_loop(self):
        competitor = self.competitor('forecast')
        old = 'publish_once "$(git rev-parse HEAD)"'
        peer = f'"{REAL_GIT}" -C "{self.peer}"'
        new = (f'echo second > "{self.peer}/latest/second"\n'
               f'{peer} add latest/second\n'
               f'{peer} -c user.name=Fixture -c user.email=fixture@example.test commit -m second\n'
               f'{peer} push origin HEAD:refs/heads/data\n{old}')
        result = self.collect(f'{peer} push origin HEAD:refs/heads/data', (old, new))
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assert_live_pair(10, 1)
        self.assertEqual(self.live('latest/second'), 'second')
        self.assertEqual(git(self.root, '--git-dir', str(self.remote), 'rev-parse', 'refs/heads/data^'), competitor)


if __name__ == '__main__':
    unittest.main(verbosity=2)
