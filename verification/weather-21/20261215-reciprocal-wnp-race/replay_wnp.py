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

FIXTURE = Path(__file__).resolve().parent
REAL_GIT = shutil.which('git')
FILES = ('wnp-watch/latest.json', 'wnp-watch/latest.json.gz')
RAW = 'output/wnp-watch/evidence.json'
BASE = '35375bd3b385dfe4e7e249d1978ec35dcdcd85bf'


def blob_sha(path):
    data = path.read_bytes()
    return hashlib.sha1(f'blob {len(data)}\0'.encode() + data).hexdigest()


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


class BothWriters(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.remote = self.root/'remote.git'
        self.collector = self.root/'collector'
        self.peer = self.root/'peer'
        self.worktree = self.root/'wnp-publish'
        self.archive = self.root/'evidence-artifact-simulation.json'
        self.assertEqual(blob_sha(FIXTURE/'workflow.yaml'), 'e45bbcd1bfb47ad4e48f063871c0837dfa5de208')
        self.assertEqual(blob_sha(FIXTURE/'wnp_watch_handoff.py'), '6819c694a3d0e8639491858fd207e7da4b6928b4')
        git(self.root, 'init', '--bare', str(self.remote))
        git(self.root, 'init', '--initial-branch=data', str(self.peer))
        git(self.peer, 'remote', 'add', 'origin', str(self.remote))
        latest = self.peer/'latest'
        latest.mkdir()
        (latest/'manifest.json').write_text('forecast-before')
        write_and_pack(self.peer, test_input(10), FIXTURE/'wnp_watch_handoff.py', BASE, 10, 1)
        self.initial = commit(self.peer, 'Prior forecast and WNP pair')
        git(self.peer, 'push', 'origin', 'HEAD:refs/heads/data')
        git(self.root, 'init', str(self.collector))
        git(self.collector, 'remote', 'add', 'origin', str(self.remote))
        scripts = self.collector/'scripts'
        scripts.mkdir()
        shutil.copyfile(FIXTURE/'wnp_watch_handoff.py', scripts/'wnp_watch_handoff.py')
        self.checkout = commit(self.collector, 'Pinned packer fixture checkout')
        raw = self.collector/RAW
        raw.parent.mkdir(parents=True)
        raw.write_text(json.dumps(test_input(20)), encoding='utf-8')
        shutil.copyfile(raw, self.archive)
        text = (FIXTURE/'workflow.yaml').read_text().split('      - name: Publish a distinct watch-source snapshot on data branch\n', 1)[1]
        self.shell = '\n'.join(line[10:] for line in text.splitlines()[1:]).replace(
            '/tmp/wnp-publish', str(self.worktree))
        self.assertTrue(self.shell.endswith('git push origin HEAD:refs/heads/data'))

    def run_original(self, contender=None):
        env = receipt_env(self.checkout, 20, 2)
        if contender is not None:
            if contender == 'forecast':
                (self.peer/'latest/manifest.json').write_text('forecast-after')
                marker = self.peer/'recovery'/'2026-12-15'
                marker.mkdir(parents=True)
                (marker/'receipt.json').write_text('native fallback receipt')
            elif contender == 'wnp':
                write_and_pack(self.peer, test_input(30), FIXTURE/'wnp_watch_handoff.py', BASE, 30, 1)
            self.winner = commit(self.peer, 'Concurrent ' + contender)
            # A separate ordinary client advances the ref just before the exact
            # publishing shell's final push. All earlier shell lines are intact.
            self.shell = self.shell[:-len('git push origin HEAD:refs/heads/data')] + (
                f'"{REAL_GIT}" -C "{self.peer}" push origin HEAD:refs/heads/data\n'
                'git push origin HEAD:refs/heads/data')
        return run(['bash', '-euo', 'pipefail', '-c', self.shell], self.collector,
                   env=env, check=False)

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

    def retry_probe(self):
        """One replay, not a change to the hosted workflow."""
        prepared = git(self.worktree, 'rev-parse', 'HEAD')
        parent = git(self.worktree, 'rev-parse', 'HEAD^')
        paths = git(self.worktree, 'diff', '--name-only', parent, prepared).splitlines()
        self.assertEqual(paths, list(FILES))
        git(self.collector, 'fetch', 'origin', 'data')
        observed = git(self.collector, 'rev-parse', 'origin/data')
        if run([REAL_GIT, 'merge-base', '--is-ancestor', parent, observed],
               self.collector, check=False).returncode != 0:
            return 'not published: forward ancestry not verified'
        old = git(self.collector, 'rev-parse', f'{parent}:wnp-watch')
        new = git(self.collector, 'rev-parse', f'{observed}:wnp-watch')
        if old != new:
            return 'not published: competing WNP pair retained'
        target = self.root/'retry'
        git(self.collector, 'worktree', 'add', '--detach', str(target), observed)
        git(target, 'restore', '--source', prepared, '--staged', '--worktree', '--', *FILES)
        git(target, '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.test',
            'commit', '-C', prepared)
        git(target, 'push', 'origin', 'HEAD:refs/heads/data')
        return 'published'

    def test_original_succeeds_without_contention(self):
        result = self.run_original()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_live_pair(20, 2, expected_data=self.archive.read_bytes())

    def test_original_loses_to_forecast_despite_archived_evidence(self):
        result = self.run_original('forecast')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('fetch first', result.stderr)
        self.assertTrue(self.archive.is_file())
        self.assert_live_pair(10, 1)
        self.assertEqual(self.live('latest/manifest.json'), 'forecast-after')
        self.assertEqual(git(self.root, '--git-dir', str(self.remote),
                             'rev-parse', 'refs/heads/data'), self.winner)

    def test_bounded_replay_preserves_forecast_recovery_and_both_wnp_objects(self):
        result = self.run_original('forecast')
        self.assertIn('fetch first', result.stderr)
        self.assertEqual(self.retry_probe(), 'published')
        self.assert_live_pair(20, 2, expected_data=self.archive.read_bytes())
        self.assertEqual(self.live('latest/manifest.json'), 'forecast-after')
        self.assertEqual(self.live('recovery/2026-12-15/receipt.json'), 'native fallback receipt')
        self.assertEqual(git(self.root, '--git-dir', str(self.remote),
                             'rev-parse', 'refs/heads/data^'), self.winner)

    def test_bounded_replay_cannot_overwrite_newer_wnp_pair(self):
        result = self.run_original('wnp')
        self.assertIn('fetch first', result.stderr)
        self.assertEqual(self.retry_probe(), 'not published: competing WNP pair retained')
        self.assert_live_pair(30, 1)
        self.assertEqual(git(self.root, '--git-dir', str(self.remote),
                             'rev-parse', 'refs/heads/data'), self.winner)


if __name__ == '__main__':
    unittest.main(verbosity=2)
