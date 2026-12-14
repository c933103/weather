# Weather #21: offline end-to-end publication replay

The original Dec 15 JST fallback collected at 05:07:04 JST on collector
`366fe88e146486d736932ff45f2b1b307ca4a2e9`. This replay isolates the
publisher and canonical reader from the missing/late hosted dispatch.
The only Git push allowed is over the file protocol to a fresh local bare
repository. Never point this test at the real publishing destination.

1. Get the collector's exact source tree and shallow-fetch the Weather data
   commit `2a1173700d6bb8263f359141f62f7c2fc135ef48` into `$tmp/public` as
   `refs/heads/data`. Its canonical manifest is still December 9. The
   same commit contains `recovery/2026-12-15/20261214T200704Z-dot-0506/`.
2. Copy that dated directory to an external fixture path and execute
   `python3 reconstruct.py /path/to/dated-directory "$tmp/fixture"`.
   This verifies all nine parts, the complete archive, and each member.
   It reconstructs the canonical manifest with sanitized `official.json`.
3. Copy `readback.py` into `$tmp`. Run
   `bash replay.sh "$tmp" /path/to/exact-collector-source "$tmp/fixture"`.
   The publisher rejects a corrupted chart without changing the local ref.
   With clean input it creates one fast-forward commit touching only
   `latest/`; `recovery` and `wnp-watch` tree IDs do not change.
   A separate clone uses the canonical reader as of 06:00 JST.
4. Compare the result with `sanitized-result.json`, disregarding the
   disposable local commit SHA, which incorporates the current Git time.

The original unredacted input was exercised only on the local test remote.
Its canonical readback and freshly reconstructed public fixture agree for
18 of 20 objects (including all four tables and six chart files). Only
the official normalized payload and its manifest differ by design.
The original manifest SHA-256 is
`1354785c0c9776d3d6c849d63efea25074d09437c0f724764dd3db1b51bebe22`.
Four cities have 4,512 finite required values and 12 single HTTP 200
attempts. Hazards remain partial. This does not establish regular hosted
dispatch or publication, authenticated access, or delivery in the user
interface. No production ref or data was modified.
