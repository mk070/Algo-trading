'''Explicit hosted Swing evidence pilot on one existing chart socket.

No startup job, fill, exit, alert, scheduler or ledger write. Historical
sample only; not a market-wide or continuously monitored opportunity engine.
'''
from app.lab.swing_shadow import ShadowObserver, sample_plan, read_plan, now_utc, MAX_ROWS, MAX_SYMBOLS
from app.providers.chart_stream import hub
from app.settings import settings

PLAN_TIMEOUT_SECONDS=5
hosted_observer=ShadowObserver()

class SpareChartHub:
    '''Route bounded Swing observations below visible browsers and NIFTY pilot.'''
    def __init__(self, shared=hub):
        self.shared=shared
    def subscribe(self,symbol,market,key,loop,*,mode):
        return self.shared.subscribe_observation(symbol,market,key,loop,mode=mode)
    def unsubscribe(self,sub):
        self.shared.unsubscribe(sub)

def enabled():
    return bool(settings.is_production and settings.swing_hosted_observation_enabled
                and settings.lab_paper_enabled and not settings.forward_paper_trading_enabled)

def envelope(result, *, is_enabled):
    return {**result,"enabled":is_enabled,"paper_only":True,"observation_only":True,
            "mode":"EXPLICIT_HOSTED_BOUNDED_LTPC_SAMPLE",
            "process_local":True,"durable_coverage":False,"always_on":False,
            "entry_scans":False,"executable_depth":False,"continuity_proven":False,
            "candidate_validation":"NOT_EVALUATED","risk_validation":"NOT_EVALUATED",
            "quotes_are_historical_sample_records":True}

def scope(study_id):
    base={"study_id":study_id,"symbol_cap":MAX_SYMBOLS,"target_cap":MAX_ROWS,"symbols":[],"records":[]}
    if not enabled():return envelope({**base,"status":"DISABLED"},is_enabled=False)
    try:
        plan=read_plan(study_id,now_utc())
        return envelope({**base,"status":plan.status,"reason":plan.reason,
                         "session_date":plan.session_date,"data_through_date":plan.data_through_date,
                         "target_count":len(plan.targets),"excluded_count":plan.excluded_count,
                         "symbols":sorted({t.symbol for t in plan.targets})},is_enabled=True)
    except Exception:
        return envelope({**base,"status":"UNAVAILABLE","reason":"SCOPE_READ_UNAVAILABLE"},is_enabled=True)

def status(study_id):
    if not enabled():return envelope({"study_id":study_id,"status":"DISABLED","records":[]},is_enabled=False)
    return envelope(hosted_observer.status(study_id),is_enabled=True)

async def sample(study_id):
    if not enabled():return envelope({"status":"DISABLED","study_id":study_id,"records":[]},is_enabled=False)
    async def bounded(plan, *, clock):
        if not enabled():return {"status":"DISABLED","study_id":study_id,"records":[]}
        return await sample_plan(plan,clock=clock,stream_hub=SpareChartHub())
    result=await hosted_observer.sample(study_id,loader_timeout=PLAN_TIMEOUT_SECONDS,sampler=bounded)
    if not enabled():return envelope({"status":"DISABLED","study_id":study_id,"records":[]},is_enabled=False)
    return envelope(result,is_enabled=True)
