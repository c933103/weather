# Verify a delivered JMA Table 2 against the data branch (#22)

Offline evidence helper, **not** a collection run, publication, or proof of actual delivery. No fixture from this directory is user-facing weather information. No private report or mailbox content included. No workflow change.

Based on weather merge 766cfb28fd45a6103f81d611522569df29f8c9a7, including the reader and Table 2 annotator from #85. Set PYTHONPATH to that checkout's scripts directory with the normal collection dependencies installed. Run from inside a trusted local weather checkout. The separately fetched origin/data-kikikuru ref must include the revision under test. For controls alone, it must include fallback 875fb3dfdd88846a32d2709b224e0a3901a7c345 (2026-12-26) and the checkout must know 766cfb28. Do not rely on HEAD or latest data as a substitute for the actual report-time commit.

    PYTHONPATH="$PWD/scripts" python3 verification/weather-22/20270101/check_controls.py

This uses the real retained 26 December sidecar with a simulated reader clock and synthetic report, three cutoff classifications, and a separate synthetic recorded-format Git repo in a temporary directory. No origin remote is configured on the synthetic repo. It rejects 18 bad comparisons, including regenerated proofs for swapped source data or altered index and tile digests. The historical sidecar had no completion timestamp or source hashes. Those fields must remain unknown, not reconstructed.

For an actual edition, independently confirm the publication job's event, revision, completion and push time; obtain the four original consumer files and the original delivered message. Use strict UTF-8 bytes, not a regenerated or corrected document.

    PYTHONPATH="$PWD/scripts" python3 verification/weather-22/20270101/verify_consumer.py \
      --day YYYY-MM-DD --commit FULL_CONFIRMED_PUBLICATION_SHA \
      --receipt ORIGINAL_READER_JSON --original PRE_ANNOTATION_TABLE \
      --output ANNOTATED_TABLE --proof CONSUMER_JSON --message DELIVERED_MARKDOWN

Readback matches both point records to the Git object, recomputes the annotated table and all proof fields, and checks exact labels in their respective columns of the delivered remarks row under the configured header. This is a strict two-point sidecar comparison: a direct recovery, mixed acquisition, unsupported formatting, or unavailable point is not qualified by this check. Inspect it separately rather than inferring data loss. The verifier compares recorded source hashes; it does not redownload the original imagery. It reports source timing and read phase separately. Neither a Git timestamp nor a successful exit certifies scheduled publication, actual on-time delivery, or client rendering.
