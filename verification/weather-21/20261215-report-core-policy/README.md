# Weather #21 report-core policy exercise

This is an offline design/regression probe, not a change to the guard, publisher, workflow or data branch. Reconstruct the sanitized Dec 15 recovery from Weather data commit `2a1173700d6bb8263f359141f62f7c2fc135ef48` using `../20261215-recovery-publisher/reconstruct.py` and the procedure in that README. Then run:

```sh
PYTHONPATH=/path/to/exact-collector/scripts python3 probe.py /path/to/reconstructed-fixture/latest > replay.json
cmp replay.json expected-sanitized.json
```

Collector `366fe88e146486d736932ff45f2b1b307ca4a2e9`; `collect.py` blob `9a45f8a4bc4c318d6468acae8da34b3d6a39264a`, `read_bundle.py` blob `b79994c98de6c5d62487254cc60218e51c568731`. Results on original and sanitized replay are identical except the documented byte-different manifest SHA.

The base report gate must check actual per-city IFS/GFS/air data, timing identity and required window, a checked base PNG and four tables, calculation readiness by city, and the required long primary temperature coverage; presence of all JSON files and a global quality flag do not decide it. Missing non-base companion charts and incomplete hazards do not turn a usable numerical report into no report. That is not an all-clear or permission to omit companion coverage from the user report. The probe only checks PNG signature and nonempty Markdown, not chart decoding, table semantics or the client UI.

The same-edition quality floor is a different publication decision: protect a verified complete bundle from a later incomplete one, retain the incomplete run as dated recovery, and allow a structurally qualified recovery to repair an earlier canonical partial without requiring it to be younger than that partial. A first/new-date partial stays visible as partial. The tests cover six orderings including an older edition; they do not change any standing cutoff rule. Before production integration resolve: use exact existing collector/date/freshness checks outside the prototype; validate both branch snapshots before comparison; distinguish incomparable partials, including independently useful newer hazard evidence; preserve raw/partial diagnostics durably; recompute against authoritative tip after a race, never force-push. Legacy profile compatibility and operational collector dispatch are separate. No run was dispatched by this probe.
