import math, unittest
from datetime import datetime, timezone
from region_screen import REGIONS, box_distance, distance, hav, time, samples, screen
A=time('2026-12-26T21:00:00+00:00')
def p(h,lat,lon):
 from datetime import timedelta
 return dict(lead_hours=h,valid_at_utc=(A+timedelta(hours=h)).isoformat(),latitude=lat,longitude=lon)
def stream(*records,status='available'):
 return {'enfo':{'status':status,'cycle_utc':A.isoformat(),'tracks':[{'storm_id':sid,'members':[{'member_number':n,'points':pts}]} for sid,n,pts in records]}}
class Regression(unittest.TestCase):
 def test_offshore_locations(self):
  self.assertEqual(distance(10+23/60,114+22/60,REGIONS['taiwan']),0)
  self.assertEqual(distance(20+42/60,116+43/60,REGIONS['taiwan']),0)
  self.assertEqual(distance(24+45.5/60,141+17.2/60,REGIONS['ogasawara']),0)
 def test_belt_west(self): 
  for a,b in [(33.59,130.40),(34.39,132.46),(34.66,133.92),(34.69,135.19),(34.69,135.50),(34.34,134.05),(35.44,139.64)]: self.assertEqual(distance(a,b,REGIONS['belt']),0)
 def test_union_not_bbox(self):self.assertGreater(distance(16,115,REGIONS['taiwan']),0)
 def test_parallel_edge(self):self.assertAlmostEqual(box_distance(29,141,(20,25,139,143)),hav(29,141,25,141),places=8)
 def test_spherical_meridian(self):
  b=(20,35,130,140); exact=box_distance(27,145,b); approx=min(hav(27,145,20+i*.01,140) for i in range(1501)); self.assertLessEqual(exact,approx+1e-8);self.assertLess(approx-exact,.001)
 def test_missing_breaks(self):self.assertEqual([x[-1] for x in samples([p(0,24,137),p(3,None,None),p(6,24,145)],A)],['actual'])
 def test_gap_breaks(self):self.assertEqual([x[-1] for x in samples([p(0,24,137),p(12,24,145)],A)],['actual'])
 def test_between_native_samples(self):
  x=screen(stream(('70W',1,[p(0,24,138),p(6,24,145)])),A)
  self.assertEqual(x['enfo']['regions']['ogasawara']['nearest']['km'],0)
  self.assertEqual(x['enfo']['regions']['ogasawara']['nearest']['kind'],'interpolated')
 def test_unique_member_across_ids(self):
  pts=[p(6,24,141)]
  x=screen(stream(('70W',5,pts),('71W',5,pts)),A)['enfo']
  self.assertEqual(x['candidate_member_records'],2);self.assertEqual(x['regions']['ogasawara']['members_with_300km_sample'],[5]);self.assertFalse(x['denominator_verified'])
 def test_missing_stream_not_safe(self):
  x=screen(stream(status='unavailable'),A)['enfo'];self.assertIsNone(x['regions']['taiwan']['nearest']);self.assertEqual(x['wind_footprint'],'unassessed')
 def test_longitude_wrap(self):
  out=list(samples([p(0,10,179),p(6,10,-179)],A));self.assertTrue(all(abs(x[2])>178 for x in out))
if __name__=='__main__':unittest.main()

class CoverageRegression(unittest.TestCase):
 def test_stale_tracks_unavailable_not_used(self):
  x=screen(stream(('70W',1,[p(6,24,141)]),status='unavailable'),A)['enfo']
  self.assertIsNone(x['regions']['ogasawara']['nearest'])
 def test_nan_not_valid(self):
  self.assertEqual(list(samples([p(6,float('nan'),140)],A)),[])
