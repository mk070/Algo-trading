import { TickMarkType, type Time } from 'lightweight-charts';

function sessionDate(time: Time): Date | null {
  if (typeof time === 'number') return new Date(time * 1000);
  if (typeof time === 'string') return new Date(time + 'T00:00:00Z');
  if (time && typeof time === 'object') return new Date(Date.UTC(time.year,time.month-1,time.day));
  return null;
}
const zone = (market:string) => market === 'IN' ? 'Asia/Kolkata' : 'America/New_York';
const fmt=(date:Date,options:Intl.DateTimeFormatOptions)=>new Intl.DateTimeFormat('en-GB',options).format(date);
export function formatExchangeTick(time:Time,type:TickMarkType,market:string):string|null {
  // Business-day bars already carry exchange dates; let library format them.
  if(typeof time!=='number')return null;
  const date=sessionDate(time);
  if(!date||!Number.isFinite(date.getTime()))return null;
  const timeZone=zone(market);
  if(type===TickMarkType.Year)return fmt(date,{year:'numeric',timeZone});
  if(type===TickMarkType.Month)return fmt(date,{month:'short',timeZone});
  if(type===TickMarkType.DayOfMonth)return fmt(date,{day:'numeric',timeZone});
  return fmt(date,{hour:'2-digit',minute:'2-digit',hourCycle:'h23',timeZone,...(type===TickMarkType.TimeWithSeconds?{second:'2-digit'}:{})});
}
export function formatExchangeTime(time:Time,market:string):string {
  const date=sessionDate(time);
  if(!date||!Number.isFinite(date.getTime()))return '';
  return typeof time==='number'
    ? fmt(date,{day:'2-digit',month:'short',year:'numeric',hour:'2-digit',minute:'2-digit',hourCycle:'h23',timeZone:zone(market)})
    : fmt(date,{day:'2-digit',month:'short',year:'numeric',timeZone:'UTC'});
}
