-- Arepo case database, schema version 12 (see the notes on each version below). One database file holds one case.
-- Version 2 added machine-read OCR text to the bank, document status and where a file is held,
-- the record of files received from a backup or delivery, and the list of open items.
-- Version 3 adds the fingerprint of each held file and how it was matched, so the checker can prove files are unchanged.
-- Version 4 adds the workbench (working notes, every version kept) and settled statements, which facts can cite.
-- Version 5 adds the lanes beside the workbench: fronts (strategy), evidence wanted, and drafts and filings, each with
-- every version kept; a next move on every note and a 'merged' state for duplicates; when banked text was added; and
-- intake: a new document taken in page by page, eyes first, with the order held by the database.
-- Version 6 lets new clocks, letters and contradictions be proposed and ticked in like facts: who ticked each one in, when
-- and from which proposal, what each rests on in the record, and the day a clock falls due, worked out from its words.
-- Version 7 lets a clock, letter or contradiction already in the record be changed, by a proposal ticked like any other:
-- every version of the row is kept, with why it changed, who ticked it and what the change rests on; a clock gets a
-- status (a vacated hearing stops being live); and no clock, letter or contradiction is ever deleted.
-- Version 11 (R101, erase for good) adds the table erasing and lets only arepo.erase pass the 'never delete' triggers.
-- Version 12 adds four tables beside the evidence-wanted list, each kept like it (every version kept, none deleted but by an erase for
-- good): docket, discovery, authorities (with authority_uses) and costs. No existing table changes.
-- Free text is kept word for word. Ids are stable strings. Times are ISO 8601 with a zone.

PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS meta (
  key   TEXT PRIMARY KEY,
  value TEXT NOT NULL
);

-- Erasing for good (R101): the ids being erased, filled and emptied inside the one transaction that erases them, so it is empty
-- whenever anyone else looks. The "no delete" triggers let a row go only while its id is here. (A main table, because SQLite
-- triggers can't see temporary ones.) The record check turns red if it is ever found with anything in it.
CREATE TABLE IF NOT EXISTS erasing (
  item_id TEXT PRIMARY KEY
);
-- A row here opens the "no delete" triggers for that id, so nothing but arepo.erase may write one: the erase registers the SQL
-- function arepo_erasing() on its own connection for the moment it fills this table. Any other writer (a stray statement, another
-- program, a future code path) has no such function: its insert fails ("no such function"), and nothing is opened.
CREATE TRIGGER IF NOT EXISTS erasing_only_by_erase BEFORE INSERT ON erasing WHEN arepo_erasing() IS NOT 1
BEGIN SELECT RAISE(ABORT, 'Only an erase for good fills the table erasing.'); END;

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
  page_num   INTEGER,                -- for OCR pages: the page of the file
  added_at   TEXT                    -- when it was banked (NULL = before schema 5)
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
  legacy_ref            TEXT,
  intake_doc            TEXT REFERENCES documents(doc_id),  -- set when the look was made by Arepo's intake (schema 5)
  mark_reader_primary   TEXT,                   -- who read the mark from the close-up first
  mark_reader_independent TEXT,                 -- who read it the second time (a different reader)
  mark_load_bearing     TEXT                    -- 'yes' when the mark decides something load-bearing (a date, a service box, a signature in dispute)
);
CREATE INDEX IF NOT EXISTS page_reviews_page ON page_reviews(page_id);

-- Intake (schema 5): a new document taken in page by page, eyes first. Each look it makes is a row above, marked with
-- intake_doc. The database itself holds the order: a look's machine text can't be written before its eyes-on note,
-- a look is never changed once written (a new look is a new row), what the text says that the page doesn't comes only
-- after the text, and an intake's looks are never removed.
CREATE TRIGGER IF NOT EXISTS page_reviews_no_replace BEFORE INSERT ON page_reviews
WHEN EXISTS (SELECT 1 FROM page_reviews WHERE review_id = NEW.review_id)
BEGIN SELECT RAISE(ABORT, 'A look at a page is kept as it was written.'); END;
CREATE TRIGGER IF NOT EXISTS intake_eyes_first_insert BEFORE INSERT ON page_reviews
WHEN NEW.intake_doc IS NOT NULL AND (NEW.extract_methods IS NOT NULL OR NEW.disagreement_note IS NOT NULL OR trim(coalesce(NEW.eyes_on_note, '')) = '')
BEGIN SELECT RAISE(ABORT, 'Look at the page first: an intake look starts with its eyes-on note and nothing else.'); END;
CREATE TRIGGER IF NOT EXISTS intake_look_kept BEFORE UPDATE ON page_reviews WHEN OLD.intake_doc IS NOT NULL AND (
  NEW.review_id IS NOT OLD.review_id OR NEW.page_id IS NOT OLD.page_id OR NEW.intake_doc IS NOT OLD.intake_doc OR
  NEW.page_type_seen IS NOT OLD.page_type_seen OR NEW.render_status IS NOT OLD.render_status OR NEW.render_dpi IS NOT OLD.render_dpi OR
  NEW.eyes_on_date IS NOT OLD.eyes_on_date OR NEW.eyes_on_note IS NOT OLD.eyes_on_note OR NEW.marks_present IS NOT OLD.marks_present OR
  NEW.contested_flag IS NOT OLD.contested_flag OR NEW.reviewer IS NOT OLD.reviewer OR
  (OLD.extract_methods IS NOT NULL AND (NEW.extract_methods IS NOT OLD.extract_methods OR NEW.text_bytes_layout IS NOT OLD.text_bytes_layout OR
     NEW.text_bytes_tess IS NOT OLD.text_bytes_tess OR NEW.bank_id IS NOT OLD.bank_id)) OR
  (OLD.disagreement_note IS NOT NULL AND (NEW.disagreement_note IS NOT OLD.disagreement_note OR NEW.flag IS NOT OLD.flag)) OR
  (OLD.mark_read_primary IS NOT NULL AND NEW.mark_read_primary IS NOT OLD.mark_read_primary AND NEW.mark_read_primary NOT LIKE 'WITHDRAWN: %') OR
  (OLD.mark_read_independent IS NOT NULL AND NEW.mark_read_independent IS NOT OLD.mark_read_independent AND NEW.mark_read_independent NOT LIKE 'WITHDRAWN: %'))
BEGIN SELECT RAISE(ABORT, 'A look is kept as it was written: what was seen, the machine text and the reads of a mark never change. Record a new look instead.'); END;
CREATE TRIGGER IF NOT EXISTS intake_text_after_eyes BEFORE UPDATE ON page_reviews WHEN NEW.intake_doc IS NOT NULL AND (
  (NEW.extract_methods IS NOT NULL AND trim(coalesce(NEW.eyes_on_note, '')) = '') OR
  (NEW.extract_methods IS NOT NULL AND NEW.contested_flag = 'yes' AND NEW.mark_read_primary IS NULL) OR
  (NEW.disagreement_note IS NOT NULL AND NEW.extract_methods IS NULL))
BEGIN SELECT RAISE(ABORT, 'Eyes first: the look (and, where a mark decides something, its reading from a close-up) comes before the machine text, and what the text says that the page does not comes after it.'); END;
CREATE TRIGGER IF NOT EXISTS intake_looks_no_delete BEFORE DELETE ON page_reviews WHEN (OLD.intake_doc IS NOT NULL) AND NOT EXISTS (SELECT 1 FROM erasing WHERE item_id IN (OLD.intake_doc, OLD.page_id))
BEGIN SELECT RAISE(ABORT, 'An intake look is kept.'); END;

-- One row per document taken in: what the file really is, and where the intake stands.
CREATE TABLE IF NOT EXISTS intakes (
  doc_id       TEXT PRIMARY KEY REFERENCES documents(doc_id),
  started_at   TEXT NOT NULL,
  started_by   TEXT NOT NULL,
  file_type    TEXT NOT NULL,                  -- what the file says it is inside (file(1)), whatever its name says
  container    TEXT NOT NULL CHECK (container IN ('pdf','image','zip of images')),
  sha256       TEXT NOT NULL,
  md5_16       TEXT NOT NULL,                  -- the first sixteen characters of its md5
  bytes        INTEGER NOT NULL,
  pages        INTEGER NOT NULL,
  source       TEXT,
  bank_file    TEXT REFERENCES bank(bank_id),  -- the machine-read text, file entry; its pages are banked as they're read
  status       TEXT NOT NULL CHECK (status IN ('open','complete')),
  completed_at TEXT,
  completed_by TEXT
);
CREATE TRIGGER IF NOT EXISTS intakes_no_delete BEFORE DELETE ON intakes WHEN NOT EXISTS (SELECT 1 FROM erasing WHERE item_id IN (OLD.doc_id))
BEGIN SELECT RAISE(ABORT, 'An intake is kept.'); END;
CREATE TRIGGER IF NOT EXISTS intakes_no_replace BEFORE INSERT ON intakes WHEN EXISTS (SELECT 1 FROM intakes WHERE doc_id = NEW.doc_id)
BEGIN SELECT RAISE(ABORT, 'A document is taken in once.'); END;

-- Every picture made of a page for a look: the whole page at 200 dpi (or a phone photo at its own size, enlarged),
-- or a close-up of a mark at 400 dpi. Kept in the case folder; never changed.
CREATE TABLE IF NOT EXISTS renders (
  render_id  TEXT PRIMARY KEY,                   -- 'R1', 'R2', ...
  page_id    TEXT NOT NULL REFERENCES pages(page_id),
  dpi        INTEGER NOT NULL,                   -- dots per inch rendered at (for a photo, what it works out at after enlarging)
  how        TEXT NOT NULL,                      -- e.g. 'rendered at 200 dpi', 'native 1200 x 1600 px, read at 2x'
  box        TEXT,                               -- a close-up: left, top, right, bottom as shares of the page
  why        TEXT NOT NULL,                      -- 'first look', 'mark close-up', 'resolution upgrade'
  file_path  TEXT NOT NULL,                      -- its place in the case folder
  sha256     TEXT NOT NULL,
  width_px   INTEGER NOT NULL,
  height_px  INTEGER NOT NULL,
  made_at    TEXT NOT NULL,
  made_by    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS renders_page ON renders(page_id);
CREATE TRIGGER IF NOT EXISTS renders_no_update BEFORE UPDATE ON renders BEGIN SELECT RAISE(ABORT, 'A render is kept as made.'); END;
CREATE TRIGGER IF NOT EXISTS renders_no_delete BEFORE DELETE ON renders WHEN NOT EXISTS (SELECT 1 FROM erasing WHERE item_id IN (OLD.page_id))
BEGIN SELECT RAISE(ABORT, 'A render is kept as made.'); END;
CREATE TRIGGER IF NOT EXISTS renders_no_replace BEFORE INSERT ON renders WHEN EXISTS (SELECT 1 FROM renders WHERE render_id = NEW.render_id)
BEGIN SELECT RAISE(ABORT, 'A render is kept as made.'); END;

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

-- Letters, contradictions and clocks come from the old record at import, or (schema 6) from a proposal a person ticked in.
-- A row ticked in carries who ticked it, when and from which proposal; what it rests on is in row_sources; and it is kept
-- as written (the triggers below).
CREATE TABLE IF NOT EXISTS correspondence (
  corr_id       TEXT PRIMARY KEY,          -- 'C1', 'C2', ...
  date_text     TEXT,
  channel       TEXT,
  parties       TEXT,
  content       TEXT,
  status        TEXT,
  bank_ref      TEXT,
  legacy_ref    TEXT,
  added_at      TEXT,                      -- when it was ticked in (NULL: carried over from the old record)
  added_by      TEXT,                      -- who ticked it in
  from_proposal TEXT,                      -- the proposal it came from
  version       INTEGER NOT NULL DEFAULT 1 -- 1 as first recorded; each ticked change adds one (row_versions keeps them all)
);

CREATE TABLE IF NOT EXISTS contradictions (
  d_id          TEXT PRIMARY KEY,          -- 'D1', 'D2', ...
  title         TEXT NOT NULL,
  evidence      TEXT,
  why           TEXT,
  status        TEXT,                      -- open | closed | resolved | reconciled | other words as written
  legacy_ref    TEXT,
  added_at      TEXT,
  added_by      TEXT,
  from_proposal TEXT,
  version       INTEGER NOT NULL DEFAULT 1,
  side          TEXT                       -- schema 8: 'our record' (a defect to fix), 'their evidence' (an asset), or empty (not sorted yet)
);

CREATE TABLE IF NOT EXISTS clocks (
  clock_id        TEXT PRIMARY KEY,
  label           TEXT NOT NULL,
  due_text        TEXT,                    -- the date as written (in the case's first time zone)
  due_second_zone TEXT,                    -- the same moment in the case's second time zone, as written or worked out
  source_status   TEXT,
  legacy_ref      TEXT,
  due_date        TEXT,                    -- the day it falls due (YYYY-MM-DD), worked out from its words only when they're plain
  due_time        TEXT,                    -- the time it falls due (HH:MM, 24-hour, first zone), when its words give one
  added_at        TEXT,
  added_by        TEXT,
  from_proposal   TEXT,
  status          TEXT,                    -- NULL or 'open': live. Anything else (vacated, done, met, moved) as written: not live
  version         INTEGER NOT NULL DEFAULT 1,
  -- schema 8: what kind of clock it is, and whose move. Empty on a clock carried over until a ticked change fills it.
  kind            TEXT,                    -- 'date' (one day; empty means the same), 'window' (from starts_on to ends_on) or 'condition'
  starts_on       TEXT,                    -- a window's first day (YYYY-MM-DD)
  ends_on         TEXT,                    -- a window's last day (YYYY-MM-DD)
  condition_text  TEXT,                    -- for a condition: what has to happen first, in words
  owner           TEXT                     -- whose move it is: Andy, the other side, the court, or both, as written
);

-- Every version of a clock, letter or contradiction, once it has changed: version 1 is the row as first recorded, each
-- later one the row after a ticked change, with why, who ticked it, when, from which proposal and what it rests on.
CREATE TABLE IF NOT EXISTS row_versions (
  row_id        TEXT NOT NULL,              -- the clock (K3), letter (C12) or contradiction (D4)
  version       INTEGER NOT NULL,
  fields_json   TEXT NOT NULL,              -- the whole row at this version
  sha256        TEXT NOT NULL,              -- fingerprint of fields_json
  why           TEXT,                       -- why it changed (version 1: none)
  sources_json  TEXT,                       -- what the change rests on in the record (version 1: none)
  made_at       TEXT NOT NULL,
  made_by       TEXT NOT NULL,
  from_proposal TEXT,                       -- the change proposal ticked (version 1: none)
  PRIMARY KEY (row_id, version)
);
CREATE TRIGGER IF NOT EXISTS row_versions_no_update BEFORE UPDATE ON row_versions
BEGIN SELECT RAISE(ABORT, 'Every version is kept as made.'); END;
CREATE TRIGGER IF NOT EXISTS row_versions_no_delete BEFORE DELETE ON row_versions WHEN NOT EXISTS (SELECT 1 FROM erasing WHERE item_id IN (OLD.row_id))
BEGIN SELECT RAISE(ABORT, 'Every version is kept as made.'); END;

-- A clock, letter or contradiction is never deleted, and changes only by a ticked change: the row moves to its next version,
-- and that version is kept in row_versions first. A clock carried over from the old record may still have its due day
-- worked out from its words; one ticked in, or already changed, keeps the day its tick gave it. A row is never written
-- over another with the same number.
CREATE TRIGGER IF NOT EXISTS clocks_changed_by_tick BEFORE UPDATE OF clock_id, label, due_text, due_second_zone, source_status,
  legacy_ref, added_at, added_by, from_proposal, status, version, kind, starts_on, ends_on, condition_text, owner ON clocks
WHEN NOT (NEW.version = OLD.version + 1 AND NEW.clock_id = OLD.clock_id
          AND EXISTS (SELECT 1 FROM row_versions WHERE row_id = NEW.clock_id AND version = NEW.version))
BEGIN SELECT RAISE(ABORT, 'A clock changes only by a ticked change, and every version is kept.'); END;
CREATE TRIGGER IF NOT EXISTS clocks_due_day_kept BEFORE UPDATE OF due_date, due_time ON clocks
WHEN (OLD.from_proposal IS NOT NULL OR OLD.version > 1)
 AND NOT (NEW.version = OLD.version + 1 AND EXISTS (SELECT 1 FROM row_versions WHERE row_id = NEW.clock_id AND version = NEW.version))
BEGIN SELECT RAISE(ABORT, 'A clock changes only by a ticked change, and every version is kept.'); END;
CREATE TRIGGER IF NOT EXISTS clocks_no_delete BEFORE DELETE ON clocks WHEN NOT EXISTS (SELECT 1 FROM erasing WHERE item_id IN (OLD.clock_id))
BEGIN SELECT RAISE(ABORT, 'A clock is never deleted. One that no longer counts gets a status, by a ticked change.'); END;
CREATE TRIGGER IF NOT EXISTS clocks_no_replace BEFORE INSERT ON clocks WHEN EXISTS (SELECT 1 FROM clocks WHERE clock_id = NEW.clock_id)
BEGIN SELECT RAISE(ABORT, 'There is already a clock with that number; a new clock takes the next number.'); END;
CREATE TRIGGER IF NOT EXISTS correspondence_changed_by_tick BEFORE UPDATE ON correspondence
WHEN NOT (NEW.version = OLD.version + 1 AND NEW.corr_id = OLD.corr_id
          AND EXISTS (SELECT 1 FROM row_versions WHERE row_id = NEW.corr_id AND version = NEW.version))
BEGIN SELECT RAISE(ABORT, 'A letter changes only by a ticked change, and every version is kept.'); END;
CREATE TRIGGER IF NOT EXISTS correspondence_no_delete BEFORE DELETE ON correspondence WHEN NOT EXISTS (SELECT 1 FROM erasing WHERE item_id IN (OLD.corr_id))
BEGIN SELECT RAISE(ABORT, 'A letter is never deleted. A change to it is ticked in, and every version is kept.'); END;
CREATE TRIGGER IF NOT EXISTS correspondence_no_replace BEFORE INSERT ON correspondence WHEN EXISTS (SELECT 1 FROM correspondence WHERE corr_id = NEW.corr_id)
BEGIN SELECT RAISE(ABORT, 'There is already a letter with that number; a new letter takes the next number.'); END;
CREATE TRIGGER IF NOT EXISTS contradictions_changed_by_tick BEFORE UPDATE ON contradictions
WHEN NOT (NEW.version = OLD.version + 1 AND NEW.d_id = OLD.d_id
          AND EXISTS (SELECT 1 FROM row_versions WHERE row_id = NEW.d_id AND version = NEW.version))
BEGIN SELECT RAISE(ABORT, 'A contradiction changes only by a ticked change, and every version is kept.'); END;
CREATE TRIGGER IF NOT EXISTS contradictions_no_delete BEFORE DELETE ON contradictions WHEN NOT EXISTS (SELECT 1 FROM erasing WHERE item_id IN (OLD.d_id))
BEGIN SELECT RAISE(ABORT, 'A contradiction is never deleted. One that is resolved gets a status, by a ticked change.'); END;
CREATE TRIGGER IF NOT EXISTS contradictions_no_replace BEFORE INSERT ON contradictions WHEN EXISTS (SELECT 1 FROM contradictions WHERE d_id = NEW.d_id)
BEGIN SELECT RAISE(ABORT, 'There is already a contradiction with that number; a new one takes the next number.'); END;

-- What a clock, letter or contradiction ticked in from a proposal rests on: a page stamp, banked entry, letter, fact,
-- settled statement, clock or contradiction in the record. Kept as made.
CREATE TABLE IF NOT EXISTS row_sources (
  row_id    TEXT NOT NULL,                  -- the clock (K20), letter (C102) or contradiction (D75)
  target_id TEXT NOT NULL,                  -- what it rests on
  ref_kind  TEXT NOT NULL,                  -- page | bank_section | bank_pinpoint | correspondence | fact | statement | clock | contradiction
  PRIMARY KEY (row_id, target_id)
);
CREATE INDEX IF NOT EXISTS row_sources_target ON row_sources(target_id);
CREATE TRIGGER IF NOT EXISTS row_sources_no_update BEFORE UPDATE ON row_sources
BEGIN SELECT RAISE(ABORT, 'What a row ticked in rests on is kept as made.'); END;
CREATE TRIGGER IF NOT EXISTS row_sources_no_delete BEFORE DELETE ON row_sources WHEN NOT EXISTS (SELECT 1 FROM erasing WHERE item_id IN (OLD.row_id))
BEGIN SELECT RAISE(ABORT, 'What a row ticked in rests on is kept as made.'); END;
CREATE TRIGGER IF NOT EXISTS row_sources_no_replace BEFORE INSERT ON row_sources
WHEN EXISTS (SELECT 1 FROM row_sources WHERE row_id = NEW.row_id AND target_id = NEW.target_id)
BEGIN SELECT RAISE(ABORT, 'What a row ticked in rests on is kept as made.'); END;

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
  kind          TEXT NOT NULL,              -- fact | clock | letter | contradiction | change (to a clock, letter or contradiction)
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
  status     TEXT NOT NULL CHECK (status IN ('open','working','parked','dead end','done','in record','merged')),
  came_from  TEXT,                            -- where it came from: a chat, a call, a reading session, the old timeline
  jogged_by  TEXT,                            -- what brought it to mind: a page stamp, a letter, a document
  next_move  TEXT,                            -- what moves it on: for a lead, what would settle it; for a theory, what would prove or kill it
  merged_into TEXT REFERENCES notes(note_id), -- for a note marked 'merged': the note it was folded into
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
  next_move  TEXT,
  merged_into TEXT,
  PRIMARY KEY (note_id, version)
);

CREATE TRIGGER IF NOT EXISTS notes_start_at_one BEFORE INSERT ON notes WHEN NEW.version != 1
BEGIN SELECT RAISE(ABORT, 'A new working note starts at version 1.'); END;
CREATE TRIGGER IF NOT EXISTS notes_keep_first AFTER INSERT ON notes
BEGIN
  INSERT INTO note_versions(note_id, version, kind, title, body, status, came_from, jogged_by, changed_at, changed_by, why, next_move, merged_into)
  VALUES (NEW.note_id, NEW.version, NEW.kind, NEW.title, NEW.body, NEW.status, NEW.came_from, NEW.jogged_by, NEW.changed_at, NEW.changed_by, NEW.why, NEW.next_move, NEW.merged_into);
END;
CREATE TRIGGER IF NOT EXISTS notes_one_version_at_a_time BEFORE UPDATE ON notes
WHEN NEW.version != OLD.version + 1 OR NEW.note_id != OLD.note_id
BEGIN SELECT RAISE(ABORT, 'A working note changes only by adding a new version; every version is kept.'); END;
CREATE TRIGGER IF NOT EXISTS notes_keep_each AFTER UPDATE ON notes
BEGIN
  INSERT INTO note_versions(note_id, version, kind, title, body, status, came_from, jogged_by, changed_at, changed_by, why, next_move, merged_into)
  VALUES (NEW.note_id, NEW.version, NEW.kind, NEW.title, NEW.body, NEW.status, NEW.came_from, NEW.jogged_by, NEW.changed_at, NEW.changed_by, NEW.why, NEW.next_move, NEW.merged_into);
END;
CREATE TRIGGER IF NOT EXISTS notes_no_delete BEFORE DELETE ON notes WHEN NOT EXISTS (SELECT 1 FROM erasing WHERE item_id IN (OLD.note_id))
BEGIN SELECT RAISE(ABORT, 'Working notes are kept. Mark one parked or a dead end instead.'); END;
-- 'INSERT OR REPLACE' would delete a row and write another in its place without firing a delete trigger; these stop it.
CREATE TRIGGER IF NOT EXISTS notes_no_replace BEFORE INSERT ON notes WHEN EXISTS (SELECT 1 FROM notes WHERE note_id = NEW.note_id)
BEGIN SELECT RAISE(ABORT, 'Working notes are kept: one can''t be written over. A note changes only by adding a version.'); END;
CREATE TRIGGER IF NOT EXISTS note_versions_no_update BEFORE UPDATE ON note_versions
BEGIN SELECT RAISE(ABORT, 'Every version of a working note is kept as it was written.'); END;
CREATE TRIGGER IF NOT EXISTS note_versions_no_delete BEFORE DELETE ON note_versions WHEN NOT EXISTS (SELECT 1 FROM erasing WHERE item_id IN (OLD.note_id))
BEGIN SELECT RAISE(ABORT, 'Every version of a working note is kept as it was written.'); END;
CREATE TRIGGER IF NOT EXISTS note_versions_no_replace BEFORE INSERT ON note_versions
WHEN EXISTS (SELECT 1 FROM note_versions WHERE note_id = NEW.note_id AND version = NEW.version)
BEGIN SELECT RAISE(ABORT, 'Every version of a working note is kept as it was written.'); END;

-- What a note points at: a page stamp, fact, banked entry, letter, contradiction, clock, document, statement or another note.
CREATE TABLE IF NOT EXISTS note_links (
  note_id   TEXT NOT NULL REFERENCES notes(note_id),
  target_id TEXT NOT NULL,
  added_at  TEXT NOT NULL,
  added_by  TEXT NOT NULL,
  PRIMARY KEY (note_id, target_id)
);
CREATE INDEX IF NOT EXISTS note_links_target ON note_links(target_id);
-- A link is kept as it was made: never changed or removed. Making one that's already there changes nothing.
CREATE TRIGGER IF NOT EXISTS note_links_keep BEFORE INSERT ON note_links
WHEN EXISTS (SELECT 1 FROM note_links WHERE note_id = NEW.note_id AND target_id = NEW.target_id)
BEGIN SELECT RAISE(IGNORE); END;
CREATE TRIGGER IF NOT EXISTS note_links_no_update BEFORE UPDATE ON note_links
BEGIN SELECT RAISE(ABORT, 'A link is kept as it was made.'); END;
CREATE TRIGGER IF NOT EXISTS note_links_no_delete BEFORE DELETE ON note_links WHEN NOT EXISTS (SELECT 1 FROM erasing WHERE item_id IN (OLD.note_id, OLD.target_id))
BEGIN SELECT RAISE(ABORT, 'A link is kept as it was made.'); END;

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
CREATE TRIGGER IF NOT EXISTS statements_no_delete BEFORE DELETE ON statements WHEN NOT EXISTS (SELECT 1 FROM erasing WHERE item_id IN (OLD.statement_id))
BEGIN SELECT RAISE(ABORT, 'A settled statement is kept as written. To correct it, settle a new one that replaces it.'); END;
CREATE TRIGGER IF NOT EXISTS statements_no_replace BEFORE INSERT ON statements
WHEN EXISTS (SELECT 1 FROM statements WHERE statement_id = NEW.statement_id)
BEGIN SELECT RAISE(ABORT, 'A settled statement is kept as written. To correct it, settle a new one that replaces it.'); END;

-- The lanes beside the workbench (schema 5). Like working notes, none of them is part of the record: nothing in the record
-- cites them, and each changes only by adding a version, every version kept.

-- Fronts: the strategy lane. A front has an aim, where it stands now, what would win or lose it, and a state.
-- The top of the lane holds what applies to every front: the ground rules, the orientation, carried lists.
CREATE TABLE IF NOT EXISTS fronts (
  front_id   TEXT PRIMARY KEY,                -- 'FR1', 'FR2', ...
  kind       TEXT NOT NULL CHECK (kind IN ('front','top of lane')),
  title      TEXT NOT NULL,
  aim        TEXT,                            -- what the front is for
  position   TEXT NOT NULL,                   -- where it stands now (for the top of the lane: its words)
  win_if     TEXT,                            -- what would win it
  lose_if    TEXT,                            -- what would lose it
  state      TEXT NOT NULL CHECK (state IN ('active','paused','won','lost','dropped','standing')),
  place      INTEGER NOT NULL,                -- its order in the lane
  came_from  TEXT,
  version    INTEGER NOT NULL,
  changed_at TEXT NOT NULL,
  changed_by TEXT NOT NULL,
  why        TEXT,
  legacy_ref TEXT,
  CHECK ((kind = 'front' AND state != 'standing') OR (kind = 'top of lane' AND state = 'standing'))
);
CREATE TABLE IF NOT EXISTS front_versions (
  front_id   TEXT NOT NULL REFERENCES fronts(front_id),
  version    INTEGER NOT NULL,
  kind       TEXT NOT NULL,
  title      TEXT NOT NULL,
  aim        TEXT,
  position   TEXT NOT NULL,
  win_if     TEXT,
  lose_if    TEXT,
  state      TEXT NOT NULL,
  came_from  TEXT,
  changed_at TEXT NOT NULL,
  changed_by TEXT NOT NULL,
  why        TEXT,
  PRIMARY KEY (front_id, version)
);
CREATE TRIGGER IF NOT EXISTS fronts_start_at_one BEFORE INSERT ON fronts WHEN NEW.version != 1
BEGIN SELECT RAISE(ABORT, 'A new front starts at version 1.'); END;
CREATE TRIGGER IF NOT EXISTS fronts_keep_first AFTER INSERT ON fronts
BEGIN
  INSERT INTO front_versions(front_id, version, kind, title, aim, position, win_if, lose_if, state, came_from, changed_at, changed_by, why)
  VALUES (NEW.front_id, NEW.version, NEW.kind, NEW.title, NEW.aim, NEW.position, NEW.win_if, NEW.lose_if, NEW.state, NEW.came_from, NEW.changed_at, NEW.changed_by, NEW.why);
END;
CREATE TRIGGER IF NOT EXISTS fronts_one_version_at_a_time BEFORE UPDATE ON fronts
WHEN NEW.version != OLD.version + 1 OR NEW.front_id != OLD.front_id OR NEW.place != OLD.place
BEGIN SELECT RAISE(ABORT, 'A front changes only by adding a new version; every version is kept.'); END;
CREATE TRIGGER IF NOT EXISTS fronts_keep_each AFTER UPDATE ON fronts
BEGIN
  INSERT INTO front_versions(front_id, version, kind, title, aim, position, win_if, lose_if, state, came_from, changed_at, changed_by, why)
  VALUES (NEW.front_id, NEW.version, NEW.kind, NEW.title, NEW.aim, NEW.position, NEW.win_if, NEW.lose_if, NEW.state, NEW.came_from, NEW.changed_at, NEW.changed_by, NEW.why);
END;
CREATE TRIGGER IF NOT EXISTS fronts_no_delete BEFORE DELETE ON fronts WHEN NOT EXISTS (SELECT 1 FROM erasing WHERE item_id IN (OLD.front_id))
BEGIN SELECT RAISE(ABORT, 'Fronts are kept. Mark one paused, won, lost or dropped instead.'); END;
CREATE TRIGGER IF NOT EXISTS front_versions_no_update BEFORE UPDATE ON front_versions
BEGIN SELECT RAISE(ABORT, 'Every version of a front is kept as it was written.'); END;
CREATE TRIGGER IF NOT EXISTS front_versions_no_delete BEFORE DELETE ON front_versions WHEN NOT EXISTS (SELECT 1 FROM erasing WHERE item_id IN (OLD.front_id))
BEGIN SELECT RAISE(ABORT, 'Every version of a front is kept as it was written.'); END;
CREATE TRIGGER IF NOT EXISTS fronts_no_replace BEFORE INSERT ON fronts WHEN EXISTS (SELECT 1 FROM fronts WHERE front_id = NEW.front_id)
BEGIN SELECT RAISE(ABORT, 'Fronts are kept: one can''t be written over. A front changes only by adding a version.'); END;
CREATE TRIGGER IF NOT EXISTS front_versions_no_replace BEFORE INSERT ON front_versions
WHEN EXISTS (SELECT 1 FROM front_versions WHERE front_id = NEW.front_id AND version = NEW.version)
BEGIN SELECT RAISE(ABORT, 'Every version of a front is kept as it was written.'); END;

-- Evidence wanted: the live list of evidence still to come into the record (the old held vs not-held ledger).
-- Ids carry over the old ledger's numbers (L1, L2, ...); new items take the next free number.
CREATE TABLE IF NOT EXISTS evidence_wanted (
  item_id     TEXT PRIMARY KEY,
  kind        TEXT NOT NULL CHECK (kind IN ('item','top of lane')),
  title       TEXT NOT NULL,                  -- what the evidence is
  body        TEXT NOT NULL,                  -- the full words (a row from the old ledger: every cell, labelled)
  state       TEXT NOT NULL CHECK (state IN ('held','not held','asked for','not sorted','standing')),
  coming_from TEXT,                           -- where it's coming from: who has it, or how it will be got
  settled_by  TEXT,                           -- the document, page or banked entry in the record that settles it, once it arrives
  place       INTEGER NOT NULL,
  came_from   TEXT,
  version     INTEGER NOT NULL,
  changed_at  TEXT NOT NULL,
  changed_by  TEXT NOT NULL,
  why         TEXT,
  legacy_ref  TEXT,
  CHECK ((kind = 'item' AND state != 'standing') OR (kind = 'top of lane' AND state = 'standing'))
);
CREATE TABLE IF NOT EXISTS evidence_versions (
  item_id     TEXT NOT NULL REFERENCES evidence_wanted(item_id),
  version     INTEGER NOT NULL,
  kind        TEXT NOT NULL,
  title       TEXT NOT NULL,
  body        TEXT NOT NULL,
  state       TEXT NOT NULL,
  coming_from TEXT,
  settled_by  TEXT,
  came_from   TEXT,
  changed_at  TEXT NOT NULL,
  changed_by  TEXT NOT NULL,
  why         TEXT,
  PRIMARY KEY (item_id, version)
);
CREATE TRIGGER IF NOT EXISTS evidence_start_at_one BEFORE INSERT ON evidence_wanted WHEN NEW.version != 1
BEGIN SELECT RAISE(ABORT, 'A new evidence-wanted item starts at version 1.'); END;
CREATE TRIGGER IF NOT EXISTS evidence_keep_first AFTER INSERT ON evidence_wanted
BEGIN
  INSERT INTO evidence_versions(item_id, version, kind, title, body, state, coming_from, settled_by, came_from, changed_at, changed_by, why)
  VALUES (NEW.item_id, NEW.version, NEW.kind, NEW.title, NEW.body, NEW.state, NEW.coming_from, NEW.settled_by, NEW.came_from, NEW.changed_at, NEW.changed_by, NEW.why);
END;
CREATE TRIGGER IF NOT EXISTS evidence_one_version_at_a_time BEFORE UPDATE ON evidence_wanted
WHEN NEW.version != OLD.version + 1 OR NEW.item_id != OLD.item_id OR NEW.place != OLD.place
BEGIN SELECT RAISE(ABORT, 'An evidence-wanted item changes only by adding a new version; every version is kept.'); END;
CREATE TRIGGER IF NOT EXISTS evidence_keep_each AFTER UPDATE ON evidence_wanted
BEGIN
  INSERT INTO evidence_versions(item_id, version, kind, title, body, state, coming_from, settled_by, came_from, changed_at, changed_by, why)
  VALUES (NEW.item_id, NEW.version, NEW.kind, NEW.title, NEW.body, NEW.state, NEW.coming_from, NEW.settled_by, NEW.came_from, NEW.changed_at, NEW.changed_by, NEW.why);
END;
CREATE TRIGGER IF NOT EXISTS evidence_no_delete BEFORE DELETE ON evidence_wanted WHEN NOT EXISTS (SELECT 1 FROM erasing WHERE item_id IN (OLD.item_id))
BEGIN SELECT RAISE(ABORT, 'Evidence-wanted items are kept. Mark one held or not held instead.'); END;
CREATE TRIGGER IF NOT EXISTS evidence_versions_no_update BEFORE UPDATE ON evidence_versions
BEGIN SELECT RAISE(ABORT, 'Every version of an evidence-wanted item is kept as it was written.'); END;
CREATE TRIGGER IF NOT EXISTS evidence_versions_no_delete BEFORE DELETE ON evidence_versions WHEN NOT EXISTS (SELECT 1 FROM erasing WHERE item_id IN (OLD.item_id))
BEGIN SELECT RAISE(ABORT, 'Every version of an evidence-wanted item is kept as it was written.'); END;
CREATE TRIGGER IF NOT EXISTS evidence_no_replace BEFORE INSERT ON evidence_wanted WHEN EXISTS (SELECT 1 FROM evidence_wanted WHERE item_id = NEW.item_id)
BEGIN SELECT RAISE(ABORT, 'Evidence-wanted items are kept: one can''t be written over. An item changes only by adding a version.'); END;
CREATE TRIGGER IF NOT EXISTS evidence_versions_no_replace BEFORE INSERT ON evidence_versions
WHEN EXISTS (SELECT 1 FROM evidence_versions WHERE item_id = NEW.item_id AND version = NEW.version)
BEGIN SELECT RAISE(ABORT, 'Every version of an evidence-wanted item is kept as it was written.'); END;

-- Drafts and filings: every motion, letter, stipulation, pleading and discovery set, with its status and its front.
-- Each version is a file in the case folder, fingerprinted when it was recorded; files are never changed or removed.
CREATE TABLE IF NOT EXISTS drafts (
  draft_id     TEXT PRIMARY KEY,              -- 'DR1', 'DR2', ...
  title        TEXT NOT NULL,
  kind         TEXT NOT NULL CHECK (kind IN ('motion','letter','stipulation','pleading','discovery set','proposed order','brief','other','not sorted')),
  front_id     TEXT REFERENCES fronts(front_id),
  status       TEXT NOT NULL CHECK (status IN ('draft','sent','served','filed','not sorted')),
  current_file INTEGER,                       -- which of its files the status is about (draft_files.file_no)
  came_from    TEXT,
  version      INTEGER NOT NULL,
  changed_at   TEXT NOT NULL,
  changed_by   TEXT NOT NULL,
  why          TEXT,
  legacy_ref   TEXT
);
CREATE TABLE IF NOT EXISTS draft_versions (
  draft_id     TEXT NOT NULL REFERENCES drafts(draft_id),
  version      INTEGER NOT NULL,
  title        TEXT NOT NULL,
  kind         TEXT NOT NULL,
  front_id     TEXT,
  status       TEXT NOT NULL,
  current_file INTEGER,
  came_from    TEXT,
  changed_at   TEXT NOT NULL,
  changed_by   TEXT NOT NULL,
  why          TEXT,
  PRIMARY KEY (draft_id, version)
);
CREATE TRIGGER IF NOT EXISTS drafts_start_at_one BEFORE INSERT ON drafts WHEN NEW.version != 1
BEGIN SELECT RAISE(ABORT, 'A new draft starts at version 1.'); END;
CREATE TRIGGER IF NOT EXISTS drafts_keep_first AFTER INSERT ON drafts
BEGIN
  INSERT INTO draft_versions(draft_id, version, title, kind, front_id, status, current_file, came_from, changed_at, changed_by, why)
  VALUES (NEW.draft_id, NEW.version, NEW.title, NEW.kind, NEW.front_id, NEW.status, NEW.current_file, NEW.came_from, NEW.changed_at, NEW.changed_by, NEW.why);
END;
CREATE TRIGGER IF NOT EXISTS drafts_one_version_at_a_time BEFORE UPDATE ON drafts
WHEN NEW.version != OLD.version + 1 OR NEW.draft_id != OLD.draft_id
BEGIN SELECT RAISE(ABORT, 'A draft changes only by adding a new version; every version is kept.'); END;
CREATE TRIGGER IF NOT EXISTS drafts_keep_each AFTER UPDATE ON drafts
BEGIN
  INSERT INTO draft_versions(draft_id, version, title, kind, front_id, status, current_file, came_from, changed_at, changed_by, why)
  VALUES (NEW.draft_id, NEW.version, NEW.title, NEW.kind, NEW.front_id, NEW.status, NEW.current_file, NEW.came_from, NEW.changed_at, NEW.changed_by, NEW.why);
END;
CREATE TRIGGER IF NOT EXISTS drafts_no_delete BEFORE DELETE ON drafts WHEN NOT EXISTS (SELECT 1 FROM erasing WHERE item_id IN (OLD.draft_id))
BEGIN SELECT RAISE(ABORT, 'Drafts are kept. Every version stays, whatever happened to it.'); END;
CREATE TRIGGER IF NOT EXISTS draft_versions_no_update BEFORE UPDATE ON draft_versions
BEGIN SELECT RAISE(ABORT, 'Every version of a draft is kept as it was written.'); END;
CREATE TRIGGER IF NOT EXISTS draft_versions_no_delete BEFORE DELETE ON draft_versions WHEN NOT EXISTS (SELECT 1 FROM erasing WHERE item_id IN (OLD.draft_id))
BEGIN SELECT RAISE(ABORT, 'Every version of a draft is kept as it was written.'); END;
CREATE TRIGGER IF NOT EXISTS drafts_no_replace BEFORE INSERT ON drafts WHEN EXISTS (SELECT 1 FROM drafts WHERE draft_id = NEW.draft_id)
BEGIN SELECT RAISE(ABORT, 'Drafts are kept: one can''t be written over. A draft changes only by adding a version.'); END;
CREATE TRIGGER IF NOT EXISTS draft_versions_no_replace BEFORE INSERT ON draft_versions
WHEN EXISTS (SELECT 1 FROM draft_versions WHERE draft_id = NEW.draft_id AND version = NEW.version)
BEGIN SELECT RAISE(ABORT, 'Every version of a draft is kept as it was written.'); END;

CREATE TABLE IF NOT EXISTS draft_files (
  draft_id  TEXT NOT NULL REFERENCES drafts(draft_id),
  file_no   INTEGER NOT NULL,                 -- 1, 2, ... in the order they were recorded
  label     TEXT,                             -- e.g. 'v27A'
  file_path TEXT NOT NULL,                    -- where the file sits, inside the case folder (so the folder can move)
  sha256    TEXT NOT NULL,                    -- its fingerprint when recorded; the checker compares
  bytes     INTEGER NOT NULL,
  added_at  TEXT NOT NULL,
  added_by  TEXT NOT NULL,
  note      TEXT,
  PRIMARY KEY (draft_id, file_no)
);
CREATE TRIGGER IF NOT EXISTS draft_files_no_update BEFORE UPDATE ON draft_files
BEGIN SELECT RAISE(ABORT, 'A recorded draft file is kept as it was. A new version is a new file.'); END;
CREATE TRIGGER IF NOT EXISTS draft_files_no_delete BEFORE DELETE ON draft_files WHEN NOT EXISTS (SELECT 1 FROM erasing WHERE item_id IN (OLD.draft_id, OLD.draft_id || ' file ' || OLD.file_no))
BEGIN SELECT RAISE(ABORT, 'A recorded draft file is kept as it was. A new version is a new file.'); END;
CREATE TRIGGER IF NOT EXISTS draft_files_no_replace BEFORE INSERT ON draft_files
WHEN EXISTS (SELECT 1 FROM draft_files WHERE draft_id = NEW.draft_id AND file_no = NEW.file_no)
BEGIN SELECT RAISE(ABORT, 'A recorded draft file is kept as it was. A new version is a new file.'); END;

-- What hangs off what in the lanes: an evidence-wanted item or a draft hung on a front, or what a front rests on
-- (facts, pages, documents, letters). Working notes use note_links for the same thing.
CREATE TABLE IF NOT EXISTS lane_links (
  from_id   TEXT NOT NULL,
  target_id TEXT NOT NULL,
  added_at  TEXT NOT NULL,
  added_by  TEXT NOT NULL,
  PRIMARY KEY (from_id, target_id)
);
CREATE INDEX IF NOT EXISTS lane_links_target ON lane_links(target_id);
CREATE TRIGGER IF NOT EXISTS lane_links_keep BEFORE INSERT ON lane_links
WHEN EXISTS (SELECT 1 FROM lane_links WHERE from_id = NEW.from_id AND target_id = NEW.target_id)
BEGIN SELECT RAISE(IGNORE); END;
CREATE TRIGGER IF NOT EXISTS lane_links_no_update BEFORE UPDATE ON lane_links
BEGIN SELECT RAISE(ABORT, 'A link is kept as it was made.'); END;
CREATE TRIGGER IF NOT EXISTS lane_links_no_delete BEFORE DELETE ON lane_links WHEN NOT EXISTS (SELECT 1 FROM erasing WHERE item_id IN (OLD.from_id, OLD.target_id))
BEGIN SELECT RAISE(ABORT, 'A link is kept as it was made.'); END;

-- Taking a thing off a front (version 10): only on Andy's yes, and recorded as its own change. The link it hung by stays as it
-- was made, so the history still shows it was there; a row here says when it came off, on whose word and why, and another
-- when it was hung back on. Rows are kept as written: never changed or removed. A draft's front is its own column, so taking
-- a draft off is a new version of the draft instead.
CREATE TABLE IF NOT EXISTS front_changes (
  seq        INTEGER PRIMARY KEY,
  front_id   TEXT NOT NULL REFERENCES fronts(front_id),
  item_id    TEXT NOT NULL,                 -- a note, evidence-wanted item, ruling or decision owed on it, or something it rests on
  change     TEXT NOT NULL CHECK (change IN ('taken off', 'put back')),
  changed_at TEXT NOT NULL,
  changed_by TEXT NOT NULL,
  why        TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS front_changes_pair ON front_changes(front_id, item_id);
CREATE TRIGGER IF NOT EXISTS front_changes_no_update BEFORE UPDATE ON front_changes
BEGIN SELECT RAISE(ABORT, 'A change to what hangs on a front is kept as it was recorded.'); END;
CREATE TRIGGER IF NOT EXISTS front_changes_no_delete BEFORE DELETE ON front_changes WHEN NOT EXISTS (SELECT 1 FROM erasing WHERE item_id IN (OLD.front_id, OLD.item_id))
BEGIN SELECT RAISE(ABORT, 'A change to what hangs on a front is kept as it was recorded.'); END;
CREATE TRIGGER IF NOT EXISTS front_changes_no_replace BEFORE INSERT ON front_changes WHEN EXISTS (SELECT 1 FROM front_changes WHERE seq = NEW.seq)
BEGIN SELECT RAISE(ABORT, 'A change to what hangs on a front is kept as it was recorded.'); END;
-- The links as they stand now: every link, less those whose latest change took them off their front.
CREATE VIEW IF NOT EXISTS note_links_now AS
SELECT l.* FROM note_links l
WHERE coalesce((SELECT c.change FROM front_changes c WHERE c.front_id = l.target_id AND c.item_id = l.note_id
                ORDER BY c.seq DESC LIMIT 1), '') != 'taken off';
CREATE VIEW IF NOT EXISTS lane_links_now AS
SELECT l.* FROM lane_links l
WHERE coalesce((SELECT c.change FROM front_changes c
                WHERE (c.front_id = l.target_id AND c.item_id = l.from_id) OR (c.front_id = l.from_id AND c.item_id = l.target_id)
                ORDER BY c.seq DESC LIMIT 1), '') != 'taken off';

-- Taking things out of view (version 10, R101; Andy, 16 November 2026: "its my record my app, if i want something out we take it
-- out"). Only the case's owner does it, and each change is a row of its own: 'out of view' (hidden from every list, page,
-- search and session start, and from the AI, but kept whole and checked) and 'brought back'. 'erased' is for a later, separate
-- step and is not written yet. Rows are kept as written: never changed or removed. The latest change for a thing decides
-- whether it is out of view; hidden_now is the one filter every reader goes through. A document's pages, their banked words and
-- the machine-read file go out of view with it.
CREATE TABLE IF NOT EXISTS taken_out (
  seq          INTEGER PRIMARY KEY,
  item_id      TEXT NOT NULL,                 -- a note, evidence item, front, ruling, decision, draft, open item, suggestion, clock, letter, contradiction, fact, statement or document
  kind         TEXT NOT NULL,
  change       TEXT NOT NULL CHECK (change IN ('out of view', 'brought back', 'erased')),
  at           TEXT NOT NULL,
  by           TEXT NOT NULL,                 -- whose word: the case's owner
  why          TEXT NOT NULL,                 -- never the thing's own words (the log keeps a why for good)
  words_sha256 TEXT NOT NULL,                 -- the fingerprint of everything that is the thing's own, as it stood at this change
  detail_json  TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS taken_out_item ON taken_out(item_id, seq);
CREATE TRIGGER IF NOT EXISTS taken_out_no_update BEFORE UPDATE ON taken_out
BEGIN SELECT RAISE(ABORT, 'A change to what is out of view is kept as it was recorded.'); END;
CREATE TRIGGER IF NOT EXISTS taken_out_no_delete BEFORE DELETE ON taken_out
BEGIN SELECT RAISE(ABORT, 'A change to what is out of view is kept as it was recorded.'); END;
CREATE TRIGGER IF NOT EXISTS taken_out_no_replace BEFORE INSERT ON taken_out WHEN EXISTS (SELECT 1 FROM taken_out WHERE seq = NEW.seq)
BEGIN SELECT RAISE(ABORT, 'A change to what is out of view is kept as it was recorded.'); END;
-- What was taken out and not brought back: each thing's latest change, if it isn't 'brought back'.
CREATE VIEW IF NOT EXISTS taken_out_now AS
SELECT t.item_id FROM taken_out t
WHERE t.change != 'brought back' AND t.seq = (SELECT max(seq) FROM taken_out WHERE item_id = t.item_id);
-- Everything out of view: those, and what goes with a document: its pages (by stamp and by page id), the machine-read words of
-- those pages and the machine-read file entry with its pages. (A page's words banked in the old appendix are the appendix's own
-- and stay.)
CREATE VIEW IF NOT EXISTS hidden_now AS
SELECT item_id FROM taken_out_now
UNION SELECT p.stamp FROM pages p WHERE p.doc_id IN (SELECT item_id FROM taken_out_now)
UNION SELECT p.page_id FROM pages p WHERE p.doc_id IN (SELECT item_id FROM taken_out_now)
UNION SELECT b.bank_id FROM bank b WHERE b.kind IN ('ocr_file', 'ocr_page') AND (
  b.bank_id IN (SELECT p.bank_id FROM pages p WHERE p.doc_id IN (SELECT item_id FROM taken_out_now))
  OR b.bank_id IN (SELECT i.bank_file FROM intakes i WHERE i.doc_id IN (SELECT item_id FROM taken_out_now))
  OR b.parent_id IN (SELECT i.bank_file FROM intakes i WHERE i.doc_id IN (SELECT item_id FROM taken_out_now))
  OR b.parent_id IN (SELECT p.bank_id FROM pages p WHERE p.doc_id IN (SELECT item_id FROM taken_out_now)))
-- the suggestion that made a fact, clock, letter or contradiction that is out of view, and changes suggested to one that is
UNION SELECT from_proposal FROM clocks WHERE from_proposal IS NOT NULL AND clock_id IN (SELECT item_id FROM taken_out_now)
UNION SELECT from_proposal FROM correspondence WHERE from_proposal IS NOT NULL AND corr_id IN (SELECT item_id FROM taken_out_now)
UNION SELECT from_proposal FROM contradictions WHERE from_proposal IS NOT NULL AND d_id IN (SELECT item_id FROM taken_out_now)
UNION SELECT a.object_id FROM audit a WHERE a.action = 'accept' AND json_extract(a.detail_json, '$.fact_id') IN (SELECT item_id FROM taken_out_now)
UNION SELECT proposal_id FROM proposals WHERE kind = 'change' AND json_extract(payload_json, '$.row_id') IN (SELECT item_id FROM taken_out_now);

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

-- The one narrow exception (R101, erase for good): a line may have its words blanked, and nothing else about it changes, when a
-- later take-out line records this line's fingerprint, time, who, kind of change and number, and the blanked words are exactly the
-- placeholder that names that take-out line. A line's fingerprint column is never touched, so every later line still covers it.
CREATE TRIGGER IF NOT EXISTS audit_no_update BEFORE UPDATE ON audit
WHEN NOT (NEW.seq IS OLD.seq AND NEW.at IS OLD.at AND NEW.actor IS OLD.actor AND NEW.action IS OLD.action
          AND NEW.object_id IS OLD.object_id AND NEW.prev_hash IS OLD.prev_hash AND NEW.hash IS OLD.hash
          AND OLD.detail_json NOT LIKE '{"taken out":%' AND OLD.action NOT IN ('take-out', 'bring-back')
          AND EXISTS (SELECT 1 FROM erasing)
          AND json_extract(NEW.detail_json, '$."taken out"') IS NOT NULL
          AND NEW.detail_json = '{"taken out":' || CAST(json_extract(NEW.detail_json, '$."taken out"') AS TEXT) || '}'
          AND EXISTS (SELECT 1 FROM audit t WHERE t.seq = json_extract(NEW.detail_json, '$."taken out"') AND t.seq > OLD.seq
                      AND t.action = 'take-out' AND json_extract(t.detail_json, '$.change') = 'erased'
                      AND json_extract(t.detail_json, '$.blanked."' || OLD.seq || '".hash') = OLD.hash))
BEGIN SELECT RAISE(ABORT, 'The audit log can only be added to, never changed.'); END;
CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON audit
BEGIN SELECT RAISE(ABORT, 'The audit log can only be added to, never changed.'); END;
CREATE TRIGGER IF NOT EXISTS audit_no_replace BEFORE INSERT ON audit WHEN EXISTS (SELECT 1 FROM audit WHERE seq = NEW.seq)
BEGIN SELECT RAISE(ABORT, 'The audit log can only be added to, never changed.'); END;

-- Full-text search. These are filled by arepo.search.rebuild().
CREATE VIRTUAL TABLE IF NOT EXISTS search_index USING fts5(
  kind UNINDEXED,      -- fact | bank | ocr | correspondence | contradiction | legacy | note | statement | front | evidence | draft
  object_id UNINDEXED,
  title,
  text,
  tokenize = 'porter unicode61'
);


-- ============================================================================================ schema 8: the joins
-- Rulings: Andy's standing decisions about how the case is run, each with its status: in force, superseded (by which ruling)
-- or waiting on Andy's word. On the workbench, not in the record: versioned like a front, never ticked.
CREATE TABLE IF NOT EXISTS rulings (
  ruling_id     TEXT PRIMARY KEY,               -- 'RU1', 'RU2', ...
  title         TEXT NOT NULL,
  words         TEXT NOT NULL,                  -- the ruling in its own words
  ruled_on      TEXT,                           -- when it was made, as written
  source        TEXT,                           -- where it was made: a note, a chat, a document
  status        TEXT NOT NULL CHECK (status IN ('in force','superseded','waiting on Andy')),
  superseded_by TEXT,                           -- the ruling that replaced it
  came_from     TEXT,
  version       INTEGER NOT NULL,
  changed_at    TEXT NOT NULL,
  changed_by    TEXT NOT NULL,
  why           TEXT,
  legacy_ref    TEXT
);
CREATE TABLE IF NOT EXISTS ruling_versions (
  ruling_id     TEXT NOT NULL REFERENCES rulings(ruling_id),
  version       INTEGER NOT NULL,
  title         TEXT NOT NULL,
  words         TEXT NOT NULL,
  ruled_on      TEXT,
  source        TEXT,
  status        TEXT NOT NULL,
  superseded_by TEXT,
  came_from     TEXT,
  changed_at    TEXT NOT NULL,
  changed_by    TEXT NOT NULL,
  why           TEXT,
  PRIMARY KEY (ruling_id, version)
);
CREATE TRIGGER IF NOT EXISTS rulings_start_at_one BEFORE INSERT ON rulings WHEN NEW.version != 1
BEGIN SELECT RAISE(ABORT, 'A new ruling starts at version 1.'); END;
CREATE TRIGGER IF NOT EXISTS rulings_keep_first AFTER INSERT ON rulings
BEGIN
  INSERT INTO ruling_versions(ruling_id, version, title, words, ruled_on, source, status, superseded_by, came_from, changed_at, changed_by, why)
  VALUES (NEW.ruling_id, NEW.version, NEW.title, NEW.words, NEW.ruled_on, NEW.source, NEW.status, NEW.superseded_by, NEW.came_from, NEW.changed_at, NEW.changed_by, NEW.why);
END;
CREATE TRIGGER IF NOT EXISTS rulings_one_version_at_a_time BEFORE UPDATE ON rulings
WHEN NEW.version != OLD.version + 1 OR NEW.ruling_id != OLD.ruling_id
BEGIN SELECT RAISE(ABORT, 'A ruling changes only by adding a new version; every version is kept.'); END;
CREATE TRIGGER IF NOT EXISTS rulings_keep_each AFTER UPDATE ON rulings
BEGIN
  INSERT INTO ruling_versions(ruling_id, version, title, words, ruled_on, source, status, superseded_by, came_from, changed_at, changed_by, why)
  VALUES (NEW.ruling_id, NEW.version, NEW.title, NEW.words, NEW.ruled_on, NEW.source, NEW.status, NEW.superseded_by, NEW.came_from, NEW.changed_at, NEW.changed_by, NEW.why);
END;
CREATE TRIGGER IF NOT EXISTS rulings_no_delete BEFORE DELETE ON rulings WHEN NOT EXISTS (SELECT 1 FROM erasing WHERE item_id IN (OLD.ruling_id))
BEGIN SELECT RAISE(ABORT, 'Every ruling is kept. Change its status instead.'); END;
CREATE TRIGGER IF NOT EXISTS ruling_versions_no_update BEFORE UPDATE ON ruling_versions
BEGIN SELECT RAISE(ABORT, 'Every version of a ruling is kept as it was written.'); END;
CREATE TRIGGER IF NOT EXISTS ruling_versions_no_delete BEFORE DELETE ON ruling_versions WHEN NOT EXISTS (SELECT 1 FROM erasing WHERE item_id IN (OLD.ruling_id))
BEGIN SELECT RAISE(ABORT, 'Every version of a ruling is kept as it was written.'); END;
CREATE TRIGGER IF NOT EXISTS rulings_no_replace BEFORE INSERT ON rulings WHEN EXISTS (SELECT 1 FROM rulings WHERE ruling_id = NEW.ruling_id)
BEGIN SELECT RAISE(ABORT, 'A ruling can''t be written over; it changes only by adding a version.'); END;
CREATE TRIGGER IF NOT EXISTS ruling_versions_no_replace BEFORE INSERT ON ruling_versions
WHEN EXISTS (SELECT 1 FROM ruling_versions WHERE ruling_id = NEW.ruling_id AND version = NEW.version)
BEGIN SELECT RAISE(ABORT, 'Every version of a ruling is kept as it was written.'); END;

-- Decisions owed: each question waiting on Andy, what it holds up, and his answer once he gives it.
CREATE TABLE IF NOT EXISTS decisions (
  decision_id TEXT PRIMARY KEY,                 -- 'Q1', 'Q2', ...
  question    TEXT NOT NULL,                    -- what Andy has to decide
  blocks      TEXT,                             -- what waits on his answer
  status      TEXT NOT NULL CHECK (status IN ('open','answered','dropped')),
  answer      TEXT,                             -- his answer, in his words, once given
  asked_on    TEXT,                             -- when it was first put to him, as written
  came_from   TEXT,
  version     INTEGER NOT NULL,
  changed_at  TEXT NOT NULL,
  changed_by  TEXT NOT NULL,
  why         TEXT,
  legacy_ref  TEXT
);
CREATE TABLE IF NOT EXISTS decision_versions (
  decision_id TEXT NOT NULL REFERENCES decisions(decision_id),
  version     INTEGER NOT NULL,
  question    TEXT NOT NULL,
  blocks      TEXT,
  status      TEXT NOT NULL,
  answer      TEXT,
  asked_on    TEXT,
  came_from   TEXT,
  changed_at  TEXT NOT NULL,
  changed_by  TEXT NOT NULL,
  why         TEXT,
  PRIMARY KEY (decision_id, version)
);
CREATE TRIGGER IF NOT EXISTS decisions_start_at_one BEFORE INSERT ON decisions WHEN NEW.version != 1
BEGIN SELECT RAISE(ABORT, 'A new decision owed starts at version 1.'); END;
CREATE TRIGGER IF NOT EXISTS decisions_keep_first AFTER INSERT ON decisions
BEGIN
  INSERT INTO decision_versions(decision_id, version, question, blocks, status, answer, asked_on, came_from, changed_at, changed_by, why)
  VALUES (NEW.decision_id, NEW.version, NEW.question, NEW.blocks, NEW.status, NEW.answer, NEW.asked_on, NEW.came_from, NEW.changed_at, NEW.changed_by, NEW.why);
END;
CREATE TRIGGER IF NOT EXISTS decisions_one_version_at_a_time BEFORE UPDATE ON decisions
WHEN NEW.version != OLD.version + 1 OR NEW.decision_id != OLD.decision_id
BEGIN SELECT RAISE(ABORT, 'A decision owed changes only by adding a new version; every version is kept.'); END;
CREATE TRIGGER IF NOT EXISTS decisions_keep_each AFTER UPDATE ON decisions
BEGIN
  INSERT INTO decision_versions(decision_id, version, question, blocks, status, answer, asked_on, came_from, changed_at, changed_by, why)
  VALUES (NEW.decision_id, NEW.version, NEW.question, NEW.blocks, NEW.status, NEW.answer, NEW.asked_on, NEW.came_from, NEW.changed_at, NEW.changed_by, NEW.why);
END;
CREATE TRIGGER IF NOT EXISTS decisions_no_delete BEFORE DELETE ON decisions WHEN NOT EXISTS (SELECT 1 FROM erasing WHERE item_id IN (OLD.decision_id))
BEGIN SELECT RAISE(ABORT, 'Every decision owed is kept. Change its status instead.'); END;
CREATE TRIGGER IF NOT EXISTS decision_versions_no_update BEFORE UPDATE ON decision_versions
BEGIN SELECT RAISE(ABORT, 'Every version of a decision owed is kept as it was written.'); END;
CREATE TRIGGER IF NOT EXISTS decision_versions_no_delete BEFORE DELETE ON decision_versions WHEN NOT EXISTS (SELECT 1 FROM erasing WHERE item_id IN (OLD.decision_id))
BEGIN SELECT RAISE(ABORT, 'Every version of a decision owed is kept as it was written.'); END;
CREATE TRIGGER IF NOT EXISTS decisions_no_replace BEFORE INSERT ON decisions WHEN EXISTS (SELECT 1 FROM decisions WHERE decision_id = NEW.decision_id)
BEGIN SELECT RAISE(ABORT, 'A decision owed can''t be written over; it changes only by adding a version.'); END;
CREATE TRIGGER IF NOT EXISTS decision_versions_no_replace BEFORE INSERT ON decision_versions
WHEN EXISTS (SELECT 1 FROM decision_versions WHERE decision_id = NEW.decision_id AND version = NEW.version)
BEGIN SELECT RAISE(ABORT, 'Every version of a decision owed is kept as it was written.'); END;

-- How things depend on each other, on the workbench: X waits on Y (X can't happen until Y has), X follows Y (X is planned
-- to come after Y). The order check reads these. Kept as made; one that no longer holds is ended, never deleted.
CREATE TABLE IF NOT EXISTS depends (
  from_id    TEXT NOT NULL,
  kind       TEXT NOT NULL CHECK (kind IN ('waits on','follows')),
  on_id      TEXT NOT NULL,
  why        TEXT,
  added_at   TEXT NOT NULL,
  added_by   TEXT NOT NULL,
  ended_at   TEXT,
  ended_by   TEXT,
  ended_why  TEXT,
  PRIMARY KEY (from_id, kind, on_id),
  CHECK (from_id != on_id)
);
CREATE INDEX IF NOT EXISTS depends_on ON depends(on_id);
CREATE TRIGGER IF NOT EXISTS depends_only_ended BEFORE UPDATE ON depends
WHEN NOT (OLD.ended_at IS NULL AND NEW.ended_at IS NOT NULL AND NEW.from_id = OLD.from_id AND NEW.kind = OLD.kind
          AND NEW.on_id = OLD.on_id AND NEW.why IS OLD.why AND NEW.added_at = OLD.added_at AND NEW.added_by = OLD.added_by)
BEGIN SELECT RAISE(ABORT, 'A dependency is kept as it was made; one that no longer holds is ended, once.'); END;
CREATE TRIGGER IF NOT EXISTS depends_no_delete BEFORE DELETE ON depends WHEN NOT EXISTS (SELECT 1 FROM erasing WHERE item_id IN (OLD.from_id, OLD.on_id))
BEGIN SELECT RAISE(ABORT, 'A dependency is kept as it was made; one that no longer holds is ended, not deleted.'); END;

-- When each outside channel was last read in full (Gmail, the court portal, e-filing, paper mail, Proton), by whom and how.
CREATE TABLE IF NOT EXISTS channel_reads (
  read_no     INTEGER PRIMARY KEY AUTOINCREMENT,
  channel     TEXT NOT NULL,
  read_at     TEXT NOT NULL,                    -- when the read happened (ISO, with its zone)
  read_by     TEXT NOT NULL,
  how         TEXT,                             -- the tool used, or the person's word
  note        TEXT,
  recorded_at TEXT NOT NULL
);
CREATE TRIGGER IF NOT EXISTS channel_reads_no_update BEFORE UPDATE ON channel_reads
BEGIN SELECT RAISE(ABORT, 'A channel read is kept as recorded.'); END;
CREATE TRIGGER IF NOT EXISTS channel_reads_no_delete BEFORE DELETE ON channel_reads
BEGIN SELECT RAISE(ABORT, 'A channel read is kept as recorded.'); END;

-- Schema 9 (Andy, 11 November 2026: "keep the original labels"). The old record's own words for a moved-in item: a theory's
-- Status cell (REJECTED, SUPERSEDED, ADOPTED ...), an evidence row's status words (HELD, LOCATED, CLOSED ...). Arepo's own
-- status stays underneath for sorting; this is what a person reads. Set once, never changed or removed.
CREATE TABLE IF NOT EXISTS labels (
  object_id  TEXT PRIMARY KEY,                -- the note (N12) or evidence item (L10) it belongs to
  words      TEXT NOT NULL,                   -- the old record's own words, as written
  came_from  TEXT NOT NULL,                   -- where in the old record they were read
  added_at   TEXT NOT NULL,
  added_by   TEXT NOT NULL
);
CREATE TRIGGER IF NOT EXISTS labels_no_update BEFORE UPDATE ON labels
BEGIN SELECT RAISE(ABORT, 'A label is the old record''s own words: once set, it never changes.'); END;
CREATE TRIGGER IF NOT EXISTS labels_no_delete BEFORE DELETE ON labels WHEN NOT EXISTS (SELECT 1 FROM erasing WHERE item_id IN (OLD.object_id))
BEGIN SELECT RAISE(ABORT, 'A label is the old record''s own words: it is kept.'); END;
CREATE TRIGGER IF NOT EXISTS labels_no_replace BEFORE INSERT ON labels WHEN EXISTS (SELECT 1 FROM labels WHERE object_id = NEW.object_id)
BEGIN SELECT RAISE(ABORT, 'A label is the old record''s own words: once set, it never changes.'); END;

-- Schema 9 (the outside review of 10 November 2026, B1-B4 and C1): what the record says in its own words is kept, and the log
-- vouches for it. A fact with its sources, a banked text, a document with its pages and a section of the old record are each
-- fingerprinted when Arepo writes them; the log entry made at the same time carries one fingerprint of the set. The record
-- check works each one out again (arepo/prints.py). The triggers below refuse the ordinary ways of changing them.
CREATE TABLE IF NOT EXISTS prints (
  object_id TEXT NOT NULL,                    -- F0012, S6.13, DOC0004, a section's id
  kind      TEXT NOT NULL CHECK (kind IN ('fact','bank','document','legacy_section')),
  sha256    TEXT NOT NULL,                    -- its fingerprint as it stood when it was written
  seq       INTEGER NOT NULL,                 -- the log entry that vouches for it
  PRIMARY KEY (object_id, kind, seq)
);
CREATE TRIGGER IF NOT EXISTS prints_no_update BEFORE UPDATE ON prints
BEGIN SELECT RAISE(ABORT, 'A fingerprint the log vouched for is kept as it was made.'); END;
CREATE TRIGGER IF NOT EXISTS prints_no_delete BEFORE DELETE ON prints
BEGIN SELECT RAISE(ABORT, 'A fingerprint the log vouched for is kept as it was made.'); END;
CREATE TRIGGER IF NOT EXISTS prints_no_replace BEFORE INSERT ON prints
WHEN EXISTS (SELECT 1 FROM prints WHERE object_id = NEW.object_id AND kind = NEW.kind AND seq = NEW.seq)
BEGIN SELECT RAISE(ABORT, 'A fingerprint the log vouched for is kept as it was made.'); END;

CREATE TRIGGER IF NOT EXISTS facts_kept BEFORE UPDATE ON facts
BEGIN SELECT RAISE(ABORT, 'A fact is kept as it went into the record. One that''s wrong is answered by another fact, ticked in.'); END;
CREATE TRIGGER IF NOT EXISTS facts_no_delete BEFORE DELETE ON facts WHEN NOT EXISTS (SELECT 1 FROM erasing WHERE item_id IN (OLD.fact_id))
BEGIN SELECT RAISE(ABORT, 'Facts are kept. One that''s wrong is answered by another fact, ticked in.'); END;
CREATE TRIGGER IF NOT EXISTS facts_no_replace BEFORE INSERT ON facts WHEN EXISTS (SELECT 1 FROM facts WHERE fact_id = NEW.fact_id)
BEGIN SELECT RAISE(ABORT, 'A fact is kept as it went into the record: one can''t be written over.'); END;
-- A reference the import couldn't place yet may be marked found once, by the import; nothing else about it changes.
CREATE TRIGGER IF NOT EXISTS fact_sources_kept BEFORE UPDATE ON fact_sources
WHEN NOT (OLD.resolved = 0 AND NEW.resolved = 1 AND NEW.source_id = OLD.source_id AND NEW.fact_id = OLD.fact_id
          AND NEW.ref_text = OLD.ref_text AND NEW.ref_kind = OLD.ref_kind AND NEW.note IS OLD.note)
BEGIN SELECT RAISE(ABORT, 'What a fact rests on is kept as it went into the record.'); END;
CREATE TRIGGER IF NOT EXISTS fact_sources_no_delete BEFORE DELETE ON fact_sources WHEN NOT EXISTS (SELECT 1 FROM erasing WHERE item_id IN (OLD.fact_id))
BEGIN SELECT RAISE(ABORT, 'What a fact rests on is kept as it went into the record.'); END;
CREATE TRIGGER IF NOT EXISTS fact_sources_no_replace BEFORE INSERT ON fact_sources
WHEN EXISTS (SELECT 1 FROM fact_sources WHERE source_id = NEW.source_id)
BEGIN SELECT RAISE(ABORT, 'What a fact rests on is kept as it went into the record: it can''t be written over.'); END;

-- Banked text is kept word for word. The one change allowed: an OCR file's empty text is filled in at the end of intake.
CREATE TRIGGER IF NOT EXISTS bank_kept BEFORE UPDATE ON bank
WHEN NOT (OLD.text = '' AND NEW.bank_id = OLD.bank_id AND NEW.kind = OLD.kind AND NEW.label = OLD.label AND NEW.title = OLD.title
          AND NEW.parent_id IS OLD.parent_id AND NEW.line_start IS OLD.line_start AND NEW.line_end IS OLD.line_end
          AND NEW.legacy_ref IS OLD.legacy_ref AND NEW.grade IS OLD.grade AND NEW.page_num IS OLD.page_num
          AND NEW.added_at IS OLD.added_at)
BEGIN SELECT RAISE(ABORT, 'Banked text is kept word for word as it went into the record.'); END;
CREATE TRIGGER IF NOT EXISTS bank_no_delete BEFORE DELETE ON bank WHEN NOT EXISTS (SELECT 1 FROM erasing WHERE item_id IN (OLD.bank_id))
BEGIN SELECT RAISE(ABORT, 'Banked text is kept word for word as it went into the record.'); END;
CREATE TRIGGER IF NOT EXISTS bank_no_replace BEFORE INSERT ON bank WHEN EXISTS (SELECT 1 FROM bank WHERE bank_id = NEW.bank_id)
BEGIN SELECT RAISE(ABORT, 'Banked text is kept word for word: it can''t be written over.'); END;

-- A document keeps its file, name and fingerprint; where its file sits now, and how that was confirmed, are recorded as found.
CREATE TRIGGER IF NOT EXISTS documents_kept BEFORE UPDATE OF doc_id, case_id, file_name, file_path, sha256, container_type,
  source_location, added_at, legacy_ref ON documents
WHEN NOT (NEW.doc_id IS OLD.doc_id AND NEW.case_id IS OLD.case_id AND NEW.file_name IS OLD.file_name AND NEW.file_path IS OLD.file_path
          AND NEW.sha256 IS OLD.sha256 AND NEW.container_type IS OLD.container_type AND NEW.source_location IS OLD.source_location
          AND NEW.added_at IS OLD.added_at AND NEW.legacy_ref IS OLD.legacy_ref)
BEGIN SELECT RAISE(ABORT, 'A document is kept as it went into the record: its file, name and fingerprint never change.'); END;
CREATE TRIGGER IF NOT EXISTS documents_no_delete BEFORE DELETE ON documents WHEN NOT EXISTS (SELECT 1 FROM erasing WHERE item_id IN (OLD.doc_id))
BEGIN SELECT RAISE(ABORT, 'Documents are kept.'); END;
CREATE TRIGGER IF NOT EXISTS documents_no_replace BEFORE INSERT ON documents WHEN EXISTS (SELECT 1 FROM documents WHERE doc_id = NEW.doc_id)
BEGIN SELECT RAISE(ABORT, 'A document is kept as it went into the record: one can''t be written over.'); END;
CREATE TRIGGER IF NOT EXISTS pages_kept BEFORE UPDATE OF page_id, doc_id, page_num, stamp, legacy_ref ON pages
WHEN NOT (NEW.page_id IS OLD.page_id AND NEW.doc_id IS OLD.doc_id AND NEW.page_num IS OLD.page_num AND NEW.stamp IS OLD.stamp
          AND NEW.legacy_ref IS OLD.legacy_ref)
BEGIN SELECT RAISE(ABORT, 'A page keeps its stamp and its place in its document.'); END;
CREATE TRIGGER IF NOT EXISTS pages_no_delete BEFORE DELETE ON pages WHEN NOT EXISTS (SELECT 1 FROM erasing WHERE item_id IN (OLD.doc_id, OLD.page_id))
BEGIN SELECT RAISE(ABORT, 'Pages are kept: a stamp is issued once and never reused.'); END;
CREATE TRIGGER IF NOT EXISTS pages_no_replace BEFORE INSERT ON pages WHEN EXISTS (SELECT 1 FROM pages WHERE page_id = NEW.page_id)
BEGIN SELECT RAISE(ABORT, 'Pages are kept: a stamp is issued once and never reused.'); END;

CREATE TRIGGER IF NOT EXISTS legacy_sections_kept BEFORE UPDATE OF section_id, heading, text, line_start, line_end, source_file ON legacy_sections
WHEN NOT (NEW.section_id IS OLD.section_id AND NEW.heading IS OLD.heading AND NEW.text IS OLD.text AND NEW.line_start IS OLD.line_start
          AND NEW.line_end IS OLD.line_end AND NEW.source_file IS OLD.source_file)
BEGIN SELECT RAISE(ABORT, 'A section of the old record is kept word for word.'); END;
CREATE TRIGGER IF NOT EXISTS legacy_sections_no_delete BEFORE DELETE ON legacy_sections
BEGIN SELECT RAISE(ABORT, 'A section of the old record is kept word for word.'); END;
CREATE TRIGGER IF NOT EXISTS legacy_sections_no_replace BEFORE INSERT ON legacy_sections
WHEN EXISTS (SELECT 1 FROM legacy_sections WHERE section_id = NEW.section_id)
BEGIN SELECT RAISE(ABORT, 'A section of the old record is kept word for word: it can''t be written over.'); END;

-- The same replacement hole, closed in the tables that came later (B3, B4).
CREATE TRIGGER IF NOT EXISTS depends_no_replace BEFORE INSERT ON depends
WHEN EXISTS (SELECT 1 FROM depends WHERE from_id = NEW.from_id AND kind = NEW.kind AND on_id = NEW.on_id)
BEGIN SELECT RAISE(ABORT, 'A dependency is kept as it was made: it can''t be written over.'); END;
CREATE TRIGGER IF NOT EXISTS channel_reads_no_replace BEFORE INSERT ON channel_reads
WHEN EXISTS (SELECT 1 FROM channel_reads WHERE read_no = NEW.read_no)
BEGIN SELECT RAISE(ABORT, 'A channel read is kept as recorded: it can''t be written over.'); END;
CREATE TRIGGER IF NOT EXISTS row_versions_no_replace BEFORE INSERT ON row_versions
WHEN EXISTS (SELECT 1 FROM row_versions WHERE row_id = NEW.row_id AND version = NEW.version)
BEGIN SELECT RAISE(ABORT, 'Every version is kept as made: it can''t be written over.'); END;

-- A proposal is kept as proposed: what a person ticks is exactly what was put to them (the outside review's C5). Only its
-- decision is written, once, while it's pending.
CREATE TRIGGER IF NOT EXISTS proposals_kept BEFORE UPDATE ON proposals
WHEN NOT (OLD.status = 'pending' AND NEW.proposal_id = OLD.proposal_id AND NEW.kind = OLD.kind AND NEW.payload_json = OLD.payload_json
          AND NEW.proposed_by = OLD.proposed_by AND NEW.proposed_at = OLD.proposed_at)
BEGIN SELECT RAISE(ABORT, 'A proposal is kept as it was proposed; only its decision is written, once.'); END;
CREATE TRIGGER IF NOT EXISTS proposals_no_delete BEFORE DELETE ON proposals WHEN NOT EXISTS (SELECT 1 FROM erasing WHERE item_id IN (OLD.proposal_id))
BEGIN SELECT RAISE(ABORT, 'Proposals are kept, decided or not.'); END;
CREATE TRIGGER IF NOT EXISTS proposals_no_replace BEFORE INSERT ON proposals WHEN EXISTS (SELECT 1 FROM proposals WHERE proposal_id = NEW.proposal_id)
BEGIN SELECT RAISE(ABORT, 'A proposal is kept as it was proposed: one can''t be written over.'); END;

-- ---------------------------------------------------------------------------------------------- version 12: the four tables
-- Docket: one row per entry in the court's register of actions. Changed by the Record and court lane only; a working record, never a fact.
-- Ids DK1, DK2, ... Paper columns hold plain ids (no foreign key), checked in code and by the checker.
CREATE TABLE IF NOT EXISTS docket (
  docket_id      TEXT PRIMARY KEY,
  roa_no         TEXT,
  filed_on       TEXT NOT NULL,
  entry_text     TEXT NOT NULL,
  entry_kind     TEXT NOT NULL CHECK (entry_kind IN ('filing', 'order', 'minute order', 'notice', 'hearing set', 'judgment', 'proof of service', 'other', 'not sorted')),
  party          TEXT,
  doc_id         TEXT,
  first_stamp    TEXT,
  last_stamp     TEXT,
  register_stamp TEXT,
  state          TEXT NOT NULL CHECK (state IN ('paper held', 'paper not held', 'no paper', 'set aside')),
  came_from      TEXT,
  version        INTEGER NOT NULL,
  changed_at     TEXT NOT NULL,
  changed_by     TEXT NOT NULL,
  why            TEXT,
  CHECK (doc_id IS NOT NULL OR register_stamp IS NOT NULL)
);
CREATE TABLE IF NOT EXISTS docket_versions (
  docket_id      TEXT NOT NULL REFERENCES docket(docket_id),
  version        INTEGER NOT NULL,
  roa_no         TEXT,
  filed_on       TEXT NOT NULL,
  entry_text     TEXT NOT NULL,
  entry_kind     TEXT NOT NULL,
  party          TEXT,
  doc_id         TEXT,
  first_stamp    TEXT,
  last_stamp     TEXT,
  register_stamp TEXT,
  state          TEXT NOT NULL,
  came_from      TEXT,
  changed_at     TEXT NOT NULL,
  changed_by     TEXT NOT NULL,
  why            TEXT,
  PRIMARY KEY (docket_id, version)
);
CREATE UNIQUE INDEX IF NOT EXISTS docket_roa_no ON docket(roa_no) WHERE roa_no IS NOT NULL;
CREATE INDEX IF NOT EXISTS docket_filed_on ON docket(filed_on);
CREATE INDEX IF NOT EXISTS docket_doc ON docket(doc_id);
CREATE TRIGGER IF NOT EXISTS docket_start_at_one BEFORE INSERT ON docket WHEN NEW.version != 1
BEGIN SELECT RAISE(ABORT, 'A new docket entry starts at version 1.'); END;
CREATE TRIGGER IF NOT EXISTS docket_keep_first AFTER INSERT ON docket
BEGIN
  INSERT INTO docket_versions(docket_id, version, roa_no, filed_on, entry_text, entry_kind, party, doc_id, first_stamp, last_stamp, register_stamp, state, came_from, changed_at, changed_by, why)
  VALUES (NEW.docket_id, NEW.version, NEW.roa_no, NEW.filed_on, NEW.entry_text, NEW.entry_kind, NEW.party, NEW.doc_id, NEW.first_stamp, NEW.last_stamp, NEW.register_stamp, NEW.state, NEW.came_from, NEW.changed_at, NEW.changed_by, NEW.why);
END;
CREATE TRIGGER IF NOT EXISTS docket_one_version_at_a_time BEFORE UPDATE ON docket
WHEN NEW.version != OLD.version + 1 OR NEW.docket_id != OLD.docket_id
BEGIN SELECT RAISE(ABORT, 'A docket entry changes only by adding a new version; every version is kept.'); END;
CREATE TRIGGER IF NOT EXISTS docket_keep_each AFTER UPDATE ON docket
BEGIN
  INSERT INTO docket_versions(docket_id, version, roa_no, filed_on, entry_text, entry_kind, party, doc_id, first_stamp, last_stamp, register_stamp, state, came_from, changed_at, changed_by, why)
  VALUES (NEW.docket_id, NEW.version, NEW.roa_no, NEW.filed_on, NEW.entry_text, NEW.entry_kind, NEW.party, NEW.doc_id, NEW.first_stamp, NEW.last_stamp, NEW.register_stamp, NEW.state, NEW.came_from, NEW.changed_at, NEW.changed_by, NEW.why);
END;
CREATE TRIGGER IF NOT EXISTS docket_no_delete BEFORE DELETE ON docket WHEN NOT EXISTS (SELECT 1 FROM erasing WHERE item_id IN (OLD.docket_id))
BEGIN SELECT RAISE(ABORT, 'Docket entries are kept. Change one by adding a version.'); END;
CREATE TRIGGER IF NOT EXISTS docket_versions_no_update BEFORE UPDATE ON docket_versions
BEGIN SELECT RAISE(ABORT, 'Every version of a docket entry is kept as it was written.'); END;
CREATE TRIGGER IF NOT EXISTS docket_versions_no_delete BEFORE DELETE ON docket_versions WHEN NOT EXISTS (SELECT 1 FROM erasing WHERE item_id IN (OLD.docket_id))
BEGIN SELECT RAISE(ABORT, 'Every version of a docket entry is kept as it was written.'); END;
CREATE TRIGGER IF NOT EXISTS docket_no_replace BEFORE INSERT ON docket WHEN EXISTS (SELECT 1 FROM docket WHERE docket_id = NEW.docket_id)
BEGIN SELECT RAISE(ABORT, 'Docket entries are kept: one can''t be written over. A docket entry changes only by adding a version.'); END;
CREATE TRIGGER IF NOT EXISTS docket_versions_no_replace BEFORE INSERT ON docket_versions
WHEN EXISTS (SELECT 1 FROM docket_versions WHERE docket_id = NEW.docket_id AND version = NEW.version)
BEGIN SELECT RAISE(ABORT, 'Every version of a docket entry is kept as it was written.'); END;


-- Discovery: every request, response and deposition, in both directions. Changed by the Discovery lane only; a working record, never a fact.
-- Ids DV1, DV2, ... due_on, rule_text and clock_proposal are written only by the clock tools; the clock itself is never here.
CREATE TABLE IF NOT EXISTS discovery (
  discovery_id   TEXT PRIMARY KEY,
  role           TEXT NOT NULL CHECK (role IN ('request','response','deposition')),
  direction      TEXT NOT NULL CHECK (direction IN ('ours to them','theirs to us')),
  kind           TEXT NOT NULL CHECK (kind IN ('interrogatories', 'requests for production', 'requests for admission', 'requests for inspection', 'deposition notice', 'subpoena', 'other')),
  set_no         TEXT,
  title          TEXT NOT NULL,
  party          TEXT,
  in_reply_to    TEXT,
  draft_id       TEXT,
  paper_doc      TEXT,
  transcript_doc TEXT,
  proof_stamp    TEXT,
  served_on      TEXT,
  served_how     TEXT,
  due_on         TEXT,
  rule_text      TEXT,
  event_on       TEXT,
  clock_proposal TEXT,
  status         TEXT NOT NULL CHECK (status IN ('planned', 'served', 'noticed', 'responded', 'in dispute', 'taken', 'transcript held', 'done', 'cancelled', 'withdrawn')),
  body           TEXT,
  came_from      TEXT,
  version        INTEGER NOT NULL,
  changed_at     TEXT NOT NULL,
  changed_by     TEXT NOT NULL,
  why            TEXT
);
CREATE TABLE IF NOT EXISTS discovery_versions (
  discovery_id   TEXT NOT NULL REFERENCES discovery(discovery_id),
  version        INTEGER NOT NULL,
  role           TEXT NOT NULL,
  direction      TEXT NOT NULL,
  kind           TEXT NOT NULL,
  set_no         TEXT,
  title          TEXT NOT NULL,
  party          TEXT,
  in_reply_to    TEXT,
  draft_id       TEXT,
  paper_doc      TEXT,
  transcript_doc TEXT,
  proof_stamp    TEXT,
  served_on      TEXT,
  served_how     TEXT,
  due_on         TEXT,
  rule_text      TEXT,
  event_on       TEXT,
  clock_proposal TEXT,
  status         TEXT NOT NULL,
  body           TEXT,
  came_from      TEXT,
  changed_at     TEXT NOT NULL,
  changed_by     TEXT NOT NULL,
  why            TEXT,
  PRIMARY KEY (discovery_id, version)
);
CREATE INDEX IF NOT EXISTS discovery_reply ON discovery(in_reply_to);
CREATE INDEX IF NOT EXISTS discovery_paper ON discovery(paper_doc);
CREATE TRIGGER IF NOT EXISTS discovery_start_at_one BEFORE INSERT ON discovery WHEN NEW.version != 1
BEGIN SELECT RAISE(ABORT, 'A new discovery item starts at version 1.'); END;
CREATE TRIGGER IF NOT EXISTS discovery_keep_first AFTER INSERT ON discovery
BEGIN
  INSERT INTO discovery_versions(discovery_id, version, role, direction, kind, set_no, title, party, in_reply_to, draft_id, paper_doc, transcript_doc, proof_stamp, served_on, served_how, due_on, rule_text, event_on, clock_proposal, status, body, came_from, changed_at, changed_by, why)
  VALUES (NEW.discovery_id, NEW.version, NEW.role, NEW.direction, NEW.kind, NEW.set_no, NEW.title, NEW.party, NEW.in_reply_to, NEW.draft_id, NEW.paper_doc, NEW.transcript_doc, NEW.proof_stamp, NEW.served_on, NEW.served_how, NEW.due_on, NEW.rule_text, NEW.event_on, NEW.clock_proposal, NEW.status, NEW.body, NEW.came_from, NEW.changed_at, NEW.changed_by, NEW.why);
END;
CREATE TRIGGER IF NOT EXISTS discovery_one_version_at_a_time BEFORE UPDATE ON discovery
WHEN NEW.version != OLD.version + 1 OR NEW.discovery_id != OLD.discovery_id
BEGIN SELECT RAISE(ABORT, 'A discovery item changes only by adding a new version; every version is kept.'); END;
CREATE TRIGGER IF NOT EXISTS discovery_keep_each AFTER UPDATE ON discovery
BEGIN
  INSERT INTO discovery_versions(discovery_id, version, role, direction, kind, set_no, title, party, in_reply_to, draft_id, paper_doc, transcript_doc, proof_stamp, served_on, served_how, due_on, rule_text, event_on, clock_proposal, status, body, came_from, changed_at, changed_by, why)
  VALUES (NEW.discovery_id, NEW.version, NEW.role, NEW.direction, NEW.kind, NEW.set_no, NEW.title, NEW.party, NEW.in_reply_to, NEW.draft_id, NEW.paper_doc, NEW.transcript_doc, NEW.proof_stamp, NEW.served_on, NEW.served_how, NEW.due_on, NEW.rule_text, NEW.event_on, NEW.clock_proposal, NEW.status, NEW.body, NEW.came_from, NEW.changed_at, NEW.changed_by, NEW.why);
END;
CREATE TRIGGER IF NOT EXISTS discovery_no_delete BEFORE DELETE ON discovery WHEN NOT EXISTS (SELECT 1 FROM erasing WHERE item_id IN (OLD.discovery_id))
BEGIN SELECT RAISE(ABORT, 'Discovery items are kept. Change one by adding a version.'); END;
CREATE TRIGGER IF NOT EXISTS discovery_versions_no_update BEFORE UPDATE ON discovery_versions
BEGIN SELECT RAISE(ABORT, 'Every version of a discovery item is kept as it was written.'); END;
CREATE TRIGGER IF NOT EXISTS discovery_versions_no_delete BEFORE DELETE ON discovery_versions WHEN NOT EXISTS (SELECT 1 FROM erasing WHERE item_id IN (OLD.discovery_id))
BEGIN SELECT RAISE(ABORT, 'Every version of a discovery item is kept as it was written.'); END;
CREATE TRIGGER IF NOT EXISTS discovery_no_replace BEFORE INSERT ON discovery WHEN EXISTS (SELECT 1 FROM discovery WHERE discovery_id = NEW.discovery_id)
BEGIN SELECT RAISE(ABORT, 'Discovery items are kept: one can''t be written over. A discovery item changes only by adding a version.'); END;
CREATE TRIGGER IF NOT EXISTS discovery_versions_no_replace BEFORE INSERT ON discovery_versions
WHEN EXISTS (SELECT 1 FROM discovery_versions WHERE discovery_id = NEW.discovery_id AND version = NEW.version)
BEGIN SELECT RAISE(ABORT, 'Every version of a discovery item is kept as it was written.'); END;


-- Authorities: each case, statute or rule relied on, checked once, linked to where it is used (authority_uses, below). Changed by the
-- Strategy and Drafting and filing lanes; a working record, never a fact. Ids AU1, AU2, ...
CREATE TABLE IF NOT EXISTS authorities (
  authority_id   TEXT PRIMARY KEY,
  kind           TEXT NOT NULL CHECK (kind IN ('case', 'statute', 'rule', 'regulation', 'other')),
  citation       TEXT NOT NULL,
  name           TEXT,
  pinpoint       TEXT,
  says           TEXT,
  quote          TEXT,
  copy_doc       TEXT,
  copy_stamp     TEXT,
  status         TEXT NOT NULL CHECK (status IN ('not checked', 'checked', 'needs re-check', 'dropped')),
  good_law       TEXT NOT NULL CHECK (good_law IN ('not known', 'good law', 'questioned', 'overruled or superseded')),
  checked_by     TEXT,
  checked_at     TEXT,
  how_checked    TEXT,
  good_law_note  TEXT,
  came_from      TEXT,
  version        INTEGER NOT NULL,
  changed_at     TEXT NOT NULL,
  changed_by     TEXT NOT NULL,
  why            TEXT
);
CREATE TABLE IF NOT EXISTS authority_versions (
  authority_id   TEXT NOT NULL REFERENCES authorities(authority_id),
  version        INTEGER NOT NULL,
  kind           TEXT NOT NULL,
  citation       TEXT NOT NULL,
  name           TEXT,
  pinpoint       TEXT,
  says           TEXT,
  quote          TEXT,
  copy_doc       TEXT,
  copy_stamp     TEXT,
  status         TEXT NOT NULL,
  good_law       TEXT NOT NULL,
  checked_by     TEXT,
  checked_at     TEXT,
  how_checked    TEXT,
  good_law_note  TEXT,
  came_from      TEXT,
  changed_at     TEXT NOT NULL,
  changed_by     TEXT NOT NULL,
  why            TEXT,
  PRIMARY KEY (authority_id, version)
);
CREATE INDEX IF NOT EXISTS authorities_copy ON authorities(copy_doc);
CREATE TRIGGER IF NOT EXISTS authority_start_at_one BEFORE INSERT ON authorities WHEN NEW.version != 1
BEGIN SELECT RAISE(ABORT, 'A new authority starts at version 1.'); END;
CREATE TRIGGER IF NOT EXISTS authority_keep_first AFTER INSERT ON authorities
BEGIN
  INSERT INTO authority_versions(authority_id, version, kind, citation, name, pinpoint, says, quote, copy_doc, copy_stamp, status, good_law, checked_by, checked_at, how_checked, good_law_note, came_from, changed_at, changed_by, why)
  VALUES (NEW.authority_id, NEW.version, NEW.kind, NEW.citation, NEW.name, NEW.pinpoint, NEW.says, NEW.quote, NEW.copy_doc, NEW.copy_stamp, NEW.status, NEW.good_law, NEW.checked_by, NEW.checked_at, NEW.how_checked, NEW.good_law_note, NEW.came_from, NEW.changed_at, NEW.changed_by, NEW.why);
END;
CREATE TRIGGER IF NOT EXISTS authority_one_version_at_a_time BEFORE UPDATE ON authorities
WHEN NEW.version != OLD.version + 1 OR NEW.authority_id != OLD.authority_id
BEGIN SELECT RAISE(ABORT, 'An authority changes only by adding a new version; every version is kept.'); END;
CREATE TRIGGER IF NOT EXISTS authority_keep_each AFTER UPDATE ON authorities
BEGIN
  INSERT INTO authority_versions(authority_id, version, kind, citation, name, pinpoint, says, quote, copy_doc, copy_stamp, status, good_law, checked_by, checked_at, how_checked, good_law_note, came_from, changed_at, changed_by, why)
  VALUES (NEW.authority_id, NEW.version, NEW.kind, NEW.citation, NEW.name, NEW.pinpoint, NEW.says, NEW.quote, NEW.copy_doc, NEW.copy_stamp, NEW.status, NEW.good_law, NEW.checked_by, NEW.checked_at, NEW.how_checked, NEW.good_law_note, NEW.came_from, NEW.changed_at, NEW.changed_by, NEW.why);
END;
CREATE TRIGGER IF NOT EXISTS authority_no_delete BEFORE DELETE ON authorities WHEN NOT EXISTS (SELECT 1 FROM erasing WHERE item_id IN (OLD.authority_id))
BEGIN SELECT RAISE(ABORT, 'Authorities are kept. Change one by adding a version.'); END;
CREATE TRIGGER IF NOT EXISTS authority_versions_no_update BEFORE UPDATE ON authority_versions
BEGIN SELECT RAISE(ABORT, 'Every version of a authority is kept as it was written.'); END;
CREATE TRIGGER IF NOT EXISTS authority_versions_no_delete BEFORE DELETE ON authority_versions WHEN NOT EXISTS (SELECT 1 FROM erasing WHERE item_id IN (OLD.authority_id))
BEGIN SELECT RAISE(ABORT, 'Every version of a authority is kept as it was written.'); END;
CREATE TRIGGER IF NOT EXISTS authority_no_replace BEFORE INSERT ON authorities WHEN EXISTS (SELECT 1 FROM authorities WHERE authority_id = NEW.authority_id)
BEGIN SELECT RAISE(ABORT, 'Authorities are kept: one can''t be written over. An authority changes only by adding a version.'); END;
CREATE TRIGGER IF NOT EXISTS authority_versions_no_replace BEFORE INSERT ON authority_versions
WHEN EXISTS (SELECT 1 FROM authority_versions WHERE authority_id = NEW.authority_id AND version = NEW.version)
BEGIN SELECT RAISE(ABORT, 'Every version of a authority is kept as it was written.'); END;


-- Where an authority is used: a draft (DR#), a front (FR#) or a note (N#), and where in it. Kept as made like `depends`: only the end of a use
-- may be written, once; a use is deleted only by an erase for good (of the authority, or of what it is used in).
CREATE TABLE IF NOT EXISTS authority_uses (
  authority_id TEXT NOT NULL,
  used_in      TEXT NOT NULL,
  file_no      INTEGER,
  where_text   TEXT NOT NULL,
  added_at     TEXT NOT NULL,
  added_by     TEXT NOT NULL,
  ended_at     TEXT,
  ended_by     TEXT,
  ended_why    TEXT,
  PRIMARY KEY (authority_id, used_in, where_text),
  CHECK (authority_id != used_in)
);
CREATE INDEX IF NOT EXISTS authority_uses_in ON authority_uses(used_in);
CREATE TRIGGER IF NOT EXISTS authority_uses_only_ended BEFORE UPDATE ON authority_uses
WHEN NOT (OLD.ended_at IS NULL AND NEW.ended_at IS NOT NULL AND NEW.authority_id = OLD.authority_id AND NEW.used_in = OLD.used_in
          AND NEW.where_text = OLD.where_text AND NEW.file_no IS OLD.file_no AND NEW.added_at = OLD.added_at AND NEW.added_by = OLD.added_by)
BEGIN SELECT RAISE(ABORT, 'A use of an authority is kept as it was made; one that no longer holds is ended, once.'); END;
CREATE TRIGGER IF NOT EXISTS authority_uses_no_delete BEFORE DELETE ON authority_uses WHEN NOT EXISTS (SELECT 1 FROM erasing WHERE item_id IN (OLD.authority_id, OLD.used_in))
BEGIN SELECT RAISE(ABORT, 'A use of an authority is kept as it was made; one that no longer holds is ended, not deleted.'); END;

-- Costs: what Andy has paid and what is claimed from the other side, each tied to a document in the record. Changed by the Settlement lane
-- only; a working record, never a fact. Ids CT1, CT2, ... Amounts are whole cents; totals are worked out when read, never stored.
CREATE TABLE IF NOT EXISTS costs (
  cost_id        TEXT PRIMARY KEY,
  direction      TEXT NOT NULL CHECK (direction IN ('paid by us','claimed from other side')),
  category       TEXT NOT NULL,
  description    TEXT NOT NULL,
  amount_cents   INTEGER NOT NULL CHECK (amount_cents >= 0),
  currency       TEXT NOT NULL DEFAULT 'USD',
  incurred_on    TEXT NOT NULL,
  payee          TEXT,
  proof_doc      TEXT NOT NULL,
  proof_stamp    TEXT,
  status         TEXT NOT NULL CHECK (status IN ('paid', 'refunded', 'claimed', 'allowed', 'reduced', 'disallowed', 'recovered', 'withdrawn')),
  allowed_cents  INTEGER CHECK (allowed_cents IS NULL OR allowed_cents >= 0),
  ruling_stamp   TEXT,
  paid_on        TEXT,
  came_from      TEXT,
  version        INTEGER NOT NULL,
  changed_at     TEXT NOT NULL,
  changed_by     TEXT NOT NULL,
  why            TEXT,
  CHECK ((direction = 'paid by us' AND status IN ('paid', 'refunded')) OR (direction = 'claimed from other side' AND status IN ('claimed', 'allowed', 'reduced', 'disallowed', 'recovered', 'withdrawn')))
);
CREATE TABLE IF NOT EXISTS cost_versions (
  cost_id        TEXT NOT NULL REFERENCES costs(cost_id),
  version        INTEGER NOT NULL,
  direction      TEXT NOT NULL,
  category       TEXT NOT NULL,
  description    TEXT NOT NULL,
  amount_cents   INTEGER NOT NULL,
  currency       TEXT NOT NULL,
  incurred_on    TEXT NOT NULL,
  payee          TEXT,
  proof_doc      TEXT NOT NULL,
  proof_stamp    TEXT,
  status         TEXT NOT NULL,
  allowed_cents  INTEGER,
  ruling_stamp   TEXT,
  paid_on        TEXT,
  came_from      TEXT,
  changed_at     TEXT NOT NULL,
  changed_by     TEXT NOT NULL,
  why            TEXT,
  PRIMARY KEY (cost_id, version)
);
CREATE INDEX IF NOT EXISTS costs_proof ON costs(proof_doc);
CREATE INDEX IF NOT EXISTS costs_status ON costs(direction, status);
CREATE TRIGGER IF NOT EXISTS cost_start_at_one BEFORE INSERT ON costs WHEN NEW.version != 1
BEGIN SELECT RAISE(ABORT, 'A new cost starts at version 1.'); END;
CREATE TRIGGER IF NOT EXISTS cost_keep_first AFTER INSERT ON costs
BEGIN
  INSERT INTO cost_versions(cost_id, version, direction, category, description, amount_cents, currency, incurred_on, payee, proof_doc, proof_stamp, status, allowed_cents, ruling_stamp, paid_on, came_from, changed_at, changed_by, why)
  VALUES (NEW.cost_id, NEW.version, NEW.direction, NEW.category, NEW.description, NEW.amount_cents, NEW.currency, NEW.incurred_on, NEW.payee, NEW.proof_doc, NEW.proof_stamp, NEW.status, NEW.allowed_cents, NEW.ruling_stamp, NEW.paid_on, NEW.came_from, NEW.changed_at, NEW.changed_by, NEW.why);
END;
CREATE TRIGGER IF NOT EXISTS cost_one_version_at_a_time BEFORE UPDATE ON costs
WHEN NEW.version != OLD.version + 1 OR NEW.cost_id != OLD.cost_id
BEGIN SELECT RAISE(ABORT, 'A cost changes only by adding a new version; every version is kept.'); END;
CREATE TRIGGER IF NOT EXISTS cost_keep_each AFTER UPDATE ON costs
BEGIN
  INSERT INTO cost_versions(cost_id, version, direction, category, description, amount_cents, currency, incurred_on, payee, proof_doc, proof_stamp, status, allowed_cents, ruling_stamp, paid_on, came_from, changed_at, changed_by, why)
  VALUES (NEW.cost_id, NEW.version, NEW.direction, NEW.category, NEW.description, NEW.amount_cents, NEW.currency, NEW.incurred_on, NEW.payee, NEW.proof_doc, NEW.proof_stamp, NEW.status, NEW.allowed_cents, NEW.ruling_stamp, NEW.paid_on, NEW.came_from, NEW.changed_at, NEW.changed_by, NEW.why);
END;
CREATE TRIGGER IF NOT EXISTS cost_no_delete BEFORE DELETE ON costs WHEN NOT EXISTS (SELECT 1 FROM erasing WHERE item_id IN (OLD.cost_id))
BEGIN SELECT RAISE(ABORT, 'Costs are kept. Change one by adding a version.'); END;
CREATE TRIGGER IF NOT EXISTS cost_versions_no_update BEFORE UPDATE ON cost_versions
BEGIN SELECT RAISE(ABORT, 'Every version of a cost is kept as it was written.'); END;
CREATE TRIGGER IF NOT EXISTS cost_versions_no_delete BEFORE DELETE ON cost_versions WHEN NOT EXISTS (SELECT 1 FROM erasing WHERE item_id IN (OLD.cost_id))
BEGIN SELECT RAISE(ABORT, 'Every version of a cost is kept as it was written.'); END;
CREATE TRIGGER IF NOT EXISTS cost_no_replace BEFORE INSERT ON costs WHEN EXISTS (SELECT 1 FROM costs WHERE cost_id = NEW.cost_id)
BEGIN SELECT RAISE(ABORT, 'Costs are kept: one can''t be written over. A cost changes only by adding a version.'); END;
CREATE TRIGGER IF NOT EXISTS cost_versions_no_replace BEFORE INSERT ON cost_versions
WHEN EXISTS (SELECT 1 FROM cost_versions WHERE cost_id = NEW.cost_id AND version = NEW.version)
BEGIN SELECT RAISE(ABORT, 'Every version of a cost is kept as it was written.'); END;


