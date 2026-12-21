"""Extract compact ECMWF IFS ENS probability evidence from Open Data, independent of chart access."""
import datetime as dt
import hashlib
import json
import time
import urllib.request
from pathlib import Path

from ifs_cyclone import ORIGINS

REGIONS = {'prd':(18,25,108,118),'luzon_strait':(18,23,117,126),
           'taiwan':(21,27,118,126),'tokaido':(30,37,134,145)}
PARAMS = ('10fgg15','10fgg25','tpg20','tpg50','tpg100')


def read(url, start=None, length=None):
    headers = {}
    if start is not None:
        if start<0 or not 0<length<=8_000_000:
            raise ValueError('bad byte range')
        headers['Range']=f'bytes={start}-{start+length-1}'
    with urllib.request.urlopen(urllib.request.Request(url,headers=headers),timeout=8) as res:
        if headers and (res.status!=206 or not res.headers.get('Content-Range','').startswith(
                f'bytes {start}-{start+length-1}/')):
            raise ValueError('byte range not served')
        body=res.read((length or 8_000_000)+1)
        if len(body)!=(length or len(body)) or len(body)>8_000_000:
            raise ValueError('size')
        return body


def select(rows,cycle):
    for r in rows:
        if r.get('param') not in PARAMS or r.get('type')!='ep':
            continue
        if (r.get('date'),r.get('time'),r.get('stream'),r.get('class'))!=(cycle.strftime('%Y%m%d'),cycle.strftime('%H%M'),'enfo','od'):
            raise ValueError('index cycle mismatch')
        end=int(str(r['step']).split('-')[-1])
        if 0<end<=240 and end%12==0:
            yield end,r


def decode(data,cycle,end,row):
    import eccodes as ec
    import numpy as np
    if data[:4]!=b'GRIB' or data[-4:]!=b'7777' or int.from_bytes(data[8:16],'big')!=len(data):
        raise ValueError('GRIB framing')
    h=ec.codes_new_from_message(data)
    try:
        get=lambda key: ec.codes_get(h,key)
        valid=cycle+dt.timedelta(hours=end)
        if (get('dataDate'),get('dataTime'),get('validityDate'),get('validityTime'),
            get('shortName'),get('endStep'))!=(int(cycle.strftime('%Y%m%d')),cycle.hour*100,
            int(valid.strftime('%Y%m%d')),valid.hour*100,row['param'],end):
            raise ValueError('decoded identity mismatch')
        units=get('units')
        if units not in ('%','per cent','percent','(0 - 1)','Proportion','1'):
            raise ValueError('probability unit '+str(units))
        lat,lon,v=[ec.codes_get_array(h,k) for k in ('latitudes','longitudes','values')]
        ok=np.isfinite(v)&(v!=get('missingValue'))&(v>=0)&(v<=100)
        out={}
        for key,(s,n,w,e) in REGIONS.items():
            ix=np.flatnonzero(ok&(lat>=s)&(lat<=n)&(lon>=w)&(lon<=e))
            if ix.size:
                j=ix[np.argmax(v[ix])]
                out[key]=dict(grid_max=float(v[j]),lat=float(lat[j]),lon=float(lon[j]),points=int(ix.size))
        return dict(param=row['param'],name=get('name'),units=units,start_h=get('startStep'),end_h=end,
                    valid_utc=valid.isoformat(),sha256=hashlib.sha256(data).hexdigest(),regions=out)
    finally:
        ec.codes_release(h)


def collect(cycles, folder, seconds=180):
    folder.mkdir(exist_ok=True,parents=True)
    out={'note':'IFS ENS grid maxima over broad boxes, NOT event probability for a region or a port. Read units and interval per field.', 'runs':[]}
    deadline=time.monotonic()+seconds
    queue=[]
    for cycle in cycles:
        run=dict(init=cycle.isoformat(),fields=[],errors=[])
        out['runs'].append(run)
        for origin in ORIGINS:
            url=f'{origin}/{cycle:%Y%m%d/%Hz}/ifs/0p25/enfo/{cycle:%Y%m%d%H%M%S}-240h-enfo-ep'
            try:
                entries=list(select([json.loads(x) for x in read(url+'.index').splitlines() if x.strip()],cycle))
                if not entries:
                    raise ValueError('no matching fields')
                run['url']=url+'.grib2'
                for end,r in entries:
                    queue.append((end,PARAMS.index(r['param']),cycle,run,r))
                break
            except Exception as exc:
                run['errors'].append([url,str(exc)[:120]])
    for end,_,cycle,run,row in sorted(queue,key=lambda a:(a[0] not in (24,48,72,120,144,168,192,216,240),a[0],a[1],-a[2].timestamp())):
        if time.monotonic()>=deadline:
            out['budget_elapsed']=True
            break
        if len(run['errors'])>=6:
            continue
        try:
            data=read(run['url'],row['_offset'],row['_length'])
            run['fields'].append(decode(data,cycle,end,row))
        except Exception as exc:
            run['errors'].append([row['param'],end,str(exc)[:160]])
            if getattr(exc,'code',0)==429:
                break
    (folder/'ifs-probabilities.json').write_text(json.dumps(out,indent=2))
    return out
