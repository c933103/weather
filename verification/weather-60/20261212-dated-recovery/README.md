# Weather #60: frozen Dec 13 recovery replay

Evidence only; do not merge as production. At 06:00 JST, Dec 13 (21:00 UTC Dec 12), the published GitHub data branch already contained a same-edition recovery using a different manifest format. The canonical reader at f17df885c9fdfc8a188e064fd12f39f0816af754 rejects that schema even if its path is changed.

This offline prototype verifies the original input identity (distinct from the sanitized archive), partial hazard results, four tables, three PNGs and three SVGs. The reader validates the full set before returning attachments, and tests source-date windows, product digests, missing optional products and fallback from a corrupt newer candidate. Tested with the exact published dated products at commit `27a7c14a43a98d43df58b264b1512cdbd72eae3a`; no chart regeneration or collection. The candidate-selection test uses callbacks and the canonical happy path is a stub, not an end-to-end canonical reader test. The cross-product fixtures are not copied to this branch.

Reproduce from this directory (Python ≥3.9):

```sh
mkdir -p fixture
base=https://raw.githubusercontent.com/c933103/weather/27a7c14a43a98d43df58b264b1512cdbd72eae3a/recovery/2026-12-13/20261212T200711Z-dot-0506
for name in manifest.json calculated.json validation.json official_outlook.json table{1,2,3,4}.md chart{,_aifs,_official}.{png,svg}; do
  curl -fLsS "$base/$name" -o "fixture/$name" || exit 1
done
git show f17df885c9fdfc8a188e064fd12f39f0816af754:scripts/read_bundle.py > read_bundle.py
python3 test_dated.py
```

The adjacent `collect.py` is a minimal import shim for the three pure reader functions under test only; no collector is invoked. The actual automated reporter still needs to select against a pinned data ref, run its real formatter and verify user-facing native chart attachments. No schedule, main/data ref, or published forecast changed. A later 06:30 JST correction is outside this fixture.
