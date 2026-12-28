-- Separate shadow audit store; no market payload, provider/broker identity, token or dispatch claim.
CREATE TABLE IF NOT EXISTS shadow_timing (
  slot_key TEXT PRIMARY KEY,
  kind TEXT NOT NULL CHECK(kind IN ('fno', 'swing')),
  intended_at TEXT NOT NULL,
  first_received_at TEXT NOT NULL,
  last_received_at TEXT NOT NULL,
  receipts INTEGER NOT NULL CHECK(receipts > 0),
  early_receipts INTEGER NOT NULL CHECK(early_receipts >= 0),
  on_time_receipts INTEGER NOT NULL CHECK(on_time_receipts >= 0),
  late_receipts INTEGER NOT NULL CHECK(late_receipts >= 0),
  CHECK(receipts = early_receipts + on_time_receipts + late_receipts)
);
