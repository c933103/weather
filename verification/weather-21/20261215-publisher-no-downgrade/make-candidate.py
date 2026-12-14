from pathlib import Path
p=Path(__file__).resolve().parent
src=(p/'baseline.py').read_text()
src=src.replace('from collect import CITIES, MANIFEST_SCHEMA', 'from collect import CITIES, MANIFEST_SCHEMA\nfrom report_core import PRODUCTS, check_report_core')
beg=src.index('def main():')
src=src[:beg]+'''def report_core_failures(manifest, day, read):
    """Read only the core products, with the same criteria as backup_guard."""
    validate_manifest_identity(manifest, day.isoformat())
    bundle_envelope(manifest)
    names = [key + '.json' for key in (*CITIES, 'calculated')]
    names += [key + ('.png' if key == 'chart' else '.md') for key in PRODUCTS]
    blobs = {}
    for name in names:
        try:
            blobs[name] = read(name)
        except (OSError, subprocess.CalledProcessError):
            pass  # The corresponding completeness check marks this as missing.
    return check_report_core(manifest, blobs)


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
            # A qualified core recovery may repair a newer partial. Otherwise
            # retain the newer same-edition collection (local or hosted).
            if not (prior_bad and not candidate_bad):
                candidate_time = collection_time(manifest)
                published_time = collection_time(published)
                if candidate_time <= published_time:
                    print(json.dumps({'decision': 'preserve_newer_or_equal_latest',
                                      'target_date_jst': str(candidate_date),
                                      'retained_data_head': parent}))
                    return
'''+src[b:]
(p/'candidate.py').write_text(src)
