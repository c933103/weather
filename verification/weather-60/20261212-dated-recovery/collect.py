import datetime as dt
CITIES = {k: None for k in ('hong_kong','taipei','tokyo_minato','takamatsu')}
MANIFEST_SCHEMA = 'east_asia_weather_data_v1'
UTC = dt.timezone.utc
parse_time = dt.datetime.fromisoformat
iso_now = lambda: dt.datetime.now(UTC).isoformat()
