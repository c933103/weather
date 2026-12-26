import sys, importlib.util, unittest, os
from pathlib import Path
from region_screen import time
base=Path(os.environ['WEATHER_BASE'])/'scripts'
sys.path[:0]=[str(Path(__file__).parent/'candidate/scripts'),str(base)]
import render_tables as candidate
spec=importlib.util.spec_from_file_location('stock',base/'render_tables.py');stock=importlib.util.module_from_spec(spec);spec.loader.exec_module(stock)
A=time('2026-12-26T21:00:00+00:00')
def cw(lat,lon):
 return {'ifs_cyclone_tracks':{'enfo':{'status':'available','cycle_utc':'2026-12-26T12:00:00+00:00','tracks':[{'storm_id':'70W','members':[{'member_number':13,'points':[{'valid_at_utc':'2026-12-27T00:00:00+00:00','lead_hours':12,'latitude':lat,'longitude':lon}]}]}]}}}
class Renderer(unittest.TestCase):
 def test_ogasawara_absent_stock(self):
  self.assertEqual(len(stock._ifs_regional_rows(cw(24.78,141.32),A)),4)
  rows=candidate._ifs_regional_rows(cw(24.78,141.32),A)
  self.assertEqual(len(rows),5);self.assertIn('中心候補あり',rows[-1]);self.assertIn('約0km',rows[-1])
 def test_western_belt_stock_false_negative(self):
  old=stock._ifs_regional_rows(cw(33.59,130.4),A)
  self.assertIn('中心なし',old[-1]);new=candidate._ifs_regional_rows(cw(33.59,130.4),A)
  self.assertIn('中心候補あり',new[3]);self.assertIn('約0km',new[3])
 def test_offshore_island_stock_false_negative(self):
  old=stock._ifs_regional_rows(cw(10+23/60,114+22/60),A)
  self.assertIn('中心なし',old[1]);new=candidate._ifs_regional_rows(cw(10+23/60,114+22/60),A)
  self.assertIn('中心候補あり',new[1]);self.assertIn('約0km',new[1])
 def test_actual_report(self):
  import json
  f=Path(os.environ['WEATHER_FIXTURE'])
  r=json.loads((f/'2026-12-27_raw.json').read_text());c=json.loads((f/'latest/calculated.json').read_text())
  a,b=stock.render_outlook(r,c);x,y=candidate.render_outlook(r,c)
  self.assertEqual(a,x);self.assertEqual(a,(f/'latest/table3.md').read_text())
  self.assertEqual(b,(f/'latest/table4.md').read_text())
  self.assertEqual([line for line in b.splitlines() if 'IFS中心・' not in line],[line for line in y.splitlines() if 'IFS中心・' not in line])
  self.assertIn('70W（モデル内符号）・メンバー13 約820km',y)
  self.assertIn('34kt風域・降雨・海象・発生確率は未評価',y)
if __name__=='__main__':unittest.main()
