'''Offline, development-only experiments. No app imports that access a DB/provider.

Do not register these strategy IDs for execution. See the locked design and audit
in docs/SWING_NEXTGEN_RESEARCH_20261231.md. This is a new long-only historical
simulator (daily OHLC estimates, not executable market quotes).
'''
from __future__ import annotations

import argparse
import ctypes
import datetime as dt
import hashlib
import json
import math
import sqlite3
import sys
import zlib
from collections import Counter
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np
import pandas as pd

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'backend'))
from app.engine.indicators import compute_atr_wilder
from app.lab.engine import compute_zerodha_cost
from app.engine import swing_readiness

CAPITAL=20000.0
RISK=100.0
NOTIONAL=4000.0
SLOTS=5
FEE_FRACTION=.25
VOL_PARTICIPATION=.001
WARMUP=252
START=dt.date(2022,12,29)
END=dt.date(2025,10,13)
COHORT='041d2c10332e9212b051eabd7384db14b1fb9b75bf3766e02aa9bfc2277d375d'
NAMES=533
SESSIONS=692
RULES={
 'LIQ-MOM-7-v1': dict(hold=7, atr_floor=1.5, target_r=None, structural=False, scan_interval=5),
 'LIQ-REV-4-v1': dict(hold=4, atr_floor=1.0, target_r=1.5, structural=True, scan_interval=1),
 'BREAK-RETEST-7-v1': dict(hold=7, atr_floor=1.5, target_r=2.0, structural=True, scan_interval=1),
}
MODES={'base':dict(fee_multiple=1.0,slip=.001),'stress':dict(fee_multiple=1.25,slip=.002)}

@dataclass(frozen=True)
class Setup:
    symbol: str
    signal_idx: int
    close: float
    atr: float
    prior_median_vol: float
    structural_stop: float | None
    score: float

@dataclass
class Position:
    symbol: str
    signal_idx: int
    entry_idx: int
    entry: float
    stop: float
    target: float | None
    qty: int
    buy_fee: float
    initial_risk: float

def prepare_signal_tables(frames:dict[str,pd.DataFrame]):
    '''All features use only completed bars at the indicated signal close.'''
    def table(key):
        return pd.DataFrame({k:f[key].to_numpy() for k,f in frames.items()})
    c,h,l,o,v=(table(k) for k in ('close','high','low','open','volume'))
    atr=pd.DataFrame({k:compute_atr_wilder(f['high'],f['low'],f['close'],14).to_numpy() for k,f in frames.items()})
    med_v=v.rolling(20,min_periods=20).median()
    # Daily traded rupees proxy; not free-float share turnover or spreads.
    liquid=(c*v).rolling(20,min_periods=20).median().rank(axis=1,pct=True,method='average')>=.70
    sma50=c.rolling(50,min_periods=50).mean()
    sma200=c.rolling(200,min_periods=200).mean()
    trend=(c>sma50)&(c>sma200)
    ret20=c/c.shift(20)-1
    # All contemporaneous identities from the frozen survivor subset, as stated.
    rank20=ret20.rank(axis=1,pct=True,method='average')
    mom=liquid&trend&(ret20>0)&(rank20>=.90)

    # Five-session loss ending yesterday, followed by a positive close reclaim.
    prior_drop=(c.shift(1)-c.shift(6))/atr.shift(1)
    rev=liquid&(c>sma200)&(sma50>sma200)&(prior_drop<=-1.5)&(c>c.shift(1))&(c>(h+l)/2)
    rev_struct=pd.DataFrame(np.minimum(l,l.shift(1)),index=l.index,columns=l.columns)-.25*atr

    # Breakout at t-2 uses ONLY preceding 20 bars; t-1 retests; t confirms.
    old_hi=h.shift(1).rolling(20,min_periods=20).max()
    vr=v/v.shift(1).rolling(20,min_periods=20).mean()
    # All source series are aligned by common verified sessions; no fake bars.
    resistance=old_hi.shift(2)
    a2=atr.shift(2)
    breakout=(c.shift(2)>resistance)&(vr.shift(2)>=1.5)
    retest=(l.shift(1)<=resistance+.25*a2)&(l.shift(1)>=resistance-.5*a2)&(c.shift(1)>=resistance)
    confirm=(c>h.shift(1))&(c>resistance)
    br=liquid&trend&breakout&retest&confirm
    br_struct=pd.DataFrame(np.minimum(l,l.shift(1)),index=l.index,columns=l.columns)-.25*atr
    return {
      'LIQ-MOM-7-v1':(mom,ret20,None),
      'LIQ-REV-4-v1':(rev,-prior_drop,rev_struct),
      'BREAK-RETEST-7-v1':(br,vr.shift(2),br_struct),
    },c,atr,med_v

def build_setups(frames:dict[str,pd.DataFrame],start_index:int):
    tables,c,atr,med=prepare_signal_tables(frames)
    out={}
    for rid,(mask,score,struct) in tables.items():
        by_day={}
        interval=int(RULES[rid]['scan_interval'])
        for i in range(start_index,len(c)):
            if (i-start_index)%interval: continue
            rows=[]
            for idx in np.flatnonzero(mask.iloc[i].fillna(False).to_numpy(dtype=bool)):
                sym=str(c.columns[idx])
                a,price,m,s=(float(x.iloc[i,idx]) for x in (atr,c,med,score))
                pivot=None if struct is None else float(struct.iloc[i,idx])
                if not all(math.isfinite(x) for x in (a,price,m,s)) or min(a,price,m)<=0:continue
                if pivot is not None and (not math.isfinite(pivot) or pivot<=0 or pivot>=price):continue
                rows.append(Setup(sym,i,price,a,m,pivot,s))
            if rows: by_day[i]=sorted(rows,key=lambda x:(-x.score,x.symbol))
        out[rid]=by_day
    return out

def fit_entry(setup:Setup,raw_open:float,cash:float,rule:dict,mode:dict):
    '''Only current open and frozen setup values; no same-day high/low/volume.'''
    s=mode['slip']; mult=mode['fee_multiple']
    vals=(raw_open,cash,setup.close,setup.atr,setup.prior_median_vol)
    if not all(math.isfinite(x) and x>0 for x in vals):return None,'INVALID'
    # Avoid chasing and invalidate an opening gap through prior structure.
    if abs(raw_open-setup.close)>.5*setup.atr:return None,'GAP_TOO_LARGE'
    pivot=setup.structural_stop
    if rule['structural'] and (pivot is None or not math.isfinite(pivot) or pivot<=0 or raw_open<=pivot):return None,'STRUCTURE_INVALID_AT_OPEN'
    entry=raw_open*(1+s)
    stop=entry-rule['atr_floor']*setup.atr
    if rule['structural']:stop=min(stop,pivot)
    risk_per_share=entry-stop
    if not(0<stop<entry and math.isfinite(risk_per_share)):return None,'INVALID_STOP'
    buy_unit=entry+compute_zerodha_cost(entry,'BUY')*mult
    limits=(int(RISK/risk_per_share),int(NOTIONAL/entry),int(cash/buy_unit),int(setup.prior_median_vol*VOL_PARTICIPATION))
    qty=min(limits)
    if qty<=0:return None,'ZERO_QTY'
    def fee(value,side):return compute_zerodha_cost(value,side)*mult
    buy_fee=fee(entry*qty,'BUY')
    if entry*qty+buy_fee>cash:return None,'CASH'
    initial_risk=risk_per_share*qty
    if (buy_fee+fee(entry*qty,'SELL'))>FEE_FRACTION*initial_risk:return None,'FEE_GATE'
    target=None if rule['target_r'] is None else entry+rule['target_r']*risk_per_share
    return (entry,stop,target,qty,buy_fee,initial_risk),'OK'

def decide_open_exit(pos:Position,op:float,idx:int,rule:dict):
    if op<=pos.stop:return op,'GAP_THROUGH_STOP' if op<pos.stop else 'STOP_HIT'
    if idx>=pos.entry_idx+rule['hold']:return op,'TIME_EXIT'
    if pos.target is not None and op>=pos.target:return pos.target,'TARGET_GAP_CONSERVATIVE'
    return None

def decide_intraday_exit(pos:Position,lo:float,hi:float):
    stop_hit=lo<=pos.stop
    target_hit=pos.target is not None and hi>=pos.target
    if stop_hit:return pos.stop,'STOP_HIT',bool(target_hit)
    if target_hit:return pos.target,'TARGET_HIT',False
    return None

def simulate(frames:dict[str,pd.DataFrame],dates:list,by_day:dict[int,list[Setup]],rule:dict,mode:dict,start_index:int):
    '''Portfolio simulator with known causal signals, next-open fills, stop-first
    ambiguity policy and independent fee stress. Never a broker/order adapter.'''
    arr={sym:f[['open','high','low','close','volume']].to_numpy(dtype=float) for sym,f in frames.items()}
    cash=CAPITAL; positions={}; pending=[]; trades=[]; equity=[CAPITAL]
    rejects=Counter(); diag=Counter(); slip=mode['slip']; multiple=mode['fee_multiple']
    def fee(value,side):return compute_zerodha_cost(value,side)*multiple
    def close(sym,price,i,reason,ambiguous=False):
        nonlocal cash
        pos=positions.pop(sym)
        exit_price=price*(1-slip)
        sell_fee=fee(exit_price*pos.qty,'SELL')
        gross=(exit_price-pos.entry)*pos.qty
        cost=pos.buy_fee+sell_fee
        cash+=exit_price*pos.qty-sell_fee
        trades.append(dict(symbol=sym,signal_idx=pos.signal_idx,entry_idx=pos.entry_idx,exit_idx=i,
          entry=pos.entry,stop=pos.stop,target=pos.target,qty=pos.qty,initial_risk=pos.initial_risk,
          exit=exit_price,gross=gross,fees=cost,net=gross-cost,reason=reason,ambiguous=ambiguous))
        if reason!='END_OF_DATA' and pos.qty>arr[sym][i,4]*VOL_PARTICIPATION:diag['exit_volume_violations']+=1
        if ambiguous:diag['ambiguous_stop_first']+=1
    for i in range(start_index,len(dates)):
        # Sell at the scheduled open before processing opening orders.
        for sym,pos in sorted(list(positions.items())):
            op=arr[sym][i,0]
            hit=decide_open_exit(pos,op,i,rule)
            if hit:close(sym,hit[0],i,hit[1])
        # Fill only explicitly queued prior-close signals. No intraday reuse of proceeds.
        for setup in pending:
            sym=setup.symbol
            if setup.signal_idx!=i-1 or sym in positions or len(positions)>=SLOTS:
                rejects['PENDING_SLOT_OR_DATE']+=1;continue
            fit,why=fit_entry(setup,arr[sym][i,0],cash,rule,mode)
            if fit is None:rejects[why]+=1;continue
            entry,stop,target,qty,buy_fee,risk=fit
            cash-=entry*qty+buy_fee
            if cash<-.000001 or risk>RISK+.000001 or entry*qty>NOTIONAL+.000001:diag['ledger_violations']+=1
            if qty>arr[sym][i,4]*VOL_PARTICIPATION:diag['entry_volume_violations']+=1
            positions[sym]=Position(sym,setup.signal_idx,i,entry,stop,target,qty,buy_fee,risk)
        pending=[]
        if len(positions)>SLOTS:diag['ledger_violations']+=1
        # Stops and targets are estimated from daily OHLC; adverse ordering on ambiguity.
        for sym,pos in sorted(list(positions.items())):
            lo,hi=arr[sym][i,2],arr[sym][i,1]
            hit=decide_intraday_exit(pos,lo,hi)
            if hit:close(sym,hit[0],i,hit[1],hit[2])
        if i+1<len(dates):
            rows=by_day.get(i,[])
            diag['raw_setups']+=len(rows)
            capacity=SLOTS-len(positions)
            for setup in rows:
                if setup.symbol in positions:rejects['ALREADY_HELD']+=1;continue
                if len(pending)>=capacity:rejects['SLOT']+=1;continue
                pending.append(setup)
        # Estimated liquidation value including sell fees.
        marked=sum((arr[sym][i,3]*(1-slip)*p.qty)-fee(arr[sym][i,3]*(1-slip)*p.qty,'SELL') for sym,p in positions.items())
        equity.append(cash+marked)
    # Terminal valuation is not an independent realized natural exit.
    for sym,p in sorted(list(positions.items())):
        close(sym,arr[sym][-1,3],len(dates)-1,'END_OF_DATA')
    equity[-1]=cash
    natural=[t for t in trades if t['reason']!='END_OF_DATA']
    stops=[t for t in natural if t['reason'] in ('STOP_HIT','GAP_THROUGH_STOP')]
    early=[t for t in stops if t['exit_idx']-t['entry_idx']<2]
    nets=[t['net'] for t in natural]
    allnets=[t['net'] for t in trades]
    losses=-sum(x for x in nets if x<0); pf=sum(x for x in nets if x>0)/losses if losses>0 else None
    whole_losses=-sum(x for x in allnets if x<0)
    whole_pf=sum(x for x in allnets if x>0)/whole_losses if whole_losses>0 else None
    eq=np.asarray(equity); peak=np.maximum.accumulate(eq)
    dd=float(np.max((peak-eq)/peak)*100)
    mean_r=float(np.mean([t['net']/t['initial_risk'] for t in natural])) if natural else None
    natural_net=sum(nets); allnet=sum(allnets)
    if abs((cash-CAPITAL)-allnet)>.000001:diag['ledger_violations']+=1
    if any(t['entry_idx']!=t['signal_idx']+1 or t['exit_idx']<t['entry_idx'] for t in trades):diag['ledger_violations']+=1
    turnover=sum(t['qty']*(t['entry']+t['exit']) for t in trades)
    base=multiple==1.0
    pfmin=1.3 if base else 1.1; ddmax=10. if base else 15.
    fails=[]
    for label,ok in [('n>=100',len(natural)>=100),('net>0',natural_net>0 and allnet>0),('expectancyR>0',mean_r is not None and mean_r>0),('PF',pf is not None and pf>=pfmin and whole_pf is not None and whole_pf>=pfmin),('drawdown',dd<=ddmax),('ledger',diag['ledger_violations']==0),('liquidity',diag['entry_volume_violations']==diag['exit_volume_violations']==0)]:
        if not ok:fails.append(label)
    return dict(natural_exits=len(natural),terminal_marks=len(trades)-len(natural),total_net=round(allnet,2),natural_net=round(natural_net,2),
      natural_gross=round(sum(t['gross'] for t in natural),2),natural_fees=round(sum(t['fees'] for t in natural),2),natural_pf=round(pf,4) if pf is not None else None,
      portfolio_pf=round(whole_pf,4) if whole_pf is not None else None,mean_natural_r=round(mean_r,4) if mean_r is not None else None,
      mean_natural_net=round(natural_net/len(natural),2) if natural else None,win_pct=round(100*sum(n>0 for n in nets)/len(nets),2) if nets else None,
      mtm_drawdown_pct=round(dd,4),stop_exits=len(stops),early_stop_exits=len(early),exit_reasons=dict(Counter(t['reason'] for t in natural)),
      turnover_inr=round(turnover,2),annualized_gross_turnover_per_capital=round(turnover/CAPITAL*252/(len(dates)-start_index),2),
      rejects=dict(rejects),diagnostics=dict(diag),gates_failed=fails,development_screen_pass=not fails,real_money_ready=False)

def read_only_development(cache:Path):
    '''Read only the verified named subset; never evaluate the old holdout.'''
    before=hashlib.sha256(cache.read_bytes()).hexdigest()
    assert swing_readiness.engine_hashes()==swing_readiness.ENGINE_HASHES, 'baseline engine changed'
    with sqlite3.connect(cache.resolve().as_uri()+'?mode=ro&immutable=1',uri=True) as con:
        rows=con.execute("select identity,candles from members where cohort=? and status='READY' order by identity",(COHORT,)).fetchall()
    if len(rows)!=NAMES:raise ValueError('Unexpected cohort count')
    frames={}; dates=None
    for identity,blob in rows:
        f=pd.DataFrame(json.loads(zlib.decompress(blob)))
        f['date']=pd.to_datetime(f.date,errors='raise').dt.date
        # Censor before computing any indicators or candidate metrics.
        f=f.loc[f.date<=END,['date','open','high','low','close','volume']].reset_index(drop=True)
        actual=f.date.tolist()
        if len(f)!=WARMUP+SESSIONS or actual[WARMUP]!=START or actual[-1]!=END or actual!=sorted(set(actual)):
            raise ValueError('Development chronology mismatch')
        if dates is None:dates=actual
        if dates!=actual:raise ValueError('Common calendar mismatch')
        cols=['open','high','low','close','volume']; f[cols]=f[cols].astype(float)
        o,h,l,c,v=f[cols].to_numpy().T
        if not(np.isfinite(f[cols]).all().all() and (f[cols[:-1]]>0).all().all() and (v>=0).all() and (l<=np.minimum(o,c)).all() and (h>=np.maximum(o,c)).all()):
            raise ValueError('Invalid OHLCV')
        frames[str(identity)]=f
    if hashlib.sha256(cache.read_bytes()).hexdigest()!=before:raise ValueError('Cache changed')
    return frames,dates,before

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--cache',required=True,type=Path)
    ap.add_argument('--output',required=True,type=Path)
    args=ap.parse_args()
    if args.output.exists():raise RuntimeError('Refuse overwrite of research artifact')
    # Below-normal priority on Windows so the user can continue working.
    if sys.platform=='win32':
        k=ctypes.WinDLL('kernel32',use_last_error=True);k.GetCurrentProcess.restype=ctypes.c_void_p;k.SetPriorityClass.argtypes=[ctypes.c_void_p,ctypes.c_uint32]
        if not k.SetPriorityClass(k.GetCurrentProcess(),0x4000):raise RuntimeError('Cannot reduce priority')
    frames,dates,before=read_only_development(args.cache)
    signals=build_setups(frames,WARMUP)
    result={'protocol':'swing-nextgen-development-v1','development_only':True,'historical_selection_sample':'CONSUMED_SURVIVOR_SUBSET_NOT_INDEPENDENT','cohort':COHORT,
       'cache_sha256':before,'names':NAMES,'warmup_sessions':WARMUP,'evaluation_sessions':SESSIONS,'period':[str(START),str(END)],'rules':RULES,'modes':MODES,'results':{},'real_money_ready':False}
    for rid,rule in RULES.items():
        result['results'][rid]={}
        for m,mode in MODES.items():
            report=simulate(frames,dates,signals[rid],rule,mode,WARMUP)
            result['results'][rid][m]=report
            print(json.dumps(dict(rule=rid,mode=m,**report),allow_nan=False),flush=True)
    if hashlib.sha256(args.cache.read_bytes()).hexdigest()!=before:raise RuntimeError('Cache changed')
    result['cache_unchanged']=True
    with args.output.open('x',encoding='utf-8') as f:json.dump(result,f,indent=2,allow_nan=False)

if __name__=='__main__':main()
