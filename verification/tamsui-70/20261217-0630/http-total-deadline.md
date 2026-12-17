# Weather #70: real HTTP I/O and absolute deadline control, 2026-12-17 06:30 UTC

This test uses a loopback HTTP server and the previously captured, official CWA F-A0021-001 file, not a second live issuance and not a hosted or production fallback run. The server uses no real credential and cannot contact any outside service; curl is an independent control, not a proposed production dependency.

- Base draft ff3081de62254669867174e67e2ad9736eee865f, collect.py git blob f6e6f4d71d998c1a0f6e909abd931e838fc373c0.
- Apply the exact `selective-cwa.patch` from [previous evidence](https://github.com/c933103/weather/blob/728c99ca2c75b5412190fe38027e916049773b17/verification/tamsui-70/20261216-2230/selective-cwa-fallback.json) (Git blob c052e6d0007c3d5fe426c68314e8ed59755a9ed2); resulting collect.py blob 0ad134c98ec4d86720f58c78e0a8d7c26c372700. Retain exact pinned repo imports in PYTHONPATH. Save the Python section as replay_http.py, then run `python replay_http.py OFFICIAL_FILE.xml` using the source SHA pinned in the script. Times below are local observations, not deadlines promised for a hosted computer.
- Complete real file (19,635,459 bytes) passes in all four repeats, retains only 106,929 district bytes, and returns only Dec 18 10:57, 17:20, 23:46 Taipei time. All three datum fields agree with the [official table](https://www.cwa.gov.tw/V8/C/M/Fishery/tide_30day_MOD/T500010.html). This is the Dec 18 05:00 through Dec 19 05:00 Asia/Taipei (06:00 JST edition) half-open window.
- Actual HTTP truncation at 12,000,000 bytes with the original advertised Content-Length fails closed in all four repeats. Delaying headers 0.43 s then the first body bytes another 0.48 s also fails closed, but the candidate returns at 0.912–0.930 s for a 0.650 s edition budget: the socket timeout is per blocking operation, while the monotonic deadline isn't checked until after the blocking read. No late data were accepted. An independent curl total-time control returns exit 28 in 0.660–0.704 s with zero body bytes; the complete control matches the original bytes in all four repeats. Receiving an HTTP 200 is not sufficient.
- Next: enforce a whole-transfer deadline across headers and body, including late blocked reads, without changing status, size, full XML, identity, time, or secret-handling gates. Verify against a second genuine issuance and hosted fallback; separately verify live direct HTML/markup. No PR branch, main, deployment, or forecast publication changed.

### Observed repeats

```json
{
  "full": {
    "samples": [
      0.534,
      0.644,
      0.566,
      0.562
    ],
    "first": {
      "ok": true,
      "http_status": 200,
      "error": null,
      "wall_s": 0.534,
      "retained": 106929,
      "events": [
        {
          "time": "2026-12-18T02:57:00+00:00",
          "kind": "low",
          "height_twvd": -90,
          "height_local_msl": -81,
          "height_chart_datum": 102
        },
        {
          "time": "2026-12-18T09:20:00+00:00",
          "kind": "high",
          "height_twvd": 99,
          "height_local_msl": 107,
          "height_chart_datum": 291
        },
        {
          "time": "2026-12-18T15:46:00+00:00",
          "kind": "low",
          "height_twvd": -103,
          "height_local_msl": -94,
          "height_chart_datum": 89
        }
      ]
    }
  },
  "truncated": {
    "samples": [
      0.31,
      0.467,
      0.361,
      0.331
    ],
    "first": {
      "ok": false,
      "http_status": 200,
      "error": {
        "code": "CWA_TIDE_TRANSFER_OR_XML"
      },
      "wall_s": 0.31,
      "retained": 0,
      "events": null
    }
  },
  "slow": {
    "samples": [
      0.93,
      0.912,
      0.927,
      0.912
    ],
    "first": {
      "ok": false,
      "http_status": 200,
      "error": {
        "code": "CWA_TIDE_TRANSFER_OR_XML"
      },
      "wall_s": 0.93,
      "retained": 0,
      "events": null
    }
  },
  "total_time_control_full": {
    "samples": [
      0.193,
      0.087,
      0.131,
      0.052
    ],
    "first": {
      "exit": 0,
      "wall_s": 0.193,
      "bytes": 19635459
    }
  },
  "total_time_control_slow": {
    "samples": [
      0.66,
      0.704,
      0.661,
      0.679
    ],
    "first": {
      "exit": 28,
      "wall_s": 0.66,
      "bytes": 0
    }
  }
}
```

### Reproducer

```python
"""Loopback HTTP only; archived public fixture, no credentials or production actions."""
import datetime as dt
import hashlib
import http.server
import json
from pathlib import Path
import sys
import subprocess
import threading
import time
from unittest.mock import patch
import collect as candidate

xml = Path(sys.argv[1]).read_bytes()
assert hashlib.sha256(xml).hexdigest() == 'a4ac7ef4e2dead27bf745aba4c5c246d055d602b14054e2a4d3ff6737ed6dcdc'

class Server(http.server.ThreadingHTTPServer):
    daemon_threads = True

class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self,*args): pass
    def do_GET(self):
        mode = self.path.split('?',1)[0]
        slow = mode == '/slow'
        truncated = mode == '/truncated'
        if slow: time.sleep(.43)
        self.send_response(200)
        self.send_header('Content-Length',str(len(xml)))
        self.end_headers()
        try:
            if slow:
                time.sleep(.48)
                self.wfile.write(xml[:4096])
            else:
                self.wfile.write(xml[:12_000_000] if truncated else xml)
        except (BrokenPipeError,ConnectionResetError):
            pass

srv=Server(('127.0.0.1',0),Handler)
threading.Thread(target=srv.serve_forever,daemon=True).start()
try:
    rows={}
    for mode in ('full','truncated','slow'):
        start=dt.datetime.fromisoformat('2026-12-18T06:00:00+09:00') if mode!='slow' else dt.datetime.now(dt.timezone.utc)+dt.timedelta(seconds=.65)
        end=start+dt.timedelta(days=1)
        with patch.object(candidate,'CWA_TIDE_FILE_URL',f'http://127.0.0.1:{srv.server_port}/{mode}'):
            t0=time.monotonic()
            result=candidate.request_cwa_tide_file('fixture',start,end)
            elapsed=time.monotonic()-t0
        events=candidate.cwa_tide_datastore(result,start,end) if result['ok'] else None
        rows[mode]={'ok':result['ok'],'http_status':result['http_status'],'error':result['error'],'wall_s':round(elapsed,3),'retained':len(result['response'].encode()) if result['response'] else 0,'events':events}
    assert rows['full']['ok'] and len(rows['full']['events'])==3
    assert not rows['truncated']['ok'] and not rows['slow']['ok']
    assert rows['slow']['wall_s']>.75, rows['slow']
    # Compare a true total transport limit, not a proposed production dependency.
    for mode in ('full','slow'):
        t0=time.monotonic()
        result=subprocess.run(['curl','--silent','--noproxy','*','--max-time','0.65',
                               f'http://127.0.0.1:{srv.server_port}/{mode}'],
                              capture_output=True,timeout=2)
        elapsed=time.monotonic()-t0
        rows['total_time_control_'+mode]={'exit':result.returncode,'wall_s':round(elapsed,3),'bytes':len(result.stdout)}
        if mode=='full': assert result.returncode==0 and result.stdout==xml
        else: assert result.returncode==28 and len(result.stdout)==0 and elapsed<.82
    print(json.dumps(rows,indent=2,ensure_ascii=False))
finally:
    srv.shutdown()
    srv.server_close()
```
