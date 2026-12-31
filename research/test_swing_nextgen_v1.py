import numpy as np
import pandas as pd
from swing_nextgen_v1 import (RULES,MODES,Setup,Position,fit_entry,decide_open_exit,decide_intraday_exit,prepare_signal_tables,simulate)

def fseries(n=260,offset=0):
    c=np.linspace(100+offset,130+offset,n)
    return pd.DataFrame({'open':c-.1,'high':c+1,'low':c-1,'close':c,'volume':np.full(n,1000000.)})

def test_future_perturbation_does_not_change_earlier_signals_or_scores():
    frames={'A':fseries(),'B':fseries(offset=20)}
    later={k:v.copy() for k,v in frames.items()}
    later['A'].loc[245:,['open','high','low','close']]*=1.5
    later['B'].loc[245:,'volume']*=9
    a,ac,aa,av=prepare_signal_tables(frames)
    b,bc,ba,bv=prepare_signal_tables(later)
    for rid in RULES:
        for x,y in zip(a[rid],b[rid]):
            if x is not None:pd.testing.assert_frame_equal(x.iloc[:245],y.iloc[:245])
    pd.testing.assert_frame_equal(aa.iloc[:245],ba.iloc[:245])

def test_open_gap_rejection_and_structural_invalidation():
    s=Setup('A',1,100,3,1000000,99.5,1)
    rule=RULES['LIQ-REV-4-v1']
    assert fit_entry(s,102,20000,rule,MODES['base'])[1]=='GAP_TOO_LARGE'
    assert fit_entry(s,99.4,20000,rule,MODES['base'])[1]=='STRUCTURE_INVALID_AT_OPEN'

def test_fee_and_risk_cap_and_stress_independent():
    setup=Setup('A',1,100,4,1000000,None,1)
    base,reason=fit_entry(setup,100,20000,RULES['LIQ-MOM-7-v1'],MODES['base'])
    assert reason=='OK'
    entry,stop,target,qty,buy_fee,risk=base
    assert 0<risk<=100 and qty*entry<=4000 and buy_fee+qty*entry<=20000 and target is None
    stress,why=fit_entry(setup,100,20000,RULES['LIQ-MOM-7-v1'],MODES['stress'])
    assert why in ('OK','FEE_GATE')
    if stress:assert stress[0]>base[0] and stress[4]>base[4]
    assert fit_entry(Setup('A',1,100,0.2,1_000_000,None,1),100,20000,RULES['LIQ-MOM-7-v1'],MODES['base'])[1]=='FEE_GATE'

def test_stop_target_collision_and_open_gap():
    p=Position('A',0,1,100,95,110,10,1,50)
    assert decide_intraday_exit(p,94,111)==(95,'STOP_HIT',True)
    assert decide_open_exit(p,92,2,RULES['LIQ-REV-4-v1'])==(92,'GAP_THROUGH_STOP')
    assert decide_open_exit(p,112,2,RULES['LIQ-REV-4-v1'])==(110,'TARGET_GAP_CONSERVATIVE')
    assert decide_open_exit(p,112,5,RULES['LIQ-REV-4-v1'])==(112,'TIME_EXIT')

def test_no_signal_fills_on_same_bar_and_stop_target_ambiguity():
    f=pd.DataFrame({'open':[100,100,100,100,100,100,100],
                    'high':[200,130,102,102,102,102,102],
                    'low':[10,90,98,98,98,98,98],
                    'close':[100]*7,'volume':[1000000]*7})
    setup=Setup('A',0,100,4,1000000,96,1)
    r=simulate({'A':f},list(range(7)),{0:[setup]},RULES['LIQ-REV-4-v1'],MODES['base'],0)
    assert r['natural_exits']==1 and r['early_stop_exits']==1
    assert r['diagnostics']['ambiguous_stop_first']==1
    assert r['exit_reasons']=={'STOP_HIT':1}
    assert r['diagnostics'].get('ledger_violations',0)==0
    assert not r['development_screen_pass'] and not r['real_money_ready']
