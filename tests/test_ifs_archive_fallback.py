"""Permanent ECMWF archive selection, isolation, and deadline regressions."""
import datetime as dt
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import ifs_cyclone as m

CYCLE = dt.datetime(2026, 11, 21, tzinfo=dt.timezone.utc)
FIXTURE = Path(__file__).parent / 'fixtures' / 'ifs-cyclone' / Path(m.product_path(CYCLE, 'enfo')).name
BODY = FIXTURE.read_bytes()


def archive_attempt(cycle, status='unpublished', code=404):
    return {'url': m.archive_product_url(cycle), 'http_status': code, 'status': status,
            'requested_cycle_utc': cycle.isoformat(), 'source': 'ecmwf_permanent_archive'}, None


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
        with (patch.object(m, '_fetch', return_value=(200, BODY)),
              patch.object(m, '_archive_read') as archive):
            result = m.collect_tracks(CYCLE, 'enfo')
        archive.assert_not_called()
        self.assertEqual(result['response']['message_count'], 50)

    def test_real_worker_fixture_and_fallback_exact_cycle(self):
        # Child process receives a local fixture through a network shim. No
        # live traffic is possible; retain the same actual worker/decoder.
        with tempfile.TemporaryDirectory() as temp:
            p = Path(temp)
            p.joinpath('sitecustomize.py').write_text(
                "import io, os, pathlib, urllib.request\n"
                "class Response(io.BytesIO):\n"
                "    status = 200\n"
                "    def __init__(self, body):\n"
                "        super().__init__(body)\n"
                "        self.headers = {'Content-Length': str(len(body))}\n"
                "def fetch(req, *a, **kw):\n"
                "    assert req.full_url == os.environ['FIXED_ARCHIVE_URL'], req.full_url\n"
                "    return Response(pathlib.Path(os.environ['ARCHIVE_FIXTURE']).read_bytes())\n"
                "urllib.request.urlopen = fetch\n")
            with (patch.dict(os.environ, {
                      'PYTHONPATH': str(p) + os.pathsep + os.environ.get('PYTHONPATH', ''),
                      'ARCHIVE_FIXTURE': str(FIXTURE.resolve()),
                      'FIXED_ARCHIVE_URL': m.archive_product_url(CYCLE)}),
                  patch.object(m, '_fetch', return_value=(404, b''))):
                result = m.collect_tracks(CYCLE, 'enfo')
        self.assertEqual(result['source'], 'ecmwf_permanent_archive')
        self.assertEqual(result['response']['cycle_utc'], CYCLE.isoformat())
        self.assertEqual(result['response']['sha256'], hashlib.sha256(BODY).hexdigest())
        self.assertEqual(result['response']['message_count'], 50)
        self.assertEqual(len(result['response']['tracks']), 16)
        self.assertEqual([a['status'] for a in result['attempts']], ['unpublished', 'unpublished', 'available'])

    def test_wrong_cycle_rejected(self):
        later = CYCLE + dt.timedelta(hours=6)
        with patch.object(m, '_fetch', return_value=(200, BODY)):
            result, payload = m._read_product(m.archive_product_url(later), later, 'enfo')
        self.assertIsNone(payload)
        self.assertEqual(result['status'], 'malformed')

    def test_oper_never_routes_to_ensemble_archive(self):
        with (patch.object(m, '_fetch', return_value=(404, b'')),
              patch.object(m, '_archive_read') as archive):
            m.collect_tracks(CYCLE, 'oper')
        archive.assert_not_called()

    def test_access_and_rate_rejection_never_routes_to_archive(self):
        for code in (401, 403, 429):
            with (self.subTest(code=code),
                  patch.object(m, '_fetch', side_effect=[(code, b'')] + [(404, b'')] * 7),
                  patch.object(m, '_archive_read') as archive):
                m.collect_tracks(CYCLE, 'enfo')
            archive.assert_not_called()

    def test_archive_empty_does_not_become_decoded_zero_or_cause_crash(self):
        with (patch.object(m, '_fetch', return_value=(404, b'')),
              patch.object(m, '_archive_read', side_effect=lambda c, t: archive_attempt(c, 'empty', 200))):
            result = m.collect_tracks(CYCLE, 'enfo')
        self.assertFalse(result['ok'])
        self.assertEqual(result['status'], 'unpublished')
        self.assertIsNone(result['response']['cycle_utc'])
        self.assertIn('empty', [a['status'] for a in result['attempts']])

    def test_archive_rate_limit_disables_additional_archive_attempts(self):
        with (patch.object(m, '_fetch', return_value=(404, b'')),
              patch.object(m, '_archive_read', side_effect=lambda c, t: archive_attempt(c, 'unavailable', 429)) as archive):
            result = m.collect_tracks(CYCLE, 'enfo')
        archive.assert_called_once()
        self.assertFalse(result['ok'])
        self.assertIn(429, [a['http_status'] for a in result['attempts']])

    def test_process_timeout_is_wall_time_not_socket_idle(self):
        before = time.monotonic()
        run = subprocess.run
        def stall(*args, **kwargs):
            return run([sys.executable, '-c', 'import time; time.sleep(9)'], **kwargs)
        with patch.object(m.subprocess, 'run', side_effect=stall):
            attempt, payload = m._archive_read(CYCLE, .2)
        self.assertLess(time.monotonic() - before, 3)
        self.assertIsNone(payload)
        self.assertIn('budget', attempt['detail'])

    def test_shared_archive_lane_deadline(self):
        with (patch.object(m, '_fetch', return_value=(404, b'')),
              patch.object(m, '_archive_read', side_effect=lambda c, t: archive_attempt(c)) as archive,
              patch.object(m.time, 'monotonic', side_effect=[0, 0, 4, 12, 13])):
            m.collect_tracks(CYCLE, 'enfo')
        self.assertEqual([call.args[1] for call in archive.call_args_list], [12, 8])
