"""Permanent ECMWF archive selection, isolation, and deadline regressions."""
import contextlib
import datetime as dt
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import ifs_cyclone as m

CYCLE = dt.datetime(2026, 11, 21, tzinfo=dt.timezone.utc)
FIXTURE = Path(__file__).parent / 'fixtures' / 'ifs-cyclone' / Path(m.product_path(CYCLE, 'enfo')).name
BODY = FIXTURE.read_bytes()


def archive_attempt(cycle, status='unpublished', code=404):
    return {'url': m.archive_product_url(cycle), 'http_status': code, 'status': status,
            'requested_cycle_utc': cycle.isoformat(), 'source': 'ecmwf_permanent_archive'}, None


@contextlib.contextmanager
def selection_fixture(*, side_effect=None, return_value=None, archive_effect=None):
    # Selection rules are tested independently from subprocess mechanics.
    archive=Mock(side_effect=archive_effect)
    iterator = iter(side_effect) if side_effect is not None and not callable(side_effect) else None
    def transport(url):
        value = side_effect(url) if callable(side_effect) else next(iterator) if iterator is not None else return_value
        if isinstance(value, BaseException):
            raise value
        return (*value, url)
    kwargs = {'side_effect': transport}
    def read(url,cycle,stream,timeout,*,source):
        attempt,payload=archive(cycle,timeout) if source=='ecmwf_permanent_archive' else m._read_product(url,cycle,stream)
        return {**attempt,'attempted':True},payload
    with patch.object(m,'_fetch',**kwargs), patch.object(m,'_bounded_product_read',side_effect=read):
        yield archive


class ArchiveFallbackTests(unittest.TestCase):
    def test_object_name_lead_and_month_rollover(self):
        cases = {0: '20270107T000000Z_360h', 6: '20261229T060000Z_144h',
                 12: '20270107T120000Z_360h', 18: '20261229T180000Z_144h'}
        for hour, end in cases.items():
            cycle = dt.datetime(2026, 12, 23, hour, tzinfo=dt.timezone.utc)
            self.assertEqual(m.archive_product_url(cycle),
                f'{m.ARCHIVE_ORIGIN}/2026/12/ecm_wf_ifs-ens_od_enfo_tf_'
                f'{cycle:%Y%m%dT%H%M%SZ}_{end}.bufr')

    def test_valid_primary_is_preferred(self):
        with selection_fixture(return_value=(200,BODY)) as archive:
            result = m.collect_tracks(CYCLE, 'enfo')
        archive.assert_not_called()
        self.assertEqual(result['response']['message_count'], 50)

    def test_real_worker_fixture_and_fallback_exact_cycle(self):
        # Child process receives a local fixture through a network shim. No
        # live traffic is possible; retain the same actual worker/decoder.
        with tempfile.TemporaryDirectory() as temp:
            p = Path(temp)
            p.joinpath('sitecustomize.py').write_text(
                "import io, os, pathlib, urllib.request, urllib.error\n"
                "class Response(io.BytesIO):\n"
                "    status = 200\n"
                "    def __init__(self, body, url):\n"
                "        super().__init__(body)\n"
                "        self.headers = {'Content-Length': str(len(body))};self.url=url\n"
                "    def geturl(self): return self.url\n"
                "def fetch(req, *a, **kw):\n"
                "    if req.full_url != os.environ['FIXED_ARCHIVE_URL']:\n"
                "        assert 'data.ecmwf.int/forecasts' in req.full_url or 'ecmwf-forecasts.s3.eu-central-1.amazonaws.com' in req.full_url, req.full_url\n"
                "        raise urllib.error.HTTPError(req.full_url,404,'offline primary',{},None)\n"
                "    return Response(pathlib.Path(os.environ['ARCHIVE_FIXTURE']).read_bytes(),req.full_url)\n"
                "urllib.request.OpenerDirector.open = lambda self,req,*a,**kw: fetch(req,*a,**kw)\n")
            with (patch.dict(os.environ, {
                      'PYTHONPATH': str(p) + os.pathsep + os.environ.get('PYTHONPATH', ''),
                      'ARCHIVE_FIXTURE': str(FIXTURE.resolve()),
                      'FIXED_ARCHIVE_URL': m.archive_product_url(CYCLE)})):
                result = m.collect_tracks(CYCLE, 'enfo')
        self.assertEqual(result['source'], 'ecmwf_permanent_archive')
        self.assertEqual(result['response']['cycle_utc'], CYCLE.isoformat())
        self.assertEqual(result['response']['sha256'], hashlib.sha256(BODY).hexdigest())
        self.assertEqual(result['response']['message_count'], 50)
        self.assertEqual(len(result['response']['tracks']), 16)
        self.assertEqual([a['status'] for a in result['attempts']], ['unpublished', 'unpublished', 'available'])

    def test_wrong_cycle_rejected(self):
        later = CYCLE + dt.timedelta(hours=6)
        with patch.object(m, '_fetch', return_value=(200, BODY, m.archive_product_url(later))):
            result, payload = m._read_product(m.archive_product_url(later), later, 'enfo')
        self.assertIsNone(payload)
        self.assertEqual(result['status'], 'malformed')

    def test_oper_never_routes_to_ensemble_archive(self):
        with selection_fixture(return_value=(404,b'')) as archive:
            m.collect_tracks(CYCLE, 'oper')
        archive.assert_not_called()

    def test_access_and_rate_rejection_never_routes_to_archive(self):
        for code in (401, 403, 429):
            with (self.subTest(code=code),
                  selection_fixture(side_effect=[(code,b'')] + [(404,b'')] * 7) as archive):
                m.collect_tracks(CYCLE, 'enfo')
            archive.assert_not_called()

    def test_archive_empty_does_not_become_decoded_zero_or_cause_crash(self):
        with selection_fixture(return_value=(404,b''),archive_effect=lambda c,t: archive_attempt(c,'empty',200)):
            result = m.collect_tracks(CYCLE, 'enfo')
        self.assertFalse(result['ok'])
        self.assertEqual(result['status'], 'unpublished')
        self.assertIsNone(result['response']['cycle_utc'])
        self.assertIn('empty', [a['status'] for a in result['attempts']])

    def test_archive_rate_limit_disables_additional_archive_attempts(self):
        with selection_fixture(return_value=(404,b''),archive_effect=lambda c,t: archive_attempt(c,'unavailable',429)) as archive:
            result = m.collect_tracks(CYCLE, 'enfo')
        archive.assert_called_once()
        self.assertFalse(result['ok'])
        self.assertIn(429, [a['http_status'] for a in result['attempts']])

    def test_process_timeout_is_wall_time_not_socket_idle(self):
        before = time.monotonic()
        popen=subprocess.Popen
        def stall(*args, **kwargs):
            return popen([sys.executable,'-c','import time; time.sleep(9)'],**kwargs)
        with patch.object(m.subprocess,'Popen',side_effect=stall):
            attempt,payload=m._bounded_product_read(m.archive_product_url(CYCLE),CYCLE,'enfo',.2,source='ecmwf_permanent_archive')
        self.assertLess(time.monotonic() - before, 3)
        self.assertIsNone(payload)
        self.assertIn('budget', attempt['detail'])

    def test_final_primary_timeout_has_no_phantom_unattempted_source(self):
        # Each of eight requests is actually attempted. The final request
        # reaches the shared cutoff. No ninth hypothetical source exists.
        calls=[]
        def read(url,cycle,stream,timeout,*,source):
            calls.append((url,timeout))
            return {'url':url,'requested_cycle_utc':cycle.isoformat(),'status':'unavailable',
                    'http_status':None,'attempted':True,'detail':'Read wall-time budget exhausted'},None
        with (patch.object(m,'_bounded_product_read',side_effect=read),
              patch.object(m.time,'monotonic',side_effect=[0,1,2,3,4,5,6,7,8])):
            result=m.collect_tracks(CYCLE,'oper',deadline=8)
        self.assertEqual(len(calls),8)
        self.assertEqual(len(result['attempts']),8)
        self.assertTrue(all(a['attempted'] for a in result['attempts']))
        self.assertEqual(result['status'],'unavailable')

    def test_archive_cutoff_names_real_next_source_without_contact(self):
        calls=[]
        bounded=m._bounded_product_read
        def read(url,cycle,stream,timeout,*,source):
            calls.append((source,timeout))
            if timeout<=0:
                return bounded(url,cycle,stream,timeout,source=source)
            return {'url':url,'requested_cycle_utc':cycle.isoformat(),'status':'unpublished',
                    'http_status':404,'attempted':True},None
        with (patch.object(m,'_bounded_product_read',side_effect=read),
              patch.object(m.time,'monotonic',side_effect=[0,1,3,3,3]),
              patch.object(m.subprocess,'Popen') as process):
            result=m.collect_tracks(CYCLE,'enfo',deadline=3)
        process.assert_not_called()
        self.assertEqual([c[0] for c in calls],['ecmwf_open_data','ecmwf_open_data','ecmwf_permanent_archive'])
        self.assertEqual(result['status'],'unavailable')
        self.assertEqual(result['attempts'][-1]['url'],m.archive_product_url(CYCLE))
        self.assertEqual(result['attempts'][-1]['source'],'ecmwf_permanent_archive')
        self.assertFalse(result['attempts'][-1]['attempted'])

    def test_shared_archive_lane_deadline(self):
        # A first archive worker consumes four seconds; the second consumes eight.
        # Time spent on intervening primary reads is now charged to the shared
        # absolute stream deadline, not double-charged to the archive worker lane.
        with (selection_fixture(return_value=(404,b''),archive_effect=lambda c,t: archive_attempt(c)) as archive,
              patch.object(m.time,'monotonic',side_effect=[0,4,12,20])):
            m.collect_tracks(CYCLE,'enfo')
        self.assertEqual([call.args[1] for call in archive.call_args_list],[12,8])
