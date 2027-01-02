# East Asia Weather Daily

The 05:00 JST GitHub workflow collects data, calculates weather values and renders the chart for Hong Kong, Taipei, Tokyo Minato Ward and Takamatsu. One existing ChatGPT automation reads the finished products, verifies coverage and prepares the Japanese report at 06:00 JST.

## Run and handoff

- One GitHub Actions workflow: `.github/workflows/collect.yml`.
- The primary dispatch runs at 05:00 JST with the report date supplied explicitly. The daily GitHub backup is scheduled at 05:05 JST. The backup binds the original run creation timestamp to the most recent 05:05 JST slot and supports scheduler delays up to 12 hours. Timestamps outside that window fail the guard.
- The backup skips an already published report when the reader’s required manifest fields, seven dated JSON records and advertised report products verify, including reports with partial forecast coverage. A missing optional product may still be reported as unavailable; a published product with missing or mismatched bytes cannot suppress backup. Collection must be no earlier than 03:00 JST for the intended 06:00 presentation, even when the backup itself starts late. A newer report at `data/latest` also supersedes the backup. The publisher checks date order against the fetched data commit before replacing the snapshot and permits same-date corrections.
- Collector-code pushes run a live collection smoke test in a separate queue and retain the artifacts, but cannot replace `data/latest`. Scheduled and explicitly dispatched runs can publish. A code merge after 06:00 JST therefore cannot advance the public snapshot to tomorrow prematurely.
- Collection uses bounded HTTPS retries and independent requests per city/provider. NOAA binary files use the pinned ecCodes/netCDF4 decoders in `requirements-collection.txt`; temporary full files are deleted after point extraction. The same job then runs `prepare_report.py` with the calculation/chart dependencies and Japanese fonts installed.
- Full raw responses are retained as Actions artifacts for 14 days.
- A separate `data` branch contains `latest/manifest.json`, four city JSON files, a regional forecast bundle, an official-source bundle, `latest/calculated.json` and `latest/chart.png`. All are published together from one run. Data updates do not trigger another run.
- The manifest records the report date, exact 24-hour window, source status, per-field completeness, checksums and the workflow run. A successful workflow does **not** mean every requested forecast is available.

The report window is 06:00 JST to the next 06:00 JST (05:00 local time in Hong Kong and Taipei). The long-range window ends exactly 384 hours after report start.

```bash
python3 scripts/collect.py --target-date-jst 2026-11-08 --out-dir output
python3 -m unittest discover -s tests -v
```

Install `requirements-collection.txt` before collection and `requirements-compute.txt` / `requirements-chart.txt` before preparation. The workflow fails if required inputs, calculations or chart generation fail. It still publishes diagnostics and available products. The original requirements remain the acceptance scope; a successful workflow does not make unfinished requirements optional.

## Numerical sources

| Source | Use | Important qualification |
|---|---|---|
| Open-Meteo ECMWF IFS, explicitly selected | Four-city hourly weather, WBGT inputs, wind, pressure, fog/frost inputs, precipitation and snow | Each required variable must contain 24 finite values; preceding-day pressure is checked separately |
| Open-Meteo CAMS global | AQI components, pollutants, dust and UV | CAMS grid-scale forecasts, not local observations |
| ECMWF IFS plus EC46 ensemble mean | Hong Kong and Tokyo temperature/weather through 384 hours | Native six-hour, 36 km EC46 values extend beyond IFS. Each temperature sample identifies its model; no fabricated hourly tail or silent non-ECMWF substitution |
| ECMWF IFS 0.25° ensemble | Independent snowfall probability inputs, 51 members for all four cities | At 06:00 calculate the fraction of members with snowfall in the exact 24-hour window; never substitute rain probability |
| ECMWF EC46 regional grids | Seven requested regions, nine locations each, 384-hour temperature/pressure/wind/rain/snow guidance and spread | Coarse regional samples cannot resolve cyclone cores; combine with official tracks and the dedicated WNP watch |
| HKO, CWA and JMA | Official forecasts, warnings and tides | Old warning issue times are flagged; astronomical tide datums are kept separate |
| JMA R8 warning, probability and timeline endpoints | Current warnings, future warning-level potential and local risk timelines | The legacy JSON endpoints stopped updating around the May 2026 transition; retain per-product issue times, including older unchanged cancellations |
| NOAA STOFS-2D-Global | Actual 24-hour surge residual and combined water-level series at all four coastal references | Hong Kong uses the nearby verification station; Taipei/Tokyo/Takamatsu use fixed wet grid cells. This is NOAA ADCIRC/GFS guidance, not GTSM; preserve coordinates, distances and datum |
| CWA Danshuei station 1102 | Hourly astronomical tide across the report window, retained as a reference series when the ocean platform returns it | Keep this station reference/units separate from town-level Tamsui high/low events. No computed product reads this series — Taipei's tide product is the official CWA high/low event table — so an empty platform response (as on 2026-11-12, HTTP 200 with no rows for any station) is recorded in `quality` (`taipei_hourly_reference_ready` + a reason), not a collection failure |
| Weathernews Japanese pollen | Current hourly backend arrays and publication status | Public pages are closed while preparing spring 2027. Retain that operational applicability caveat; do not silently treat the backend as an all-pollen operational forecast |
| NOAA SWPC and NICT | Space-weather source material | SWPC issue times are parsed; unverified page freshness is not labelled current |
| GloFAS and marine API | Raw river discharge and coastal sea-level reference | River grids are **unvalidated**; marine mean-sea-level heights are **not** GTSM surge |

Open-Meteo responses do not identify the initialization cycle. It remains null, with an explanation; `generationtime_ms` is never used as an issue time. HTTP fetch time, official issue time and forecast valid times remain distinct.

## 06:00 reader

```bash
python3 scripts/read_bundle.py --target-date-jst 2026-11-08 --out output/report_raw.json
```

This pins reads to one `data` commit, rejects another report date or a collection older than three hours, checks every file's byte length and SHA-256, and reconstructs the report input including `calculated`. It checks that calculations belong to the same raw input, report window and workflow run, then downloads and verifies the chart alongside the JSON. Its success does not override `quality.ready`.

The reviewed reader can be run with `--dated-recovery`. It first attempts the
normal canonical snapshot and searches only the requested JST edition at the
same pinned data commit if that attempt fails. In this mode, **both** layouts
use the 06:00 JST edition window, age at that deadline and a collection and
preparation cutoff of the earlier of read time and 06:00 JST. A delayed
backup cannot displace an on-time recovery on replay. These timestamps do
not prove publication or delivery by 06:00. To inspect a later canonical
update using current-time freshness instead, omit this flag. Pass `--data-commit <sha>` to
reproduce a specific retained snapshot. This fallback does not promote
`latest/`, admit products prepared after the edition cutoff, or convert
partial reports into complete ones. Use the explicit chart and table paths
returned in the JSON, rather than any old files in the output directory.

When direct GitHub HTTPS access is unavailable, the connected GitHub reader can retrieve the same manifest and files at a single pinned commit. The raw Actions artifact is available for detailed source investigation.


For local recovery from a verified checkout or release archive, pass its full Git SHA to
`scripts/collect.py --collector-commit <sha>` **before** running `scripts/prepare_report.py`.
The local bundle has no Actions run ID. Never update only the manifest's collector commit
after calculating the products. `scripts/publish_data.py` refuses to promote an incompatible
local snapshot; keep non-promotable material in its dated recovery directory.

The 05:45 JST 浸水キキクル refresh in the same workflow publishes
`jma_inundation_current.json` on `data-kikikuru`. The earlier 05:00 dispatch and
05:05 GitHub backup collect the core forecast. An analysis acquired during core
collection can be an hour old by 06:00, so the JMA job has its own schedule and
publication branch. A skipped or delayed JMA run can leave the branch empty or stale.

Run the sidecar at 06:00 regardless of the outcome of the core intake. Keep
`read_bundle.py` at the forecast manifest's collector commit and check out the
sidecar reader at a separately tested full code commit. From that checkout, run:

```sh
python3 scripts/read_kikikuru.py --target-date-jst YYYY-MM-DD --out jma.json --live-fallback
```

The reader resolves `data-kikikuru` once and reads the snapshot at that full data
commit. If the connector fetched the file, pass `--snapshot <file> --data-commit <sha>`
with that same commit. Both paths check the JST report date and the analysis age
(strictly under one hour). With `--live-fallback`, unavailable points trigger a
direct read of JMA's timestamp index and tiles during the report run. Each usable
point carries its own analysis time and provenance. Keep `direct_snapshot` with
the report's separately attributed recovery outputs when direct collection occurs.

This is the current [JMA map display](https://www.jma.go.jp/jma/kishou/know/bosai/riskmap_inundation.html)
at the two configured points. JMA uses the current surface runoff index and its
forecast through the following hour. Include each point's `report_ja` in Table 2
「特記」 and attribute it to 気象庁「浸水キキクル」. A fresh transparent tile is
「危険度の着色表示なし」. An expired or unavailable reading is 「取得不可」.
Use the individual analysis times and separate provenance for GitHub and direct
reads. The display describes short-term inland inundation at each point.

## GitHub calculation and chart preparation

```bash
python3 -m pip install -r requirements-compute.txt -r requirements-chart.txt
python3 scripts/prepare_report.py --output output
```

This implements physically based Liljegren WBGT using ECMWF thermofeel 2.2.0, instantaneous forecast radiation and solar position; conditional wind chill; same-hour 24-hour pressure changes; AQI components; and independent ensemble snowfall probability. Accumulations use `(start,end]` because each source timestamp represents the preceding hour. Instantaneous variables use `[start,end)`.

For a reporting runtime without outbound package access, `scripts/vendor/` contains the unmodified thermofeel 2.2.0 Liljegren solver and helpers with their original license. `compute.py` automatically uses that offline fallback if thermofeel is absent; NumPy is still required.

`prepare_report.py` reads the exact raw file produced by collection and verifies its checksum. It writes the calculated results and chart into the manifest with checksums and separate `calculation_ready` / `chart_ready` flags. Those flags never replace the original report-completeness status. The 06:00 report consumes these products rather than repeating the numerical calculations.

## Chart

`scripts/render_chart.py` preserves the requested date semantics: a daytime high sits at its date tick; the minimum from that noon to the following noon sits halfway between those dates. Each city has one solid curve and continuous translucent high/low shading. Actual extrema hours never move the points. Missing data is not filled from daily summaries.

```bash
python3 -m pip install -r requirements-chart.txt
# Install Noto Sans CJK JP and Noto Sans Symbols2 fonts in the rendering environment.
python3 scripts/render_chart.py --input output/report_raw.json --target-date-jst 2026-11-08 --output output/chart.png
```

The same 05:00 GitHub workflow computes WBGT and the other implemented numerical fields and draws this chart. The 06:00 task evaluates the evidence, official hazards and coverage, then writes the report and presents the verified chart.

## Original requirements still requiring resolution

- GloFAS river reach and flood-threshold applicability; urban inundation forecasts.
- Operational applicability of Japanese pollen outside the provider's published season. Current backend numbers and the closed-page notice are both retained.
- The 06:00 regional severe-weather assessment must combine the actual 384-hour regional inputs with current cyclone warnings and the dedicated watch; sparse grids alone are not complete spatial cyclone coverage.

Surge retrieval, independent snow inputs, Taipei hourly tides and the obsolete Japanese warning endpoints have implemented retrieval routes. GLOSSIS/BlueEarth remains unavailable; NOAA is explicitly identified as the alternate surge source. These are all parts of the original request.

`quality.ready` must stay false while these report requirements are unresolved. No missing forecast is converted to zero or a low-risk assessment.

Optional `CWA_API_KEY` can be supplied as a repository secret for the official datastore. It is never committed or included in saved URLs/errors. Public CWA tide and warning pages do not require this secret.

## 06:00 report support additions

Added for the 06:00 report that consumes this bundle (its tables, hazard
notes, cyclone section and chart rows are fixed formats):

- **JTWC numbered warnings**: after the ABPW advisory is fetched, the warning
  text (`wpNNYYweb.txt`) for every active western North Pacific cyclone the
  advisory names is fetched as its own `jtwc/warning_*` source, so forecast
  tracks — not just the advisory summary — are in the bundle.
- **ECMWF IFS cyclone tracks**: the collector reads the medium-range BUFR
  `oper` and `enfo` files from ECMWF Open Data, with its AWS mirror and a
  bounded recent-cycle search per stream. The manifest records each stream's
  retrieval status and decoded cycle. Raw and official bundles retain source
  attempts and the regional tracks. `calculated.cyclone_watch.ifs_cyclone_tracks`
  carries the model, stream, cycle, encoded member number and forecast type,
  and the actual valid times and lead hours. Missing coordinates stay null.
  The filter keeps W-basin identifiers and trajectories with a reported or
  modeled centre in 0–60°N, 100–180°E, retaining all points and members for
  each selected storm. Treat the model-generated identifiers as cycle- and
  stream-specific. The same deterministic member can appear in both streams.
  Keep it out of perturbed-member counts. Unpublished objects, unavailable
  transport, malformed data, zero-byte replies and valid archives with zero
  regional tracks have distinct statuses. Official warnings provide advisory
  status and EC46 is a separate forecast product.
- **Chart confidence**: IFS ensemble temperature members for Hong Kong and
  Tokyo Minato Ward are collected (`temperature_ensemble`), and each chart
  date is graded 高/中/低 from the population standard deviation of the
  members' daily maximum temperature (≤1.2 / ≤2.2 °C). Dates beyond the
  ensemble's native span are graded 低 with the basis recorded. The chart's
  icon rows print these grades instead of 未評価 when the data is present.
- **Report digest and cyclone digest**: `calculated.json` carries a per-city
  `report_digest` (dominant weather code, humidity mean, mean pressure and
  its 24-hour mean change, wind direction at the maximum-wind hour, WBGT
  band, and the fixed-threshold 高PM / 霜 flags), PM2.5/PM10 ranges, a
  `cyclone_watch` digest parsed from ABPW with the warning-source inventory
  and the ECMWF probe and IFS BUFR results, and the `chart_confidence` grades.

## Model plurality, space weather, chart cascade and SVG

- **NOAA GFS for every city**: a `gfs_seamless` hourly job (temperature, humidity,
  precipitation, wind, pressure, soil temperature, weather code) is collected
  alongside the ECMWF IFS run. `calculated.json` carries a per-city
  `model_crosscheck` (GFS temperature/soil ranges, IFS–GFS max/min differences,
  and whether the two models' frost limbs agree). Report values remain the IFS
  ones unless the official local observatory forecast contradicts them.
- **Local observatories**: HKO (Hong Kong), JMA (Tokyo/Takamatsu) and CWA
  (Taipei) products are in the official bundle; the CWA county forecast
  (F-C0032-001 for 臺北市) is fetched whenever the optional `CWA_API_KEY`
  secret is configured, like the CWA tide API.
- **Cyclone-product alternatives**: the ECMWF OpenCharts cyclone probe walks
  back through recent base times until one answers. For every JTWC warning,
  the collector also samples two independent routes along the warning track —
  NOAA GFS MSLP/wind (`gfs/cyclone_check_*`) and ECMWF open-data IFS via
  per-step index byte ranges and eccodes decoding
  (`ecmwf_opendata/cyclone_check_*`) — surfaced in
  `calculated.cyclone_watch.track_checks` alongside the BUFR tracks.
- **Space weather**: `calculated.json` carries a `space_weather` digest parsed
  from the SWPC products already collected (alert product ids, highest G-scale
  and Kp in the outlooks, and an `extreme` flag at warning level or G2+), so
  the 06:00 severe-weather message can report extreme solar activity.
- **Chart source cascade**: the 384-hour temperature series is spliced in
  reliability order — ECMWF IFS 9km deterministic, then the IFS ensemble mean,
  then the EC46 ensemble mean — each tier contributing only after the previous
  tier ends, with every sample's model retained. The chart prints the actual
  cascade with its switch dates beneath the axes. Day highs are local calendar
  days; night lows are the local noon-to-noon minima plotted between days.
- **SVG chart**: the workflow renders `chart.svg` alongside `chart.png`
  (same figure); both are checksum-published in the manifest and the 06:00
  reader downloads and verifies both.

## Source documentation

- https://open-meteo.com/en/docs/ecmwf-api
- https://open-meteo.com/en/docs/seasonal-forecast-api
- https://open-meteo.com/en/docs/air-quality-api
- https://www.data.jma.go.jp/kaiyou/db/tide/suisan/readme.html
- https://data.gov.hk/en-data/dataset/hk-hko-rss-hourly-heights-of-tides
- https://www.cwa.gov.tw/V8/C/M/Fishery/tide_30day_MOD/T500010.html
- https://services.swpc.noaa.gov/
- https://www.jma.go.jp/jma/press/2604/14b/20260414_taikeiseiri.html
- https://polar.ncep.noaa.gov/estofs/glo.htm
- https://nomads.ncep.noaa.gov/txt_descriptions/STOFS_Global_txt.html
- https://github.com/ecmwf/thermofeel

Weather data attribution: ECMWF via Open-Meteo; CAMS via Open-Meteo; HKO; CWA; JMA; NOAA STOFS/SWPC; NICT; Weathernews. Preserve source attribution when reusing the data. Check the applicable source terms for redistribution.

### Western North Pacific watch source handoff

On the `data` branch, `wnp-watch/latest.json` is a small, versioned source
index. Read `wnp-watch/latest.json.gz` at the **same Git commit**, decompress
it, and check its length and SHA-256 against the index before using the source
evidence. This preserves all decoded track points and the distinct
availability and timestamps of the original products. The uncompressed
snapshot is also retained as a workflow artifact. Neither the index nor the
source snapshot establishes regional impact or weather clearance.

A workflow-published index includes a `publication` receipt with its
trigger (`schedule` or `workflow_dispatch`), exact collector revision, run ID
and attempt. A fresh timestamp alone is not proof of a scheduled run. Use
the linked attempt to verify that the WNP publication step succeeded at that
revision, and pin both output files to the resulting data-branch commit.
Older or offline packs without a receipt do not claim automatic publication.


### Official extended temperature outlook companion (2026-12-10)

The existing collector also retrieves HKO's nine-day numerical daily forecasts, HKO's native fourteen-day maximum/minimum temperature probability PNGs, JMA issued station forecasts for Tokyo (47662) and Takamatsu (47891), and JMA's separately labelled numerical probability guidance CSVs. No additional workflow or schedule is needed.

- HKO: [Extended Outlook](https://www.hko.gov.hk/en/probfcst/tempfcst.htm). The collector verifies native PNG bytes and records retrieval URL, timestamp, image size and SHA-256, but does not publish copyrighted native pixels in the public repository or CI artifact. The daily numeric HKO open-data forecast ends at its actual horizon. The native extended probability plots are presented from their official source, not estimated from the climatological lines or invented numerical probabilities. An authorized private local run can set WEATHER_PRIVATE_HKO_DIR outside the public output directory to retain the original binary copies; this option is ignored on GitHub Actions. [HKO use conditions](https://www.hko.gov.hk/en/appweb/applink.htm).
- JMA: [two-week issued temperature forecast](https://www.data.jma.go.jp/cpd/twoweek/), with its public station JSON under data/Latest/. Week 1 is daily maxima/minima; week 2 is the five-day average of the respective daily extrema, placed at the central date, with the issued range when available. The page's 05:00/11:00 update retains the previous afternoon's five second-week centres. The public [probability guidance](https://www.data.jma.go.jp/risk/probability/) CSV is separately collected and used only as a labelled fallback if no usable issued second-week series is available; its numerical CDF supplies the 10th–90th percentile range if resolvable. Tokyo is the official representative station, not the Minato grid point.
- Output: optional checksum-bound latest/official_outlook.json, latest/chart_official.png and latest/chart_official.svg. Valid official forecast points are rendered on fourteen date slots with gaps and separate groups for daily values versus five-day averages. Native HKO probability graphics have their own date axes. The two existing IFS and AIFS charts and their methods are unchanged. Missing/stale official sources are reported independently and do not gate the existing required model products. Both the pinned report reader and local publication checks verify the optional product identity and checksums.


## WeatherNext 3 comparison (2026-12-14)

The existing collector optionally retrieves Google DeepMind / Google Research WeatherNext 3
via the documented [Open-Meteo API](https://open-meteo.com/en/docs/google-weathernext3-api),
using its ensemble-mean model ID and hourly temperature, P10/P90, dew point, pressure,
precipitation, wind and solar radiation. It runs after the existing core jobs and uses
the same rate-limit controller. No workflow or schedule is added. Set
WEATHER_WEATHERNEXT3=0 to disable the supplementary requests.

The city JSON carries weathernext3 with timestamps, units, grid position, field
errors, normalized hourly arrays and attribution; the full raw artifact retains
the provider response. calculated.json and validation.json carry a non-blocking
weathernext3 block. Table 1 adds a separately labeled temperature comparison,
Table 4 adds same-window mean-series cold-surge evidence. The 24-hour comparison
reports precipitation, mean sea-level pressure, mean wind and material IFS
differences in both temperature extrema and accumulated precipitation. The 14-date numerical
comparison for Tokyo/Hong Kong leaves incomplete windows blank; the existing
three chart images are unchanged. Missing or malformed WeatherNext data cannot
invalidate the primary IFS/AIFS forecast.

The API returns rolling valid-time ensemble summaries, with no verified cycle
timestamp. Hourly mean-series extrema are not mean member extrema; P10/P90 are
hour-specific, not confidence grades or daily event probabilities. No gusts,
member-based snowfall probabilities, joint surge probabilities or nonlinear
member-average WBGT are inferred. Accumulations use (start,end]; instantaneous
statistics use [start,end). The morning report requires a recorded completion
after the response body is read and parsed, strictly before the edition cutoff.
A request start timestamp alone does not qualify the result. No future-use claim is made based on this reference alone.

Licence: Open-Meteo's [published API data licence](https://open-meteo.com/en/licence)
and [non-commercial terms](https://open-meteo.com/en/terms) offer API data as CC BY 4.0;
the model documentation is part of that API. Attribution and modifications are
recorded. This is reliance on the provider's advertised API licence, not
independent confirmation of its upstream Google agreement. Review any later
product-specific restrictions; disable the optional requests if needed.

Direct Weather Lab cyclone CSV/ATCF downloads and Google Cloud WeatherNext
datasets are separate sources under [Google's terms](https://developers.google.com/weathernext/guides/disclaimers).
Live data cannot be assumed publicly redistributable or available to all users;
historical status is based on valid time, not initialization time. They are not
automatically downloaded or written to the public repository by this integration.
The calculated cyclone status explicitly identifies the missing qualification.
Before enabling a separate authorized route, qualify the exact endpoint, product,
cycle, storm/member identity, basin-wide coverage including model-only genesis,
quadrant 34kt radii, valid times, missing-data behaviour and redistribution rights.
No named-storm-only shortcut, no zero-risk inference, and no WNP watch changes.

### WeatherNext radiation and WBGT reference (2026-12-14)

The comparison requests direct horizontal radiation in addition to global horizontal radiation. Both are preceding-hour mean W/m², not instantaneous values. It validates direct <= global, derives diffuse radiation as their difference, integrates the 24 hourly means to MJ/m², and compares to identically timed IFS radiation when units and coverage match. A rejected optional direct-radiation request falls back to the original basic WN3 request; the responses are never spliced. The primary instantaneous IFS Liljegren WBGT is unchanged. The optional WN3 Liljegren diagnostic uses 25 endpoint values of hourly ensemble-mean temperature, dew point, MSLP and wind; derives RH from mean T/dew point, estimates surface pressure from reported elevation, uses each interval's mean radiation and approximate interval solar geometry. This is a nonlinear diagnostic of mean inputs, not the mean of member WBGT, an instantaneous maximum, or a replacement for the validated IFS product. Missing direct beam, elevation, endpoints, inconsistent radiation or nonfinite solver output leave the diagnostic unassessed. All supplements remain non-blocking.

### Checksum-bound JMA Table 2 receipt

Run the report-time reader as above regardless of the main bundle state. Retain
its JSON even when both points are unavailable. Once Table 2 is available, use
the **same** JSON to produce a separately attributed report-consumer table and
receipt (do not alter the core manifest-bound table in place):

```sh
python3 scripts/annotate_kikikuru.py --target-date-jst YYYY-MM-DD --receipt jma.json \
    --table2 table2.md --out-table2 report-table2.md --out-proof jma-table2-receipt.json
```

Use this resulting Table 2 in Part 2 and retain the original JMA reader JSON,
original/generated table, report table and proof together. The proof binds
the inputs and output by SHA-256 and records each point's status and actual
read interval. A later edition correction is not proof of morning consumption;
user-facing delivery is a separate acceptance check.
