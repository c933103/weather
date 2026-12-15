#!/usr/bin/env python3
"""Publish bounded normalized files to the data branch; full raw is an artifact."""
import argparse
from datetime import date, datetime, time, timedelta
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

from collect import CITIES, JST, MANIFEST_SCHEMA, numeric
from read_bundle import (CHART_PRODUCTS, DEFAULT_MAX_AGE_HOURS, bundle_envelope, chart_product_enabled,
                         report_product_entries, validate_calculated,
                         validate_manifest_identity, verify_bytes, verify_report_product)


MAX_PUSH_ATTEMPTS = 3
PUSH_ANCESTRY_DEPTH = 8


def git(*args, cwd=None, check=True, text=True, env=None):
    return subprocess.run(['git', *args], cwd=cwd, check=check, env=env,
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


def complete_prepared_core(calculated, manifest, report_date):
    """An input quality flag is not a complete, prepared numerical edition."""
    if manifest['quality'].get('core_24h_ready') is not True:
        return False
    # Aggregate calculation readiness also includes separately sourced air
    # and ensemble fields. Test the retained IFS values themselves: optional
    # omissions must not unprotect them, and flags alone prove no payload.
    cities = calculated.get('cities') or {}
    ranges = ('temperature_2m', 'apparent_temperature', 'relative_humidity_2m',
              'pressure_msl', 'pressure_change_24h', 'wind_speed_10m', 'wind_gusts_10m',
              'precipitation_probability', 'visibility', 'surface_temperature', 'snow_depth')
    totals = ('precipitation', 'rain', 'snowfall')
    for name, *_ in CITIES.values():
        city = cities.get(name)
        if not isinstance(city, dict) or city.get('error'):
            return False
        for key in (*ranges, *totals):
            record = city.get(key)
            if not isinstance(record, dict) or record.get('ready') is not True:
                return False
            fields = ('minimum', 'maximum') if key in ranges else ('total',)
            if not all(numeric(record.get(field)) for field in fields):
                return False
    prepared = datetime.fromisoformat(manifest['products']['prepared_at_utc'])
    cutoff = datetime.combine(report_date, time(6), JST)
    collected = collection_time(manifest)
    if prepared.utcoffset() is None:
        return False
    return (datetime.fromisoformat(manifest['window_start_utc']) == cutoff
            and datetime.fromisoformat(manifest['window_end_utc']) == cutoff + timedelta(days=1)
            and cutoff - timedelta(hours=DEFAULT_MAX_AGE_HOURS) <= collected <= prepared)


def verified_prepared_core(latest, manifest, report_date):
    verify_local_snapshot(latest, manifest, report_date)
    calculated = json.loads((latest / 'calculated.json').read_bytes())
    return complete_prepared_core(calculated, manifest, report_date)


def has_protectable_core(commit, manifest, report_date, repository):
    # No prior completeness claim means no old bundle can be protected by
    # this rule; existing partial/bootstrap behavior remains unchanged.
    if manifest['quality'].get('core_24h_ready') is not True:
        return False
    try:
        names = {entry['path'].removeprefix('latest/')
                 for _, entry, _ in report_product_entries(manifest.get('products', {}))}
        names.update(f'{key}.json' for key in (*CITIES, 'official', 'regional', 'calculated'))
        with tempfile.TemporaryDirectory(prefix='weather-verify-prior-') as temp:
            latest = Path(temp)
            for name in sorted(names):
                if Path(name).name != name:
                    raise ValueError('INVALID_PRIOR_PRODUCT_NAME')
                path = f'latest/{name}'
                listing = git('ls-tree', '-l', '-z', commit, '--', path,
                              cwd=repository, text=False).stdout
                if not listing:
                    raise ValueError('MISSING_ADVERTISED_PRIOR_OBJECT')
                try:
                    info, actual = listing.rstrip(b'\x00').split(b'\t', 1)
                    _, kind, oid, size = info.split()
                except ValueError as exc:
                    raise OSError(f'Unexpected Git metadata for {path}') from exc
                if actual != path.encode():
                    raise OSError(f'Git returned an unexpected path while reading {path}')
                if kind != b'blob':
                    raise ValueError('INVALID_PRIOR_OBJECT')
                # ls-tree can return BAD with a zero exit status when the
                # object is temporarily unavailable. That is not bad bundle data.
                if not size.isdigit():
                    raise OSError(f'Git could not determine the prior blob size for {path}')
                byte_count = int(size)
                if byte_count > 100 * 1024 * 1024:
                    raise ValueError('INVALID_PRIOR_OBJECT')
                blob = git('cat-file', 'blob', oid.decode('ascii'), cwd=repository, text=False).stdout
                if len(blob) != byte_count:
                    raise OSError(f'Git read a different byte count for {path}')
                (latest / name).write_bytes(blob)
            return verified_prepared_core(latest, manifest, report_date)
    except (ValueError, KeyError, TypeError, OverflowError):
        # Bad contents, incompatible older manifest, or not ready.
        return False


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


def _publication_allowed(source, manifest, candidate_date, repository, parent, parser):
    if parent is not None:
        published, published_date = data_manifest(parent, repository)
        if candidate_date < published_date:
            print(f'Skipping publication for {candidate_date}: latest is already dated {published_date}.')
            return False
        if candidate_date == published_date:
            try:
                protect = has_protectable_core(parent, published, published_date, repository)
            except (OSError, subprocess.CalledProcessError) as exc:
                parser.exit(1, f'Cannot verify prior data at {parent}; latest unchanged: {exc}\n')
            if protect:
                try:
                    replacement = verified_prepared_core(source, manifest, candidate_date)
                except (OSError, ValueError, KeyError, TypeError, OverflowError):
                    replacement = False
                if not replacement:
                    print(f'Retained complete prepared core for {candidate_date} at {parent}; '
                          'the same-edition candidate is incomplete or unverified.')
                    return False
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
                return False
    return True


def _push_candidate(source, manifest, repository, parent):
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
            staged = git('diff', '--cached', '--quiet', cwd=target, check=False)
            if staged.returncode == 0:
                return parent, None
            if staged.returncode != 1:
                staged.check_returncode()
            git('commit', '-m', f'Collect {manifest["target_date_jst"]} forecast data [skip ci]', cwd=target)
            # Normal fast-forward push. Never rewrite published data history.
            attempted = git('rev-parse', 'HEAD', cwd=target).stdout.strip()
            return attempted, git('push', '--porcelain', 'origin',
                                  'HEAD:refs/heads/data', cwd=target, check=False,
                                  env={**os.environ, 'LC_ALL': 'C'})
        finally:
            git('worktree', 'remove', '--force', str(target), cwd=repository, check=False)


def _nonfastforward(result):
    return any(line.startswith('!\tHEAD:refs/heads/data\t')
               and line.endswith(('(fetch first)', '(non-fast-forward)'))
               for line in result.stdout.splitlines())


def _fast_forward_observed(repository, parent, observed):
    if parent is None:
        return False
    # fetch_data_head uses a depth-one fetch. Establish a bounded ancestry
    # proof instead of assuming that any different ref is a forward update.
    git('fetch', '--no-tags', f'--depth={PUSH_ANCESTRY_DEPTH}', 'origin', observed, cwd=repository)
    return git('merge-base', '--is-ancestor', parent, observed, cwd=repository, check=False).returncode == 0


def _forecast_tree(repository, head):
    return git('rev-parse', head + ':latest', cwd=repository).stdout.strip()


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
    previous_forecast = None
    for attempt in range(MAX_PUSH_ATTEMPTS):
        if not _publication_allowed(source, manifest, candidate_date, repository, parent, parser):
            return
        if previous_forecast is not None and _forecast_tree(repository, parent) != previous_forecast:
            # A competing forecast needs a separate replacement decision.
            parser.exit(1, 'Another publisher changed the canonical forecast; no retry.\n')
        attempted, result = _push_candidate(source, manifest, repository, parent)
        if result is not None and result.returncode == 0:
            break
        try:
            observed = fetch_data_head(repository)
        except subprocess.CalledProcessError:
            parser.exit(1, 'Forecast publication receipt could not be checked; no retry.\n')
        if observed is not None and observed == attempted:
            if result is None:
                print('Identical forecast already published; no push needed.')
                return
            print('Forecast commit independently observed after missing push acknowledgement.')
            break
        if (result is None or attempt + 1 == MAX_PUSH_ATTEMPTS
                or not _nonfastforward(result) or observed is None or observed == parent):
            parser.exit(1, 'Weather publication push failed or the existing receipt changed; no safe retry.\n')
        try:
            if not _fast_forward_observed(repository, parent, observed):
                parser.exit(1, 'Forecast branch advance was not verified; no retry.\n')
            previous_forecast = _forecast_tree(repository, parent)
        except subprocess.CalledProcessError:
            parser.exit(1, 'Forecast branch lineage could not be checked; no retry.\n')
        print('Remote forecast branch advanced during publication; checking the new snapshot.')
        parent = observed
    print(json.dumps({'published_date_jst': manifest['target_date_jst'], 'quality': manifest['quality']}))


if __name__ == '__main__':
    main()
