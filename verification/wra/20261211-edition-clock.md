# Taipei river warning: acquisition time vs edition time
Dec 11 05:30 UTC project follow-through on #23 (river CAP coverage, distinct from urban inundation). Exact source revision b117c4b3bcad37c5da206cbe22543f8e9678b029: compute.py blob 1f892d11027683bf5ea4b70c04bcb236cf9902d2, official_hazards.py 1390eca8fc042f1f3f1eea599bd1a6a0b6f911f4, ncdr_river_relay.py 92816ef0657dcf6a2b2fd893397e10c70929167b. This is evidence-only, not a replacement for the receiver or a forecast release.

The full compute bundle supplies collector start time to the hazard summarizer. CAP effective/expiry/cancellations in the Taipei river output and user-facing Japanese table are consequently assessed at the wrong clock for a later edition. The optional experiment keeps the existing collection-start acquisition plausibility guard, evaluates captured relay records at max(edition start, acquisition start, source fetch), adds the independently recorded validity/capture timestamps, and refuses transport evidence over one hour old at that evaluation time. It does not assert unseen events/cancellations after capture or infer coverage when no relay is accepted. Other warnings and feeds are not re-clocked by the experiment. Future production work needs full-repo tests, explicit historical-vs-late publication semantics (including how long after capture a valid candidate may be shown), source latency/false-negative cases, and exact-head review and CI. No collection or edition was published.

With installed Weather test dependencies and a checkout of the indicated source revision, copy the following replay to another directory and run WEATHER_ROOT=/path/to/weather python3 report_clock.py. To rerun the candidate, apply the experimental diff to a clean copy of that same revision and point WEATHER_ROOT at the copy. The optional active.raw input and fixed fetch clock were solely a live mixed-source negative control (not necessary for either replay); do not expect the source to keep serving those bytes. Source observed HTTP 200 XML, two CWA entries, no eligible WRA IDs, producer 13:32:00 Taipei, capture 13:35:19, SHA-256 as shown. This does not establish WRA current coverage. The separate standard catalog downloads for WRA inundation manifest #5982 and threshold observations #92149 returned HTTP 503 in this path, not recognized warnings.

## Bounded test results

Five published-table fixture cases. On exact source, four fail the edition-time expectation. On the experiment all five match, alongside 15 existing CAP/relay tests. A whole-suite attempt on the partial scripts/test-only workspace was not a clean gate (missing ancillary project files); no full-suite claim.


### Exact-source results

```jsonl
{"control": "live mixed-source Atom", "sha256": "01e00810d66c4244ef363b4431233930bcad5cf16f39fdc9ce37ec494acb0a7e", "flood_adapter": {"updated": "2026-12-11T13:32:00+08:00", "age_seconds": 199, "fresh": true, "entries": 2, "wra_urls": {}}, "river_adapter": {"updated": "2026-12-11T13:32:00+08:00", "age_seconds": 199, "fresh": true, "entries": 2, "wra_urls": {}}}
{"case": "expired by report", "collection": "2026-06-04T13:50:00+08:00", "capture": "2026-06-04T14:05:00+08:00", "edition": "2026-06-04T14:30:00+08:00", "issued": "2026-06-04T11:15:00+08:00", "expiry": "2026-06-04T14:15:00+08:00", "output_clock": "2026-06-04T05:50:00+00:00", "relay_valid_asof": null, "warning_count": 1, "expected": 0, "matches": false, "printed": "公式警報一部未検証・淹水情報未検証・河川水位三級警戒（NCDR中継）・河川水位警戒の網羅性未検証"}
{"case": "issued during collection and valid at report", "collection": "2026-06-04T10:40:00+08:00", "capture": "2026-06-04T11:25:00+08:00", "edition": "2026-06-04T11:40:00+08:00", "issued": "2026-06-04T11:15:00+08:00", "expiry": "2026-06-04T14:15:00+08:00", "output_clock": "2026-06-04T02:40:00+00:00", "relay_valid_asof": null, "warning_count": 0, "expected": 1, "matches": false, "printed": "公式警報一部未検証・淹水情報未検証・河川水位情報未検証"}
{"case": "already active and still active", "collection": "2026-06-04T11:16:00+08:00", "capture": "2026-06-04T11:20:00+08:00", "edition": "2026-06-04T11:40:00+08:00", "issued": "2026-06-04T11:15:00+08:00", "expiry": "2026-06-04T14:15:00+08:00", "output_clock": "2026-06-04T03:16:00+00:00", "relay_valid_asof": null, "warning_count": 1, "expected": 1, "matches": true, "printed": "公式警報一部未検証・淹水情報未検証・河川水位三級警戒（NCDR中継）・河川水位警戒の網羅性未検証"}
{"case": "transport valid on capture but stale at report", "collection": "2026-06-04T11:16:00+08:00", "capture": "2026-06-04T11:20:00+08:00", "edition": "2026-06-04T12:45:00+08:00", "issued": "2026-06-04T11:15:00+08:00", "expiry": "2026-06-04T14:15:00+08:00", "output_clock": "2026-06-04T03:16:00+00:00", "relay_valid_asof": null, "warning_count": 1, "expected": 0, "matches": false, "printed": "公式警報一部未検証・淹水情報未検証・河川水位三級警戒（NCDR中継）・河川水位警戒の網羅性未検証"}
{"case": "late arrival after the nominal report clock", "collection": "2026-06-04T11:00:00+08:00", "capture": "2026-06-04T11:20:00+08:00", "edition": "2026-06-04T11:05:00+08:00", "issued": "2026-06-04T11:15:00+08:00", "expiry": "2026-06-04T14:15:00+08:00", "output_clock": "2026-06-04T03:00:00+00:00", "relay_valid_asof": null, "warning_count": 0, "expected": 1, "matches": false, "printed": "公式警報一部未検証・淹水情報未検証・河川水位情報未検証"}
```

### Experimental results

```jsonl
{"control": "live mixed-source Atom", "sha256": "01e00810d66c4244ef363b4431233930bcad5cf16f39fdc9ce37ec494acb0a7e", "flood_adapter": {"updated": "2026-12-11T13:32:00+08:00", "age_seconds": 199, "fresh": true, "entries": 2, "wra_urls": {}}, "river_adapter": {"updated": "2026-12-11T13:32:00+08:00", "age_seconds": 199, "fresh": true, "entries": 2, "wra_urls": {}}}
{"case": "expired by report", "collection": "2026-06-04T13:50:00+08:00", "capture": "2026-06-04T14:05:00+08:00", "edition": "2026-06-04T14:30:00+08:00", "issued": "2026-06-04T11:15:00+08:00", "expiry": "2026-06-04T14:15:00+08:00", "output_clock": "2026-06-04T05:50:00+00:00", "relay_valid_asof": null, "warning_count": 0, "expected": 0, "matches": true, "printed": "公式警報一部未検証・淹水情報未検証・河川水位情報未検証"}
{"case": "issued during collection and valid at report", "collection": "2026-06-04T10:40:00+08:00", "capture": "2026-06-04T11:25:00+08:00", "edition": "2026-06-04T11:40:00+08:00", "issued": "2026-06-04T11:15:00+08:00", "expiry": "2026-06-04T14:15:00+08:00", "output_clock": "2026-06-04T02:40:00+00:00", "relay_valid_asof": "2026-06-04T03:40:00+00:00", "warning_count": 1, "expected": 1, "matches": true, "printed": "公式警報一部未検証・淹水情報未検証・河川水位三級警戒（NCDR中継）・河川水位警戒の網羅性未検証"}
{"case": "already active and still active", "collection": "2026-06-04T11:16:00+08:00", "capture": "2026-06-04T11:20:00+08:00", "edition": "2026-06-04T11:40:00+08:00", "issued": "2026-06-04T11:15:00+08:00", "expiry": "2026-06-04T14:15:00+08:00", "output_clock": "2026-06-04T03:16:00+00:00", "relay_valid_asof": "2026-06-04T03:40:00+00:00", "warning_count": 1, "expected": 1, "matches": true, "printed": "公式警報一部未検証・淹水情報未検証・河川水位三級警戒（NCDR中継）・河川水位警戒の網羅性未検証"}
{"case": "transport valid on capture but stale at report", "collection": "2026-06-04T11:16:00+08:00", "capture": "2026-06-04T11:20:00+08:00", "edition": "2026-06-04T12:45:00+08:00", "issued": "2026-06-04T11:15:00+08:00", "expiry": "2026-06-04T14:15:00+08:00", "output_clock": "2026-06-04T03:16:00+00:00", "relay_valid_asof": null, "warning_count": 0, "expected": 0, "matches": true, "printed": "公式警報一部未検証・淹水情報未検証・河川水位情報未検証"}
{"case": "late arrival after the nominal report clock", "collection": "2026-06-04T11:00:00+08:00", "capture": "2026-06-04T11:20:00+08:00", "edition": "2026-06-04T11:05:00+08:00", "issued": "2026-06-04T11:15:00+08:00", "expiry": "2026-06-04T14:15:00+08:00", "output_clock": "2026-06-04T03:00:00+00:00", "relay_valid_asof": "2026-06-04T03:20:00+00:00", "warning_count": 1, "expected": 1, "matches": true, "printed": "公式警報一部未検証・淹水情報未検証・河川水位三級警戒（NCDR中継）・河川水位警戒の網羅性未検証"}
```

### Replay

```python
from datetime import timedelta
from hashlib import sha256
from pathlib import Path
import json
import sys
import os

ROOT=Path(os.environ['WEATHER_ROOT'])
sys.path[:0]=[str(ROOT/'scripts'),str(ROOT/'tests')]
from test_ncdr_river_relay import TestRelay
from test_ncdr_wra_qualification import T
from compute import compute_bundle
from ncdr_river_relay import SOURCE_KEY, positive_taipei_warnings
from qualify_ncdr_wra import clock, parse_atom
from render_tables import _tokki_floor

actual=Path(__file__).parent/'active.raw'
if actual.exists():
    data=actual.read_bytes()
    at=clock('2026-12-11T05:35:19+00:00')
    print(json.dumps({'control':'live mixed-source Atom','sha256':sha256(data).hexdigest(),'flood_adapter':parse_atom(data,at),'river_adapter':parse_atom(data,at,high_water=True)},ensure_ascii=False))

t=TestRelay();t.setUp()
row=t.alert['rows'][0]
def trow(name, collection, fetched, report, wanted):
    # Construct capture separately from the forecast edition's nominal clock.
    t.now=fetched
    source=t.snapshot((t.raw,t.url))
    assert len(positive_taipei_warnings(source,fetched))==1
    raw={'cities':{},'quality':{},'target_date_jst':report.date().isoformat(),
         'window_start_utc':report.isoformat(),'window_end_utc':(report+timedelta(days=1)).isoformat(),
         'collection_utc':collection.isoformat(),'sources':{SOURCE_KEY:source}}
    model=compute_bundle(raw)['official_hazards']
    taipei=model['cities']['taipei']
    warnings=taipei['river_level']['warnings']
    rendered=_tokki_floor({}, {}, taipei)
    assert bool(warnings)==('河川水位三級警戒' in rendered)
    print(json.dumps(dict(case=name, collection=collection.isoformat(), capture=fetched.isoformat(), edition=report.isoformat(), issued=row['effective'].isoformat(), expiry=row['expires'].isoformat(), output_clock=model['as_of_utc'], relay_valid_asof=warnings[0].get('valid_at_utc') if warnings else None, warning_count=len(warnings), expected=wanted, matches=len(warnings)==wanted, printed=rendered), ensure_ascii=False))
issue,expiry=row['effective'],row['expires']
trow('expired by report', expiry-timedelta(minutes=25),expiry-timedelta(minutes=10),expiry+timedelta(minutes=15),0)
trow('issued during collection and valid at report',issue-timedelta(minutes=35),issue+timedelta(minutes=10),issue+timedelta(minutes=25),1)
trow('already active and still active',issue+timedelta(minutes=1),issue+timedelta(minutes=5),issue+timedelta(minutes=25),1)

trow('transport valid on capture but stale at report',issue+timedelta(minutes=1),issue+timedelta(minutes=5),issue+timedelta(minutes=90),0)
trow('late arrival after the nominal report clock',issue-timedelta(minutes=15),issue+timedelta(minutes=5),issue-timedelta(minutes=10),1)
```

### Experimental diff

```diff
--- a/scripts/compute.py
+++ b/scripts/compute.py
@@ -1242,7 +1242,8 @@
     sources = raw.get('sources', {})
     try:
         official_hazards = summarize_official_hazards(
-            sources, raw.get('collection_utc'), raw.get('window_end_utc'))
+            sources, raw.get('collection_utc'), raw.get('window_end_utc'),
+            report_start_utc=raw.get('window_start_utc'))
     except Exception as exc:
         # Official-source parsing must never break the numeric four-city
         # report.  Missing assessments are surfaced by validation below.
--- a/scripts/ncdr_river_relay.py
+++ b/scripts/ncdr_river_relay.py
@@ -42,13 +42,14 @@
     return out
 
 
-def positive_taipei_warnings(source, as_of):
+def positive_taipei_warnings(source, as_of, *, collection_as_of=None):
     """Use the original collection clock; absent, stale or partial data are not an all-clear."""
     if not isinstance(source, dict) or not source.get("ok") or source.get("url") != ACTIVE:
         return []
     try:
         fetched = clock(source["fetched_at_utc"])
-        if not -timedelta(minutes=5) <= fetched - as_of <= timedelta(hours=2):
+        acquisition_start = as_of if collection_as_of is None else collection_as_of
+        if not -timedelta(minutes=5) <= fetched - acquisition_start <= timedelta(hours=2):
             return []
         data = source["response"]
         feed, caps = data["feed_xml"].encode("utf-8"), data["caps"]
@@ -58,6 +59,12 @@
         expected = set(summary["wra_urls"].values())
         if not summary["fresh"] or not 0 < len(expected) <= MAX_CAPS or set(caps) != expected:
             return []
+        review_time = as_of
+        if collection_as_of is not None:
+            # A late edition cannot assert what was known before its capture.
+            review_time = max(as_of, fetched)
+            if review_time - clock(summary["updated"]) > timedelta(hours=1):
+                return []
         messages = []
         for url in sorted(expected):
             payload = caps[url].encode("utf-8")
@@ -70,6 +77,9 @@
             "source": SOURCE_KEY, "source_url": row["source_url"],
             "effective_utc": row["effective"].astimezone(timezone.utc).isoformat(),
             "valid_to_utc": row["expires"].astimezone(timezone.utc).isoformat(),
-        } for row in taipei_as_of(messages, as_of)]
+            **({"valid_at_utc": review_time.astimezone(timezone.utc).isoformat(),
+                "source_fetched_at_utc": fetched.astimezone(timezone.utc).isoformat()}
+               if collection_as_of is not None else {}),
+        } for row in taipei_as_of(messages, review_time)]
     except (AttributeError, KeyError, TypeError, ValueError, ParseError):
         return []
--- a/scripts/official_hazards.py
+++ b/scripts/official_hazards.py
@@ -326,7 +326,7 @@
             "reason": "WRA placemark does not establish current scoped warning validity"}
 
 
-def summarize(sources, as_of_utc, window_end_utc):
+def summarize(sources, as_of_utc, window_end_utc, *, report_start_utc=None):
     from ncdr_river_relay import SOURCE_KEY, positive_taipei_warnings
     now, end = _time(as_of_utc), _time(window_end_utc)
     if now is None or end is None:
@@ -352,7 +352,10 @@
             cwa = fallback
     urban = parse_wra_kml(sources.get("wra/inundation_warning"), "urban_inundation")
     river = parse_wra_kml(sources.get("wra/river_level_warning"), "river_level")
-    relayed = positive_taipei_warnings(sources.get(SOURCE_KEY), now)
+    report = _time(report_start_utc)
+    relayed = positive_taipei_warnings(
+        sources.get(SOURCE_KEY), max(now, report) if report else now,
+        collection_as_of=now if report else None)
     if relayed:
         river = {**river, "primary_status": river["status"], "status": "caution",
                  "source": SOURCE_KEY, "warnings": relayed, "taipei_applicability": True,
```
