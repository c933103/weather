import datetime as dt
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from collect import JST, collection_day


class TestRecoveryDate(unittest.TestCase):
    def test_recovery_only_on_morning_push(self):
        for hour in (0, 5, 6, 10, 11, 12, 23):
            when = dt.datetime(2026, 12, 31, hour, 59, tzinfo=JST)
            for event in ('push', 'schedule', 'workflow_dispatch', None):
                cutoff = 12 if event == 'push' else 6
                want = when.date() + dt.timedelta(days=int(hour >= cutoff))
                utc = when.astimezone(dt.timezone.utc)
                self.assertEqual(collection_day(utc, None, event), want)
                self.assertEqual(collection_day(utc, '2026-12-30', event), dt.date(2026, 12, 30))
