import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from unittest.mock import patch
import unittest

root = Path(__file__).resolve().parent
sys.path[:0] = [str(root / 'scripts'), str(root / 'tests')]
import publish_data as publisher
from test_backup_publication import DataBranchTests


class PushRetry(DataBranchTests):
    def run_race(self, *, wraps='wnp', roles=('candidate',), reject=False):
        real = publisher.git
        calls = []
        competitor = self.repo.parent / 'separate'
        def invoke(*argv, **kwargs):
            if argv[:1] == ('push',):
                calls.append(argv)
                if len(calls) == 1:
                    if wraps == 'lost':
                        real(*argv, **kwargs)
                        return subprocess.CompletedProcess(argv, 1, '', 'simulated dropped receipt')
                    if reject:
                        return subprocess.CompletedProcess(argv, 1, '', 'simulated permission denial')
                    subprocess.run(['git', 'clone', '-q', '-b', 'data', str(self.remote), str(competitor)], check=True)
                    for role in roles:
                        if role == 'wnp':
                            sibling = competitor / 'wnp-watch' / 'fixture.json'
                            sibling.parent.mkdir(exist_ok=True)
                            sibling.write_text('unrelated publisher receipt')
                        if role == 'latest':
                            shutil.copytree(self.repo.parent/'competing-latest', competitor/'latest', dirs_exist_ok=True)
                    real('add', '.', cwd=competitor)
                    real('-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.test',
                         'commit', '-m', 'Concurrent publisher', cwd=competitor)
                    real('push', 'origin', 'HEAD:refs/heads/data', cwd=competitor)
            return real(*argv, **kwargs)
        before = Path.cwd()
        os.chdir(self.repo)
        try:
            with patch.object(publisher,'git', side_effect=invoke), patch.object(sys,'argv',['publish_data.py','--output',str(self.output)]), contextlib.redirect_stdout(io.StringIO()):
                publisher.main()
        finally:
            os.chdir(before)
        return calls

    def run_id(self):
        return json.loads(self.git('--git-dir',str(self.remote),'show',f'{self.data_head()}:latest/manifest.json'))['workflow_run_id']

    def test_independent_writer_preserved_after_forecast_retry(self):
        self.prepared_core(revision=1)
        self.publish()
        self.prepared_core(revision=3, newer=True)
        calls=self.run_race(roles=('wnp',))
        self.assertEqual(len(calls),2)
        self.assertEqual(self.run_id(),'3')
        self.assertEqual(self.git('--git-dir',str(self.remote),'show',f'{self.data_head()}:wnp-watch/fixture.json'),'unrelated publisher receipt')

    def test_partial_attempt_rechecks_new_complete_winner(self):
        self.prepared_core(revision=1, raw_ready=False)
        self.publish()
        self.prepared_core(revision=2)
        shutil.copytree(self.latest,self.repo.parent/'competing-latest')
        self.prepared_core(revision=3, newer=True, raw_ready=False)
        calls=self.run_race(roles=('latest',))
        self.assertEqual(len(calls),1)
        self.assertEqual(self.run_id(),'2')
        self.assertEqual(json.loads((self.latest/'manifest.json').read_bytes())['workflow_run_id'],'3')

    def test_complete_attempt_cannot_reapply_over_changed_latest(self):
        self.prepared_core(revision=1)
        self.publish()
        self.prepared_core(revision=2)
        shutil.copytree(self.latest,self.repo.parent/'competing-latest')
        self.prepared_core(revision=3, newer=True)
        with contextlib.redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit):
            self.run_race(roles=('latest',))
        self.assertIn('Another publisher changed',err.getvalue())
        self.assertEqual(self.run_id(),'2')

    def test_unrelated_branch_replacement_is_not_a_forward_retry(self):
        self.prepared_core(revision=1)
        self.publish()
        self.prepared_core(revision=3, newer=True)
        real = publisher.git
        calls=[]
        def replace(*argv, **kwargs):
            if argv[:1] == ('push',):
                calls.append(argv)
                # The remote fixture deliberately allows forced ref changes.
                real('push','--force','origin','HEAD:refs/heads/data',cwd=self.repo)
            return real(*argv, **kwargs)
        before = Path.cwd()
        os.chdir(self.repo)
        try:
            with patch.object(publisher,'git',side_effect=replace), patch.object(sys,'argv',['publish_data.py','--output',str(self.output)]), contextlib.redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit):
                publisher.main()
        finally:
            os.chdir(before)
        self.assertIn('advance was not verified',err.getvalue())
        self.assertEqual(len(calls),1)
        self.assertEqual(self.data_head(),self.git('rev-parse','HEAD'))

    def test_lost_ack_is_recovered_without_second_push(self):
        self.prepared_core(revision=1)
        self.publish()
        self.prepared_core(revision=3, newer=True)
        self.assertEqual(len(self.run_race(wraps='lost')),1)
        self.assertEqual(self.run_id(),'3')

    def test_rejection_with_no_observed_commit_does_not_retry(self):
        self.prepared_core(revision=1)
        self.publish()
        before=self.data_head()
        self.prepared_core(revision=3, newer=True)
        with contextlib.redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit):
            self.run_race(reject=True)
        self.assertIn('no safe retry',err.getvalue())
        self.assertEqual(self.data_head(),before)


if __name__=='__main__':
    names = [name for name in vars(PushRetry) if name.startswith('test_')]
    result=unittest.TextTestRunner(verbosity=2).run(unittest.TestSuite(PushRetry(name) for name in names))
    raise SystemExit(not result.wasSuccessful())
