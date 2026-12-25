# Weather #22: archived point replay, 25 December 2026

Actual JMA Typhoon 25 archive, 21 September 2026:
https://www.data.jma.go.jp/review/page.html#target=20260921&current=2026092107&range=2026091915-2026092207

Configured Tokyo Minato point (35.658,139.745), z10/909/403 pixel (127,79) is yellow RGBA (242,231,0,255), 注意, at 15:50 JST. At 14:50 and 18:50 JST it is unshaded despite colored pixels elsewhere in the tile. Configured Takamatsu (34.343,134.046), z10/893/407 pixel (73,224) is unshaded at all three times. Unshaded is not citywide all-clear. No native categorical feed, present-day positive, or on-time publication is claimed.

Reproduce with Python and Pillow: place these five files from weather main commit a19578e549dcd6d043f5e2c2b1bfba9443af598f in scripts/: jma_kikikuru.py, read_kikikuru.py, collect.py, ifs_cyclone.py, official_hazards.py (see source-blobs.txt). Run python replay.py. Replays actual archived index/tiles through current collector, freshness gate and report reader, with local archive URL remapping and historical clock; missing tile, swapped tile and expired timestamp are synthetic negative controls. Nothing is written to production sidecar.

Dec25 workflow 51696466483 (job 159807221010) reports success but actually skipped publication at 09:46 JST; its log explicitly said outside 05:45–06:00 JST. Dec24 and Dec23 jobs likewise started at 09:51 and 09:46 JST. The reference data-kikikuru branch is still at 2345c0ee390e9b1bf3ec39782dc6dbbfc0f876d5, dated Dec7. Morning availability remains open.

Source: 気象庁「浸水キキクル」を加工して作成. Actual JMA archive tiles and indexes are unmodified; derived point analysis and replay results are separately identified. Terms: https://www.jma.go.jp/jma/kishou/info/coment.html.
