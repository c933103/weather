# Weather #70: transplant bounded file fallback onto the current draft

Evidence only, pinned to `a3a1dac8a2e3e5136a9d08b1175126a5a949c8bd`. The transport and deferred scheduling hunks of the [older selective-file patch](https://github.com/c933103/weather/blob/728c99ca2c75b5412190fe38027e916049773b17/verification/tamsui-70/20261216-2230/selective-cwa-fallback.json) applied to the current draft without context fuzz. Its older HTML row-count design was not applied: this preserves the current continuity predicate and inserts the [identity/header candidate](html-datum-guard.md). The combined candidate places the complete file request and parse in a child process with an edition-bounded wall timeout, plus a parent-side receipt check. It only returns the qualified district and provider metadata, not the product file. The worker receives a token through stdin; this test used a literal placeholder and did not expose provider credentials or access any live service.

Replay used the archived authentic Tamsui district envelope with synthetic padding to reach exactly 19,560,372 bytes (not a full official live XML). The control passed with exact body SHA and events; premature EOF at 12,000,000 bytes, oversized Content-Length, and HTTP 206 returned no data. With a 0.750 s budget, stalled headers and repeated small chunks stopped at 0.759 and 0.754 s including process cleanup, returning no data. Loopback observed a disconnect. Numeric timings are local, not promised hosted deadlines. This tests the actual HTTP and subprocess path, not a hosted 06:00 JST collection or the collector's full provider scheduler.

Open gates: raw CWA HTML identity/units markup (direct browser returned 404), exact combined collector integration with maintenance/critical-path timing and true dated full provider XML, Codex exact-head review and required hosted CI. No PR implementation head, main, website, collection or publication changed in this step.

## Reproduce

Fetch the pinned `scripts/collect.py` and verify Git blob `d04144bc4372883bfd513a0d13dd3a52d03e4c5a`. Save block 1 as `transport-only.patch` and apply `patch -p1 --fuzz=0 < transport-only.patch` from the containing repo root. Restore `district-65000100.xml.gz` from the [archived issuance](https://github.com/c933103/weather/tree/48df70d67f57dc909323c909c42ece173c7a801f/verification/tamsui-70/20261217-2230) and save block 2 as `replay_file.py`. Run `python replay_file.py scripts/collect.py district-65000100.xml.gz isolated-new-directory`. The harness verifies the XML blob, uses loopback only, and anchors its simulated UTC date to the same issuance while real subprocess wall deadlines remain active.

```diff
--- a/scripts/collect.py
+++ b/scripts/collect.py
@@ -11,6 +11,7 @@
 import datetime as dt
 import errno
 from email.utils import parsedate_to_datetime
+from http.client import HTTPException
 import hashlib
 import html
 from html.parser import HTMLParser
@@ -1006,6 +1057,115 @@
         return None
 
 
+CWA_TIDE_FILE_URL = 'https://opendata.cwa.gov.tw/fileapi/v1/opendataapi/F-A0021-001'
+CWA_TIDE_FILE_MAX = 24_000_000
+CWA_TIDE_FILE_CHUNK = 64 * 1024
+
+
+def read_cwa_tide_file(response, deadline):
+    """Read the whole official file, retaining only the target district and metadata."""
+    from xml.parsers import expat
+
+    n = CWA_TIDE_NAMESPACE
+    path = tuple(n + k for k in ('cwaopendata', 'Resources', 'Resource', 'Data', 'TideForecasts', 'Location'))
+    builder = ET.TreeBuilder()
+    parents = []
+    parser = expat.ParserCreate(namespace_separator='}')
+    parser.buffer_text = True
+
+    def tag(name):
+        return '{' + name if '}' in name else name
+
+    def opening(name, attrs):
+        if len(parents) >= 64:
+            raise ValueError('CWA_XML_DEPTH')
+        parents.append(builder.start(tag(name), {tag(k): v for k, v in attrs.items()}))
+
+    def closing(name):
+        item = builder.end(tag(name))
+        if tuple(p.tag for p in parents) == path and item.findtext(n + 'LocationId') != CWA_TAMSUI_LOCATION_ID:
+            parents[-2].remove(item)
+            item.clear()
+        parents.pop()
+
+    def deny_dtd(*args):
+        raise ValueError('CWA_XML_DTD')
+
+    parser.StartElementHandler = opening
+    parser.EndElementHandler = closing
+    parser.CharacterDataHandler = builder.data
+    parser.StartDoctypeDeclHandler = deny_dtd
+    parser.ExternalEntityRefHandler = deny_dtd
+
+    expected = response.headers.get('Content-Length')
+    if expected is not None:
+        expected = int(expected)
+        if not 0 < expected <= CWA_TIDE_FILE_MAX:
+            raise ValueError('CWA_XML_SIZE')
+    reader = getattr(response, 'read1', response.read)
+    size = 0
+    digest = hashlib.sha256()
+    while True:
+        if time.monotonic() >= deadline:
+            raise TimeoutError('CWA_XML_DEADLINE')
+        chunk = reader(CWA_TIDE_FILE_CHUNK)
+        if time.monotonic() >= deadline:
+            raise TimeoutError('CWA_XML_DEADLINE')
+        if not chunk:
+            break
+        size += len(chunk)
+        if size > CWA_TIDE_FILE_MAX:
+            raise ValueError('CWA_XML_SIZE')
+        digest.update(chunk)
+        parser.Parse(chunk, False)
+    if expected is not None and expected != size:
+        raise ValueError('CWA_XML_TRUNCATED')
+    parser.Parse(b'', True)
+    return ET.tostring(builder.close(), encoding='unicode'), size, digest.hexdigest()
+
+
+def request_cwa_tide_file(token, start, end):
+    from xml.parsers.expat import ExpatError
+
+    source = {'url': CWA_TIDE_FILE_URL, 'method': 'GET', 'ok': False, 'http_status': None,
+              'fetched_at_utc': iso_now(), 'response': None, 'error': None,
+              'issued_at_utc': None, 'model_initialized_at_utc': None}
+    remaining = (start - dt.datetime.now(UTC)).total_seconds()
+    if remaining <= 0:
+        source['error'] = {'code': 'CWA_TIDE_EDITION_CLOSED'}
+        return source
+    deadline = time.monotonic() + min(remaining, 35)
+    params = urllib.parse.urlencode({'Authorization': token, 'format': 'XML'})
+    req = urllib.request.Request(CWA_TIDE_FILE_URL + '?' + params, headers={
+        'User-Agent': 'EastAsiaWeatherDaily/3.0 (github.com/c933103/weather)',
+        'Accept': 'application/xml, text/xml, application/octet-stream',
+    })
+    try:
+        with urllib.request.urlopen(req, timeout=min(remaining, 8)) as response:
+            source['http_status'] = response.status
+            if response.status != 200:
+                raise ValueError('CWA_XML_NOT_FULL_RESPONSE')
+            xml_text, size, digest = read_cwa_tide_file(response, deadline)
+            source.update(response_completed_at_utc=iso_now(), upstream_bytes=size,
+                          upstream_sha256=digest)
+        if dt.datetime.fromisoformat(source['response_completed_at_utc']) >= start:
+            source['error'] = {'code': 'CWA_TIDE_EDITION_CLOSED'}
+            return source
+        source.update(ok=True, response=xml_text)
+        if cwa_tide_datastore(source, start, end) is None:
+            source.update(ok=False, response=None, error={'code': 'CWA_TIDE_UNQUALIFIED'})
+            return source
+        source['issued_at_utc'] = dt.datetime.fromisoformat(
+            ET.fromstring(xml_text).findtext(CWA_TIDE_NAMESPACE + 'Sent')).astimezone(UTC).isoformat()
+    except urllib.error.HTTPError as exc:
+        source.update(http_status=exc.code, error={'code': 'CWA_TIDE_HTTP'})
+        exc.close()
+    except (ValueError, ExpatError, OSError, HTTPException):
+        # Never retain untrusted bodies or signed/credential-bearing URLs on error.
+        source.update(ok=False, response=None, error={'code': 'CWA_TIDE_TRANSFER_OR_XML'})
+    return source
+
+
 def tamsui_extrema(sources, start, end):
     result = cwa_tides(sources.get('cwa/tamsui_tides') or {'ok': False}, start, end)
     result['event_source'] = 'cwa/tamsui_tides' if result['ready'] else None
@@ -1159,8 +1319,7 @@
     token = os.getenv('CWA_API_KEY')
     if token:
         # This URL is redacted before serialization, including failed attempts.
-        jobs['cwa/tide_api'] = ('https://opendata.cwa.gov.tw/api/v1/rest/datastore/F-A0021-001',
-                                {'Authorization': token, 'format': 'XML', 'LocationName': '新北市淡水區'}, False)
+        jobs['cwa/tide_api'] = (CWA_TIDE_FILE_URL, {'Authorization': token}, 'CWA_TIDE_XML')
         # Official municipality warning product: W-C0033-001.  Keep the
         # existing public JS as an independent fallback when the API fails.
         jobs['cwa/official_warning_api'] = (
@@ -1220,6 +1379,7 @@
             'quality': {'ready': False, 'core_24h_ready': False, 'air_24h_ready': False,
                         'chart_320h_ready': False, 'reasons': []}}
     jobs = build_jobs(day)
+    tide_fallback = jobs.get('cwa/tide_api')
     cooldown = RateLimitCooldown()
     with (tempfile.TemporaryDirectory(prefix='weather-coastal-') as coastal_cache,
           futures.ThreadPoolExecutor(max_workers=8) as pool,
@@ -1233,6 +1393,9 @@
 
         def submit_source(name, spec, executor, managed=False):
             url, params, kind = spec
+            if kind == 'CWA_TIDE_XML':
+                pending[executor.submit(request_cwa_tide_file, params['Authorization'], start, end)] = name
+                return
             if kind == 'HKO_PNG':
                 # Never write source images into the public output or CI artifact.
                 private = os.getenv('WEATHER_PRIVATE_HKO_DIR')
@@ -1264,6 +1427,8 @@
                 forecast_pending.add(job)
 
         for name, spec in jobs.items():
+            if name == 'cwa/tide_api':
+                continue  # Deferred until the public daily table is qualified.
             phase = collection_job_priority((name, spec))
             if phase:
                 forecast_phases[phase].append((name, spec))
@@ -1309,8 +1474,19 @@
                     root['sources'][name] = sanitize_source(source)
                     source = root['sources'][name]
                 else:
-                    root['sources'][name] = (source if jobs[name][2] == 'HKO_PNG' else
-                        source_freshness(source, now, 24*35 if '27_day' in name else 36))
+                    if jobs[name][2] == 'CWA_TIDE_XML':
+                        issued = source.get('issued_at_utc')
+                        age = (now-dt.datetime.fromisoformat(issued)).total_seconds()/3600 if issued else None
+                        source['freshness'] = {'status': 'unverified' if age is None else
+                                               'current' if -1 <= age <= 36 else 'stale',
+                                               'age_hours': None if age is None else round(age, 2)}
+                        root['sources'][name] = source
+                    else:
+                        root['sources'][name] = (source if jobs[name][2] == 'HKO_PNG' else
+                            source_freshness(source, now, 24*35 if '27_day' in name else 36))
+                if name == 'cwa/tamsui_tides' and tide_fallback is not None:
+                    if not cwa_tides(root['sources'][name], start, end)['ready']:
+                        submit_source('cwa/tide_api', tide_fallback, pool)
                 print(json.dumps({'source': name, 'http': source.get('http_status'),
                                   'ok': source['ok'], 'freshness': source.get('freshness'),
                                   'error_code': (source.get('error') or {}).get('code'),
```

```python
WRAPPER = "def request_cwa_tide_file(token, start, end):\n    \"\"\"Limit the whole transfer (including slow DNS, headers, and body).\"\"\"\n    import subprocess\n\n    safe = {'url': CWA_TIDE_FILE_URL, 'method': 'GET', 'ok': False,\n            'http_status': None, 'fetched_at_utc': iso_now(), 'response': None,\n            'issued_at_utc': None, 'model_initialized_at_utc': None}\n    before = dt.datetime.now(UTC)\n    budget = min(35.0, (start - before).total_seconds())\n    if budget <= 0:\n        safe['error'] = {'code': 'CWA_TIDE_EDITION_CLOSED'}\n        return safe\n    env = {k: os.environ[k] for k in ('HTTPS_PROXY', 'https_proxy', 'HTTP_PROXY',\n           'http_proxy', 'NO_PROXY', 'no_proxy', 'SSL_CERT_FILE', 'SSL_CERT_DIR')\n           if k in os.environ}\n    try:\n        completed = subprocess.run(\n            [sys.executable, str(Path(__file__).resolve()), '--cwa-tide-file-worker'],\n            input=json.dumps([token, start.isoformat(), end.isoformat()]),\n            text=True, encoding='utf-8', env=env, stdout=subprocess.PIPE,\n            stderr=subprocess.DEVNULL, check=True, timeout=budget)\n        outcome = json.loads(completed.stdout)\n        if dt.datetime.now(UTC) >= start:\n            safe['error'] = {'code': 'CWA_TIDE_EDITION_CLOSED'}\n            return safe\n        if not isinstance(outcome, dict) or outcome.get('url') != CWA_TIDE_FILE_URL:\n            raise ValueError('invalid isolated tide result')\n        return outcome\n    except subprocess.TimeoutExpired:\n        safe['error'] = {'code': 'CWA_TIDE_WALL_DEADLINE'}\n    except (subprocess.SubprocessError, OSError, ValueError):\n        safe['error'] = {'code': 'CWA_TIDE_WORKER_FAILED'}\n    return safe\n\n\ndef _cwa_tide_file_worker():\n    token, start, end = json.load(sys.stdin)\n    result = _request_cwa_tide_file_inline(\n        token, dt.datetime.fromisoformat(start), dt.datetime.fromisoformat(end))\n    print(json.dumps(result, ensure_ascii=True), flush=True)\n    return 0\n"
GUARD = "def tide_header_key(value):\n    return re.sub(r\"\\s+\", \"\", value)\n\n\nclass QualifiedCwaTideTables(HTMLParser):\n    \"\"\"Candidate, verified on reconstructed markup, not CWA raw bytes.\"\"\"\n\n    LOCATION = re.compile(r\"(?:新北市)?淡水(?:區)?未來30天潮汐預報\")\n    UNITS = \"潮高單位：公分(cm)\"\n    HEADER_PREFIX = (\"日期\", \"潮汐\", \"時間\")\n    DATUMS = (\"相對臺灣高程系統\", \"相對當地平均海平面\", \"相對海圖\")\n\n    def __init__(self):\n        super().__init__()\n        self.tables = []\n        self.context = \"\"\n        self.headings = []\n        self.heading = None\n        self.depth = 0\n        self.caption = None\n        self.caption_parts = []\n        self.table = None\n        self.nested = False\n\n    def handle_starttag(self, tag, attrs):\n        if not self.depth and tag in {\"h1\", \"h2\", \"h3\", \"h4\", \"h5\", \"h6\"}:\n            self.heading = (tag, [])\n        if tag == \"table\":\n            if self.depth == 0:\n                self.table = TableRows()\n                self.caption_parts = []\n                self.nested = False\n            else:\n                self.nested = True\n            self.depth += 1\n        if self.depth == 1 and tag == \"caption\":\n            self.caption = []\n        if self.depth == 1:\n            self.table.handle_starttag(tag, attrs)\n\n    def handle_data(self, data):\n        if self.depth == 0:\n            self.context += data\n            if self.heading is not None:\n                self.heading[1].append(data)\n        if self.depth == 1:\n            self.table.handle_data(data)\n            if self.caption is not None:\n                self.caption.append(data)\n\n    def handle_endtag(self, tag):\n        if self.depth == 0 and self.heading is not None and self.heading[0] == tag:\n            self.headings.append(tide_header_key(\"\".join(self.heading[1])))\n            self.heading = None\n        if self.depth == 1:\n            self.table.handle_endtag(tag)\n            if tag == \"caption\" and self.caption is not None:\n                self.caption_parts.append(tide_header_key(\"\".join(self.caption)))\n                self.caption = None\n            if tag == \"table\":\n                if not self.nested and not self.table.row and self.table.cell is None:\n                    self.tables.append((self.table.rows, self.headings[-1:],\n                                        self.caption_parts, tide_header_key(self.context)))\n                # A later table needs its own location/unit evidence.\n                self.context = \"\"\n                self.headings = []\n        if self.depth and tag == \"table\":\n            self.depth -= 1\n\n    def qualified_rows(self):\n        valid = []\n        for rows, heading, captions, preamble in self.tables:\n            identity = captions or heading\n            if len(identity) != 1 or not self.LOCATION.fullmatch(identity[0]):\n                continue\n            if heading and not self.LOCATION.fullmatch(heading[0]):\n                continue\n            if (self.UNITS not in preamble\n                    or len(re.findall(r\"潮高單位[：:]\", preamble)) != 1):\n                continue\n            headers = [(i, tuple(map(tide_header_key, row))) for i, row in enumerate(rows)\n                       if tuple(map(tide_header_key, row[:3])) == self.HEADER_PREFIX]\n            if len(headers) != 1:\n                continue\n            i, columns = headers[0]\n            if len(columns) != 6 or set(columns[3:]) != set(self.DATUMS):\n                continue\n            order = [columns[3:].index(name) for name in self.DATUMS]\n            selected = []\n            for row in rows[i + 1:]:\n                if len(row) in (5, 6):\n                    row = row[:-3] + [row[-3 + n] for n in order]\n                selected.append(row)\n            valid.append(selected)\n        return valid[0] if len(valid) == 1 else []\n"
BEFORE = "    parser = TableRows()\n    if source['ok'] and isinstance(source.get('response'), str):\n        parser.feed(source['response'])\n    day = None\n    events = []\n    for row in parser.rows:"
AFTER = "    parser = QualifiedCwaTideTables()\n    if source['ok'] and isinstance(source.get('response'), str):\n        parser.feed(source['response'])\n        parser.close()\n    day = None\n    events = []\n    for row in parser.qualified_rows():"

def apply(text):
    replacements = [
        ("def cwa_tides(source, start, end):", GUARD+"\n\ndef cwa_tides(source, start, end):"),
        (BEFORE, AFTER),
        ("def request_cwa_tide_file(token, start, end):", "def _request_cwa_tide_file_inline(token, start, end):"),
        ("def tamsui_extrema(sources, start, end):", WRAPPER+"\n\ndef tamsui_extrema(sources, start, end):"),
        ("    sys.exit(main())", "    sys.exit(_cwa_tide_file_worker() if sys.argv[1:] == ['--cwa-tide-file-worker'] else main())"),
    ]
    for old,new in replacements:
        assert text.count(old)==1,old[:100]
        text=text.replace(old,new)
    return text


def main():
    import datetime as dt, gzip, hashlib, http.server, importlib.util, json, re, sys, threading, time
    def blob(raw): return hashlib.sha1(b'blob '+str(len(raw)).encode()+b'\0'+raw).hexdigest()
    from pathlib import Path
    prior, archive, work = map(Path, sys.argv[1:])
    code = apply(prior.read_text())
    raw=archive.read_bytes()
    assert blob(raw)=='e1213748742e8d865339c535fcd4e90a1cf266a0'
    xml=gzip.decompress(raw)
    epoch=dt.datetime.fromisoformat('2026-12-18T06:34:00+00:00').timestamp()-time.time()
    code=code.replace('dt.datetime.now(UTC)','_test_utc_now()')
    pos=code.index("JST = ZoneInfo('Asia/Tokyo')")
    code=code[:pos]+f'def _test_utc_now(): return dt.datetime.fromtimestamp(time.time()+{epoch!r},UTC)\n\n'+code[pos:]
    full=xml+b"<!--"+b" "*(19_560_372-len(xml)-7)+b"-->"
    assert len(full)==19_560_372 and full.lstrip().startswith(b"<")
    disconnected=threading.Event()
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self,*args): pass
        def do_GET(self):
            mode=self.path.split("?",1)[0]
            try:
                if mode=="/slow_headers": time.sleep(1.6)
                self.send_response(206 if mode=="/partial" else 200)
                self.send_header('Content-Length',str(24_000_001 if mode=="/oversize" else len(full)))
                self.send_header('Content-Type','application/xml')
                self.end_headers()
                if mode=="/slow_trickle":
                    for i in range(20):
                        self.wfile.write(full[i*64:(i+1)*64]);time.sleep(.1)
                elif mode not in {"/oversize","/partial"}:
                    self.wfile.write(full[:12_000_000] if mode=="/short" else full)
            except (BrokenPipeError, ConnectionResetError):
                disconnected.set()

    work.mkdir()
    # Stub only the unrelated cyclone import; this replay never calls collection.
    (work/"ifs_cyclone.py").write_text("SOURCE_PREFIX='stub'\nSTREAMS=()\ndef collect_tracks(*a): raise AssertionError('not exercised')\n")
    sys.path.insert(0,str(work))
    srv=http.server.ThreadingHTTPServer(('127.0.0.1',0),Handler)
    threading.Thread(target=srv.serve_forever,daemon=True).start()
    try:
        for i, (mode,want,budget) in enumerate([
            ("full",None,3),("short","CWA_TIDE_TRANSFER_OR_XML",3),
            ("oversize","CWA_TIDE_TRANSFER_OR_XML",3),("partial","CWA_TIDE_TRANSFER_OR_XML",3),
            ("slow_headers","CWA_TIDE_WALL_DEADLINE",.75),
            ("slow_trickle","CWA_TIDE_WALL_DEADLINE",.75)]):
            url=f"http://127.0.0.1:{srv.server_port}/{mode}"
            target=work/f"collector_{i}.py"
            text,n=re.subn(r"(?m)^CWA_TIDE_FILE_URL = .*?$", f"CWA_TIDE_FILE_URL = {url!r}",code)
            assert n==1
            target.write_text(text)
            spec=importlib.util.spec_from_file_location(target.stem,target)
            mod=importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            start=dt.datetime.fromtimestamp(time.time()+epoch,dt.timezone.utc)+dt.timedelta(seconds=budget)
            end=start+dt.timedelta(days=1)
            elapsed=time.monotonic()
            r=mod.request_cwa_tide_file('fixture-credential-never-logged',start,end)
            elapsed=time.monotonic()-elapsed
            assert 'fixture-credential-never-logged' not in json.dumps(r)
            if want is None:
                assert r["ok"],r
                assert r["upstream_bytes"]==len(full) and r["upstream_sha256"]==hashlib.sha256(full).hexdigest(),r
                assert mod.cwa_tide_datastore(r,start,end)
                assert (r["response_completed_at_utc"] < start.isoformat())
            else:
                assert not r["ok"] and r["error"]["code"]==want and r["response"] is None,r
                if "slow" in mode: assert elapsed<1.15,elapsed
            print(mode, "qualified" if r["ok"] else r["error"]["code"], round(elapsed,3))
        assert disconnected.wait(2)
        print("loopback client disconnect observed")
    finally:
        srv.shutdown()
        srv.server_close()
if __name__=="__main__":
    main()

```
