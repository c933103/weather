"""Replay retained official public CWA CAP/Atom data and adversarial alterations."""
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch
from datetime import timedelta
from qualify_ncdr_wra import ACTIVE, clock, ATOM, CAP
from ncdr_cwa_relay import SOURCE_KEY, ATOM_CAP, assess, index, parse_cap, review_source
from collect import collect_wra_sources, compact_official
from official_hazards import summarize, CWA_PUBLIC_MUNICIPAL_SOURCE
from render_tables import render_tables
from xml.etree import ElementTree as ET

FIX = Path(__file__).resolve().parent / 'fixtures' / 'cwa_cap_relay'

def fixture(name, time):
    feed = (FIX / name).read_bytes()
    stamp = clock(time)
    caps = {url:(FIX / url.rsplit('/',1)[-1]).read_bytes()
            for url in index(feed, stamp)[1]}
    return feed, caps, stamp

class CWARelay(TestCase):
    def setUp(self):
        self.feed, self.caps, self.now = fixture('archive-feed.xml','2026-12-26T04:09:00+08:00')
        self.cold = next(u for u in self.caps if 'cold-surge' in u)

    def test_archive_collection_compute_render(self):
        def fetch(url, **kw):
            if url == ACTIVE:
                return self.feed, {'fetched_utc':self.now.isoformat()}
            assert kw['is_cap'] and kw['cwa']
            return self.caps[url], {'fetched_utc':self.now.isoformat()}
        sources = {CWA_PUBLIC_MUNICIPAL_SOURCE: {'ok':True, 'response':(FIX/'archive-cwa-municipal.xml').read_text()}}
        with patch('ncdr_river_relay.get', side_effect=fetch) as g:
            collect_wra_sources(sources)
        self.assertEqual(sum(c.args[0] == ACTIVE for c in g.call_args_list), 1)
        self.assertTrue(sources[SOURCE_KEY]['ok'])
        result = summarize(compact_official(sources), self.now.isoformat(), (self.now+timedelta(days=1)).isoformat())
        taipei = result['cities']['taipei']
        self.assertEqual(taipei['status'],'caution')
        self.assertEqual(taipei['cap_relay_coverage'],'not_complete')
        self.assertEqual(sorted(len(w['affected_subareas']) for w in taipei['active']), [6,6])
        t1,t2 = render_tables({}, {'official_hazards':result})
        self.assertIn('低温', t2.replace('溫','温'))
        self.assertIn('橙色燈號2',t2)
        self.assertIn('黃色燈號',t2)
        self.assertIn('士林區',t2)
        self.assertIn('[CWA CAP・NCDR中継]',t2)
        self.assertIn('12/27 01:00',t2)
        self.assertIn('公式警報一部未検証',t2)

    def test_latest_district_granularity(self):
        f,c,t=fixture('refresh-feed.xml','2026-12-26T13:34:00+08:00')
        out=assess(f,c,t,t)
        self.assertEqual({w['event']:len(w['affected_subareas']) for w in out['warnings']},{'coldSurge':12,'rainfall':2})
        self.assertEqual(out['coverage'],'not_complete')

    def test_scope_and_lifecycle_controls(self):
        for a,b in [(b'weather@cwa.gov.tw',b'other@example.com'),(b'<status>Actual</status>',b'<status>Test</status>'),
                    (b'<scope>Public</scope>',b'<scope>Private</scope>'),(b'<msgType>Update</msgType>',b'<msgType>Error</msgType>'),
                    (b'coldSurge</value>',b'strongWind</value>'),(b'6300300</value>',b'6500300</value>'),
                    ('低溫橙色燈號2'.encode(),'低溫黃色燈號'.encode())]:
            with self.subTest(a=a):
                changed=self.caps[self.cold].replace(a,b)
                self.assertNotEqual(changed,self.caps[self.cold])
                with self.assertRaises(ValueError): parse_cap(changed,self.cold)
        with self.assertRaises(ValueError): parse_cap(self.caps[self.cold],self.cold.replace('https:','http:'))
        with self.assertRaises(ValueError): parse_cap(self.caps[self.cold],self.cold+'?x=1')
        with self.assertRaises(ValueError): parse_cap(b'<!DOCTYPE x>'+self.caps[self.cold],self.cold)
        with self.assertRaises(ValueError): assess(self.feed,{self.cold:self.caps[self.cold]},self.now,self.now)
        with self.assertRaises(ValueError): assess(self.feed,self.caps,self.now,self.now+timedelta(hours=1))

    def test_update_cancels_older_district_tiers(self):
        f,c,t=fixture('refresh-feed.xml','2026-12-26T13:34:00+08:00')
        root=ET.fromstring(f)
        old=ET.fromstring(self.feed)
        root.append(next(e for e in old.findall(ATOM+"entry") if e.find(ATOM+"link").get("href")==self.cold))
        result=assess(ET.tostring(root),{**c,self.cold:self.caps[self.cold]},t,t)
        self.assertEqual(sum(len(w['affected_subareas']) for w in result['warnings'] if w['event']=='coldSurge'),12)

    def test_no_all_clear_on_empty(self):
        root=ET.fromstring(self.feed)
        for entry in root.findall(ATOM+'entry'): root.remove(entry)
        out=assess(ET.tostring(root),{},self.now,self.now)
        self.assertEqual(out['state'],'unassessed')
        self.assertEqual(out['coverage'],'not_complete')

    def test_receipt_revalidation(self):
        source={'ok':True,'url':ACTIVE,'response':{'feed_xml':self.feed.decode(),'caps':{u:v.decode() for u,v in self.caps.items()}}, 'fetched_at_utc':self.now.isoformat()}
        self.assertEqual(review_source(source,self.now)['state'],'unassessed')
        source['response']['cap_fetched_utc']={u:self.now.isoformat() for u in self.caps}
        self.assertEqual(review_source(source,self.now)['state'],'positive_only')
        source['response']['cap_fetched_utc'][self.cold]=(self.now-timedelta(seconds=1)).isoformat()
        self.assertEqual(review_source(source,self.now)['state'],'unassessed')


    def test_cancel_has_no_positive_and_removes_referenced_old(self):
        root=ET.fromstring(self.caps[self.cold])
        root.find(CAP+'identifier').text='CWA-Weather_cold-surge_202612260350001'
        root.find(CAP+'sent').text='2026-12-26T03:50:00+08:00'
        root.find(CAP+'msgType').text='Cancel'
        root.find(CAP+'references').text='weather@cwa.gov.tw,CWA-Weather_cold-surge_202612252238001,2026-12-25T22:38:44+08:00'
        for inf in root.findall(CAP+'info'): root.remove(inf)
        cancel=self.cold.replace('202612252238','202612260350')
        feed=ET.fromstring(self.feed)
        entry=ET.SubElement(feed,ATOM+'entry')
        ET.SubElement(entry,ATOM+'link',rel='alternate',href=cancel)
        ET.SubElement(entry,ATOM+'id').text=root.findtext(CAP+'identifier')
        ET.SubElement(entry,ATOM+'updated').text=root.findtext(CAP+'sent')
        ET.SubElement(ET.SubElement(entry,ATOM+'author'),ATOM+'name').text='中央氣象署'
        ET.SubElement(entry,ATOM_CAP+'status').text='Actual'
        ET.SubElement(entry,ATOM_CAP+'msgType').text='Cancel'
        result=assess(ET.tostring(feed),{**self.caps,cancel:ET.tostring(root)},self.now,self.now)
        self.assertFalse(any(w['event']=='coldSurge' for w in result['warnings']))

    def test_ready_municipal_does_not_hide_cold_CAP(self):
        source={'ok':True,'url':ACTIVE,'response':{'feed_xml':self.feed.decode(),'caps':{u:v.decode() for u,v in self.caps.items()},'cap_fetched_utc':{u:self.now.isoformat() for u in self.caps}}, 'fetched_at_utc':self.now.isoformat()}
        primary={'ok':True,'response':(FIX/'archive-cwa-municipal.xml').read_text()}
        result=summarize({'cwa/official_warning_api':primary,SOURCE_KEY:source},self.now.isoformat(),(self.now+timedelta(days=1)).isoformat())
        self.assertEqual(result['cities']['taipei']['status'],'caution')
        self.assertEqual(sum(len(w['affected_subareas']) for w in result['cities']['taipei']['active'] if w.get('event')=='coldSurge'),12)

    def test_real_red_wind_and_taipei_orange_yellow(self):
        url='https://alerts.ncdr.nat.gov.tw/Capstorage/CWA/2026/Weather_warnings_WIND/fifows_strong-wind_202610232233.cap'
        cap=(FIX/url.rsplit('/',1)[1]).read_bytes()
        parsed=parse_cap(cap,url)
        self.assertEqual({x['level'] for x in parsed['rows']},{'強風橙色燈號','強風黃色燈號'})
        self.assertEqual({x['district'] for x in parsed['rows'] if x['level']=='強風橙色燈號'},{'內湖區','士林區','北投區'})
        self.assertEqual({x['district'] for x in parsed['rows'] if x['level']=='強風黃色燈號'},{'松山區','信義區'})

    def test_documented_rain_level_and_title(self):
        url=next(u for u in self.caps if 'extremely-rain' in u)
        for level,color,rgb in [('豪雨','橙色','255,128,0'),('大豪雨','紅色','255,0,0'),('超大豪雨','紅色','255,0,0')]:
            root=ET.fromstring(self.caps[url])
            info=root.find(CAP+'info')
            fields={x.findtext(CAP+'valueName'):x.find(CAP+'value') for x in info.findall(CAP+'parameter')}
            fields['alert_title'].text='豪雨特報'
            fields['severity_level'].text=level
            fields['alert_color'].text=color
            fields['website_color'].text=rgb
            # A modified control, not a historical rain observation.
            parse_cap(ET.tostring(root),url)
            fields['alert_title'].text=level+'特報' if level!='豪雨' else '大雨特報'
            with self.assertRaises(ValueError): parse_cap(ET.tostring(root),url)

    def test_wind_failure_never_erases_cold_positive(self):
        wind=next(u for u in self.caps if 'strong-wind' in u)
        c=dict(self.caps);c.pop(wind)
        result=assess(self.feed,c,self.now,self.now,errors={wind:'timeout'})
        self.assertEqual(result['product_states']['strongWind'],'unqualified')
        self.assertEqual(result['product_states']['coldSurge'],'positive_only')
        self.assertEqual(sum(len(x['affected_subareas']) for x in result['warnings']),12)
        result=assess(self.feed,{**c,wind:b'<bad/>'},self.now,self.now,errors={})
        self.assertEqual(result['product_states']['strongWind'],'unqualified')
        self.assertEqual(result['product_states']['coldSurge'],'positive_only')

    def test_partial_same_product_never_ignores_cancellation(self):
        root=ET.fromstring(self.feed)
        alternate=self.cold.replace('202612252238','202612260350')
        entry=ET.SubElement(root,ATOM+'entry')
        ET.SubElement(entry,ATOM+'link',rel='alternate',href=alternate)
        out=assess(ET.tostring(root),self.caps,self.now,self.now,errors={alternate:'timeout'})
        self.assertEqual(out['product_states']['coldSurge'],'unqualified')
        self.assertFalse(any(x['event']=='coldSurge' for x in out['warnings']))

    def test_shared_feed_cwa_worker_stall_isolated(self):
        import time
        from ncdr_river_relay import _collect
        from ncdr_river_relay import SOURCE_KEY as WRA
        wind=next(u for u in self.caps if 'strong-wind' in u)
        # Existing real Dec26 WRA index has no eligible river item. Add a witnessed
        # WRA URL to exercise a separate scheduled worker; its actual receipt is
        # checked by the existing WRA parser tests, not as a positive here.
        root=ET.fromstring(self.feed)
        river='https://alerts.ncdr.nat.gov.tw/Capstorage/WRA/2026/highWater/WRA_WaterLevelWarn_20261023220900_0000.cap'
        entry=ET.SubElement(root,ATOM+'entry');ET.SubElement(entry,ATOM+'link',rel='alternate',href=river)
        def fetch(url, **kw):
            if url==ACTIVE: return ET.tostring(root),{'fetched_utc':self.now.isoformat()}
            if url==wind: time.sleep(.20)
            if url==river: return b'<river/>',{'fetched_utc':self.now.isoformat()}
            return self.caps[url],{'fetched_utc':self.now.isoformat()}
        t=time.monotonic()
        with patch('ncdr_river_relay.get',side_effect=fetch),patch('ncdr_river_relay.CAP_BUDGET_SECONDS',.08):
            result=_collect((WRA,SOURCE_KEY))
        self.assertLess(time.monotonic()-t,.16)
        self.assertTrue(result[WRA]['ok'])
        self.assertIn(wind,result[SOURCE_KEY]['response']['cap_errors'])
        self.assertEqual(review_source(result[SOURCE_KEY],self.now)['product_states']['coldSurge'],'positive_only')

    def test_same_event_dedup_keeps_unmatched_municipal_subareas(self):
        from official_hazards import _merge_cwa_cap_taipei
        f,c,t=fixture('refresh-feed.xml','2026-12-26T13:34:00+08:00')
        rain=next(x for x in assess(f,c,t,t)['warnings'] if x['event']=='rainfall')
        primary={'name':'大雨','area_verified':True,'issued_at_utc':rain['issued_at_utc'],
                 'valid_from_utc':rain['effective_utc'],'valid_to_utc':rain['valid_to_utc'],
                 'affected_subareas':['臺北市士林區','臺北市北投區','大安區']}
        result, conflicts=_merge_cwa_cap_taipei([primary],[rain],t)
        self.assertEqual(result[0]['affected_subareas'],['大安區'])
        self.assertEqual(result[1]['affected_subareas'],['士林區','北投區'])
        self.assertFalse(conflicts)

    def test_newer_municipal_overlap_does_not_show_older_district(self):
        from official_hazards import _merge_cwa_cap_taipei
        f,c,t=fixture('refresh-feed.xml','2026-12-26T13:34:00+08:00')
        rain=next(x for x in assess(f,c,t,t)['warnings'] if x['event']=='rainfall')
        primary={'name':'豪雨','area_verified':True,'issued_at_utc':(t-timedelta(minutes=2)).isoformat(),
                 'valid_from_utc':(t-timedelta(minutes=3)).isoformat(),
                 'valid_to_utc':(t+timedelta(hours=5)).isoformat(),'affected_subareas':['士林區']}
        result, conflicts=_merge_cwa_cap_taipei([primary],[rain],t)
        self.assertEqual(result[1]['affected_subareas'],['北投區'])
        self.assertEqual(result[1]['district_codes'],['6301200'])
        self.assertEqual(conflicts[0]['districts'],['士林區'])
        # Missing municipality positive is not affirmative cancellation.
        self.assertEqual(_merge_cwa_cap_taipei([], [rain],t)[0], [rain])


    def test_atom_cap_identity_disagreement_is_product_local(self):
        root=ET.fromstring(self.feed)
        target=next(e for e in root.findall(ATOM+'entry') if e.find(ATOM+'link').get('href')==self.cold)
        target.find(ATOM+'id').text='incorrect-id'
        result=assess(ET.tostring(root),self.caps,self.now,self.now,errors={})
        self.assertEqual(result['product_states']['coldSurge'],'unqualified')
        self.assertFalse(result['warnings'])


    def test_renderer_qualifies_provenance_district_and_time(self):
        from render_tables import _cwa_cap_notice
        row=assess(self.feed,self.caps,self.now,self.now)['warnings'][0]
        self.assertIsNotNone(_cwa_cap_notice(row))
        self.assertIsNone(_cwa_cap_notice({**row,"source_url":"https://example.org/x"}))
        self.assertIsNone(_cwa_cap_notice({**row,"district_codes":["6500000"]*len(row["district_codes"])}))
        self.assertIsNone(_cwa_cap_notice({**row,"valid_at_utc":row["valid_to_utc"]}))
