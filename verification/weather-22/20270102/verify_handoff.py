"""Offline dependency controls for Weather #22. Does not collect or publish anything."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

PIN = "766cfb28fd45a6103f81d611522569df29f8c9a7"
ZIP_SHA = "fe3441ac364624c3b45ad72984aa526df63edb11b51a17c6c6ce2273eb8f770d"
SIDECAR = "6989f30bcff1b09671f4d88d8151e9de8e9b7c78"
HERE = Path(__file__).resolve().parent
BASE = {"collect", "jma_kikikuru", "read_kikikuru", "annotate_kikikuru"}
ALL = BASE | {"ifs_cyclone", "official_hazards"}
ENTRY = ["read_kikikuru", "annotate_kikikuru"]

def sha(data):
    return hashlib.sha256(data).hexdigest()

def git(repo, revision, path):
    return subprocess.check_output(["git", "-C", str(repo), "show", revision + ":" + path],timeout=20)

def check(repo):
    if not __debug__:
        raise ValueError("run without optimization")
    path = HERE / "kikikuru-source-766cfb28.zip"
    assert sha(path.read_bytes()) == ZIP_SHA
    manifest = json.loads((HERE / "manifest.json").read_bytes())
    assert manifest["ref"] == PIN
    names = sorted("scripts/" + k + ".py" for k in ALL)
    assert [row["path"] for row in manifest["files"]] == names
    with TemporaryDirectory() as tmp, ZipFile(path) as z:
        assert z.namelist() == names and z.testzip() is None
        src = {}
        for row in manifest["files"]:
            name = row["path"]
            data = z.read(name)
            assert (len(data), sha(data)) == (row["bytes"], row["sha256"])
            assert data == git(repo, PIN, name)
            assert row["blob"] == subprocess.check_output(["git","-C",str(repo),"rev-parse",PIN+":"+name],text=True).strip()
            src[Path(name).stem] = data
        print("6 source files match pinned Git blobs, sizes and SHA-256")
        td = Path(tmp)
        for i,(ns,missing) in enumerate([(BASE,"ifs_cyclone"),(BASE|{"ifs_cyclone"},"official_hazards"),
                                          (BASE|{"official_hazards"},"ifs_cyclone"),(ALL,None)]):
            d=td/str(i);d.mkdir()
            for n in ns:
                (d/(n+".py")).write_bytes(src[n])
            for e in ENTRY:
                proc=subprocess.run([sys.executable,"-E","-S","-B",e+".py","--help"],cwd=d,
                                    capture_output=True,text=True,timeout=15)
                if missing:
                    assert proc.returncode and f"No module named '{missing}'" in proc.stderr
                else:
                    assert proc.returncode==0 and "--target-date-jst" in proc.stdout
            print("entrypoints:",len(ns),"files:",("missing "+missing) if missing else "both OK")
        # Verify the actual saved recovery with no external calls. These timestamps
        # are **replay inputs**, not a new acquisition or the report's read time.
        raw=git(repo,SIDECAR,'jma_inundation_current.json')
        assert sha(raw)=="28c7a6079459e1d145398ef12ed3fd3e331a84bcb69a1401f84815da79c20b59"
        (d/"snapshot.json").write_bytes(raw)
        check_script = """
import datetime as dt, hashlib, json, pathlib, sys
import read_kikikuru as r
import annotate_kikikuru as a
day='2027-01-02'
at=dt.datetime.fromisoformat('2027-01-01T20:50:44.092407+00:00')
end=dt.datetime.fromisoformat('2027-01-01T20:50:48.196613+00:00')
def read(now):
 return r.read_display('c933103/weather',day,now,snapshot=pathlib.Path('snapshot.json'),commit=sys.argv[1],live_fallback=False)
x=r.finalize_receipt(read(at),at,end)
assert len(x['cities'])==2 and all(p['route']=='github_sidecar' and p['status']=='unshaded' and p['data_commit']==sys.argv[1] and p['source_receipt_status']=='recorded' for p in x['cities'].values())
b=(json.dumps(x,ensure_ascii=False)+'\\n').encode()
assert hashlib.sha256(b).hexdigest()=='aa4228579d7cf59cf1592201a58e47e71924289e729bc929298a4b990e79c1e5'
expiry=dt.datetime.fromisoformat('2027-01-01T21:30:00+00:00')
assert all(p['status']=='unavailable' for p in read(expiry)['cities'].values())
assert all(p['status']=='unshaded' for p in read(expiry-dt.timedelta(seconds=1))['cities'].values())
table='| | 香港 | 台北 | 東京港区 | 高松 |\\n|---|---|---|---|---|\\n| 特記 | ― | ― | A | B |\\n'.encode()
y,proof=a.add_points(table,b,day)
cells=y.decode().splitlines()[-1].split('|')
for i,k in enumerate(r.CITY_KEYS,4):
 assert cells[i].count(x['cities'][k]['report_ja'])==1
assert a.digest(b)==proof['receipt_sha256'] and a.digest(y)==proof['output_table_sha256'] and a.digest(table)==proof['input_table_sha256']
print('Independent snapshot replay: both points and receipt bytes matched; synthetic annotation passed; exact expiry rejected')
"""
        subprocess.run([sys.executable,"-E","-S","-B","-c",check_script,SIDECAR],cwd=d,check=True,timeout=20)

if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo",type=Path,help="local repository containing code pin and recovery objects")
    check(parser.parse_args().repo)
