# Weather #22 | Run the existing reader from a clean directory

**What failed:** copying only collect.py, jma_kikikuru.py, read_kikikuru.py and annotate_kikikuru.py from 766cfb28fd45a6103f81d611522569df29f8c9a7 is insufficient. Both entrypoints fail before their argument parsers. The JMA module imports the city configuration, time zones and parser from collect.py. At module scope that collector also imports ifs_cyclone.py and official_hazards.py. Adding either one alone still fails. This is a reproduced packaging problem, not evidence that a particular reporter encountered this exact exception.

**Use the existing complete checkout when possible.** Otherwise kikikuru-source-766cfb28.zip contains only the six public source files under scripts/, byte-for-byte from the same merged revision. No replacement reader, weather records, third-party packages, report data or credentials are in the ZIP. Use a trusted Python environment with the repository's runtime dependencies; in particular provide Pillow for direct image decoding and an available Asia/Tokyo time zone. A successful --help alone is not a live-data or forecast test.

Verify the ZIP SHA-256 before extracting: fe3441ac364624c3b45ad72984aa526df63edb11b51a17c6c6ce2273eb8f770d. Use a clean directory to avoid shadowing imports. From the extracted root, with the actual edition day and the original unmodified core Table 2:

    python3 scripts/read_kikikuru.py --target-date-jst "$day" --out "$out/kikikuru.json" --live-fallback
    python3 scripts/annotate_kikikuru.py --target-date-jst "$day" --receipt "$out/kikikuru.json" --table2 "$table" --out-table2 "$out/report-table2.md" --out-proof "$out/jma-table2-receipt.json"

The same receipt must accompany the actual input, output, and proof. Check the exact per-point wording against the message. Preserve these files privately. Never replace the actual receipt with a replay. No schedule or workflow change.

## Independent offline verification

From this directory, with an existing weather checkout containing both the code and the Jan 2 fallback data revision 6989f30bcff1b09671f4d88d8151e9de8e9b7c78:

    sha256sum -c SHA256SUMS
    python3 -B verify_handoff.py /path/to/weather

Checks the ZIP inventory, each member against the Git pin and SHA-256, both isolated CLIs with four, five and six files, both saved points at the historical independent reader times, a synthetic annotation and the strict hourly expiry. The archived source receipts are checked as records, not against a fresh download. The offline replay matches the exact earlier independent HTTP reader JSON digest. It cannot recover a missing report-time receipt or turn an independent fallback into an ordinary scheduled workflow. See the adjacent 20270101 verifier for the full delivery evidence needed. This directory contains no private final message or private report.
