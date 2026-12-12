import datetime as dt,json,unittest
from pathlib import Path
from dated_recovery import load_dated, choose, time
from read_bundle import validate_manifest_identity
P=Path(__file__).parent/'fixture'
DAY='2026-12-13'
RUN='20261212T200711Z-dot-0506'
AS_OF=time('2026-12-12T21:00:00+00:00')
NEWER='20261212T200801Z-dot-0506'

class Replay(unittest.TestCase):
    def setup(self, alter=lambda m:None, files=None):
        files=files or {}
        def load(path,limit):
            run,name=path.split('/')[-2:]
            if run==NEWER:
                return b'{not json'
            if name=='manifest.json':
                m=json.loads((P/name).read_bytes()); alter(m); data=json.dumps(m).encode()
            elif name in files:
                data=files[name]
            else:
                data=(P/name).read_bytes()
            return data[:limit]
        return load
    def dated(self,alter=lambda m:None,files=None):
        return load_dated(DAY,RUN,self.setup(alter,files),AS_OF)
    def test_exact_dec13(self):
        m,c,e,f=self.dated()
        self.assertFalse(m['quality']['ready'])
        self.assertEqual(m['quality']['state'],'partial')
        self.assertIsNone(c['workflow_run_id'])
        self.assertEqual(c['source_raw_sha256'],m['source_raw_original']['sha256'])
        self.assertNotEqual(c['source_raw_sha256'],m['sanitized_raw_archive_entry']['sha256'])
        self.assertEqual(len([n for n in f if n.endswith('.png')]),3)
        self.assertEqual(len([n for n in f if n.endswith('.svg')]),3)
        self.assertEqual(len([n for n in f if n.endswith('.md')]),4)
        self.assertEqual(e['official_outlook']['target_date_jst'],DAY)
        h=c['official_hazards']
        self.assertEqual(h['regional']['wra_urban_inundation']['status'],'unassessed')
        self.assertEqual(h['regional']['wra_river_level']['status'],'unassessed')
        self.assertEqual(h['cities']['takamatsu']['status'],'caution')
        self.assertIn('15.2~25.9 | 18.3~26.7 | 6.5~9.6 | 9.9~14.1',f['table1.md'].decode())
        self.assertEqual(m['source_status']['jma/kagawa_warnings']['freshness']['status'],'stale')
        self.assertFalse(m['source_status']['ncdr/wra_river_active_relay']['ok'])
        print('TABLE 1',f['table1.md'].decode())
    def test_canonical_validator_cannot_read_dated_manifest(self):
        with self.assertRaisesRegex(ValueError,'UNSUPPORTED_SCHEMA'):
            validate_manifest_identity(json.loads((P/'manifest.json').read_bytes()),DAY)
    def test_canonical_priority(self):
        self.assertEqual(choose(lambda:'ok',DAY,lambda d: self.fail('must not list'),self.setup(),AS_OF),('canonical','ok',[]))
    def test_falls_through_corrupt_newest(self):
        def stale(): raise ValueError('WRONG_REPORT_DATE')
        name,bundle,failures=choose(stale,DAY,lambda d:[RUN,NEWER],self.setup(),AS_OF)
        self.assertEqual(name,RUN)
        self.assertEqual([name for name,_ in failures],['canonical',NEWER])
    def test_invalid_checksum(self):
        name='chart.png'
        b=(P/name).read_bytes()
        with self.assertRaisesRegex(ValueError,'DATASET_CHECKSUM_MISMATCH'):
            self.dated(files={name:b[:-1]+bytes([b[-1]^1])})
    def test_wrong_date(self):
        with self.assertRaisesRegex(ValueError,'RECOVERY_IDENTITY'):
            self.dated(lambda m:m.update(target_date_jst='2026-12-12'))
    def test_wrong_window(self):
        with self.assertRaisesRegex(ValueError,'RECOVERY_WINDOW'):
            self.dated(lambda m:m.update(window_end_utc='2026-12-13T23:00:00+00:00'))
    def test_late_preparation(self):
        with self.assertRaisesRegex(ValueError,'RECOVERY_PREPARATION'):
            self.dated(lambda m:m['products'].update(prepared_at_utc='2026-12-12T21:01:00Z'))
    def test_optional_aifs_absent(self):
        def hide(m):
            m['products']['chart_aifs_ready']=False
            for n in ('chart_aifs.png','chart_aifs.svg'):
                del m['files'][n]
        self.assertNotIn('chart_aifs.png',self.dated(hide)[-1])
    def test_wrong_provenance_input(self):
        def wrong(m): m['source_raw_original']=m['sanitized_raw_archive_entry']
        with self.assertRaisesRegex(ValueError,'CALCULATION_INPUT_MISMATCH'):
            self.dated(wrong)

if __name__=='__main__': unittest.main(verbosity=2)
