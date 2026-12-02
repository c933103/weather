import datetime as dt
from io import BytesIO
import json
import sys
from pathlib import Path
import unittest
from unittest.mock import patch

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import jma_kikikuru as jma
import read_bundle


def png(colour):
    output = BytesIO()
    Image.new('RGBA', (256, 256), colour).save(output, format='PNG')
    return output.getvalue()


class InundationDisplayTests(unittest.TestCase):
    at = dt.datetime(2026, 12, 1, 20, 45, tzinfo=dt.timezone.utc)
    date = '2026-12-02'

    def fetch(self, url):
        if url == jma.INDEX:
            return json.dumps([
                dict(basetime=stamp, validtime=stamp, member=member, elements=['inund'])
                for stamp, member in (('20261201205000', 'immed0'),
                                      ('20261201203000', 'immed1'),
                                      ('20261201202000', 'none'))
            ]).encode()
        if '/20261201203000/immed1/20261201203000/surf/inund/10/' not in url:
            self.fail(f'unexpected request: {url}')
        if url.endswith('/909/403.png'):
            return png((170, 0, 170, 255))
        if url.endswith('/893/407.png'):
            return png((255, 255, 255, 0))
        self.fail(f'unexpected tile: {url}')

    def test_current_map_records_one_shaded_and_one_unshaded_location(self):
        record = jma.collect_display(self.at, self.fetch)
        self.assertEqual(record['target_date_jst'], self.date)
        self.assertEqual(record['analysis_at_utc'], '2026-12-01T20:30:00+00:00')
        self.assertEqual(record['cities']['tokyo_minato']['category'], '危険')
        self.assertEqual(record['cities']['takamatsu']['status'], 'unshaded')
        self.assertNotIn('category', record['cities']['takamatsu'])
        morning = self.at + dt.timedelta(minutes=15)
        self.assertIs(jma.fresh_snapshot(record, self.date, morning), record)
        with self.assertRaisesRegex(ValueError, 'expired'):
            jma.fresh_snapshot(record, self.date, morning + dt.timedelta(minutes=30))

    def test_a_bad_tile_is_unavailable_without_discarding_other_point(self):
        def partial(url):
            return b'error page' if url.endswith('/893/407.png') else self.fetch(url)

        record = jma.collect_display(self.at, partial)
        self.assertEqual(record['cities']['tokyo_minato']['status'], 'shaded')
        self.assertEqual(record['cities']['takamatsu']['status'], 'unavailable')

    def test_reader_pins_snapshot_to_its_separate_git_commit(self):
        record = jma.collect_display(self.at, self.fetch)
        commit = 'a' * 40
        with patch.object(read_bundle, 'get_bytes', side_effect=[
            json.dumps({'object': {'sha': commit}}).encode(), json.dumps(record).encode(),
        ]) as get, patch.object(read_bundle.dt, 'datetime', wraps=dt.datetime) as clock:
            clock.now.return_value = self.at + dt.timedelta(minutes=15)
            self.assertEqual(read_bundle.read_kikikuru('c933103/weather', self.date)['data_commit'],
                             commit)
        self.assertTrue(get.call_args_list[0].args[0].endswith('/heads/data-kikikuru'))
        self.assertIn(f'/{commit}/', get.call_args_list[1].args[0])


if __name__ == '__main__':
    unittest.main()
