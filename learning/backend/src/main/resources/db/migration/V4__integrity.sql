-- Suspicious activity review. Java detects flags with fixed, audited rules; the AI only triages
-- them for a human reviewer. Flags never change compliance, KPIs or IFCAM output.
CREATE TABLE IF NOT EXISTS integrity_flag (
  id               BIGSERIAL PRIMARY KEY,
  flag_key         TEXT UNIQUE NOT NULL,      -- rule + person + day or activity: stable across scans
  rule             TEXT NOT NULL,             -- BURST / TOO_FAST / NO_ACTIVITY / DAY_OVERLOAD
  person_id        BIGINT NOT NULL REFERENCES person(id),
  activity_date    DATE,
  summary          TEXT NOT NULL,             -- deterministic sentence written by Java
  evidence         JSONB NOT NULL,
  status           TEXT NOT NULL DEFAULT 'OPEN',  -- OPEN / IN_REVIEW / CONFIRMED / DISMISSED
  still_detected   BOOLEAN NOT NULL DEFAULT TRUE,
  first_detected_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  last_scan_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
  decided_by       TEXT,
  decided_at       TIMESTAMPTZ,
  decision_comment TEXT
);
CREATE INDEX IF NOT EXISTS ix_integrity_flag_person ON integrity_flag(person_id);
CREATE INDEX IF NOT EXISTS ix_integrity_flag_status ON integrity_flag(status);

-- The latest AI (or fallback) triage of one person's flags.
CREATE TABLE IF NOT EXISTS integrity_triage (
  person_id        BIGINT PRIMARY KEY REFERENCES person(id),
  flag_ids         TEXT NOT NULL,             -- the flags it covers, to tell when it is out of date
  engine           TEXT NOT NULL,             -- AI / FALLBACK
  fallback_reason  TEXT,
  risk_level       TEXT,                      -- LOW / MEDIUM / HIGH, null when not assessed
  summary          TEXT NOT NULL,
  benign_explanations JSONB NOT NULL,
  reviewer_questions  JSONB NOT NULL,
  model            TEXT,
  created_by       TEXT NOT NULL,
  created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS integrity_scan (
  id          BIGSERIAL PRIMARY KEY,
  scanned_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
  scanned_by  TEXT NOT NULL,
  result      JSONB NOT NULL
);
