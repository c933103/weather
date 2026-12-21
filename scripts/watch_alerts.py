"""Independently collect JTWC messages, preserving evidence even on partial failure."""
import datetime as dt
import email.utils
import re
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor

UTC = dt.timezone.utc
RSS = 'https://www.metoc.navy.mil/jtwc/rss/jtwc.rss'
RAW = 'https://tgftp.nws.noaa.gov/data/raw/'
SLOTS = tuple(f'WTPN{i}' for i in range(21,26))
HOUR = dt.timedelta(hours=1)


def stamp(code, anchor):
    dates = []
    for delta in (-1,0,1):
        y,m = divmod(anchor.month-1+delta,12)
        try:
            dates.append(dt.datetime(anchor.year+y,m+1,int(code[:2]),
                                     int(code[2:4]),int(code[4:]),tzinfo=UTC))
        except ValueError:
            pass
    return min(dates,key=lambda x: abs(x-anchor),default=None)


def validity(text, now):
    h = re.search(r'(?m)^\s*ABPW10\s+PGTW\s+(\d{6})\b',text[:300])
    v = re.search(r'/(\d{6})Z\s*-\s*(\d{6})Z\s*([A-Z]{3})\s*(\d{4})//',text[:800])
    if not h or not v or h[1]!=v[1] or 'WESTERN NORTH PACIFIC AREA' not in text:
        return None
    try:
        end = dt.datetime.strptime(''.join(v.groups()[1:]),'%d%H%M%b%Y').replace(tzinfo=UTC)
    except ValueError:
        return None
    start = stamp(v[1],end)
    if start and start<=now<end and end-start<=30*HOUR:
        return [start.isoformat(),end.isoformat()]


def classify(product, record, now):
    # Never infer the month from today's date alone on persistent FTP slots.
    text = ' '.join(record.get('text','').split())
    h = re.match(product+r' PGTW (\d{6})\b',text)
    if not h:
        return 'MISSING_OR_INVALID'
    try:
        mod = email.utils.parsedate_to_datetime(record.get('last_modified') or '').astimezone(UTC)
    except (ValueError,TypeError,OverflowError):
        return 'UNDATED'
    issue = stamp(h[1], mod)
    if not issue or abs(issue-mod)>6*HOUR or issue>now or mod>now+HOUR:
        return 'TIME_MISMATCH'
    record['issued_utc']=issue.isoformat()
    if now-issue>30*HOUR:
        return 'OLD_SLOT'
    if product not in SLOTS:
        return 'CHECK_NUMBERED_WARNING'
    if re.search(r'ALERT (?:HAS BEEN |IS (?:HEREBY )?)?CANCEL(?:LED|ED|LATION)',text):
        return 'CHECK_CANCELLATION'
    exp = re.search(r'BY (\d{6})Z',text)
    if exp:
        end = stamp(exp[1],issue)
        if end and issue<end<=issue+30*HOUR:
            record['review_deadline_utc']=end.isoformat()
            if now>=end:
                return 'PAST_REVIEW_DEADLINE'
    return 'CHECK_TCFA_AND_SUPERSESSION'


def harvest(fetch, now, primary):
    urls = {'rss':RSS,'relay':RAW+'ab/abpw10.pgtw..txt'}
    urls.update({k:RAW+'wt/'+k.lower()+'.pgtw..txt'
                 for k in SLOTS+tuple(f'WTPN{i}' for i in range(31,36))})
    with ThreadPoolExecutor(max_workers=3) as pool:
        rows = dict(zip(urls,pool.map(fetch,urls.values())))
    rss=rows.pop('rss')
    try:
        doc=ET.fromstring(rss.get('text',''))
        items=[{key:item.findtext(key) for key in ('title','pubDate','link','description')}
               for item in doc.findall('.//item')]
        rss.update(items=items,channel_time=doc.findtext('.//channel/lastBuildDate'),
                   parsed=bool(items))
        rss.pop('text',None)
    except (ET.ParseError,ValueError,TypeError):
        rss['parsed']=False
    relay=rows.pop('relay')
    for k,r in rows.items():
        r['classification']=classify(k,r,now)
    choices=[]
    for key,raw in [('primary',primary),('relay',relay.get('text',''))]:
        times=validity(raw or '',now)
        if times:
            choices.append((times[0],key,times[1]))
    return dict(basin=max(choices,default=None),relay=relay,rss=rss,slots=rows,
                review='Compare all slots to current RSS, ABPW and warning text. Old or missing slots never certify absence.')
