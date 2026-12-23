# Draft integration of the Tamsui tide-window qualification

This is a draft parser change, not an approval to use the 12-hour gap threshold in production. Require an alternating chain through both adjacent boundary witnesses and do not publish unqualified partial extrema. A duplicate timestamp in the HTML cannot suppress the XML fallback. Complete three-event windows are valid. An absent witness is unverified coverage; do not fabricate one or borrow the nearby station 1102. Tide sources, collection times, API request shape, and production deployment are unchanged.

Run `python -m unittest discover -s tests -p test_tamsui_datastore.py`. Fourteen targeted tests pass. For the separate archive replay run `PYTHONPATH=scripts python verification/tamsui-70/20261217-2030/replay.py /path/to/district-65000100.xml` with the Tamsui district member of the [retained Dec 17 fixture](https://github.com/c933103/weather/tree/15d44eb3f9c7beae0e92e574f79d2e7497dc832e/verification/tamsui-70/20261217-0130).

The replay separates two checks that must not be conflated:

- Structural coverage: each of the 30 clean 05:00 Taipei windows is replayed with only a synthetic, one-hour-old `Sent` value so the production parser can exercise validity, alternating extrema, adjacent boundary witnesses, and deletion rejection independently of the archive's fixed issuance time. Four windows contain three extrema and 26 contain four; one further window is refused beyond declared validity. The replay also rejects 116 single-event and 146 adjacent-pair deletion cases in XML.
- Issuance qualification: the untouched archived XML is separately passed through the same production parser for every in-validity window. The replay asserts acceptance only while its original `Sent` value satisfies the production rule `start - 36 hours <= Sent < start`, and rejection afterwards.

The synthetic timestamp is test scaffolding only. It is not a distinct provider issuance, live REST acceptance, or permission to weaken the production freshness gate. HTML here is reconstructed from the same archived rows and is not independent evidence.

Keep the draft open until a distinct provider issuance and the authenticated hosted response path are checked. Known case: when an issue starts after its nearest preceding tide, this rule refuses even an intact window unless a compatible earlier issue can independently establish the boundary. Do not interpret that refusal as a verified missing tide.
