from app.lab import registry
from app.lab.models_lab import LabStrategy


def test_registry_initialization_and_metadata_only_update(mem_db, monkeypatch):
    row = {"id": "S99", "name": "Example", "description": "Original", "parameters": {"period": 7}, "enabled": True, "min_history_bars": 70}
    monkeypatch.setattr(registry, "load_registry_yaml", lambda: [row])
    assert registry.sync_registry_to_db(mem_db)["upserted"] == ["S99"]
    assert registry.sync_registry_to_db(mem_db)["skipped"] == ["S99"]
    old_hash = mem_db.get(LabStrategy, "S99").config_hash
    row.update(name="Updated", description="Revised", enabled=False, min_history_bars=100)
    assert registry.sync_registry_to_db(mem_db)["upserted"] == ["S99"]
    updated = mem_db.get(LabStrategy, "S99")
    assert (updated.name, updated.description, updated.enabled, updated.min_history_bars) == ("Updated", "Revised", False, 100)
    assert updated.config_hash == old_hash


def test_frozen_paper_universe_excludes_extra_scanner_symbols():
    import csv
    import json
    from app.engine import research_loader
    data = research_loader.DATA_DIR
    with (data / "universe" / "research_universe_v1.csv").open(encoding="utf-8-sig", newline="") as f:
        frozen = {row["symbol"] for row in csv.DictReader(f) if row.get("market", "").upper() == "IN" and row.get("instrument_type", "EQUITY") == "EQUITY"}
    manifest = json.loads((data / "research" / "research_snapshot_manifest.json").read_text(encoding="utf-8"))
    actual = set(research_loader.get_indian_paper_universe_symbols())
    assert actual == frozen.intersection(manifest["symbols"])
    assert len(actual) == 70
