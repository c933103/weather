"""Repair only chart products from checksum-bound normalized weather records."""
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
import re, subprocess, sys
import xml.etree.ElementTree as ET
from PIL import Image

BASE='5037347f712f7cdb4baf9490f2f3275c5765afbc'
COLLECTOR='dffdd5a7f1123bc2d55559ae575c18a0af3a5049'
DATE='2026-12-09'
P=Path('offline-restore/latest')
P.mkdir(exist_ok=True,parents=True)
sys.path.insert(0,'scripts')
from chart_data import build_chart_data
from collect import CITIES
from read_bundle import validate_manifest_identity,verify_bytes
from render_chart import render
from validate import check_products
def git(*args):
 return subprocess.check_output(['git',*args])
def get(name):
 return git('show',f'{BASE}:latest/{name}')
def ident(name):
 f=P/name
 return {'path':'latest/'+name,'bytes':f.stat().st_size,'sha256':hashlib.sha256(f.read_bytes()).hexdigest()}
def write(name,o):
 (P/name).write_text(json.dumps(o,ensure_ascii=False,allow_nan=False,indent=2)+'\n',encoding='utf8')

assert git('rev-parse','HEAD').decode().strip()==COLLECTOR
m=json.loads(get('manifest.json')); validate_manifest_identity(m, DATE)
assert m['collector_commit']==COLLECTOR and m['workflow_run_id'] is None
assert m['products']['chart_ready'] is False and m['products']['chart_aifs_ready'] is False
v=json.loads(get('validation.json')); verify_bytes(get('validation.json'),m['products']['validation'])
prod=m['products']
root={'cities':{}}
pin={}
for k,(name,*_) in CITIES.items():
 f=f'{k}.json'; b=get(f); verify_bytes(b,m['files'][k]); row=json.loads(b)
 assert row['key']==k
 pin[k]=m['files'][k]['sha256']
 root['cities'][name]=row
for i in range(1,5):
 name=f'table{i}.md'; b=get(name); verify_bytes(b,prod[f'table{i}']); (P/name).write_bytes(b)
for flavour,key,n in [('ifs','chart','chart.png'),('aifs','chart_aifs','chart_aifs.png')]:
 out=P/n
 d,_=build_chart_data(root,DATE,flavour=flavour)
 c=render(root,DATE,out,flavour=flavour)
 assert c['emoji_composited']==d['emoji_expected'] and c['emoji_composited']>0
 svg=out.with_suffix('.svg')
 tree=ET.parse(svg)
 labels=[''.join(x.itertext()) for x in tree.getroot().iter() if x.tag.split('}')[-1]=='text']
 ticks=[x for x in labels if re.fullmatch(r'\d{2}/\d{2}\(.+\)',x)]
 assert ticks==d['dates'] and ticks[0].startswith('12/09')
 with Image.open(out) as image:
  assert image.width>1000 and image.height>500
  image.verify()
 assert out.read_bytes()!=get(n) and svg.read_bytes()!=get(svg.name),'new figures cannot equal stale ones'
 prod[key+'_ready']=True; prod.pop(key+'_error',None); prod[key+'_coverage']=c
 prod[key]=ident(out.name); prod[key+'_svg']=ident(svg.name)
 print(flavour,'tick',ticks[0],ticks[-1],'emoji',c['emoji_composited'],'hash',prod[key]['sha256'])
pchecks=check_products(prod,P)
assert all(pchecks[k]['status']=='ok' for k in ('chart','chart_aifs','chart_svg','chart_aifs_svg'))
for k in ('chart','chart_aifs','chart_svg','chart_aifs_svg'):
 v['products'][k]=pchecks[k]
v['coverage']['products_invalid']=sorted(k for k,r in v['products'].items() if r['status']=='invalid')
prod['chart_recovery']={'execution':'local offline render from checksum-verified published city records',
                       'source_data_commit':BASE,'source_city_sha256':pin,
                       'collector_commit':COLLECTOR,'rendered_at_utc':datetime.now(timezone.utc).isoformat()}
write('validation.json',v); prod['validation']=ident('validation.json')
write('manifest.json',m)
for k in ('chart','chart_svg','chart_aifs','chart_aifs_svg','validation'):
 verify_bytes((P/Path(prod[k]['path']).name).read_bytes(),prod[k])
