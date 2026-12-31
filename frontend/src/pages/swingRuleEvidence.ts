// Dated aggregate evidence documented in docs/SWING_STRATEGY_KNOWLEDGE_BASE.md.
// Do not display a frozen result against a different registry parameter hash.
type Rule = {id:string;parameters:Record<string,unknown>;config_hash?:string};
type HistoricalEvidence = {hash:string;naturalNet:number;closed:number;pf:number|null};
const evidence:Record<string,HistoricalEvidence>={
  S01:{hash:'ba4bf6524924bfa14d3eb37e34520672',naturalNet:-4319.35,closed:157,pf:0.496},
  S02:{hash:'9648f86efc756da085937d0a62d5a447',naturalNet:-8197.31,closed:230,pf:0.464},
  S03:{hash:'ff49d3edc4342d576e6e6ba8834ee232',naturalNet:-4720.40,closed:178,pf:0.497},
  S04:{hash:'269823709742f7d413fe29c2cd3c7167',naturalNet:0,closed:0,pf:null},
  S05:{hash:'098f2417567b0be859ed2e9a0b75bb65',naturalNet:-4624.65,closed:186,pf:0.564},
  S06:{hash:'bdb1af967a34d3282c88b6b216cf2ac2',naturalNet:-4303.74,closed:180,pf:0.556},
  S07:{hash:'91f41f1b04f19439a97db5577f8eae26',naturalNet:-6151.55,closed:201,pf:0.517},
  S08:{hash:'5d515f1b87d972be0a7c8d5fdb8305e1',naturalNet:-7225.01,closed:202,pf:0.450},
  S09:{hash:'593355e94a93c06b8d0bcec101c88f92',naturalNet:-5214.89,closed:191,pf:0.522},
  S10:{hash:'9a1f6a5fae1b2c7ea352f31a0096026d',naturalNet:-2526.58,closed:185,pf:0.731},
};
const number=(rule:Rule,key:string)=>{const n=rule.parameters?.[key];return typeof n==='number'&&Number.isFinite(n)?String(n):'?';};
export const matchedHistoricalEvidence=(rule:Rule):HistoricalEvidence|null=>{
  const record=evidence[rule.id];
  return record&&rule.config_hash===record.hash?record:null;
};
export const ruleFacts=(rule:Rule)=>{
  const v=(key:string)=>number(rule,key);
  const signals:Record<string,string>={
    S01:'Close within ±'+v('touch_tolerance_pct')+'% of EMA'+v('ema_len')+'; RSI'+v('rsi_len')+' rises from below '+v('rsi_dip_below')+'; above SMA50 and SMA200.',
    S02:'Close above prior '+v('donchian_len')+'-session high; volume ≥ '+v('vol_multiplier')+'× 20-session average; above SMA50.',
    S03:'Close above prior '+v('lookback')+'-session high; volume ≥ '+v('vol_multiplier')+'× 20-session average; above SMA50 and SMA200.',
    S04:'RSI('+v('rsi_len')+') below '+v('rsi_oversold')+' and close above SMA200.',
    S05:v('consecutive_down')+' consecutive lower closes while above SMA50 and SMA200.',
    S06:'Prior low touches lower Bollinger band; close reclaims lower band ('+v('bb_len')+', '+v('bb_std')+'σ) above SMA200.',
    S07:'Signal-day open gaps ≥ '+v('min_gap_pct')+'%; completed-day volume ≥ '+v('vol_multiplier')+'× 20-session average; above SMA50.',
    S08:'Close above prior '+v('lookback_days')+'-session high; volume ≥ '+v('vol_multiplier')+'× 20-session average; positive 63-session own return (not a cross-sectional rank).',
    S09:'Narrowest range in '+v('nr_bars')+' sessions and close above SMA50. No intraday buy-stop trigger in this model.',
    S10:'EMA'+v('ema_fast')+' crosses above EMA'+v('ema_slow')+'; above SMA200; volume ≥ '+v('vol_multiplier')+'× 20-session average.',
  };
  if(!signals[rule.id])return null;
  const raw=rule.parameters?.holding_days;
  const holds=Array.isArray(raw)?raw.filter(x=>typeof x==='number'&&Number.isInteger(x)&&x>0).join(' / '):'';
  const stop=rule.id==='S04'?'No price stop · time-exit model':(v('stop_atr_mult')==='?'?'ATR multiplier not reported':v('stop_atr_mult')+'× daily ATR14 below fill');
  return {signal:signals[rule.id],stop,holds:holds||'Not reported'};
};
