import concurrent.futures
import copy
import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from app.db import get_db
from app.main import app
from app.models import SettingKV
from app.settings import settings
from app.api import routes_chart_drawings as api

URL = "/api/market/chart-drawings"
AUTH = {"Authorization": "Bearer isolated-drawing-test-token"}
SCOPE = {"instrument": "IN:NSE:RELIANCE", "basis": "provider_reported_ohlc@upstox", "scope": "1D"}
DRAW = {"id": "drawing-1", "type": "hline", "anchors": [{"time": "2026-12-22", "price": 123.45}],
        "style": {"color": "#AABBCC", "width": 2, "dash": "solid"}}

@pytest.fixture
def ctx(tmp_path, monkeypatch):
    # Dedicated disk-backed SQLite so concurrent requests have separate connections.
    engine = create_engine("sqlite:///" + str(tmp_path / "drawing_test.sqlite"),
                           connect_args={"check_same_thread": False, "timeout": 2})
    SettingKV.__table__.create(engine)
    factory = sessionmaker(bind=engine)
    def session():
        with factory() as db:
            yield db
    previous = app.dependency_overrides[get_db]
    app.dependency_overrides[get_db] = session
    monkeypatch.setattr(settings, "app_token", AUTH["Authorization"].split(" ", 1)[1])
    try:
        with factory() as db:
            db.add(SettingKV(key="strategy_override", value_json='{"untouched":true}'))
            db.commit()
        yield TestClient(app), factory
        with factory() as db:
            assert db.get(SettingKV, "strategy_override").value_json == '{"untouched":true}'
    finally:
        app.dependency_overrides[get_db] = previous
        engine.dispose()

def put(client, revision=0, drawings=None, params=None):
    return client.put(URL, params=params or SCOPE, headers=AUTH,
                      json={"schema_version": 1, "base_revision": revision,
                            "drawings": [DRAW] if drawings is None else drawings})

def get(client, params=None):
    return client.get(URL, params=params or SCOPE, headers=AUTH)

def test_auth_and_empty_read_do_not_write(ctx):
    client, factory = ctx
    assert client.get(URL, params=SCOPE).status_code == 401
    assert client.put(URL, params={**SCOPE, "token": AUTH["Authorization"]}, json={}).status_code == 401
    response = get(client)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "private, no-store"
    assert response.json()["revision"] == 0
    assert response.json()["drawings"] == []
    with factory() as db:
        assert db.query(SettingKV).count() == 1

def test_save_reopen_separation_conflict_retry_and_clear(ctx):
    client, factory = ctx
    first = put(client).json()
    assert first["revision"] == 1
    assert first == get(client).json()
    assert put(client).json() == first  # retry base 0 identical payload, no write
    for changes in ({"instrument": "IN:BSE:RELIANCE"}, {"instrument": "IN:NSE:TCS"},
                    {"basis": "provider_reported_ohlc@angelone"}, {"scope": "1W"}):
        assert get(client, {**SCOPE, **changes}).json()["revision"] == 0
    edited = {**DRAW, "anchors": [{"time": "2026-12-22", "price": 200}]}
    assert put(client, drawings=[edited]).status_code == 409
    assert put(client, 1, [edited]).json()["revision"] == 2
    cleared = put(client, 2, []).json()
    assert cleared["revision"] == 3 and cleared["drawings"] == []
    assert put(client, 2, []).json() == cleared
    assert put(client, 1, [DRAW]).status_code == 409
    assert get(client).json() == cleared
    with factory() as db:
        assert db.query(SettingKV).count() == 2

@pytest.mark.parametrize("mutator", [
    lambda d: d["anchors"][0].update(price=-1),
    lambda d: d["anchors"][0].update(time="2026-02-30"),
    lambda d: d["anchors"][0].update(time=1797900000),
    lambda d: d["anchors"][0].update(price="123"),
    lambda d: d["style"].update(color="url(bad)"),
    lambda d: d["style"].update(width=True),
    lambda d: d.update(type="trendline"),
    lambda d: d.update(type="text", text=" "),
    lambda d: d.update(text="x"*161),
    lambda d: d.update(raw_vendor_ohlc=[1,2,3]),
])
def test_invalid_documents(ctx, mutator):
    client, factory = ctx
    draw = copy.deepcopy(DRAW)
    mutator(draw)
    assert put(client, drawings=[draw]).status_code == 422
    with factory() as db:
        assert db.query(SettingKV).count() == 1

def test_invalid_scope_payload_budget_and_duplicate_keys(ctx):
    client, factory = ctx
    for params in ({"instrument":"RELIANCE"}, {"instrument":"US:NSE:RELIANCE"},
                   {"basis":"unknown"}, {"scope":"all"}, {"instrument":"IN:NSE_FO|123"}):
        assert get(client,{**SCOPE, **params}).status_code == 422
    assert put(client,drawings=[DRAW,DRAW]).status_code == 422
    assert put(client,drawings=[{**DRAW,"id":str(i)} for i in range(101)]).status_code == 422
    assert client.put(URL, params=SCOPE,headers=AUTH,content=b'x'*(api.MAX_REQUEST+1)).status_code == 413
    assert client.put(URL, params=SCOPE,headers=AUTH,content='{"schema_version":1,"schema_version":1,"base_revision":0,"drawings":[]}').status_code == 422
    assert client.put(URL, params=SCOPE,headers=AUTH,content='{"schema_version":1,"base_revision":0,"drawings":[{"price":NaN}]}').status_code == 422
    with factory() as db:
        assert db.query(SettingKV).count() == 1

def test_concurrent_revision_and_document_cap(ctx, monkeypatch):
    client, factory = ctx
    assert put(client).status_code == 200
    def edit(i):
        return put(client, 1, [{**DRAW,"text":str(i)}]).status_code
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(edit,[1,2])) == [200,409]
    monkeypatch.setattr(api, "MAX_DOCS", 2)
    def create(symbol):
        return put(client, params={**SCOPE,"instrument":"IN:NSE:"+symbol}).status_code
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(create,["TCS","INFY"])) == [200,409]
    with factory() as db:
        assert db.query(SettingKV).count() == 3
    assert get(client).json()["revision"] == 2

def test_corrupt_existing_document_is_never_overwritten(ctx):
    client, factory = ctx
    assert put(client).status_code == 200
    with factory() as db:
        row=db.query(SettingKV).filter(SettingKV.key.startswith(api.PREFIX)).one()
        row.value_json='{}'
        db.commit()
    assert get(client).status_code == 503
    assert put(client,1,[]).status_code == 503
    with factory() as db:
        assert db.query(SettingKV).filter(SettingKV.key.startswith(api.PREFIX)).one().value_json == '{}'

def test_document_byte_cap_and_strict_schema(ctx, monkeypatch):
    client, factory = ctx
    assert client.put(URL, params=SCOPE, headers=AUTH,
                      json={"schema_version": True, "base_revision": 0, "drawings": [DRAW]}).status_code == 422
    assert client.put(URL, params=SCOPE, headers=AUTH,
                      json={"schema_version": 1, "base_revision": False, "drawings": [DRAW]}).status_code == 422
    # One valid document can exceed its stored-byte limit due to envelope.
    monkeypatch.setattr(api, "MAX_BYTES", 300)
    assert put(client).status_code == 413
    assert get(client).json()["revision"] == 0
    with factory() as db:
        assert db.query(SettingKV).count() == 1

def test_option_scope_and_intraday_timestamp(ctx):
    client, factory = ctx
    params={"instrument":"IN:NSE_FO|12345","basis":"raw_option@upstox_option","scope":"5m"}
    draw={**DRAW,"anchors":[{"time":1797900000,"price":42.5}]}
    assert put(client,drawings=[draw],params=params).status_code == 200
    assert get(client,params).json()["drawings"][0]["anchors"] == draw["anchors"]
    assert get(client,{**params,"instrument":"IN:NSE_FO|12346"}).json()["revision"] == 0

@pytest.mark.parametrize("kind,prices", [("long_position",[100,90,120]),("short_position",[100,110,80])])
def test_visual_position_round_trip(ctx,kind,prices):
    client,factory=ctx
    draw={**DRAW,"type":kind,"anchors":[{"time":"2026-12-22","price":prices[0]},{"time":"2026-12-22","price":prices[1]},{"time":"2026-12-24","price":prices[2]}]}
    saved=put(client,drawings=[draw])
    assert saved.status_code==200 and get(client).json()["drawings"][0]["anchors"]==draw["anchors"]
    for bad in (list(reversed(draw["anchors"])),draw["anchors"][:2],[*draw["anchors"][:2],{**draw["anchors"][2],"time":"2026-12-21"}]):
        assert put(client,1,[{**draw,"anchors":bad}]).status_code==422
    with factory() as db:
        assert db.query(SettingKV).count()==2


def test_future_planning_anchors_use_existing_cloud_schema(ctx):
    client, _ = ctx
    position = {**DRAW, "type": "long_position", "anchors": [
        {"time": "2026-12-29", "price": 100.0},
        {"time": "2026-12-29", "price": 90.0},
        {"time": "2027-01-04", "price": 120.0},
    ]}
    saved = put(client, drawings=[position])
    assert saved.status_code == 200
    assert saved.json()["schema_version"] == 1
    assert get(client).json()["drawings"][0]["anchors"] == position["anchors"]
    intraday = {**DRAW, "type": "trendline", "anchors": [
        {"time": 1801021500, "price": 100.0}, {"time": 1801021800, "price": 110.0},
    ]}
    scope = {**SCOPE, "scope": "5m"}
    assert put(client, drawings=[intraday], params=scope).status_code == 200
    assert get(client, scope).json()["drawings"][0]["anchors"] == intraday["anchors"]


def test_path_variable_vertices_future_and_legacy_roundtrip(ctx):
    client, factory = ctx
    anchors = [
        {"time": "2026-12-29", "price": 100.0},
        {"time": "2027-01-04", "price": 110.123456},
        {"time": "2026-12-31", "price": 105.0},
        {"time": "2027-01-06", "price": 120.0},
    ]
    path = {**DRAW, "id": "path-1", "type": "path", "anchors": anchors, "locked": True}
    saved = put(client, drawings=[DRAW, path])
    assert saved.status_code == 200
    doc = saved.json()
    assert doc["schema_version"] == 1
    assert get(client).json() == doc
    assert doc["drawings"][1]["anchors"] == anchors
    assert doc["drawings"][1]["locked"] is True
    assert put(client, drawings=[DRAW, path]).json() == doc  # identical retry, no new revision
    cap = [{"time": anchors[i % 4]["time"], "price": 100.0+i} for i in range(api.MAX_PATH_POINTS)]
    for bad in ([anchors[0]], [anchors[0], anchors[0]], cap + [anchors[0]],
                [anchors[0], {"time": 1797900000, "price": 110.0}]):
        assert put(client, 1, [{**path, "anchors": bad}]).status_code == 422
    assert get(client).json() == doc
    assert put(client, 1, [DRAW, {**path, "anchors": cap}]).status_code == 200
    assert get(client).json()["drawings"][1]["anchors"] == cap
    with factory() as db:
        assert db.query(SettingKV).count() == 2


def test_path_intraday_scope_and_nonadjacent_repeat(ctx):
    client, _ = ctx
    params = {**SCOPE, "scope": "5m"}
    a = {"time": 1801021500, "price": 100.0}
    b = {"time": 1801021800, "price": 110.0}
    path = {**DRAW, "type": "path", "anchors": [a, b, a]}
    assert put(client, drawings=[path], params=params).status_code == 200
    assert get(client, params).json()["drawings"][0]["anchors"] == [a, b, a]
    assert put(client, 0, [path]).status_code == 422