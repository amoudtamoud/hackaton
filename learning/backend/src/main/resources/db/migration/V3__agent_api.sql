-- Step 10.5: professional profile of the HR register, for learning recommendations.
-- Only what HR records; nothing is inferred. Missing values stay null.
CREATE TABLE IF NOT EXISTS person_profile (
  person_id    BIGINT PRIMARY KEY REFERENCES person(id),
  profile      TEXT,
  seniority    TEXT,
  hard_skills  TEXT,
  soft_skills  TEXT,
  team         TEXT
);
