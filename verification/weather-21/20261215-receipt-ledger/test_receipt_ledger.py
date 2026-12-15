from datetime import timedelta
import unittest
import test_edition_visibility as fixtures
from test_edition_visibility import DAY, CUTOFF
from receipt_ledger import Ledger, GENESIS

class ReceiptLedger(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.Visibility()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.f.git("config","user.name","Fixture")
        self.f.git("config","user.email","fixture@example.invalid")
        self.l = Ledger(self.f.repo)
        self.c1 = self.f.receipt
        fresh, sha = self.f.put(-40,-38)
        self.c2 = self.f.observe(fresh,sha,-36)

    def test_initial_write_and_repeat_are_idempotent(self):
        self.assertEqual(self.l.tip(), GENESIS)
        self.assertEqual(self.l.rows(DAY,GENESIS),[])
        first = self.l.append(self.c1)
        self.assertEqual(self.l.append(self.c1), first)
        self.assertEqual(self.l.rows(DAY,first), [self.c1])

    def test_interleaved_first_writers_preserve_both_and_pinned_history(self):
        race = []
        def concurrent(attempt, parent):
            if attempt == 0:
                self.assertEqual(parent,GENESIS)
                race.append(self.l.append(self.c1))
        head = self.l.append(self.c2,before_cas=concurrent)
        self.assertEqual(self.l.tip(),head)
        self.assertCountEqual(self.l.rows(DAY,head),[self.c1,self.c2])
        self.assertEqual(self.l.rows(DAY,race[0]),[self.c1])
        self.assertEqual(self.f.pick(self.l.rows(DAY,head)),self.c2["commit"])

    def test_later_incomplete_data_does_not_replace_qualified_receipt(self):
        older = self.l.append(self.c1)
        partial, sha = self.f.put(-30,-28,ready=False)
        self.l.append(self.f.observe(partial,sha,-26))
        self.assertEqual(self.f.pick(self.l.rows(DAY,self.l.tip())),self.c1["commit"])
        self.assertEqual(self.l.rows(DAY,older),[self.c1])

    def test_leaves_are_day_scoped(self):
        self.l.append(self.c1)
        self.assertEqual(self.l.rows("2030-02-01",self.l.tip()),[])
        with self.assertRaises(ValueError):
            self.l.rows("../2030-02-02",self.l.tip())

    def test_candidate_must_equal_captured_authorized_tip(self):
        self.assertEqual(self.l.observe_from_data_tip(self.c2["commit"],self.c2["commit"],lambda: self.c2),self.c2)
        for tip, candidate in ((self.c2, self.c1), (self.c1, self.c2)):
            with self.assertRaisesRegex(ValueError,"not the captured"):
                self.l.observe_from_data_tip(tip["commit"],candidate["commit"],lambda: self.fail("must not call observer"))
        with self.assertRaisesRegex(ValueError,"different commit"):
            self.l.observe_from_data_tip(self.c2["commit"],self.c2["commit"],lambda: self.c1)

    def test_late_observation_rejected_before_any_commit(self):
        late = dict(self.c1, observed_utc=(CUTOFF+timedelta(seconds=1)).isoformat())
        with self.assertRaises(ValueError):
            self.l.append(late)
        self.assertEqual(self.l.tip(),GENESIS)

    def test_race_with_same_row_does_not_duplicate(self):
        existing = []
        self.assertEqual(self.l.append(self.c1,before_cas=lambda i,p:existing.append(self.l.append(self.c1))),
                         existing[0])
        self.assertEqual(self.l.rows(DAY,self.l.tip()),[self.c1])

if __name__ == "__main__":
    unittest.main()
