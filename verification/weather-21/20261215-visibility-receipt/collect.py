# Test fixture shim: only the imports used by the exact reader; no provider client.
import datetime as dt
UTC = dt.timezone.utc
MANIFEST_SCHEMA = 'east_asia_weather_raw_v3'
CITIES = {
    'hong_kong': ('Hong Kong', 22.29, 114.17, 'Asia/Hong_Kong'),
    'taipei': ('Taipei', 25.033, 121.565, 'Asia/Taipei'),
    'tokyo_minato': ('Tokyo Minato Ward', 35.658, 139.745, 'Asia/Tokyo'),
    'takamatsu': ('Takamatsu', 34.343, 134.046, 'Asia/Tokyo'),
}
def iso_now():
    return dt.datetime.now(UTC).isoformat()
def parse_time(value):
    if isinstance(value, (int, float)):
        return dt.datetime.fromtimestamp(value, UTC)
    result = dt.datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    return (result.replace(tzinfo=UTC) if result.tzinfo is None else result).astimezone(UTC)
