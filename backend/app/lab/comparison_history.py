"""Bounded owner-local aggregate comparisons, never raw histories or a database.

Only called by the authenticated loopback comparison service. Integrity hashes
detect corruption, not a malicious owner rewriting the entire private report.
No automatic retention deletion: the bounded store refuses new saves at cap.
"""
from __future__ import annotations

import copy
import datetime as dt
import hashlib
import json
import math
import os
import re
import tempfile
from pathlib import Path

SCHEMA = 1
MAX_REPORTS = 64
MAX_BYTES = 256 * 1024
ID = re.compile(r"[0-9a-f]{32}\Z")
HASH = re.compile(r"[0-9a-f]{64}\Z")
STRATEGY = re.compile(r"S(?:0[1-9]|10)\Z")
REASON = re.compile(r"(?:base|stress):[A-Za-z0-9_]+:[A-Z_]+\Z")
JOB_KEYS = {"comparison_id","status","progress_pct","coverage","settings","rows",
            "top_three_eligible_ids","paper_only","independent_validation","warning","error"}
COVERAGE_KEYS = {"universe_symbols","qualified_symbols","incomplete_or_excluded_histories",
                 "unknown_current_qualification","source_scope","source_coverage_state",
                 "source_data_through_date","evaluation_start","evaluation_end",
                 "evaluation_sessions","warmup_sessions","warmup_start","history_role",
                 "coverage_validation","data_fingerprint"}
METRIC_KEYS = {"win_pct","closed_trades","net_pnl","profit_factor","max_drawdown_pct",
               "total_costs","natural_net_pnl","natural_profit_factor","terminal_marks",
               "mean_natural_r","rankable"}
ROW_KEYS = METRIC_KEYS | {"strategy_id","name","status","stress","qualification","reasons","rank"}


class HistoryError(ValueError):
    pass


def _canonical(value):
    return json.dumps(value,sort_keys=True,separators=(",",":"),ensure_ascii=False,
                      allow_nan=False).encode("utf-8")


def _unique_object(pairs):
    result={}
    for key,value in pairs:
        if key in result:
            raise HistoryError("Duplicate JSON key")
        result[key]=value
    return result


def _decode(raw):
    return json.loads(raw.decode("utf-8-sig"),object_pairs_hook=_unique_object,
                      parse_constant=lambda _: (_ for _ in ()).throw(HistoryError("Nonfinite JSON")))


def _number(value, *, nullable=False, lower=None, upper=None):
    if value is None:
        return nullable
    return (type(value) in (int,float) and math.isfinite(value)
            and (lower is None or value>=lower) and (upper is None or value<=upper))


def _count(value):
    return type(value) is int and value>=0


def _metrics(row):
    if not all(_count(row[k]) for k in ("closed_trades","terminal_marks")):
        return False
    if type(row["rankable"]) is not bool:
        return False
    natural=row["closed_trades"]
    if natural==0 and (row["win_pct"] is not None or row["rankable"]):
        return False
    if natural>0 and not _number(row["win_pct"],lower=0,upper=100):
        return False
    # PF, drawdown and R can legitimately be undefined for certain no-trade
    # or zero-loss cases. Finite rankable balances must be present.
    for key in ("net_pnl","natural_net_pnl","total_costs"):
        if not _number(row[key],lower=0 if key=="total_costs" else None):
            return False
    for key in ("profit_factor","natural_profit_factor","max_drawdown_pct","mean_natural_r"):
        if not _number(row[key],nullable=True,lower=None if key=="mean_natural_r" else 0):
            return False
    if row["rankable"] and any(row[k] is None for k in
            ("profit_factor","natural_profit_factor","max_drawdown_pct")):
        return False
    return True


class ComparisonHistory:
    def __init__(self,directory:Path,settings,rank,warning,target,*,max_reports=MAX_REPORTS):
        self.directory=Path(directory)
        self.settings=dict(settings)
        self.rank=rank
        self.warning=warning
        self.target=target
        self.max_reports=max_reports

    @staticmethod
    def safe_id(ident):
        return isinstance(ident,str) and ID.fullmatch(ident) is not None

    def _path(self,ident):
        if not self.safe_id(ident):
            raise HistoryError("Unsafe comparison ID")
        return self.directory / f"{ident}.json"

    def _read(self,path):
        if path.is_symlink() or not path.is_file():
            raise HistoryError("Report absent or not a regular local file")
        with path.open("rb") as stream:
            data=stream.read(MAX_BYTES+1)
        if len(data)>MAX_BYTES:
            raise HistoryError("Report too large")
        return data

    def validate(self,job,ident):
        if not self.safe_id(ident) or not isinstance(job,dict) or set(job)!=JOB_KEYS:
            raise HistoryError("Comparison schema mismatch")
        if (job["comparison_id"]!=ident or job["status"]!="COMPLETE"
                or type(job["progress_pct"]) is not int or job["progress_pct"]!=100
                or job["paper_only"] is not True or job["independent_validation"] is not False
                or job["error"] is not None or _canonical(job["settings"])!=_canonical(self.settings)
                or not isinstance(job["warning"],str) or len(job["warning"])>4096):
            raise HistoryError("Not a reconciled complete retrospective comparison")
        cov=job["coverage"]
        if not isinstance(cov,dict) or set(cov)!=COVERAGE_KEYS:
            raise HistoryError("Coverage schema mismatch")
        for field in ("universe_symbols","qualified_symbols","incomplete_or_excluded_histories",
                      "unknown_current_qualification","evaluation_sessions","warmup_sessions"):
            if not _count(cov[field]):
                raise HistoryError("Coverage count invalid")
        if (cov["universe_symbols"]<=0
                or cov["qualified_symbols"]!=cov["universe_symbols"]+cov["incomplete_or_excluded_histories"]
                or cov["evaluation_sessions"]<252 or cov["evaluation_sessions"]>1200
                or cov["warmup_sessions"]!=self.settings["warmup_sessions"]
                or cov["history_role"]!="CONSUMED_RETROSPECTIVE_ONLY"
                or cov["coverage_validation"]!="FULL_READ_ONLY_HASH_AND_CALENDAR"
                or not isinstance(cov["data_fingerprint"],str) or not HASH.fullmatch(cov["data_fingerprint"])
                or cov["source_coverage_state"]!="PARTIAL"
                or not isinstance(cov["source_scope"],str) or not 0<len(cov["source_scope"])<=160):
            raise HistoryError("Coverage proof invalid")
        warmup,start,end,through=(dt.date.fromisoformat(cov[key]) for key in
            ("warmup_start","evaluation_start","evaluation_end","source_data_through_date"))
        earliest=self.target.replace(year=self.target.year-self.settings["years"])
        if not(warmup<start<=end==through==self.target and earliest<=start<=earliest+dt.timedelta(days=14)):
            raise HistoryError("Comparison window mismatch")
        rows=job["rows"]
        if not isinstance(rows,list) or not 1<=len(rows)<=10:
            raise HistoryError("Missing comparison rows")
        seen=set()
        for row in rows:
            if not isinstance(row,dict) or set(row)!=ROW_KEYS:
                raise HistoryError("Row schema mismatch")
            sid=row["strategy_id"]
            stress=row["stress"]
            reasons=row["reasons"]
            if (not isinstance(sid,str) or not STRATEGY.fullmatch(sid) or sid in seen
                    or not isinstance(row["name"],str) or not 0<len(row["name"])<=160
                    or row["status"]!="COMPLETE" or not _metrics(row)
                    or not isinstance(stress,dict) or set(stress)!=METRIC_KEYS or not _metrics(stress)
                    or not isinstance(reasons,list) or len(reasons)>128
                    or not all(isinstance(r,str) and len(r)<=160 and REASON.fullmatch(r) for r in reasons)
                    or any(":ledger_math:" in r or ":portfolio_summary_reconciles:" in r for r in reasons)
                    or (row["rank"] is not None and (type(row["rank"]) is not int or row["rank"]<=0))):
                raise HistoryError("Unreconciled or invalid strategy row")
            seen.add(sid)
            if (row["qualification"]!=("BLOCKED" if reasons else "ELIGIBLE_HISTORICAL_SCREEN")
                    or (not reasons and not (row["rankable"] and stress["rankable"]))):
                raise HistoryError("Qualification mismatch")
        check=copy.deepcopy(rows)
        expected=self.rank(check)
        if (job["top_three_eligible_ids"]!=expected
                or [r["rank"] for r in rows]!=[r["rank"] for r in check]):
            raise HistoryError("Descriptive rank or shortlist mismatch")
        result=copy.deepcopy(job)
        result["warning"]=self.warning
        return result

    def get(self,ident):
        try:
            if self.directory.is_symlink():
                return None
            envelope=_decode(self._read(self._path(ident)))
            if (not isinstance(envelope,dict) or set(envelope)!={"schema","sha256","report"}
                    or type(envelope["schema"]) is not int or envelope["schema"]!=SCHEMA
                    or not isinstance(envelope["sha256"],str)
                    or hashlib.sha256(_canonical(envelope["report"])).hexdigest()!=envelope["sha256"]):
                return None
            return self.validate(envelope["report"],ident)
        except (OSError,ValueError,TypeError,KeyError,OverflowError,RecursionError):
            return None

    def save(self,job):
        ident=job.get("comparison_id")
        path=self._path(ident)
        report=self.validate(job,ident)
        payload=_canonical(report)
        data=_canonical({"schema":SCHEMA,"sha256":hashlib.sha256(payload).hexdigest(),"report":report})
        if len(data)>MAX_BYTES:
            raise HistoryError("Aggregate report exceeds storage limit")
        self.directory.mkdir(parents=True,exist_ok=True)
        if self.directory.is_symlink():
            raise HistoryError("History directory must not be a symlink")
        if path.exists() or path.is_symlink():
            if self.get(ident)==report:
                return
            raise HistoryError("Existing report is different or corrupt; no overwrite")
        # Refuse rather than deleting existing user reports. Bound both files
        # and bytes, and do not enumerate any raw or legacy research files.
        if sum(1 for p in self.directory.iterdir() if p.suffix==".json")>=self.max_reports:
            raise HistoryError("Local report limit reached")
        tmp=None
        try:
            with tempfile.NamedTemporaryFile(dir=self.directory,prefix=".report-",suffix=".tmp",delete=False) as stream:
                tmp=Path(stream.name)
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            # Same-file-system atomic no-clobber publish; Windows NTFS supports
            # hard links. Filesystems that do not support it fail closed.
            os.link(tmp,path)
        finally:
            if tmp is not None:
                tmp.unlink(missing_ok=True)

    def import_legacy(self,ident,expected_sha256):
        """Explicit owner-only migration of a known pre-envelope aggregate.

        The original file is never modified. No HTTP route, scans or automatic
        imports: caller chooses exact ID and independently recorded raw hash.
        """
        if not self.safe_id(ident) or not isinstance(expected_sha256,str) or not HASH.fullmatch(expected_sha256.lower()):
            raise HistoryError("Valid ID and independently recorded SHA-256 required")
        raw=self._read(self.directory.parent/f"compare_{ident}_aggregate.json")
        if hashlib.sha256(raw).hexdigest()!=expected_sha256.lower():
            raise HistoryError("Legacy aggregate hash mismatch")
        report=self.validate(_decode(raw),ident)
        self.save(report)
        return self.get(ident)
