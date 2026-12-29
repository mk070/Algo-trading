"""Private local Swing Backtest comparison endpoints; no study writes."""
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from app.paper_monitor import require_monitor_owner
from app.settings import settings
from app.lab import comparison

router = APIRouter(prefix="/compare",tags=["Private Swing comparison"],
                   dependencies=[Depends(require_monitor_owner)])
StrategyID = Annotated[str,StringConstraints(strict=True,pattern=r"^S(?:0[1-9]|10)$")]


class CompareRequest(BaseModel):
    model_config=ConfigDict(extra="forbid")
    strategy_ids: list[StrategyID] = Field(min_length=1,max_length=comparison.MAX_STRATEGIES)

    @field_validator("strategy_ids")
    @classmethod
    def unique(cls,values):
        if len(values)!=len(set(values)):
            raise ValueError("Select each strategy once.")
        return values


def _local(request):
    env=(settings.env or "").strip().lower()
    return (not settings.is_production and env in ("development","dev","test")
            and request.client is not None and request.client.host in ("127.0.0.1","::1"))


def _require_local(request):
    if not _local(request):
        raise HTTPException(status_code=404,detail="Private local three-year comparison is unavailable here.",
                            headers={"Cache-Control":"private, no-store"})


@router.get("/availability")
def availability(request:Request,response:Response):
    response.headers["Cache-Control"]="private, no-store"
    if not _local(request):
        return {"available":False,"status":"UNAVAILABLE","coverage":None,
                "settings":dict(comparison.SETTINGS),"strategy_ids":[],
                "reason":"Three-year verified private candle cache is available only on the owner's local workspace; no hosted raw-data upload.",
                "paper_only":True,"independent_validation":False,"warning":comparison.WARNING}
    return comparison.availability()


@router.post("",status_code=202)
def submit(req:CompareRequest,request:Request,response:Response):
    _require_local(request)
    response.headers["Cache-Control"]="private, no-store"
    try:
        return comparison.comparisons.submit(req.strategy_ids)
    except comparison.ComparisonBusy as exc:
        raise HTTPException(status_code=409,detail=str(exc),headers={"Cache-Control":"private, no-store"}) from exc
    except comparison.ComparisonUnavailable as exc:
        raise HTTPException(status_code=409,detail=str(exc),headers={"Cache-Control":"private, no-store"}) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422,detail=str(exc),headers={"Cache-Control":"private, no-store"}) from exc


@router.get("/{ident}")
def get(ident:str,request:Request,response:Response):
    _require_local(request)
    response.headers["Cache-Control"]="private, no-store"
    result=comparison.comparisons.get(ident)
    if result is None:
        raise HTTPException(status_code=404,detail="Comparison not found, incomplete, or local saved evidence failed integrity validation.",
                            headers={"Cache-Control":"private, no-store"})
    return result