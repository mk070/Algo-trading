"""Expose the persisted test-study flag without changing archived study records."""
import datetime as dt

from fastapi.testclient import TestClient

from app.main import app
from app.lab.models_lab import LabStudy


def test_study_metadata_distinguishes_rehearsal_from_current_and_preserves_capital(mem_db):
    for study_id, is_test, capital in (
        ("current", False, 20000),
        ("rehearsal", True, 20000),
        ("historical", False, 70500),
    ):
        mem_db.add(LabStudy(id=study_id, name=study_id, start_date=dt.date(2026, 12, 28),
                            capital=capital, strategies_json="[]", status="ACTIVE", is_test=is_test))
    mem_db.flush()
    client = TestClient(app)
    result = client.get("/api/lab/study")
    assert result.status_code == 200
    listed = {study["id"]: study for study in result.json()}
    assert listed["current"]["is_test"] is False
    assert listed["rehearsal"]["is_test"] is True
    assert listed["historical"]["capital"] == 70500
    assert listed["historical"]["legacy_capital"] is True
    for study_id, is_test in (("current", False), ("rehearsal", True)):
        detail = client.get(f"/api/lab/study/{study_id}")
        assert detail.status_code == 200
        assert detail.json()["is_test"] is is_test
        paper = client.get(f"/api/lab/study/{study_id}/paper")
        assert paper.status_code == 200
        assert paper.json()["study"]["is_test"] is is_test
    assert mem_db.query(LabStudy).count() == 3
    assert mem_db.query(LabStudy).filter_by(id="historical").one().capital == 70500
