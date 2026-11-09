-- Arepo case database, schema version 4. One database file holds one case.
-- Version 2 added machine-read OCR text to the bank, document status and where a file is held,
-- the record of files received from a backup or delivery, and the list of open items.
-- Version 3 adds the fingerprint of each held file and how it was matched, so the checker can prove files are unchanged.
-- Version 4 adds the workbench (working notes, every version kept) and settled statements, which facts can cite.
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
  status          TEXT NOT NULL DEFAULT 'in record' CHECK (status IN ('in record','received')),  -- received = arrived, not yet looked at
  held_at         TEXT,              -- where the file sits on disk now, when known
  held_sha256     TEXT,              -- the fingerprint of the file at held_at when it was located; the checker compares
  held_how        TEXT,              -- fingerprint | name, not yet confirmed | copied in | confirmed by a person
  UNIQUE (case_id, file_path)
);

-- The banked text: sections and blocks of the old appendix and pinpoints inside them (word for word),
-- and machine-read OCR text, one entry per file and one per page (a finding aid: the page itself is the evidence).
CREATE TABLE IF NOT EXISTS bank (
  bank_id    TEXT PRIMARY KEY,
  kind       TEXT NOT NULL CHECK (kind IN ('section','block','pinpoint','ocr_file','ocr_page')),
  label      TEXT NOT NULL,          -- '6.13' for a section, '6.13.2' for a pinpoint, a heading for a block, the file name for OCR
  title      TEXT NOT NULL,
  text       TEXT NOT NULL,
  parent_id  TEXT REFERENCES bank(bank_id),
  line_start INTEGER,
  line_end   INTEGER,
  legacy_ref TEXT,
  grade      TEXT,                   -- NULL = word for word from the record; 'machine-read' = OCR, a finding aid
  page_num   INTEGER                 -- for OCR pages: the page of the file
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
  ref_kind   TEXT NOT NULL CHECK (ref_kind IN ('bank_section','bank_pinpoint','correspondence','contradiction','page','statement','external')),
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

-- Every file seen in a backup or delivery, and what was done with it. This is the manifest.
CREATE TABLE IF NOT EXISTS received_files (
  file_id     TEXT PRIMARY KEY,
  batch       TEXT NOT NULL,              -- a name for the delivery, e.g. 'HILLSIDE BACKUP 2026-11-09'
  source_path TEXT NOT NULL,              -- where it was found, relative to the delivery folder
  inside_zip  TEXT,                       -- the zip it was found in, if any
  file_name   TEXT NOT NULL,
  bytes       INTEGER,
  sha256      TEXT,
  received_at TEXT NOT NULL,
  outcome     TEXT NOT NULL,              -- plain English: what was done with it
  kept_at     TEXT,                       -- where it now sits in the case folder, if it was kept
  matched     TEXT,                       -- what it matched: a case-folder path or a record document
  doc_id      TEXT REFERENCES documents(doc_id),
  note        TEXT
);
CREATE INDEX IF NOT EXISTS received_files_batch ON received_files(batch);

-- Things that need a person to deal with them. Raised by the importers, the intake or a person.
CREATE TABLE IF NOT EXISTS open_items (
  item_id   TEXT PRIMARY KEY,             -- 'OI1', 'OI2', ...
  raised_at TEXT NOT NULL,
  raised_by TEXT NOT NULL,
  area      TEXT,                         -- e.g. files, OCR, record, setup
  text      TEXT NOT NULL,
  status    TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open','closed')),
  closed_at TEXT,
  closed_by TEXT,
  note      TEXT
);

-- The workbench: working notes. Strategy, theories, loose ideas, leads to chase, memories as they come back, observations,
-- decisions and their reasons, next steps, standing items and summaries of what moved.
-- Not part of the record: a note is never a fact, and nothing in the record cites a note.
-- A note changes only by adding a version. The triggers copy every version into note_versions, which can only be added to.
CREATE TABLE IF NOT EXISTS notes (
  note_id    TEXT PRIMARY KEY,                -- 'N1', 'N2', ...
  kind       TEXT NOT NULL CHECK (kind IN ('strategy','theory','idea','lead','memory','observation','decision','next step','standing','summary','general')),
  title      TEXT NOT NULL,
  body       TEXT NOT NULL,
  status     TEXT NOT NULL CHECK (status IN ('open','working','parked','dead end','done','in record')),
  came_from  TEXT,                            -- where it came from: a chat, a call, a reading session, the old timeline
  jogged_by  TEXT,                            -- what brought it to mind: a page stamp, a letter, a document
  version    INTEGER NOT NULL,
  changed_at TEXT NOT NULL,                   -- when this version was written
  changed_by TEXT NOT NULL,                   -- who wrote this version: a person, or the AI that filed it
  why        TEXT,                            -- why it changed, in a few words
  legacy_ref TEXT
);

CREATE TABLE IF NOT EXISTS note_versions (
  note_id    TEXT NOT NULL REFERENCES notes(note_id),
  version    INTEGER NOT NULL,
  kind       TEXT NOT NULL,
  title      TEXT NOT NULL,
  body       TEXT NOT NULL,
  status     TEXT NOT NULL,
  came_from  TEXT,
  jogged_by  TEXT,
  changed_at TEXT NOT NULL,
  changed_by TEXT NOT NULL,
  why        TEXT,
  PRIMARY KEY (note_id, version)
);

CREATE TRIGGER IF NOT EXISTS notes_start_at_one BEFORE INSERT ON notes WHEN NEW.version != 1
BEGIN SELECT RAISE(ABORT, 'A new working note starts at version 1.'); END;
CREATE TRIGGER IF NOT EXISTS notes_keep_first AFTER INSERT ON notes
BEGIN
  INSERT INTO note_versions(note_id, version, kind, title, body, status, came_from, jogged_by, changed_at, changed_by, why)
  VALUES (NEW.note_id, NEW.version, NEW.kind, NEW.title, NEW.body, NEW.status, NEW.came_from, NEW.jogged_by, NEW.changed_at, NEW.changed_by, NEW.why);
END;
CREATE TRIGGER IF NOT EXISTS notes_one_version_at_a_time BEFORE UPDATE ON notes
WHEN NEW.version != OLD.version + 1 OR NEW.note_id != OLD.note_id
BEGIN SELECT RAISE(ABORT, 'A working note changes only by adding a new version; every version is kept.'); END;
CREATE TRIGGER IF NOT EXISTS notes_keep_each AFTER UPDATE ON notes
BEGIN
  INSERT INTO note_versions(note_id, version, kind, title, body, status, came_from, jogged_by, changed_at, changed_by, why)
  VALUES (NEW.note_id, NEW.version, NEW.kind, NEW.title, NEW.body, NEW.status, NEW.came_from, NEW.jogged_by, NEW.changed_at, NEW.changed_by, NEW.why);
END;
CREATE TRIGGER IF NOT EXISTS notes_no_delete BEFORE DELETE ON notes
BEGIN SELECT RAISE(ABORT, 'Working notes are kept. Mark one parked or a dead end instead.'); END;
CREATE TRIGGER IF NOT EXISTS note_versions_no_update BEFORE UPDATE ON note_versions
BEGIN SELECT RAISE(ABORT, 'Every version of a working note is kept as it was written.'); END;
CREATE TRIGGER IF NOT EXISTS note_versions_no_delete BEFORE DELETE ON note_versions
BEGIN SELECT RAISE(ABORT, 'Every version of a working note is kept as it was written.'); END;

-- What a note points at: a page stamp, fact, banked entry, letter, contradiction, clock, document, statement or another note.
CREATE TABLE IF NOT EXISTS note_links (
  note_id   TEXT NOT NULL REFERENCES notes(note_id),
  target_id TEXT NOT NULL,
  added_at  TEXT NOT NULL,
  added_by  TEXT NOT NULL,
  PRIMARY KEY (note_id, target_id)
);

-- Settled statements: what a person has decided to stand behind, in their own words as of the day they settled it.
-- Part of the record, and only ever made by a person. A fact tagged testimony can cite one.
-- Kept as written: a correction is a new statement that replaces the old one.
CREATE TABLE IF NOT EXISTS statements (
  statement_id TEXT PRIMARY KEY,              -- 'ST1', 'ST2', ...
  text         TEXT NOT NULL,                 -- the words, exactly as settled
  given_by     TEXT NOT NULL,                 -- whose account it is
  settled_at   TEXT NOT NULL,
  settled_by   TEXT NOT NULL,                 -- the person who settled it
  from_note    TEXT REFERENCES notes(note_id),
  from_version INTEGER,
  replaces     TEXT REFERENCES statements(statement_id),
  note         TEXT
);
CREATE TRIGGER IF NOT EXISTS statements_no_update BEFORE UPDATE ON statements
BEGIN SELECT RAISE(ABORT, 'A settled statement is kept as written. To correct it, settle a new one that replaces it.'); END;
CREATE TRIGGER IF NOT EXISTS statements_no_delete BEFORE DELETE ON statements
BEGIN SELECT RAISE(ABORT, 'A settled statement is kept as written. To correct it, settle a new one that replaces it.'); END;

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
  kind UNINDEXED,      -- fact | bank | ocr | correspondence | contradiction | legacy | note | statement
  object_id UNINDEXED,
  title,
  text,
  tokenize = 'porter unicode61'
);
