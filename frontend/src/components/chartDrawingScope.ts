import type { BarsHistory } from '../api/client';
import { exchangeLabel } from '../utils/exchangeLabel';
import { type ChartDrawing, type DrawingScope, type DrawingAnchor, normalizeTime, createDrawing, validateDrawings, validateScopedDrawings, scopeKey } from './chartDrawingModel';

const CLOUD_BASIS=new Set([
  'provider_reported_ohlc@upstox','provider_reported_ohlc@angelone','provider_reported_ohlc@yfinance',
  'stored_provider_ohlc@persisted:upstox','stored_provider_ohlc@persisted:angelone','stored_provider_ohlc@persisted:yfinance',
  'raw_research@persisted_research','raw_option@upstox_option',
]);
const SUPPORTED_TF=new Set(['1m','5m','15m','1h','1D','1W']);
type ScopedIdentity={local:DrawingScope;cloud:DrawingScope|null};
export function drawingScope(symbol:string,market:string,timeframe:string,history:BarsHistory|null,auditMode:boolean,verifiedInstrument?:string|null):ScopedIdentity|null {
  const source=history?.source?.trim().toLowerCase(), basis=history?.price_basis?.trim().toLowerCase();
  if(!source||!basis||history?.status==='UNAVAILABLE'||!SUPPORTED_TF.has(timeframe))return null;
  const raw=symbol.trim().toUpperCase();
  if(!raw)return null;
  const composite=basis+'@'+source;
  let instrument:string|null=null;
  if(market==='IN'){
    // Explicit exact contract keys may be used if a verified chart response
    // carries them. Do not reconstruct expiry/strike identifiers from labels.
    if(verifiedInstrument&&/^(NSE_FO|BSE_FO)\|\d{1,16}$/.test(verifiedInstrument))instrument='IN:'+verifiedInstrument;
    else if(!auditMode){
      const exchange=exchangeLabel(raw,'IN'),clean=raw.replace(/^(NSE|BSE):/,'').replace(/\.(NS|BO)$/,'');
      const alias=['SENSEX','BSESN','^BSESN'].includes(clean)?'SENSEX': ['NIFTY','NIFTY50','NIFTY 50','^NSEI'].includes(clean)?'NIFTY50':['BANKNIFTY','NIFTY BANK','^NSEBANK'].includes(clean)?'BANKNIFTY':clean;
      if((exchange==='NSE'||exchange==='BSE')&&/^[A-Z0-9][A-Z0-9.&_-]{0,39}$/.test(alias))instrument='IN:'+exchange+':'+alias;
    }
  }
  // Unknown exchange/contract identities retain exact request identity locally,
  // never promoted to a guessed canonical cloud identifier.
  const local={instrument:instrument??('LOCAL:'+market+':'+raw+':'+(auditMode?'audit':'market')),basis:composite,scope:timeframe};
  return {local,cloud:instrument&&CLOUD_BASIS.has(composite)&&instrument.includes('_FO|')===(composite==='raw_option@upstox_option')?{instrument,basis:composite,scope:timeframe}:null};
}
export function loadLocalDrawings(scope:DrawingScope):ChartDrawing[] {
  try{return validateScopedDrawings(JSON.parse(localStorage.getItem(scopeKey(scope))??'[]'),scope)??[];}catch{return [];}
}
export function saveLocalDrawings(scope:DrawingScope,drawings:ChartDrawing[]):boolean {
  if(!validateScopedDrawings(drawings,scope))return false;
  try {localStorage.setItem(scopeKey(scope),JSON.stringify(drawings));return true;}catch{return false;}
}
export function readLegacyDrawings(symbol:string,anchor:DrawingAnchor|null):ChartDrawing[] {
  if(!anchor)return [];
  try{
    const value=JSON.parse(localStorage.getItem('algo_trading_drawings_'+symbol)??'[]');
    if(!Array.isArray(value)||value.length>100)return [];
    const drawings:ChartDrawing[]=[];
    for(const item of value){
      if(!item||!['hline','trendline','rect','fib'].includes(item.type))continue;
      const anchors=item.type==='hline'?[{...anchor,price:item.price}]:[item.p1,item.p2].map(p=>p?{time:normalizeTime(p.time),price:p.price}:null);
      if(anchors.some(a=>!a||a.time==null))continue;
      const d=createDrawing(item.type,anchors as DrawingAnchor[]);
      if(/^#[A-Fa-f0-9]{6}$/.test(item.color))d.style.color=item.color;
      if(validateDrawings([d]))drawings.push(d);
    }
    return validateDrawings(drawings)??[];
  }catch{return [];}
}
