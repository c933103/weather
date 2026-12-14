from pathlib import Path
p=Path(__file__).resolve().parent
src=(p/'baseline.py').read_text()
src=src.replace('from collect import CITIES, MANIFEST_SCHEMA', 'from collect import CITIES, MANIFEST_SCHEMA\nfrom report_core import PRODUCTS, check_report_core')
beg=src.index('def main():')
src=src[:beg]+'''def report_core_failures(manifest, day, read):
    """Read only the core products, with the same criteria as backup_guard."""
    try:
        validate_manifest_identity(manifest, day.isoformat())
        bundle_envelope(manifest)
    except (KeyError, ValueError, TypeError):
        return ['unqualified_core_metadata']
    names = [key + '.json' for key in (*CITIES, 'calculated')]
    names += [key + ('.png' if key == 'chart' else '.md') for key in PRODUCTS]
    blobs = {}
    for name in names:
        try:
            blobs[name] = read(name)
        except (OSError, subprocess.CalledProcessError):
            pass  # The corresponding completeness check marks this as missing.
    # Legacy partial manifests may have no prepared-products object at all.
    # This is missing readiness, not a publisher exception.
    try:
        return check_report_core(manifest, blobs)
    except (KeyError, ValueError, TypeError, AttributeError, OverflowError):
        return ['unqualified_core_metadata']


'''+src[beg:]
a=src.index('        if candidate_date == published_date and not')
b=src.index('    with tempfile.',a)
src=src[:a]+'''        if candidate_date == published_date:
            prior_bad = report_core_failures(published, published_date, lambda name: git(
                'cat-file', 'blob', f'{parent}:latest/{name}', cwd=repository, text=False).stdout)
            candidate_bad = report_core_failures(manifest, candidate_date, lambda name:
                                                 (source / name).read_bytes())
            if not prior_bad and candidate_bad:
                print(json.dumps({'decision': 'preserve_complete_latest',
                                  'target_date_jst': str(candidate_date),
                                  'retained_data_head': parent,
                                  'candidate_core_failures': candidate_bad}))
                return
            # A qualified repair can replace a newer partial. Between two
            # hosted partials there is no safe statement of relative coverage,
            # so preserve existing hosted behavior. Keep the local timestamp
            # guard and suppress older copies of an already complete edition.
            local_candidate = not manifest.get('workflow_run_id')
            if local_candidate or (not prior_bad and not candidate_bad):
                try:
                    candidate_time = collection_time(manifest)
                    published_time = collection_time(published)
                except ValueError as exc:
                    parser.exit(1, f'Invalid publication timing; keep output separate: {exc}\\n')
                if not (prior_bad and not candidate_bad) and candidate_time < published_time:
                    print(f'Skipping publication for {candidate_date}: same-date snapshot was collected later '
                          f'({published_time.isoformat()} vs {candidate_time.isoformat()}).')
                    return
'''+src[b:]
(p/'candidate.py').write_text(src)
