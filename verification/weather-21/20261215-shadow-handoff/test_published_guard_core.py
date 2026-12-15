from datetime import date, datetime, time, timedelta
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from unittest import TestCase

import backup_guard as current
import backup_guard_candidate as candidate
from collect import CITIES, JST, MANIFEST_SCHEMA
from test_edition_visibility import encode, entry, PNG

DAY = date(2026, 12, 14)
START = datetime.combine(DAY,time(6),JST)


class ActualGuard(TestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.checkout=self.root/"checkout"
        self.checkout.mkdir()
        self.remote=self.root/"source.git"
        self.cwd=os.getcwd()
        self.addCleanup(os.chdir,self.cwd)
        self.git("init","--bare",str(self.remote))
        os.chdir(self.checkout)
        self.git("init","-q","-b","data")
        self.git("config","user.name","Fixture")
        self.git("config","user.email","fixture@example.invalid")
        self.git("remote","add","origin",self.remote.as_uri())

    def git(self,*arg):
        return subprocess.run(["git",*arg],capture_output=True,check=True).stdout

    def write_bundle(self,core,*,overall=False):
        q={"ready":overall}
        if core is not None:
            q["core_24h_ready"]=core
        identity=dict(target_date_jst=DAY.isoformat(),collection_utc=(START-timedelta(minutes=61)).isoformat(),
                      window_start_utc=START.isoformat(),window_end_utc=(START+timedelta(days=1)).isoformat(),
                      collector_commit="a"*40,workflow_run_id="42")
        raw={"sha256":"b"*64}
        data={k+".json":encode({"key":k}) for k in (*CITIES,"official","regional")}
        data["calculated.json"]=encode(dict(identity, schema="east_asia_weather_calculated_v1",
                                          source_raw_sha256=raw["sha256"]))
        for i in range(1,5):
            data[f"table{i}.md"]=f"fixture table {i}".encode()
        data["chart.png"]=PNG
        prod={Path(n).stem:entry("latest/"+n,b) for n,b in data.items() if not n.endswith(".json")}
        prod["chart_ready"]=True
        prod["prepared_at_utc"]=(START-timedelta(minutes=55)).isoformat()
        man=dict(identity,schema=MANIFEST_SCHEMA,raw_artifact=raw,quality=q,
                 products=prod,long_end_utc=(START+timedelta(days=16)).isoformat(),chart_end_utc=(START+timedelta(days=13)).isoformat(),
                 files={Path(n).stem:entry("latest/"+n,b) for n,b in data.items() if n.endswith(".json")})
        data["manifest.json"]=encode(man)
        (self.checkout/"latest").mkdir(exist_ok=True)
        for n,b in data.items():
            (self.checkout/"latest"/n).write_bytes(b)
        self.git("add","latest");self.git("commit","-qm","Fixture edition")
        self.git("push","origin","HEAD:refs/heads/data")

    def test_byte_valid_but_numerically_incomplete_bundle_does_not_suppress_backup(self):
        self.write_bundle(False)
        self.assertFalse(current.should_collect(DAY), "current exact guard skips")
        self.assertTrue(candidate.should_collect(DAY), "candidate keeps backup available")

    def test_optional_source_incomplete_alone_does_not_suppress_usable_numerical_bundle(self):
        self.write_bundle(True,overall=False)
        self.assertFalse(current.should_collect(DAY))
        self.assertFalse(candidate.should_collect(DAY))

    def test_unknown_core_quality_is_not_proof_of_completion(self):
        self.write_bundle(None)
        self.assertFalse(current.should_collect(DAY))
        self.assertTrue(candidate.should_collect(DAY))
