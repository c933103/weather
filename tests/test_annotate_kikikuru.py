import datetime as dt
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import annotate_kikikuru as consumer
import jma_kikikuru as jma
import read_kikikuru as reader
from test_jma_kikikuru import recorded_point

TABLE = '''| | 香港 | 台北 | 東京港区 | 高松 |
|---|---|---|---|---|
| AQI | 100 | 80 | 90 | 50 |
| 特記 | 高PM | 強風 | 霜 | ― |
'''.encode()

class ConsumerTests(unittest.TestCase):
    day = '2027-01-01'
    start = dt.datetime.fromisoformat('2026-12-31T21:00:00+00:00')
    def record(self):
        stamp = '20261231205000'
        receipt = {'target_date_jst': self.day, 'source': jma.MAP,
                   'reader_started_at_utc': self.start.isoformat(),
                   'reader_completed_at_utc': (self.start + dt.timedelta(seconds=10)).isoformat(), 'cities': {}}
        for key in jma.CITY_KEYS:
            point = recorded_point(key, stamp, 'shaded', category='注意') if key == 'tokyo_minato' else {'status':'unavailable', 'reason':'HTTP 404','source_receipt_status':'not_applicable'}
            if point['status'] != 'unavailable':
                point.update(analysis_at_utc='2026-12-31T20:50:00+00:00',
                             collected_at_utc=self.start.isoformat(), route='jma_direct',
                             source_receipt_status='recorded',
                             tile_receipt={'final_url':point['tile_url'], 'sha256':'a'*64},
                             index_receipt={'final_url':jma.INDEX, 'sha256':'b'*64})
            point['report_ja'] = reader.report_text(key,point)
            receipt['cities'][key] = point
        return receipt
    def run_consume(self, receipt=None, table=TABLE):
        return consumer.add_points(table,json.dumps(receipt if receipt is not None else self.record()).encode(),self.day)
    def test_both_statuses_and_existing_cells_preserved(self):
        out, proof = self.run_consume()
        self.assertIn('霜・東京港区（指定地点）注意（05:50 JST解析）'.encode(),out)
        self.assertIn('高松（指定地点）取得不可'.encode(),out)
        self.assertIn('| 高PM | 強風 |'.encode(),out)
        self.assertEqual(proof['edition_phase'],'crossed_cutoff')
        self.assertEqual(proof['output_table_sha256'],consumer.digest(out))
        self.assertEqual(proof['input_table_sha256'],consumer.digest(TABLE))
        self.assertEqual(proof['point_source_receipt_statuses']['takamatsu'],'not_applicable')
    def test_direct_collection_can_start_after_reader_and_must_finish_before_receipt(self):
        r = self.record()
        point = r['cities']['tokyo_minato']
        point['collected_at_utc'] = '2026-12-31T21:00:03+00:00'
        point['collection_completed_at_utc'] = '2026-12-31T21:00:05+00:00'
        self.run_consume(r)
        point['collection_completed_at_utc'] = '2026-12-31T21:00:11+00:00'
        with self.assertRaisesRegex(ValueError,'expired or future'): self.run_consume(r)

    def test_false_report_labels_rejected(self):
        record = self.record()
        record['cities']['takamatsu']['report_ja'] = '危険度の着色表示なし'
        with self.assertRaisesRegex(ValueError,'labels'): self.run_consume(record)
    def test_malformed_receipt_rejected(self):
        mutations = [lambda x: x.update(target_date_jst='2026-12-31'),
                     lambda x: x['cities'].pop('takamatsu'),
                     lambda x: x['cities']['tokyo_minato']['tile_receipt'].update(final_url=jma.INDEX),
                     lambda x: x['cities']['tokyo_minato'].update(coordinates=[0,0]),
                     lambda x: x.update(reader_completed_at_utc='2026-12-31T22:01:00+00:00'),
                     lambda x: x['cities']['tokyo_minato'].update(category='unknown'),
                     lambda x: x['cities']['takamatsu'].update(source_receipt_status='recorded'),
                     lambda x: x['cities']['tokyo_minato'].update(collection_completed_at_utc='2027-01-01T15:01:00+00:00')]
        for mutate in mutations:
            r = self.record()
            mutate(r)
            with self.assertRaises(ValueError): self.run_consume(r)
    def test_duplicate_report_row_or_city_order_rejected(self):
        good,_ = self.run_consume()
        for table in [good,TABLE.replace('東京港区 | 高松'.encode(),'高松 | 東京港区'.encode()), TABLE+TABLE]:
            with self.assertRaises(ValueError): self.run_consume(table=table)
    def test_foreign_remarks_must_not_borrow_a_correct_header(self):
        first = TABLE.split('| 特記'.encode())[0]
        wrong = TABLE.replace('東京港区 | 高松'.encode(), '高松 | 東京港区'.encode())
        for between in (b'', b'\n', b'\nPart 3\n'):
            with self.assertRaises(ValueError):
                self.run_consume(table=first + between + wrong)

    def test_point_expiring_during_read_does_not_drop_other_point(self):
        record = self.record()
        start = self.start - dt.timedelta(seconds=1)
        finished = self.start + dt.timedelta(seconds=1)
        old = recorded_point('takamatsu', '20261231200000', 'unshaded')
        old.update(analysis_at_utc='2026-12-31T20:00:00+00:00',
                   collected_at_utc='2026-12-31T20:45:00+00:00', route='github_sidecar',
                   source_receipt_status='legacy_unrecorded', data_commit='c'*40)
        old['report_ja'] = reader.report_text('takamatsu', old)
        record['cities']['takamatsu'] = old
        final = reader.finalize_receipt(record, start, finished)
        out, proof = self.run_consume(final)
        self.assertEqual(proof['point_statuses'], {'tokyo_minato':'shaded', 'takamatsu':'unavailable'})
        self.assertIn('高松（指定地点）取得不可'.encode(), out)
        self.assertIn('東京港区（指定地点）注意'.encode(), out)
        self.assertNotIn(b'05:00 JST', out)

    def test_post_cutoff_is_explicit_and_unavailable_not_all_clear(self):
        r = self.record()
        r['reader_started_at_utc'] = '2026-12-31T21:05:00+00:00'
        r['reader_completed_at_utc'] = '2026-12-31T21:05:10+00:00'
        for key in jma.CITY_KEYS:
            point = {'status':'unavailable','reason':'test','source_receipt_status':'not_applicable'}
            point['report_ja'] = reader.report_text(key,point)
            r['cities'][key] = point
        out, proof = self.run_consume(r)
        self.assertEqual(proof['edition_phase'],'started_after_cutoff')
        self.assertEqual(out.count('取得不可'.encode()),2)
        self.assertNotIn('着色表示なし'.encode(),out)

if __name__ == '__main__': unittest.main()
