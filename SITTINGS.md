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
