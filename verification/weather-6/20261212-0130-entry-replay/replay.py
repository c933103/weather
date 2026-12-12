"""Replay real 18Z archive and observed 00Z HTTP statuses in the daily collector."""
import contextlib
import datetime as dt
import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

root, corpus = map(Path, sys.argv[1:3])
sys.path.insert(0, str(root / 'scripts'))
import collect
import ifs_cyclone as ifs
from compute import compute_bundle

now = dt.datetime(2026, 12, 12, 1, 34, tzinfo=dt.timezone.utc)
z00 = now.replace(hour=0, minute=0)
z18 = z00 - dt.timedelta(hours=6)
payloads = {s: (corpus / Path(ifs.product_path(z18, s)).name).read_bytes() for s in ifs.STREAMS}
known = {s: ifs.decode_tracks(p, z18, s) for s, p in payloads.items()}

class Clock(dt.datetime):
    @classmethod
    def now(cls, tz=None):
        return now.astimezone(tz)

def other_source(*args, **kwargs):
    return {'ok': False, 'http_status': 404, 'response': None}

def mock_fetch(case):
    def fetch(url):
        for stream in ifs.STREAMS:
            if url.endswith(ifs.product_path(z00, stream)):
                if case == 'empty200':
                    return 200, b''
                if case == 'rate_limited':
                    return 429, b''
                if case == 'transport_failure':
                    raise TimeoutError('fixture timeout')
                return 404, b''
            if case in ('observed_then_prior', 'empty200') and url.endswith(ifs.product_path(z18, stream)):
                return 200, payloads[stream]
        return 404, b''
    return fetch

def run(case):
    with tempfile.TemporaryDirectory() as temp:
        out = Path(temp)
        with (patch.object(collect, 'dt', wraps=dt) as clock,
              patch('collect.request', side_effect=other_source),
              patch('ifs_cyclone._fetch', side_effect=mock_fetch(case)),
              patch('coastal.collect_coastal', return_value={'ready': False}),
              patch('official_outlook.collect_hko_graphic', side_effect=other_source),
              patch('ncdr_river_relay.collect_wra_river_relay', side_effect=other_source),
              patch('urllib.request.urlopen', side_effect=AssertionError('network disabled')),
              contextlib.redirect_stdout(io.StringIO())):
            clock.datetime = Clock
            raw = collect.collect(now.date(), out, local_commit='5b1ba56e6e3ccb9d1458b2283b0653e37e614425')
        watch = compute_bundle(raw)['cyclone_watch']
        streams = {}
        for s in ifs.STREAMS:
            source = raw['sources'][ifs.SOURCE_PREFIX+s]
            response = source['response']
            result = watch['ifs_cyclone_tracks'][s]
            assert result['status'] == source['status']
            assert result['cycle_utc'] == response['cycle_utc']
            assert result['tracks'] == response['tracks']
            if case == 'observed_then_prior':
                assert source['model_initialized_at_utc'] == z18.isoformat()
                assert response['sha256'] == hashlib.sha256(payloads[s]).hexdigest()
                assert response['message_count'] == len(known[s])
                assert response['tracks'] == [x for x in known[s] if ifs._in_region(x)]
                assert response['tracks'] and any(r['storm_id'] == '70W' for r in response['tracks']) if s == 'enfo' else True
            else:
                assert source['model_initialized_at_utc'] is None
                assert not response['tracks']
            streams[s] = {'status': result['status'], 'selected_cycle_utc': result['cycle_utc'],
              'http': source['http_status'], 'message_count': result['message_count'],
              'attempts': [{k:q[k] for k in ('requested_cycle_utc','http_status','status')} for q in source['attempts']],
              'regional_records': [{'id':r['storm_id'], 'identifier_scope':r['identifier_scope'],
                  'members':len(r['members']), 'leads':r['lead_hours']} for r in result['tracks']]}
        status, coverage = ifs.stream_coverage(watch['ifs_cyclone_tracks'])
        return {'coverage':coverage,'streams':streams}
results = {x:run(x) for x in ('observed_then_prior','all_404','rate_limited','transport_failure','empty200')}
assert results['observed_then_prior']['coverage']=='matched'
assert all(results[x]['coverage']=='incomplete' for x in results if x != 'observed_then_prior')
for s in ifs.STREAMS:
    assert [results[x]['streams'][s]['status'] for x in results if x!='observed_then_prior'] == ['unpublished','unavailable','unavailable','empty']
    assert len(results['empty200']['streams'][s]['attempts'])==2   # older known-good is never tried
print(json.dumps(results, ensure_ascii=False, indent=2, sort_keys=True))
