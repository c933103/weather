#!/usr/bin/env python3
"""Verify a retained public CWA Tamsui *forecast* for a covered report window.

Never a fresh current-source claim; never automatically promotes canonical
collection readiness. A valid complete next-day forecast can be reported
with the original publication/fetch timestamps when a fresh endpoint fails.
"""
from __future__ import annotations
import datetime as dt, hashlib, json, re, argparse
from pathlib import Path
from html.parser import HTMLParser
from email.utils import parsedate_to_datetime
from zoneinfo import ZoneInfo

UTC=dt.timezone.utc
TPE=ZoneInfo('Asia/Taipei')
JST=ZoneInfo('Asia/Tokyo')
EXPECTED_URL='https://www.cwa.gov.tw/V8/C/M/Fishery/tide_30day_MOD/T500010.html'
EXPECTED_CAPTION='新北市 淡水 未來 30 天潮汐預報'
HEADERS=('date','tide','time','Above_TWVD','Above_Local_MSL','Above_Chart_Datum')
WEEKDAYS='一二三四五六日'

class Invalid(ValueError):pass

def require(test,why):
    if not test:raise Invalid(why)

def normalize(text):return ' '.join(text.split())

class TideTable(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tables=[];self.table=None;self.row=None;self.cell=None;self.caption=None
        self.document_text=[]
    def handle_starttag(self,tag,attrs):
        a=dict(attrs)
        if tag=='table':
            require(self.table is None,'nested table')
            self.table={'caption':'','rows':[]}
        if self.table is None:return
        if tag=='caption':
            require(self.caption is None,'nested caption')
            self.caption=[]
        elif tag=='tr':
            require(self.row is None,'nested row')
            self.row=[]
        elif tag in ('td','th') and self.row is not None:
            require(self.cell is None,'nested cell')
            self.cell={'tag':tag,'attrs':a,'text':[]}
        elif tag=='br' and self.cell is not None:self.cell['text'].append(' ')
    def handle_data(self,text):
        self.document_text.append(text)
        if self.caption is not None:self.caption.append(text)
        if self.cell is not None:self.cell['text'].append(text)
    def handle_endtag(self,tag):
        if self.table is None:return
        if tag=='caption' and self.caption is not None:
            self.table['caption']=normalize(''.join(self.caption))
            self.caption=None
        elif tag in ('td','th') and self.cell is not None:
            self.cell['text']=normalize(''.join(self.cell['text']))
            self.row.append(self.cell);self.cell=None
        elif tag=='tr' and self.row is not None:
            require(self.cell is None,'unterminated cell')
            self.table['rows'].append(self.row);self.row=None
        elif tag=='table':
            require(self.row is None and self.caption is None,'unterminated table structure')
            self.tables.append(self.table);self.table=None

def parse_timestamp(s):
    t=dt.datetime.fromisoformat(s)
    require(t.tzinfo is not None,'naive timestamp')
    return t.astimezone(UTC)

def parse_forecast(raw,receipt):
    require(receipt.get('url')==EXPECTED_URL and receipt.get('method')=='GET' and receipt.get('ok') is True and receipt.get('http_status')==200,'not verified official public source')
    require(receipt.get('response_content_type','').lower().startswith('text/html'),'not HTML')
    require(len(raw)==receipt.get('html_bytes') and hashlib.sha256(raw).hexdigest()==receipt.get('html_sha256'),'source bytes mismatch')
    fetched=parse_timestamp(receipt['fetched_at_utc'])
    modified=parsedate_to_datetime(receipt['last_modified_header']).astimezone(UTC)
    require(modified<=fetched,'post-retrieval modification')
    # The provider's HTTP Last-Modified is evidence of file modification, not a guaranteed issuance timestamp.
    source_day=modified.astimezone(TPE).date()
    require(source_day<=fetched.astimezone(TPE).date()<=source_day+dt.timedelta(days=1),'source day and retrieval date mismatch')
    p=TideTable();p.feed(raw.decode('utf-8'));p.close()
    require(p.table is None,'unfinished table')
    tables=[t for t in p.tables if t['caption']==EXPECTED_CAPTION]
    require(len(tables)==1 and ''.join(p.document_text).count(EXPECTED_CAPTION)==2 and '潮高單位：公分(cm)' in ''.join(p.document_text),'wrong town or unit')
    rows=tables[0]['rows']
    require(rows and tuple(x['attrs'].get('id') for x in rows[0])==HEADERS and all(x['tag']=='th' for x in rows[0]),'datum headings changed')
    require([normalize(x['text']).replace(' ','') for x in rows[0]]==['日期','潮汐','時間','相對臺灣高程系統','相對當地平均海平面','相對海圖'],'datum labels changed')
    date=None;days=[];events=[];left=0;last=None
    for row in rows[1:]:
        if len(row)==6:
            require(left==0,'previous date row incomplete')
            first=row.pop(0);m=re.match(r'^(\d\d)/(\d\d) \(([^)]+)\)',first['text'])
            require(first['attrs'].get('headers')=='date' and m is not None,'invalid date group')
            date=source_day if not days else days[-1]+dt.timedelta(days=1)
            require((date.month,date.day,WEEKDAYS[date.weekday()])==(int(m[1]),int(m[2]),m[3]),'date/weekday continuity mismatch')
            left=int(first['attrs'].get('rowspan','0'));require(2<=left<=5,'invalid row count')
            days.append(date)
        require(len(row)==5 and date is not None and left>0,'orphan/missing event row')
        require(all(x['tag']=='td' for x in row),'invalid event cells')
        require(tuple(x['attrs'].get('headers','').split()[-1] if x['attrs'].get('headers') else None for x in row)==HEADERS[1:],'event datum columns changed')
        kind={'滿潮':'high','乾潮':'low'}.get(row[0]['text']);require(kind is not None,'invalid tide kind')
        ts=row[1]['text'];require(re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d',ts) is not None,'invalid clock')
        when=dt.datetime.combine(date,dt.time.fromisoformat(ts),TPE).astimezone(UTC)
        require(all(re.fullmatch(r'[+-]?\d{1,4}',x['text']) for x in row[2:]),'invalid datum values')
        values=list(map(lambda x:int(x['text']),row[2:]))
        if last:
            require(dt.timedelta(0)<when-last[0]<=dt.timedelta(hours=12) and kind!=last[1],'noncontinuous extrema sequence')
        events.append({'time':when.isoformat(),'kind':kind,'height_twvd':values[0],'height_local_msl':values[1],'height_chart_datum':values[2]})
        last=(when,kind);left-=1
    require(left==0 and len(days) in (30,31),'incomplete source date window')
    return {'source_modified_at_utc':modified.isoformat(),'source_fetched_at_utc':fetched.isoformat(),'source_first_taipei_date':days[0].isoformat(),'source_last_taipei_date':days[-1].isoformat(),'source_days':len(days),'all_events':events}

def select_edition(parsed,day,max_age_hours=36):
    start=dt.datetime.combine(day,dt.time(6),JST).astimezone(UTC)
    end=start+dt.timedelta(days=1)
    fetched=parse_timestamp(parsed['source_fetched_at_utc'])
    modified=parse_timestamp(parsed['source_modified_at_utc'])
    first=dt.date.fromisoformat(parsed['source_first_taipei_date'])
    require(0<max_age_hours<=36,'fallback maximum age cannot exceed 36 hours')
    require(first<=start.astimezone(TPE).date()<=first+dt.timedelta(days=1),'not a current/previous-day forecast page')
    require(dt.timedelta(0)<=start-fetched<=dt.timedelta(hours=max_age_hours),'source retrieval not in fallback age/cutoff')
    require(dt.timedelta(0)<=start-modified<=dt.timedelta(hours=max_age_hours),'original source modification not in fallback age/cutoff')
    events=parsed['all_events']
    before=[x for x in events if parse_timestamp(x['time'])<start]
    inside=[x for x in events if start<=parse_timestamp(x['time'])<end]
    after=[x for x in events if parse_timestamp(x['time'])>=end]
    require(before and after and {x['kind'] for x in inside}=={'high','low'},'unbracketed or empty forecast')
    return {k:v for k,v in parsed.items() if k!='all_events'}|{'target_date_jst':day.isoformat(),'window_start_utc':start.isoformat(),'window_end_utc':end.isoformat(),'source_url':EXPECTED_URL,'source_age_hours_at_cutoff':round((start-modified).total_seconds()/3600,3),'retrieval_age_hours_at_cutoff':round((start-fetched).total_seconds()/3600,3),'route':'retained_official_tamsui_forecast','source_fresh_for_edition':False,'canonical_ready':False,'units':'cm','datums':['TWVD','local mean sea level','chart datum'],'events':inside,'edge_before':before[-1],'edge_after':after[0],'status':'qualified_preissued_forecast','note':'Use only after fresh official district source fails. Original HTTP Last-Modified is not verified issuance time; report as retained forecast, not current source or canonical completion.'}

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('--html',type=Path,required=True);ap.add_argument('--receipt',type=Path,required=True)
    ap.add_argument('--edition',type=dt.date.fromisoformat,required=True)
    a=ap.parse_args()
    print(json.dumps(select_edition(parse_forecast(a.html.read_bytes(),json.loads(a.receipt.read_text())),a.edition),ensure_ascii=False,indent=2))
if __name__=='__main__':main()
