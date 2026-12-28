import io
import hmac
from typing import Any, Dict, List, Optional
from fastapi import APIRouter, Depends, HTTPException, Query, Response, Request
from sqlalchemy.orm import Session

from app.db import get_db
from app.settings import settings
from app.engine.universe import universe_manager
from app.engine.corporate_actions import verify_corporate_action_adjustments_sample
from app.providers.manager import provider_manager
from app.providers.angelone_provider import AngelOneProvider

router = APIRouter(prefix="/universe", tags=["Universe"])


@router.get("/local-research-summary")
def get_local_research_summary(request: Request, response: Response):
    """Owner-authenticated local aggregate only; deliberately disabled when hosted."""
    env=(settings.env or "").strip().lower()
    if settings.is_production or env not in ("development","dev","test") or not request.client or request.client.host not in ("127.0.0.1","::1"):
        raise HTTPException(status_code=404,detail="Private local research summary is not available on this workspace")
    configured=(settings.app_token or "").strip()
    parts=request.headers.get("authorization","").split()
    if (not configured or configured=="demo-token-change-in-prod" or len(parts)!=2 or parts[0].lower()!="bearer"
            or not hmac.compare_digest(parts[1].encode(),configured.encode())):
        raise HTTPException(status_code=401,detail="Private local research summary requires the configured workspace token")
    response.headers["Cache-Control"]="private, no-store"
    from app.engine.local_research_summary import local_research_summary
    return local_research_summary()


@router.get("/coverage")
def get_universe_coverage(
    response: Response,
    market: str = Query("IN", pattern="^(IN|US)$"),
    limit: int = Query(100, ge=1, le=250),
    offset: int = Query(0, ge=0),
    status_filter: Optional[str] = Query(None, alias="status", max_length=80),
):
    """Read compact cached census only. No provider request or Neon session for NSE coverage."""
    response.headers["Cache-Control"] = "private, no-store"
    if market == "IN":
        from app.engine.nse_discovery_store import DiscoveryStore
        return DiscoveryStore().report(limit=limit, offset=offset, status_filter=status_filter)
    # Preserve the legacy, manually requested US coverage view without activating it.
    coverage = universe_manager.evaluate_coverage(market=market)
    items = coverage.get("items", [])
    if status_filter and status_filter != "ALL":
        items = [item for item in items if item["status"] == status_filter]
    coverage["items"] = items[offset:offset + limit]
    coverage["pagination"] = {"offset": offset, "limit": limit, "total_items": len(items)}
    return coverage


@router.get("/coverage/export-csv")
def export_universe_coverage_csv(
    market: str = Query("IN", pattern="^(IN|US)$"),
):
    """Private complete cached census; CSV is not limited to a displayed page."""
    if market == "IN":
        from app.engine.nse_discovery_store import DiscoveryStore
        coverage = DiscoveryStore().report(limit=None)
    else:
        coverage = universe_manager.evaluate_coverage(market=market)
    csv_str = universe_manager.generate_coverage_csv(coverage)
    return Response(
        content=csv_str,
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename=universe_coverage_{market.lower()}.csv",
                 "Cache-Control": "private, no-store"},
    )


@router.post("/refresh-master")
def refresh_scrip_master(
    market: str = Query("IN", pattern="^(IN|US)$"),
):
    """Triggers download of the latest official Angel One scrip master and refreshes local cache."""
    if market.upper() != "IN":
        return {"status": "SKIPPED", "detail": "Master refresh only applicable to IN (Angel One)"}
    ao = AngelOneProvider()
    ok = ao.refresh_instruments()
    if not ok:
        raise HTTPException(status_code=502, detail="Failed to download Angel One scrip master")
    return {"status": "SUCCESS", "detail": "Instrument master refreshed and cached locally"}


@router.get("/audit-splits")
def audit_split_adjustments(
    sample_symbols: Optional[str] = Query(None, description="Comma-separated symbols to audit"),
    db: Session = Depends(get_db),
):
    """Audits sample instruments for corporate action adjustment integrity, flagging unadjusted series."""
    syms = [s.strip().upper() for s in sample_symbols.split(",")] if sample_symbols else ["TATASTEEL", "RELIANCE", "NESTLEIND", "BAJAJFINSV", "EICHERMOT", "BEL", "BPCL"]
    from datetime import date, timedelta
    start = date(2020, 1, 1)
    end = date.today()
    bars_dict = provider_manager.get_daily_bars(syms, start, end, market="IN", db=db)
    audit_res = verify_corporate_action_adjustments_sample(bars_dict, sample_symbols=syms)
    return audit_res
