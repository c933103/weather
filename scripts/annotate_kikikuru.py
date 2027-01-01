#!/usr/bin/env python3
"""Bind a previously acquired JMA report-time receipt to generated Table 2."""
import argparse
import datetime as dt
import hashlib
import json
import re
from pathlib import Path

from jma_kikikuru import CATEGORIES, CITY_KEYS, INDEX, JST, MAP, MAX_AGE, matching_receipt, parse_time, point_matches_analysis
from read_kikikuru import report_text

ATTRIBUTION = '気象庁「浸水キキクル」'


def digest(blob):
    return hashlib.sha256(blob).hexdigest()


def add_points(table_bytes, receipt_bytes, day):
    receipt = json.loads(receipt_bytes)
    if receipt.get('target_date_jst') != day or receipt.get('source') != MAP:
        raise ValueError('wrong edition or JMA source')
    if set(receipt['cities']) != set(CITY_KEYS):
        raise ValueError('JMA receipt must account for both configured points')
    at = parse_time(receipt['reader_started_at_utc'])
    completed = parse_time(receipt['reader_completed_at_utc'])
    cutoff = dt.datetime.combine(dt.date.fromisoformat(day), dt.time(6), JST)
    if not at <= completed or at.astimezone(JST).date().isoformat() != day or completed.astimezone(JST).date().isoformat() != day:
        raise ValueError('invalid receipt timing')
    edition_phase = ('completed_by_cutoff' if completed <= cutoff else
                     'crossed_cutoff' if at <= cutoff else 'started_after_cutoff')
    labels = []
    for key in CITY_KEYS:
        point = receipt['cities'][key]
        status = point['status']
        if (status not in ('unavailable', 'shaded', 'unshaded') or
                (status == 'shaded' and point.get('category') not in CATEGORIES.values())):
            raise ValueError('invalid JMA point status')
        label = report_text(key, point)
        if label != point['report_ja']:
            raise ValueError('JMA report labels do not match point values')
        if status != 'unavailable':
            analysis, collected = (parse_time(point[name]) for name in ('analysis_at_utc', 'collected_at_utc'))
            collection_completed = parse_time(point.get('collection_completed_at_utc',point['collected_at_utc']))
            if (not analysis <= collected <= collection_completed <= completed or
                    collected.astimezone(JST).date().isoformat() != day or
                    collection_completed.astimezone(JST).date().isoformat() != day or
                    not dt.timedelta() <= completed - analysis < MAX_AGE):
                raise ValueError('expired or future point at receipt completion')
            if not point_matches_analysis(point, key, analysis):
                raise ValueError('wrong JMA point identity')
            provenance = point.get('source_receipt_status')
            if provenance == 'recorded':
                if not matching_receipt(point.get('index_receipt'), INDEX) or not matching_receipt(point.get('tile_receipt'), point.get('tile_url')):
                    raise ValueError('invalid source receipt')
            elif provenance != 'legacy_unrecorded':
                raise ValueError('unknown source receipt')
            route = point.get('route')
            if route not in ('jma_direct', 'github_sidecar'):
                raise ValueError('unknown acquisition route')
            if route == 'jma_direct' and not at <= collected:
                raise ValueError('direct collection precedes this reader')
            if route == 'github_sidecar':
                from read_kikikuru import COMMIT
                if not COMMIT.fullmatch(point.get('data_commit', '')):
                    raise ValueError('missing immutable data commit')
            # A report-time read may finish shortly after its nominal start.
            # Label actual read time and do not silently attribute later data to 06:00.
            stamp = completed.astimezone(JST).strftime('%H:%M JST')
            label += f'・{stamp}読取'
            if provenance == 'legacy_unrecorded':
                label += '（取得原資料のハッシュ未記録）'
        elif point.get('source_receipt_status') != 'not_applicable':
            raise ValueError('unavailable point cannot claim a source receipt')
        labels.append(label + f'（{ATTRIBUTION}）')
    lines = table_bytes.decode('utf-8').splitlines(keepends=True)
    # Only accept the single generated Table 2. A header elsewhere in a
    # multi-table document must never authorize another table's cell order.
    rows = [i for i, line in enumerate(lines) if line.strip().startswith('|')]
    if (len(rows) < 3 or rows != list(range(rows[0], rows[-1] + 1)) or
            lines[rows[0]].strip() != '| | 香港 | 台北 | 東京港区 | 高松 |'):
        raise ValueError('expected one Table 2 in the configured city order')
    separator = re.compile(r'\|(?:\s*:?-{3,}:?\s*\|){5}')
    if not separator.fullmatch(lines[rows[1]].strip()):
        raise ValueError('missing Table 2 column separator')
    slots = []
    for i in rows[2:]:
        row = lines[i].strip()
        columns = row.split('|')
        if (len(columns) != 7 or columns[-1] or not columns[1].strip()
                or separator.fullmatch(row)):
            raise ValueError('ambiguous Table 2 body')
        if columns[1].strip() == '特記':
            slots.append(i)
    if len(slots) != 1:
        raise ValueError('expected exactly one Table 2 remarks row')
    i = slots[0]
    cells = lines[i].strip().split('|')
    if len(cells) != 7:
        raise ValueError('unexpected Table 2 remarks shape')
    for column, label in zip((4, 5), labels):
        if ATTRIBUTION in cells[column] or 'キキクル' in cells[column]:
            raise ValueError('JMA content already appears in Table 2; do not duplicate or overwrite')
        existing = cells[column].strip()
        cells[column] = ' ' + (existing + '・' if existing and existing != '―' else '') + label + ' '
    lines[i] = '|'.join(cells) + ('\n' if lines[i].endswith('\n') else '')
    output = ''.join(lines).encode('utf-8')
    proof = {'schema': 'jma_inundation_table2_consumer_v1',
             'target_date_jst': day, 'edition_cutoff_utc': cutoff.astimezone(dt.timezone.utc).isoformat(),
             'reader_started_at_utc': at.isoformat(), 'reader_completed_at_utc': completed.isoformat(),
             'edition_phase': edition_phase, 'receipt_sha256': digest(receipt_bytes),
             'input_table_sha256': digest(table_bytes), 'output_table_sha256': digest(output),
             'included_labels': dict(zip(CITY_KEYS, labels)),
             'point_statuses': {k: receipt['cities'][k]['status'] for k in CITY_KEYS},
             'point_source_receipt_statuses': {k: receipt['cities'][k]['source_receipt_status'] for k in CITY_KEYS}}
    return output, proof


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--target-date-jst', required=True, type=dt.date.fromisoformat)
    for option in ('receipt', 'table2', 'out-table2', 'out-proof'):
        parser.add_argument('--' + option, type=Path, required=True)
    args = parser.parse_args()
    if len({p.resolve() for p in (args.receipt, args.table2, args.out_table2, args.out_proof)}) != 4:
        parser.error('receipt, input table, output table and proof must be distinct files')
    output, proof = add_points(args.table2.read_bytes(), args.receipt.read_bytes(), args.target_date_jst.isoformat())
    args.out_table2.write_bytes(output)
    args.out_proof.write_text(json.dumps(proof, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
