# Dec 9 JST chart-only recovery

- Original published data commit: `5037347f712f7cdb4baf9490f2f3275c5765afbc`; collector: `dffdd5a7f1123bc2d55559ae575c18a0af3a5049`.
- Both Dec 9 manifest chart flags were false (Rscript not available at preparation). Nevertheless the four chart files were present on data, with the same blob IDs as the preceding Dec 8 and recovery revisions. Both existing SVGs started Dec 7. The normal reader ignored them because the manifest did not advertise them; direct chart URLs still showed the older edition.
- Generated IFS and AIFS PNG/SVG pairs with the collector's unchanged Python/R renderer. Inputs were manifest-size/SHA-256 verified city records loaded from the exact archived data commit, not a new collection. 14 high and 14 low windows and 28 composited icons in both charts; all date ticks start Dec 9 and end Dec 22. Local PNG integrity and visual QA plus exact SVG date labels were checked. Only four charts and their manifest/validation entries changed; collection metadata, tables, and partial warning-source status didn't change.
- Offline renderer: Debian trixie R 4.5.0, ggplot2 3.5.1, jsonlite 1.9.1, ragg 1.3.3, svglite 2.1.3, png 0.1.8 and system Noto Sans CJK JP; no global install. The pinned data repair is [`278acb52e92758c8bc85d8df44eedad22e8140de`](https://github.com/c933103/weather/commit/278acb52e92758c8bc85d8df44eedad22e8140de).

Reproduce with the renderer dependencies installed: check out the exact collector commit above, fetch the exact original data commit above, and run this evidence directory's `restore_charts.py` from the collector repository root (the file can be copied into that checkout). Set `WEATHER_RSCRIPT` only when necessary. It writes `offline-restore/latest`, makes no upstream source requests, and never publishes. Rendered SVG IDs and file bytes can differ with rendering-library versions; the collection and data bindings, chart dates and coverage must not. The ordinary same-date manual sharing path should stage the whole manifest-matched snapshot atomically and remove unadvertised optional products.

Chart PNG checksums:
- IFS: `c840edf0b714eec65cd05028f7270905ca6d621275e1cf174caa6011fb99f56a`
- AIFS: `08a2babf9001f3c361b4c34cae3cac91de157e96eda0ba8e162572c8e961df68`
