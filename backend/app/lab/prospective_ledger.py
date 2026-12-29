"""Opt-in synthetic-only prospective Swing event ledger. No runtime wiring.

Stores one explicitly new synthetic account in a private local SQLite sandbox.
No provider, broker, active EOD study, production DB or execution API. Every
successful mutation is a CAS-protected simulated event, not an actual order.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, fields
from datetime import date, datetime, timedelta
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3

from app.lab import prospective_policy as p
from app.settings import settings

MAX_EVENTS = 256
MAX_SNAPSHOT = 256 * 1024
HEX = re.compile(r"[0-9a-f]{32}\Z")
SAFE = re.compile(r"[A-Za-z0-9_-]{1,96}\Z")


class LedgerError(RuntimeError):
    pass


@dataclass(frozen=True)
class Config:
    study: str
    strategy: str
    revision: str
    config_hash: str
    capital: Decimal
    limits: p.Limits
    first_session: date
    exit_slippage: Decimal
    mode: str = "SYNTHETIC_RESEARCH_ONLY"


@dataclass(frozen=True)
class ExitCost:
    revision: str
    quantity: int
    execution_price: Decimal
    fee: Decimal


# Explicit typed serialization (no pickle/eval and no arbitrary class import).
_TYPES = {c.__name__: c for c in (Config, ExitCost, p.Setup, p.Session,
                                 p.Quote, p.Cost, p.Limits, p.Event, p.RiskObservation)}


def _pack(obj):
    if isinstance(obj,p.Status):
        return {"@status":obj.value}
    if isinstance(obj,Decimal):
        if not obj.is_finite():
            raise LedgerError("Nonfinite decimal")
        return {"@d":str(obj)}
    if isinstance(obj,datetime):
        if not p._time_valid(obj):
            raise LedgerError("Naive timestamp")
        return {"@t":obj.isoformat()}
    if isinstance(obj,date):
        return {"@date":obj.isoformat()}
    if isinstance(obj,timedelta):
        return {"@delta":[obj.days,obj.seconds,obj.microseconds]}
    if type(obj) in _TYPES.values():
        return {"@type":type(obj).__name__,"fields":{f.name:_pack(getattr(obj,f.name)) for f in fields(obj)}}
    if isinstance(obj,tuple):
        return {"@tuple":[_pack(v) for v in obj]}
    if isinstance(obj,list):
        return [_pack(v) for v in obj]
    if isinstance(obj,dict):
        if not all(isinstance(k,str) and not k.startswith("@") for k in obj):
            raise LedgerError("Unsafe object field")
        return {k:_pack(v) for k,v in obj.items()}
    if obj is None or type(obj) in (str,int,bool):
        return obj
    raise LedgerError("Unsupported evidence type")


def _unpack(obj):
    if isinstance(obj,list):
        return [_unpack(v) for v in obj]
    if not isinstance(obj,dict):
        return obj
    if set(obj)=={"@status"}:
        return p.Status(obj["@status"])
    if set(obj)=={"@d"}:
        value=Decimal(obj["@d"])
        if not value.is_finite():
            raise LedgerError("Nonfinite decimal")
        return value
    if set(obj)=={"@t"}:
        value=datetime.fromisoformat(obj["@t"])
        if not p._time_valid(value):
            raise LedgerError("Naive timestamp")
        return value
    if set(obj)=={"@date"}:
        return date.fromisoformat(obj["@date"])
    if set(obj)=={"@delta"}:
        days,seconds,micros=obj["@delta"]
        return timedelta(days=days,seconds=seconds,microseconds=micros)
    if set(obj)=={"@tuple"}:
        return tuple(_unpack(v) for v in obj["@tuple"])
    if set(obj)=={"@type","fields"}:
        cls=_TYPES[obj["@type"]]
        return cls(**{k:_unpack(v) for k,v in obj["fields"].items()})
    if any(k.startswith("@") for k in obj):
        raise LedgerError("Unknown evidence encoding")
    return {k:_unpack(v) for k,v in obj.items()}


def _encode(obj):
    return json.dumps(_pack(obj),sort_keys=True,separators=(",",":"),allow_nan=False)


def _decode(raw):
    if len(raw.encode("utf-8"))>MAX_SNAPSHOT:
        raise LedgerError("Stored event too large")
    data=_unpack(json.loads(raw))
    if _encode(data)!=raw:
        raise LedgerError("Noncanonical stored evidence")
    return data


def _hash(raw):
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _validate_config(c):
    if (not isinstance(c,Config) or c.mode!="SYNTHETIC_RESEARCH_ONLY"
            or not isinstance(c.study,str) or not c.study.startswith("synthetic-")
            or not SAFE.fullmatch(c.study) or not c.strategy or not c.revision or not c.config_hash
            or type(c.first_session) is not date or c.first_session<=date(2027,1,1)
            or not p._money(c.capital,c.exit_slippage) or c.capital<=0
            or not isinstance(c.limits,p.Limits)):
        raise LedgerError("Only a new independent synthetic study is allowed")
    l=c.limits
    if (type(l.max_positions) is not int or not 1<=l.max_positions<=5
            or not p._money(l.max_trade_risk,l.max_total_risk,l.max_notional,
                           l.max_fee_fraction_of_risk,l.max_spread_fraction,l.entry_slippage)
            or not 0<l.max_trade_risk<=c.capital or not 0<l.max_total_risk<=c.capital
            or not 0<l.max_notional<=c.capital or not 0<=l.max_fee_fraction_of_risk<=1
            or not 0<=l.max_spread_fraction<=1
            or not timedelta(0)<l.max_age<=timedelta(seconds=60) or not l.cost_revision):
        raise LedgerError("Invalid frozen synthetic limits")


def _initial(config):
    return dict(cash=config.capital,realized=p.ZERO,paused=False,orders={},positions={},
                exits={},used_quotes={},watermarks={},last_time=None)


def _reconcile(state,config):
    """Check account derivation from authoritative entry/exit evidence."""
    if set(state)!=set(_initial(config)):
        raise LedgerError("Unexpected account state")
    orders=state["orders"]; positions=state["positions"]; exits=state["exits"]
    if type(state["paused"]) is not bool or not p._money(state["cash"]):
        raise LedgerError("Invalid cash or pause state")
    if set(positions)&set(exits) or not (set(positions)|set(exits))<=set(orders):
        raise LedgerError("Position/exit lineage mismatch")
    expected_cash=config.capital; realized=p.ZERO; open_risk=p.ZERO; instruments=[]
    for key,event in orders.items():
        if (not isinstance(event,p.Event) or event.setup.order_key!=key
                or (event.setup.study,event.setup.strategy,event.setup.revision,event.setup.config_hash)
                !=(config.study,config.strategy,config.revision,config.config_hash)):
            raise LedgerError("Order lineage mismatch")
        if event.status==p.Status.FILLED:
            if key not in positions and key not in exits:
                raise LedgerError("Fill without position or exit")
            if (not p._money(event.fill_price,event.entry_fee,event.risk) or event.quantity<=0
                    or event.quote_evidence is None or event.cost_evidence is None):
                raise LedgerError("Fill proof unavailable")
            basis=event.fill_price*event.quantity+event.entry_fee
            expected_cash-=basis
            if key in positions:
                if positions[key].instrument!=event.setup.instrument:
                    raise LedgerError("Open risk observation identity mismatch")
                instruments.append(event.setup.instrument)
                open_risk+=event.risk
            else:
                exit=exits[key]
                if (not p._money(exit["price"],exit["fee"]) or exit["qty"]!=event.quantity
                        or exit["quote"].instrument!=event.setup.instrument
                        or exit["proceeds"]!=exit["price"]*event.quantity-exit["fee"]
                        or exit["pnl"]!=exit["proceeds"]-basis):
                    raise LedgerError("Exit reconciliation mismatch")
                expected_cash+=exit["proceeds"]; realized+=exit["pnl"]
        elif key in positions or key in exits:
            raise LedgerError("Position without fill")
    if (state["cash"]!=expected_cash or state["realized"]!=realized
            or len(instruments)!=len(set(instruments)) or len(instruments)>config.limits.max_positions
            or open_risk>config.limits.max_total_risk):
        raise LedgerError("Cash/risk reconciliation mismatch")


class Ledger:
    """Explicit local create/open, one synthetic account, bounded event chain."""
    def __init__(self,path,config,*,private_root,allow_synthetic=False,create=False):
        if (allow_synthetic is not True or settings.is_production
                or (settings.env or "").lower() not in ("dev","development","test")):
            raise LedgerError("Synthetic local development opt-in required")
        _validate_config(config)
        root=Path(private_root).resolve(strict=True)
        candidate=Path(path)
        if (candidate.is_symlink() or not root.is_dir() or candidate.resolve().parent!=root
                or candidate.suffix!=".sqlite3" or not candidate.name.startswith("synthetic-")):
            raise LedgerError("Explicit private synthetic ledger sandbox required")
        self.path=candidate.resolve()
        self.config=config
        self.config_raw=_encode(config)
        self.genesis=_hash(self.config_raw)
        if create:
            # Never truncate, overwrite or create in a shared production path.
            fd=os.open(self.path,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
            os.close(fd)
            with self._connect() as db:
                db.executescript("""
                CREATE TABLE metadata (id INTEGER PRIMARY KEY CHECK(id=1), config TEXT NOT NULL, genesis TEXT NOT NULL, head_version INTEGER NOT NULL, head_hash TEXT NOT NULL);
                CREATE TABLE events (seq INTEGER PRIMARY KEY, command_id TEXT NOT NULL UNIQUE,
                    request TEXT NOT NULL, snapshot TEXT NOT NULL, receipt TEXT NOT NULL,
                    prior_hash TEXT NOT NULL, event_hash TEXT NOT NULL);
                """)
                db.execute("INSERT INTO metadata VALUES(1,?,?,0,?)",(self.config_raw,self.genesis,self.genesis))
        self.read()

    @contextmanager
    def _connect(self):
        if not self.path.is_file() or self.path.is_symlink():
            raise LedgerError("Ledger missing or not regular")
        db=sqlite3.connect(self.path.as_uri()+"?mode=rw",uri=True,timeout=5)
        try:
            db.execute("PRAGMA trusted_schema=OFF")
            with db:
                yield db
        finally:
            db.close()

    def _load(self,db):
        if db.execute("PRAGMA quick_check").fetchone()!=("ok",):
            raise LedgerError("Corrupt database")
        metadata=db.execute("SELECT config,genesis,head_version,head_hash FROM metadata").fetchall()
        if len(metadata)!=1 or metadata[0][:2]!=(self.config_raw,self.genesis):
            raise LedgerError("Frozen settings/genesis mismatch")
        tables=db.execute("SELECT type,name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' ORDER BY type,name").fetchall()
        if tables!=[("table","events"),("table","metadata")]:
            raise LedgerError("Unexpected ledger schema objects")
        if db.execute("SELECT count(*) FROM events").fetchone()[0]>MAX_EVENTS:
            raise LedgerError("Event bound exceeded")
        state=_initial(self.config); prior=self.genesis; version=0
        for seq,command,req,snap,receipt,previous,digest in db.execute(
                "SELECT seq,command_id,request,snapshot,receipt,prior_hash,event_hash FROM events ORDER BY seq"):
            if (seq!=version+1 or not HEX.fullmatch(command) or previous!=prior
                    or digest!=_hash(_encode([seq,command,req,snap,receipt,prior]))):
                raise LedgerError("Broken event chain")
            previous_time=state["last_time"]
            request=_decode(req); state=_decode(snap); rec=_decode(receipt)
            if (state["last_time"]!=request["now"] or request["expected_version"]!=seq-1
                    or (previous_time is not None and state["last_time"]<previous_time)):
                raise LedgerError("Persisted decision watermark mismatch")
            if rec["version"]!=seq or rec["mode"]!=self.config.mode:
                raise LedgerError("Receipt version mismatch")
            _reconcile(state,self.config)
            prior=digest; version=seq
        if metadata[0][2:]!=(version,prior):
            raise LedgerError("Persisted ledger head mismatch")
        return version,state,prior

    def read(self):
        try:
            with self._connect() as db:
                db.execute("BEGIN")
                version,state,_=self._load(db)
                return version,state
        except (sqlite3.Error,ValueError,TypeError,KeyError,ArithmeticError) as exc:
            raise LedgerError("Ledger verification failed") from exc

    def _apply(self,command_id,expected_version,now,kind,evidence,transition):
        if (not isinstance(command_id,str) or not HEX.fullmatch(command_id)
                or type(expected_version) is not int or expected_version<0 or not p._time_valid(now)):
            raise LedgerError("Invalid command/CAS/decision time")
        request=_encode(dict(kind=kind,expected_version=expected_version,now=now,evidence=evidence))
        if len(request.encode("utf-8"))>MAX_SNAPSHOT:
            raise LedgerError("Command evidence too large")
        try:
            with self._connect() as db:
                db.execute("BEGIN IMMEDIATE")
                version,state,prior=self._load(db)
                existing=db.execute("SELECT request,receipt FROM events WHERE command_id=?",(command_id,)).fetchone()
                if existing:
                    if existing[0]!=request:
                        raise LedgerError("Command ID collision")
                    return _decode(existing[1])
                if version!=expected_version:
                    raise LedgerError("Stale account/event version")
                if version>=MAX_EVENTS:
                    raise LedgerError("Bounded synthetic ledger full")
                if state["last_time"] is not None and now<state["last_time"]:
                    raise LedgerError("Backdated decision")
                reason=transition(state)
                state["last_time"]=now
                _reconcile(state,self.config)
                snapshot=_encode(state)
                if len(snapshot.encode("utf-8"))>MAX_SNAPSHOT:
                    raise LedgerError("Bounded synthetic snapshot full")
                receipt=dict(version=version+1,reason=reason,mode=self.config.mode)
                encoded=_encode(receipt)
                event_hash=_hash(_encode([version+1,command_id,request,snapshot,encoded,prior]))
                db.execute("INSERT INTO events VALUES(?,?,?,?,?,?,?)",
                           (version+1,command_id,request,snapshot,encoded,prior,event_hash))
                updated=db.execute("UPDATE metadata SET head_version=?,head_hash=? WHERE id=1 AND head_version=? AND head_hash=?",
                                   (version+1,event_hash,version,prior))
                if updated.rowcount!=1:
                    raise LedgerError("Ledger head CAS failed")
                return receipt
        except (sqlite3.Error,ValueError,TypeError,KeyError,ArithmeticError) as exc:
            raise LedgerError("Ledger transition verification failed") from exc

    def publish(self,command,version,setup,session,now):
        def transition(state):
            c=self.config
            if (not isinstance(setup,p.Setup) or (setup.study,setup.strategy,setup.revision,setup.config_hash)
                    !=(c.study,c.strategy,c.revision,c.config_hash)
                    or setup.expected_session<c.first_session or setup.published_at!=now
                    or not setup.order_key or not setup.instrument.startswith("NSE_EQ|SYNTHETIC_")
                    or not setup.candle_manifest_hash
                    or not isinstance(session,p.Session) or not session.calendar_revision.startswith("SYNTHETIC_")
                    or not p._calendar(setup,session)
                    or not p._money(setup.stop) or setup.stop<=0):
                raise LedgerError("Unverified/nonprospective published setup")
            if setup.order_key in state["orders"]:
                raise LedgerError("Published order already exists")
            state["orders"][setup.order_key]=p.Event(setup,session_evidence=session)
            return "SYNTHETIC_SETUP_PUBLISHED"
        return self._apply(command,version,now,"PUBLISH",dict(setup=setup,session=session),transition)

    def pause(self,command,version,paused,now):
        def transition(state):
            if type(paused) is not bool:
                raise LedgerError("Invalid pause")
            state["paused"]=paused
            return "ENTRIES_PAUSED" if paused else "ENTRIES_RESUMED"
        return self._apply(command,version,now,"PAUSE",dict(paused=paused),transition)

    def _new_quote(self,state,quote):
        if not isinstance(quote,p.Quote):
            return
        if not quote.source.startswith("SYNTHETIC_"):
            raise LedgerError("Only synthetic quote evidence is permitted")
        identity=_hash(_encode([quote.source,quote.quote_id]))
        if identity in state["used_quotes"]:
            raise LedgerError("Quote identity already consumed")
        if (quote.instrument in state["watermarks"]
                and quote.timestamp<=state["watermarks"][quote.instrument]):
            raise LedgerError("Quote watermark not monotonic")
        # Claim even rejected samples: a later altered payload cannot reuse this source ID.
        state["used_quotes"][identity]=dict(timestamp=quote.timestamp,evidence_hash=_hash(_encode(quote)))

    def _record_quote(self,state,quote):
        state["watermarks"][quote.instrument]=quote.timestamp

    def entry(self,command,version,setup,session,quote,cost,now):
        def transition(state):
            current=state["orders"].get(setup.order_key)
            if current is None or current.setup!=setup or current.session_evidence!=session:
                raise LedgerError("Exact persisted setup and calendar required")
            if current.status==p.Status.PENDING:
                self._new_quote(state,quote)
            c=self.config
            risk=sum((state["orders"][k].risk for k in state["positions"]),p.ZERO)
            instruments=tuple(state["orders"][k].setup.instrument for k in state["positions"])
            account=p.Account(c.study,c.strategy,c.config_hash,str(version),now,state["cash"],
                              c.capital+state["realized"],p.ZERO,risk,instruments,True,True,state["paused"])
            result=p.evaluate_entry(current,setup,session,quote,account,c.limits,cost,now)
            if result.changed:
                state["orders"][setup.order_key]=result.event
                if result.event.watermark!=current.watermark:
                    self._record_quote(state,quote)
                if result.event.status==p.Status.FILLED:
                    state["cash"]-=result.event.fill_price*result.event.quantity+result.event.entry_fee
                    state["positions"][setup.order_key]=p.RiskObservation(setup.instrument,
                        watermark=result.event.watermark,decision_at=now)
                    return "SYNTHETIC_ENTRY_RECORDED"
            return result.reason
        return self._apply(command,version,now,"ENTRY",dict(setup=setup,session=session,quote=quote,cost=cost),transition)

    def review(self,command,version,key,session,quote,now):
        def transition(state):
            if key not in state["positions"]:
                raise LedgerError("No matching open position")
            current=state["positions"][key]; self._new_quote(state,quote)
            if session is not None and (not isinstance(session,p.Session) or not session.calendar_revision.startswith("SYNTHETIC_")):
                raise LedgerError("Only synthetic calendar evidence is permitted")
            event=state["orders"][key]; limits=self.config.limits
            updated=p.observe_open_risk(current,quote,now,session=session,stop=event.setup.stop,
                    max_age=limits.max_age,max_spread_fraction=limits.max_spread_fraction)
            state["positions"][key]=updated
            if updated.watermark!=current.watermark:
                self._record_quote(state,quote)
            return updated.status
        return self._apply(command,version,now,"RISK_REVIEW",dict(key=key,session=session,quote=quote),transition)

    def exit_stop(self,command,version,key,session,quote,cost,now):
        """Distinct fresh executable stop quote, not review/LTP or fabricated time exit."""
        def transition(state):
            if key not in state["positions"]:
                raise LedgerError("No matching open position")
            event=state["orders"][key]; limits=self.config.limits
            self._new_quote(state,quote)
            if (not isinstance(session,p.Session) or session.verified is not True or not session.calendar_revision.startswith("SYNTHETIC_")
                    or not p._time_valid(session.opens,session.closes) or session.date!=now.astimezone(p.IST).date()
                    or not session.opens<=now<session.closes
                    or not p._quote_ok(quote,event.setup.instrument,now,limits.max_age,limits.max_spread_fraction)
                    or not session.opens<=quote.timestamp<=now<session.closes
                    or quote.timestamp<=event.quote_evidence.timestamp):
                return "EXIT_UNVERIFIED_NO_FILL"
            # A certified book sample advances the watermark even if execution fails.
            self._record_quote(state,quote)
            if (quote.bid>event.setup.stop or quote.bid_quantity<event.quantity or not isinstance(cost,ExitCost)
                    or cost.revision!=limits.cost_revision or cost.quantity!=event.quantity
                    or not p._money(cost.execution_price,cost.fee) or cost.fee<=0
                    or cost.execution_price!=quote.bid-self.config.exit_slippage or cost.execution_price<=0):
                return "EXIT_UNVERIFIED_NO_FILL"
            proceeds=cost.execution_price*event.quantity-cost.fee
            if proceeds<0:
                return "EXIT_COST_INVALID_NO_FILL"
            basis=event.fill_price*event.quantity+event.entry_fee
            state["exits"][key]=dict(price=cost.execution_price,fee=cost.fee,qty=event.quantity,
                   proceeds=proceeds,pnl=proceeds-basis,quote=quote,session=session,cost=cost,time=now)
            state["cash"]+=proceeds; state["realized"]+=proceeds-basis
            del state["positions"][key]
            return "SYNTHETIC_STOP_EXIT_RECORDED"
        return self._apply(command,version,now,"STOP_EXIT",dict(key=key,session=session,quote=quote,cost=cost),transition)
