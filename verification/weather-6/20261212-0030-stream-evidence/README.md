# Weather #6: cyclone objects can precede sibling indexes, and a named track can lack the first lead

**These data and results are based on data and products of the European Centre for Medium-Range Weather Forecasts (ECMWF).** Original source under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) and [ECMWF Open Data Terms](https://apps.ecmwf.int/datasets/licences/general/). Source binaries are retained unmodified; the replay JSON is derived from them.

At approximately 00:30 UTC on 12 December 2026, official IFS directories listed the correctly keyed cyclone objects for both control and ensemble at 06, 12 and 18 UTC on 11 December. Both 18 UTC objects downloaded and decoded. The 18 UTC ensemble directory contained the cyclone object and **zero** sibling GRIB indexes for that stream. A sibling GRIB index is not required for accepting a valid BUFR object. It can be useful evidence of a published cycle when the BUFR is missing, but its absence is not proof that the BUFR is unavailable. The following 00 UTC directories and objects all returned 404 only ~30 minutes after initialization. Do not label that an all-clear or a proven never-published product; recheck later readings against the same cycle to establish lag. This pass is an inventory sample, not a provider publication guarantee.

Both 18 UTC objects contain KAANI (06B) and BERTRAND (04S). The first storm order differs. No named Western Pacific record was identified by the narrow fixture filter (W with a number below 70); the ensemble does include 70W. Do not infer operational absence of a storm from a label heuristic. Explicit coded significance was used to distinguish the initial location reference from the control analysis. The KAANI control has no +6 h centre and resumes at +12 h; the ensemble has 35 distinct members with +6 h centres out of 51 encoded identities. Do not substitute a prior/later time or a different stream for the missing forecast without saying so. BERTRAND's respective counts are 1 and 51. These are source records, not a count of observed storms or a validation of forecast skill.

`observed.json` records exact source paths, dates, statuses, directory hashes and sibling counts. Transport unavailability is distinct from an HTTP response. Next acceptance gates: obtain title/cycle negative evidence from a mature published sibling cycle without a cyclone object; keep separate transient transport, 429/5xx, and not-yet-published states in the actual Weather adapter; compare fallback time, basin and member preservation under its actual entry point. No production code, cadence, EC46 or live publication touched. The base Weather tree is main 5b1ba56e6e3ccb9d1458b2283b0653e37e614425. This is a fixture, not a deployable parser.

Replay with ecCodes 2.41.0 definitions and binaries (the exact fixture was decoded with that version; not a runtime version floor):
```sh
sha256sum -c SHA256SUMS
python replay.py > /tmp/weather-6-18z-replay.json
cmp replay.json /tmp/weather-6-18z-replay.json
```
