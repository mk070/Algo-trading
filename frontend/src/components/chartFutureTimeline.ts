import type { IChartApi, Time, WhitespaceData } from 'lightweight-charts';
import calendar from './chartCalendar.generated';
import { validTime, type DrawingTime } from './chartDrawingModel';

/** Planning time points only: never pass these through prices, quotes, indicators,
 * trade overlays or provider bar counts. Calendar generated from reviewed policy. */
export const MAX_PLANNING_POINTS=512;
const DAY=86_400_000;
const intervals:Record<string,number>={'1m':1,'5m':5,'15m':15,'1h':60};
type Market='IN'|'US';
type SessionCalendar={normal:number[];closed:string[];special:Record<string,number[]>;unknown:string[]};
const configs:Record<Market,SessionCalendar>={IN:calendar.IN,US:calendar.US};
const closed={IN:new Set<string>(calendar.IN.closed),US:new Set<string>(calendar.US.closed)};
const unknown={IN:new Set<string>(calendar.IN.unknown),US:new Set<string>(calendar.US.unknown)};
const fmtDay=(ms:number)=>new Date(ms).toISOString().slice(0,10);
const dayValue=(d:string)=>Date.parse(d+'T00:00:00Z');
const exchangeFormat:Record<Market,Intl.DateTimeFormat>={
  IN:new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Kolkata',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hourCycle:'h23'}),
  US:new Intl.DateTimeFormat('en-CA',{timeZone:'America/New_York',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hourCycle:'h23'}),
};
function localParts(ms:number,market:Market){
  const parts=exchangeFormat[market].formatToParts(new Date(ms));
  const get=(k:string)=>Number(parts.find(p=>p.type===k)?.value);
  return {day:fmtDay(Date.UTC(get('year'),get('month')-1,get('day'))),minutes:get('hour')*60+get('minute')};
}
function session(day:string,market:Market):number[]|null {
  if(day<calendar.from||day>calendar.through||unknown[market].has(day)||closed[market].has(day))return null;
  const spec=configs[market].special[day];if(spec)return spec;
  const weekday=new Date(dayValue(day)).getUTCDay();return weekday>=1&&weekday<=5?configs[market].normal:null;
}
/** Regular session opening is local, including US DST. All schedule points are
 * bounded by the reviewed calendar, not approximated past its last year. */
function localMinuteUtc(day:string,minute:number,market:Market):number {
  if(market==='IN')return dayValue(day)+(minute-330)*60_000;
  const noon=dayValue(day)+12*3_600_000;
  const local=localParts(noon,market);
  const offset=(dayValue(local.day)-dayValue(day))/60_000+local.minutes-720;
  return dayValue(day)+(minute-offset)*60_000;
}
function weekStart(day:string):string {
  const date=new Date(dayValue(day));return fmtDay(date.getTime()-((date.getUTCDay()+6)%7)*DAY);
}
export function planningTimes(last:DrawingTime,market:Market,timeframe:string,max=MAX_PLANNING_POINTS):DrawingTime[] {
  if(!validTime(last))return [];
  const tf=timeframe.toLowerCase(),daily=tf==='1d'||tf==='1w',step=intervals[tf];
  if(daily!==(typeof last==='string')||(!daily&&!step))return [];
  const lastDay=typeof last==='string'?last:localParts(last*1000,market).day;
  if(lastDay<calendar.from||lastDay>calendar.through)return [];
  const result:DrawingTime[]=[];
  const maxPoints=Math.max(0,Math.min(MAX_PLANNING_POINTS,Math.floor(max)));
  let previousWeek:string|null=null;
  // Start in the same session for pending intraday buckets. Week starts are
  // the same Monday period keys used by the app's observed live samples.
  for(let d=dayValue(lastDay);d<=dayValue(calendar.through)&&result.length<maxPoints;d+=DAY){
    const day=fmtDay(d),hours=session(day,market);
    if(daily){
      if(!hours&&!unknown[market].has(day))continue;
      const key=tf==='1w'?weekStart(day):day;
      if(key>(last as string)&&key!==previousWeek){result.push(key);previousWeek=key;}
      continue;
    }
    if(!hours)continue;
    const begin=localMinuteUtc(day,hours[0],market),end=localMinuteUtc(day,hours[1],market);
    for(let t=begin;t<end&&result.length<maxPoints;t+=step*60_000){const seconds=t/1000;if(seconds>(last as number))result.push(seconds);}
  }
  return result;
}
export function planningWhitespace(times:DrawingTime[]):WhitespaceData<Time>[] {
  return times.map(time=>({time:time as Time}));
}
/** Fit the observed bars and useful right-side planning margin, not hundreds
 * of future blank timestamps which would squeeze all candles into a sliver. */
export function fitObservedRange(chart:IChartApi,first:Time,last:Time,planningCount:number):void {
  const scale=chart.timeScale(),from=scale.timeToIndex(first),end=scale.timeToIndex(last);
  if(from===null||end===null||planningCount<=0){scale.fitContent();return;}
  const margin=Math.min(planningCount,Math.max(3,Math.ceil((end-from+1)*.18)));
  scale.setVisibleLogicalRange({from:Math.min(from,end-1)-.5,to:end+margin+.5});
}
