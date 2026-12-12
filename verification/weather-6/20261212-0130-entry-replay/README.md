# Cyclone BUFR: verify the actual Weather collector (#6)

The operational adapter **already exists** on exact Weather main `5b1ba56e6e3ccb9d1458b2283b0653e37e614425`; it is separate from the OpenCharts probe and the JTWC-guided grid-centre estimate. Raw data reconstructed from the repo's Dec 12 05:06 JST recovery archive `be1b21f22fdc65fd6051a168fb3f54a5b594a18a` independently confirms both medium-range BUFR streams were stored: control 06 UTC (five decoded messages, no selected regional track) and ensemble 12 UTC (58 messages, eight regional member-scoped forecast records). These were different cycles, not proof of matched coverage or eight distinct disturbances. This is not EC46 or a hosted dispatch verification. No change to any report or publication.

The companion segment `../20261212-0030-stream-evidence` holds exact ECMWF 11 Dec 18 UTC objects (attributed there under CC BY 4.0). With that real prior archive and observed primary Dec 12 00 UTC 404s (still returned for both directories and files at 01:33:55–56 UTC), replayed the exact collector and computed its cyclone-watch output. Mirror outcomes and all non-cyclone sources are controlled fixtures, not observations. The matched 18 UTC recovery distinguishes control's nine decoded messages/no regional tracks from ensemble's 32 messages/three regional member-scoped records (70W, 70B, 72B). The two sources have the same cycle, not the same set of records. The 00 UTC object itself is not verified absent after full publication.

Synthetic checks distinguish all-404 (`unpublished`, unknown coverage), representative 429 or timeout (`unavailable`), and empty HTTP 200 (`empty`, unknown coverage). The **zero-byte result stops walkback after its two mirrors** even with a valid prior archive available in the test. No genuine production zero-byte response is asserted. Preserve the observed empty response but consider bounded recovery to a clearly dated prior archive rather than hiding it; never treat either as current all-clear. Validate retry policy and run full CI before any production change. No source file, workflow, schedule, EC46 or live feed changes here.

Replay from exact code archive with Python ecCodes 2.50.0 (recorded as required in the Weather collection requirements):
```sh
sha256sum -c SHA256SUMS
python replay.py /path/to/exact-weather-source ../20261212-0030-stream-evidence | gzip -n | cmp - replay.json.gz
```
