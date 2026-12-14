"""Prepare a guard-only integration candidate from the pinned 22:30 design probe."""
from pathlib import Path
import sys
d=Path(sys.argv[1])
policy=(d/'report-policy-probe.py').read_text()
checks=policy[policy.index('GROUPS ='):policy.index('\ndef transition(')]
checks=checks.replace('def inspect(manifest, blobs):','def check_report_core(manifest, blobs):')
checks=checks.replace('    """Prototype completeness only. Production provenance and race checks remain external."""',
    '    """Check numerical, calculation, and base presentation completeness after identity checks."""')
# Keep the named metadata and functions the prototype uses. Test mutation helpers
# remain out of the candidate module.
checks=checks[:checks.index('def record(')] + checks[checks.index('def check_report_core('):]
(d/'candidate'/'report_core.py').write_text(
    '"""Guard-only candidate for weather #21."""\nfrom datetime import timedelta\nimport json\n'
    'from collect import AIR_FIELDS, CITIES, CORE_FIELDS, GFS_FIELDS, audit_hourly, audit_long, parse_time\n'
    'from read_bundle import validate_calculated, verify_bytes\n\n'+checks)
p=d/'candidate'/'backup_guard.py';s=p.read_text()
a='from publish_data import data_manifest, fetch_data_head, git'
assert s.count(a)==1
s=s.replace(a,a+'\nfrom report_core import check_report_core')
a="    for key in (*CITIES, 'official', 'regional', 'calculated'):"
assert s.count(a)==1
s=s.replace(a,"    core_blobs = {}\n"+a)
a='        verify_bytes(blob, entry)'
assert s.count(a)==1
s=s.replace(a,a+"\n        if key in CITIES or key == 'calculated':\n            core_blobs[f'{key}.json'] = blob")
a="""    for key, entry, _ in report_product_entries(manifest.get('products', {})):
        verify_report_product(key, entry, lambda path: git(
            'cat-file', 'blob', f'{commit}:{path}', text=False).stdout)"""
assert s.count(a)==1
p.write_text(s.replace(a,"""    def read_product(path):
        body = git('cat-file', 'blob', f'{commit}:{path}', text=False).stdout
        if path in {'latest/chart.png', *(f'latest/table{i}.md' for i in range(1, 5))}:
            core_blobs[Path(path).name] = body
        return body
    for key, entry, _ in report_product_entries(manifest.get('products', {})):
        verify_report_product(key, entry, read_product)
    failed = check_report_core(manifest, core_blobs)
    if failed:
        raise ValueError('INCOMPLETE_REPORT_CORE: ' + ', '.join(failed))"""))
