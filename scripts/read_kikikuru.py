#!/usr/bin/env python3
"""Read the JMA inundation sidecar for the 06:00 JST report."""
import argparse
import datetime as dt
import json
from pathlib import Path
import re

from jma_kikikuru import (BRANCH, CITY_KEYS, FILE, JST, MAP, MAX_AGE, UTC, collect_display,
                         fetch_source, fresh_snapshot, parse_time, unavailable)

COMMIT = re.compile(r'[0-9a-f]{40}')
CITY_NAMES = {'tokyo_minato': '東京港区', 'takamatsu': '高松'}
READ_ERRORS = (AttributeError, KeyError, OSError, OverflowError, TypeError, ValueError)


def fetch_json(url):
    data, _ = fetch_source(url, 32 * 1024, 4)
    return json.loads(data)


def read_published(repository, day, at, snapshot=None, commit=None):
    if snapshot is None:
        ref = fetch_json(f'https://api.github.com/repos/{repository}/git/ref/heads/{BRANCH}')
        commit = ref['object']['sha']
    if not isinstance(commit, str) or not COMMIT.fullmatch(commit):
        raise ValueError('invalid JMA inundation data commit')
    if snapshot is None:
        record = fetch_json(f'https://raw.githubusercontent.com/{repository}/{commit}/{FILE}')
    else:
        record = json.loads(snapshot.read_bytes())
    return fresh_snapshot(record, day, at), commit


def point_record(snapshot, key, *, route, commit=None):
    point = snapshot['cities'].get(key, unavailable('JMA inundation point missing')).copy()
    if point['status'] != 'unavailable':
        point['analysis_at_utc'] = snapshot['analysis_at_utc']
        point['collected_at_utc'] = snapshot['collected_at_utc']
        point['route'] = route
        if 'collection_completed_at_utc' in snapshot:
            point['collection_completed_at_utc'] = snapshot['collection_completed_at_utc']
            point['collection_timing_status'] = 'completed_recorded'
        else:
            point['collection_timing_status'] = 'legacy_start_only'
        if snapshot.get('source_receipt_version') == 1:
            point['source_receipt_status'] = 'recorded'
            point['index_receipt'] = snapshot['index_receipt']
        else:
            point['source_receipt_status'] = 'legacy_unrecorded'
        if commit is not None:
            point['data_commit'] = commit
    return point


def report_text(key, point):
    status = point['status']
    if status == 'unavailable':
        return f'{CITY_NAMES[key]}（指定地点）取得不可'
    label = point['category'] if status == 'shaded' else '危険度の着色表示なし'
    stamp = parse_time(point['analysis_at_utc']).astimezone(JST).strftime('%H:%M JST')
    return f'{CITY_NAMES[key]}（指定地点）{label}（{stamp}解析）'


def read_display(repository, day, at, *, snapshot=None, commit=None, live_fallback=False, clock=None):
    result = {'target_date_jst': day, 'source': MAP}
    try:
        published, data_commit = read_published(repository, day, at, snapshot, commit)
        points = {key: point_record(published, key, route='github_sidecar', commit=data_commit)
                  for key in CITY_KEYS}
    except READ_ERRORS as exc:
        result['published_error'] = str(exc)
        points = {key: unavailable(str(exc)) for key in CITY_KEYS}

    missing = [key for key, point in points.items() if point['status'] == 'unavailable']
    if live_fallback and missing and at.astimezone(JST).date().isoformat() == day:
        try:
            direct_start = clock() if clock else at
            if direct_start.astimezone(JST).date().isoformat() != day:
                raise ValueError('direct retrieval began outside the edition date')
            direct = collect_display(direct_start, cities=missing)
            direct_completed = clock() if clock else at
            if clock is not None:
                direct['collection_completed_at_utc'] = direct_completed.isoformat()
            verified = fresh_snapshot(direct, day, direct_completed)
            result['direct_snapshot'] = verified
            for key in missing:
                points[key] = point_record(verified, key, route='jma_direct')
        except (*READ_ERRORS, ImportError) as exc:
            result['direct_error'] = str(exc)

    for key, point in points.items():
        if point['status'] == 'unavailable':
            point['source_receipt_status'] = 'not_applicable'
        point['report_ja'] = report_text(key, point)
    result['cities'] = points
    return result


def finalize_receipt(result, started, completed):
    """Judge each point at completion, not at the start of network I/O."""
    for key, point in result['cities'].items():
        if point['status'] != 'unavailable':
            analysis = parse_time(point['analysis_at_utc'])
            if not dt.timedelta() <= completed - analysis < MAX_AGE:
                point = unavailable('JMA point expired during report retrieval')
                point['source_receipt_status'] = 'not_applicable'
                point['report_ja'] = report_text(key, point)
                result['cities'][key] = point
    result['reader_started_at_utc'] = started.isoformat()
    result['reader_completed_at_utc'] = completed.isoformat()
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repository', default='c933103/weather')
    parser.add_argument('--target-date-jst', type=dt.date.fromisoformat, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--snapshot', type=Path,
                        help='Use the snapshot already fetched by the GitHub connector at --data-commit')
    parser.add_argument('--data-commit', help='Full Git commit of the connector-fetched snapshot')
    parser.add_argument('--live-fallback', action='store_true',
                        help='Fetch current public JMA tiles for any unavailable point')
    args = parser.parse_args()
    if not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', args.repository):
        parser.error('invalid GitHub repository')
    if bool(args.snapshot) != bool(args.data_commit):
        parser.error('--snapshot and --data-commit must be used together')
    started = dt.datetime.now(UTC)
    result = read_display(args.repository, args.target_date_jst.isoformat(), started,
                          snapshot=args.snapshot, commit=args.data_commit,
                          live_fallback=args.live_fallback, clock=lambda: dt.datetime.now(UTC))
    finalize_receipt(result, started, dt.datetime.now(UTC))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, ensure_ascii=False) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
