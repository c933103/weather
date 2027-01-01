"""Read-only independent replay. No Git writes, network, or forecast generation.

Run against an existing Git checkout of c933103/weather. Fetch the authorized
data-kikikuru history before invoking. --commit is the actual separately
observed data revision, not copied from the reader. Use the original table
attachment and the issued client-visible message body, NOT a correction.
"""
import argparse, datetime as dt, hashlib, json, re, subprocess
from pathlib import Path
from annotate_kikikuru import add_points
from jma_kikikuru import JST, CITY_KEYS, MAP, FILE, fresh_snapshot, parse_time
from read_kikikuru import point_record, report_text
def require(test, reason):
    if not test:
        raise ValueError(reason)

def git(*args):
    return subprocess.check_output(['git',*args],timeout=15)

def verify(day, commit, receipt_bytes, input_table, output_table, proof, message):
    require(bool(re.fullmatch('[0-9a-f]{40}',commit)), 'expected the full data revision')
    require(subprocess.run(['git','merge-base','--is-ancestor',commit,'refs/remotes/origin/data-kikikuru'],timeout=15).returncode==0,
            'revision not verified on fetched publication branch')
    raw=git('show',commit+':'+FILE)
    file_id=git('rev-parse',commit+':'+FILE).decode().strip()
    source=json.loads(raw)
    require(source.get('source')==MAP,'wrong publisher')
    receipt=json.loads(receipt_bytes)
    started=parse_time(receipt['reader_started_at_utc'])
    ended=parse_time(receipt['reader_completed_at_utc'])
    a=fresh_snapshot(source,day,started)
    b=fresh_snapshot(source,day,ended)
    output, recorded = add_points(input_table,receipt_bytes,day)
    require(output==output_table and recorded==proof,'consumer proof or output bytes differ')
    match=[line.strip() for line in message.splitlines() if re.match(r'^\s*\|\s*特記\s*\|',line) and 'キキクル' in line]
    require(len(match)==1,'no unique delivered JMA row')
    cells=match[0].split('|')
    require(len(cells)==7 and not cells[-1],'malformed delivered row')
    require(message.count(match[0])==1,'ambiguous row')
    block=message.split(match[0],1)[0].splitlines()
    while block and not block[-1].strip(): block.pop()
    prior=[]
    while block and block[-1].strip().startswith('|'): prior.append(block.pop().strip())
    require(prior and prior[-1]=='| | 香港 | 台北 | 東京港区 | 高松 |','wrong delivered header')
    details={}
    for col,k in enumerate(CITY_KEYS,4):
        require(k in b['cities'] and b['cities'][k]['status'] in ('shaded','unshaded'),'missing source point')
        p=point_record(a,k,route='github_sidecar',commit=commit)
        p['report_ja']=report_text(k,p)
        require(receipt['cities'][k]==p,'reader did not consume this published point: '+k)
        label=proof['included_labels'][k]
        require(cells[col].count(label)==1 and match[0].count(label)==1,'missing, repeated or swapped delivered point: '+k)
        details[k]=dict(status=p['status'],tile_sha256=p.get('tile_receipt',{}).get('sha256'))
    cutoff=dt.datetime.combine(dt.date.fromisoformat(day),dt.time(6),JST)
    acq=parse_time(source['collected_at_utc'])
    end=parse_time(source['collection_completed_at_utc']) if source.get('collection_completed_at_utc') else None
    git_time=dt.datetime.fromisoformat(git('log','-1','--format=%cI',commit).decode().strip())
    return dict(data_commit=commit, blob=file_id, data_sha256=hashlib.sha256(raw).hexdigest(),
                collection_in_window=(None if end is None else cutoff-dt.timedelta(minutes=15)<=acq<=end<cutoff),
                git_time=git_time.isoformat(), git_time_before_cutoff=git_time<cutoff,
                index_sha256=source.get('index_receipt',{}).get('sha256'), points=details,
                analysis=source['analysis_at_utc'],reader_phase=proof['edition_phase'],
                message_row_matched=True,
                required_independent_checks=['scheduled vs recovery, actual publication time from job evidence',
                    'original delivered message ID and timestamp; not a correction',
                    'no claim of Android paint'])
if __name__=='__main__':
    p=argparse.ArgumentParser()
    for name in ('day','commit','receipt','original','output','proof','message'):
        p.add_argument('--'+name,required=True)
    a=p.parse_args()
    print(json.dumps(verify(a.day,a.commit,Path(a.receipt).read_bytes(),Path(a.original).read_bytes(),
                           Path(a.output).read_bytes(),json.loads(Path(a.proof).read_bytes()),Path(a.message).read_text()),indent=2))
