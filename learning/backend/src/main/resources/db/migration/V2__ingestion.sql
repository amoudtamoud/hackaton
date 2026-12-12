-- Step 10.2: ingestion of the reference datasets.
-- Every imported record keeps its source file and row (header = row 1) so that it can be cited as
-- evidence, and a stable identifier so that repeated initialization updates instead of duplicating.

-- One run per file and initialization, with what happened to its rows.
ALTER TABLE import_run ADD COLUMN IF NOT EXISTS source_rows INT;
ALTER TABLE import_run ADD COLUMN IF NOT EXISTS imported_rows INT;
ALTER TABLE import_run ADD COLUMN IF NOT EXISTS unresolved_rows INT;
ALTER TABLE import_run ADD COLUMN IF NOT EXISTS excluded_rows INT;
CREATE INDEX IF NOT EXISTS ix_diag_run ON diagnostic(import_run_id);
CREATE INDEX IF NOT EXISTS ix_diag_file ON diagnostic(file_name);

-- Identity resolution of a provider or workflow record: MATCHED, UNMATCHED or CONFLICT.
ALTER TABLE learning_activity ADD COLUMN IF NOT EXISTS source_file TEXT;
ALTER TABLE learning_activity ADD COLUMN IF NOT EXISTS source_row INT;
ALTER TABLE learning_activity ADD COLUMN IF NOT EXISTS record_id TEXT;
ALTER TABLE learning_activity ADD COLUMN IF NOT EXISTS provider_content_id TEXT;
ALTER TABLE learning_activity ADD COLUMN IF NOT EXISTS content_title TEXT;
ALTER TABLE learning_activity ADD COLUMN IF NOT EXISTS registration_start DATE;
ALTER TABLE learning_activity ADD COLUMN IF NOT EXISTS registration_end DATE;
ALTER TABLE learning_activity ADD COLUMN IF NOT EXISTS completed BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE learning_activity ADD COLUMN IF NOT EXISTS resolution TEXT;
CREATE INDEX IF NOT EXISTS ix_la_request ON learning_activity(request_id);

ALTER TABLE course ADD COLUMN IF NOT EXISTS source_file TEXT;
ALTER TABLE course ADD COLUMN IF NOT EXISTS source_row INT;
ALTER TABLE course ADD COLUMN IF NOT EXISTS url_provenance TEXT;

-- Assignments, requests, certifications, access and paths of unmatched people are kept.
ALTER TABLE assignment ALTER COLUMN person_id DROP NOT NULL;
ALTER TABLE assignment ADD COLUMN IF NOT EXISTS employee_email TEXT;
ALTER TABLE assignment ADD COLUMN IF NOT EXISTS assignment_type TEXT;
ALTER TABLE assignment ADD COLUMN IF NOT EXISTS resolution TEXT;
ALTER TABLE assignment ADD COLUMN IF NOT EXISTS source_file TEXT;
ALTER TABLE assignment ADD COLUMN IF NOT EXISTS source_row INT;

ALTER TABLE training_request ADD COLUMN IF NOT EXISTS employee_email TEXT;
ALTER TABLE training_request ADD COLUMN IF NOT EXISTS currency TEXT;
-- State given by the file; `state` is derived from the decision history.
ALTER TABLE training_request ADD COLUMN IF NOT EXISTS source_state TEXT;
ALTER TABLE training_request ADD COLUMN IF NOT EXISTS resolution TEXT;
ALTER TABLE training_request ADD COLUMN IF NOT EXISTS source_file TEXT;
ALTER TABLE training_request ADD COLUMN IF NOT EXISTS source_row INT;

ALTER TABLE approval_decision ADD COLUMN IF NOT EXISTS approval_id TEXT;
ALTER TABLE approval_decision ADD COLUMN IF NOT EXISTS sequence INT;
ALTER TABLE approval_decision ADD COLUMN IF NOT EXISTS source_file TEXT;
ALTER TABLE approval_decision ADD COLUMN IF NOT EXISTS source_row INT;
CREATE UNIQUE INDEX IF NOT EXISTS ux_approval_id ON approval_decision(approval_id);

ALTER TABLE certification ADD COLUMN IF NOT EXISTS resolution TEXT;
ALTER TABLE certification ADD COLUMN IF NOT EXISTS source_file TEXT;
ALTER TABLE certification ADD COLUMN IF NOT EXISTS source_row INT;

ALTER TABLE platform_access ADD COLUMN IF NOT EXISTS person_id BIGINT REFERENCES person(id);
ALTER TABLE platform_access ADD COLUMN IF NOT EXISTS resolution TEXT;
ALTER TABLE platform_access ADD COLUMN IF NOT EXISTS source_file TEXT;
ALTER TABLE platform_access ADD COLUMN IF NOT EXISTS source_row INT;

ALTER TABLE path_module ADD COLUMN IF NOT EXISTS source_file TEXT;
ALTER TABLE path_module ADD COLUMN IF NOT EXISTS source_row INT;

ALTER TABLE path_assignment ADD COLUMN IF NOT EXISTS person_id BIGINT REFERENCES person(id);
ALTER TABLE path_assignment ADD COLUMN IF NOT EXISTS resolution TEXT;
ALTER TABLE path_assignment ADD COLUMN IF NOT EXISTS source_file TEXT;
ALTER TABLE path_assignment ADD COLUMN IF NOT EXISTS source_row INT;

ALTER TABLE pifor_course_mapping ADD COLUMN IF NOT EXISTS source_row INT;
ALTER TABLE bu_structure ADD COLUMN IF NOT EXISTS source_row INT;

-- Earlier contracts of a person. They never add to the headcount; they only provide aliases.
CREATE TABLE IF NOT EXISTS person_history (
  id                BIGSERIAL PRIMARY KEY,
  source_file       TEXT NOT NULL,
  source_row        INT NOT NULL,
  person_reference  TEXT NOT NULL,
  hr_source_row     INT,
  person_id         BIGINT REFERENCES person(id),
  resolution        TEXT NOT NULL,
  full_name         TEXT,
  employee_type     TEXT,
  internal_code     TEXT,
  external_code     TEXT,
  email_learnova         TEXT,
  business_unit     TEXT,
  entry_date        DATE,
  internalization_date DATE,
  leave_date        DATE,
  is_active         BOOLEAN,
  UNIQUE (source_file, source_row)
);
CREATE INDEX IF NOT EXISTS ix_history_person ON person_history(person_id);

-- Full precision: hours, progress and durations are rounded for display only (§5.1).
ALTER TABLE learning_activity ALTER COLUMN observed_hours TYPE NUMERIC;
ALTER TABLE learning_activity ALTER COLUMN progress_pct TYPE NUMERIC;
ALTER TABLE course ALTER COLUMN duration_hours TYPE NUMERIC;

-- Traceability of each movement: its person and the code it replaced.
ALTER TABLE movement_applied ADD COLUMN IF NOT EXISTS person_id BIGINT REFERENCES person(id);
ALTER TABLE movement_applied ADD COLUMN IF NOT EXISTS code_before TEXT;
