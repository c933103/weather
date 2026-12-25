import sys,pathlib,datetime as dt,hashlib,json,time,subprocess,os
sys.path.insert(0,str(pathlib.Path('tests').resolve()))
import test_ifs_cyclone as t
import ifs_cyclone as m
base=t.CYCLE
receipts=[]
with t.worker_route_fixture(base,False):
 for stream in m.STREAMS:
    url=f'{m.ORIGINS[0]}/{m.product_path(base,stream)}'
    raw=t.capture(base,stream)
    direct=m.decode_tracks(raw,base,stream)
    regional=[s for s in direct if m._in_region(s)]
    started=time.monotonic()
    result,payload=m._bounded_product_read(url,base,stream,12,source='ecmwf_open_data')
    elapsed=time.monotonic()-started
    expected={'message_count':len(direct),'sha256':hashlib.sha256(raw).hexdigest(),'tracks':regional}
    assert payload==expected, result
    assert 'source' not in result
    wire=subprocess.check_output([sys.executable,str(pathlib.Path(m.__file__).resolve()),'--read-product',url,base.isoformat(),stream],timeout=12)
    assert json.loads(wire)[1]==expected
    receipt={'stream':stream,'capture_bytes':len(raw),'messages':len(direct),'regional':len(regional),'worker_json_bytes':len(wire),'cap':m.MAX_WORKER_OUTPUT_BYTES,'elapsed_seconds':elapsed,'sha256':payload['sha256']}
    print(receipt,flush=True);receipts.append(receipt)
pathlib.Path('large-fixture-result.json').write_text(json.dumps(receipts,indent=2)+'\n')
