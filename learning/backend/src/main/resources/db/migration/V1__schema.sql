-- Learnova Hub schema — all tables per CLAUDE.md §6
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE import_run (
  id             BIGSERIAL PRIMARY KEY,
  file_name      TEXT NOT NULL,
  started_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
  finished_at    TIMESTAMPTZ,
  record_count   INT,
  status         TEXT NOT NULL DEFAULT 'running'
);

CREATE TABLE raw_row (
  id             BIGSERIAL PRIMARY KEY,
  import_run_id  BIGINT REFERENCES import_run(id),
  file_name      TEXT NOT NULL,
  row_number     INT NOT NULL,
  natural_key    TEXT NOT NULL,
  payload        JSONB NOT NULL,
  UNIQUE (file_name, natural_key)
);
CREATE INDEX ix_raw_row_import ON raw_row(import_run_id);

CREATE TABLE diagnostic (
  id             BIGSERIAL PRIMARY KEY,
  import_run_id  BIGINT,
  file_name      TEXT,
  row_number     INT,
  severity       TEXT NOT NULL,       -- info/warn/error
  code           TEXT NOT NULL,
  message        TEXT NOT NULL,
  details        JSONB,
  created_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX ix_diag_code ON diagnostic(code);

CREATE TABLE person (
  id                   BIGSERIAL PRIMARY KEY,
  learnova_code             TEXT UNIQUE NOT NULL,  -- K… or X…
  full_name            TEXT NOT NULL,
  email_learnova            TEXT UNIQUE NOT NULL,
  email                TEXT,
  client_email         TEXT,
  employee_type        TEXT,                  -- Internal / External
  business_unit        TEXT,                  -- primary BU (null for Unresolved)
  other_bu             TEXT,
  role                 TEXT,
  job_title            TEXT,
  gender               TEXT,
  born_on              DATE,
  entry_date           DATE,
  internalization_date DATE,
  leave_date           DATE,
  manager_email        TEXT,
  is_active            BOOLEAN NOT NULL,
  is_invited           BOOLEAN,
  source_row           INT
);
CREATE INDEX ix_person_bu ON person(business_unit);
CREATE INDEX ix_person_mgr ON person(manager_email);
CREATE INDEX ix_person_active ON person(is_active);

CREATE TABLE email_alias (
  id          BIGSERIAL PRIMARY KEY,
  person_id   BIGINT NOT NULL REFERENCES person(id),
  email       TEXT NOT NULL,
  source      TEXT NOT NULL,       -- hr / history / movement
  UNIQUE (email, source)
);

CREATE TABLE movement_applied (
  movement_id    TEXT PRIMARY KEY,
  effective_date DATE NOT NULL,
  scenario       TEXT NOT NULL,
  applied_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE course (
  id               BIGSERIAL PRIMARY KEY,
  course_id        TEXT UNIQUE NOT NULL,
  title            TEXT NOT NULL,
  description      TEXT,
  category         TEXT,
  provider         TEXT,
  provider_content_id TEXT,
  url              TEXT,
  duration_hours   NUMERIC(10,4),
  cost_eur         NUMERIC(14,2),
  active           BOOLEAN NOT NULL DEFAULT TRUE,
  embedding        vector(1536)
);
CREATE INDEX ix_course_provider ON course(provider);

CREATE TABLE learning_activity (
  id                   BIGSERIAL PRIMARY KEY,
  source               TEXT NOT NULL,       -- IFCAM / LinkedIn / Pluralsight / Supplementary
  source_natural_key   TEXT UNIQUE NOT NULL,
  person_id            BIGINT REFERENCES person(id),
  person_email         TEXT,
  course_id            TEXT,
  activity_date        DATE,
  started_at           TIMESTAMPTZ,
  last_access_at       TIMESTAMPTZ,
  completed_at         TIMESTAMPTZ,
  progress_pct         NUMERIC(6,2),
  success              BOOLEAN,
  observed_hours       NUMERIC(10,4),
  request_id           TEXT,
  payload              JSONB
);
CREATE INDEX ix_la_person ON learning_activity(person_id);
CREATE INDEX ix_la_course ON learning_activity(course_id);
CREATE INDEX ix_la_date   ON learning_activity(activity_date);

CREATE TABLE assignment (
  id             BIGSERIAL PRIMARY KEY,
  assignment_uid TEXT UNIQUE NOT NULL,
  person_id      BIGINT NOT NULL REFERENCES person(id),
  course_id      TEXT NOT NULL,
  mandatory      BOOLEAN NOT NULL,
  assigned_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
  target_date    DATE,
  source         TEXT,
  status         TEXT NOT NULL DEFAULT 'Active'
);
CREATE INDEX ix_assign_person ON assignment(person_id);

CREATE TABLE obligation_state (
  person_id      BIGINT NOT NULL REFERENCES person(id),
  course_id      TEXT NOT NULL,
  last_status    TEXT NOT NULL,
  target_date    DATE,
  updated_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (person_id, course_id)
);

CREATE TABLE training_request (
  id             BIGSERIAL PRIMARY KEY,
  request_id     TEXT UNIQUE NOT NULL,
  person_id      BIGINT REFERENCES person(id),
  course_id      TEXT,
  created_at     TIMESTAMPTZ NOT NULL,
  cost_eur       NUMERIC(14,2),
  justification  TEXT,
  state          TEXT NOT NULL DEFAULT 'Pending'
);
CREATE INDEX ix_req_person ON training_request(person_id);

CREATE TABLE approval_decision (
  id             BIGSERIAL PRIMARY KEY,
  request_id     TEXT NOT NULL REFERENCES training_request(request_id),
  stage          TEXT NOT NULL,   -- Manager/Training/Finance
  decided_by     TEXT,
  decided_role   TEXT,
  decided_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
  decision       TEXT NOT NULL,   -- Approved/Rejected
  reason         TEXT
);
CREATE INDEX ix_appr_req ON approval_decision(request_id);

CREATE TABLE approver_config (
  id             BIGSERIAL PRIMARY KEY,
  scope          TEXT NOT NULL,   -- role/dept/global
  stage          TEXT NOT NULL,
  approver_email TEXT NOT NULL,
  UNIQUE (scope, stage, approver_email)
);

CREATE TABLE certification (
  id                   BIGSERIAL PRIMARY KEY,
  certification_id     TEXT UNIQUE NOT NULL,
  person_id            BIGINT REFERENCES person(id),
  employee_email       TEXT NOT NULL,
  name                 TEXT NOT NULL,
  issuer               TEXT,
  obtained_date        DATE,
  expiration_date      DATE,
  role_relevant        BOOLEAN NOT NULL DEFAULT FALSE,
  validation_state     TEXT NOT NULL,
  evidence_reference   TEXT,
  cost_eur             NUMERIC(14,2),
  replaces_id          TEXT,
  provenance           TEXT
);

CREATE TABLE learning_path (
  id         BIGSERIAL PRIMARY KEY,
  path_id    TEXT UNIQUE NOT NULL,
  name       TEXT NOT NULL
);

CREATE TABLE path_module (
  id         BIGSERIAL PRIMARY KEY,
  path_id    TEXT NOT NULL,
  module_id  TEXT NOT NULL,
  course_id  TEXT NOT NULL,
  mandatory  BOOLEAN NOT NULL,
  sequence   INT,
  UNIQUE (path_id, module_id)
);

CREATE TABLE path_assignment (
  id                BIGSERIAL PRIMARY KEY,
  path_assignment_id TEXT UNIQUE NOT NULL,
  employee_email    TEXT NOT NULL,
  path_id           TEXT NOT NULL,
  assigned_date     DATE,
  target_date       DATE,
  provenance        TEXT
);

CREATE TABLE platform_access (
  id              BIGSERIAL PRIMARY KEY,
  access_id       TEXT UNIQUE NOT NULL,
  employee_email  TEXT NOT NULL,
  provider        TEXT NOT NULL,
  state           TEXT NOT NULL,
  renewal_date    DATE,
  provenance      TEXT
);

CREATE TABLE parameter (
  key_       TEXT PRIMARY KEY,
  value_     TEXT NOT NULL,
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_by TEXT
);

CREATE TABLE pifor_rule (
  id        SERIAL PRIMARY KEY,
  priority  INT NOT NULL,
  category  TEXT NOT NULL,
  bu        TEXT NOT NULL,
  role_regex TEXT NOT NULL,
  target_group TEXT NOT NULL
);

CREATE TABLE pifor_group_code (
  target_group TEXT NOT NULL,
  code         TEXT NOT NULL,
  PRIMARY KEY (target_group, code)
);

CREATE TABLE pifor_course_mapping (
  pifor_code          TEXT PRIMARY KEY,
  course_id           TEXT NOT NULL,
  provider_content_id TEXT,
  initial_deadline_days INT NOT NULL DEFAULT 30,
  provenance          TEXT
);

CREATE TABLE bu_alias (
  alias     TEXT PRIMARY KEY,
  canonical TEXT NOT NULL
);

CREATE TABLE bu_structure (
  bu             TEXT PRIMARY KEY,
  structure_name TEXT NOT NULL
);

CREATE TABLE audit_event (
  id         BIGSERIAL PRIMARY KEY,
  occurred_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  actor      TEXT,
  actor_role TEXT,
  event_type TEXT NOT NULL,
  entity     TEXT,
  entity_id  TEXT,
  before_    JSONB,
  after_     JSONB,
  source_file TEXT,
  source_row  INT
);
CREATE INDEX ix_audit_ts ON audit_event(occurred_at);
CREATE INDEX ix_audit_type ON audit_event(event_type);

CREATE TABLE notification (
  id         BIGSERIAL PRIMARY KEY,
  event_key  TEXT UNIQUE NOT NULL,
  recipient  TEXT NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  kind       TEXT NOT NULL,
  title      TEXT NOT NULL,
  body       TEXT,
  read_at    TIMESTAMPTZ
);

CREATE TABLE ai_interaction (
  id         BIGSERIAL PRIMARY KEY,
  occurred_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  actor      TEXT NOT NULL,
  actor_role TEXT NOT NULL,
  prompt     TEXT,
  tools_called JSONB,
  response_text TEXT,
  refused    BOOLEAN NOT NULL DEFAULT FALSE,
  verified   BOOLEAN NOT NULL DEFAULT FALSE
);

-- Seed PIFOR rules (§5.5)
INSERT INTO pifor_rule(priority,category,bu,role_regex,target_group) VALUES
 (10,'KLx_Int','Corporate Services','head of|codir','CS - Risk (HeadOf)'),
 (20,'KLx_Int','Corporate Services','risk.*assistant','CS - Risk (Assistant)'),
 (25,'KLx_Int','CACIB','prm','PRM CACIB'),
 (30,'KLx_Int','*','head of|prm|sourcing|facilities|procurement','HeadOf+PRM+Sourcing+Facilities+Procurement'),
 (40,'KLx_Int','Corporate Services','.*','CS-All'),
 (50,'KLx_Int','CACIB','.*','Operational CACIB'),
 (60,'KLx_Int','*','.*','Operational (w/o CACIB)'),
 (70,'KLx_Ext','CACIB','.*','KLx-ext CACIB'),
 (80,'KLx_Ext','*','.*','KLx-ext (W/o CACIB)');

-- Seed parameters (§5.1)
INSERT INTO parameter(key_,value_) VALUES
 ('reference_date','2026-12-10'),
 ('reporting_interval_start','2026-01-01'),
 ('reporting_interval_end','2026-12-10'),
 ('movement_effective_date','2026-12-02'),
 ('short_course_max_hours','20'),
 ('warning_window_short_days','15'),
 ('warning_window_long_days','30'),
 ('cert_warning_window_days','60'),
 ('currency','EUR'),
 ('default_ifcam_language','2'),
 ('initial_deadline_days','30');

-- Seed BU aliases (§5.4)
INSERT INTO bu_alias(alias,canonical) VALUES
 ('AZQORE BPO','AZQORE'),
 ('CAIWE Client Data','CAIWM'),
 ('CAA - OneShot','One Shot');
