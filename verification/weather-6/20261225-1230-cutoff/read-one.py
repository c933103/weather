import datetime as dt, json, sys
from ifs_cyclone import _read_product
print(json.dumps(_read_product(sys.argv[1],dt.datetime.fromisoformat(sys.argv[2]),'enfo')))
