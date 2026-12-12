"""Run the Weather IFS adapter against the exact recorded source responses."""
import datetime as dt
import hashlib
import json
from pathlib import Path
from unittest.mock import patch
import ifs_cyclone as c

root = Path(__file__).resolve().parent
z00 = dt.datetime(2026, 12, 12, tzinfo=dt.timezone.utc)
z18 = z00 - dt.timedelta(hours=6)
control = (root/'oper-00z.bufr').read_bytes()
prior = (root/'enfo-18z.bufr').read_bytes()

def fetch(url):
    if url.endswith(c.product_path(z00, 'oper')):
        return 200, control
    if url.endswith(c.product_path(z00, 'enfo')):
        return (404 if url.startswith(c.ORIGINS[0]) else 503), b''
    if url.endswith(c.product_path(z18, 'enfo')):
        return 200, prior
    # Synthetic control: 06Z or older unmeasured paths are absent here.
    return 404, b''

with patch.object(c, '_fetch', side_effect=fetch):
    selected = {s:c.collect_tracks(z00.replace(hour=6, minute=28), s) for s in c.STREAMS}
out={}
for s,j in selected.items():
    resp = j['response']
    out[s] = dict(status=j['status'], cycle_utc=resp['cycle_utc'], message_count=resp['message_count'],
                  sha256=resp['sha256'], regional_ids=[t['storm_id'] for t in resp['tracks']],
                  attempts=[[a['requested_cycle_utc'],a['http_status'],a['status']] for a in j['attempts']])
assert out['oper']['status']=='no_regional_tracks'
assert out['oper']['cycle_utc']==z00.isoformat() and out['oper']['message_count']==11
assert out['oper']['sha256']==hashlib.sha256(control).hexdigest()
assert out['enfo']['status']=='available' and out['enfo']['cycle_utc']==z18.isoformat()
assert [a[1] for a in out['enfo']['attempts'] if a[0]==z00.isoformat()]==[404,503]
statuses, coverage=c.stream_coverage(out)
assert coverage=='mixed_cycles'
print(json.dumps(dict(coverage=coverage,streams=out),indent=2,sort_keys=True))
