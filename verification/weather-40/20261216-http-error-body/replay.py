"""Offline Weather #40 error-body replay. No sockets, real upstream, or publication.
Functions below are copied verbatim from scripts/collect.py, main
d6e64fcadf17ada3ecf0d93587b8c2d8e922ea14, blob 9a45f8a4bc4c318d6468acae8da34b3d6a39264a.
"""
import datetime as dt
import errno
from email.utils import parsedate_to_datetime
import http.client
import io
import json
import re
import socket
from threading import Lock
import time
import urllib.error
import urllib.parse
import urllib.request
from unittest.mock import patch

UTC = dt.timezone.utc
MAX_PROVIDER_RETRY_WAIT = 20
CITIES = ()
def iso_now():
    return dt.datetime.now(UTC).isoformat()

STOCK = "def transient_network_error(exc):\n    reason = exc.reason if isinstance(exc, urllib.error.URLError) else exc\n    return (isinstance(reason, (TimeoutError, ConnectionResetError, ConnectionAbortedError,\n                               BrokenPipeError))\n            or (isinstance(reason, socket.gaierror) and reason.errno == socket.EAI_AGAIN)\n            or (isinstance(reason, OSError) and reason.errno in (\n                errno.ETIMEDOUT, errno.ECONNREFUSED, errno.ENETUNREACH, errno.EHOSTUNREACH)))\n\n\ndef retry_after_seconds(value, now):\n    if not value:\n        return None\n    value = value.strip()\n    if re.fullmatch(r'[0-9]+', value):\n        # More than eight significant digits is unambiguously over any run budget.\n        digits = value.lstrip('0')\n        return int(digits or '0') if len(digits) <= 8 else 100_000_000\n    try:\n        when = parsedate_to_datetime(value)\n        if when.tzinfo is None:\n            when = when.replace(tzinfo=UTC)\n        return max(0, math.ceil((when - now).total_seconds()))\n    except (ValueError, TypeError, OverflowError):\n        return None\n\n\nclass RateLimitCooldown:\n    \"\"\"Share 429 cooldowns between workers of this collection, by HTTP host.\"\"\"\n\n    def __init__(self):\n        self._until = {}\n        self._lock = Lock()\n\n    def extend(self, host, seconds):\n        with self._lock:\n            self._until[host] = max(self._until.get(host, 0), time.monotonic() + seconds)\n\n    def remaining(self, host):\n        with self._lock:\n            return max(0, self._until.get(host, 0) - time.monotonic())\n\n\ndef is_open_meteo(url):\n    host = urllib.parse.urlsplit(url).hostname or ''\n    return host == 'open-meteo.com' or host.endswith('.open-meteo.com')\n\n\ndef collection_job_priority(item):\n    name, (url, _, _) = item\n    if not is_open_meteo(url):\n        return 0  # Separate executor; preserve its existing ordering.\n    city, _, product = name.partition('/')\n    if city in CITIES:\n        if product in ('ifs', 'gfs', 'air'):\n            return 1  # Serve the full 24-hour city set before optional work.\n        if product == 'ifs_long':\n            return 2  # Chart source shares the city forecast API.\n    return 3\n\n\ndef request(url, params=None, retries=2, method='GET', *, timeout=25, cooldown=None,\n            wait_budget=MAX_PROVIDER_RETRY_WAIT, record_completion=False):\n    if params and method == 'GET':\n        url += ('&' if '?' in url else '?') + urllib.parse.urlencode(params)\n    records = []\n    host = urllib.parse.urlsplit(url).hostname\n    retry_wait_remaining = wait_budget\n    for attempt in range(retries + 1):\n        result = {'url': url, 'method': method, 'fetched_at_utc': iso_now(), 'ok': False,\n                  'http_status': None, 'response': None, 'error': None,\n                  'issued_at_utc': None, 'model_initialized_at_utc': None}\n        retry_after = None\n        while cooldown is not None:\n            remaining = cooldown.remaining(host)\n            if remaining <= 0:\n                break\n            if remaining > retry_wait_remaining:\n                if records:\n                    result = previous\n                else:\n                    result['error'] = {'code': 'PROVIDER_COOLDOWN',\n                                       'message': 'Host cooldown exceeds the request wait budget'}\n                result['retry_skipped'] = 'provider_cooldown'\n                result['attempts'] = records\n                return result\n            time.sleep(remaining)\n            retry_wait_remaining -= remaining\n        started = time.monotonic()\n        try:\n            req = urllib.request.Request(url, data=urllib.parse.urlencode(params or {}).encode() if method == 'POST' else None, headers={\n                'User-Agent': 'EastAsiaWeatherDaily/3.0 (github.com/c933103/weather)',\n                'Accept': 'application/json,text/plain,text/html;q=0.8,*/*;q=0.5',\n                **({'X-Requested-With': 'XMLHttpRequest', 'Referer': 'https://ocean.cwa.gov.tw/V2/sailing_forecast'} if method == 'POST' and url.startswith('https://ocean.cwa.gov.tw/') else {}),\n            })\n            with urllib.request.urlopen(req, timeout=timeout) as response:\n                body = response.read(12_000_000)\n                result['http_status'] = response.status\n                result['response_content_type'] = response.headers.get('Content-Type')\n                result['last_modified_header'] = response.headers.get('Last-Modified')\n                text = body.decode('utf-8-sig', errors='replace')\n                try:\n                    result['response'] = json.loads(text)\n                except json.JSONDecodeError:\n                    result['response'] = text\n                if record_completion:\n                    result['response_completed_at_utc'] = iso_now()\n                result['ok'] = True\n        except urllib.error.HTTPError as exc:\n            result['http_status'] = exc.code\n            retry_after = retry_after_seconds((exc.headers or {}).get('Retry-After'),\n                                             dt.datetime.now(UTC))\n            if retry_after is not None:\n                result['retry_after_seconds'] = retry_after\n            if cooldown is not None and exc.code == 429:\n                cooldown.extend(host, retry_after if retry_after is not None else 2 ** attempt)\n            with exc:\n                text = exc.read(3000).decode('utf-8', errors='replace')\n            try:\n                result['response'] = json.loads(text)\n            except json.JSONDecodeError:\n                result['response'] = text\n            result['error'] = {'code': 'HTTP_ERROR', 'message': str(exc)}\n        except (urllib.error.URLError, TimeoutError, OSError) as exc:\n            result['error'] = {'code': 'NETWORK_ERROR', 'message': str(exc)[:500]}\n            result['transient_network_error'] = transient_network_error(exc)\n        result['elapsed_seconds'] = round(time.monotonic() - started, 3)\n        previous = result\n        retryable = not result['ok'] and result['http_status'] in (None, 429, 500, 502, 503, 504)\n        delay = retry_after if retry_after is not None else 2 ** attempt\n        budget_exceeded = retryable and attempt < retries and delay > retry_wait_remaining\n        if budget_exceeded:\n            result['retry_skipped'] = 'retry_wait_budget'\n        records.append({k: v for k, v in result.items() if k != 'response'})\n        if not retryable or budget_exceeded or attempt == retries:\n            break\n        # For a managed 429 the next attempt waits on the common host cooldown.\n        # Other retryable statuses retain their own wait rather than delaying other sources.\n        if cooldown is None or result['http_status'] != 429:\n            time.sleep(delay)\n            retry_wait_remaining -= delay\n    result['attempts'] = records\n    return result"
before = """            with exc:
                text = exc.read(3000).decode('utf-8', errors='replace')
            try:
                result['response'] = json.loads(text)
            except json.JSONDecodeError:
                result['response'] = text"""
after = """            try:
                with exc:
                    text = exc.read(3000).decode('utf-8', errors='replace')
            except (OSError, http.client.HTTPException) as body_error:
                result['error_body_read_failed'] = type(body_error).__name__
            else:
                try:
                    result['response'] = json.loads(text)
                except json.JSONDecodeError:
                    result['response'] = text"""
assert STOCK.count(before) == 1
def load(source):
    env = dict(globals())
    exec(source, env)
    return env['request'], env['RateLimitCooldown']

def stub_error(code, problem=None):
    class Body(io.BytesIO):
        def read(self, n):
            if problem is not None:
                raise problem
            return super().read(n)
    return urllib.error.HTTPError('https://fixture.invalid/data', code, 'fixture',
                                  {'Retry-After':'120'}, Body(b'{"message":"maintenance"}'))

class Good(io.BytesIO):
    status = 200
    headers = {'Content-Type':'application/json'}

checks = []
for mode, source in [('stock', STOCK), ('candidate', STOCK.replace(before, after))]:
    request, Cooldown = load(source)
    for code, error in [
        (429, TimeoutError('fixture timeout')),
        (503, http.client.IncompleteRead(b'fixture')),
        (429, None),
        (404, ConnectionResetError('fixture reset')),
    ]:
        c = Cooldown()
        with patch.object(urllib.request, 'urlopen', side_effect=[stub_error(code,error), Good(b'{"valid":true}')]) as fetch:
            try:
                result = request('https://fixture.invalid/data', cooldown=c, wait_budget=3)
            except (OSError,http.client.HTTPException) as exc:
                result = None
                assert error is exc
            if mode == 'stock' and error is not None:
                assert result is None
            else:
                assert result['http_status']==code and result['retry_after_seconds']==120 and not result['ok']
                assert len(result['attempts']) == 1
                assert bool(result.get('error_body_read_failed')) == bool(error)
                assert result.get('retry_skipped') == ('retry_wait_budget' if code in (429,503) else None)
                assert result['response'] == ({'message':'maintenance'} if error is None else None)
            if code==429:
                sibling=request('https://fixture.invalid/sibling',cooldown=c,wait_budget=3)
                assert sibling['retry_skipped']=='provider_cooldown' and sibling['attempts']==[]
            assert request('https://independent.invalid/data',cooldown=c)['response']=={'valid':True}
            assert fetch.call_count==2
        checks.append([mode,code,type(error).__name__ if error else 'normal body',
                       result and result['http_status'],result and len(result['attempts'])])
print(json.dumps(checks))
