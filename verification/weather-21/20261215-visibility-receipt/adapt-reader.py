from pathlib import Path
import hashlib
p=Path("read_bundle.py")
raw=p.read_bytes()
assert hashlib.sha1(b'blob '+str(len(raw)).encode()+b'\0'+raw).hexdigest()=="b79994c98de6c5d62487254cc60218e51c568731"
source=raw.decode()
start=source.index("def read_canonical(")
end=source.index("\n\ndef main():", start)
a=source[start:end]
assert a.count("get_bytes(")==3
a=a.replace("max_age_hours):\n", "max_age_hours, *, read=None):\n    read = get_bytes if read is None else read\n", 1).replace("get_bytes(","read(")
Path("read_bundle_candidate.py").write_text(source[:start]+a+source[end:])
