from datetime import timedelta
from pathlib import Path
import shutil
import subprocess

import test_published_guard_core as guard
from test_edition_visibility import encode, entry
import json


class HostedPublisher(guard.ActualGuard):
    # These guard fixtures are already run in test_published_guard_core.
    test_byte_valid_but_numerically_incomplete_bundle_does_not_suppress_backup = None
    test_optional_source_incomplete_alone_does_not_suppress_usable_numerical_bundle = None
    test_unknown_core_quality_is_not_proof_of_completion = None

    def candidate_output(self, *, ready):
        folder=self.root/"output"
        folder.mkdir()
        latest=self.checkout/"latest"
        shutil.copytree(latest,folder/"latest")
        mpath=folder/"latest"/"manifest.json"
        cpath=folder/"latest"/"calculated.json"
        m=json.loads(mpath.read_text())
        c=json.loads(cpath.read_text())
        for obj in (m,c):
            obj["collection_utc"]=(guard.START-timedelta(minutes=40)).isoformat()
            obj["workflow_run_id"]="43"
        m["quality"]["core_24h_ready"]=ready
        m["products"]["prepared_at_utc"]=(guard.START-timedelta(minutes=38)).isoformat()
        b=encode(c)
        cpath.write_bytes(b)
        m["files"]["calculated"]=entry("latest/calculated.json",b)
        mpath.write_bytes(encode(m))
        return folder

    def publish(self,path,output):
        run=subprocess.run(["python",str(Path(__file__).with_name(path)),"--output",str(output)],
                     cwd=self.checkout,check=True,capture_output=True,text=True)
        self.git("fetch","origin","refs/heads/data")
        return json.loads(self.git("show","FETCH_HEAD:latest/manifest.json")),run.stdout

    def test_exact_hosted_publisher_can_replace_usable_core_with_partial(self):
        self.write_bundle(True)
        output=self.candidate_output(ready=False)
        result,_=self.publish("publish_data.py",output)
        self.assertEqual(result["workflow_run_id"],"43")
        self.assertFalse(result["quality"]["core_24h_ready"])

    def test_probe_preserves_intact_earlier_core(self):
        self.write_bundle(True)
        output=self.candidate_output(ready=False)
        result,message=self.publish("publisher_downgrade_candidate.py",output)
        self.assertIn("Keeping verified core data",message)
        self.assertEqual(result["workflow_run_id"],"42")
        self.assertTrue(result["quality"]["core_24h_ready"])

    def test_probe_allows_new_core_to_replace_partial(self):
        self.write_bundle(False)
        output=self.candidate_output(ready=True)
        result,_=self.publish("publisher_downgrade_candidate.py",output)
        self.assertEqual(result["workflow_run_id"],"43")
        self.assertTrue(result["quality"]["core_24h_ready"])

    def test_probe_does_not_protect_checksum_failed_earlier_core(self):
        self.write_bundle(True)
        output=self.candidate_output(ready=False)
        (self.checkout/"latest"/"chart.png").write_bytes(b"stale damaged chart")
        self.git("add","latest")
        self.git("commit","-qm","Corrupt earlier picture in fixture")
        self.git("push","origin","HEAD:refs/heads/data")
        result,_=self.publish("publisher_downgrade_candidate.py",output)
        self.assertEqual(result["workflow_run_id"],"43")
        self.assertFalse(result["quality"]["core_24h_ready"])
