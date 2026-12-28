-- Candidate isolated audit database. No market or account data.
CREATE TABLE IF NOT EXISTS dispatch_claim (
  slot_key TEXT PRIMARY KEY,
  intended_at TEXT NOT NULL,
  claimed_at TEXT NOT NULL,
  outcome TEXT NOT NULL CHECK(outcome IN (
    'CLAIMED', 'EXPIRED_AFTER_CLAIM', 'DISPATCH_UNKNOWN',
    'REJECTED_OR_UNKNOWN', 'ACCEPTED', 'ACCEPTED_UNLINKED'
  )),
  http_status INTEGER,
  workflow_run_id INTEGER
);
