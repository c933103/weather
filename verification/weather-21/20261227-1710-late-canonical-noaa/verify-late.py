import zipfile,json,hashlib,sys,pathlib
p=pathlib.Path('artifact.zip');z=zipfile.ZipFile(p)
assert hashlib.sha256(p.read_bytes()).hexdigest()=='9ddd437e74c97a2da436cd1e2da44fe78bbeabdd486a544516d8e0861054789e' and z.testzip() is None
m=json.loads(z.read('latest/manifest.json'));assert m['workflow_run_id']=='52025589787'
fs=[]
def visit(v):
 if isinstance(v,dict):
  if {'path','bytes','sha256'}<=v.keys():fs.append(v)
  else:
   for x in v.values():visit(x)
 elif isinstance(v,list):
  for x in v:visit(x)
visit(m);assert len(fs)==19
for e in fs:
 b=z.read(e['path']);assert len(b)==e['bytes'] and hashlib.sha256(b).hexdigest()==e['sha256']
b=z.read(m['raw_artifact']['filename']);assert len(b)==m['raw_artifact']['bytes'] and hashlib.sha256(b).hexdigest()==m['raw_artifact']['sha256']
late=json.loads(b);early=json.loads(pathlib.Path(sys.argv[1]).read_text())
a=early['sources']['noaa/coastal']['response'];b=late['sources']['noaa/coastal']['response']
def receipts(x):return {d['url']:(d['bytes'],d['sha256']) for d in x['downloads']}
q={k:{f:a['cities'][k][f]==b['cities'][k][f] for f in ('time','combined_water_level','surge_residual')} for k in a['cities']}
for x in [a,b]:
 assert len(x['downloads'])==26 and not x['failures']
 for city in x['cities'].values():
  assert len(city['time'])==len(city['combined_water_level'])==len(city['surge_residual'])==24
  assert all(isinstance(y,(int,float)) for f in ('combined_water_level','surge_residual') for y in city[f])
print(json.dumps({'edition':m['target_date_jst'],'lateRun':m['workflow_run_id'],'actualCollectionUtc':m['collection_utc'],'preparedAtUtc':m['products']['prepared_at_utc'],'archiveBytes':p.stat().st_size,'verifiedDeclaredFiles':len(fs),'rawSha256':m['raw_artifact']['sha256'],'earlyRun':early.get('workflow_run_id'),'earlyCollectionUtc':early['collection_utc'],'cycles':[a['model_initialized_at_utc'],b['model_initialized_at_utc']],'sameSourceReceipts':receipts(a)==receipts(b),'sourceReceiptCounts':[len(receipts(x)) for x in [a,b]],'sourceByteDifferences':[k for k in receipts(a).keys()|receipts(b).keys() if receipts(a).get(k)!=receipts(b).get(k)],'cityArraysExact':q},indent=2))
