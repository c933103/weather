import datetime as dt
from email.utils import format_datetime
import io
import json
from pathlib import Path
import sys
import threading
import unittest
import urllib.error
import urllib.parse
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from collect import (CITY_FORECAST_URL, CITIES, JST, OPEN_METEO_WORKERS, RateLimitCooldown,
                     UTC, build_jobs, collect, is_open_meteo, recover_city_forecasts, request,
                     retry_after_seconds)


def http_error(url, code=429, retry_after=None):
    headers = {} if retry_after is None else {'Retry-After': retry_after}
    return urllib.error.HTTPError(url, code, 'fixture', headers, io.BytesIO(b'{}'))


class Response(io.BytesIO):
    status = 200
    headers = {}


class RetryAfterTests(unittest.TestCase):
    def test_supported_header_forms_and_past_date(self):
        now = dt.datetime(2026, 12, 5, 8, 30, tzinfo=UTC)
        self.assertEqual(retry_after_seconds(' 005 ', now), 5)
        self.assertEqual(retry_after_seconds(format_datetime(now + dt.timedelta(seconds=12), usegmt=True), now), 12)
        self.assertEqual(retry_after_seconds(format_datetime(now - dt.timedelta(seconds=1), usegmt=True), now), 0)
        self.assertGreater(retry_after_seconds('9' * 5000, now), 20)
        for value in (None, '', '-1', '2.5', 'unknown'):
            self.assertIsNone(retry_after_seconds(value, now))

    def test_long_delay_stops_instead_of_clipping(self):
        for header in ('120', 'Wed, 21 Oct 2099 07:28:00 GMT'):
            with self.subTest(header=header):
                with (patch('urllib.request.urlopen', side_effect=http_error(CITY_FORECAST_URL, retry_after=header)) as fetch,
                      patch('collect.time.sleep') as sleep):
                    result = request(CITY_FORECAST_URL)
                fetch.assert_called_once()
                sleep.assert_not_called()
                self.assertFalse(result['ok'])
                self.assertEqual(result['http_status'], 429)
                self.assertEqual(result['retry_skipped'], 'retry_wait_budget')
                self.assertGreater(result['attempts'][0]['retry_after_seconds'], 20)

    def test_bounded_wait_across_multiple_503_responses(self):
        delays = [http_error(CITY_FORECAST_URL, 503, '12'), http_error(CITY_FORECAST_URL, 503, '12')]
        with (patch('urllib.request.urlopen', side_effect=delays) as fetch,
              patch('collect.time.sleep') as sleep):
            result = request(CITY_FORECAST_URL)
        self.assertEqual(fetch.call_count, 2)
        sleep.assert_called_once_with(12)
        self.assertEqual(result['retry_skipped'], 'retry_wait_budget')

    def test_waits_for_http_date_then_retries(self):
        now = dt.datetime(2026, 12, 5, 8, 30, tzinfo=UTC)
        error = http_error(CITY_FORECAST_URL, 503, format_datetime(now + dt.timedelta(seconds=7), usegmt=True))
        with (patch('collect.dt.datetime', wraps=dt.datetime) as clock,
              patch('urllib.request.urlopen', side_effect=[error, Response(b'{}')]) as fetch,
              patch('collect.time.sleep') as sleep):
            clock.now.return_value = now
            result = request(CITY_FORECAST_URL)
        self.assertEqual(fetch.call_count, 2)
        sleep.assert_called_once_with(7)
        self.assertTrue(result['ok'])

    def test_headerless_429_shares_fallback_wait_with_other_jobs_on_same_host(self):
        now = 0
        calls = []

        def sleep(delay):
            nonlocal now
            now += delay

        def fetch(req, **kwargs):
            calls.append((req.full_url, now))
            if len(calls) == 1:
                raise http_error(req.full_url)
            return Response(b'{}')

        gate = RateLimitCooldown()
        other = 'https://flood-api.open-meteo.com/v1/flood'
        next_forecast = CITY_FORECAST_URL + '?next=true'
        with (patch('collect.time.monotonic', side_effect=lambda: now),
              patch('collect.time.sleep', side_effect=sleep),
              patch('urllib.request.urlopen', side_effect=fetch)):
            self.assertFalse(request(CITY_FORECAST_URL, retries=0, cooldown=gate)['ok'])
            self.assertTrue(request(other, cooldown=gate)['ok'])
            self.assertTrue(request(next_forecast, cooldown=gate)['ok'])
        self.assertEqual(calls, [(CITY_FORECAST_URL, 0), (other, 0), (next_forecast, 1)])

    def test_long_cooldown_skips_queued_and_deferred_jobs_without_synthetic_http(self):
        gate = RateLimitCooldown()
        name = 'taipei/ifs'
        day = dt.date(2026, 12, 5)
        job = build_jobs(day)[name]
        with (patch('urllib.request.urlopen', side_effect=http_error(CITY_FORECAST_URL, retry_after='3600')) as fetch,
              patch('collect.FORECAST_RETRY_COOLDOWN', (0, 0))):
            request(CITY_FORECAST_URL, cooldown=gate)
            blocked = request(CITY_FORECAST_URL, cooldown=gate)
            recovered = recover_city_forecasts({name: job},
                {name: {'ok': False, 'transient_network_error': True, 'attempts': []}},
                {name: 0}, cooldown=gate)
        fetch.assert_called_once()
        self.assertEqual(blocked['error']['code'], 'PROVIDER_COOLDOWN')
        self.assertIsNone(blocked['http_status'])
        self.assertEqual(blocked['attempts'], [])
        self.assertEqual(recovered, {})

    def test_full_collection_cyclone_check_honors_city_cooldown(self):
        import contextlib
        import tempfile
        day = dt.date(2026, 12, 5)
        calls = []
        locks = threading.Lock()

        def fetch(req, **kwargs):
            url = req.full_url
            if url.startswith(CITY_FORECAST_URL):
                with locks:
                    calls.append(url)
                if 'hourly=pressure_msl%2Cwind_speed_10m' in url:
                    raise AssertionError('GFS cyclone probe ignored the city cooldown')
                raise http_error(url, retry_after='3600')
            raise http_error(url, 404)

        track = [{'tau_h': 0, 'latitude': 20.0, 'longitude': 130.0,
                  'valid_utc': '2026-12-05T09:00:00Z'}]
        with (tempfile.TemporaryDirectory() as root,
              patch('urllib.request.urlopen', side_effect=fetch),
              patch('coastal.collect_coastal', return_value={}),
              patch('ncdr_river_relay.collect_wra_river_relay', return_value={'http_status': 404, 'ok': False}),
              patch('collect.collect_tracks', return_value={'ok': False, 'status': 'fixture'}),
              patch('collect.jtwc_system_ids', return_value=['31W']),
              patch('collect.parse_warning_track', return_value=track),
              patch('collect.ecmwf_opendata_track_check', return_value={'ok': False}) as independent,
              contextlib.redirect_stdout(io.StringIO())):
            raw = collect(day, Path(root))
        self.assertGreaterEqual(len(calls), 1)
        self.assertLessEqual(len(calls), OPEN_METEO_WORKERS)
        probe = raw['sources']['gfs/cyclone_check_31w']
        self.assertIsNone(probe['http_status'])
        self.assertEqual(probe['attempts'], [])
        self.assertEqual(probe['error']['code'], 'PROVIDER_COOLDOWN')
        independent.assert_called_once()

    def test_limited_first_pass_serves_all_cities_before_optional_products(self):
        import contextlib
        import tempfile
        day = dt.date(2026, 12, 5)
        start = dt.datetime.combine(day, dt.time(6), JST).astimezone(UTC)
        exact_jobs = {
            url + '?' + urllib.parse.urlencode(params): name
            for name, (url, params, _) in build_jobs(day).items()
            if is_open_meteo(url)
        }
        for budget, transient_failure in ((0, False), (12, False), (14, False),
                                          (12, True), (14, True)):
            with self.subTest(budget=budget, transient_failure=transient_failure):
                accepted, attempts, independent = [], [], []
                initial_failures = 0
                lock = threading.Lock()

                def fetch(req, **kwargs):
                    nonlocal initial_failures
                    url = req.full_url
                    if is_open_meteo(url):
                        name = exact_jobs.get(url, url)
                        args = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
                        with lock:
                            if transient_failure and name == 'hong_kong/gfs' and initial_failures < 3:
                                initial_failures += 1
                                raise urllib.error.URLError(TimeoutError('fixture network timeout'))
                            attempts.append(name)
                            if len(accepted) >= budget:
                                raise http_error(url, retry_after='3600')
                            accepted.append(name)
                        fields = args['hourly'][0].split(',')
                        offsets = range(-24, 25) if name.endswith('/ifs') else range(24)
                        data = {
                            'latitude': float(args['latitude'][0]),
                            'longitude': float(args['longitude'][0]),
                            'hourly': {
                                'time': [(start + dt.timedelta(hours=i)).isoformat()
                                         for i in offsets],
                                **{field: [1.0] * len(offsets) for field in fields},
                            },
                        }
                        return Response(json.dumps(data).encode())
                    with lock:
                        independent.append(urllib.parse.urlsplit(url).hostname)
                    raise http_error(url, 404)

                with (tempfile.TemporaryDirectory() as root,
                      patch('urllib.request.urlopen', side_effect=fetch),
                      patch('coastal.collect_coastal', return_value={}),
                      patch('ncdr_river_relay.collect_wra_river_relay',
                            return_value={'http_status': 404, 'ok': False}),
                      patch('collect.collect_tracks',
                            return_value={'ok': False, 'status': 'fixture'}),
                      patch('collect.FORECAST_RETRY_COOLDOWN', (0, 0)),
                      patch('collect.time.sleep'),
                      contextlib.redirect_stdout(io.StringIO())):
                    result = collect(day, Path(root))
                required = {f'{city}/{field}' for city in CITIES
                            for field in ('ifs', 'gfs', 'air')}
                if budget:
                    self.assertEqual(set(accepted[:12]), required)
                    for city in result['cities'].values():
                        for flag in ('core_24h', 'gfs_24h', 'air_24h'):
                            self.assertTrue(city['checks'][flag]['ready'])
                    self.assertTrue(result['quality']['core_24h_ready'])
                    if transient_failure:
                        self.assertEqual(initial_failures, 3)
                        gfs = result['sources']['hong_kong/gfs']
                        self.assertEqual(gfs['attempts'][-1]['phase'], 'recovery')
                        self.assertEqual(len(gfs['attempts']), 4)
                else:
                    self.assertFalse(result['quality']['core_24h_ready'])
                    self.assertEqual(result['sources']['hong_kong/ifs']['http_status'], 429)
                if budget == 14:
                    self.assertEqual(len(accepted[12:]), 2)
                    self.assertTrue(all(name.endswith('/ifs_long') for name in accepted[12:]))
                self.assertFalse(result['quality']['chart_320h_ready'])
                self.assertIn('data.weather.gov.hk', independent)
                self.assertEqual(len(attempts), len(set(attempts)), 'Retried an explicit 3600s cooldown')

    def test_open_meteo_pool_bounded_and_independent_source_gets_through(self):
        # Leave both managed workers occupied until an independent off-provider
        # source runs. More managed workers or a blocked shared pool fails.
        arrived = threading.Event()
        official = threading.Event()
        lock = threading.Lock()
        active = peak = 0
        observed = set()

        def fetch(req, **kwargs):
            nonlocal active, peak
            host = urllib.parse.urlsplit(req.full_url).hostname
            with lock:
                observed.add(host)
            if host in ('api.open-meteo.com', 'air-quality-api.open-meteo.com'):
                with lock:
                    active += 1
                    peak = max(peak, active)
                    if active >= OPEN_METEO_WORKERS:
                        arrived.set()
                if not official.wait(5):
                    raise AssertionError('Independent source starved')
                with lock:
                    active -= 1
            elif host == 'independent.example':
                if not arrived.wait(5):
                    raise AssertionError('Weather workers did not start independently')
                official.set()
            raise http_error(req.full_url, 404)

        day = dt.date(2026, 12, 5)
        jobs = build_jobs(day)
        # Add an independent transport probe without changing built-in jobs.
        jobs['fixture/official'] = ('https://independent.example/source', {}, False)
        import contextlib
        import tempfile
        with (tempfile.TemporaryDirectory() as root,
              patch('collect.build_jobs', return_value=jobs),
              patch('urllib.request.urlopen', side_effect=fetch),
              patch('coastal.collect_coastal', return_value={}),
              patch('ncdr_river_relay.collect_wra_river_relay', return_value={'http_status': 404, 'ok': False}),
              patch('collect.collect_tracks', return_value={'ok': False, 'status': 'fixture'}),
              contextlib.redirect_stdout(io.StringIO())):
            result = collect(day, Path(root))
        self.assertIn('independent.example', observed)
        self.assertEqual(peak, 2)
        self.assertEqual(result['sources']['fixture/official']['http_status'], 404)
        self.assertFalse(result['quality']['core_24h_ready'])


if __name__ == '__main__':
    unittest.main()
