import { validAnchor, validTime, validVisualPosition, validDrawingAnchors, positionTool, type ChartDrawing, type DrawingScope, type DrawingTime, type DrawingType } from './chartDrawingModel';

export const PROPERTY_TOOLS=['hline','vline','trendline','rect','long_position','short_position','fib','path'] as const;
export const canEditDrawing=(type:DrawingType)=>PROPERTY_TOOLS.includes(type as typeof PROPERTY_TOOLS[number]);
export const DRAWING_COLORS=[{name:'Red',value:'#ef4444'},{name:'Green',value:'#22c55e'},{name:'Yellow',value:'#fbbf24'},{name:'Blue',value:'#38bdf8'}] as const;
export type PropertiesDraft={prices:string[];times:string[];color:string};
export type PropertyField={kind:'price'|'time';index:number;label:string};
const indian=(scope:DrawingScope)=>scope.instrument.startsWith('IN:')||scope.instrument.startsWith('LOCAL:IN:');
export const drawingTimeZone=(scope:DrawingScope)=>indian(scope)?'IST (Asia/Kolkata)':'New York (ET)';
const daily=(scope:DrawingScope)=>scope.scope==='1D'||scope.scope==='1W';
const formatter={IN:new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Kolkata',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit',hourCycle:'h23'}),US:new Intl.DateTimeFormat('en-CA',{timeZone:'America/New_York',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit',hourCycle:'h23'})};
function localParts(epochMs:number,scope:DrawingScope){
  const parts=formatter[indian(scope)?'IN':'US'].formatToParts(new Date(epochMs));
  const get=(key:string)=>parts.find(p=>p.type===key)?.value??'';
  return {year:get('year'),month:get('month'),day:get('day'),hour:get('hour'),minute:get('minute'),second:get('second')};
}
function localIso(ms:number,scope:DrawingScope):string{
  const p=localParts(ms,scope);return `${p.year}-${p.month}-${p.day}T${p.hour}:${p.minute}:${p.second}`;
}
export function propertyTimeText(time:DrawingTime,scope:DrawingScope):string{
  if(typeof time==='string')return time;
  const text=localIso(time*1000,scope);return text.endsWith(':00')?text.slice(0,-3):text;
}
/** Convert exchange-local input to the exact UTC time. Validate the round-trip
 * (including DST), then the caller validates timeline membership. */
export function parsePropertyTime(text:string,scope:DrawingScope):DrawingTime|null{
  if(daily(scope))return validTime(text)&&typeof text==='string'?text:null;
  const m=/^(\d{4}-\d{2}-\d{2})T(\d{2}):(\d{2})(?::(\d{2}))?$/.exec(text);
  if(!m||!validTime(m[1])||Number(m[2])>23||Number(m[3])>59||Number(m[4]??0)>59)return null;
  const exact=m[1]+'T'+m[2]+':'+m[3]+':'+(m[4]??'00');
  const nominal=Date.parse(exact+'Z');let actual=nominal;
  if(!Number.isFinite(nominal))return null;
  for(let i=0;i<3;i++){const wall=Date.parse(localIso(actual,scope)+'Z');actual+=nominal-wall;}
  const seconds=actual/1000;
  return localIso(actual,scope)===exact&&validTime(seconds)?seconds:null;
}
export function propertyFields(type:DrawingType,vertexCount=2):PropertyField[]{
  const price=(index:number,label:string):PropertyField=>({kind:'price',index,label});
  const time=(index:number,label:string):PropertyField=>({kind:'time',index,label});
  if(type==='hline')return [price(0,'Price')];
  if(type==='vline')return [time(0,'Time')];
  if(type==='path')return Array.from({length:vertexCount},(_,i)=>[time(i,'Point '+(i+1)+' time'),price(i,'Point '+(i+1)+' price')]).flat();
  if(positionTool(type))return [time(0,'Entry time'),time(2,'Target time'),price(0,'Entry price'),price(1,'Stop-loss price'),price(2,'Target price')];
  return [time(0,'Anchor 1 time'),price(0,'Anchor 1 price'),time(1,'Anchor 2 time'),price(1,'Anchor 2 price')];
}
export function propertiesDraft(d:ChartDrawing,scope:DrawingScope):PropertiesDraft{
  return {prices:d.anchors.map(a=>String(a.price)),times:d.anchors.map(a=>propertyTimeText(a.time,scope)),color:d.style.color};
}
export function editedDrawingProperties(d:ChartDrawing,scope:DrawingScope,draft:PropertiesDraft,isChartTime:(time:DrawingTime)=>boolean):{drawing:ChartDrawing|null;error:string|null}{
  const fail=(error:string)=>({drawing:null,error});
  if(!canEditDrawing(d.type)||d.locked||d.hidden)return fail('This drawing cannot be edited.');
  if(!/^#[a-fA-F0-9]{6}$/.test(draft.color))return fail('Choose a valid drawing color.');
  const initial=propertiesDraft(d,scope),anchors=d.anchors.map(a=>({...a}));
  for(const f of propertyFields(d.type,d.anchors.length)){
    if(f.kind==='price'){
      const text=draft.prices[f.index]?.trim()??'';
      const value=/^(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$/.test(text)?Number(text):NaN;
      if(!Number.isFinite(value)||value<=0||value>1e12)return fail(`${f.label} must be finite and positive (maximum 1,000,000,000,000).`);
      anchors[f.index].price=value;
    }else if(draft.times[f.index]!==initial.times[f.index]){
      const time=parsePropertyTime(draft.times[f.index]??'',scope);
      if(time===null||!isChartTime(time))return fail(`${f.label} must be an observed or scheduled time in this chart's ${scope.scope} timeline.`);
      anchors[f.index].time=time;
    }
  }
  if(!anchors.every(validAnchor))return fail('Invalid drawing coordinates.');
  if(!validVisualPosition(d.type,anchors)){
    if(positionTool(d.type)&&anchors[2].time<=anchors[0].time)return fail('Target time must follow Entry time.');
    return fail(d.type==='long_position'?'Long position requires Stop-loss < Entry < Target.':'Short position requires Target < Entry < Stop-loss.');
  }
  if(d.type==='path'&&!validDrawingAnchors(d.type,anchors))return fail('Adjacent path points must be different.');
  if(anchors.length===2){const [a,b]=anchors;if(a.time===b.time&&a.price===b.price)return fail('Choose two different anchor points.');if((d.type==='rect'||d.type==='fib')&&(a.time===b.time||a.price===b.price))return fail('Rectangle and Fibonacci need distinct times and prices.');}
  // Stop time is legacy metadata; visual stop and target handles share the
  // target-side width. Never rewrite a legacy timestamp just by opening/editing.
  return {drawing:{...d,anchors,style:{...d.style,color:draft.color}},error:null};
}
