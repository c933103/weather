"""Offline replay of Weather #60 at the real read_bundle.py CLI entry point.
Run with PYTHONPATH=<exact Weather code ref>/scripts, then input and output dirs.
Input: Dec 13 recovery files at DATA (manifest names), plus latest/manifest.json
from the same DATA ref, named canonical.json. Archive and archive members are
not used by the CLI; fetch the exact recovery calculated.json.
"""
from contextlib import redirect_stdout
import datetime as dt
import hashlib
import io
import json
from pathlib import Path
import sys
from unittest.mock import patch

from PIL import Image
import read_bundle

DATA = '27a7c14a43a98d43df58b264b1512cdbd72eae3a'
AS_OF = dt.datetime(2026, 12, 12, 21, tzinfo=dt.timezone.utc)
DAY, RUN = '2026-12-13', '20261212T200711Z-dot-0506'
PREFIX = f'recovery/{DAY}/{RUN}/'
BASE = f'https://raw.githubusercontent.com/c933103/weather/{DATA}/'
LIST = f'https://api.github.com/repos/c933103/weather/contents/recovery/{DAY}?ref={DATA}'

class ReportClock(dt.datetime):
    @classmethod
    def now(cls, tz=None):
        return AS_OF.astimezone(tz) if tz else AS_OF.replace(tzinfo=None)

def run(input_dir, output_dir):
    verified = {}
    for scenario in ('canonical-only','dated','corrupt-chart','late-preparation'):
        calls = []
        def get(url, expected_size=None):
            calls.append(url)
            if url == BASE+'latest/manifest.json':
                return (input_dir/'canonical.json').read_bytes()
            if url == LIST:
                return json.dumps([{'type':'dir','path':PREFIX[:-1],'name':RUN}]).encode()
            assert url.startswith(BASE+PREFIX), f'unexpected (not fetched): {url}'
            name = url.removeprefix(BASE+PREFIX)
            item = (input_dir/name).read_bytes()
            if scenario == 'corrupt-chart' and name == 'chart.png':
                return b'X'+item[1:]
            if scenario == 'late-preparation' and name == 'manifest.json':
                record=json.loads(item)
                record['products']['prepared_at_utc'] = '2026-12-12T21:00:01+00:00'
                return json.dumps(record).encode()
            return item

        path=output_dir/scenario/'report.json'
        args=['read_bundle.py','--target-date-jst',DAY,'--data-commit',DATA,'--out',str(path)]
        if scenario != 'canonical-only':
            args += ['--dated-recovery']
        with patch.object(read_bundle,'get_bytes',get), patch.object(read_bundle.dt,'datetime',ReportClock), patch.object(sys,'argv',args):
            try:
                with redirect_stdout(io.StringIO()):
                    read_bundle.main()
            except ValueError as e:
                expected = {'canonical-only':'WRONG_REPORT_DATE','corrupt-chart':'DATASET_CHECKSUM_MISMATCH','late-preparation':'RECOVERY_PREPARATION'}
                assert expected[scenario] in str(e), str(e)
                assert not path.parent.exists()
                verified[scenario]={'rejection':expected[scenario],'request_count':len(calls),'outputs':0}
                continue
        assert scenario=='dated'
        answer=json.loads(path.read_bytes())
        m=json.loads((input_dir/'manifest.json').read_bytes())
        assert answer['snapshot_source']=='dated-recovery' and answer['recovery_run_id']==RUN
        assert 'WRONG_REPORT_DATE' in answer['canonical_rejection']
        assert answer['quality']==m['quality'] and answer['quality']['ready'] is False
        assert answer['quality']['core_24h_ready'] is True
        assert answer['source_status']==m['source_status']
        assert len(answer['calculated']['cities']) == 4
        results={}
        for key, entry, _ in read_bundle.report_product_entries(m['products']):
            if key in ('validation','official_outlook'):
                assert answer[key] == json.loads((input_dir/Path(entry['path']).name).read_bytes())
                continue
            bits=Path(answer[f'{key}_local_path']).read_bytes()
            digest=hashlib.sha256(bits).hexdigest()
            assert len(bits)==entry['bytes'] and digest==entry['sha256']
            dims=None
            if entry['path'].endswith('.png'):
                with Image.open(io.BytesIO(bits)) as chart:
                    assert chart.format=='PNG'
                    dims=chart.size
                    chart.verify()
            results[key]={'sha256':digest,'bytes':len(bits),'png_size':dims}
        assert len(results)==10
        verified[scenario]={'source':answer['snapshot_source'],'request_count':len(calls),'output_checks':results,'quality':answer['quality'],'cities':sorted(answer['calculated']['cities'])}
    print(json.dumps(verified,ensure_ascii=False,indent=2))
    return verified

if __name__=='__main__':
    run(*map(Path,sys.argv[1:]))
