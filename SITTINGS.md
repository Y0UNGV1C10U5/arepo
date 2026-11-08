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
