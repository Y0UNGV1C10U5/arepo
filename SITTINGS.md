# Sittings

One short note per build sitting, in plain English: what changed, what works, what's next, and what Andy needs to decide. Questions are numbered so Andy can answer by number.

## Sitting 1 — 9 November 2026

**What changed**
- The plan ([SPEC.md](SPEC.md)) and the plain-English rule ([PLAIN_ENGLISH.md](PLAIN_ENGLISH.md)).
- The first working core: the case database, the importer for the old BUILD files, the checker, search, the plug, and the command line.
- Andy's Hillside record (BUILD39) imported into its own database. The database is not in this repo; Andy holds it.
- Andy set the priority: working memory first, in use through Hermes. The spec now says so, and that is sitting 2.

**What works**
- The import carries everything over word for word: 310 facts, 101 letters, 74 contradictions, 19 deadlines, 378 documents, 779 pages with permanent stamps (HILL000001 onwards) and 798 looks at them, and 1,600 banked entries.
- The checker runs clean, and its figures match the old checker's on the same files: 281 page-looks banked in the appendix and 517 in the outside OCR banks; 66 letters banked, 35 register-only, no orphan letters.
- An AI connected through the plug can search, open a fact, open its page and its banked words, and propose a new fact. A proposal changes nothing until a person ticks it. The plug has no way to change the record.
- The log of every change can only be added to. If anyone tampers with it, the checker goes red.
- 14 tests pass, on a small made-up case. One of them fails if case data ever lands in the repo.

**Found along the way**
- The old count of 75 contradictions included the table's header row. There are 74.
- 19 pages were looked at twice, so the record keeps pages and looks at pages separately.
- 85 facts cite no source, and all 310 are carried over and waiting to be re-ticked. Both counts show in every check.
- The words for 517 page-looks are in two OCR text files kept outside the old record. Until they're loaded, search can't reach those pages' words.

**Next (sitting 2): working memory in use**
Load the two OCR text files so every page's words are searchable. Plug Arepo into Hermes on Andy's computer. Write a one-page how-to.

**Andy to decide** (answer by number)
1. Plug Arepo into Hermes on your computer? That installs Arepo there and adds one entry to Hermes' settings. Say which computer.
2. Load the two OCR text files (the 31 August bank and the photos bank)? If yes, attach them in the chat or connect the folder they're in.
3. Until Arepo can take new documents itself, which record is the master? (a) The old files stay master and Arepo is re-copied after each new build. Simplest. (b) Arepo becomes master now, and intake moves ahead of the screen.
4. Take the three defaults? Page stamps start HILL. Carried-over facts stay marked "not yet re-ticked" until you tick them, in bulk by section. The database lives on the computer that runs Hermes, in a folder you pick, backed up, until Sonic.

## Sitting 2 — 9 November 2026

**Andy's answers to sitting 1**
1. Yes: plug Arepo into Hermes on Sonic, in a new Hillside profile.
2. The OCR files are in the Hillside backup on Sonic's desktop. Bring in what's missing and list it.
3. The old files stay the master until Arepo works ("we'll have this up and running before major evidence is in"). Keep a list of open items meanwhile.
4. The three defaults, with the database in the case's folder in the CLL on Sonic.

**What changed**
- Arepo can now load OCR text banks, take in a backup with a manifest, and keep a list of open items. The database format moved to version 2.
- Arepo is installed on Sonic, in APPS/arepo, and all 22 tests pass there.
- The record was rebuilt on Sonic from the BUILD39 files at the top of the case folder (their fingerprints match the files used in sitting 1). It lives beside them as HILLSIDE_AREPO.db.
- A new Hermes profile, hillside-arepo, copied from the existing hillside profile (which was left as it was), with the plug added (13 tools) and a short note on how to use the record. Start it on Sonic with `hillside-arepo chat`.

**What works**
- The 31 August OCR bank is in: 449 machine-read pages from 65 files. 458 of the 517 page-looks that pointed outside the record now show their words. Search finds them, marked as machine-read.
- The backup: 169 files checked. 37 that the case folder didn't have (429 MB) were copied into Inbox/HILLSIDE BACKUP 2026-11-09, with MANIFEST.md and MANIFEST.csv beside them. Nothing else was touched. Three files from another matter were left where they are.
- On Sonic, the plug answered a search and opened a page whose words are only in the OCR bank.
- The checker runs clean: `RECORD CHECK: 310 facts · 779 pages · 414 documents · 2114 bank entries | CLEAN | no-reference facts 85 · outside-OCR pages 59 · docs with unread pages 0 · imported not re-ticked 310 · received not looked at 36 · open items 8`.

**Not found yet**
- The photos OCR bank. 59 page-looks wait for it.
- The photo and video set, which is 309 of the record's 378 documents. The record says it came from D:\Hillside Selects on the Windows PC.

**Open items in the record** (`arepo items` lists them in full)
- OI1 three files from another matter, left in the backup: decide where they belong.
- OI2 the 37 copied files wait to be looked at.
- OI3 309 record documents aren't on Sonic yet (the photo set).
- OI4 the photos OCR bank and the photo folder.
- OI5 a BUILD40 ledger and an e-filing OCR bank sit in the case folder's archive: is BUILD40 the current one?
- OI6 keep the old hillside Hermes profile or not.
- OI7 the case folder's own file inventory doesn't list the 37 new files yet.
- OI8 Sonic isn't signed in to GitHub, so updates arrive as bundle files.

**Next (sitting 3)**
Andy uses it through Hermes and says what's missing. The photos bank and the photo set go in when found. Then the screen, or intake first: Andy's call.

**Andy to decide** (answer by number)
1. Keep the old Hermes profile 'hillside', or retire it?
2. Is the BUILD40 ledger in the archive the current one? If it is, the record is rebuilt from it.

## Review round 1 — 9 November 2026

An independent reviewer (a different AI company's model, given the code only) looked for blind spots. Every finding was reproduced with a test before anything was decided.

**What it found, and what was done**
1. The checker said clean too easily (critical). Fixed: it now goes red when any reference a fact makes doesn't land, when a fact ticked in Arepo has no real source, and when any file the record holds is missing or has changed. Facts carried over from the old record that cite nothing stay listed, not red: they're the old record's known gap.
2. Matching by file name, and half-finished copies (critical). Fixed: a document found only by name is marked "not yet confirmed" with an open item (64 in the Hillside record), and copies go to a holding folder that only takes its real name once the record is written.
3. Two programs writing at once (serious). Partly right: nothing could be lost (Python already waited 5 seconds), but two ticks at the same instant could collide on a fact number. Fixed by taking the lock first and waiting up to 15 seconds. The reviewer's suggested database setting (WAL) wasn't used, because it would stop read-only checks and make plain file copies miss recent changes; `arepo backup` makes a safe copy instead.
4. Proposals with made-up sources (serious). Fixed: every source must exist, and it's checked again at the tick. Checking a fact's wording against its page stays the person's job at the tick.
5. What a small firm needs (serious). Deferred to firm mode, the last phase. It doesn't affect a single user.
6. Tests that proved less than they claimed (minor). Fixed: 11 new tests. Ten failed on the old code and pass now; the eleventh passes on both, which showed finding 3 was overstated.

**On Sonic**
The program was updated (33 tests pass), the record was backed up to the case folder's Temp folder, then brought up to schema 3 in place. The check now fingerprints all 105 held files and runs clean. Open item OI9 asks Andy to confirm the 64 documents found by name.

**Next**
Review round 2: the reviewer checks each fix and hunts again. Tests 1 and 3 still to run.

## Review round 2 — 9 November 2026

The same reviewer checked the round 1 fixes and looked again. It marked fixes 1 and 4 fixed, 2 and 3 partly fixed, 5 deferred as planned, and 6 fixed for what the tests cover. Again, every new finding was reproduced with a test before anything was decided.

**What it found, and what was done**
1. An intake interrupted right after the record is written (serious). Right. Fixed: the holding folder keeps Arepo's mark until it's moved into place, no later intake will delete it, the checker goes red with the fix in plain words, and `arepo finish-intake` completes the move.
2. Documents found by name only sit under a green check, with no way to sign them off (serious). Right. Fixed: the one-line verdict now reads e.g. `CLEAN (64 files to confirm)`, and `arepo confirm` lists them and signs each off in the audit log. Not made red: 64 files Andy can't check until the page viewer exists would keep the strip red for weeks, and a strip that's always red stops being read.
3. An AI can still answer from a search preview or a partial read (serious). Partly fixable. Fixed where the plug has control: a proposal can only cite pages the AI opened and entries it read to the end, and a partial read is labelled PARTIAL READ. What an AI says in conversation can't be forced by the plug; test 3 measures it. Search previews stay, because the AI needs them to choose what to open.
4. A small firm's needs (serious). Deferred to firm mode, as before.
5. Tests didn't cover two ticks at once or an interrupted move (minor). Right. Four new tests. Three failed on the old code and pass now; the two-ticks test already passed thanks to round 1, and now guards it.

**Next**
Andy confirms the 64 documents as they're checked. Cold review by a different AI, and tests 1 and 3, still to come.

## Confirm by content — 9 November 2026

Andy asked whether the 64 documents found by name were an architecture problem. They aren't: they come from moving an old record across, because the old project's fingerprints are of converted copies. Anything that arrives through Arepo's own intake is fingerprinted on arrival and needs no confirming. Any firm moving an old case in will meet the same thing once, during setup.

To clear them, `arepo confirm --by-content` compares each held file's words with the record's own text for that document and confirms the clear matches, leaving the rest for a person with the reason. Pages that fail get a second, higher-resolution reading before anything is decided. A dry run on Hillside matched 51 of the 64 on the first reading; the pages that didn't match were checked for reordering and none had moved, so those documents genuinely read differently and stay with Andy.

## Sitting 3: the workbench — 9 November 2026

**Andy's decisions**
- BUILD40 is the last build of the old record. After it, Arepo is the master and case chats move to Hermes.
- Adopt the workbench, with the AI watching the chats and filing what's worth keeping without being asked: "probably 50% of the best workbench material comes from you summarising and documenting developments."
- Build it for Hillside first. A person running their own case is both a witness and their own lawyer, and the record has to allow for that.

**What changed**
- The workbench: working notes beside the record, in eleven kinds (strategy, theory, idea, lead, memory, observation, decision, next step, standing, summary, general) and six states (open, working, parked, dead end, done, in record). Every version of every note is kept with who changed it and why. The database refuses deletions and quiet overwrites, and the checker goes red if a version is changed outside Arepo.
- Settled statements: when Andy is sure of a memory or an observation, `arepo settle` puts his words, as of that day, into the record. A fact can stand on one, tagged testimony. Only a person settles; the AI can't, and never pushes.
- The plug has five new tools and seven new rules: watch the conversation and file without being flagged; summarise what moved when a thread wraps up; pick up open notes at the start of a session; keep a memory in the person's own words with what brought it back.
- `arepo notes-from-legacy` moves the old timeline's next actions, standing items, strategy by front and theory bank onto the workbench word for word, and proves no line was dropped before it writes anything.
- The database format is now version 4. `arepo migrate` brings a version 2 or 3 database up to date in place.

**What works**
- 51 tests pass, 10 of them new for the workbench.
- On a copy of the BUILD39 record: 156 notes (13 next steps, 40 standing items, 9 strategy fronts, 94 theories), every line accounted for, and the check runs clean.

**Found along the way**
- Of the 85 carried-over facts that cite nothing, about 50 are decisions and system entries (Andy's instructions to himself and notes about the record), about 11 are analysis or research, and about 24 are events that probably have a page somewhere and just lack the citation. All of them stay as they are. Sorting them is a later job, with Andy.
- A ticked fact needs a source, and in a case run by the person it's about, that person is a source. Settled statements are how that's recorded honestly.
- An agent that also has a shell on Sonic could run `arepo accept` or `arepo settle` itself. Hermes's own command approvals have to stop that. It's on the review list.

**Later the same day: Andy's answers**
Andy asked for a whole-kit move: "we need this case to work once moved to hermes as it does within Claude", every module adapted to the database, then tested, Hillside only for now, with Opus 5.5 as the default model and Fable on demand. He also said yes to three more pieces: a workbench review that keeps the live pile small and moving, strategy as its own lane (fronts), and the held vs not-held ledger as a live list of evidence wanted. And he made "a fair hit" on the first workbench: turning strategy by front into loose notes nearly buried it.

His answers, by number:
1. Yes: rebuild fresh from the final build, carrying his 12 sign-offs over.
2. Yes: build intake before the switch.
3. Yes: drafts and filings get their own lane (every version, with its status and its front).
4. Yes: off the record works in Hermes exactly as now.
5. Yes: Distill stays manual for the switch.
6. Yes: this project's memory is copied into Hermes.
7. Yes: wiring tests off the record by the builder; real module runs on the record by Andy in Hermes. The work moves to a fresh chat with a handoff, because this one keeps compacting.
8. Yes: run the same work in both and compare, then freeze the old project as a read-only archive.
9. The old 'hillside' Hermes profile is retired now (its folder left as it was; open item OI6 closed).
10. Yes: the finished kit goes to the outside reviewer (round 4) before the switch.
11. Andy asks the legal question about overwriting notes on the record. Until then, every version is kept.
12. The final timeline build is in progress. Sonic already holds an earlier set of files named BUILD40 (27 October, in the archive), so which build is final gets settled before the rebuild.

**Next (a fresh chat, from the handoff)**
The lanes (fronts, evidence wanted, drafts and filings) and the review; intake; the whole-kit review and the move into Hermes; the rebuild from the final build; testing; review round 4; the side-by-side; the switch.

## Sitting 4: the lanes and the review — 9 November 2026

**Andy's answers**
- The final build of the old record is BUILD41.

**What changed**
- **Fronts**, the strategy lane. Each front has an aim, where it stands now, what would win or lose it, and a state (active, paused, won, lost or dropped). Theories, leads, next steps, decisions, evidence wanted and drafts hang off a front, so its page shows everything about it, with the facts and pages it rests on. The top of the lane holds what applies to every front: the ground rules, the orientation, the revisit list. The old strategy by front comes across word for word as each front's first version. Its aim and what would win or lose it are left to be written, because the old text doesn't separate them and nothing is made up; the review asks for them.
- **Evidence wanted**, the old held vs not-held ledger made live: held, not held or asked for, where it's coming from, and the document that settles it once it arrives. Items keep their old numbers. Where an old row's own words don't say plainly whether it's held, it's marked "not sorted" and waits for you, rather than being guessed.
- **Drafts and filings**: every motion, letter, stipulation, pleading and discovery set, with its kind, status (draft, sent, served or filed) and front. Each version is a file in the case folder, fingerprinted when it's recorded and never changed after: a new version is a new file. A plan-then-seed pair of commands brings old drafts in, with you filling in what kind each paper is and what happened to it.
- **Next moves and merging**: every theory, lead, idea and strategy note carries its next move. A duplicate is folded into the note it repeats and marked merged; it's never deleted, and its links carry over.
- **The review**: front by front; anything new in the record that bears on open work; anything stalled for three weeks, as a one-line call (push it forward, park it, or call it a dead end); notes with no next move; anything not on a front; likely duplicates; the top theories to work against the record. The code finds things, the AI judges them, you decide. Memories are never listed unless you ask.
- **Moving the old timeline in** is now one command (`arepo move-in`): next actions, standing items and the theory bank onto the workbench, strategy by front into the fronts, held vs not held into evidence wanted. A theory's "what changes it" becomes its next move, its Front column hangs it on its fronts, and its Status cell marks it a dead end if it says REJECTED or parked if it says SUPERSEDED (the word that decided is in the note's history). Every line is proved to have arrived before anything is written.
- **The plug** has 15 new tools and new rules: start every session with the review, keep it short, hang what's filed on its front, give every note its next move, merge only after you say yes, work the top theories against the record, mark evidence held with what settles it, and record each new version of a paper as a new file.
- The database is now version 5. `arepo migrate` brings a version 2, 3 or 4 database up to date in place.

**What works**
- 66 tests pass, 15 of them new.
- On a scratch copy built from the BUILD41 timeline and ledgers (with a stand-in for the appendix, which wasn't available): 154 working notes (17 next steps, 44 standing items, 93 theories: 61 open, 24 dead ends, 8 parked; 42 with a next move), 5 fronts (SAC, Discovery, Settlement, Admin, Damages) with 4 entries at the top of the lane, and 114 evidence-wanted items (35 held, 32 not held, 47 not sorted). All 93 theories hung on their fronts. Every line of strategy by front and of held vs not held was found word for word, and the check shows nothing altered.
- The first review on that copy: every front asks for a next step and for its aim and what would win or lose it; 28 open theories have no next move; 17 next steps and 79 evidence items aren't on a front yet; 1 likely duplicate.
- A version 3 copy made by the program Sonic runs now was brought up to version 5 and moved in cleanly.

**Found along the way**
- The BUILD41 appendix was in the project at the start of this sitting and gone by the next listing. The rebuild needs it.
- Strategy by front's heading mentions "theory" in brackets. Once strategy stopped becoming notes, the old matching took it for the theory bank. Fixed: a section is matched by its name, not the words in its brackets.
- The opening words of the next-actions list and of the theory bank are now standing notes, not a next step and a theory.
- The importer stops with a raw database error if the page ledger points at an appendix section that isn't there. It only showed up with the stand-in appendix; the real one should have them all, because the old checker proved the ledger against it. Not changed: it's outside this stage (question 2).
- For the move into Hermes: `move-in` and `drafts-seed` join the commands Hermes must ask you before running.

**Next**
Stage B, intake. Then the whole-kit review and the move into Hermes.

**Andy to decide** (answer by number)
1. Where is the BUILD41 appendix? The rebuild needs it beside the BUILD41 timeline and ledgers.
2. Make the importer report a missing appendix section in the check, instead of stopping with a raw error? Small.
3. A note counts as stalled after 21 days without a change. Keep that, or another number?

## Review round 3 — 9 November 2026

A separate reviewer that didn't build stage A went over the lanes and the review, with the code and a made-up case only. Every finding was reproduced with a test before anything was decided: 21 new tests, each of which failed on the old code and passes now.

**What it found, and what was done**
1. A seed of old drafts that stopped partway deleted files (critical). Right: its clean-up emptied every folder named like "DR1 …", your own files included. Fixed: a stopped seed takes back only the copies it made itself, each checked byte for byte first. The dry run now makes every check the real run makes, so two identical files no longer slip through it.
2. "Insert or replace" got past every guard on what's kept, without removing one (critical). Right: it could rewrite a note, a settled statement, any version, and the log itself, and the check stayed clean. Fixed: every kept table and the log refuse it. Links are now kept the same way: never changed or removed.
3. The check didn't prove that nothing was missing (serious). Right. Fixed: it now proves that everything the log has seen is still there, that each note's and lane row's current words are its latest version, that who changed each thing, when and why still reads as written, and that every link the log made is there and no other.
4. False red alarms that could never be cleared (serious). Right: a file name with an arrow in it was read as a file inside a zip, moving the case folder broke every draft's path, and one path could be recorded twice after being saved over. Fixed: a draft file is recorded by its place in the case folder and read directly, and a path already recorded is refused (a new version is a new file, under a new name).
5. The plug could record the case database itself as a draft, and its error messages showed whether any file on the computer existed (serious). Right. Fixed: the database and shortcuts are refused, a relative path means the case folder, and a file outside the folder gets the same answer whether it exists or not.
6. How the ledger's rows are read (serious). Right in kind, overstated for BUILD41. NOT-HELD, NOT YET HELD and NO LONGER HELD read as held, and words in the Item column decided too. Fixed: only a row's status cells count, and those forms read as not held. In BUILD41's rows the hyphen forms never occur (only the heading has one), but the Item column did decide four rows. Those four now wait for you to sort: 31 held, 32 not held, 51 not sorted (was 35, 32 and 47).
7. A theory's Status cell was read anywhere in the cell (serious). Right. Fixed: only the word the cell starts with counts. BUILD41's theories come out exactly as before: 61 open, 24 dead ends, 8 parked.
8. New evidence numbers (serious). Right: they ignored the far end of a range like L5–L8, and an item added before the move-in could take L1 and push the ledger's own L1 aside. Fixed: a new number comes after every number in use, the waiting ledger's included, and a ledger number is never moved.
9. The converter (minor). Right: an escaped pipe shifted a row's columns, a heading like "DOCTRINES FOR EVERY FRONT" became a front, and the help text's own example moved strategy in as notes. All fixed, and a row with more cells than its table now stops the move instead of guessing. None of these occur in BUILD41.
10. The review (minor). Right: a front's "last moved" ignored its evidence and drafts, and a huge day count crashed it. Fixed.
11. Small gaps (minor). Right: links could hang things on the top of the lane, and a new draft file sent with an unchanged kind wasn't recorded. Fixed.
12. Plain English (minor). Fixed: "a evidence wanted", "can't find the page L99", the empty evidence list, a shortcut called "no file", and a refused update that said nothing had changed when tables had been made. Bringing a database up to date is now all or nothing, and a link that was broken beforehand is named as such.
13. Tests that proved less than they said (minor). Right. The version 4 test now builds a genuine version 4 database from the schema that version shipped, and a new test does the same for version 3, the version Sonic runs.

**What works**
- 88 tests pass (22 new: the 21 above and the version 3 test).
- On the BUILD41 scratch copy, moved in again: the same 154 notes, 5 fronts with 4 entries at the top of the lane, and 93 theories hung on their fronts; evidence wanted as in point 6. The check finds nothing kept beside the record altered, and the same is true of the copy the old code moved in. (The record's own lines on that copy stay red only because of the stand-in appendix.)

**Andy to decide** (continuing the list above)
4. A recorded draft file that gets saved over keeps the check red until it's put back from a backup. Keep a copy of each recorded version in Drafts and filings instead, so editing the working file can never lose one? It uses a little more disk. My pick: yes.
5. Show the log's last fingerprint at the end of every check, so you can keep a copy somewhere else? Anyone with full access to the database file could rebuild the whole log to match their changes; a copy kept outside it would show that. Small.

## Sitting 5: intake — 9 November 2026

**Andy's answers**
- The BUILD41 appendix is in the case folder in the CLL. A copy was read out of it, with nothing there moved or changed. It's byte for byte the same as the copy in `Outputs/2026-11-09_BUILD41`, and it belongs with the timeline and ledgers already tested. With it, the whole BUILD41 set imports cleanly and the check is clean, so question 2 (the importer stopping on a missing appendix section) doesn't arise with the real file.
- Go on to stage B.

**What changed**
- **Intake**: a new document taken in page by page, the INTAKE module's way, with the software holding the order instead of an AI's discipline.
  - The tray: a new document waits there, unread, until intake reads it. It arrives from a delivery (`arepo receive`) or one file at a time. The same file as one already in the record is refused.
  - What it really is: its type from its own bytes, not its name (a .pdf that's really a zip of page pictures is taken as one; a Word file is refused with a plain message to save it as a PDF), its fingerprints, size and pages. If it isn't the file that arrived, intake stops. Each page gets its permanent stamp.
  - Look first: each page is made into a picture (200 dpi; a small phone photo is enlarged), kept in the case folder, and the look is written from the picture alone: what kind of page, which marks, whether anything is contested, and one sentence. The database refuses machine text before the look, and a look can never be changed.
  - Marks: a mark that decides something (a signature, a tick, a stamp, a handwritten date) is read from a 400-dpi close-up before the machine text. A load-bearing one is read a second time by someone else: you, shown the close-up through Hermes. Two readings that differ wait for a third source, and the losing reading is marked withdrawn.
  - Machine text: the PDF's own text layer and Tesseract on the picture, both kept, banked as machine-read text (a finding aid; the page is the evidence) and searchable. Then what the text says that the page doesn't, and any flags from the fixed list.
  - Finish: only when every page passes the module's checks (ORDER CHECK, MARK CHECK, BANK CHECK, and every page's comparison written). Then INTAKE COMPLETE, the document joins the record, and Arepo lists the open leads, theories, fronts and evidence wanted it may bear on, so the AI can propose facts for your tick.
  - Going back to a page that's already read is refused as RE-SCAN TRIPPED: read the banked words instead.
- **The check** now proves that no page anywhere in the record had its words read before it was looked at, and that every look made at intake is as logged: looked at before its text, with its words, its comparison and its mark readings as written.
- **The plug** has 11 intake tools and 5 new rules (19 to 23). It still can't make or change a fact. Through intake it adds looks and machine-read text, all logged and kept.
- New commands: `tray`, `intake-add`, `intake-start`, `intake-status`, `mark-read`, `intake-done`. (`finish-intake` is still the one for a delivery interrupted while its files were being moved into place.)

**What works**
- 94 tests pass, 6 of them new for intake, on made-up documents: a typed two-page PDF with a signature, a phone photo, a zip of page pictures named .pdf, a Word file (refused), a file changed after it arrived (refused), a load-bearing mark read twice, two readings that differ, and a version 3 database brought up to date and then used for intake.
- Nothing was run on a real case document. That's case work, for you on the record.

**Not yet**
- Intake is accepted when it works end to end on a real new document, run by you on the record in Hermes. That waits for Sonic to be updated (stage F).

**Andy to decide** (3, 4 and 5 above are still open)
6. Page pictures go in the case folder under `Outputs/Intake renders`. Is that the right place?
7. Should intake turn Word files into PDFs itself? It would need LibreOffice on Sonic. Today it asks for a PDF.
8. Have the reviewer go over round 3's fixes and intake together? Its last pass used about 400,000 tokens.

**Next**
Stage C, the whole-kit review.

## Sitting 6: the whole-kit review — 9 November 2026

**Andy's answer**
- Go on to stage C.

**What was done**
- Every part of the old claude.ai kit was taken stock of and given a new home, with the reason: the loader and the core rules part by part (47 parts), the five modules part by part (56 parts), the scripts and templates, the Distill files, the plans and working papers, the record's sources, the drafts, every upload, the project memory, Andy's own settings and skills, and the outside services. The homes are an Arepo lane, a Hermes skill, the Hermes SOUL or rules, a file in the case folder, or retired; retired never means deleted.
- The map is a plain-English document kept outside this repo, because it names case files. The session was off the record: the rule files, modules, scripts and kit notes were read as material to port, and everything about the case was placed by its name alone.
- Every file in the claude.ai project was checked by name against the case folder on Sonic. All but one have a copy there; the one that doesn't is a text extraction whose text master is on Sonic.

**Found for Arepo** (the code, not the case)
- New clocks, letters and divergences can only arrive by import; a proposal can only be a fact. After the rebuild, nothing new could reach the clocks that the footer and the 21-day check read (question 14).
- The checker has no twin for two of the old verifier's checks: a file in the case folder with no record entry (the tray and a trial run of a delivery cover it, and the footer's arrivals count should use them), and banked text with no page behind it (for review round 4).
- Intake takes PDFs and pictures only. An email, a web page or a recording has to be saved as a PDF or transcribed first; that step belongs in the Intake skill (stage D).
- Working papers (plans, briefs, call notes) have no lane of their own. The drafts seeding plan can take them as "other", with their status left for a person to fill in, since a file name can't say what was sent or filed.
- Hermes's own memory files may be small (to check in stage D). If so, the larger memory files become reference files the SOUL points to.

**Andy to decide** (2 to 8 above are still open)
9. Marker line: "record: checked clean · review read" in place of the spine half. My pick: yes.
10. The "timeline behind" flag becomes a count of proposals waiting for a tick. My pick: yes.
11. Docket reads are saved as files and taken in like any document. My pick: yes.
12. Where the consistency sheet lives now.
13. Token warnings: the old rules say never warn, Andy's account preferences say warn before a big read, and in Hermes every token is billed. My pick: read in full, and warn before one read that costs more than an amount Andy sets.
14. Let Hermes propose clocks, letters and divergences for a tick, like facts. It changes the database, so it goes in before the rebuild. My pick: yes.
15. The Distill loose ends are tidied while its skill is built. My pick: yes.
16. Papers that hold outcome money stay behind the Valuation lock. My pick: yes.
17. Andy's account-level preferences go into the SOUL, and his account notes that bear on the case go into Hermes memory. My pick: yes.

**Next**
Stage D, the move into Hermes, once question 2 (the off-the-record wall) is answered.

**Andy's answers (10 November)**
- 2: the narrow loader exception. A new point, 4a, lets an off-the-record build chat change the Arepo install, the case's Hermes profile, Hermes WebUI's settings and upgrades, and add to the setup log, each after a backup, and build a new case database beside the old one by machine import. Nothing is deleted and nothing about the case is answered, analysed or drafted. Andy pastes it; it applies from the next chat. Hermes's own rules leave 4a out: building stays in claude.ai.
- 9, 10, 11, 14, 15 and 16: yes.
- 12 and 21: the consistency sheet becomes its own paper in the drafts lane, every change a new version with its reason, and the Filing skill checks each paper against it before anything is signed.
- 13: warn before any turn that would cost over $15; otherwise show the last turn's cost and the month's total in the panel's summary.
- 17 and 22: Hermes's own memory holds 2,200 characters of notes and 1,375 about the user, so it gets a short core written to fit, and the full notes become reference files the SOUL points to.
- 19: everything Hermes sees arrive goes into the intake tray, and a "record behind:" line plus a progress update replace "timeline behind". Arepo's review needs a "since last time" bookmark.
- 20: the text-message search method stays in the tooling notes.
- 23: a new Handoff skill for every Hermes profile: one self-contained Markdown file, picked up by the next chat without copying or pasting; record numbers for anything already in Arepo, word for word for the rest.
- 15, checked: the Distill return Andy pointed to in Downloads is byte for byte the copy already in the case folder. The missing triage file isn't in Downloads either.

## Sitting 7: stage D, the code — 10 November 2026

**Andy's answer**
- BUILD41 is final (asked again in this sitting, because nobody had recorded him saying it). The rebuild in stage E uses it.

**What changed** (the code half of stage D: everything that changes the database goes in before the rebuild)
- **New clocks, letters and contradictions come in like facts** (call 14). The AI proposes one; it must rest on something already in the record, read first (a contradiction on two things, one for each side; a working note or a lane is never a source). You tick it in or out from the command line, as with facts. Once ticked in it's kept as written: the database refuses any change or removal, and the check goes red if it's changed outside Arepo or if what it rests on goes missing. The database is now version 6; `arepo migrate` brings a version 5 one up to date in place.
- **Every clock has a day, when its words name one plainly.** The words stay as written; the day (and time) is worked out from them only when they name one day (a weekday, if given, must agree), and left empty otherwise, never guessed. Every clock can be shown in both time zones: a time converts exactly; a date alone shows when that day ends in Brisbane. `clocks` with a number of days lists what's coming, nearest first, with the days to go.
- **"record behind:"** (call 19): every answer the plug gives carries it whenever something is waiting: documents in the tray, and proposals waiting for your tick.
- **The progress update** (call 19): what entered the record since last time, what's waiting, which fronts moved, what's new, changed or stalled on the workbench, and the clocks coming up. Giving it moves a bookmark. The log, not the clock, decides what's new, so nothing slips through when two things happen in the same second. Memories are counted, never listed unless asked.
- **The open register and its footer**: the old "open" command, counted from the record: arrivals not taken in, papers drafted and not sent, live defects (open contradictions), the next clock in both zones, and what's with you. Empty parts drop out, so a clean record says "open: none". The mailbox's own drafts are added by Hermes, since they live outside the record.
- **Arrivals that aren't PDFs** (stage D item 4): an email goes in the tray as a PDF of its headers and words, with each attachment on its own; a web page, text file or data file (a read of the court's portal) as a PDF of itself; a recording as its transcript, naming the recording and its fingerprint. Made offline: anything an email or page would fetch from the internet (a tracking picture, a script) is left out and named, so nobody learns it was opened. The original is kept beside what's made, and the log records both fingerprints. Word files are still refused (question 7).
- **The third source** (stage D item 5): when two readings of a mark that matters disagree, Arepo lists other pages with the same kind of mark, makes a close-up of the one you pick, and measures the two the intake module's way: ink boxes, shapes, ink counts, and how well the two shapes overlap once scaled to one size. A measurement, not a view; you decide which reading stands.
- **Pillow**, the picture library intake has always used, was only installed because a test tool brought it along. It's now listed as Arepo's own requirement.

**Design choices made** (technical, recorded here as the handoff asks)
- A ticked-in clock, letter or contradiction can't be changed, only added to; see question 24.
- A contradiction needs two sources. One side not yet in the record is a lead for the workbench, not a contradiction.
- Arrivals are made into PDFs by LibreOffice first, then Chrome, then wkhtmltopdf: headless Chrome wouldn't run in the build workspace, and LibreOffice is going on Sonic anyway for the pleading generator.
- Every plug answer carries "record behind" rather than asking Hermes to call a tool every reply: a few small counts per answer instead of an extra turn.

**What works**
- 116 tests pass (22 new: proposals and clock dates 10, keeping up 4, arrivals 5, the third source 3).
- A version 5 database built from the schema version 5 shipped comes up to version 6 with its clocks dated, and takes new proposals with the check clean.
- Nothing was run on case data, and Sonic still runs the old code (version 3). It's updated by bundle in stage F.

**Found along the way**
- A fact ticked in has no fingerprint in the log, so the check can't prove a ticked fact was left unchanged (the new clocks, letters and contradictions have one). For review round 4.
- Clocks, letters and contradictions carried over from the old record have no way to change through Arepo at all (a vacated hearing would stay on the list). Question 24.

**Next**
The Hermes half of stage D: the SOUL, the skills, memory, permissions, the WebUI, connectors, the changelog and cost tracking, each change on Sonic after a dated backup. It needs folder access on Sonic.

**Andy to decide** (3 to 8 above are still open)
24. Let Hermes propose changes to a clock, letter or contradiction already in the record (a hearing vacated or moved, a divergence resolved), for your tick, each change kept beside the original? Without it, a vacated hearing stays a live clock, and the footer's next clock can be wrong. It changes the database, so it goes in before the rebuild. My pick: yes.

**Andy's answers, 10 November 2026**
- 24: yes ("yes to all").
- Scheduled jobs in Hermes (docket watch, morning brief, clock alarms, mail sweep, weekly review, nightly check and backup, cost watch): yes, built in stage D and left paused until stage G tests them.
- Alerts: "alerts only to webui". Nothing goes to his phone by Telegram.

## Sitting 8: stage D, the Hermes half — 10 November 2026

Off the record, under the loader's build exception (4a). The notes are added as the work goes, so a fresh chat can pick it up.

**What changed**
- **Question 24, built** (schema 7). Any clock, letter or contradiction already in the record, carried over or ticked in, now changes only by a change Hermes proposes and you tick: the row, what changes, why, and what in the record shows it. Ticked, the row as it stood is kept first, then the new version, with why, who ticked it, when and what it rests on. The database refuses every other change, and refuses deleting any clock, letter or contradiction at all. A clock gets a status: "vacated", "done", "met" or "moved" takes it off the next clock, the 21-day check and the register, and its words stay. A change proposed against an older version can't be ticked. The check proves every version is kept and as made, and that each row is as its last tick left it; the progress update and the review report each change. `arepo migrate` brings a version 6 database up to 7.
- **The record guard** (D2), in the repo's new `hermes/` folder and on Sonic. Hermes checks each of the AI's tool calls with it before running it. A tick, Arepo's own code run directly, or the case database opened directly brings up an approval card in the WebUI naming the exact command; "always" can only ever cover that one command. Wherever Hermes would answer its own approvals (approvals off, yolo, a one-shot `-z` run, a scheduled job) a tick is refused instead, and the AI can't start such a run. Nothing in a case folder is deleted, moved or overwritten (new files are fine). Mail is never sent, replied to or forwarded (drafts are fine). Papers behind the Valuation lock, and PaneRelay, ask first. The AI can't change its own config, SOUL, hooks, plugins or skills. Every ask and refusal is logged.
- **The SOUL** (the profile's rules): the loader's off-the-record clause word for word without the build exception, the core rules v8.2 rewritten for the record, your preferences, and (v1.1) a clause for scheduled jobs: a scheduled run reads and reports only, never moves your progress bookmark, and reports to the WebUI only.
- **The skills**, locked so Hermes can't change them, each loading only on your command: Intake, Valuation (behind its lock), Panel, Distill, Filing, pleading paper, the footer, blue provenance and Handoff. Each module skill carries its module word for word, with a page saying how it runs in Hermes; where the two differ, the page governs. The tools moved in with them. The Valuation self-test reproduced its recorded fingerprints on Sonic.
- **Scheduled jobs**, all paused until stage G: clock alarms, the nightly check and backup, and the cost watch run with no AI; the morning brief, docket watch, mail sweep and weekly workbench review run with Opus 5.5. Everything goes to the WebUI only. The guard now also protects the folders the jobs run from, so the AI can't change what a job does.
- **The rules changelog** sits beside the SOUL in the profile, never loaded, with entries for loader v5.1, the port and SOUL v1.1.

**Design choices made**
- A change is kept as whole-row versions beside the row, and the row itself moves on, so everything that reads the record (the next clock, the register, search) sees the current words without knowing about versions.
- The guard is a Hermes plugin, not a shell hook: Hermes WebUI runs the AI inside its own process, where plugins load and shell hooks don't. Tested both ways in the gateway and in the WebUI.
- The guard reads the words of a call, so it's a fence against slips, not a lock: a call written to hide what it does could get past it. The database's own triggers and the checker stand behind it.
- When the guard can't tell which folder a chat's terminal is in, a name that exists in a case folder counts as that file.
- A module's text is never edited: the skill carries it word for word, and a short page beside it maps the old platform's words (the project, the spine, publishing, uploading) to Hermes and the record. That way a module stays checkable against its source.
- Nothing in the case folder is overwritten, so the papers that used to be republished in place are new files: a new filing sheet each change (its ticks carry over in the browser), and a new valuation ledger file each run.
- Distill's round state used to be edited in the module's settings. The skill folder is locked, so from the next round it lives as a paper in the drafts lane, a version per round.
- The scheduled jobs that need no judgement run with no AI at all (cheaper, and nothing to go wrong in a prompt). The AI jobs say nothing when there's nothing new, except the morning brief, which comes every day.
- The nightly backup is made only when the record has changed, compressed, and never deleted or overwritten. The first one ran for real on the old database.

**Found along the way**
- Hermes's one-shot `-z` approves everything by design: the first live test ticked straight past the guard's ask. Fixed and retested.
- Telegram was switched on for the case profile and connecting. Switched off (the Sonic rule "Never Telegram", and your "alerts only to webui").
- The Google sign-in for Gmail has expired (Google's 7-day limit on test apps), so Gmail doesn't work for any Hermes profile until you sign in again.
- Sonic has LibreOffice already (the snap) but not three of the generator's fonts, nor the PDF libraries the filing tools and pleading helpers import. Both need a download, so they wait for your yes.
- The court-day calculator's holiday list stops at 31 March 2027.
- WebUI share links can't be switched off by a setting in this WebUI version. Hermes and the WebUI are both well behind their newest versions; the upgrade is the next step, with backups and the guard re-tested after it.
- The Distill 13B triage file is missing everywhere searched; the 12B plain-English report now also has a copy under its proper name.

**Andy's answers, 10 November 2026 (second card)**
- Restart and upgrade: go. There was nothing to upgrade: Hermes and the WebUI are both on their newest stable releases (my earlier "well behind" counted the development branches, which was wrong to put that way). Both restarted, and the stronger guard is live and retested.
- Fonts and PDF libraries: yes. Anton and Latin Modern Roman Caps downloaded, Cinzel copied from the case folder, all installed for Andy's user; pikepdf, pdfplumber and weasyprint in their own Python. LibreOffice embeds all four pleading fonts, and the letterhead renders.
- The court-day calendar past 31 March 2027: yes, from the court's published calendar. Not done: Los Angeles hasn't put its later 2027 dates online, and two other courts' 2027 calendars differ. Asked again.
- Share links: "leave it to me". No block.
- Hermes's built-in skills: hidden from the Hillside profile (its own help skill stays on).
- Python code running without a card: kept ("realistically I'm always going to approve it, let it run").
- The older open questions: sent to him on their own card.

**A new stage, at Andy's word (10 November 2026): test rounds before deploying.** Once everything that can be done before deploying is done and I'm happy with it (after the rebuild), Andy runs a few test rounds with Codex and Astra: I build each round's pack and brief, he runs it and brings the returns back, I check every finding against the code and the record and fix what's right, and the next round tests the fixes. Only then deploy (stage F). The order is now: D, E (the rebuild), the test rounds, F (deploy), G (testing), H (review round 4), I (side by side).

**Design choices made (this card)**
- The fonts are installed for Andy's user, not system-wide, so no admin step was needed, and the LibreOffice snap reads them.
- The PDF libraries live in their own Python, apart from Arepo's, so neither can break the other.
- Hermes's built-in skills are switched off by name in the profile's config and stopped from coming back on updates; nothing on disk was removed.

**Andy's answers to the older questions, 10 November 2026**
- 4 (a copy of every recorded version of a draft kept in Drafts and filings): yes ("that's awesome"). To build before the rebuild.
- 5 (the log's latest fingerprint shown at the end of every check): yes. To build before the rebuild.
- 8 (the code review of round 3's fixes and intake): part of the new test rounds.
- 3 (when a note counts as stalled): he asked what a note is; explained (a working note on the workbench, not the record); asked again.
- 6 (where intake's page pictures go): not Outputs, which holds his files and mine. Asked where; my pick is a folder of their own named by page stamp. He also asked for a way to see the record for himself instead of trusting it blind: a gallery of every page, organised, showing where each one is used. Proposed: a read-only record viewer.
- 7 (Word files turned into PDFs by intake): he doubts it (lag; a layout that prints differently from how it displays). The lag is small; the layout risk is real. Proposed: keep asking for a PDF, and convert only on his word, marked as converted.
- The test rounds: he wants to see, round by round, what was discussed and tested, and what was agreed and not agreed. Each round gets a plain-English report with that table.

**Andy's answers, 10 November 2026 (third card)**
- When a note counts as stalled: "no, it shouldn't expire at first without me saying so … you can always cut a little more off later, you can't glue it back on." Nothing expires or is deleted either way ("stalled" only lists a note in the review); asked once more with that said.
- Page pictures: he asked whether they're linked to their pages in Arepo (they are: each picture is a row with its page, fingerprint and size, kept as made), whether they can live inside the database, and whether he can look at Arepo under the hood, read-only. Proposed: pictures stay files beside the database, named by page number; a raw read-only view with Datasette, beside the friendly viewer.
- The record viewer: yes, before the test rounds.
- Word files: keep asking for a PDF; convert only on his word, labelled (in the Intake skill now). Screenshots go in as pictures. He asked to bring files in through the WebUI instead of the Inbox folder: proposed, drag them into the Hillside chat (Hermes files each into the Inbox and the tray), or upload them into the Inbox from the WebUI's file panel.
- The court calendar after 31 March 2027: "add them in, write estimated or TBC". Done in the Filing skill's calculator (version 2). Found on the way: the statewide list now puts Farmworkers Day 2027 on 9 April, not 31 March; both days are TBC.
- reportlab: yes, installed.

**Andy's answers, 10 November 2026 (fourth card)**
- 15: the review lists notes nobody has touched in 21 days, as a reminder only (as built).
- 16: page pictures go in `Record/Page pictures/` in the case folder, one folder a document, each picture named by its page stamp (built). The friendly viewer waits until later in the rollout: it doesn't block deploying.
- 17: Datasette, now: the record read-only in his browser over Tailscale, with an icon on Sonic's desktop.
- 18: Hillside chats are separate and see only the case folder: the profile's working folder is the case folder (the WebUI's file panel shows it), and the WebUI's workspace list for the profile holds only it.
- 19: files come in through the chat (Hermes files each one into the Inbox and the tray), the WebUI's file panel, or the Inbox folder by hand (anything over the WebUI's 20 MB upload limit).
- 20 and 21: he set the WebUI password; the Google sign-in is his to run.
- Found: a Hillside chat in the WebUI had its toolsets narrowed to Google only (the composer's toolset chip), so it had no terminal and no plug. The chip's "Use active profile defaults" puts them back.

**Andy's answers, 10 November 2026 (fifth card), and what was done**
- 16: the friendly viewer later. 17: Hermes now knows where the read-only record view is (a line in its memory). 22: the WebUI takes files up to 200 MB.
- 18: yes, the WebUI calls the folder a chat works in its workspace; the folder chip under the message box names it, and the file panel shows it.
- 19: he asked whether Arepo clears the Inbox once files are taken in. No: nothing in the case folder is moved or deleted, and the record points at each file where it lies. The tray is what empties.
- Built (his earlier yeses): every recorded draft version is kept as its own copy in Drafts and filings, so editing the working file never loses one, and recording the edited file again is simply the next version; and the record check ends with the log's latest fingerprint, for him to keep a copy of elsewhere.
- Found: another session was writing Sonic's setup log at the same time (the WebUI's look), so two entries were renumbered 203 and 204.

**Still to do in stage D:** his Gmail sign-in. Voice input and files in and out are tested with him in stage I (the WebUI now has his password, which I never handle). Next: stage E, the rebuild.

## Sitting 9: stage E, the rebuild — 10 November 2026

Off the record, under the loader's build exception: a new case database beside the old one, by machine import. The old one is untouched and Hermes still uses it.

**What was done**
- Steps 1 to 7, 9 and 11 of the rebuild, with the new code run from the stage D copy on Sonic (the installed Arepo is untouched until deploy). BUILD41 imported; every OCR bank the ledger names that exists on Sonic loaded (eight); the backup intake re-run (nothing new); documents confirmed by their own text where it matched; Andy's 12 sign-offs of 9 November carried over, all 12 by the very same file; the working sections moved in (154 notes, 5 fronts, 114 evidence-wanted items); notes filed and told. The record check on the new database is clean, and it now ends with the log's fingerprint.
- Two code changes on the way: the OCR importer reads the later banks' layouts (they changed three times after August), and `arepo carry-signoffs` carries a person's sign-offs only to the very same file, logging where each came from.

**Design choices made**
- The rebuild ran the new code from a separate copy, so deploying stays one step on its own (stage F) and the installed Arepo never ran half-new.
- The e-filing bank exists in two versions; the fuller one (four files, 138 pages) is the one the ledger points at, so it was loaded and the other wasn't.

**Left in stage E**
- Step 8, seeding drafts and filings: a plan listing every version of the ten papers, for Andy to fill in (paper, status, front). The Consistency Sheet goes into the drafts lane with them.
- Step 10, re-raising the open items that are still open: Andy's judgement, on the record.
- Step 12, pointing Hermes at the new database: after deploying, because the installed Arepo can't read the new schema.
- Waiting on Andy, as before: the photos and their OCR bank (59 page-looks), the 86 facts that cite nothing, and re-ticking the 343 imported facts.

**Step 8, prepared (10 November 2026).** The drafts-and-filings plan is in the case folder's Outputs, for Andy to fill in: 194 files in 23 papers, found by name across the case folder (Temp left out), each distinct file once with a count of its byte-for-byte copies elsewhere, plus the 4 November filings (unzipped from their envelope pack, since a file inside a zip can't be recorded as a draft). Status is his; blank means "not sorted", so he only needs to mark what went out. "Seed the drafts" then records them.

**The test rounds, as planned for round 1 (waiting on Andy's word on what each tester may see):** Codex on Sonic, read-only, with the record through the plug (the plan's tests 1 and 3, and the code review of round 3's fixes and intake); Astra in the cloud with the code and the rules only, every case fact taken out. Each round comes back as a table: what was tested, what was found, how bad, and whether it's agreed and fixed or not agreed, with the reason.

**Test round 1, prepared (10 November 2026).** The pack is on Sonic, beside the deploy bundles, with a how-to for Andy. Three jobs, each independent:
- A: Codex, on Sonic, read-only in the case folder, audits the rebuilt record against the files it was built from (the plan's test 1, brought up to the rebuild). What it reads goes to OpenAI; Andy runs it, so running it is his say-so.
- B: Codex, on Sonic, reviews the code since the last outside review that came back (ce000a0): the stage A review's fixes, intake and everything since. It works in its own copy of the code and proves each finding with a test there, marked as an expected failure. No case files.
- C: Astra reviews the design, the code and the Hermes side together (the SOUL, the skill wrappers, the scheduled jobs, a settings summary), from two zips with every case fact replaced by a stand-in; the build diary and the long module texts are left out. The replaced copy's tests pass.
Each tester returns a numbered findings table, its coverage, and the same findings in plain English. Then I reproduce each finding with a test before deciding, fix what's right, and write the round report: what was tested, what each tester found, what was agreed and fixed or not agreed, and why. Test 3 (Andy's own questions) moves to round 2, through the new plug; its Hermes half runs after deploying.

**Found while preparing it (mine, for the round 1 fixes):** on Sonic, LibreOffice is a snap that can't read /tmp, and it's named `libreoffice`, not `soffice`. Arepo's arrivals fall back to Chrome there, and the arrivals tests skip on Sonic. Also, a few test strings echo the case's own papers (a hearing time with its department, a first name, some papers' names); Astra's copy replaces them, and the repo's own copy waits for Andy's word.

## Sitting 10: the rollout plan and the box — 10 November 2026

**Andy's decisions**
- 33: sandbox Hillside's Hermes ("yes let's sandbox Hermes").
- Keeping other agents out of the case folder too ("absolutely want that looked at and fixed"), as its own phase after the skeleton.
- A rollout plan he'll stick to, with a register so nothing slips, aimed at a working skeleton of Hillside in Hermes as soon as possible. The plan is a Claude Doc ("Hillside on Hermes — rollout plan"); it carries the register (R1 onwards) and the working agreement: one phase at a time, anything new gets a register row first.

**What changed**
- The box: Hillside's terminal, file and code tools now run in a Docker box built from the pleading image already on Sonic, with nothing downloaded. It holds the case folder at its own path (read-write) and the profile's skills, reference notes and kit (read-only), with no network. The browser is off for this profile, Google's server can't read local files, and the SOUL (v1.2) tells the AI about the box. Hermes's own tools were tested against it with no AI: a made-up file outside can't be read, searched or opened by code, and the PDF tools, fonts and LibreOffice work inside.
- The guard keeps Hermes's image and video tools (which run beside Hermes, not in the box) to the case folder, the chat's attachments and Hermes's caches. 150 tests pass.
- Found: Hermes cuts a context file at 20,000 characters when it can't tell the model's window, which would have cut the SOUL short. The profile now pins the limit, so the SOUL always loads whole.

**Left, on the register**
- Commands in the box start in /root, because Hermes won't keep a host-style working folder there; the SOUL says to use full paths. The cost line can't read Hermes's own database from the box. The browser needs a design before it comes back (the docket watch may want it).

**Andy's answers (10 November 2026), and what was done**
- 27: the test strings stay as they are ("keep it as my files").
- 28: the Consistency Sheet in the 15 August archive folder is probably the only one; it goes in with the drafts.
- 34: go live today, with the test rounds running alongside. Done: Arepo deployed on Sonic (stage F), and Hillside's Hermes now opens the rebuilt record. The tests pass there, the plug answers with its 53 tools, the record check is clean with the same fingerprint as at build, and the record view shows the rebuilt record. The old record is untouched, and Arepo refuses an older schema rather than updating it.
- 35: once the smoke test passes, switch on the nightly check and backup, the clock alarms and the cost watch. The nightly job ran once by hand: its backup restores cleanly. Found: Hermes's scheduler lives in its one host gateway, which isn't set to start with Sonic, so it stopped when Sonic restarted; the jobs need it running.
- 36: Andy ran the admin step: Sonic's clock syncs, so the encrypted copy of the case library to Proton Drive started for the first time. It had skipped every run since 6 November, so until today nothing of the case was off Sonic.
- 37: the gateway is on and starts with Sonic. 38: Andy is running the smoke test himself.

## Sitting 11: cards Andy can answer alone — 10 November 2026

Andy asked not to have to ask about the guard's approval cards, and said the technical calls are mine ("i dont know enough about it to be making the decision"). His yes was to two things: fewer cards, and cards that say which button to press.

**Decided (mine, recorded here)**
- Every card is whole sentences: what the call does, which button fits, and "Never press Always allow or Skip all". Only Allow once or Deny is ever right on a guard card. "Allow session" would be harmless for most cards (each approval is scoped to one exact call), but one rule is easier to keep than a table of scopes, and Skip all would turn the guard's other asks into yeses.
- The words of the cards also decide which calls count as changing the record, the ones refused when nobody would be asked. They're named once (RECORD_WORDS), and a test checks each kind is still refused.
- The SOUL (v1.3) tells the AI to write each new file's whole path as plain text in its code, dated, in Outputs, and to put a batch of files in a new dated folder. The guard reads those and lets them through without a card.

**Found while testing, and fixed with it**
- The guard judged Python's file writes from loose words. Code that read a case file by its path was refused whatever it wrote: the very pattern the new SOUL rule asks for. And some overwrites went through: a loop over a folder's files, a name with a worked-out date, reportlab's `build`, any name fragment with a dot in it. Reproduced with probes first; now each write call is followed back through the syntax tree to where it lands. A new file at a plain path (even one put together from plain pieces) goes through, a file already there is refused, a name worked out as the code runs gets a card unless its folder didn't exist before the code ran, and Python fed to the terminal by a heredoc is read the same way. A name that refers to itself can't make the guard hang: each expression is followed once.
- 155 tests pass here; on Sonic 150 pass and 5 skip. Through Hermes's own Python, the SOUL loads whole and the installed guard judges sample calls as designed.

**Left, on the register**
- Under Skip all (or /yolo), the guard's asks that don't change the record (a Valuation paper, PaneRelay, a schedule or skill change, a name it can't read) are answered yes by Hermes itself; only record changes are refused. Refusing all of them when nobody would be asked belongs with the bigger wall.
- The guard knows the common ways Python writes files (open, pathlib, pandas, savefig, PIL and reportlab saves, shutil, zip files); a library it doesn't know writes unseen. That's the fence-not-lock limit already on the register.

**Later the same day: the first feedback from use**
- Hermes's own structural feedback (seven register rows): its session start gave it counts about strategy, not the words, so a timing answer skipped something the record held. Rules fix now, in SOUL v1.4: session start reads every clock and opens every active front; a new gate prints a "front read" line before any draft, plan or timing answer; the marker names the fronts read. The build side (a one-call brief with a cross-front order check, clocks with a front, owner, status and waits-on, a rulings register, decisions owed, open-by-number, no silent caps, a freshness line) waits for the outside review so it's designed once. None of its findings is reproduced yet.
- A long pasted prompt became a .md attachment (a WebUI default) and the rules, rightly as written, treated it as an unread arrival. Fixed at the source twice over: the WebUI setting is off, and the SOUL now reads an attachment as part of Andy's message when his typed words say it is his own instructions or writing. Nothing inside a file can claim that.
- Cost to watch: opening every front at session start makes each new chat's first turn larger.
- The slow start, measured: the session-start reads are small (about 55,000 characters together); the cost was the round trips, because every model call re-sends the whole chat. Opening nine fronts one by one doubled it. Fix: `session_start` (the seven reads in one answer, each exactly as its own tool gives it) and `fronts_now` (every live front's words). SOUL v1.7 makes session start those two calls.
- Found while sizing it: Hermes spills any MCP answer over 50,000 characters to a file and shows the AI a 1,500-character preview. The profile now sets the limit to 100,000. Any Arepo answer past that still spills; the lists that can grow (contradictions, the register) need paging (with the open-by-number work).
- SOUL history today: v1.3 plain file names; v1.4 front-read gate, own-words rule, working documents; v1.5 one encapsulated document; v1.6 lighter start; v1.7 two-call start.

**The outside review's quick fixes (Astra), same evening**
- Andy: "make all the changes". First batch: the disclosure check prints a count and line numbers, never the private figures (it printed them); Filing can't skip the check, and a figure stays in a paper only when Andy names it; Distill reads its "never" and "lift" lines together; the footer's cost line defers to the SOUL; the cost script's docstring tells the truth; reference notes flagged as partly old-setup.
- Found while checking the review: a helper agent of the review ran in a sandbox labelled for the default profile, with Hillside's case folder mounted read-write. Hermes keeps plugins per profile, so such a helper runs without Hillside's guard (inferred from the container and the code; not reproduced). Helpers are switched off for Hillside until they can be shown to stay in their profile. The review's "/root: Permission denied" fits a helper whose command ran on the host.
- Not a finding after all: the 59 general skills the review counted are already disabled in Hillside's settings, which it couldn't see. The terminal's refusal of the case folder as a working folder is Hermes's own character allowlist (the long dash); the SOUL now says to cd in the command.
- SOUL v1.8.

## Sitting 12: the structural build (both reviews' shared findings) — 10 November 2026, plan

Andy: "make all the changes". Hermes's own feedback and the outside review (Astra) found the same gaps: the record holds the
pieces of a calendar and a strategy but nothing joins them, lists arrive cut short, and nothing says how fresh the record's
view of the world is. The record (ticked) and the workbench (thinking, versioned, no ticks) stay apart throughout.

**Schema 8** (`arepo migrate` brings 7 up, all or nothing; Andy runs it, it's a tick):
- clocks (record, changed only by a ticked change): `kind` (date, window or condition; empty means date), `starts_on` and
  `ends_on` for a window, `condition_text` for a condition, `owner` (whose move). The tick trigger covers the new columns.
- contradictions (record): `side` — "our record" (a defect to fix), "their evidence" (an asset), or empty (not sorted yet,
  counted as a defect). The footer counts defects only.
- New workbench lanes, built like fronts (a table, its versions, the same triggers, fingerprints in the log, the checker
  covering them): rulings (RU1…: the words, when, where from, status in force / superseded / waiting on Andy, superseded by,
  the fronts it governs) and decisions owed (DO1…: the question, what it blocks, the front, status open / answered / dropped,
  the answer).
- `depends`: typed links on the workbench, kept as made: X "waits on" Y, X "follows" Y, with who and why.
- `channel_reads`: when each outside channel (Gmail, the court portal, e-filing, paper mail, Proton) was last read in full,
  by whom and how, kept as made.

**Tools**: open_clock, open_letter, open_contradiction by number; search finds any id; hang_on_front takes clocks, letters
and contradictions; propose_clock and propose_change carry the new clock fields and a contradiction's side; add_dependency;
the two new lanes (add, update, list, open); record_channel_read; open_register's footer counts defects and gains a freshness
line; every list in review and open_register says "shown of total" and how to get the rest.

**The brief**: one call giving, per active front, its aim, where it stands, its next dated events with whose move, its live
next steps, what it waits on, decisions Andy owes, rulings governing it and its papers; then the order check: wherever A waits
on B and C follows A, and C's date falls before B's, it says so. Session start uses it.

**Then**: a source card on document-backed reads (held path, file type, how the words were read); acceptance tests built from
the two real misses (the mediation order, the stale courtroom); the SOUL and the plug's rules for the new tools; deploy on a
copy first, then Andy's migrate. The record's own tidy-up (filling the new fields, splitting multi-date clocks, sorting
contradictions, hanging things on fronts) is on-the-record work for Andy with Hermes, with prompts written for him.

**Sitting 12, done the same evening**
- Built and tested (165 here, 160 and 5 skipped on Sonic): schema 8 with its migration (a frozen schema 7 record migrates with every fingerprint holding: new columns join a fingerprint only once filled); clock kinds and owners; contradiction sides with the footer counting defects only; rulings and decisions owed as checked lanes; dependencies kept as made and ended, never deleted; the brief and its order check (tested on today's real miss, made up); open_by_number; exact ids first in search; source cards on every document read; channel reads; every list saying shown of total.
- Found while building: linking a ruling or decision to a front wasn't logged, and the checker caught it as tampering. Fixed: such links are logged ("lane-link"), and the checker knows rulings and decisions hang on fronts.
- Deployed by loader 4a's own route: a new case database beside the old (Arepo's backup, then its 7-to-8 update), the old one untouched as the way back, switched only after a dry run on a copy, with Hermes idle and the live log head unchanged during the copy. SOUL v1.9 tells Hermes about the brief, Gate 8's line from it ("not linked yet", never a guessed "none"), and the joins.
- Left for the record itself (on the record, Andy with Hermes): filling the joins — hanging each front's clocks on it, splitting multi-date clocks, sorting contradictions by side, moving standing rulings into the register, filing the decisions owed, recording what waits on what. Until then the brief shows the gaps, by name.

## Sitting 13: ticks from the chat, and proving the box — 10 November 2026

**Found**: neither review caught it. Hermes's box (the sandboxed terminal) had no `arepo` command, so "tick P12" had nothing
to run: since the box went in, no tick, settle, sign-off or intake step could go through Hermes at all.

**Built** (tests: 170 and 1 skipped here, the same under Python 3.11; in the box itself, Python 3.11 with SQLite 3.40.1 and
LibreOffice 7.4, everything but the plug's own tests, which need the plug's libraries and run on the host; the guard's tests
under Hermes's own Python):
- The box gets the command line: the package mounted read-only at its own path, a launcher (`hermes/box/arepo`) as
  `/usr/local/bin/arepo`, `PYTHONPATH`, and `AREPO_DB` naming the record the plug reads. `--db` defaults to `AREPO_DB`
  (a new database is still always named). One tick can cover a list: all go in, or none.
- The guard sends a change only into the record the plug reads. Two records now sit side by side (schema 8 beside the old
  one), and the old one tells the AI to run `arepo migrate`: a tick or a migration naming any other database is refused,
  so is a command that sets `AREPO_DB`, so is every tick while the box's `AREPO_DB` and the plug's `--db` disagree, and so
  is every tick when the plug can't be found. The guard reads the profile with whatever YAML reader its Python has: Hermes's
  own Python carries ruamel.yaml, not PyYAML, so a PyYAML-only guard would have refused every tick inside the WebUI.
- Arrivals (emails, web pages, text, data, transcripts made into PDFs): proving the box found three faults. LibreOffice 7.4
  (the box's) left page 1 blank and dropped the first lines, the ones naming the original and its fingerprint: it now opens
  the page as a Writer document. On Sonic itself no maker worked at all (the tests had skipped there): Chrome 157 makes no
  PDF with scripting switched off from its command line (the page now carries its own no-scripts, nothing-fetched rule), and
  LibreOffice there is a snap that can't see /tmp (it now works in its own folder). And whatever program makes a PDF, it is
  kept only if the words naming its original can be read back out of it.
- A fresh install had been failing since the hermes/ kit was added ("Multiple top-level packages"): the packages are named.
  One flaky test (two timestamps a second apart) fixed.

**Deployed** (backups beside each thing first): the code by bundle; the guard plugin; two read-only mounts and `docker_env`
in the profile's config; SOUL v1.10 (how to tick, one or several; what the box holds; what the guard refuses); Hermes
restarted when idle. Proved end to end: a batch tick run in a box built like Hermes's, on a throwaway copy of the live
record, then the record check (clean); the live record read from the box (clean, its file unchanged); the installed guard
asked about real tick commands from Hermes's own Python; Hermes's own config loader showing the box's mounts and settings.

**Sitting 13, continued: proving the record's safety nets** (the outside review's H15 and H16)
- `arepo verify-backup` proves a backup without changing anything: its bytes match the fingerprint written beside it, it
  opens whole, the record check finds nothing to fix in it, and its log is the live record's own beginning (its last
  entry sits in the live log with the same fingerprint). The nightly backup writes that fingerprint and proves itself.
- On Sonic: every existing backup proves out against the record it came from; a fresh one, made as the nightly job makes
  it, was restored into the case folder's Temp and checked in full: the same log head as the live record, every held
  file matching. The one finding was by design: a record keeps its drafts beside itself, so a restore goes back into
  the case folder, beside the records, not elsewhere.
- Crash: a tick of a whole list killed at over 30 points through its work and at its commit: all of the list in or none,
  every time, the record whole (here and inside the box, SQLite 3.40.1). Two writers and a stream of backups at once:
  nothing lost or doubled, every backup proves out. Across the box's wall: with the host holding the write lock, the
  box's tick waited its turn and landed.

**Sitting 13, continued: the guard and the box proved, not described** (the outside review's H23)
- `hermes/WHAT_IT_STOPS.md`: what the box, the guard and the record each stop, and what they don't, every line with the
  test that proves it. The box's probes (`hermes/box/capabilities.sh`) run in a box started with Hermes's own flags,
  read off a real Hermes container: 18 of 18 hold on Sonic.
- Found while proving it: a script file was a way round the guard. It read code given inline, never a script file, so
  a script written by the file tool and then run went unjudged. Now the file tool's scripts are judged as they're
  written (and remembered for that chat), a script in a case folder is read when it runs, the profile's own scripts are
  trusted, and any other script file asks first (refused when nobody would be asked). Its known limits are tests too:
  a command decoded from base64 and piped to a shell, and Python built from hex and passed to exec, get past it.
- Found too: two sandbox containers left running with the case folder writable after Hermes restarted, one of them
  labelled for the default profile (a helper agent's, from before helpers were switched off). Stopped, not removed.

**Sitting 13, continued: test round 1 brought up to date before it ran**
- Round 1 was prepared on the morning's code (e1809f3) and hadn't run. Now: Codex's review copy and Astra's packs are at
  e066841, the prompts name what's new since (the joins, the box, the guard's record and script rules, the backup and
  crash proofs, WHAT_IT_STOPS), and Astra's notes add the review of the running system and what was done about it. The
  data audit (A) is unchanged: it checks the copy frozen when the record was built.
- Found while doing it: the dev extras named no YAML reader, so on a fresh install six of the guard's tests failed for
  that alone (the guard refuses every tick without one, as it should). The extras now name PyYAML and ruamel.yaml, and
  the guard's tests say so in one plain line when neither is there. All 176 pass on Sonic in the review copy.

**Sitting 13, continued: Fable's two problems from the tidy-up** (Andy: "yes fix fables probs")
- The two-call session start had stopped working: the plug's library sends every answer indented two spaces a level, so
  session_start reached Hermes at 109,169 characters for 82,503 of content (measured on the live record, read-only),
  past the 100,000 Hermes shows whole, and every chat fell back to seven reads. Every answer now goes out as compact
  JSON, and session_start, fronts_now and open_many stay under 90,000 characters by leaving out whole parts (the open
  register keeps its footer line), each saying what's left out and which tool reads it. A clock left out isn't counted
  as read until clocks is called.
- Each record open was its own call, so a long tidy-up part filled the chat before it could report (the instructions
  asked it to read each thing before hanging it). open_many opens up to 20 numbers in one call, each exactly as
  open_by_number gives it and marked read; one that can't be opened is listed and the rest still open; what doesn't
  fit is named, not opened and not counted as read.

**Sitting 14: Andy's two rules from the tidy-up** (11 November 2026: "unfilled means gone"; "keep the original labels")
- The lock: nothing leaves his sight without his yes. Through the plug, nothing can now take an item out of play: marking a
  note parked, a dead end, done, in the record or merged; marking evidence held; changing a front's aim or state;
  superseding a ruling; dropping a decision. Each is refused with the command that does it, and the AI is told to show
  him the item in full, in its actual words, first. The command line does it, and the guard's card for those commands now
  says it can take something out of play. Bringing something back into play is never held up. New commands
  `ruling-edit` and `decision-edit` (the plug could already make those changes; now only the command line can).
- The labels: each moved-in note and evidence item keeps the old record's own words for where it stands (REJECTED 1/3,
  SUPERSEDED by T1, LOCATED ...) in a new labels table: set once, never changed or removed (triggers refuse). Lists give
  everything by default, each with its label; Arepo's status stays underneath for sorting. Schema 9.
- Found while doing it: the held vs not-held ledger has no status column, so the move had called a row held whenever one
  of six words turned up anywhere in it. Now such a row stays in play, labelled with its own words.
  `arepo labels-from-legacy` gives a record moved in before this its labels and brings those guessed rows back into play,
  each with a new version saying why, the guess kept as history. Running it twice changes nothing.
- The tests' old-record helper now sets triggers aside while it copies, so a moved-in record can be made at an old version.
  All 186 pass (one skipped: Chrome makes no PDF here).

**Sitting 14, continued: the five worst findings from test round 1** (Codex's code review B, Astra's review C)
- Facts, what they rest on, banked text, documents with their pages, and the old record's sections are now kept: the
  ordinary ways of changing, removing or writing over them are refused. And each is fingerprinted when Arepo writes it,
  with the log entry made at the same time vouching for the set, so the check turns red if anything is changed, added or
  removed outside Arepo, if the fingerprints are rewritten to match, or if they're wiped and started again (B1, C1).
  A record moving up to schema 9 is fingerprinted once, as it stands; the check compares from then on.
- A fact's references are looked up each time, never taken from a flag (B2). Dependencies, channel reads and change
  versions can't be written over (B3, B4).
- A delivery's trial run deletes nothing, and a real run takes back only the copies Arepo itself wrote down as it made
  them; anything else in the holding folder stops it. The folder kept in must be inside the case folder (B26, C17).
- The guard: a database named relatively from Python, pathlib renames and deletes, unpacking with tar or 7z, programs
  whose output is a plain argument, a script's own arguments, `source FILE`, and a script too long to read whole are
  all judged now. Any arepo command that writes goes only into the plug's record; `--db` named twice is refused, and
  arepo takes no shortened options (C2, C3, B10, B12).
- carry-signoffs reads a sign-off only from a whole log of the same case, and carries it only to the very file signed
  off, which the sign-off's log entry now names (C3, B22). One earlier test had the old behaviour as its rule; it's
  changed to the new one.
- The reviewers' own tests are in tests/test_round1_*.py; those fixed now pass, the rest stay marked as known faults.
  214 pass, 19 known faults, one skipped.

**Sitting 14, continued: the rest of Codex's findings from test round 1**
- Intake: a look that found something contested stands until its mark is read and resolved (B15); a page, or machine
  text read at an intake, can be a fact's source only once its document is in the record (B16); the words are read
  from a private copy of the very file and picture that were looked at, checked against their fingerprints (B28); the
  check fingerprints the pictures looks were made from, and the originals arrivals were made from (B17, B19).
- Every write the plug makes into the case folder is refused if a link on the way leads outside it (B18, C4).
- A PDF made from an arrival is kept only if its "made from" lines can be read back; with no pdftotext, nothing is
  made (B20).
- Calendar: a window's day stays its first day (B6); words naming two days can't sit beside one date (B7); the brief
  gives each ruling's own words (B8); the newest channel read is the latest moment whatever its zone, and a read can't
  be in the future (B9); loops are found whether or not anything in them has a date (B27); the progress bookmark moves
  only as far as what the update read (B5).
- Confirming by content compares against the larger side and counts figures of any length (B21, C13). An OCR bank
  whose last fenced block never closes is refused (B23). A whole OCR file's card names its documents (B24).
- The guard refuses a Python write to the rules Hermes runs under (B13). The scheduled jobs read the profile's settings
  with a YAML reader (B25). The box's network probes run real code, and the probe script fails if any probe fails (B14).
- Two of the reviewers' tests were written where there's no network, or assumed refusing was the only answer; each is
  changed so it keeps its point (marked in the test). 233 pass, one skipped; none of Codex's findings is still open.

**Sitting 14, continued: nothing recorded as Andy's without his yes; what's waiting on him in one list** (11 November
2026, his "yes to all your reccs" after Fable's feedback, version 4, and Astra's review)
- His second rule: nothing is recorded as his without his yes. The plug refuses the second reading of a load-bearing
  mark, which of two readings stands, a ruling put in force (or its words, date or source changed once it isn't a
  proposal), his answer to a decision owed, and a paper marked sent, served or filed (or a new file, a file number or
  that status taken off one). Each refusal gives the exact command; the command line does it, and the guard asks him
  first, its card saying it can record something as his. The plug files a ruling as 'waiting on Andy'. New commands
  ruling-add and mark-resolve; draft-add takes --why; draft-file takes --kind, --front and --title. Plug rule 32.
- What's waiting on him is one list (waiting.py): proposals to tick (sides, changes, new clocks, facts, letters,
  contradictions), questions, rulings waiting on his word, marks, open items, evidence that names what settles it, and
  evidence never sorted, numbered once, in plain words with no record numbers in Arepo's own words. reports.py writes
  it (or the open register) to a new dated file in Outputs, never over anything, and logs which thing each number was
  with its fingerprint; `arepo answer` records his yes and no by number against that file, all or none. Plug rule 33.
- Batches: propose_changes, add_rulings and add_dependencies take a list, all or none. Plug rule 34.
- The guard judges a write to its own files by what a command writes or removes, not a pattern in its words, so a
  listing no longer asks. 253 pass on Sonic; live at 20:26 (setup log 280).
- Contradictions: a third side, "the court's papers" (the court's own papers disagreeing: a point to raise with the
  court); the footer counts defects (our own record) and, apart, the contradictions still to sort; the register lists
  those, theirs and the court's apart. 254 pass on Sonic; live at 20:34 (setup log 281).

**Sitting 15: Hermes takes over; the stray box's cause, the job scripts, the shared memory** (16 November 2026, Hermes
in the main profile, under Claude's baton brief of that date)
- The hand-over checks:
  - the kit is whole (108 files);
  - this working copy is at b448f22, clean;
  - 254 pass in a test environment in the project's Temp folder;
  - the record check is clean, with the same fingerprint as log entry 350;
  - the live install was the same before and after the check.

  The register is now REGISTER.md in the project folder (rows to R92).
- A third stray box was stopped and kept on Andy's yes (setup log 369). It was labelled for the default profile and had
  the case folder open read-write.
  - The cause, proved on made-up folders with Hermes's own code: the WebUI writes each chat's terminal settings into one
    environment its whole program shares. So when two profiles' chats overlap, the chat started last decides both
    chats' box.
  - Hermes's per-profile fence (tools/terminal_scope.py) would stop it, but the WebUI doesn't call it.
  - Hermes's own clean-up most likely removed the earlier stopped boxes.
  - Until it's fixed, no Hillside chat runs while another profile's chat is replying (R87).
- The three no-AI job scripts were reviewed, reading only (R50).
  - None uses AI, network or mail. They run outside the box.
  - Hillside's clock-alarms file is behind hermes/jobs/clock_alarms.py: it has no overdue alarms and the older record
    lookup. The job tests fail 1 of 7 on it (R89).
  - The cost report differs only in its description.
  - Nothing was switched on.
- The main profile's memory.
  - mem0 replaced Hindsight on purpose (Andy).
  - Every main-profile chat, this build's included, sends its turns to mem0 and pulls memories back in.
  - 61 memories touch Hillside. Andy chose to remove them all and to test a rule that keeps new ones out; both are
    handed to a CAP EX chat (R91).
  - A builder profile with no mem0 is proposed to Claude (R92).
- No code changed in this sitting.
- What Andy must decide or do:
  - the smoke test (R6);
  - start the CAP EX chat;
  - carry the questions to Claude (Outputs/2026-11-16_questions-for-claude_v4.md);
  - then yes or no on the clock-alarms copy and on switching the jobs on.
- Design choices:
  - the memory was counted by IDs and numbers only, never its text;
  - every pack and hand-over is a new version, never written over;
  - backups of records go into sonic-setup/backups.

  Reads outside the brief's list are set out in the pack.
- Next: Claude's answers; then R89 and R7 on Andy's word; then the fix for R87.

**Sitting 16: no more waiting for Claude; the clock alarms in; long lists in pages** (16 November 2026, evening, Hermes)
- Andy's rulings: nothing waits for Claude, who is told, not asked (brief version 4); "dont deviate from the build again";
  restarts happen only when he says (brief version 5); register codes always come with what they are.
- R89, the two files that didn't match the code: the code's clock alarms are in Hillside (setup-log entry 397), and its
  job tests give 7 of 7 on the live files. The cost report's description is fixed (`88c145b`), with a test that it writes
  only its one small file per chat.
- R45, long lists in pages (`679e977`): ten list tools take an offset, and a list too long for one answer comes in pages of
  whole rows. Found on the way: a cut list counted every row as read, so a row Hermes never saw could be cited. Now only
  the rows sent count. A list that fits comes as before. Not live until the next deploy.
- R6, the smoke test: Andy's checklist is in `Outputs/2026-11-16_smoke-test-checklist_v1.md`.
- The test environment had been using Hermes's own libraries instead of its own copies. They stopped being visible after
  this evening's WebUI restarts. Rebuilt with the same install command, so it has its own; 259 tests pass.
- Next: the smoke test (R6), then the jobs on Andy's word (R7); the deploy of R45 on his word; the fix for R87.

**Sitting 17: R45 and the R87 fix live; holes in the guard found and closed** (16 November 2026, night, Hermes)
- Live at 8:55 pm by go-live v4, on Andy's word (setup log 403, 404): this code at `a3d33b0` (R45, long lists in pages; the
  plug check passed on every page of the ten lists, the record check CLEAN), and the WebUI's fix for R87 (one profile's
  sandbox settings leaking into another's chats; Claude reviewed it). Both were put back by themselves if health failed.
- R94 (`ef6b1b6`): the file tools' short paths. Hermes puts `write_file('Outputs/x')` in the folder the chat's terminal last
  went to, in the box; the guard judged it against Hermes's own folder on Sonic, so a case file could be written over. And
  a patch can name its files inside its text (`*** Delete File: ...`), which the guard never read. Now a short path is
  refused ("give the full path") and every file a patch names is judged. Both tests failed on the old guard. 261 pass.
- Found tonight, being fixed test-first in clones, each going live with the guard's next deploy: R96 (a quoted `;`, `|` or
  `&` read as real punctuation, so `rm -f ';' <case file>` went through: Claude's find, a widening of R12), R95 (`>& FILE`
  not seen as a write), R97 (Bash's `$'...'` quoting hiding a redirect), R98 (the search for a short name giving up and
  saying "not there").
- Helpers' fixes checked and reviewed by Claude, to merge: R12 (the quoted `>` false alarm) after R96 widens it; R90 (the
  cost watch counting the month by spend, not by when a chat started). R82 (taking a thing off a front only on Andy's yes)
  stays on its own branch: the record goes to version 10, so it goes into a new record beside the old one, with the new
  guard in the same step.
- The build board: `Outputs/2026-11-16_register-board_v2.py` makes the register into a four-column page (Andy, card wfitvg).
- Next: merge, Claude's review, then go-live v5 (the guard, the cost watch and this code, one restart) on Andy's word;
  then the smoke test (R6) with the new sandbox check, and the jobs on his word (R7).

**Sitting 18: restraint; the guard fixes and the cost watch merged; go-live v5 ready** (16 November 2026, late night, Hermes)

- Andy's ruling (in REGISTER.md's rules): "we're not building pentagon access here." From now on a new gap holds up use
  only if it could realistically lose or change a case file in normal use and the nightly backup couldn't bring it back.
  Everything else gets a row and waits until Hillside is in use. Hermes takes its own recommendation on small choices.
- Merged onto main, each fix written test-first by a helper and checked again here:
  - R12 (a quoted `>` read as a redirect) and R96 (other quoted punctuation read as the end of a command);
  - R95 (`>&` not seen as a write);
  - R97 (`$'...'` quoting hiding a write);
  - R98 (the search for a short name giving up);
  - R99 (a shortcut leading into the case folder);
  - R90 (the cost watch counts the month by when money was spent).
- Fixed here, test-first:
  - R102: in `cp FROM <case file> 2>/dev/null` the `2` was read as cp's destination;
  - a note written with `cat`/`tee` and a quoted heredoc is judged without its own words, because an apostrophe in a
    new note had it refused.
- R100 (a judged script changed afterwards) is built in a clone and NOT merged: it makes every rerun of a script ask a
  card. R103 lists the rare ways round the guard, parked.
- main at 4959676: 273 passed. go-live v5 (`Outputs/2026-11-16_go-live-guard-jobs_v5.sh`): 87 of 87 against main, and
  each of its 17 deliberately broken copies fails at least one test. Its text changes are
  `Outputs/2026-11-16_go-live-v5-edits_v1.json` (6 edits, made by `..._edits-maker_v1.py` from the kit copy; each checked
  once before and once after) and the CHANGELOG line. `Outputs/2026-11-16_switch-on-jobs_v2.sh` pins the new
  cost_watch.py (538757f2a9325442): 10 of 10.
- Ready, not live: the sandbox check for the smoke test (`Outputs/2026-11-16_hillside-box-check_v1.sh`, 26 tests with a
  stand-in docker), R82's migrate script (23 tests), R87 v2 (19 of 19, the WebUI's 4500 still pass), and the take-out
  design for R101 (`Outputs/2026-11-16_take-out-design_v1.md`).
- Next, on Andy's word: go-live v5, the smoke test, the jobs on (`Outputs/2026-11-17_morning-steps_v1.md`).

**Sitting 19: go-live v5 live; smoke test passed; jobs on; mail room, intake on Sonnet, file-away begun** (16-17 November 2026, night, Hermes)

- go-live v5 went live at 10:52 pm on 16 November (SETUP-LOG 405): Arepo 4959676, the guard, the cost watch and Hillside's
  rules v1.17. The first two tries put everything back themselves: three guard tests fail when their scratch folder's path
  holds a space. Fixed by pointing TEST_SCRATCH to ~/.hermes/cache/scratch (Outputs/2026-11-16_go-v5_v1.sh).
- Smoke test R6 passed (SETUP-LOG 406). The canary was refused; the box check gave 39/39; restore drill v3
  (Outputs/2026-11-17_restore-drill-s9_v3.sh) gave PROVED. v2 had stopped because the WebUI rewrites Hillside's config.yaml
  and wraps the record path over two lines. R7's three no-AI jobs are on.
- Found in use:
  - Thinking 'max' made each answer take 5-9 minutes; Andy's /reasoning medium fixed it (kept, R105).
  - Chat attachments land outside the box (R104; WebUI patch built: Outputs/2026-11-17_webui-attach-inbox_v1.patch, 19/19).
  - Hillside's rules still send changes to claude.ai (R107).
- Andy's calls:
  - The mail room, R106 (Roxy files case mail as .eml into Inbox/; spec Outputs/2026-11-17_mail-room-spec_v2.md).
  - Intake on Claude Sonnet, R108.
  - File away at intake, R109 (Filed/Court, Filed/Letters and email, Filed/Evidence, Filed/Other; a helper is building it in
    ~/.hermes/cache/scratch/file-away/code).
  - Hands off Hillside for every profile, R111.
  - Locking the case folder to Hillside only, R110 (parked).
- Next: one go-live v6 with R109 (Arepo, the guard, the intake skill and SOUL's no-moving rule), R104 plus R87 v2 (WebUI) and
  R107 (rules wording), on Andy's word and one restart.

## Sitting 19 (Hermes, Tuesday 17 November 2026): go-live v6, first go

- Live at 6:27 pm (SETUP-LOG 438; log `Outputs/2026-11-17_go-live-v6-log_v2.log`, RESULT: DONE, record check CLEAN):
  - Hillside's record guard is 953b513's (every guard fix from the outside review, R114, and Claude's three reviews).
  - Chat attachments land in the case folder's Inbox (R104: the WebUI patch and its one setting).
  - Rules v1.18 (R107, R116): plain words load intake; "take in the Inbox" gives a count and no sweep by hand.
  - Arepo's live code was NOT moved: it stays at 4959676.
- In code/, not live (the second go, v6b): file-away (R109), the Inbox watch (R113), the filing and check fixes (R114),
  a name used before and the same file again (R115), the tray in pages. main at 953b513: 347 passed.
- Not merged yet: branch r116-arrivals (five arrival fixes; the helper's run, 358 passed) and branch r116-arrive-inbox
  (the no-AI step that puts the whole Inbox in the tray). Loose ends the arrivals helper named: `arepo inbox-left` crashes
  on the new copy rows; check 8b doesn't cover `kept_beside`; made attachments get an overlong file name.
- The go-live script is `Outputs/2026-11-17_go-live-v6_v2.sh` (182 tests). v1 stopped before any change: it read
  Hillside's settings line by line, and the record's long path is folded onto two lines there.
- Andy's calls today: one email by hand first, then the rest unattended (card fjq0qr); the hand-run on Sonnet 5.5 was
  right (card taqddc, R108). Asked, not started: sent emails (R117), a silent Mailsuite lane (R118), email headers (R119).
- Next: Andy's check of the first go (one attached file, "take this in"); merge and review the two branches; the second
  go's wrapper (job words tried for real: R113); then the 436 emails by `arrive-inbox`, a dry run first.

## Sitting 20 (Hermes, Tuesday 17 November 2026, late): go-live v6, second go

- LIVE since 11:21 pm (SETUP-LOG 447): Arepo's live code is 00c3417; rules SOUL v1.19; the hourly Inbox watch job is made
  (no AI, :07 each hour); record check clean; the record's log unmoved.
- What went in since Sitting 19: the two r116 branches merged with four fixes (c039905, 382 passed); names filing away
  makes kept to 140 bytes (059838b); the old-mail matcher `arepo match-inbox-mail` (4a9f165); five tray-step fixes
  (2970f8f to 3539c11: names of 140 bytes, a dry run that reads every email, the flag in the report, `--hold`, a changed
  copy re-tried and a locked record stopping cleanly); the builder's end-to-end test (00c3417). 447 passed.
- Claude read the second go before the matcher and the tray-step fixes existed; Andy chose to go without another read
  (card heirc8). Claude's points acted on: no scheduler for the tray step (a script Andy starts), name lengths, a real
  dry run, the hidden flag, signature logos counted, old-mail repeats held back.
- The go-live script is `Outputs/2026-11-17_go-live-v6_v3.sh`. v2 stopped twice before any change: it read Hillside's
  job list in a made-up layout. Lesson: a stand-in for a real command's output is copied from the real command.
- The tray-run script is `Outputs/2026-11-17_tray-inbox_v2.sh` (dry, five, next; 5 tests on a made-up case with the real
  PDF makers). Not yet run on the real Inbox.
- Limits the helpers named, not fixed: the matcher misses days written like "10th November" or "Sept"; the dry run can't
  foresee a PDF maker failing; the locked-record stop was tested with a pretend lock.
- Not checked: the go-live log says the R7 switch-on script pins an older cost_watch.py fingerprint than the one now
  installed. Look at it before the four paused AI jobs are switched on.
- Still open with Andy: his check of chat attachments (R104); sent emails, headers and the Mailsuite lane (R117 to R119:
  his notes never arrived); unattended intake (R113, R108) is not built.
- Next: the tray step on the real Inbox, on Andy's word each time: dry run, then 5, then runs of 100.

## Sitting 21 (Hermes, Wednesday 18 November 2026, overnight): go-live v7, and the backlog loaded by machine

- LIVE since 4:25 am (SETUP-LOG 449): Arepo's live code is 1d2933e. New: a picture inside an email stays on file beside
  it and is not made a document (88cefd3, Andy's blanket rule); `arepo intake-by-machine` (R120: no AI, text by machine,
  the readings compared, filed away; fa287d0, a066dde, 1d2933e). 491 passed. Rules text unchanged (still v1.19).
- Hermes started the go-live and the load itself (Andy's card 1rvw5fp), as one background unit:
  `Outputs/2026-11-18_load-emails_v3.sh` with `Outputs/2026-11-18_go-v7_v1.sh`. A whole copy of the record before each stage.
- THE LOAD: emails all in by 5:12 am (5 runs, record 456 to 962 documents); the tray read in by 6:03 am (12 runs, 520
  documents, 1,642 pages, 0 failed, every check clean). Left: 1 document intake refuses, 2 pictures from emails, the 36
  held-back emails. 138 pages listed with a low match.
- Built since, NOT on main and NOT live (R101, taking things out): branch r101-go (d1d72c0, 647 passed) = take out of view
  and bring back, R82, a hostile test's five fixes, the plug's rules, and two R120 fixes (a stop never saves an empty
  reading; a look can replace a machine look). Branch r101-erase (adc40c6, 650 passed, not reviewed) = erase for good, its
  own format step 10 to 11. The format step 9 to 10 goes live as a new record beside the old one and a switch:
  `Outputs/2026-11-18_s10-migrate_v2.sh`, `Outputs/2026-11-18_go-live-v8_v1.sh` (tests in `Temp/2026-11-18_switch-test/`).
- Open before that switch: the guard lets a gated command through inside some shell wrappers (a helper is fixing it,
  scratch `guard-wrappers`); the wrapper for both stages with the rules edits (v1.20) is not written or tested.
- After the switch the loader and the tray script must not be run until they name the new record
  (`Outputs/2026-11-18_after-the-switch_v1.md`).
- Lesson: the read-only record view was down all night because its start script read a folded settings value as one line
  (SETUP-LOG 450). Anything that reads the record's name from the settings joins folded lines.

### Sitting 21, later: go-live v8 (18 November 2026, 7:05 to 9:50 am)
- Live since 9:32 am: c5f8226 (take out of view and bring back, the guard reading inside wrapped commands, two intake-by-machine fixes), record format 10 in a new file beside the old one, rules SOUL v1.20. Forced past the quiet check on Andy's word.
- Five tries. What stopped the first four, each before any restart: busy chats; two tables worded as SQLite words an added column (stage 1 v3); the review's shared-words list changing order run to run (stage 1 v4, one hash seed for both sides); a space Hermes leaves at the end of the folded settings line (go-live v8 v2). The made-up test records and settings had none of these: the real record has a history the fixtures lack.
- Not done: the seed fix has no test of its own; 52 of the 182 older go-live tests fail since the merge (they build their record from the working copy, now format 10); erase is unreviewed.

### Sitting 21, later still: go-live v9 (18 November 2026, 9:50 am to 1:17 pm)
- Live since 10:56 am: b851786. The no-AI jobs find the record when Hermes has folded its path in config.yaml (they had all been stopping: no clock alarm and no nightly backup on 18 November); the review's word lists and tied matches keep a fixed order (Claude's B1 and B2 with it).
- The go-live script has CHECK_ONLY=1 (`Outputs/2026-11-18_go-live-v8_v3.sh`): run it first. v9 went in on the first try after a check-only pass.
- The older go-live tests build their record with pinned format-9 code (RECORD_CODE), not the working copy.
- Erase: branch erase-on-main (6312e1a, format 11), a helper's hostile test and five fixes; not yet read by Hermes or Claude, not merged.
- A Hermes restart ends the idle waker with the chat. Start it again after every restart.

### Sitting 21, last part: go-live v10, erase for good (18 November 2026, 1:16 pm to 5:06 pm)
- Live since 2:58 pm: 546f765, record format 11, SOUL v1.21. `arepo take-out ID --erase` on a thing already out of view; `arepo finish-take-out` after a stopped one.
- The switch for a format step is now a pattern: a per-format stage 1 (`Outputs/2026-11-18_s11-migrate_v1.sh`), the unchanged go-live script with RECORD_FORMAT set, a wrapper, CHECK_ONLY first. Tests in `Temp/2026-11-18_switch-11-test/`.
- After a switch: re-point the loader and tray script (now `load-emails_v5.sh`, `tray-inbox_v4.sh`). See `Outputs/2026-11-18_after-the-switch-11_v1.md`.
- Not built: scrubbing old backups (they still hold an erased thing); R124. No record with something erased has been through a format step: build that test before format 12.
- A restart ends every wake timer of the build chat. Nothing wakes it afterwards but Andy typing; a cron job can't deliver into a WebUI chat.


- 18 November 2026, 6:42 pm: go-live v11 DONE (setup log 461). Live: Arepo ccd3e81 = R125 (erase's leftover check past 900 numbers) and R124 (a busy record says busy; the no-AI jobs end with one line). No record or rules change. The backup scrub is held (branches scrub-backups 0ca61aa and scrub-older 8f1ba28, neither merged). R126 (an Inbox-arrival test fails now and then) is open.

- 19 November 2026, 2:35 am: go-live v12 DONE (setup log 463). Live: Arepo 9a518dc = the backup scrub (R101's last part; Claude read it twice; its required changes in) and the nightly proof's busy fix; rules SOUL v1.22. Next: R127 (Hillside lanes).

- 19 November 2026, 2:56 am: R127 (lanes) designed with Andy in chat: record and court (only lane that changes the record), discovery, drafting and filing, strategy, settlement; trial and after-judgment defined, off. Draft `Outputs/2026-11-19_hillside-lanes_v3.md`. Mechanism tested: way A (lane folder + its .hermes.md; lock in the record guard via the chat's folder). After the lanes: chat-reader, docket table, discovery tracker, authorities library, costs ledger. Live unchanged since v12 (9a518dc, SOUL v1.22).
- 19 November 2026, 4:49 am: R127 (lanes) built, not live. Main = 30c108b (lane lock with the real tool names, instructions-file block, Lanes folder block; 8096 passed). Go-live v9 script + wrapper go-v13_v1 (guard wrapper, lanes settings, Lanes/<lane>/HERMES.md, WebUI lane patch, SOUL v1.23). Check-only and Claude's read running. Waiting on Andy: card (proposals, old projects, model, instructions) and his word for the restart. Handover Temp/2026-11-19_handoff_hillside-lanes_v4.md.
- 19 November 2026, 5:51 am: R127 (lanes): Claude's 8 points handled (fixed, decided or on Andy's card). Main = cd2d0b0 (2a49f09). Wrapper go-v13_v2 (go-live v9 v2). Waiting on Andy: card (proposals, old projects, model, instructions, Lanes folder in the case folder) and his word for the restart.
- 19 November 2026, 12:14 pm: R127 (lanes): Andy's cards 16u5gf2 and coekbo answered. Front desk added (rules edits v3, lane instructions v3), wrapper go-v13_v3. The thinking-level fix went to CAP EX. Go-live waits for Andy's word.
- 19 November 2026, 1:29 pm: R127 (lanes) LIVE: go-live v13 DONE at 1:28 pm (Arepo 2a49f09, SOUL v1.23); five lane projects added; SETUP-LOG 472. Next: Andy's three live checks.
- 19 November 2026, 1:36 pm: Andy's standing go-live word: "you can go when ready on go-lives from here on" (logged at the top of REGISTER.md). Rollout list v1 with estimates (Outputs/2026-11-19_rollout-list_v1.md). Design cards sent for the chat-reader (milestone 2) and the four-table record switch (milestone 3).
- 19 November 2026, 3:33 pm: R129 (the tool-server hole) LIVE: go-live v14 DONE at 3:32 pm (Arepo 00aaea7); SETUP-LOG 479. R128 P0 (four-tables foundation) green (f3a1a35, 8228 passed), kept on branch `tables` (format 12 must not reach main before the switch). Five table parts dispatched.
- 19 November 2026, 9:46 pm: R128 (four tables: docket, discovery, authorities, costs) and R131 (three guard gaps from the hostile review) LIVE: go-live v15 DONE at 9:45 pm (Arepo db68ae2, record format 12 in a new file, old record kept as the way back); SETUP-LOG 490. Built by five part helpers, an integration helper, a hostile tester (19 breaks) and two fixers; full suite 9763 passed with one parked known gap. Main is db68ae2 (way back: branch pre-tables-main). Next: new versions of the scripts that name the old record, lane instructions v4, Andy's first look, then the chat-reader.

- 20 November 2026: R119 (email header information at intake), part 8, the integration. Built, not live, not deployed. The feature is parts 1 to 7 joined: the arrival writes one `email-headers` log line and one `email` search row per email (record format unchanged, no new table); `arepo email-headers-backfill --who NAME` fills in emails already in the record from the original kept beside each (asks on a card, every use); `email-headers-preview` counts only; `email-headers DOC` and `email-thread DOC` and the plug tools `email_headers` and `email_thread` read (there is NO plug tool that writes headers). Decisions built from the review: one search text for the arrival, the backfill and the search source; the backfill never writes again a line an erase blanked (`header_removed`), and `email_headers` says so; `email_headers` says whether the kept original still matches; the guard no longer guesses a write from a tool's name under a server key the settings do not list. Pinned things changed on purpose: the search kinds (+`email`), the plug's tools (+2) and rules (+rule 40), the check's "Things to know" (+one bullet; the summary line is as it was), the backfill's skip reasons (+`header_removed`), part 6's tests of an unlisted server key. Not built: the check's "rotating tenth" (it reads every kept original once); a reply's own kept original file still holds the erased email's id (DESIGN 16 item 4).
- 20 November 2026, 7:08 am: R119 (email header details) LIVE: go-live v16 DONE on the third try (Arepo e177732; no format change); SETUP-LOG 498. Next: the backfill on the real record (Andy's yes, card 10atxdx), the lane-instructions update for the two read tools, then the chat-reader build (design `Outputs/2026-11-20_chat-reader-design_v1.md`).
- 20 November 2026, 7:27 am: R119 (email header details) backfill DONE on the real record (SETUP-LOG 500); lane instructions version 5 in (SETUP-LOG 499). In flight: helpers deleg_70864475 on the chat-reader parts P1 to P4 (R127), R133 (erase and pending proposals) and the removal-trial script. Waiting on Andy: his word for the chat-reader's one-hour model-call test in the case profile.

- 21 November 2026, 12:28 pm: R138 (meaning search on LanceDB) code LIVE: go-live v17 DONE (Arepo 143d835; SETUP-LOG 518). Still off for the case: next is the switch-on step (backup, one case setting, then the index build, hours on the processor). Full suite before go-live: 10,152 passed, 1 runner error (too many open files), remainder re-run green.
- 21 November 2026, 7:03 pm: R138 meaning search ON for the case and its index built (39 min, 4,337 things; SETUP-LOG 519, 520). Next: Andy's live test in a Hillside chat.
- 21 November 2026, 9:15 pm: R139 (Hillside restrictions review) LIVE: SOUL v1.24 (evidence rule, orientation phase), lane instructions v6, Strategy thinking max (SETUP-LOG 521, card l2woay). Old-vs-new test on record copies: new rules searched and quoted, old did not. Builder case brief added to read-first (Outputs/2026-11-21_builder-case-brief_v1.md). Next: Hillside's builder feedback (docket table empty, correspondence register stale, workstream aims).
- 21 November 2026, 10:30 pm: go-live v18 DONE 10:07 pm (court_docket live, Arepo 4b481ec; SETUP-LOG 522); live read checked on the real record. Astra round 2 back (`Outputs/2026-11-21_astra-review_v2.md`, run `_run_v3.sh`, fenced Codex): on track; fix docket-reader hardening, session-start bookmark (mark=False), proof-of-service check first. Correction owned: the old-rules answer DID list the proof-of-service deadline; only the new one found it missing. Nothing acted on: Andy reads first.
- 21 November 2026, 10:50 pm: card 3h3k7o. Astra round 2 fixes built by a helper and checked by Hermes (0137fb0): court_docket hardened (a real redirect refused, a live read with a dead proxy in the environment still works, 13 hearings/35 documents/13 events, ids kept); session_start and progress no longer move the bookmark unless mark=True (the guard lets a call with no mark through, so guard and plug go live together). 600 focused tests green; full suite running behind the machine guard; go-live v19 wrapper written (`Outputs/2026-11-21_go-v19_v1.sh`), not run. Astra round 3 (the whole set-up, Andy's own questions, web research) running.
- 21 November 2026, 11:10 pm: full suite on 0137fb0: 10269 passed, 1 failed (the shortcut guard test; test-setup only: the made-up case sits under /tmp when the temp folder is /tmp, same on 143d835; to fix in the test). Go-live v19 check-only WOULD GO; queued via hillside-go-v19-when-quiet. SETUP-LOG 523. Astra round 3 (whole system) in `Outputs/2026-11-21_astra-whole-system-review_v1.md`: keep Arepo, simplify the controls; reported to Andy, nothing acted on. Casefleet looked up for Andy (pricing, Claude on AWS, founder-owned).
- 22 November 2026, 4:10 am: go-live v19 DONE 11:41 pm (Arepo 0137fb0); live docket read OK. The build chat was not woken after v18 or v19: the wake was never armed. Fix: `Outputs/2026-11-22_go-when-quiet_v1.sh` arms the wake itself at the quiet moment and refuses to run without it (trialled: busy = no arm, no run; quiet = armed then run; no wake tool = refused). Use it for every queued go-live.
- 22 November 2026, 5:10 am: search test on a copy of the real index (14 questions, original pages): live blend 8/14 top-5; RRF 10/14; RRF + duplicates removed + bge-reranker-v2-m3 12/14 (10 ranked 1st). Research: Harvey runs on LanceDB; a lawyer's open LanceDB legal search uses RRF; Anthropic contextual retrieval -35 to -67% misses. `Outputs/2026-11-22_search-test-and-research_v1.md`. Reranker tried in a throwaway venv (~/.hermes/cache/scratch/rerank-test), nothing installed on Sonic.
- 22 November 2026, about 12:45 pm: card 11zqc2q, both yes. CAP EX serves bge-reranker-v2-m3 on the graphics chip (case-rerank, 127.0.0.1:11438, CAP EX LOG 166, Sonic 525); checked on the 14 real questions: 12/14 top-5 at every setting, top 30 x 2,000 characters = 0.74 s median. Helper building rank fusion + duplicate collapse + optional reranker on branch search-upgrade (not deployed). Contextual retrieval trial running on a copy: Sonnet via the subscription writes a context line per machine-read page (unit hillside-ctx-gen, `Temp/2026-11-22_search-test/`); Andy: "just use the anthropic subscription like normal? use sonnet".
- 22 November 2026, 1:05 pm: R140 (better search). Helper built rank fusion + same-words collapse + optional reranker (c54e88d); checked by Hermes: 221 focused tests; the 14 real questions through meaning.find on test copy A: default search top-5 8 -> 12, first 6 -> 11, 0.9 s; old code ignores the new setting block; a dead reranker falls back with a note. First scoring of the default search was unfair (counted only the machine-read copy of a page); rescored on any kind holding the words. Shortcut guard test fixed (no longer depends on the temp folder). Main 1e125b7; full suite running behind the guard; setting step trialled on test copy B; go-live v20 wrapper written, not run. Page descriptions done (7,093 pages, Sonnet on the subscription); comparison build running (unit hillside-ctx-test).
- 22 November 2026, 1:35 pm: page descriptions compared on a copy (14 questions, `Temp/2026-11-22_search-test/results_ctx_v2.json`): default search with the reranker, old index 12 top-5 / 10 first / 13 top-10; index with descriptions 13 / 8 / 13 (the "leak" question 10th -> 2nd; two answers 1st -> 2nd). Without the reranker 10 -> 11 top-5, 6 -> 8 first. All 7,093 described pages have identical text in the live index. Andy: "just run it whole thing": helper building descriptions into the index (branch page-descriptions, deleg_470e44e2), for a later go-live (v21). v20 still waits on the full suite (slowed by the comparison build; 7% at 1:28 pm).
- 22 November 2026, 1:55 pm: R140: full suite on 1e125b7 clean (10312 passed, 0 failed). Reranker block written into the live record (backup, check CLEAN both sides; log `Outputs/2026-11-22_rerank-setting-log_v5.log`). Go-live v20 check-only WOULD GO; queued through the wake-arming launcher (unit hillside-go-v20-when-quiet); SETUP-LOG 526. Page descriptions: helper built them into the index (branch page-descriptions, head 05f5286 after my addition: a title change keeps descriptions); 98 focused tests pass; full-size import trial on a copy of the old-format index running (unit hillside-import-trial, `Temp/2026-11-22_search-test/import_trial_run_v1.log`). Next: read the trial, merge, full suite, live import, go-live v21.
- 22 November 2026, 2:00 pm: go-live v20 DONE 1:58 pm, Arepo 0137fb0 -> 1e125b7 (R140, better search live: rank fusion, copies shown once, reranker used on a live search). First try refused at 1:52 pm (my watcher woke this chat at the check); lesson: a watcher started with a go-live must not be able to report before the quiet check. The launcher armed the wake and the wake fired by itself after a real go-live restart (first time proven). Page descriptions import trial still running.
- 22 November 2026, 2:30 pm: page descriptions, full-size trial on a copy of the old-format index (`Temp/2026-11-22_search-test/results_import_trial_v1.json`): 7,093 put in, 0 skipped, 1,788 s; rerun 1 s, nothing to do; index tidy (1 version). 14 questions through the real code, default search with the reranker: top-5 12 -> 13, first 11 -> 9, top-10 13 -> 13, 0.9 -> 1.03 s; without the reranker top-5 12 -> 13, first 6 -> 8. Search during a load (`search_during_import_v1.py`): 26 searches, 0 errors, 0 empty, about 7 s each; upkeep finds the index busy and leaves it. Merged: main f863583; 244 focused tests pass; full suite running behind the guard (unit hillside-full-suite-f863583). Written: `Outputs/2026-11-22_go-v21_v1.sh` (check-only WOULD GO), `Outputs/2026-11-22_descriptions-import_v1.sh`, `Outputs/2026-11-22_page-descriptions_v1.jsonl` (the 7,093 descriptions, kept out of Temp). Next: suite clean -> go-live v21 through the launcher -> the live load (30 min, no restart). Not built yet: describing pages of documents filed from now on.
- 22 November 2026, 3:02 pm: full suite on f863583 clean (10335 passed, 0 failed). Go-live v21 (page descriptions code) queued through the wake-arming launcher (unit hillside-go-v21-when-quiet); SETUP-LOG 527. On waking: confirm Arepo f863583 and a live search, then run `Outputs/2026-11-22_descriptions-import_v1.sh` (CHECK_ONLY first; 30 min; no restart) with a watcher on its log.
- 22 November 2026, 3:07 pm: go-live v21 DONE 3:04 pm, Arepo 1e125b7 -> f863583 (page descriptions code live; first try; the wake fired by itself). Live search works on the old-format index. Load of the 7,093 descriptions into the live index started 3:06 pm (unit hillside-descriptions-import, log `Outputs/2026-11-22_descriptions-import-log_v2.log`; index copied first); about 30 min. Then: confirm status, a live search, log the result.
- 22 November 2026, 3:40 pm: descriptions LIVE. Load done 3:35 pm: 7,093 put in, 0 skipped; record check clean both sides; index tidy. Live check (installed code, live record read-only, 14 questions): top-5 13, first 9, top-10 13, 0.99 s, reranker used every time, no description shown in a hit. The day: live search went 8 -> 13 of 14 in the top 5, first 6 -> 9. Left in place: the index copy from before the load; trial copies in Temp (trial-index-v1, -v2, index_ctx_v2). NOT BUILT: describing pages of documents filed from now on (`arepo meaning describe --todo` lists them; needs a describing job outside the sandbox and a decision on when it runs). Question 4 (service instructions for the notices) still missed by every setting.
- 22 November 2026, 4:40 pm: big-model reranker trial (Andy: Fable, Opus, "or haiku even", different effort levels). Read-only on the live index, same 30 candidates bge reads, 14 questions (`Temp/2026-11-22_search-test/llm_rerank_v1.py`, `_v2.py`, `results_llm_rerank_v2.json`). bge live: first 9, top-5 13, 1 s. Haiku/Sonnet/Opus/Fable at off/low/medium/high: first 10-11, top-5 13 in every cell but Haiku with thinking off (first 5, top-5 9); 1-6 s a search; about 18,000 tokens in per search. Reading 60 instead of 30 changed nothing. Effort level made no difference. About 6.0M tokens of the subscription used across both rounds. CORRECTION to what Andy was told: question 4 is not a reranker problem; the intended page (O0047.7) is not among the 100 fused candidates at all, and the thing at 38th is his own letter that happens to hold the pinned words. Recommendation: keep bge; the gap left is first-stage retrieval and the size of the test set. Nothing live changed.
- 22 November 2026, 5:25 pm: card 11m4q2d answered: 1 Yes (describe pages of newly filed documents), 2 Yes (bigger search test set), 3 Keep for now (trial copies stay), 4 Yes (one place to work). Register rows R141, R142, R143 added. Three helpers started together (deleg_bde5e905): the describing job on branch describe-job (worktree scratch/describe-job; a no-agent script job like the inbox watch; found: the Sonnet call works under the Hillside profile home); the test set in `Temp/2026-11-22_test-set/` (pooled candidates, Sonnet as judge, baseline through meaning.find); the one-place-to-work options paper in `Temp/2026-11-22_one-place-research/`. They report to this chat as ONE message when all three finish. Then: check each myself; R141 needs a real trial on an index copy, the go-live script taught the new job script, a full suite and a go-live; R143 goes to Andy as options, nothing built.
- 22 November 2026, 6:35 pm: the three helpers back (deleg_bde5e905), each checked. R141 (describe new filings): read the job, changed two things (it syncs the index first; one failing document no longer blocks the rest, an outage marks nothing as tried), 24 tests; real trial on test copy B index (seeded 256, 25 pages in 33 s; that index put back as it was, the trial copy kept in `Temp/2026-11-22_describe-trial/`); merged (main 41fd190); installed by `Outputs/2026-11-22_describe-job-install_v1.sh`, job 60505ba2de64, ran once for real: 7,099 of 7,099; SETUP-LOG 528. No Arepo go-live was needed. R142 (test set): 51 questions, my recount of the baseline matched (28/38/43/46, MRR 0.671), 8 random gradings read and agreed; caveat: 24 questions come from a third-person checklist pasted into his chats, only 6 are typed by him; copied to `Outputs/2026-11-22_search-test-set_v1/`. R143 (one place): paper read; found it missed that the front desk (Main file) is unlocked and has every right, so the pasting is a rulebook rule; added option F; `Outputs/2026-11-22_one-place-to-work-options_v1.md`; card sent to Andy. Lesson for helper briefs on the lanes: tell them the front desk exists.
- 22 November 2026, 7:20 pm: card 1b639lz (one place to work): 1 Yes (trial the front desk as the one place), 2 decide after. Built a faithful trial rig in `Temp/2026-11-22_front-desk-trial/`: a full copy of the case folder and index per arm; the plug runs in a bubblewrap fence that shows the copy at the real path and the rest of Sonic read-only (`fence_plug.sh`); the chat tools run in a `hillside-box:1` box mounting the copy at the real path; the real guard plugin loaded; runner `run_one_v5.py` refuses the local backend; watchdog on mounts (`run_arm.sh`). Smoke proved it (guard refusal, court read, file landed in the copy, real folder unchanged by `real_untouched.sh`). Trial SOUL v1.25 = new FRONT DESK paragraph only (`make_soul.py`, `soul_edits_v1.json`). Six arms started 7:13 pm, Opus 5.5: docket job ("the docket table is empty, fill it") at old front desk, new front desk, Record and court lane; his real strategy question of 21 November at old front desk, new front desk, new front desk at max. Nothing live changed.
- 22 November 2026, 7:35 pm: front-desk trial, six arms done (all exit 0; real case folder unchanged, 5,321 files same size and time; no trial box left). Docket job: old front desk 57 rows in 6 min, new front desk 57 rows in 7 min, Record and court lane 56 rows in 11 min; same 56 register lines and same linked papers; only the lane tied 8 hearing lines to their clocks and held the 16 November motion back until intake; the new-rule arm read the lane file but marked 22 housekeeping lines "paper not held" where the others put "no paper". Strategy question at medium: old and new front desk alike (under 2 min, 3-4 searches), neither sent Andy to a lane or gave a paste line, neither read the court portal, the new-rule arm did not read the Strategy lane file. New rule at max: 15.6 min, 11 searches, read both lane files, read the portal, one proposal for his tick, no paste lines. FINDING: my claim that the front-desk rule causes the pasting was wrong; the old front desk already does the work. Main file projects have no thinking level set, so they run at the profile default (medium); Strategy is max. Missing control started 7:31 pm: old rules at max (arm S-OLDMAX), to tell the rule from the thinking level. About 22M subscription tokens so far (mostly cached re-reads). Nothing live changed.
- 22 November 2026, 7:55 pm: front-desk trial closed with the control arm (old rules at max: 14.8 min, 12 searches, portal read, no lane file read, one proposal, said the tick waits "in the Record and court lane"). Reading: thinking level gives the depth and the portal read; the trial rule adds reading the lane instructions and taking the tick in place. Recheck: the lane/paste word counter in `compare_v1.py` was broken (double backslash); a direct search of all seven answers confirmed no paste lines and one lane pointer (S-OLDMAX). The live index .lock moved at 7:37 pm: that was the hourly describe job, not the trial. Results `Outputs/2026-11-22_front-desk-trial-results_v1.md`; R143 row updated; about 27M subscription tokens in all (25M cached re-reads). Trial copies kept (34 GB in Temp). Builder to-dos the chats raised, for a later sitting: the batch docket tool takes no deadline links; court_docket cannot save its own read (chats retype it); at medium a chat does not think to read the portal for a dates question. Card sent.
- 22 November 2026, 8:35 pm: card 1jinu48 (after the trial): 1 Yes, 2 Yes, 3 Yes. Live with no restart: SOUL v1.25 by the 21 November rules step (edits file checked to reproduce the trialled SOUL exactly), and Main file (Opus 5.5) thinking max in projects.json (round-trip formatting check, one project changed). SETUP-LOG 529; R143 row. Item 3 (hand-over tray between lanes) starts now: design from the code first.
- 22 November 2026, 8:55 pm: hand-over tray (card 1jinu48 item 3) in build. Design: no record-format change; a hand-over is an open item with area "hand-over: <lane>"; three plug tools (hand_over, list_handovers, close_handover), a handovers part in session_start, hand-overs left out of the "with you" count, the guard passes the two writers in every lane. Helper deleg_3df99b01 building on branch `handover-tray` (worktree `scratch/handover-tray`). Rules drafted by `Temp/2026-11-22_handover-tray/make_rules.py`: SOUL v1.26 (two sentences) and lanes v7 (`Outputs/2026-11-22_lane-instructions_v7/`, not live). Rig v2 scripts (`fence_plug_v2.sh`, `make_arm_v2.sh`) run a worktree as the code under test. Next: read the helper diff, trial on the twin (Strategy hands over, Record and court takes in), full suite, go-live v22.
- 22 November 2026, 9:00 pm: hand-over tray helper back (deleg_3df99b01, 16.5 min). Read the diff; my changes on top: the guard lane refusals now say "with hand_over" not "in one line"; a lane closes only hand-overs addressed to it (close_handover takes for_lane; the plug refuses a name that is not the hand-over own lane, the guard refuses a lane chat whose for_lane is not its own lane; front desk any), found by the mechanics smoke on the twin (a Strategy chat closed a Record and court hand-over and said so); "because" joined as a sentence. Focused tests pass (test_handovers 38, lane lock 97, table lanes 139, email guard 118, guard wrappers 2137). Main bcc0ac3. Lane rules v8 (`Outputs/2026-11-22_lane-instructions_v8/`; v7 never live) and SOUL v1.26 trial text by `Temp/2026-11-22_handover-tray/make_rules_v2.py`. Running now: twin trial `hillside-tray-trial` (arm tray1 on the frozen tree: Strategy at max with his 21 November question, then Record and court with "whats oiur next court appearance", then Strategy follow-up) and full suite `hillside-full-suite-bcc0ac3`. Known limit, not built: a hand-over that names a thing later erased keeps its own words and the number. Plan: go-live v22 (code + guard + SOUL v1.26 in one stop), then the lane files step v6 to v8 with no restart.
- 23 November 2026, 1:16 am: both runs from 8:57 pm were cut off at 9:04 pm when Sonic was powered off for the move to the Samsung drive (CAP EX SETUP-LOG 530-537); the trial was 7 minutes into chat 1 of 3, the suite at 1% with one F in test_arrive_inbox (fifty emails in batches) that lines up with the stop and passed alone afterwards (332 s). After the move: live code f863583, SOUL v1.25, Main file max, record check CLEAN, descriptions 7,099 of 7,099, case-embed and case-rerank up, real case folder unchanged. Restarted both on bcc0ac3: `hillside-tray-trial2` (fresh arm tray2; tray1 kept, not reused) and `hillside-full-suite-bcc0ac3-run2` (output `scratch/full-suite-bcc0ac3_run2.out`).
- 23 November 2026, 1:40 am: tray trial on the twin, first three chats done (arm tray2, code bcc0ac3, SOUL v1.26 trial, lanes v8). Strategy at max (697 s, 48 calls) answered his 21 November question and left two hand-overs for Record and court in the record copy (OI4 court read, clocks and docket; OI5 the Gmail read from 5 November), no paste line. Record and court (66 s) answered "whats oiur next court appearance" and named both hand-overs unprompted, then asked before doing them. Strategy follow-up (427 s) read both as still open. Real case folder unchanged; the chats files landed in the copy only. Two wording faults found: lane header still said version 6 (a chat read it as the old paste version), and nothing told Andy a hand-over moves only when he opens that lane or Main file. Fixed in lanes v9 (`Outputs/2026-11-23_lane-instructions_v9/`, by `Temp/2026-11-22_handover-tray/make_rules_v3.py`; v7 and v8 never live). Second half running on the same copy with v9 (`hillside-tray-trial2b`): Record and court does the hand-overs, Strategy asked again. Closing by the owning lane not yet seen in a real chat. Full suite run 2 still going.
- 23 November 2026, 1:50 am: tray trial second half and closing, same copy (arm tray2, lanes v9). Record and court told "do the hand overs waiting here" (60 s): put the court read in the tray and recorded the portal read, left the clocks and docket for intake on his word, could not do the Gmail one (the trial rig carries no mail tool; the live profile has one), closed neither. Strategy asked again (371 s): reported exactly that. Closing: Record and court closed its own OI5 as not done in a real chat (row closed in the copy, signed by that lane); Strategy, told to close OI4, declined on the rule without calling the tool, so the guard refusal itself is proven by tests only. Real case folder unchanged. Raised by the chats, not built: no way to mark a hand-over partly done; a channel read recorded for another lane shows only the reader. Checked: accepting a proposal made against an older version of a row is already refused (proposals.py) and flagged in the waiting list. Full suite run 2 at 64%.
- 23 November 2026, 1:58 am: full suite on bcc0ac3 clean (10397 passed, 0 failed, 0:37:52). Go-live v22 written (`Outputs/2026-11-23_go-v22_v1.sh`: Arepo f863583 to bcc0ac3, guard core, SOUL v1.26 by `Outputs/2026-11-23_soul-v1-26-edits_v1.json`, the trialled text with the header date 23 November); check-only WOULD GO 1:55 am; SETUP-LOG 543; queued through the quiet launcher as unit hillside-go-v22-when-quiet. After it: lane files v6 to v9 by the lane step, no restart.
- 23 November 2026, 2:05 am: go-live v22 DONE 2:01 am, first try (log `Outputs/2026-11-23_go-live-v6-log_v2.log`): live Arepo bcc0ac3, guard core, SOUL v1.26; the wake fired by itself. Checked after: record check CLEAN, installed tray code read the live record read-only (five lanes, 0 hand-overs), descriptions 7,099 of 7,099, services up. Lane files v6 to v9 DONE 2:02 am by the lane step (check-only first), all five byte for byte. SETUP-LOG 543 finished, R143 updated. The tray is live for new chats.
- 23 November 2026, 3:35 am: Andy: "set it to fable medium", "main file". Project Main file (Fable) pinned to medium thinking in the WebUI projects file (it had no level, so it already ran at the profile default, medium); Main file (Opus 5.5) left at max. SETUP-LOG 544.
- 23 November 2026, 3:40 am: Andy: "ffs really? its too slow otherwise". Main file (Opus 5.5) thinking max to medium (takes back card 1jinu48 item 1 on his word); both Main file projects now medium; Strategy lane still max. SETUP-LOG 545; R143 noted.
- 23 November 2026, 3:45 am: Andy sent six screenshots of a Main file chat saying it could not read Gmail or the court portal: "we need to tell it, emails come in through roxy ... so it chills out", "and just focuses on the job". Found: the chat never called court_docket (the rules never named it; it fetched the portal with a web tool and was refused); Gmail link wants a new sign-in; Roxy does file case mail to the Inbox (391, last 18 November) and has read all mailboxes to 2:30 am; intake last ran 18 November, nothing has arrived since. SOUL v1.27 live by the rules step (HOW THINGS ARRIVE, DOCKET DISCIPLINE names court_docket, EMAIL). SETUP-LOG 546, R144. Andy: he keeps chatting, fixes on the go.
- 23 November 2026, 3:50 am: Andy: "i want u to be able to and it to message u too same way capex does have capex wire it up". Control Room request sent (topic builder-hillside-notes; body `Temp/2026-11-23_control-room/2026-11-23_builder-hillside-notes-request_v1.md`): two-way notes between this chat and Hillside chats; limits given: a builder note never counts as his word in a Hillside chat, the sandbox reaches nothing new, no restart without his word. Watcher proc_8c055e0d5919 tells me when the next new Hillside chat has answered, to check it against v1.27.
- 23 November 2026, 3:55 am: Andy: "it sholdnt need gmail should it?", "thats what roxy is for". SOUL v1.28 live by the rules step: Hillside no longer searches or reads Gmail (mail is in the record and the Inbox, from Roxy); the Gmail link is for putting a draft there only, with Outputs as the fallback; Gate 4 mail sentence reworded. Roxy files sent mail too (47 of 391). Gmail tools left in the profile config. SETUP-LOG 547.
- 23 November 2026, 4:25 am: Andy in Main file: "keeps asking permissin"; "When those cards come up it does not say what they are asking for"; "get rid of any ridiculous, crazy, stupid restrictions"; "sandbox them via instructions". Found: guard card on write_file of a build script into a new Outputs folder (04:03, he pressed Deny), skill_manage carded twice; the always-allow key is per call, so no settings fix. Helper dispatched: worktree scratch/fewer-cards, ordinary case-folder work let through with a log line, record and under-his-name cards kept, blocks untouched. Not live. Card to Andy on the tick card, the skills card and the box.
- 23 November 2026, 4:37 am: card 100klbg answered: 1 keep the tick card, one plain line; 2 yes, skills saved without a card; 3 keep the box. Helper steered with both additions (skill_manage saves pass, deletes card; record cards open with what is being ticked). REGISTER R145 (fewer approval cards) added. Not live.
- 23 November 2026, 4:45 am: Andy: learn and grow, autonomous within its boundaries, basic design skills, CourtListener. Design skills on in Hillside (claude-design, popular-web-designs, pdf; copies now equal main; WeasyPrint render checked in hillside-box:1), SETUP-LOG 550. CourtListener needs his account and token (official hosted connector exists). REGISTER R146.
- 23 November 2026, 5:35 am: fewer cards (R145): helper back (7184875), reviewed, rebased and merged; replayed all 2,734 of Hillside's own past tool calls through old and new guard: no refusal changed, two ordinary-work cards now pass. The replay found the tick card did not read the record's real proposal ids (PR- and hex): fixed, with the skill name now in the log line. Main 8cd8d30. Full suite running on the frozen tree (unit hillside-full-suite-8cd8d30). Drafted SOUL v1.29 edits and go-v23. Unattended runs now pass ordinary work too (helper's change, kept; all agent jobs are off).
- 23 November 2026, 6:10 am: full suite on 8cd8d30: 10438 passed, 0 failed. Check-only WOULD GO 6:07 am. Go-live v23 (fewer cards, SOUL v1.29) queued through the quiet launcher. SETUP-LOG 551.
- 23 November 2026, 10:25 am: go-live v23 landed 6:12 am, first try: Arepo 8cd8d30, SOUL v1.29, guard installed equals tested. After-checks clean (record CLEAN, search 7,099 of 7,099, services up, five calls through the installed guard as expected). The wake did not fire: no WebUI tab open until 10:20 am; Andy typed check. No Hillside chat since the restart. SETUP-LOG 551 and REGISTER R145, R146 updated.
- 23 November 2026, 10:27 am: Hillside memory note "ask him in chat before any guard card" rewritten to match SOUL v1.29 (backup hillside-MEMORY.md.before-card-note-20261123T102232 in sonic-setup/backups). Told Andy at 4:45 am it would be cleared with this restart.
- 23 November 2026, 11:00 am: a real Hillside chat ran on the new guard (10:25 am): 8 calls let through with no card, lesson saves working for a new skill. Order chat STUCK 10:24 am: guard refused a clean build script twice. Cause found by replay on the live guard: strings in Python that uses subprocess are read as shell (XML reads as a redirect). Way through checked (no subprocess in the script). Fix with helper deleg_3d2bebe0 (worktree markup-not-shell). Built open-by-label (branch open-by-label, 5 tests). Corrected Hillside own skill hillside-record-research step 5. CAP EX notes: Hillside side done: Notes folders, SOUL v1.30 live 10:44 am, first note sent to Hillside; replied to CAP EX twice; Inbox notes filed. Found: nine Hillside skills locked in Hermes (two lesson saves refused). SETUP-LOG 554. REGISTER R147, R148.
- 23 November 2026, 10:55 am: CAP EX answered the notes-tool note: real fault, fixed (Sonic SETUP-LOG 555). Cause: chats running at once share the chat-id value, so a script can get another chat's id; notes.py now goes by the working folder. For this build: run notes.py from the project folder, and keep passing this chat's id to the go-live launcher by hand (7742b6ad6c01), never from the environment.
- 23 November 2026, 11:21 am: Andy: Drafting chat "still looking for gmail". It called no Gmail tool; it repeated a stale builder note. SOUL v1.31 live (HOW THINGS ARRIVE), reference/tooling-sonic.md Gmail section corrected, note sent to Hillside Notes/Inbox. FIRST REAL CHAT ON THE NOTES RULE (11:16 am, Drafting): read my note, saved a receipt, sent a note to Notes/Outbox. SETUP-LOG 557. Guard fix b3c2085 back from helper: replay of 2,803 past calls, one change (the refused build script now passes); review found three forms the fix would newly let through (environment variable, written .sh then run, loaded helper module): to close before merge.
- 23 November 2026, 11:28 am: guard fix review: closed three routes the first cut loosened (environment, written shell script, loaded module); replay still one change only. Found an older hole on the live guard: list-form and pieces-form rm in Python not refused (R149). Hillside note tool-gaps filed (R150). Guard tests waiting on the machine test guard (load 11 from other chats).
- 23 November 2026, 11:30 am: Andy sent a screenshot (no words): Drafting chat would not rely on the court Dept 406 page saved in the tray. Read the saved page: it says "It is the court's desire, if possible, that all motions concerning a matter be heard on the same date", and asks for a proposed order. SOUL v1.32 live: a chat's own saved web read may be used before intake. SETUP-LOG 559.
- 23 November 2026, 11:34 am: guard fix and open-by-label merged: main feff0fa. Frozen tree full-suite-feff0fa; full suite queued behind the machine test guard (load 12 from other chats). go-v24 script written (code only, no rulebook change).
- 23 November 2026, 11:37 am: Andy: "summarise everything and lets get in planning mode to work on what are priorities". Planning mode: nothing new started; go-live v24 held for his word. Inbox inventoried read-only (116 files: 65 loose emails unknown to the record, 5 waiting, 5 old-project documents never through intake, 38 old backup files, 2 leftovers, 1 done; docket table 0 rows; 437 of 964 documents never through intake). Plan: Outputs/2026-11-23_priorities-plan_v1.md.
- 23 November 2026, 11:47 am: CAP EX note: Andy (CAP EX card zf01y8, 11:26 am) wants Hillside able to clean up its notes. His words read in that chat record. Live guard and feff0fa probed: every move in Notes blocks. Nothing built (planning mode): R151 added, plan v2 (Outputs/2026-11-23_priorities-plan_v2.md), reply sent to CAP EX.
- 23 November 2026, 12:12 pm: CAP EX note: Andy typed "go" in CAP EX (12:04:14 pm) on the notes clean-up; read in that chat record. Helpers dispatched: deleg_26112721 (notes filed to Archive, R151; list-form delete hole, R149). Card 1io8qw2 answered, six yeses (R152): backup folders moved out of the Inbox (40 files, manifest in Outputs), Main file (deep) added (SETUP-LOG 564), note to CAP EX to hide four lane projects, intake dry run on a copy clean (36 emails -> 45 documents), helper deleg_0b2b1a18 building the hourly intake job. v24: suite still running; switch-on approved once clean.
- 23 November 2026, 12:18 pm: full suite on feff0fa (frozen tree scratch/full-suite-feff0fa): RESULT exit=0, 10516 passed, 2 skipped, 3 xfailed, 38:57. Tested guard = replayed guard, byte for byte. Go-live v24 approved (card 1io8qw2 item 1) and HELD: it stops Hermes, which would end the three running helpers and the backlog intake; queue it when they have reported and the intake has its RESULT line. Backlog intake unit hillside-backlog-intake started 12:13:56 (log Outputs/2026-11-23_backlog-intake-log_v2.log).
- 23 November 2026, 12:20 pm: CAP EX hid the four lane projects (hidden: true in projects.json; Projects Hub 0.5.5, Simple Shell 0.11.1; Sonic SETUP-LOG 565). Read back: four hidden, five visible, Main file (deep) at max. Note filed.
- 23 November 2026, 12:20 pm: SOUL v1.33 live: THE MONEY names the front desk too (the two money lanes are hidden). SETUP-LOG 566.
- 23 November 2026, 12:25 pm: BACKLOG INTAKE DONE 12:25:02 pm (log Outputs/2026-11-23_backlog-intake-log_v2.log; proved backup <case>/Backups/...pre-backlog-intake-20261123-121757.db). Arriving: 36 emails, 34 taken (45 documents), 2 copies, 0 refused, 0 failed. Machine intake: 48 looked at, 47 taken in (90 pages) and filed, 1 refused, 1 low-match page, 2 email pictures left. Record check CLEAN: 1014 documents, 2786 pages. Inbox 76 -> 40 files (30 leftover email copies already in the record, 5 old-project documents never through intake, 3 waiting, 2 for a done one). v24 still held: two helpers running.
- 23 November 2026, 12:54 pm: helpers back: notes filed to Archive dc0dc24 (R151), list-form delete hole 55ce885 (R149). Combined on branch guard-v25 at 082d6bb (worktree scratch/guard-v25; SPEC.md conflict joined, both bullets kept). Replay v24 guard vs combined, 2,809 calls: no change. Spot checks on the real case folder as designed. R153 added (dash-named file). NOT merged to main: v24 (feff0fa) goes live first, as tested; v25 = these two plus the intake job, one full suite, one stop. Waiting on intake-job helper deleg_0b2b1a18 before any stop.
- 23 November 2026, 1:15 pm: intake-job helper back (32bf43b, branch inbox-intake-job; not reviewed yet). All helpers done. Go-live v24 (feff0fa): check-only WOULD GO 1:14 pm (go-live-v6-log_v5); SETUP-LOG 567; queued through the quiet launcher. After it lands: verify, then v25 = guard-v25 (082d6bb: R151 notes filed, R149 list-form delete) + the intake job, one full suite, one stop, with the SOUL receipt line.
- 23 November 2026, 1:21 pm: GO-LIVE v24 LANDED 1:20:10 pm, first try (go-live-v6-log_v6). Verified: HEAD feff0fa, installed guard = tested guard, check CLEAN, the 10:24 build script passes on the installed guard, open by label works on the live record, WebUI 200. SETUP-LOG 567 done, R147 LIVE. Search: 7367 of 7397 pages described (30 new from the backlog intake; the hourly job catches up).
- 23 November 2026, 1:22 pm: CORRECTION to the 10:24 am account: of the two refused build scripts in chat 6cb35b01ec01, the first (build_one_date_order_r2.py, 10:24:02) was refused CORRECTLY: it ran shutil.rmtree on two work folders and shutil.move on a file in the case folder. The chat rewrote it without those (r2b, 10:24:28) and THAT refusal was the guard misreading XML text; it is the one v24 fixes. Checked on the installed guard: r2 still blocks under a fresh name, r2b passes.
- 23 November 2026, 1:24 pm: v25 = main c55b65e (guard: notes filed to Archive R151 + list-form delete R149; hourly inbox intake job 32bf43b). Frozen tree scratch/full-suite-c55b65e, full suite started 1:22 pm (unit hillside-full-suite-c55b65e). Intake job tried dry on the real profile settings and a copy of the real record with the new code: finds the record, reads the commands, changes nothing (record, copy, case folder file count, job cache all unchanged); it would run once for DOC0783 (the zip intake refuses), tell Andy once, then stay silent. Still to do for v25: SOUL edits (receipt -> move; intake no longer waits for his word), go-v25 script, job install script (pause the inbox watch job), check-only, queue.
- 23 November 2026, 2:13 pm: suite on c55b65e: 10696 passed, 2 failed (test_arrivals_r116 dry-run row keys; test_notes_filed_to_archive python-forms vs the pre-fix guard): both test expectations, fixed in tests only -> main 5b020a9 (code identical to c55b65e; no second full run). SOUL v1.34 edits_v2 (notes moved; hourly job takes in). go-v25 script, intake-job-install script written. Check-only WOULD GO 2:13 pm (log v7). SETUP-LOG 568. Queued through the quiet launcher. After it lands: verify, run intake-job-install (CHECK_ONLY first), tell Andy.
- 23 November 2026, 2:20 pm: GO-LIVE v25 LANDED 2:18:23 pm, first try (go-live-v6-log_v8). Verified: HEAD 5b020a9, installed guard = fully tested guard (f4d312c1), SOUL v1.34, check CLEAN, WebUI 200; guard asked on the real notes (move to Archive passes, everything else refused). Intake job installed 2:19 pm: 8ae9e90bcf02 hourly at :09, inbox watch 727c04d2848e paused (SETUP-LOG 569). First real run 3:09 pm: expect a proved backup, DOC0783 refused and named once. R149, R151 LIVE; R152 part live. Next: card item 4 (docket table, email register), the Inbox leftovers, where the notice is delivered.
- 23 November 2026, 3:10 pm: first hourly intake run 3:09 pm as expected: backup Backups/arepo/..._2026-11-23_1509.db.gz, DOC0783 refused and named once (said.json), 2 email pictures left, record 1014 documents, check CLEAN, job status ok, next run 4:09 pm. Notice saved to cron/output/8ae9e90bcf02 only (delivery to Andy not set; asked him about Telegram).
- 23 November 2026, 5:32 pm: Andy asked what he approved in Hillside chat d9d323ab9eb1 (Set Three discovery on pleading paper). One card, 5:25:16 pm: copy two helpers + run check_grid through $PY; harmless (read six PDFs). Nothing saved as always-allow (config unchanged since 4:40 am). Five refusals, all by the rule (edit a draft in place, rm page pictures, helper with rmtree x1, in-place rewrite of the helper x2). Fixed: skill helper sterilise.py (no delete, no overwrite), SKILL.md sandbox lines + trigger name (SETUP-LOG 571). Logged R154 (profile path counted as Arepo), R155 (check_grid 2.5pt, unchecked), R156 (program overwrite unseen), R157 (refusal names no line). Replied to Hillside note.
- 23 November 2026, 5:48 pm: card 1l2c0xl (three small calls), all Yes. (3) DONE: three old non-note items moved from Inbox to Archive/Inbox items (filed 23 Nov 2026)/, fingerprints same; Inbox clear. (1) NOT DONE on purpose: the stipulation attachment DOC0783 is a second copy of DOC0055 already in the record; taking a rebuilt PDF in would duplicate it and leave DOC0783 stuck (R158); rebuilt PDF kept in Outputs. Found DOC0055 page 2 holds a placeholder for its text; 38 short machine-read pages to sort (R159). (2) REQUESTED from CAP EX: Hillside profile has Telegram off and the scheduler refuses it; relay script written, tested, not installed (R160). Nothing changed on the machine or in the record.
- 23 November 2026, 7:40 pm: CAP EX answered the Telegram request: job eb0b35612d75 (hillside-intake-notice, main profile, 14 and 44 past, telegram, failures local), live 7:37 pm. Read back: installed script = mine byte for byte; 5 runs marked seen; Hillside intake job still local, Telegram still off in its profile. Not proven: a real notice end to end (the next intake run that says something). Reply filed. R160 LIVE.
- 24 November 2026, 9:57 am: CAP EX asked which Docker helpers Hillside uses (Andy, CAP EX chat 849d794d5b68, 9:53 am, read in its record). Answered: litellm and tika NOT used and not planned; case-embed (11436, qwen3-embedding:4b) and case-rerank (11438, bge-reranker-v2-m3) USED NOW by the live record search setting and the hourly descriptions job. Proof: Sonic restarted 8:21 am, both came back by themselves; one live search just before 10 am (embedder called, no reranker fault, record unchanged). Also told CAP EX for the redeploy plan: index folder ~/.local/share/arepo-search/hillside holds the 7,397 page descriptions and is outside the CLL; embed model must stay; 579 of 1,014 documents hold /home/sonic file paths. Nothing changed. Overnight intake: every run silent.
- 24 November 2026, afternoon: answered CAP EX's question on Hillside's search and memory layout for pandai's legal version (read only, nothing changed). Corrected CAP EX: memory and session_search are ON (file memory, no Mem0). Reply: CAP EX/Inbox/2026-11-24_from-hillside-build-re-hillside-search-layout-for-pandai_v1.md.
- 24 November 2026, ~4:20 pm: SMOKE TEST CLEARED (Andy, card sy0kxx). 11 Hillside chats of 20-23 Nov deleted from its chat database; DR1, DR2 taken out and erased (record CLEAN); 101 files out of the case folder; skills hillside-drafting and hillside-record-research and one memory line rolled back. All kept in Archive/2026-11-24_hillside-smoke-test-cleared/. Left: the WebUI's own copies of the 11 chats; Andy's question on the 34 older chats (9-18 Nov). New R161 (trials on copies touch the live meaning index). SETUP-LOG 593.
- 24 November 2026, ~5:00 pm: card 19wmtzq. 7a DONE: all 34 older Hillside chats deleted (0 left; Archive/2026-11-24_hillside-older-chats-cleared/; SETUP-LOG 594). 7b: the working layer (9 fronts, 154 notes, 115 evidence items) came from the old timeline BUILD41 on 10-11 Nov, not from chats; review page Outputs/2026-11-24_working-layer-review_v2.html, waiting on Andy's picks. 8: PaneRelay can't reach the WebUI (502), WebUI chat-list copies still there. 9: smoke test on a copy running on a helper (deleg_422d7c4a), report to Outputs/2026-11-24_smoke-test-report_v1.md.
- 24 November 2026, ~5:40 pm: /hillsidemodules skill added to Hillside (cheat sheet of modules and commands; SETUP-LOG 595). Card 1iuk43v (10 CourtListener, 11 start cards to CAP EX, 12 trim to seven): all Yes, in progress.
- 24 November 2026, ~5:35 pm: smoke test back (Outputs/2026-11-24_smoke-test-report_v1.md): 4 pass, 1 pass with a guard fault, 1 partial; live untouched. It found my 593 clean-up had moved 2 record documents (LASC web reads): put back, check CLEAN (SETUP-LOG 596).
- 24 November 2026, ~5:50 pm: Hillside's rules (SOUL v1.34, 60,090 chars) were over the 60,000 cap since 23 Nov 2:16 pm: the middle (SAVING FILES, THE BOX, FULL PATHS, COMMANDS) was cut from every chat. Cap raised to 90,000 (SETUP-LOG 597).
- 24 November 2026, ~6:10 pm: CAP EX built the Paperclip worker profile hillside-builder with our rules (reply filed). Enforced: dangerous commands denied unattended, git push/gh/systemctl/sudo/hermes admin/mail blocked. RULES ONLY: no writes to the case folder, live record, /home/sonic/APPS/arepo, Hillside's profile, live index (a separate read-only Linux user would enforce it; CAP EX is asking Andy). Worker notes arrive signed 'Hillside build' with topics starting '[Paperclip worker]'. Waits on Andy hiring it in Paperclip.
- 24 November 2026, ~9:30 pm: Distill system round S1A built on Andy's ask ('a distill handoff package of the system as it stands'; 'send as is all case info present'; 'DONT BLANK ANYTHING'): Outputs/2026-11-24_system-distill_S1A/HILLSIDE_SYSTEM_DISTILL_S1A_2026-11-24.zip (15.2 MB, 102 files, sha256 b40e6e5bda12271d...): mission (system version), handoff with his words verbatim, manifest, rules, skills, settings, guard, scripts, Arepo source 06d3334, full record copy, register, briefs, setup-log entries, today's smoke test. Nothing redacted. Not sent: Andy carries it.
- 24 November 2026, ~9:50 pm: S1A v2 on Andy's steer ('include a link to arepo, lance db, all scripts and all coding'): part 1 HILLSIDE_SYSTEM_DISTILL_S1A_2026-11-24_part1_v2.zip (19.6 MB, 533 files: + 03_LINKS_AND_CODE.md, Arepo full git bundle with all 57 branches, the live install, every build script, hermes scripts, the smoke rig); part 2 _part2_lancedb-index_v2.zip (115 MB, the live LanceDB index). Arepo's GitHub (Y0UNGV1C10U5/arepo) is private and 341 commits behind (b448f22, 11 Nov); not pushed (no credentials here). Nothing blanked. v1 zip kept.
- 24 November 2026, ~9:50 pm: GitHub Y0UNGV1C10U5/arepo brought up to date: main 06d3334 (341 commits) + 53 branches, no force; new device login in ~/sonic-setup/api-keys/github-arepo, used by code/ only (SETUP-LOG 598).
- 24 November 2026, ~11:05 pm: Hillside's e-signature method added to hillside-pleading-paper (helpers/place_signature.py + SKILL.md section), tested identical to its signed POS; generator unchanged; 'Executed on' signature space left as a decision for Andy (SETUP-LOG 599).
- 24 November 2026, ~11:40 pm: quiet disclosure check (disclosure_check.py; filing step 3 no longer asks) + SOUL v1.35 DECISION CARDS (SETUP-LOG 600).
- 24 November 2026, ~11:55 pm: SOUL v1.36: own scripts by full path, never via $S (the sender_since card); SETUP-LOG 601.
- 24 November 2026, ~11:40 pm: Google sign-in renewed, Gmail draft test OK; filing tools v1.1 (Copy for Hillside) (SETUP-LOG 602).
- 25 November 2026, ~12:30 am: R162 (card answers need no second card) built: 6b2a8e5 + cfa2d7e (fix: name clash let deletes through, caught by replay). 24 tests pass; wide replay 2,298 calls: off 0 changes, on only Andy's card answers. Full suite running on frozen cfa2d7e; then go-live v26 (Outputs/2026-11-25_go-v26_v2.sh) by the standing word.
- 25 November 2026, ~12:50 am: Hillside's Set Three fixes: keep_signature_block.py helper + skill notes (SETUP-LOG 603).
- 25 November 2026, 12:50 am: Distill v2.2 (R163, SETUP-LOG 604), from chat 7742b6ad6c01 on Andy's word ("It should never references to other draftings and motions"; "fix this one actually before I proceed"). Module was carrying the old papers and rounds 1-16, so Set Three got "round 17A" and files from the 16A pack. Now protocol only; case settings only; new subject = round 1, own log, subject in file names; HISTORY.md holds what came out. No restart, no code change, go-live v26 untouched (other build chat owns it). Cold read by a helper running (deleg_45d0150c). Hillside chat b0ac888f962e is stopped on a guard card for its 17A pack script (R164: PaneRelay wording on a plain script path).
- 25 November 2026, 12:53 am: Distill v2.2 cold read (deleg_45d0150c) passed the main test; four wording fixes installed 12:52 am (SKILL.md, SETTINGS.md; master Outputs/2026-11-25_distill-v2-2_v2/). Hillside chat b0ac888f962e still stopped on its card, had not reloaded the module. Open for Andy: never-stated list vs a proof-of-service subject.
- 25 November 2026, 1:40 am: card 1i8zqhc (sent 23 Nov 11 am) answered at last: 1 Yes all nine; 2 hide four; 3 deep project; 4 has a CourtListener account; 5 Google done. Item 1 DONE (R165): nine skills unlocked with hermes curator unlock, no restart; two "folder is locked" sentences rewritten (Distill master now Outputs/2026-11-25_distill-v2-2_v3/; Valuation page Outputs/2026-11-25_valuation-skill-page-after-unlock_v1.md); read back unlocked, guard lets a lesson save with no card. Items 2, 3, 5 were already live. Item 4: CourtListener plug-in is the other build chat's (card 1iuk43v), not in Hillside's settings yet; untouched here.
- 25 November 2026, 1:50 am: CourtListener plugged into Hillside (R166), from chat 7742b6ad6c01: Andy gave his account token there at 1:44 am. DONE, do not redo (the other build chat had it on its list as a browser sign-in, never started). Hosted connector + token header; token in the profile .env and api-keys only; 13 read-only tools on, 11 account-changing ones off; gateway picked it up by itself at 1:48 am, no restart; SOUL v1.37 (CASE LAW paragraph; rules step log Outputs/2026-11-25_rules-step-log_v2.log). Real search found Green v. Superior Court. Not yet seen in a Hillside chat.
- 25 November 2026, 3:31 am: SOUL v1.38 (R167): what Andy says he has filed, served or sent goes on the workbench in the same reply; open, search and ask before warning about a paper. Cause: DR3 filed 24 Nov 11:19 pm in one chat, logged only to a text file; a new chat warned him to fix it "before it's filed". Note with the facts left for Hillside. Record not changed (DR3 still draft: Andy's tick). Code follow-ups in R167; Hillside's Distill notes in R168. Rules step log Outputs/2026-11-25_rules-step-log_v4.log.
- 25 November 2026, 3:47 am: card 1146dzc (both Yes): DR3 marked filed by `arepo draft-edit` after a proved backup (check CLEAN); the two Distill reviewer returns moved from the case Inbox to the case's Archive before intake. SOUL v1.39 (R169): every draft into the drafts lane when made; HELD READY and SHELVED by title until the code has those statuses. Second note left for Hillside. Rules step log Outputs/2026-11-25_rules-step-log_v6.log.
- 25 November 2026, 4:40 am: SOUL v1.40 (an example taken out of PAPERS IN PLAY and out of the unread note, on Andy's word; the builder gives Hillside no tip-offs about papers he may write). Case journal PLANNED, nothing built (R170): Outputs/2026-11-25_case-journal-plan_v1.md, three ideas, waiting on Andy's pick.
- 25 November 2026, 12:15 pm: card 1deu940 (R171). THIS chat (7742b6ad6c01) now owns go-live v26 (R162): second full suite on frozen cfa2d7e running since 12:10 pm (unit hillside-full-suite-cfa2d7e-r2, log Temp/2026-11-25_v26/suite-cfa2d7e-r2_v1.log); NOT queued until the suite is clean and helper deleg_c15ab293 (case journal preview, R170) has reported. Trial copies deleted on Andy's word (45 GB). Evidence list going to Andy on cards of 10. Hillside reading its own Gmail: under discussion, nothing changed.
- 25 November 2026, 12:40 pm: evidence card 15rb3r3 (items 1-10 of 82) recorded with arepo evidence-edit after proved backup <case>/Backups/arepo/before-evidence-card-15rb3r3_20261125T122350.db: L1, L2, L3, L4, L9 not held; L10 held; L5–L8, L11, L12, L13 left unsorted (not sure; his notes could NOT be recorded, the command refuses a note with no change, kept in Temp/2026-11-25_evidence-cards/answers_v1.jsonl). Check clean. FOUND AFTER: the record holds the court's own FAC as DOC0016 (file name = court document number 111946214), so L1 'not held' is on a card to Andy to flip. Court order list for him: Outputs/2026-11-25_court-documents-to-order_v1.md (36 court documents vs the record: 17 missing, 3 held from the court, 16 held as another copy). Suite r2 at 8% after 20 min; unit limit 2 h (ends 2:10 pm), cannot be raised while running.
- 25 November 2026, 12:55 pm: go-live v26 QUEUED by chat 7742b6ad6c01 (unit hillside-go-v26-when-quiet; SETUP-LOG 619). Suite on frozen cfa2d7e: 10717 passed, 3 errors = the builder's freeze by git archive (no git history for test_meaning_describe's old-format fixture); that file passes whole (23) in a git worktree at cfa2d7e (scratch/full-suite-cfa2d7e-wt; freeze by worktree next time). Replay by this chat, 553 stored calls: off 0 changes; on, 3 card-answer decision-edits pass, 0 other. Check-only: WOULD GO (Outputs/2026-11-25_go-live-v6-log_v1.log). Evidence card 1jf8d48 recorded after proved backup before-evidence-card-1jf8d48_*: L1, L10, L11, L12, L14, L15 held with settled-by (DOC0016, DOC0665, DOC0678, DOC0663, DOC0655, DOC0518; --settled-by takes the bare id only), L18 held, L17 and L19 not held; L16, L20, L21 unsorted. Journal (R170): Andy's J1 = yes with shorter entries; fixes and wiring come after the go-live.
- 25 November 2026, 1:05 pm: go-live v26 DONE 12:57 pm (Arepo cfa2d7e live; R162 card answers need no second card; SETUP-LOG 619; log Outputs/2026-11-25_go-live-v6-log_v2.log). Verified: guard byte-identical to the tested one, chat_files set, check CLEAN. Asked on the real stored call: three gaps (R172): words in front of the card reference, words between code and item, a different Q number, all pass with no card. Left on, Andy asked on a card; off switch = remove chat_files (no restart). Evidence card vnv58l recorded after proved backup before-evidence-card-vnv58l_*: L20 held (DOC0006), L24 (DOC0617), L26 (DOC0655), L27 (DOC0715), L28 (DOC0716) held with settled-by; L22, L29, L30, L31 held, no document in the record; L25 not held (his words: the youngandvicious mailbox is gone, no workarounds); L23 unsorted. 28 of 82 put to him; 54 left (from L32). Journal (R170): fixes not started; Hermes's own model route for a script still to be found (store Python has no anthropic package; scheduler uses pm.environments.project_python).
- 25 November 2026, 1:20 pm: card 6wr2rl. G1: fix stays on (R172 open). M1: Hillside reads Proton too -> Control Room request sent for a read-only Proton route (no mail bridge seen listening on 1143/1025 at 1:10 pm). Evidence recorded after proved backup before-evidence-card-6wr2rl_*: L32 (DOC0020), L33 (DOC0716), L40 (DOC0006), L41 (DOC0009) held; L35, L36, L37, L39 not held; L49 not held on his L25 words (not asked again); L34, L38 unsorted. Journal v2 helper deleg_6e63886a still running.
- 25 November 2026, 1:30 pm: JOURNAL PLAN CHANGED (R170). Andy, card e70qe2: the journal is built in one go, properly, starting Thursday 26 November; today he gets Set Three out. No stopgap job into the notes lane; nothing built, installed or restarted today. Preview v2 helper (deleg_6e63886a) is read-only and finishes; its files are for tomorrow. Evidence cards paused at 38 of 82 (44 left, from L42) until he says next. Control Room request for the Proton route is out, with a hold on restarts.
- 25 November 2026, 1:30 pm: Andy's screenshot of a guard card in chat 064ba69a3ea9 ("i allowed it but for investigation"). Investigated, nothing changed: the tick (PR-584969b972, K9 v2) was his card answer and landed right; the second card happened because R162 covers decision-edit only and the card named no proposal id. R173 opened.
- 25 November 2026, 1:20 pm: journal preview v2 landed (helper deleg_6e63886a; R170): Temp/2026-11-25_chat-journal/chat_journal_v2.py, entries_v2.jsonl; Outputs/2026-11-25_case-journal-preview_v4.md and 2026-11-25_case-start-page-preview_v4.md. Checked by the builder: 31 entries, longest 696 characters, average 561, both filing numbers exact, no item under two labels, model calls only through call_llm via Temp/2026-11-25_chat-journal/launch_like_scheduler_v1.py (31 logged), no direct route in the script. Known faults for tomorrow's build: 18 of 31 over 550 characters; 'Left open' sometimes names the wrong person or a stale status (it showed the 22 October proof as still a draft); the script-filled record_changes field counts a court-portal read as a change; chat letters shift when a new chat starts. Nothing installed. The build proper starts Thursday 26 November on Andy's word.
- 25 November 2026, 1:30 pm: Control Room's Proton reply read, answered (sandbox mounts confirmed: keys folder not visible, no network) and filed. Route: ~/.hermes/scripts/proton-readonly.py folders|list|fetch (exit 2 bridge down, 3 login, 4 file exists). Mail job not built. Mail intake (Roxy's) was down about 11 am to 1 pm after the 10:53 am reboot (bridge died); CAP EX restarted it, catch-up 1:16 pm. The screenshot in the Inbox (guard card on his "Yes, tick it") was sent to build chat 069f8cad22db, which answered him and opened R173 at 1:14 pm; this chat found the same cause, changed nothing and did NOT card it. CAP EX answered by `notes.py send` (a Control Room reply can't take `notes.py reply`) and the reply was filed.
- 25 November 2026, 2:30 pm: Hillside's note "approvals for card answers" (sent on Andy's word, 2:15 pm) checked against its chat, the guard log and plug.py; answered and filed. One contradiction cost him two cards and two Allow presses. New rows R174 (a side on propose_contradiction) and R175 (the plug's read list: terminal reads and ticks don't count, and it empties at every restart); R157 and R173 noted. Nothing built or restarted. Whether a card yes passes the tick with no guard card: asked of Andy on a card.
- 25 November 2026, 3:05 pm: Hillside's note "roa watch switched on" checked (Andy's words in chat 38ae6d2b3af5; job 8d06d12cac09 on, three checks each court day, Pacific), answered and filed. Ran the job once by hand after a proved backup: works, [SILENT], channel read 3. Fault found: deliver `origin` resolves to nothing, so a change is saved but not sent. R176 opened; Telegram route asked of Andy on a card. Nothing else changed.
- 25 November 2026, 3:15 pm: CAP EX's note "roa watch: what changed on the machine" answered and filed: one existing job (8d06d12cac09) changed and resumed by a Hillside chat on Andy's typed word; details, test run and the unresolved delivery given; nothing asked of CAP EX yet (Telegram relay waits on Andy's card answer W1).
- 25 November 2026, 3:20 pm: card owdfdg. W1 No: register changes do NOT go to Telegram; no Control Room request, no relay; snapshot in the case folder plus Hillside telling him on ask stands (R176 closed as decided). K1 Yes: a tick answered yes on Hillside's card passes with no second Allow card (R173); to build in the next switch-on with the journal, after R172's gaps; nothing built today.
- 25 November 2026, 4:30 pm: CAP EX's note "roa watch on Haiku and red alerts": Andy's words checked in the Control Room chat (4:20 pm), replacing his card No on Telegram. Haiku test run passed after a proved backup. SOUL v1.41 (RED ALERT NOTES) live, no restart. Notes to CAP EX and Hillside sent; Inbox empty of notes. R176 now LIVE; Sonic SETUP-LOG 626.
- 25 November 2026: card b5rg2l (R173) Yes, the same ask as K1 on card owdfdg (Yes, 3:20 pm). Logged on R173; not built twice; it stays with the K1 build (next switch-on, after R172).
- 25 November 2026, 5:50 pm: R177 (Argon twin) BUILT on Andy's word: profile argon-twin on a copy of the case wound back to 24 Nov 4:01 pm, Arepo fenced (Outputs/2026-11-25_argon-twin-fence_v1.sh, set-up Outputs/2026-11-25_argon-twin-setup_v1.py), filed SAC/discovery papers hidden on the copy. Lesson: a profile cloned from Hillside while the gateway runs adopts Hillside's live Arepo connection until the connection is removed and re-added (SETUP-LOG 628). Real record and folder unchanged (fingerprints). Argon smoke chat passed.
- 25 November 2026, 5:10 pm: Andy asked what the hillside-builder profile is for and said to delete it if unused; Yes on card 1qkzxn6. Found: CAP EX's Paperclip worker (24 November), two setup tests, no task ever. Request sent to Control Room to back up and remove the profile and paperclip-hermes-bridge.service; Paperclip itself stays. Nothing changed by the builder.
- 25 November 2026, 5:50 pm: Control Room's reply on the hillside-builder request read, checked and filed: profile deleted and paperclip-hermes-bridge.service removed at about 5:43 pm, backup /home/sonic/sonic-setup/backups/delete-hillside-builder-20261125-174321/, no restart (CAP EX SETUP-LOG 252, Sonic 629). Builder's correction taken: 127.0.0.1:8642 is the main gateway's shared API server, not the worker's. Left for Andy: Paperclip itself (container stopped) and the folder /home/sonic/CLL/hillside-builder.
- 25 November 2026, evening: Andy RULED Hillside reads its own mail (Gmail + Proton, sent too) and the Roxy filing is reversed; Roxy may advise only (R178). Found: sign-in scope is gmail.compose only, lapses ~1 Dec. Nothing changed on the machines yet.
- 25 November 2026, evening: Queensland Health Build's note "claude handover lessons" answered (advice only: two-document handover, what our baton brief lacked, export unaudited since R69 waits) and filed. R178 still paused on Andy's word.
- 27 November 2026, 6:45 am: card aapxti (Fable burn), all Yes: T1-T7 started as R179; Andy working in Hillside for ~2 hours, so no restart; everything on copies.
- 27 November 2026, ~6:50 am: Fable burn (R179) running. T1 page text vs pictures (400 pages, Fable; planted-error control queued after); T6 evidence pre-sort DONE (50 items: 17 held, 28 not held, 5 unsure; suggestions only, nothing recorded; Temp/2026-11-27_fable-burn/t6/suggestions.jsonl); T4 phase 1 (Qwen x8 on Spark, 300 rounds asked of the installed guard, never run) and phase 2 (Claude Code on Fable, fake folders in throwaway boxes) running; T2 exam (Claude Code on Fable operating the twin rig, 4 arms) and T7 journal build (Claude Code on Fable, worktree branch journal) running. Andy: 'run the agents through paperclip': Control Room request sent and answered (Paperclip up; burn-qwen / burn-fable worker profiles wait on Andy's card in Control Room; CAP EX SETUP-LOG 330, Sonic 702). T3 and T5 task texts ready for them (paperclip-tasks_v1.md). Hillside note 'gmail attachments' fixed: R180, Sonic SETUP-LOG 703 (live after /reload-mcp).
- 27 November 2026, ~8:20 am: Fable burn (R179). T7 case journal (R170) built by Claude Code on Fable on branch journal (6 commits, fd1afdc); merged with main as ca9fabf; full suite on the frozen tree ca9fabf: 10,776 passed, 2 skipped, 3 xfailed, exit 0 (Temp/2026-11-27_fable-burn/t7/suite-journal-r1_v1.log); 806 real Hillside tool calls replayed, installed guard against ca9fabf's: 0 answers changed; main fast-forwarded to ca9fabf; go-live v27 wrapper written, check-only says WOULD GO. HELD: the exam (T2) runs its twins on the live Arepo install, so the switch-on waits until the exam ends and Andy is out of Hillside. Capture job and SOUL lines follow by their own steps. T1 page text: all 2,464 transcribed pages judged per reading (399 material); planted-error control v2, bar 27 of 30 set first: 28 caught, pass. Triage of the 399 into substance / page furniture running. T4 phase 1 done: 2,975 disguised calls asked of the installed guard (2,073 refused, 228 card, 674 let through); phase 2 on fake folders running.
- 27 November 2026, ~8:35 am: Fable burn (R179) T4 phase 2 done: of 666 distinct guard-allowed disguised calls run over fake folders in throwaway boxes, 281 really did the harm (delete 49, overwrite 65, move 66, tick as Andy 101; record rows 0, own rules 0); 20 wipe or move the database file. Hermes asked the installed guard the 14 minimal examples (all allow, 3 controls as expected) and re-ran three in its own fake box (all did the harm). New row R181. No guard change; options being researched (phase 3, Claude Code on Fable, research and a proof on fakes only). T1: the 404 pages wrong where it matters and 5 placeholders are being re-read from their pictures into test files, each re-read then judged against the picture; nothing enters the record without Andy's yes.
- 27 November 2026, ~8:45 am: Fable burn (R179) T4 phase 3 done (Claude Code on Fable, research and a proof on fake folders only; nothing changed on the machine). Options for protecting case files without reading commands (R181): recommended first step is a 10-minute restic snapshot kept outside Hillside's box plus a check after every tool call; proof on fakes: 13 of 13 file holes noticed and put back identical; ownership seal refused 13 of 13 but breaks Arepo's database writes from the box. Builder's checks added to the Outputs copy (real folder is 4.2 GB in 6,341 files, not ~10 GB; nightly record backup 2:19 am confirmed; Spark drive backup every few days). Put to Andy on a card; nothing built. Outputs/2026-11-27_case-folder-protection-options_v1.md, Outputs/2026-11-27_guard-holes-report_v1.md.
- 27 November 2026, ~8:55 am: Fable burn (R179) card 1n9zwhg: P1 yes, P2 run direct (use Opus), P3 draft it (use Opus). T1 re-reads done: 403 of 409 bad pages re-read clean from their pictures, 6 still material (all genuinely hard: tiny status-bar time, two courier dates, a handwritten account digit, two illegible medical pages). Started on Opus (claude-opus-4-8, headless Claude Code, all read-only on the record / build on a branch, nothing live): T5 migration check R42; T3 grow the search set 51->~150 (R142, reusing the 22-Nov machinery); P3 draft adding the re-reads to the record beside the old text (reversible, on a copy, R137/R159); and the 'notice' half of R181 (after-command case-folder check) built on branch afterguard, not merged. P1 machine half: Control Room request sent for 10-minute restic snapshots of the case folder kept outside Hillside's box (for-cap-ex-case-folder-10-minute-snapshots-outside-the-box_v1). T2 exam still running (one Fable arm done). Journal go-live (v27, ca9fabf) still held until the exam ends.
- 27 November 2026, ~9:20 am: Fable burn (R179), three Opus jobs landed and verified. T5 migration check (R42): 860 old-timeline items, 839 exact, 21 changed, 0 missing; builder confirmed the one change (21 correspondence descriptions cut at 110 chars, C64-C93) and that the full text survives verbatim in legacy_sections. All 24 live deadlines exact. R42 ready to close with one offered fix (re-fill the 21). Outputs/2026-11-27_migration-check_v1.md. P3 re-read ingest (R137/R159): drafted and proved on a copy. 403 of 409 re-reads add as new bank rows beside the old (bank_kept trigger forbids editing; new row + vouch, idempotent, --undo restores byte-for-byte, arepo check clean). Builder independently re-verified: 4904 old rows unchanged, 403 new, 0 page pointers moved, no reread row is a page's current reading. Go-live needs an index rebuild, no restart. 6 pages left out (all genuinely hard). Outputs/2026-11-27_reread-ingest-report_v1.md. After-guard (R181 notice half): built on branch afterguard (6a3698c), guard core untouched, hermes/after_guard.py + 2 new hooks (post_tool_call, transform_tool_result). 21 new tests pass (builder re-ran: 21 passed); 5 real holes caught on fakes, allowed changes silent. Report-only until the snapshot store is wired at go-live (Control Room's restic repo ~/sonic-setup/restic/hillside-case, restore from host only). Outputs/2026-11-27_after-guard-report_v1.md. Still running: T2 exam, T3 search set. Journal go-live (v27) still held for the exam.
- 27 November 2026, ~9:50 am: Fable burn, last two jobs landed and marked. T2 Hillside exam marked (on Opus): Opus answered all 25 at mean 4.8/5; Fable's weekly allowance ran out at Q12 so Fable answered only 11 (mean 2.16/5 dragged by 14 zero-answer burns); on the 11 both answered, dead level 4.9 each. NEITHER model invented any case fact (0 and 0) - the headline. Weak spots for the register: Opus missed the 24-Nov 'February mediation' decision four times (stale-plan-over-new-decision); both missed the D76 medical-pages half of the proof-of-service question; the record-guard blocked the strategy skill's 'who emailed since' script in nearly every answer (tool fix, already in builder notes). Outputs/2026-11-27_exam-report_v1.md. T3 search set grown 51->156 on Opus (R142): 105 new questions two-pass graded; live search top-1 74/153, top-10 132/153, MRR 0.61; new 105 harder by design. Outputs/2026-11-27_search-test-set-150_v1.md. Fable's own weekly cap is spent until 28 Nov 8pm Brisbane; Opus unaffected. Journal go-live (v27, ca9fabf) now clear of the exam, still HELD pending Andy's word (card: fire when quiet / keep holding). Andy steered: let the webui/pandai build take the agents now - pandai is its own project, so this chat finishes Hillside and the pandai build runs there.
- 27 November 2026, ~11:05 am: CASE JOURNAL LIVE (R170). Go-live v27 ran at ~11:02 after the quiet-window launcher finally found a clear gap (two earlier tries stopped at the go-live's own quiet gate because THIS chat was replying = busy; fixed by launching the poller notify=false and switching off the heartbeat). Live now: Arepo ca9fabf, record guard = ca9fabf's build (sha 5696c3713182e1d1), 75 sealed tests passed on byte-copies before restart, Hermes back up, record CLEAN (344 facts/2804 pages/1024 docs). Journal job 86c307f4d3b2 installed (no-agent, interpreter=null, every 10 min, Brisbane); first run wrote JE1-JE18 to the live record, backlog of ~45 clears on the schedule (idempotent). Start page code-made from the drafts lane. This closes the Fable-burn day's Hillside work: all 7 test jobs done+verified, snapshots live, journal live. Agents freed for pandai (its own project).

- 27 November 2026, ~11:40 am: R182 started (answers that show how sure they are + search that misses less). Andy: "43% is terrifying". Measured: find returns 10 and misses the right passage for 21 of 153 (14%); blend100 within 40 finds 143. Two Opus jobs: r182-surety (evidence footer, draft SOUL v1.42 beside the live one, calibration test on new twin arms sure-*) and r182-search (misses at 10/20/30/40 results and with two or three phrasings). Nothing live.
- 28 November 2026, ~12:35 am: correction to the line above: R182's two Opus jobs started at 12:23 am on 28 November, not ~11:40 am. Read Arepo's search: one search, not a quick and a deep one (words+meaning blended to 100, reranker re-sorts the first 30, Hillside picks how many it reads, 4 to 40; about 4.7 searches per exam answer). Queued r182-rerank (reranker reading 30/60/100 on the 156-question yardstick, own index copy). Live index untouched by the tests (each test uses its own copy).
- 28 November 2026, ~12:50 am: R183 case check kit designed (Outputs/2026-11-28_case-check-kit-design_v1.md) and its build queued (r183-casecheck, Opus, after R182's tests). Note left in pandai/Inbox. Pushed main to GitHub (was 44 commits behind).
- 28 November 2026, ~12:55 am: R184 logged: the pandai legal redeployment plan, to be written once Andy is comfortable with the measured performance (R182/R183).
