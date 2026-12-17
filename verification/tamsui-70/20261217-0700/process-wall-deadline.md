# Weather #70: bounded isolated subprocess control, 2026-12-17 07:00 UTC

This is a loopback-only evidence experiment, not a production patch, hosted acceptance, a second CWA issuance, or an external request. It puts a parent wall-clock timeout around the same pinned stdlib HTTP and XML path as the [06:30 replay](../20261217-0630/http-total-deadline.md). The child sees only a literal fixture credential and a loopback-only URL; the test forwards no environment secrets. The child returns only result metadata.

- Python 3.12.16. The worker uses `collect.py` blob `0ad134c98ec4d86720f58c78e0a8d7c26c372700` derived from exact draft `ff3081de62254669867174e67e2ad9736eee865f`, and the same official 19,635,459-byte XML SHA-256 `a4ac7ef4e2dead27bf745aba4c5c246d055d602b14054e2a4d3ff6737ed6dcdc`.
- 20 trials. All 12 blocked header, delayed body, and repeated trickle trials stopped in 0.6527–0.6562 s with a nominal 0.650 s budget, including launcher cleanup, no accepted data; local server observed a client disconnect. Earlier non-isolated run of the delay sequence returned in 0.912–0.930 s. All 4 truncated XML trials failed closed without data. All 4 complete XML trials with a 1.30 s budget accepted the same three proper events and full input SHA, taking 0.6427–0.6933 s.
- The successful control ran with a historical test edition and a parent timeout, not proof that healthy responses fit a 0.650 s live budget. Parent timeout is not a real-time guarantee: process creation and kill/reap can add overhead. No production implementation chosen. Compare parent isolation to a maintained async transport before modifying the collector, then run full syntax, secret-handling, current-edition, TLS, hosted, and distinct genuine issuance checks (without exposing credentials).

Restore: build the pinned collector and imports per the 06:30 replay directions; save the Python block as `replay.py` and run `PYTHONPATH=<candidate-module-dir> python replay.py <official-file.xml>`. Every phase serves only a transient local test port.

```python
"""Scratch-only deadline control around the pinned Weather fetch/parser."""
import datetime as dt
import hashlib
import http.server
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time

BASE_ENV = {"PATH": os.environ["PATH"], "PYTHONPATH": os.environ["PYTHONPATH"]}

def worker():
    import collect
    settings = json.load(sys.stdin)
    url = settings["url"]
    if not url.startswith("http://127.0.0.1:"):
        raise ValueError("loopback only")
    collect.CWA_TIDE_FILE_URL = url
    start = dt.datetime.fromisoformat(settings["start"])
    end = start + dt.timedelta(days=1)
    result = collect.request_cwa_tide_file("fixture", start, end)
    events = collect.cwa_tide_datastore(result, start, end) if result["ok"] else None
    print(json.dumps({"ok": result["ok"], "http_status": result["http_status"],
                      "error": result["error"], "sha": result.get("upstream_sha256"),
                      "events": events}, ensure_ascii=False))

def main():
    xml = Path(sys.argv[1]).read_bytes()
    sha = hashlib.sha256(xml).hexdigest()
    assert sha == "a4ac7ef4e2dead27bf745aba4c5c246d055d602b14054e2a4d3ff6737ed6dcdc"
    closed = threading.Event()
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self,*args): pass
        def do_GET(self):
            mode = self.path.split("?",1)[0]
            if mode == "/headers":
                time.sleep(1.1)
            if mode == "/slow":
                time.sleep(.43)
            self.send_response(200)
            self.send_header("Content-Length", str(len(xml)))
            self.end_headers()
            try:
                if mode == "/slow":
                    time.sleep(.48)
                    self.wfile.write(xml[:4096])
                elif mode == "/truncated":
                    self.wfile.write(xml[:12_000_000])
                elif mode == "/drip":
                    for i in range(24):
                        self.wfile.write(xml[i*65536:(i+1)*65536]); time.sleep(.09)
                else:
                    self.wfile.write(xml)
            except (BrokenPipeError, ConnectionResetError):
                closed.set()

    srv = http.server.ThreadingHTTPServer(("127.0.0.1",0),Handler)
    threading.Thread(target=srv.serve_forever,daemon=True).start()
    try:
        results = {}
        for mode in ("full","truncated","headers","slow","drip"):
            rows = []
            for _ in range(4):
                limit = 1.30 if mode in ("full","truncated") else .65
                start = dt.datetime.fromisoformat("2026-12-18T06:00:00+09:00") if mode in ("full","truncated") else dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=limit)
                payload = {"url": f"http://127.0.0.1:{srv.server_port}/{mode}", "start": start.isoformat()}
                t0 = time.monotonic()
                try:
                    p = subprocess.run([sys.executable, __file__, "--worker"], input=json.dumps(payload),
                                       text=True, capture_output=True, env=BASE_ENV, check=True, timeout=limit)
                    row = json.loads(p.stdout)
                    assert time.monotonic() - t0 < limit, row
                except subprocess.TimeoutExpired:
                    row = {"ok": False, "error": "CWA_WALL_DEADLINE", "events": None}
                row["wall_s"] = round(time.monotonic() - t0, 4)
                if mode == "full":
                    assert row["ok"] and len(row["events"]) == 3 and row["sha"] == sha, row
                elif mode == "truncated":
                    assert not row["ok"] and row["error"] == {"code": "CWA_TIDE_TRANSFER_OR_XML"} and row["events"] is None, row
                else:
                    assert row["error"] == "CWA_WALL_DEADLINE" and row["events"] is None and row["wall_s"] < .80, row
                rows.append(row)
            results[mode] = rows
        print(json.dumps({"cases":results,"saw_client_disconnect":closed.is_set()},indent=2,ensure_ascii=False))
    finally:
        srv.shutdown();srv.server_close()

if sys.argv[1] == "--worker":
    worker()
else:
    main()
```

```json
{
  "cases": {
    "full": [
      {
        "ok": true,
        "http_status": 200,
        "error": null,
        "sha": "a4ac7ef4e2dead27bf745aba4c5c246d055d602b14054e2a4d3ff6737ed6dcdc",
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
        ],
        "wall_s": 0.6536
      },
      {
        "ok": true,
        "http_status": 200,
        "error": null,
        "sha": "a4ac7ef4e2dead27bf745aba4c5c246d055d602b14054e2a4d3ff6737ed6dcdc",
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
        ],
        "wall_s": 0.6701
      },
      {
        "ok": true,
        "http_status": 200,
        "error": null,
        "sha": "a4ac7ef4e2dead27bf745aba4c5c246d055d602b14054e2a4d3ff6737ed6dcdc",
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
        ],
        "wall_s": 0.6427
      },
      {
        "ok": true,
        "http_status": 200,
        "error": null,
        "sha": "a4ac7ef4e2dead27bf745aba4c5c246d055d602b14054e2a4d3ff6737ed6dcdc",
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
        ],
        "wall_s": 0.6933
      }
    ],
    "truncated": [
      {
        "ok": false,
        "http_status": 200,
        "error": {
          "code": "CWA_TIDE_TRANSFER_OR_XML"
        },
        "sha": null,
        "events": null,
        "wall_s": 0.3935
      },
      {
        "ok": false,
        "http_status": 200,
        "error": {
          "code": "CWA_TIDE_TRANSFER_OR_XML"
        },
        "sha": null,
        "events": null,
        "wall_s": 0.6063
      },
      {
        "ok": false,
        "http_status": 200,
        "error": {
          "code": "CWA_TIDE_TRANSFER_OR_XML"
        },
        "sha": null,
        "events": null,
        "wall_s": 0.4134
      },
      {
        "ok": false,
        "http_status": 200,
        "error": {
          "code": "CWA_TIDE_TRANSFER_OR_XML"
        },
        "sha": null,
        "events": null,
        "wall_s": 0.3998
      }
    ],
    "headers": [
      {
        "ok": false,
        "error": "CWA_WALL_DEADLINE",
        "events": null,
        "wall_s": 0.6527
      },
      {
        "ok": false,
        "error": "CWA_WALL_DEADLINE",
        "events": null,
        "wall_s": 0.6533
      },
      {
        "ok": false,
        "error": "CWA_WALL_DEADLINE",
        "events": null,
        "wall_s": 0.6562
      },
      {
        "ok": false,
        "error": "CWA_WALL_DEADLINE",
        "events": null,
        "wall_s": 0.6528
      }
    ],
    "slow": [
      {
        "ok": false,
        "error": "CWA_WALL_DEADLINE",
        "events": null,
        "wall_s": 0.6529
      },
      {
        "ok": false,
        "error": "CWA_WALL_DEADLINE",
        "events": null,
        "wall_s": 0.6529
      },
      {
        "ok": false,
        "error": "CWA_WALL_DEADLINE",
        "events": null,
        "wall_s": 0.6527
      },
      {
        "ok": false,
        "error": "CWA_WALL_DEADLINE",
        "events": null,
        "wall_s": 0.6535
      }
    ],
    "drip": [
      {
        "ok": false,
        "error": "CWA_WALL_DEADLINE",
        "events": null,
        "wall_s": 0.6537
      },
      {
        "ok": false,
        "error": "CWA_WALL_DEADLINE",
        "events": null,
        "wall_s": 0.6529
      },
      {
        "ok": false,
        "error": "CWA_WALL_DEADLINE",
        "events": null,
        "wall_s": 0.6532
      },
      {
        "ok": false,
        "error": "CWA_WALL_DEADLINE",
        "events": null,
        "wall_s": 0.6537
      }
    ]
  },
  "saw_client_disconnect": true
}
```
