"""Offline evidence for weather #23, not a production collector or forecast.
Run from c933103/weather: python verification/wra/20261214-urban-ingestion/replay.py
Production files and ordinary fixture helpers are imported unchanged.
"""
from datetime import timedelta
from pathlib import Path
import sys
root = Path.cwd()
sys.path[:0] = [str(root / "scripts"), str(root / "tests")]
from unittest.mock import patch
import json
from compute import compute_bundle
from render_tables import render_tables
import ncdr_river_relay as relay
from qualify_ncdr_wra import ACTIVE, clock, parse_atom, parse_cap, taipei_flood_assessment
from test_ncdr_wra_qualification import T, fixture, TestHighWater

at = clock(T+"11:20:00+08:00")
flood = fixture(11)
river = TestHighWater().river(11)
for name, pairs in (("urban_only", (flood,)), ("mixed", (flood, river)), ("river_only", (river,)), ("mixed_with_undated_kml",(flood, river))):
    docs = {url: cap for cap, url in pairs}
    links = "".join(f'<entry><link rel="alternate" href="{url}"/></entry>' for url in docs)
    atom = ('<feed xmlns="http://www.w3.org/2005/Atom"><updated>' + at.isoformat() + '</updated>' + links + '</feed>').encode()
    receipts = []
    def fake_get(url, **kwargs):
        receipts.append(url)
        return (atom if url == ACTIVE else docs[url], {"fetched_utc": at.isoformat()})
    with patch.object(relay, "get", side_effect=fake_get):
        snapshot = relay.collect_wra_river_relay()
    acquisition = parse_atom(atom, at)
    qualified = taipei_flood_assessment([parse_cap(docs[url], url) for url in acquisition["wra_urls"].values()],at,complete_sample=True)
    raw = {"target_date_jst":at.date().isoformat(), "collection_utc":at.isoformat(),
           "window_start_utc":at.isoformat(), "window_end_utc":(at+timedelta(days=1)).isoformat(),
           "quality":{}, "sources":{relay.SOURCE_KEY:snapshot}, "cities":{}}
    has_kml = name.endswith("_kml")
    if has_kml:
        raw["sources"]["wra/inundation_warning"] = {"ok": True, "response": "<kml><Placemark><name>臺北市大同區 淹水二級警戒</name></Placemark></kml>"}
    bundle = compute_bundle(raw)
    taipei = bundle["official_hazards"]["cities"]["taipei"]
    row = next(l for l in render_tables(raw, bundle)[1].splitlines() if l.startswith("| 特記 "))
    cell = row.split("|")[3].strip()
    assert snapshot["ok"] and len(receipts) == (1+(river in pairs))
    assert len(qualified["rows"]) == (flood in pairs)
    assert taipei["urban_inundation"] == {"status":"unassessed" if has_kml else "missing", "warnings":[]}, taipei
    assert len(taipei["river_level"]["warnings"]) == (river in pairs)
    assert ("河川水位三級警戒（NCDR中継）" in cell) == (river in pairs)
    assert "淹水二級警戒" not in cell and "淹水情報未検証" in cell
    print(json.dumps({"case":name,"collector_request_count":len(receipts),"collected_cap_count":len(snapshot["response"]["caps"]),"urban_qualified_at_edition":len(qualified["rows"]),"urban_product_status":taipei["urban_inundation"]["status"],"urban_in_bundle":len(taipei["urban_inundation"]["warnings"]),"river_in_bundle":len(taipei["river_level"]["warnings"]),"taipei_table_cell":cell},ensure_ascii=False))
