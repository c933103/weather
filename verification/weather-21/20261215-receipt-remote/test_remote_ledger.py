from subprocess import CalledProcessError, CompletedProcess
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

import test_edition_visibility as fixture
from receipt_ledger import Ledger
from remote_ledger import RemoteLedger, RemoteLedgerError

REF="refs/heads/verified-editions"

class RemotePublication(unittest.TestCase):
    def setUp(self):
        self.f=fixture.Visibility()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.base=Path(self.f.tmp.name)
        self.src=Ledger(self.f.repo)
        self.dest=self.base/"protected.git"
        self.dest.mkdir()
        admin=Ledger(self.dest)
        admin.git("init","--bare")
        admin.git("config","receive.denyNonFastForwards","true")
        admin.git("config","receive.denyDeletes","true")
        self.admin=admin
        self.url=self.dest.as_uri()
        self.src.git("config","user.name","Fixture")
        self.src.git("config","user.email","fixture@example.invalid")
        self.anchor=Ledger(self.f.repo).append(self.f.receipt)
        self.src.git("push",self.url,self.anchor+":"+REF)
        self.c0=self.f.receipt
        t,d=self.f.put(-40,-38)
        self.c1=self.f.observe(t,d,-35)
        t,d=self.f.put(-30,-28)
        self.c2=self.f.observe(t,d,-25)
        self.a=self.client("collector")
        self.b=self.client("fallback")

    def client(self, name, remote_url=None):
        work=self.base/name
        work.mkdir()
        l=Ledger(work)
        l.git("init","--quiet","-b","local")
        l.git("config","user.name","Fixture")
        l.git("config","user.email","fixture@example.invalid")
        return RemoteLedger(work,remote_url or self.url,ledger_ref=REF,anchor=self.anchor)

    def test_natural_remote_push_race_keeps_both_records(self):
        pre=[]
        a=self.a.publish(self.c1, before_push=lambda n,p: pre.append(self.b.publish(self.c2)) if n==1 else None)
        b,=pre
        self.assertEqual(a.attempts,2)
        self.assertTrue(a.push_ack and b.push_ack)
        reader=self.client("reader")
        picked=reader.checked_tip()
        self.assertEqual(picked,a.tip)
        self.assertEqual(reader.repo.git("rev-parse",picked+"^").stdout.decode().strip(),b.tip)
        self.assertCountEqual(reader.repo.rows(fixture.DAY,picked),[self.c0,self.c1,self.c2])
        self.assertEqual(self.f.pick(reader.repo.rows(fixture.DAY,picked)),self.c2["commit"])

    def test_lost_acknowledgement_reconciles_without_second_push(self):
        pushes=[]
        actual=self.a.repo.git
        def lost_ack(*args,**kw):
            receipt=actual(*args,**kw)
            if args[0]=="push":
                self.assertEqual(receipt.returncode,0)
                pushes.append(args)
                return CompletedProcess(receipt.args,1,b"",b"fixture dropped acknowledgement")
            return receipt
        with patch.object(self.a.repo,"git",side_effect=lost_ack):
            result=self.a.publish(self.c1)
        self.assertEqual(len(pushes),1)
        self.assertTrue(result.tip==result.candidate==self.b.checked_tip())
        self.assertFalse(result.push_ack)
        self.assertCountEqual(self.b.repo.rows(fixture.DAY,result.tip),[self.c0,self.c1])

    def test_replayed_observation_does_not_push_again(self):
        a=self.a.publish(self.c1)
        b=self.b.publish(self.c1)
        self.assertEqual(a.tip,b.tip)
        self.assertFalse(b.push_ack)
        self.assertEqual(b.attempts,1)

    def test_server_rejection_without_commit_motion_is_not_success(self):
        hook=self.dest/"hooks"/"pre-receive"
        hook.write_text("#!/bin/sh\nexit 1\n")
        hook.chmod(0o700)
        with self.assertRaisesRegex(RemoteLedgerError,"failed with no remote branch progress"):
            self.a.publish(self.c1)
        self.assertEqual(self.b.checked_tip(),self.anchor)

    def test_linear_remote_checkpoint_rejects_empty_unverified_commit(self):
        tree=self.src.git("rev-parse",self.anchor+"^{tree}").stdout.decode().strip()
        bad=self.src.git("commit-tree",tree,"-p",self.anchor,"-m","empty test control").stdout.decode().strip()
        self.src.git("push",self.url,bad+":"+REF)
        with self.assertRaisesRegex(RemoteLedgerError,"more than append"):
            self.a.checked_tip()

    def test_remote_denies_history_regression_or_delete(self):
        a=self.a.publish(self.c1)
        with self.assertRaises(CalledProcessError):
            self.src.git("push","--force",self.url,self.anchor+":"+REF)
        with self.assertRaises(CalledProcessError):
            self.src.git("push",self.url,":"+REF)
        self.assertEqual(self.b.checked_tip(),a.tip)

    def test_missing_remote_branch_is_not_empty_or_unchanged(self):
        missing=self.base/"absent.git";missing.mkdir()
        l=Ledger(missing);l.git("init","--bare")
        reader=self.client("empty-reader",missing.as_uri())
        with self.assertRaises(CalledProcessError):
            reader.checked_tip()

    def test_new_remote_append_stays_visible_when_later_candidate_partial(self):
        self.a.publish(self.c1)
        new,sha=self.f.put(-25,-24,ready=False)
        self.b.publish(self.f.observe(new,sha,-23))
        reader=self.client("late-reader")
        self.assertEqual(self.f.pick(reader.repo.rows(fixture.DAY,reader.checked_tip())),self.c1["commit"])

    def test_uses_recent_pinned_checkpoint_when_depth_budget_would_expire(self):
        a=self.a.publish(self.c1)
        b=self.b.publish(self.c2)
        with self.assertRaisesRegex(RemoteLedgerError,"checkpoint too far"):
            self.a.checked_tip(max_steps=1)
        self.assertEqual(self.a.checked_tip(a.tip,max_steps=1),b.tip)

if __name__=="__main__":
    unittest.main()
