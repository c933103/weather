# Weather #6: positive cyclone trajectory fixture (11 December 2026, 06 UTC)

**These data and results are based on data and products of the European Centre for Medium-Range Weather Forecasts (ECMWF).** Source binaries are unchanged, under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) and [ECMWF Open Data Terms](https://apps.ecmwf.int/datasets/licences/general/). The small JSON is derived from them. The separate New Delhi advisory is linked for comparison, not redistributed.

- [Direct IFS medium-range control, oper](https://data.ecmwf.int/forecasts/20261211/06z/ifs/0p25/oper/20261211060000-144h-oper-tf.bufr)
- [Direct IFS ensemble, enfo](https://data.ecmwf.int/forecasts/20261211/06z/ifs/0p25/enfo/20261211060000-144h-enfo-tf.bufr)

Both direct primary responses returned HTTP 200 around 15:34 UTC. This is the ECMWF IFS Open Data product, not EC46 and not the failing OpenCharts route. URLs age out of the public rolling archive; raw matching fixture bytes and checksums are retained here. Exact Weather source at the time: `3b4a00bacc569a2993de7748a64482a642f64d83`; nothing in that pipeline was changed or published.

| Stream | Length | BUFR v4 messages | Kaani evidence |
|---|---:|---:|---|
| oper | 11,497 bytes | 5 | 06B KAANI; 2.4°N, 72.7°E model analysis; +6 h centre 2.2°N, 72.1°E |
| enfo | 325,290 bytes | 33 | 06B KAANI; 51 explicit member IDs in this message; 41 nonmissing centres at +6 h; 674 nonmissing centre forecast points |

ecCodes 2.41.0/data tables from Debian 13 decoded these exact v4, WMO table 35 bytes. The provider recommends ecCodes 2.42.0 or newer for the operational feed; this test does not pin or waive that requirement. Key pairing matters: `008005` significance 5 is model analysis, 1 is storm centre, 3 is location of maximum wind, 4 is perturbed analysis. The first centre block can carry a different reference position (2.3°N, 72.8°E), not the control analysis. The ensemble archive also carries many other numbered IDs; neither catalogue presence nor a member with a missing point is an independent observation or official named cyclone. Preserve product/analysis/forecast distinctions and use the time step field, not the outer filename suffix, for point validity.

The independent [IMD/RSMC advisory based on 06 UTC](https://mausam.imd.gov.in/backend/assets/cyclone_pdf/Tropical_cyclone_advisory_No_23_based_on_0600_UTC_of_11_12_2026.pdf#page=1) confirms Kaani near 2.3°N, 72.4°E (35 km from IFS analysis), and gives its separate 12 UTC forecast 2.4°N, 71.9°E (31 km from IFS +6 h). The latter distance compares forecasts, not error against an observation. The location/name comparison checks that this is the correct case, not forecast reliability.

Replay offline with `bufr_dump` and its definitions on PATH:
```sh
sha256sum -c SHA256SUMS
python check_kaani_import.py > /tmp/weather-kaani-result.json
cmp result.json /tmp/weather-kaani-result.json
python test-framing.py
```

The check tests positive raw data, empty bytes, an HTML error body, a truncated BUFR, and unexpected trailing bytes. It is a fixture-specific harness, not a general decoder or live source adapter. Keep the tracker open: obtain a separate authenticated-to-source absence witness (eligible cycle through official inventory vs missing or lagged object); test transport unavailable separately from missing/404 and malformed data; review basin selection, staggered horizons, and member/identity preservation in the actual Weather entry point before enabling. Do not substitute this for EC46, change cadence or publish the fixture as a forecast.
