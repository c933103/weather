#!/usr/bin/env python3
"""Calculate and render this collection, publishing checksum-bound products."""
import argparse
import hashlib
import json
import os
from pathlib import Path

from collect import iso_now
from compute import compute_bundle
from read_bundle import verify_bytes


def file_entry(path):
    blob = path.read_bytes()
    return {'path': f'latest/{path.name}', 'bytes': len(blob),
            'sha256': hashlib.sha256(blob).hexdigest()}


def prepare(output):
    latest = output / 'latest'
    manifest_path = latest / 'manifest.json'
    manifest = json.loads(manifest_path.read_text())
    raw_path = output / manifest['raw_artifact']['filename']
    raw_bytes = raw_path.read_bytes()
    verify_bytes(raw_bytes, manifest['raw_artifact'])
    raw = json.loads(raw_bytes)
    for key in ('target_date_jst', 'collection_utc', 'window_start_utc', 'window_end_utc',
                'collector_commit', 'workflow_run_id'):
        if raw.get(key) != manifest.get(key):
            raise ValueError(f'RAW_MANIFEST_IDENTITY_MISMATCH: {key}')
    calculated = compute_bundle(raw)
    calculated['source_raw_sha256'] = manifest['raw_artifact']['sha256']
    calc_path = latest / 'calculated.json'
    calc_path.write_text(json.dumps(calculated, ensure_ascii=False, allow_nan=False), encoding='utf-8')
    manifest['files']['calculated'] = file_entry(calc_path)
    products = {'calculation_ready': calculated['calculation_quality']['ready'],
                'chart_ready': False, 'chart_aifs_ready': False, 'chart_official_ready': False,
                'prepared_at_utc': iso_now(),
                'execution': 'GitHub Actions' if os.getenv('GITHUB_ACTIONS') == 'true' else 'local'}
    # Remove a prior product before rendering so a failed retry cannot publish it.
    chart_path = latest / 'chart.png'
    chart_path.unlink(missing_ok=True)
    chart_path.with_suffix('.svg').unlink(missing_ok=True)
    try:
        from render_chart import render
        products['chart_coverage'] = render(raw, raw['target_date_jst'], chart_path)
        products['chart'] = file_entry(chart_path)
        svg_path = chart_path.with_suffix('.svg')
        if svg_path.exists():
            products['chart_svg'] = file_entry(svg_path)
        products['chart_ready'] = True
    except Exception as exc:
        products['chart_error'] = f'{type(exc).__name__}: {exc}'
        chart_path.unlink(missing_ok=True)
        chart_path.with_suffix('.svg').unlink(missing_ok=True)
    # AIFS variant of the chart (same design; AIFS ensemble only — no EC46
    # tail). Its failure never blocks the main products.
    chart_aifs_path = latest / 'chart_aifs.png'
    chart_aifs_path.unlink(missing_ok=True)
    chart_aifs_path.with_suffix('.svg').unlink(missing_ok=True)
    try:
        aifs_used = any('aifs' in (marker or '')
                        for city_record in raw.get('cities', {}).values()
                        for marker in ((city_record.get('aifs_chart_hourly') or {})
                                       .get('sample_model') or []))
        if not aifs_used:
            raise ValueError('AIFS tier absent from the collected series')
        from render_chart import render as render_any
        products['chart_aifs_coverage'] = render_any(
            raw, raw['target_date_jst'], chart_aifs_path, flavour='aifs')
        products['chart_aifs'] = file_entry(chart_aifs_path)
        svg_aifs = chart_aifs_path.with_suffix('.svg')
        if svg_aifs.exists():
            products['chart_aifs_svg'] = file_entry(svg_aifs)
        products['chart_aifs_ready'] = True
    except Exception as exc:
        products['chart_aifs_error'] = f'{type(exc).__name__}: {exc}'
        chart_aifs_path.unlink(missing_ok=True)
        chart_aifs_path.with_suffix('.svg').unlink(missing_ok=True)
    # Independent official forecast companion; never gate IFS/AIFS on this.
    official_path = latest / 'official_outlook.json'
    chart_official_path = latest / 'chart_official.png'
    for file in (official_path, chart_official_path, chart_official_path.with_suffix('.svg')):
        file.unlink(missing_ok=True)
    try:
        from official_outlook import normalize, attach_chart_annotations, render as render_official
        outlook = raw.get('official_outlook') or normalize(
            raw.get('sources', {}), raw['target_date_jst'], raw['collection_utc'])
        attach_chart_annotations(outlook, raw, calculated)
        official_path.write_text(json.dumps(outlook, ensure_ascii=False, allow_nan=False), encoding='utf-8')
        products['official_outlook'] = file_entry(official_path)
        products['chart_official_coverage'] = render_official(outlook, chart_official_path)
        products['chart_official'] = file_entry(chart_official_path)
        products['chart_official_svg'] = file_entry(chart_official_path.with_suffix('.svg'))
        products['chart_official_ready'] = True
    except Exception as exc:
        products['chart_official_error'] = f'{type(exc).__name__}: {exc}'
        for file in (chart_official_path, chart_official_path.with_suffix('.svg')):
            file.unlink(missing_ok=True)
    # The pipe tables are deterministic formatting of the calculated bundle
    # (user, 2026-11-07: also GitHub-generatable, like the chart). A table
    # failure never blocks the chart or the calculation.
    table1_path = latest / 'table1.md'
    table2_path = latest / 'table2.md'
    table1_path.unlink(missing_ok=True)
    table2_path.unlink(missing_ok=True)
    try:
        from render_tables import render_tables
        t1, t2 = render_tables(raw, calculated)
        table1_path.write_text(t1, encoding='utf-8')
        table2_path.write_text(t2, encoding='utf-8')
        products['table1'] = file_entry(table1_path)
        products['table2'] = file_entry(table2_path)
        products['tables_ready'] = True
    except Exception as exc:
        products['tables_error'] = f'{type(exc).__name__}: {exc}'
        products['tables_ready'] = False
        table1_path.unlink(missing_ok=True)
        table2_path.unlink(missing_ok=True)
    # Message 3's structured outlook tables (Table 3 cyclones, Table 4 the
    # fixed-row special outlook), rendered from the same calculated bundle.
    # A failure here never blocks the tables, the chart or the calculation.
    table3_path = latest / 'table3.md'
    table4_path = latest / 'table4.md'
    table3_path.unlink(missing_ok=True)
    table4_path.unlink(missing_ok=True)
    try:
        from render_tables import render_outlook
        t3, t4 = render_outlook(raw, calculated)
        table3_path.write_text(t3, encoding='utf-8')
        table4_path.write_text(t4, encoding='utf-8')
        products['table3'] = file_entry(table3_path)
        products['table4'] = file_entry(table4_path)
        products['outlook_ready'] = True
    except Exception as exc:
        products['outlook_error'] = f'{type(exc).__name__}: {exc}'
        products['outlook_ready'] = False
        table3_path.unlink(missing_ok=True)
        table4_path.unlink(missing_ok=True)
    # Structured validation of every reported variable and hazard, plus
    # mechanical product checks (review fix, 2026-11-08). Published as
    # validation.json; the 06:00 run reads it before composing anything.
    validation_path = latest / 'validation.json'
    validation_path.unlink(missing_ok=True)
    try:
        from validate import build_validation, check_products
        validation = build_validation(raw, calculated)
        validation['products'] = check_products(products, latest)
        validation['official_outlook'] = {
            'collection_inputs': raw.get('quality', {}).get('official_outlook_inputs', {}),
            'chart_coverage': products.get('chart_official_coverage', {}),
            'chart_ready': products.get('chart_official_ready', False),
            'chart_error': products.get('chart_official_error'),
            'note': 'Daily extrema and centered five-day averages are distinct. HKO extended graphics retain their original probability scale.',
        }
        validation['coverage']['products_invalid'] = sorted(
            k for k, v in validation['products'].items() if v['status'] == 'invalid')
        validation_path.write_text(json.dumps(validation, ensure_ascii=False, indent=2), encoding='utf-8')
        products['validation'] = file_entry(validation_path)
        products['validation_ready'] = True
    except Exception as exc:
        products['validation_error'] = f'{type(exc).__name__}: {exc}'
        products['validation_ready'] = False
        validation_path.unlink(missing_ok=True)
    manifest['products'] = products
    # Never replace the original collection quality with calculation/chart success.
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
    return products


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=Path('output'))
    products = prepare(parser.parse_args().output)
    print(json.dumps(products, ensure_ascii=False))
    return 0 if products['calculation_ready'] and products['chart_ready'] else 2


if __name__ == '__main__':
    raise SystemExit(main())
