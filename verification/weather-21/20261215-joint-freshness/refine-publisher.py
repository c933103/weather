from pathlib import Path
d=Path(__file__).resolve().parent
s=(d/'publisher-previous.py').read_text()
s=s.replace('from datetime import date, datetime','from datetime import date, datetime, time, timedelta')
s=s.replace('from collect import CITIES, MANIFEST_SCHEMA','from collect import CITIES, JST, MANIFEST_SCHEMA')
s=s.replace('from read_bundle import (CHART_PRODUCTS, bundle_envelope, chart_product_enabled,','from read_bundle import (CHART_PRODUCTS, DEFAULT_MAX_AGE_HOURS, bundle_envelope, chart_product_enabled,')
a="    names = [key + '.json' for key in (*CITIES, 'calculated')]"
b="""    start = datetime.combine(day, time(6), JST)
    try:
        if datetime.fromisoformat(manifest['window_start_utc']) != start:
            return ['wrong_edition_window']
        if collection_time(manifest) < start - timedelta(hours=DEFAULT_MAX_AGE_HOURS):
            return ['collection_too_early_for_report']
    except (KeyError, ValueError, TypeError, OverflowError):
        return ['unqualified_core_timing']
"""+a
assert s.count(a)==1
s=s.replace(a,b)
(d/'publisher-refined.py').write_text(s)
