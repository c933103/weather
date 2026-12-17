# Weather #70: missing boundary evidence is not a verified gap

Evidence-only boundary classifier. The source is the [Dec 17 official rows](../20261217-0930/source-parity.md), the same single issuance as the earlier 30-window replay. Simulate a new issuance beginning at local midnight and test the seven daily windows where that hides the last event before 05:00 Taipei. The compatible “prior” is deliberately a second copy of the same archived data, not an independently qualified issue.

| Edge test | Qualified | Unproven |
|---|---:|---:|
| Intact, no prior witness | 0 | 7 |
| Intact, compatible prior overlap and predecessor | 7 | 0 |
| First in-window event removed, prior retained | 0 | 7 |
| Prior differs by one chart-datum centimetre | 0 | 7 |
| Prior also lacks the actual first event, current intact | 0 | 7 |

If the predecessor requirement is simply dropped, all seven first-event omissions still pass the visible alternation and gap checks. A compatible older issue is consulted as evidence only: the proposed classifier never emits an older event or ignores conflicting values. Exactly one differing datum disqualifies the witness. Nonmatching issuances mean uncertainty, not proof which issue is wrong. Separate product identity, issuance age and timing, right-edge coverage, provenance, and a shared omission in both issues still need qualification. The kernel is an experiment, not an integration or a production rule. An attempt to fetch a second issuance using the CWA public file endpoint timed out from the attached computer; no live data was tested. PR head, collection and publications unchanged.

Reproduce as a Node CommonJS file with the official parity markdown passed as argv[2]:

```js
const f=require("node:fs").readFileSync(process.argv[2],"utf8");
const rows=JSON.parse(f.match(/```json\n(\[\[.*?\]\])\n```/s)[1]);
function run(rows) {
  const minute=x=>Date.parse(x[0]+"+08:00")/60000;
  const mid=Date.parse(rows[0][0].slice(0,10)+"T00:00+08:00")/60000;
  const contiguous=(a,b)=>a[1]!==b[1]&&minute(b)-minute(a)>0&&minute(b)-minute(a)<=720;
  const same=(a,b)=>JSON.stringify(a)===JSON.stringify(b);
  function decide(current,start,end,prior) {
    const inside=current.filter(x=>start<=minute(x)&&minute(x)<end);
    const before=current.filter(x=>minute(x)<start).at(-1);
    const after=current.find(x=>minute(x)>=end);
    if(!inside.length||!after) return "unproven";
    const visible=[...inside,after];
    if(visible.slice(1).some((x,i)=>!contiguous(visible[i],x))) return "gap";
    if(before) return contiguous(before,inside[0])?"qualified":"gap";
    if(!prior) return "unproven";
    const known=prior.filter(x=>minute(x)<start).at(-1);
    const overlap=prior.filter(x=>start<=minute(x)&&minute(x)<end);
    // A disagreement cannot identify which issue is correct. Never fill with prior.
    if(!known||overlap.length!==inside.length||overlap.some((x,i)=>!same(x,inside[i])))
      return "unproven";
    return contiguous(known,inside[0])?"qualified":"unproven";
  }
  const result={windows:0,naturalEdges:0,withoutPrior:{},compatiblePrior:{},firstDeleted:{},priorValueMismatch:{},priorMissingFirstMatch:{},noRelaxedDetection:0};
  function add(k,x){result[k][x]=(result[k][x]||0)+1}
  for(let day=0;day<31;day++){
    const start=mid+day*1440+300,end=start+1440;
    if(!rows.find(x=>minute(x)>=end)) continue;
    result.windows++;
    const cur=rows.filter(x=>minute(x)>=start-300);
    if(cur.some(x=>minute(x)<start))continue;
    result.naturalEdges++;
    const ix=cur.findIndex(x=>minute(x)>=start), removed=cur.filter((_,i)=>i!==ix);
    const staggered=rows.map(x=>same(x,cur[ix])?[...x.slice(0,4),x[4]+1]:x);
    add("withoutPrior",decide(cur,start,end));
    add("compatiblePrior",decide(cur,start,end,rows));
    add("firstDeleted",decide(removed,start,end,rows));
    add("priorValueMismatch",decide(cur,start,end,staggered));
    add("priorMissingFirstMatch",decide(cur,start,end,rows.filter(x=>!same(x,cur[ix]))));
    const apparent=removed.filter(x=>start<=minute(x)&&minute(x)<end);
    const tail=removed.find(x=>minute(x)>=end);
    if([ ...apparent.slice(1),tail].every((x,i)=>contiguous(apparent[i],x)))result.noRelaxedDetection++;
  }
  return result;
}
const actual=run(rows);
require("node:assert/strict").deepEqual(actual,{"windows":30,"naturalEdges":7,"withoutPrior":{"unproven":7},"compatiblePrior":{"qualified":7},"firstDeleted":{"unproven":7},"priorValueMismatch":{"unproven":7},"priorMissingFirstMatch":{"unproven":7},"noRelaxedDetection":7});
console.log(actual);
```
