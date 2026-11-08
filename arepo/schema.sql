-- Arepo case database, schema version 1. One database file holds one case.
-- Free text is kept word for word. Ids are stable strings. Times are ISO 8601 with a zone.

PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS meta (
  key   TEXT PRIMARY KEY,
  value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS cases (
  case_id       TEXT PRIMARY KEY,
  title         TEXT NOT NULL,
  stamp_prefix  TEXT NOT NULL,
  zones         TEXT NOT NULL DEFAULT '[]',   -- JSON list of time zones the case runs in
  settings_json TEXT NOT NULL DEFAULT '{}',
  created_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS documents (
  doc_id          TEXT PRIMARY KEY,
  case_id         TEXT NOT NULL REFERENCES cases(case_id),
  file_name       TEXT NOT NULL,
  file_path       TEXT NOT NULL,
  sha256          TEXT,
  container_type  TEXT,
  source_location TEXT,
  page_total      INTEGER,
  added_at        TEXT NOT NULL,
  legacy_ref      TEXT,
  UNIQUE (case_id, file_path)
);

-- The banked text: sections and blocks of the old appendix, and pinpoints inside them.
CREATE TABLE IF NOT EXISTS bank (
  bank_id    TEXT PRIMARY KEY,
  kind       TEXT NOT NULL CHECK (kind IN ('section','block','pinpoint')),
  label      TEXT NOT NULL,          -- '6.13' for a section, '6.13.2' for a pinpoint, a heading for a block
  title      TEXT NOT NULL,
  text       TEXT NOT NULL,
  parent_id  TEXT REFERENCES bank(bank_id),
  line_start INTEGER,
  line_end   INTEGER,
  legacy_ref TEXT
);
CREATE INDEX IF NOT EXISTS bank_label ON bank(kind, label);

-- One row per physical page. The permanent stamp is issued once and never reused.
CREATE TABLE IF NOT EXISTS pages (
  page_id    TEXT PRIMARY KEY,
  doc_id     TEXT NOT NULL REFERENCES documents(doc_id),
  page_num   INTEGER NOT NULL,
  stamp      TEXT NOT NULL UNIQUE,
  bank_id    TEXT REFERENCES bank(bank_id),   -- where this page's words are banked, when inside this database
  legacy_ref TEXT,
  UNIQUE (doc_id, page_num)
);

-- One row per look at a page (the old ledger's rows). A page can be looked at more than once.
CREATE TABLE IF NOT EXISTS page_reviews (
  review_id             TEXT PRIMARY KEY,
  page_id               TEXT NOT NULL REFERENCES pages(page_id),
  page_type_seen        TEXT,
  render_status         TEXT,
  render_dpi            TEXT,
  eyes_on_date          TEXT,
  eyes_on_note          TEXT,
  marks_present         TEXT,
  contested_flag        TEXT,
  mark_read_primary     TEXT,
  mark_read_independent TEXT,
  mark_status           TEXT,
  extract_methods       TEXT,
  text_bytes_layout     TEXT,
  text_bytes_tess       TEXT,
  disagreement_note     TEXT,
  flag                  TEXT,
  tool_limitation       TEXT,
  bank_ref              TEXT,                   -- the reference as written in the old ledger
  bank_ref_kind         TEXT,                   -- bank_section | bank_pinpoint | outside_ocr | none | unreadable
  bank_id               TEXT REFERENCES bank(bank_id),  -- filled when the reference resolves inside this database
  reviewer              TEXT,
  legacy_ref            TEXT
);
CREATE INDEX IF NOT EXISTS page_reviews_page ON page_reviews(page_id);

CREATE TABLE IF NOT EXISTS facts (
  fact_id        TEXT PRIMARY KEY,
  case_id        TEXT NOT NULL REFERENCES cases(case_id),
  date_text      TEXT NOT NULL,           -- the date as written
  date_start     TEXT,                    -- earliest ISO date it can mean
  date_end       TEXT,                    -- latest ISO date it can mean
  date_precision TEXT NOT NULL,           -- day | month | year | approximate | unknown
  category       TEXT,
  title          TEXT NOT NULL,
  body           TEXT NOT NULL,
  tier           TEXT NOT NULL CHECK (tier IN ('record','testimony','inference','analysis','computed','fact','untagged')),
  status         TEXT NOT NULL CHECK (status IN ('imported','proposed','approved','retired')),
  created_at     TEXT NOT NULL,
  created_by     TEXT NOT NULL,
  legacy_ref     TEXT,
  line_start     INTEGER
);
CREATE INDEX IF NOT EXISTS facts_date ON facts(date_start);

CREATE TABLE IF NOT EXISTS fact_sources (
  source_id  TEXT PRIMARY KEY,
  fact_id    TEXT NOT NULL REFERENCES facts(fact_id),
  ref_text   TEXT NOT NULL,                -- the reference as written
  ref_kind   TEXT NOT NULL CHECK (ref_kind IN ('bank_section','bank_pinpoint','correspondence','contradiction','page','external')),
  target_id  TEXT,                         -- filled when it resolves
  resolved   INTEGER NOT NULL DEFAULT 0,
  note       TEXT
);
CREATE INDEX IF NOT EXISTS fact_sources_fact ON fact_sources(fact_id);

CREATE TABLE IF NOT EXISTS correspondence (
  corr_id    TEXT PRIMARY KEY,             -- 'C1', 'C2', ...
  date_text  TEXT,
  channel    TEXT,
  parties    TEXT,
  content    TEXT,
  status     TEXT,
  bank_ref   TEXT,
  legacy_ref TEXT
);

CREATE TABLE IF NOT EXISTS contradictions (
  d_id       TEXT PRIMARY KEY,             -- 'D1', 'D2', ...
  title      TEXT NOT NULL,
  evidence   TEXT,
  why        TEXT,
  status     TEXT,                         -- open | closed | resolved | reconciled | other words as written
  legacy_ref TEXT
);

CREATE TABLE IF NOT EXISTS clocks (
  clock_id        TEXT PRIMARY KEY,
  label           TEXT NOT NULL,
  due_text        TEXT,
  due_second_zone TEXT,
  source_status   TEXT,
  legacy_ref      TEXT
);

-- Parts of the old timeline kept word for word. converted_to names the table its rows now live in, if any;
-- converted sections stay for reference but are left out of search so results aren't doubled.
CREATE TABLE IF NOT EXISTS legacy_sections (
  section_id   TEXT PRIMARY KEY,
  heading      TEXT NOT NULL,
  text         TEXT NOT NULL,
  line_start   INTEGER,
  line_end     INTEGER,
  source_file  TEXT,
  converted_to TEXT
);

CREATE TABLE IF NOT EXISTS people (
  person_id TEXT PRIMARY KEY,
  name      TEXT NOT NULL,
  role      TEXT,
  notes     TEXT
);
CREATE TABLE IF NOT EXISTS issues (
  issue_id TEXT PRIMARY KEY,
  title    TEXT NOT NULL,
  notes    TEXT
);
CREATE TABLE IF NOT EXISTS fact_people (
  fact_id   TEXT NOT NULL REFERENCES facts(fact_id),
  person_id TEXT NOT NULL REFERENCES people(person_id),
  PRIMARY KEY (fact_id, person_id)
);
CREATE TABLE IF NOT EXISTS fact_issues (
  fact_id  TEXT NOT NULL REFERENCES facts(fact_id),
  issue_id TEXT NOT NULL REFERENCES issues(issue_id),
  PRIMARY KEY (fact_id, issue_id)
);

-- Everything a model or a person suggests. None of it is part of the record until ticked.
CREATE TABLE IF NOT EXISTS proposals (
  proposal_id   TEXT PRIMARY KEY,
  kind          TEXT NOT NULL,              -- 'fact' for now
  payload_json  TEXT NOT NULL,
  proposed_by   TEXT NOT NULL,
  proposed_at   TEXT NOT NULL,
  status        TEXT NOT NULL CHECK (status IN ('pending','accepted','rejected')),
  decided_by    TEXT,
  decided_at    TEXT,
  decision_note TEXT
);

-- Append-only log. Each row's hash covers the previous row's hash, so any edit breaks the chain.
CREATE TABLE IF NOT EXISTS audit (
  seq         INTEGER PRIMARY KEY,
  at          TEXT NOT NULL,
  actor       TEXT NOT NULL,
  action      TEXT NOT NULL,
  object_id   TEXT,
  detail_json TEXT NOT NULL,
  prev_hash   TEXT NOT NULL,
  hash        TEXT NOT NULL
);

CREATE TRIGGER IF NOT EXISTS audit_no_update BEFORE UPDATE ON audit
BEGIN SELECT RAISE(ABORT, 'The audit log can only be added to, never changed.'); END;
CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON audit
BEGIN SELECT RAISE(ABORT, 'The audit log can only be added to, never changed.'); END;

-- Full-text search. These are filled by arepo.search.rebuild().
CREATE VIRTUAL TABLE IF NOT EXISTS search_index USING fts5(
  kind UNINDEXED,      -- fact | bank | correspondence | contradiction | legacy
  object_id UNINDEXED,
  title,
  text,
  tokenize = 'porter unicode61'
);
