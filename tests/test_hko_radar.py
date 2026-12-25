from contextlib import redirect_stdout
import datetime as dt
import io
import json
import subprocess
import unittest
from unittest.mock import patch
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"scripts"))
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request
from PIL import Image
import hko_radar
from hko_radar import (
    HKT, RadarError, SameHostRedirect, collect, eligible_frames, fetch,
    parse_index, verify_image,
)

def index(*stamps,variant='nradar'):
    return json.dumps({'radar':{'range0':{'image':[f'picture[0][{i}]="rad_256_png/2d256{variant}_{s}.jpg";'
      for i,s in enumerate(stamps)]}}}).encode()

class RadarTests(unittest.TestCase):
    cutoff=dt.datetime(2026,12,26,5,0,tzinfo=HKT)
    def setUp(self):
        b=io.BytesIO()
        Image.new('RGB',(577,400)).save(b,'JPEG')
        self.image=b.getvalue()
    def test_exact_time(self):
        rows=parse_index(index('202612260448','202612260454','202612260500','202612260506'),'nradar')
        selected=eligible_frames(rows,self.cutoff,30)
        self.assertEqual([t.minute for t,p in selected],[0,54,48])
    def test_stale_future_and_day(self):
        for s in ['202612250500','202612260406','202612260506','202612270500']:
            self.assertEqual(eligible_frames(parse_index(index(s),'nradar'),self.cutoff,30),[])
    def test_wrong_variant_range_and_js(self):
        for raw in [index('202612260500',variant='iradar'),
                    index('202612260500').replace(b'picture[0]',b'picture[1]'),
                    index('202612260500').replace(b';',b';alert(1);'),
                    index('202612260500').replace(b'rad_256_png',b'../rad_256_png'),
                    index('202612260500').replace(b'rad_256_png',b'https://evil.invalid'),
                    index('202612260500').replace(b'2d256',b'2d128')]:
            with self.assertRaises(RadarError):parse_index(raw,'nradar')
    def test_duplicate_cadence_invalid_date(self):
        for raw in [index('202612260500','202612260500'),index('202612260501'),
                    index('202613260500'),index('202612260500','202612260454').replace(b'[1]',b'[0]')]:
            with self.assertRaises(RadarError):parse_index(raw,'nradar')
    def test_valid_image_and_bad_image(self):
        self.assertEqual(verify_image(self.image),(577,400))
        for raw in [b'<html>error</html>',self.image[:100],self.image[:-100]]:
            with self.assertRaises(RadarError):verify_image(raw)
        b=io.BytesIO();Image.new('RGB',(256,256)).save(b,'JPEG')
        with self.assertRaises(RadarError):verify_image(b.getvalue())
    def test_latest_not_yet_available(self):
        calls=[]
        def fake(url,*args):
            calls.append(url)
            if 'json' in url:return index('202612260448','202612260454','202612260500'),{}
            if '0500' in url:raise HTTPError(url,404,'not found',{},None)
            return self.image,{}
        raw,meta=collect(self.cutoff,transport=fake)
        self.assertEqual(raw,self.image)
        self.assertEqual(meta['observation_hkt'],'2026-12-26T04:54:00+08:00')
        self.assertEqual(meta['age_minutes_at_cutoff'],6)
        self.assertEqual(len(calls),3)
    def test_unavailable_stale_index_no_image_request(self):
        calls=[]
        def fake(url,*args):calls.append(url);return index('202612260400'),{}
        raw,meta=collect(self.cutoff,transport=fake)
        self.assertIsNone(raw);self.assertEqual(meta['status'],'unavailable')
        self.assertEqual(len(calls),2);self.assertTrue(all('json' in u for u in calls))
    def test_mirror_only_for_ordinary_failure(self):
        def fake(url,*args):
            if 'www.hko.gov.hk' in url:raise HTTPError(url,404,'missing',{},None)
            return (index('202612260500') if 'json' in url else self.image),{}
        raw,meta=collect(self.cutoff,transport=fake)
        self.assertEqual(raw,self.image);self.assertIn('www.weather.gov.hk',meta['image_url'])
    def test_denial_no_mirror(self):
        for code in (401,403,429):
            calls=[]
            def fake(url,*args):calls.append(url);raise HTTPError(url,code,'denied',{},None)
            with self.assertRaises(RadarError):collect(self.cutoff,transport=fake)
            self.assertEqual(len(calls),1)
    def test_shared_deadline_prevents_late_image_or_mirror_request(self):
        now=[0.0];calls=[]
        def fake(url,limit,timeout,kind):
            calls.append((url,timeout));now[0]=46.0
            return index('202612260500'),{}
        with patch('hko_radar.time.monotonic', side_effect=lambda:now[0]):
            raw,meta=collect(self.cutoff,transport=fake)
        self.assertIsNone(raw);self.assertEqual(meta['status'],'unavailable')
        self.assertEqual(len(calls),1);self.assertEqual(calls[0][1],10)
    def test_naive_cutoff_and_bad_limit(self):
        with self.assertRaises(RadarError):collect(dt.datetime(2026,12,26,5,0))
        with self.assertRaises(RadarError):collect(self.cutoff,max_age_minutes=150)

    def test_direct_fallback_on_index_timeout(self):
        calls=[]
        def transport(url,limit,timeout,kind):
            calls.append(url)
            if kind == 'application/json':
                raise TimeoutError('index timeout')
            return self.image,{'Content-Type':'image/jpeg'}
        raw,meta=collect(self.cutoff,transport=transport)
        self.assertEqual(raw,self.image)
        self.assertEqual(meta['source_route'],'direct_cadence')
        self.assertIsNone(meta['index_sha256'])
        self.assertEqual(meta['timestamp_check'],'image_visual_check_required')
        self.assertEqual(meta['observation_hkt'],'2026-12-26T05:00:00+08:00')
        self.assertEqual(len(calls),3)

    def test_worker_transport_error_reaches_direct_fallback(self):
        calls = []

        def run_worker(argv, **kwargs):
            url, limit, timeout, kind = argv[-4:]
            calls.append(kind)
            if kind == 'application/json':
                output = io.StringIO()
                with redirect_stdout(output), patch.object(
                    hko_radar, '_fetch_response', side_effect=URLError('network unavailable')
                ):
                    hko_radar._fetch_worker(url, limit, timeout, kind)
                payload = output.getvalue().encode()
            else:
                payload = b'{"headers": {"Content-Type": "image/jpeg"}}\n' + self.image
            return subprocess.CompletedProcess(argv, 0, payload)

        with patch.object(hko_radar.subprocess, 'run', side_effect=run_worker):
            raw, meta = collect(self.cutoff)
        self.assertEqual(raw, self.image)
        self.assertEqual(meta['source_route'], 'direct_cadence')
        self.assertEqual(calls, ['application/json', 'application/json', 'image/jpeg'])

    def test_direct_fallback_exact_cadence_midnight_and_bound(self):
        cutoff=dt.datetime(2026,12,26,0,1,23,tzinfo=HKT)
        calls=[]
        def transport(url,limit,timeout,kind):
            calls.append(url)
            if kind == 'application/json':raise TimeoutError()
            raise HTTPError(url,404,'missing',{},None)
        raw,meta=collect(cutoff,transport=transport,max_age_minutes=8)
        self.assertIsNone(raw)
        images=[u.split('/')[-1] for u in calls if u.endswith('.jpg')]
        self.assertEqual(images,['2d256nradar_202612260000.jpg']*2+
                         ['2d256nradar_202612252354.jpg']*2)

    def test_direct_refusal_halts_all_requests(self):
        calls=[]
        def transport(url,limit,timeout,kind):
            calls.append(url)
            if kind == 'application/json':raise TimeoutError()
            raise HTTPError(url,429,'denied',{},None)
        with self.assertRaises(RadarError):collect(self.cutoff,transport=transport)
        self.assertEqual(len(calls),3)

    def test_direct_after_timeout_never_uses_malformed_index_or_repeats_valid_index_missing(self):
        calls=[]
        def transport(url,limit,timeout,kind):
            calls.append(url)
            if kind == 'application/json':
                if 'www.hko.gov.hk' in url:raise TimeoutError()
                return b'not JSON',{}
            return self.image,{}
        raw,meta=collect(self.cutoff,transport=transport)
        self.assertEqual(raw,self.image)
        self.assertEqual(meta['source_route'],'direct_cadence')
        self.assertIn('www.hko.gov.hk',meta['image_url'])
        self.assertEqual(len(calls),3)

    def test_direct_shared_deadline(self):
        now=[0.0];calls=[]
        def transport(url,limit,timeout,kind):
            calls.append(url)
            if kind == 'application/json':raise TimeoutError()
            now[0]=46
            return self.image,{}
        with patch('hko_radar.time.monotonic',side_effect=lambda:now[0]):
            raw,meta=collect(self.cutoff,transport=transport)
        self.assertIsNone(raw)
        self.assertEqual(len(calls),3)

    def test_direct_rejects_wrong_size_and_malformed_image(self):
        calls=[]
        wrong=io.BytesIO()
        Image.new('RGB',(256,256)).save(wrong,'JPEG')
        def transport(url,limit,timeout,kind):
            calls.append(url)
            if kind == 'application/json':raise TimeoutError()
            if '0500' in url:return wrong.getvalue(),{}
            if '0454' in url:return b'not JPEG',{}
            return self.image,{}
        raw,meta=collect(self.cutoff,transport=transport)
        self.assertEqual(raw,self.image)
        self.assertEqual(meta['observation_hkt'],'2026-12-26T04:48:00+08:00')
        self.assertEqual(len(calls),7)
        self.assertEqual(len(meta['attempts']),6)

    def test_direct_newest_available_across_hosts(self):
        calls=[]
        def transport(url,limit,timeout,kind):
            calls.append(url)
            if kind == 'application/json':raise TimeoutError()
            if 'www.hko.gov.hk' in url:raise HTTPError(url,404,'missing',{},None)
            return self.image,{}
        raw,meta=collect(self.cutoff,transport=transport)
        self.assertEqual(raw,self.image)
        self.assertEqual(meta['observation_hkt'],'2026-12-26T05:00:00+08:00')
        self.assertIn('www.weather.gov.hk',meta['image_url'])
        self.assertEqual(len(calls),4)

    def test_redirect_closes_original_response(self):
        req = Request('https://www.hko.gov.hk/wxinfo/radars/index.json')
        for status in (301, 302, 303, 307, 308):
            response = io.BytesIO(b'redirect description')

            def follow(handler, request, replacement, code, message, headers):
                self.assertTrue(response.closed)
                self.assertEqual(replacement.read(), b'')
                self.assertIs(request, req)
                self.assertEqual(code, status)
                return 'followed'

            with patch.object(HTTPRedirectHandler, 'http_error_302', follow):
                result = getattr(SameHostRedirect(), f'http_error_{status}')(
                    req, response, status, 'redirect', {},
                )
            self.assertEqual(result, 'followed')

    def test_download_returns_exact_payload_and_retains_http_status(self):
        url = 'https://www.hko.gov.hk/wxinfo/radars/image.jpg'
        headers = {'Content-Type': 'image/jpeg'}
        payload = json.dumps({'headers': headers}).encode() + b'\n' + self.image
        with patch('hko_radar.subprocess.run', return_value=subprocess.CompletedProcess([], 0, payload)) as run:
            self.assertEqual(fetch(url, 10000, 2, 'image/jpeg'), (self.image, headers))
            self.assertEqual(run.call_args.kwargs['timeout'], 2)
        denied = subprocess.CompletedProcess([], 0, b'{"http_status": 429}\n')
        with patch('hko_radar.subprocess.run', return_value=denied):
            with self.assertRaises(HTTPError) as failure:
                fetch(url, 10000, 2, 'image/jpeg')
        self.assertEqual(failure.exception.code, 429)

    def test_worker_timeout_is_reported(self):
        url = 'https://www.hko.gov.hk/wxinfo/radars/image.jpg'
        with patch('hko_radar.subprocess.run', side_effect=subprocess.TimeoutExpired([], 2)):
            with self.assertRaises(TimeoutError):
                fetch(url, 10000, 2, 'image/jpeg')

    def test_decoded_image_after_deadline_is_unavailable(self):
        now = [0.0]

        def transport(url, limit, timeout, kind):
            if kind == 'application/json':
                return index('202612260500'), {}
            return self.image, {}

        def decode(image):
            result = verify_image(image)
            now[0] = 45.1
            return result

        with patch('hko_radar.time.monotonic', side_effect=lambda: now[0]):
            with patch('hko_radar.verify_image', side_effect=decode):
                raw, meta = collect(self.cutoff, transport=transport)
        self.assertIsNone(raw)
        self.assertEqual(meta['status'], 'unavailable')

if __name__=='__main__':
    unittest.main()
