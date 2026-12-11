from pathlib import Path
from tempfile import TemporaryDirectory
from check_kaani_import import read
with TemporaryDirectory() as d:
 p=Path(d)/'sample.bufr'
 p.write_bytes(b''); assert read(p)[0]=='empty'
 for wrong in (b'<!doctype html><title>Not found</title>',Path('oper.bufr').read_bytes()[:-1],Path('oper.bufr').read_bytes()+b'extra'):
  p.write_bytes(wrong)
  try: read(p)
  except ValueError: pass
  else:raise AssertionError('Accepted malformed BUFR')
 print('Empty fixture and 3 malformed fixtures distinguished; no live negative inference.')
