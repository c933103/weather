#!/usr/bin/env python3
"""Publish bounded normalized files to the data branch; full raw is an artifact."""
import argparse
from datetime import date, datetime
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

from collect import CITIES, MANIFEST_SCHEMA
from read_bundle import (CHART_PRODUCTS, bundle_envelope, chart_product_enabled,
                         report_product_entries, validate_calculated,
                         validate_manifest_identity, verify_bytes, verify_report_product)


def git(*args, cwd=None, check=True, text=True):
    return subprocess.run(['git', *args], cwd=cwd, check=check,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=text)


def fetch_data_head(repository=None):
    remote = git('ls-remote', '--heads', 'origin', 'refs/heads/data', cwd=repository)
    if not remote.stdout.strip():
        return None
    commit = remote.stdout.split()[0]
    git('fetch', '--no-tags', '--depth=1', 'origin', commit, cwd=repository)
    return commit


def read_manifest(blob):
    manifest = json.loads(blob)
    if not isinstance(manifest, dict) or manifest.get('schema') != MANIFEST_SCHEMA:
        raise ValueError('Invalid forecast manifest schema.')
    if not isinstance(manifest.get('files'), dict) or not isinstance(manifest.get('quality'), dict):
        raise ValueError('Invalid forecast manifest files or quality.')
    value = manifest.get('target_date_jst')
    try:
        report_date = date.fromisoformat(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f'Invalid manifest report date: {value!r}') from exc
    if value != report_date.isoformat():
        raise ValueError(f'Invalid manifest report date: {value!r}')
    return manifest, report_date


def data_manifest(commit, repository=None):
    try:
        blob = git('cat-file', 'blob', f'{commit}:latest/manifest.json', cwd=repository, text=False).stdout
        return read_manifest(blob)
    except (subprocess.CalledProcessError, ValueError) as exc:
        raise ValueError(f'Cannot read the published manifest at data commit {commit}: {exc}') from exc


def collection_time(manifest):
    value = manifest.get('collection_utc')
    try:
        if not isinstance(value, str):
            raise ValueError
        timestamp = datetime.fromisoformat(value)
        if timestamp.utcoffset() is None:
            raise ValueError
        return timestamp
    except ValueError as exc:
        raise ValueError(f'Invalid collection timestamp: {value!r}') from exc


def verify_local_snapshot(latest, manifest, report_date):
    """Use the report reader's checks before promoting manual recovery."""
    commit = manifest.get('collector_commit')
    if not isinstance(commit, str) or not re.fullmatch(r'[0-9a-f]{40}', commit):
        raise ValueError('MISSING_OR_INVALID_LOCAL_COLLECTOR_COMMIT')
    validate_manifest_identity(manifest, report_date.isoformat())
    bundle_envelope(manifest)
    for key in (*CITIES, 'official', 'regional', 'calculated'):
        entry = manifest['files'][key]
        filename = f'{key}.json'
        if entry['path'] != f'latest/{filename}':
            raise ValueError(f'UNEXPECTED_DATASET_PATH: {key}')
        blob = (latest / filename).read_bytes()
        verify_bytes(blob, entry)
        record = json.loads(blob)
        if not isinstance(record, dict):
            raise ValueError(f'INVALID_DATASET: {key}')
        if key in CITIES and record.get('key') != key:
            raise ValueError(f'CITY_IDENTITY_MISMATCH: {key}')
        if key == 'calculated':
            validate_calculated(record, manifest)
    for key, entry, _ in report_product_entries(manifest.get('products', {})):
        value = verify_report_product(key, entry, lambda path: (latest / Path(path).name).read_bytes())
        if key == 'official_outlook' and (
                value.get('target_date_jst') != manifest['target_date_jst'] or
                value.get('collected_at_utc') != manifest['collection_utc']):
            raise ValueError('OFFICIAL_OUTLOOK_IDENTITY_MISMATCH')


def stage_snapshot(source, destination, manifest):
    """Mirror only manifest-advertised chart products, without touching inputs."""
    products = manifest.get('products')
    products = products if isinstance(products, dict) else {}
    excluded = set()
    disabled_entries = set()
    for key, (filename, _) in CHART_PRODUCTS.items():
        entry = products.get(key)
        enabled = chart_product_enabled(products, key)
        if not enabled and key in products:
            disabled_entries.add(key)
        if not enabled or not isinstance(entry, dict) or entry.get('path') != f'latest/{filename}':
            excluded.add(filename)
    if not isinstance(products.get('official_outlook'), dict):
        excluded.add('official_outlook.json')
    # Filter at copy time: replacing the destination alone does not help if
    # a reused input directory still contains yesterday's unadvertised charts.
    def ignored(directory, names):
        return excluded.intersection(names) if Path(directory) == source else set()
    shutil.copytree(source, destination, ignore=ignored)
    if disabled_entries:
        # Keep downstream clients that only read the public manifest from
        # advertising stale URLs. The source manifest/history remain intact.
        staged = {**manifest, 'products': {key: entry for key, entry in products.items()
                                          if key not in disabled_entries}}
        (destination / 'manifest.json').write_text(
            json.dumps(staged, ensure_ascii=False, allow_nan=False), encoding='utf-8')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', type=Path, default=Path('output'))
    args = parser.parse_args()
    source = (args.output / 'latest').resolve()
    manifest, candidate_date = read_manifest((source / 'manifest.json').read_bytes())
    if not manifest.get('workflow_run_id'):
        try:
            verify_local_snapshot(source, manifest, candidate_date)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            parser.exit(1, f'Local snapshot not promoted; preserve only as dated recovery: {exc}\n')
    repository = Path(git('rev-parse', '--show-toplevel').stdout.strip())
    parent = fetch_data_head(repository)
    if parent is not None:
        published, published_date = data_manifest(parent, repository)
        if candidate_date < published_date:
            print(f'Skipping publication for {candidate_date}: latest is already dated {published_date}.')
            return
        if candidate_date == published_date and manifest.get('workflow_run_id'):
            # Evidence-only probe, not a proposed complete publisher policy.
            # Trust a previously published core claim only after checking that
            # its exact files remain intact under the report reader's rules.
            old_core = published['quality'].get('core_24h_ready') is True
            new_core = manifest['quality'].get('core_24h_ready') is True
            if old_core:
                with tempfile.TemporaryDirectory(prefix='weather-compare-') as tmp:
                    prior = Path(tmp) / 'latest'
                    prior.mkdir()
                    fields = {'manifest.json'}
                    fields.update(f'{key}.json' for key in (*CITIES, 'official', 'regional', 'calculated'))
                    try:
                        fields.update(Path(entry['path']).name for _, entry, _
                                      in report_product_entries(published.get('products', {})))
                        for filename in fields:
                            data = git('cat-file', 'blob', f'{parent}:latest/{filename}',
                                       cwd=repository, text=False).stdout
                            (prior / filename).write_bytes(data)
                        verify_local_snapshot(prior, published, published_date)
                    except (OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError):
                        old_core = False
            if old_core and not new_core:
                print(f'Keeping verified core data for {candidate_date}; hosted retry is partial.')
                return
        if candidate_date == published_date and not manifest.get('workflow_run_id'):
            # The local path can run long after it collected the input files.
            # Compare collections, not invocation or chart preparation times.
            try:
                candidate_time = collection_time(manifest)
                published_time = collection_time(published)
            except ValueError as exc:
                parser.exit(1, f'Local snapshot not promoted; preserve only as dated recovery: {exc}\n')
            if candidate_time < published_time:
                print(f'Skipping publication for {candidate_date}: same-date snapshot was collected later '
                      f'({published_time.isoformat()} vs {candidate_time.isoformat()}).')
                return
    with tempfile.TemporaryDirectory(prefix='weather-publish-') as temp:
        target = Path(temp) / 'tree'
        git('worktree', 'add', '--detach', str(target), parent or 'HEAD', cwd=repository)
        try:
            if parent is None:
                git('switch', '--orphan', 'weather-data-publish', cwd=target)
            # Replace the snapshot so failed products cannot leave an old chart.
            shutil.rmtree(target / 'latest', ignore_errors=True)
            stage_snapshot(source, target / 'latest', manifest)
            git('config', 'user.name', 'github-actions[bot]', cwd=target)
            git('config', 'user.email', '41898282+github-actions[bot]@users.noreply.github.com', cwd=target)
            git('add', 'latest', cwd=target)
            git('commit', '-m', f'Collect {manifest["target_date_jst"]} forecast data [skip ci]', cwd=target)
            # Normal fast-forward push. Never rewrite published data history.
            git('push', 'origin', 'HEAD:refs/heads/data', cwd=target)
        finally:
            git('worktree', 'remove', '--force', str(target), cwd=repository, check=False)
    print(json.dumps({'published_date_jst': manifest['target_date_jst'], 'quality': manifest['quality']}))


if __name__ == '__main__':
    main()
