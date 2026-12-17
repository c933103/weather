# Tamsui tide coverage at the actual weather-report hour

Scope: evidence only; no change to PR #70, transport, publication, or threshold. The public dataset [F-A0021-001](https://data.gov.tw/dataset/7038), location 65000100, is the archived Taiwan Central Weather Administration Dec 17 issuance (00:07:02 Taipei, validity Dec 17 00:00 through Jan 17 00:00, half-open). The previous run's fixture/replay has the archive's source and digest: [20261217-0130](../20261217-0130/README.md). The equivalent tested report schedule is 06:00 JST, or 05:00 Taipei; each window is 24 hours. These are overlapping replay windows using one issuance, not 30 live scheduled editions or 30 different issuances.

The fail-closed control requires an in-validity event strictly before the window, an in-validity event at or beyond its exclusive end, an on-time issuance, and an alternating sequence to both neighbors. It tests the earlier exploratory 12-hour gap limit; the result is not authority to ship that limit. The two neighbors are evidence of continuity, not extra report events. Do not pad the month with the four rows past the validity end or use annual station 1102 as an independent district inventory.

| Replay | Clean | Single missing event | Adjacent missing pair |
|---|---|---|---|
| Actual daily report hour | 30 qualified, including four with three genuine extrema; 1 beyond validity | 116/116 rejected | 146/146 rejected |
| All 721 hourly starts with window within validity | 715 qualified; 5 unbracketed, 1 issued late | 2,762/2,762 rejected among ordinarily qualifying windows | 3,477/3,477 rejected among ordinarily qualifying windows |

The stricter rule cannot establish completeness at an unbracketed source edge. It replaces a false claim of coverage with explicit incomplete coverage, and does not cost a scheduled edition within this archived issuance. The first scheduled report has a preceding event, which explains why the known archival-edge slip is not by itself evidence of a failure at the real report hour. Validate a distinct same-district issuance and actual hosted XML/HTML paths before changing the collector or declaring runtime acceptance.

With Python 3, put edition_bracket.py in the same directory as continuity.py from the preceding replay and the extracted district-65000100.xml; run python edition_bracket.py > result-edition.json.
