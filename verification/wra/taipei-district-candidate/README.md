# Weather #23 · Taipei district CAP candidate

Base commit `cab6d2478055214635d68e59d3474bc7e5f198a5` includes #76.
The source gate `DISTRICT_QUALIFIED` is false. The offline tests patch it in
memory. No bundle field, environment variable or CLI switch enables it.

## Reproduce

Run from the patched repository root with Python 3.12 and Taipei timezone data.
The fixtures replace provider I/O. No credentials, live collection or publication
are needed.

```sh
PYTHONPATH=scripts:tests python3 -B -m unittest -v \
  test_ncdr_district_relay test_ncdr_river_relay test_ncdr_wra_qualification \
  test_official_hazards test_render_tables test_collection test_rate_limit
```

Expected result on this base is 92 passed, including 17 district tests.
For the new tests alone run
`python3 -B -m unittest discover -s tests -p 'test_ncdr_district_relay.py' -v`.

## What the tests establish

The collector reads the active Atom feed once. Both products use the same
immutable bytes and receipt time. Each successful source retains the same Atom
text for independent JSON replay. Each product accepts at most four distinct
CAPs. An over-limit product fetches none. Either product can fail independently.
The shared maximum is four simultaneous CAP requests, split two per product
when both have work. A 55-second monotonic CAP budget allows two nominal waves
of two 8-second attempts with up to 10 seconds of backoff. Pending work is
cancelled at cutoff. Running socket reads may finish later and cannot change
the returned result. The budget excludes the initial Atom fetch.

| Offline check | Expected Taipei Table 2 result |
| --- | --- |
| Mixed Datong Flood and highWater, no numerical city rows | Conditional level 2, linked WRA CAP via NCDR, explicit Taipei interval and river level 3 |
| District list overflow, timeout or invalid CAP | River warning remains, district coverage unknown |
| River overflow or timeout | District notice remains, river coverage unknown |
| Reversed Update and Alert, then exact Cancel | Wenshan replaces Datong, then neither district is shown |
| Conflicting district name and code | Conflict remains unresolved alongside any unrelated valid notice |
| Stale feed, quiet sample or ReservoirDis alone | No verified positive and no all-clear |
| Disabled candidate, including replay of candidate output | Existing river behavior only |

The report checks the complete CAP set again and resolves references before
filtering at the later of collection start, edition start and actual acquisition.
The CAP interval includes effective time and excludes expiry. Physical flooding
cannot be inferred from CAP certainty. The sample state is separate from KML
status and overall coverage.

## Live evidence still required

Keep the gate closed until a real, current Taipei district positive on the
runner's all-active Atom feed matches the official WRA dashboard and the linked
public Flood CAP in the same observation window. Record dashboard and feed
capture times, Atom update, source URLs, CAP identifier, district name and
geocode, level, effective and expiry times, and any Update or Cancel references.
Check lifecycle and scope at report time. Historical fixtures, HTTP success,
quiet feeds, reservoir releases and undated KML cannot satisfy this check.
Review the evidence under [issue #23](https://github.com/c933103/weather/issues/23)
before any separate enablement change.
