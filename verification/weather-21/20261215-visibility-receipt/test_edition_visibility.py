from base64 import b64decode
from datetime import timedelta
from pathlib import Path
from subprocess import run
from tempfile import TemporaryDirectory
import json
import os
import unittest

from collect import CITIES, MANIFEST_SCHEMA
import read_bundle as old
from edition_visibility import edition_cutoff, digest, observe, select

DAY = "2030-02-02"
CUTOFF = edition_cutoff(DAY)
PNG = b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9Y7W40sAAAAASUVORK5CYII=")


def encode(o):
    return json.dumps(o, sort_keys=True, separators=(",", ":")).encode()


def entry(path, blob):
    return dict(path=path, bytes=len(blob), sha256=digest(blob))


def qualifies(bundle, files):
    # This is only a fixture rule, not a proposed production readiness policy.
    expected = {"chart", "table1", "table2", "table3", "table4"}
    return bundle["quality"]["core_24h_ready"] and {k for k, *_ in files} == expected


class Visibility(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.repo = self.root / "git"
        self.repo.mkdir()
        self.snapshots = self.root / "snapshot"
        self.snapshots.mkdir()
        self.env = dict(os.environ, GIT_AUTHOR_NAME="Fixture", GIT_AUTHOR_EMAIL="fixture@example.invalid",
                        GIT_COMMITTER_NAME="Fixture", GIT_COMMITTER_EMAIL="fixture@example.invalid",
                        GIT_AUTHOR_DATE="2029-01-01T00:00:00Z", GIT_COMMITTER_DATE="2029-01-01T00:00:00Z")
        self.git("init", "-q", "-b", "data")
        self.timely, self.sha = self.put(-53, -51)
        self.receipt = self.observe(self.timely, self.sha, -49)

    def git(self, *args):
        return run(["git", "-c", "commit.gpgsign=false", *args], cwd=self.repo, env=self.env,
                   capture_output=True, check=True).stdout

    def put(self, collect_minutes, prep_minutes, ready=True, other=False, date_override=DAY):
        to = lambda n: (CUTOFF+timedelta(minutes=n)).isoformat()
        tree = {f"latest/{key}.json":encode({"key":key,"temp":8}) for key in CITIES}
        tree["latest/official.json"]=encode({"official":"separate from numerical readiness"})
        products = {}
        for k in range(1,5):
            path = f"latest/table{k}.md"
            tree[path] = (f"synthetic table {k} for {collect_minutes}\n").encode()
            products[f"table{k}"] = entry(path, tree[path])
        tree["latest/chart.png"] = PNG
        products["chart"] = entry("latest/chart.png", PNG)
        products["chart_ready"] = True
        products["prepared_at_utc"] = to(prep_minutes)
        m = {"schema":MANIFEST_SCHEMA, "target_date_jst":date_override,
             "collection_utc":to(collect_minutes), "window_start_utc":to(0),
             "window_end_utc":to(1440), "long_end_utc":to(23040), "chart_end_utc":to(19200),
             "collector_commit":"a"*40, "workflow_run_id":None,
             "quality":{"ready":False,"core_24h_ready":ready},
             "files":{p.split("/")[-1].removesuffix(".json"):entry(p,b)
                      for p,b in tree.items() if p.endswith(".json")}, "products":products}
        tree["latest/manifest.json"]=encode(m)
        if other:
            tree["unrelated.txt"] = b"unrelated branch update\n"
        for p,b in tree.items():
            d=self.repo/p
            d.parent.mkdir(exist_ok=True)
            d.write_bytes(b)
        self.git("add",".")
        self.git("commit","-qm",f"fixture {collect_minutes}:{prep_minutes}:{ready}:{other}")
        commit=self.git("rev-parse","HEAD").decode().strip()
        for p in tree:
            d=self.snapshots/commit/p
            d.parent.mkdir(parents=True,exist_ok=True)
            d.write_bytes(self.git("show",f"{commit}:{p}"))
        return commit, digest(tree["latest/manifest.json"])

    def observe(self, commit, sha, lag, **kw):
        return observe(DAY,commit,sha,self.snapshots.as_uri(),now=lambda:CUTOFF+timedelta(minutes=lag),**kw)

    def pick(self, rows):
        return select(DAY,rows,self.snapshots.as_uri(),qualifies=qualifies)[0]["data_commit"]

    def test_existing_reader_accepts_late_preparation_but_observer_rejects(self):
        commit, sha=self.put(-45,3)
        self.assertEqual(old.read_canonical(commit,(self.snapshots/commit).as_uri()+"/",DAY,CUTOFF,3)[0]["data_commit"],commit)
        with self.assertRaisesRegex(ValueError,"outside"):
            self.observe(commit,sha,4)
        self.assertEqual(self.pick([self.receipt]),self.timely)

    def test_old_git_timestamp_does_not_qualify_late_visibility(self):
        commit, sha=self.put(-44,-41)
        self.assertTrue(self.git("show","-s","--format=%cI",commit).startswith(b"2029-01-01"))
        with self.assertRaisesRegex(ValueError,"outside"):
            self.observe(commit,sha,1)

    def test_late_head_does_not_eclipse_prior_receipt(self):
        late, sha=self.put(7,9)
        self.assertEqual(self.git("rev-parse","data").decode().strip(),late)
        with self.assertRaisesRegex(ValueError,"outside"):
            self.observe(late,sha,10)
        self.assertEqual(self.pick([self.receipt]),self.timely)

    def test_unrelated_head_change_does_not_replace_original(self):
        new,sha=self.put(-53,-51,other=True)
        self.assertEqual(self.sha,sha)
        self.assertNotEqual(new,self.timely)
        self.assertEqual(self.pick([self.receipt]),self.timely)

    def test_missing_or_corrupt_leaf_fails_before_observation(self):
        c,h=self.put(-40,-39)
        p=self.snapshots/c/"latest"/"table3.md"
        p.write_bytes(b"wrong bytes")
        with self.assertRaisesRegex(ValueError,"CHECKSUM_MISMATCH"):
            self.observe(c,h,-33)

    def test_last_product_read_crosses_cutoff(self):
        c,h=self.put(-40,-38)
        times=[-1]
        def read(url, expected_size=None):
            if not url.endswith("/manifest.json"):
                times[0]=1
            return old.get_bytes(url,expected_size)
        with self.assertRaisesRegex(ValueError,"outside"):
            observe(DAY,c,h,self.snapshots.as_uri(),read=read,
                    now=lambda:CUTOFF+timedelta(minutes=times[0]))

    def test_cutoff_exact_is_allowed(self):
        c,h=self.put(-40,0)
        self.assertEqual(self.pick([self.receipt,self.observe(c,h,0)]),c)

    def test_wrong_date_rejected(self):
        c,h=self.put(-43,-42,date_override="2030-02-01")
        with self.assertRaisesRegex(ValueError,"WRONG_REPORT_DATE"):
            self.observe(c,h,-41)

    def test_wrong_digest_rejected_even_when_source_reachable(self):
        with self.assertRaisesRegex(ValueError,"digest mismatch"):
            self.observe(self.timely,"f"*64,-44)

    def test_later_partial_and_missing_receipt_fields_do_not_eclipse(self):
        c,h=self.put(-30,-29,ready=False)
        rows=[None, {}, self.observe(c,h,-28), self.receipt]
        self.assertEqual(self.pick(rows),self.timely)

    def test_corruption_after_observation_tries_prior_verified_candidate(self):
        c,h=self.put(-40,-37)
        newer=self.observe(c,h,-35)
        (self.snapshots/c/"latest"/"chart.png").write_bytes(b"broken")
        self.assertEqual(self.pick([newer,self.receipt]),self.timely)

    def test_newer_good_time_wins_independent_of_receipt_order(self):
        c,h=self.put(-40,-35)
        newer=self.observe(c,h,-34)
        self.assertEqual(self.pick([newer,self.receipt]),c)
        self.assertEqual(self.pick([self.receipt,newer]),c)

    def test_receipts_pin_digest_and_ignore_conflicting_edit(self):
        c,h=self.put(-40,-35)
        newer=self.observe(c,h,-32)
        bad=dict(newer,prepared_utc=self.receipt["prepared_utc"])
        self.assertEqual(self.pick([bad,self.receipt]),self.timely)
        bad_hash=dict(newer,manifest_sha256="f"*64)
        self.assertEqual(self.pick([bad_hash,self.receipt]),self.timely)

    def test_three_hour_lower_boundary_is_inclusive(self):
        c,h=self.put(-180,-177)
        self.assertEqual(self.pick([self.observe(c,h,-176)]),c)
        stale,h=self.put(-181,-175)
        with self.assertRaisesRegex(ValueError,"outside"):
            self.observe(stale,h,-174)

    def test_no_receipts_no_guess_from_moving_tip(self):
        with self.assertRaisesRegex(ValueError,"no independently"):
            self.pick([])


if __name__ == "__main__":
    unittest.main(verbosity=2)
