"""Rebuild a sanitized canonical fixture from the public dated recovery."""
import hashlib, io, json, tarfile, sys
from pathlib import Path
d,out=map(Path,sys.argv[1:3]); out.mkdir(exist_ok=False)
m=json.loads((d/'manifest.json').read_bytes())
assert m['target_date_jst']=='2026-12-15' and m['collector_commit']=='366fe88e146486d736932ff45f2b1b307ca4a2e9'
def sha(x): return hashlib.sha256(x).hexdigest()
def check(blob,descriptor):
    assert len(blob)==descriptor['bytes'] and sha(blob)==descriptor['sha256']
parts=[]
for name in m['archive']['parts']:
    part=(d/name).read_bytes(); check(part,m['files'][name]); parts.append(part)
archive=b''.join(parts); check(archive,m['archive'])
sanitized={e['path']:e for e in m['sanitized_normalized_entries']}
sanitized[m['sanitized_raw_archive_entry']['path']]=m['sanitized_raw_archive_entry']
archive_files=sanitized|{e['path'].replace(f"recovery/{m['target_date_jst']}/{m['run_id']}/",'latest/'):e for k,e in m['files'].items() if not k.startswith('collection.tar.xz.part-')}
with tarfile.open(fileobj=io.BytesIO(archive),mode='r:xz') as t:
    assert len(t.getmembers())==len(archive_files)
    for f in t:
        assert f.isfile() and f.name in archive_files
        payload=t.extractfile(f).read(); check(payload,archive_files[f.name])
        dst=out/f.name; dst.parent.mkdir(parents=True,exist_ok=True); dst.write_bytes(payload)
raw=json.loads((out/m['sanitized_raw_archive_entry']['path']).read_bytes())
fields=['target_date_jst','collection_utc','window_start_utc','window_end_utc','long_end_utc','chart_end_utc','collector_commit','workflow_run_id','quality','reader']
manifest=dict(schema=raw['schema'], **{k:raw[k] if k not in m else m[k] for k in fields})
manifest['files']={Path(x['path']).stem:x for x in m['sanitized_normalized_entries']}
# Provenance of the unredacted input remains original; the canonical reader
# validates this metadata against calculated.json, not a sanitized raw payload.
manifest['raw_artifact']=m['source_raw_original']
manifest['source_status']=m['source_status']; manifest['products']=m['products']
(out/'latest/manifest.json').write_bytes(json.dumps(manifest,ensure_ascii=False,allow_nan=False,indent=2).encode())
