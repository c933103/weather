# Weather #6: replay hosted forecast fallback without network

Source `3b4a00bacc569a2993de7748a64482a642f64d83` on main, using local ecCodes 2.50.0 (independent native stack). [Hosted push smoke run 48793475661, artifact 16526868055](https://github.com/c933103/weather/actions/runs/48793475661/artifacts/16526868055), test edition 2026-12-12 JST, collected Dec 11 13:37 UTC; not published and not the normal morning execution. Test the fallback via real `collect_tracks` → `compute_bundle` → `render_outlook`, with HTTP simulated only at the download boundary. [Independently retained matching 06 UTC ECMWF input bytes](https://github.com/c933103/weather/tree/bbba48a672fa7ffa78ac2abfd1ce0b16b776e783/verification/weather-6/20261211-kaani). No new upstream request.

- OpenCharts returned HTTP 404 at all six attempted basetimes in the actual runner evidence. Newer 12 UTC BUFR candidates returned 404 at data.ecmwf.int and 503 at the listed S3 mirror at this capture; the older 06 UTC request succeeded. This does not establish later availability or a provider outage.
- Exact archived input hashes equal hosted metadata. Native re-decode reproduces the complete hosted output per stream: operational 5 total messages, **0** selected western North Pacific records; ensemble 33 messages, **4** selected regional records. Kaani is not in the western North Pacific result.
- Full `cyclone_watch` and every byte of Table 4 match the hosted artifact. The nearest ensemble model sample to the tested Taiwan representative points is about 580 km away, not a named storm claim or an all-clear. Bounds and no-impact-inference language remain intact.
- Negative control: change only ensemble to unavailable. The report declares the two-stream check incomplete and proximity unknown at all four screened areas, not zero nearby forecast centres. No EC46 replacement, real-impact determination, live deployment or publication. Keep #6 open for ordinary on-time published acceptance.

Replay from the source root using the same ZIP and the directory containing the archived `oper.bufr`/`enfo.bufr`:
`PYTHONPATH=scripts python /path/to/replay.py /path/to/hosted-archive.zip /path/to/BUFR-directory`
