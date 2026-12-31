"""Read-only research optimization; all model input and DB fixtures synthetic."""
import datetime as dt
from unittest.mock import Mock, patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from app.ai.agents.technical_research_agent import run_technical_research
from app.ai.orchestrator import _context_hash, _load_latest_signal
from app.ai.quota_guard import QuotaGuard
from app.ai.models import AiProviderUsage, AiResearchAssessment
from app.engine.ai_research_assistant import ai_research_assistant
from app.api.routes_paper_trading import get_ai_research_notes


def test_technical_local_no_provider_and_valid_levels_only():
    provider = Mock()
    active = dict(setup="VCP", state="VALID_SETUP", trigger=100, stop=95, target1=110)
    out = run_technical_research("TEST",provider, active)
    assert out.provider == "local_rules" and len(out.key_levels_explained)==3
    assert "100" not in out.plain_english_explanation
    for changes in (dict(state="EXPIRED"),dict(setup="NO_SETUP"),dict(stop=120),dict(valid_until="2020-01-01")):
        assert not run_technical_research("TEST",provider,{**active,**changes}).key_levels_explained
    provider.generate.assert_not_called()


def test_no_synthetic_thesis_or_trade_outcome():
    out=ai_research_assistant.analyze_candidate_thesis("ABSENT", "UNKNOWN", None, None,"UNKNOWN")
    assert out["analysis_source"]=="RULE_BASED_EVIDENCE" and not out["current_price"]
    assert not out["data_sources"] and "No affirmative" in out["bull_case"]["evidence"][0]
    assert "Trading above" not in str(out)
    missing=ai_research_assistant.post_trade_evaluation({"symbol":"TEST"},"UNKNOWN")
    assert missing["outcome"]=="OUTCOME_UNAVAILABLE" and missing["net_pnl"] is None
    losing=ai_research_assistant.post_trade_evaluation({"realized_pnl":-5,"total_costs":2},"UNKNOWN")
    assert losing["outcome"]=="LOSING_EXIT" and "causation" in losing["explanation"]
    assert get_ai_research_notes(None, Mock())["status"]=="INSUFFICIENT_DATA"


def test_context_hash_invalidates_when_evidence_or_market_changes():
    a=_context_hash("ABC","IN","technical",{"state":"EXPIRED"})
    assert a!=_context_hash("ABC","US","technical",{"state":"EXPIRED"})
    assert a!=_context_hash("ABC","IN","technical",{"state":"VALID_SETUP"})


def test_provider_429_blocks_later_requests_after_restart():
    engine=create_engine("sqlite:///:memory:")
    AiProviderUsage.__table__.create(engine)
    Session=sessionmaker(bind=engine)
    with patch("app.ai.quota_guard.flags") as flags,Session() as db:
        flags.ai_agents_enabled=True; flags.ai_gemini_enabled=True
        flags.ai_max_daily_requests=20; flags.ai_max_requests_per_minute=10; flags.agent_flag.return_value=True
        flags.all_agent_flags.return_value={"news_intelligence":True}; flags.ai_zero_cost_only=True; flags.ai_nvidia_research_enabled=False
        g=QuotaGuard(); assert g.check_and_consume("news_intelligence",db=db)
        g.record_outcome(success=False,error_code="HTTP_429",db=db);db.commit()
        h=QuotaGuard();assert h.get_status(db=db).quota_exhausted
        assert not h.check_and_consume("news_intelligence",db=db)


def test_gemini_at_most_one_http_attempt_and_real_system_instruction():
    from app.ai.gemini_adapter import GeminiAdapter
    adapter=GeminiAdapter(); adapter._api_key="mock-only"
    response=Mock(status_code=429,text="rate limit")
    with patch("app.ai.gemini_adapter.httpx.post",return_value=response) as req:
        assert not adapter.generate("untrusted headline",system="classification rules").success
        assert req.call_count==1
        payload=req.call_args.kwargs["json"]
        assert payload["systemInstruction"]["parts"][0]["text"]=="classification rules"
        assert payload["contents"][0]["parts"][0]["text"]=="untrusted headline"


def test_paper_notes_endpoint_reads_actual_symbol_and_market(isolated_db_session=None):
    from app.db import Base, get_db
    from app.main import app
    from app.models import Instrument
    from fastapi.testclient import TestClient
    engine=create_engine("sqlite://",connect_args={"check_same_thread":False},poolclass=__import__("sqlalchemy").pool.StaticPool)
    Base.metadata.create_all(engine); Session=sessionmaker(bind=engine)
    with Session.begin() as db:
        db.add(Instrument(symbol="TESTNOTE",market="IN",sector="Textiles",last_price=123.45))
        db.add(Instrument(symbol="TESTNOTE",market="US",sector="Software",last_price=999.99))
    def override():
        with Session() as db: yield db
    app.dependency_overrides[get_db]=override
    try:
        test=TestClient(app)
        got=test.get("/api/paper-trading/ai-notes?symbol=TESTNOTE.NS")
        assert got.status_code==200
        assert got.json()["current_price"]==123.45 and got.json()["sector"]=="Textiles"
        assert got.json()["analysis_source"]=="RULE_BASED_EVIDENCE"
        assert test.get("/api/paper-trading/ai-notes?symbol=UNKNOWN-TEST").json()["status"]=="INSUFFICIENT_DATA"
    finally:
        app.dependency_overrides.pop(get_db,None);engine.dispose()


def test_headline_only_never_returns_invented_number_or_company():
    from app.ai.agents.news_intelligence_agent import run_news_intelligence
    from app.ai.schemas import AIResponse
    provider=Mock();provider.provider_name="mock";provider.model_id="mock"
    provider.generate.return_value=AIResponse(success=True,content='{"event_category":"EARNINGS","sentiment":"POSITIVE","materiality":"HIGH","summary":"Revenue grew 99%","key_facts":["Revenue grew 99%"],"affected_companies":["WRONG"],"is_rumor":false}',model_id="mock",provider="mock",latency_sec=0.0)
    r=run_news_intelligence({"id":1,"symbol":"TEST","title":"TEST earnings release","source":"nse_rss","url":"https://example.test/filing"},provider)
    assert r.summary=="TEST earnings release" and r.key_facts==["TEST earnings release"]
    assert r.affected_companies==["TEST"] and r.requires_follow_up


def test_local_research_separate_dated_issuer_facts_without_score_or_external_ai(mem_db):
    from datetime import date
    from app.api.routes_plan import get_opportunity_dossier
    from app.models import Instrument, FundamentalSnapshot
    mem_db.add_all([
        Instrument(symbol="BAJFINANCE", market="IN", name="Bajaj Finance"),
        Instrument(symbol="BAJFINANCE", market="US", name="Unrelated fixture"),
    ])
    mem_db.flush()
    with patch("app.engine.india_fundamental_report.date", wraps=date) as clock, \
         patch("yfinance.Ticker", side_effect=AssertionError("No external fundamentals fetch")):
        clock.today.return_value = date(2026, 12, 31)
        india = get_opportunity_dossier("BAJFINANCE", "IN", mem_db)
        us = get_opportunity_dossier("BAJFINANCE", "US", mem_db)
    filing = india["ai_thesis"]["issuer_filing"]
    assert filing["period_end"] == "2026-09-30"
    assert filing["metrics"][0]["value"] == 24546.37
    assert india["ai_thesis"]["analysis_source"] == "RULE_BASED_EVIDENCE"
    assert india["fundamentals"] is None
    assert "Fundamental checklist unavailable" in str(india["ai_thesis"]["bear_case"])
    assert us["ai_thesis"]["issuer_filing"] is None
    assert mem_db.query(FundamentalSnapshot).count() == 0


def test_ai_cached_get_exposes_local_filing_without_external_research(mem_db):
    from datetime import date
    from app.api.routes_ai import get_research_assessment
    with patch("app.engine.india_fundamental_report.date", wraps=date) as clock, \
         patch("app.ai.orchestrator.run_full_research", side_effect=AssertionError("No AI call on GET")):
        clock.today.return_value = date(2026, 12, 31)
        local = get_research_assessment("SUNPHARMA", "IN", mem_db)
        other = get_research_assessment("SUNPHARMA", "US", mem_db)
    assert local["status"] == "NOT_ANALYZED" and local["market"] == "IN"
    assert local["issuer_filing"]["metrics"][0]["value"] == 16100.01
    assert other["issuer_filing"] is None
