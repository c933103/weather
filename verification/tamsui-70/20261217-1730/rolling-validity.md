# Weather #70: continuity coverage and start-of-issuance false rejection

Evidence only; the draft and production are unchanged. This exercises the proposed guard independently on the 120 time/type rows from [the exact Dec 17 official source comparison](../20261217-0930/source-parity.md), not another real issuance or the collector itself.

- 30/30 intact 05:00 Taipei 24-hour windows passed where both surrounding events were available. Healthy adjacent gaps: 330–401 minutes.
- 0/116 single deletions and 0/86 adjacent-pair deletions passed. Pair deletions preserve alternation; the shortest resulting pair gap was 1,078 minutes (17 h 58 m), rejected by the exploratory 12-hour cap. This supports a station-specific test, not a universal tide rule.
- **7/30** previously passing windows would be rejected if the document began at target-day midnight and omitted earlier events. This simulates a rolling validity boundary; it does not show that seven real editions were missing tides. The data inside the report window were identical. A current-issuance qualification must distinguish unavailable boundary evidence from an observed discontinuity; removing the pre-window requirement without a replacement would reintroduce a missing-first-event ambiguity. Next qualify provider validity behavior with a second official issue and compare a verified prior-issue overlap as an independent boundary witness. Do not silently fill the report from an older issue.
- The final day is not counted because the archived rows cannot show a right-side witness for its full next-day window.

## Reproduce

Save as matrix.cjs. Run `node matrix.cjs verification/tamsui-70/20261217-0930/source-parity.md`.

```javascript
const source = require("node:fs").readFileSync(process.argv[2], "utf8");
const rows = JSON.parse(source.match(/```json\n(\[\[.*?\]\])\n```/s)[1]);
const run=(rows)=>{
 const mins=rows.map(r=>Date.parse(r[0]+"+08:00")/60000);
 const mid=Date.parse(rows[0][0].slice(0,10)+"T00:00+08:00")/60000;
 const result={intact:0,passed:0,one:[0,0],two:[0,0],minGap:1440,maxGap:0,minPairGap:1440,clippedFailed:[]};
 function test(ids){for(let p=1;p<ids.length;p++){const a=ids[p-1],b=ids[p];if(rows[a][1]===rows[b][1]||mins[b]-mins[a]>720)return false}return true;}
 for(let d=0;d<31;d++){
   const start=mid+d*1440+300, j=mins.findIndex(t=>t>=start), k=mins.findIndex(t=>t>=start+1440);
   if(j<=0||k<0)continue;
   const ids=Array.from({length:k-j+2},(_,a)=>j-1+a);
   result.intact++;if(test(ids))result.passed++;
   if(mins[j-1]<start-300)result.clippedFailed.push(new Date((start+180)*60000).toISOString().slice(0,10));
   for(let p=j;p<=k;p++){const gap=mins[p]-mins[p-1];result.minGap=Math.min(result.minGap,gap);result.maxGap=Math.max(result.maxGap,gap)}
   for(let p=j;p<k;p++){result.one[0]++;if(test(ids.filter(q=>q!==p)))result.one[1]++; if(p+1<k){result.two[0]++;if(test(ids.filter(q=>q!==p&&q!==p+1)))result.two[1]++;result.minPairGap=Math.min(result.minPairGap,mins[p+2]-mins[p-1])}}
 }
 return result;
};
const actual=run(rows);
require("node:assert/strict").deepEqual(actual,{"intact":30,"passed":30,"one":[116,0],"two":[86,0],"minGap":330,"maxGap":401,"minPairGap":1078,"clippedFailed":["2026-12-19","2026-12-25","2026-12-26","2027-01-01","2027-01-08","2027-01-09","2027-01-10"]});
console.log(JSON.stringify(actual,null,2));
```
