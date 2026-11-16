# Arepo

A case record you can trust. Every fact points at the page that proves it. Nothing enters without a person's tick. A checker with no AI in it can prove the record is whole. Any AI can plug in and work the case, but none of them can make or change a fact.

A Provenance Labs project. The plan is in [SPEC.md](SPEC.md), the plain-English rule and glossary in [PLAIN_ENGLISH.md](PLAIN_ENGLISH.md), and what each build sitting did in [SITTINGS.md](SITTINGS.md).

## What works today

- Import an old timeline-and-appendix record into one case database, word for word.
- Load machine-read OCR text banks and join them to the pages that point at them, so every page's words are searchable.
- Take in a backup or a delivery of files: match every file against the case folder and the record, copy in only what's missing, and write a plain-English manifest. Nothing in the delivery or the case folder is changed.
- Keep a list of open items: things that need a person.
- Check the record (no AI involved): a plain-English report and a one-line summary, green or red.
- Search it, and open any fact, banked entry, page, letter, contradiction or deadline.
- The workbench: working notes beside the record (theories, ideas, leads, memories, observations, decisions, next steps, standing items, summaries). Every version is kept, every note carries its next move, and a duplicate is folded in and marked merged, never deleted. A note is never a fact.
- The lanes beside it: fronts (the strategy: aim, where it stands, what would win or lose it, and everything hanging off it), evidence wanted (what's still to come in: held, not held or asked for, and what settles it), and drafts and filings (every version of every paper as a fingerprinted file, with its status and front). Every version kept; never facts.
- The review: front by front, what's new in the record against open work, what's stalled, what has no next move, what's not on a front, likely duplicates, and the top theories to work. No AI involved; memories are never pushed.
- Moving the old timeline in: next actions, standing items and the theory bank onto the workbench, strategy by front into the fronts, the held vs not-held ledger into evidence wanted, all word for word.
- Intake: a new document taken in page by page. Each page gets its stamp and is looked at as a picture before its words are read; the database refuses machine text before the look. A mark that decides something is read from a close-up first. The words are banked as machine-read text, and once every page is done the document joins the record with a list of the open work it may bear on, ready for facts to be proposed for your tick.
- Settled statements: a person's own account, settled by them from a memory or observation note, in their words as of that day. Part of the record; a fact tagged testimony can stand on one.
- New clocks, letters and contradictions proposed and ticked in like facts, each resting on what's in the record and kept as written once ticked in. Every clock's day is worked out from its words when they name one plainly, and shown in both of the case's time zones.
- Keeping up: "record behind:" (what's waiting in the tray and for a tick, on every plug result), the progress update since last time (with a bookmark the log keeps), and the open register with its one-line footer.
- Arrivals that aren't PDFs: an email and its attachments, a web page, a text or data file, or a recording's transcript, made into PDFs offline and put in the tray, with the originals kept.
- The third source for a contested mark: another instance found elsewhere in the record and the two measured (ink boxes, shapes, ink counts, best overlap), for a person to decide.
- The plug: a server any AI agent can connect to (Hermes, Claude Desktop, Claude Code). It can look, propose facts, keep the workbench and its lanes, and take in new documents page by page, eyes first. It can't make or change a fact.
- Tick proposals in or out, and settle statements, from the command line.

## Setting it up

Needs Python 3.11 or newer. From this folder:

```
pip install -e .
```

To run the tests as well: `pip install -e ".[dev]"`, then `pytest`.

Intake and confirming files by content also need Poppler (`pdfinfo`, `pdftotext`, `pdftoppm`) and Tesseract installed on the computer; they run beside Arepo as separate programs. On Ubuntu: `sudo apt install poppler-utils tesseract-ocr`. Making arrivals that aren't PDFs into PDFs needs one of LibreOffice (`sudo apt install libreoffice-writer`), Chrome or Chromium, or wkhtmltopdf.

## Commands

```
arepo import-legacy --src FOLDER --db CASE.db --tag TAG --case ID --title "TITLE" --prefix STAMP
                    [--zones "America/Los_Angeles,Australia/Brisbane"] [--corr-section 6.104]
arepo import-ocr --db CASE.db --bank OCR_TEXT_BANK.md
arepo receive --db CASE.db --from DELIVERY --case-folder CASE_FOLDER --batch "NAME" --keep-in "Inbox/NAME" [--leave 'OTHER_*'] [--dry-run]
arepo items --db CASE.db                      # open items; also item-add and item-close
arepo check --db CASE.db [--no-files]        # the record check, no AI; also re-fingerprints every held file
arepo backup --db CASE.db --to COPY.db       # a whole, safe copy, even while it's in use
arepo migrate --db CASE.db                   # bring a database from the previous version up to date, in place
arepo confirm --db CASE.db [--list] [DOC0024 ...] --who "Andy"   # sign off documents found by name only
arepo confirm --db CASE.db --by-content [--dry-run] --who "Andy" # confirm the ones whose words match the record's own text
arepo finish-intake --db CASE.db --batch "NAME"                  # finish moving a delivery's files into place after an interruption
arepo search --db CASE.db "words to find"     # results are pointers, not reads
arepo open --db CASE.db F0001                 # a fact; also S6.13 or P6.13.2 (banked text), C12, D4, K1, DOC0001, N12, ST3, or a page stamp
arepo notes --db CASE.db [--kind theory] [--status all|live|parked ...] [--front FR2]   # the workbench (everything by default, each with its label)
arepo note-add --db CASE.db --kind lead --title "..." --body "..." --who "Andy" [--next-move "..."] [--jogged-by HILL000123] [--link FR2 --link C12]
arepo note-edit --db CASE.db N12 --why "more came back" [--body "..."] [--next-move "..."] [--status "dead end"] --who "Andy"   # the plug can't take a note out of play: this can, after the person's yes
arepo note-merge --db CASE.db N40 N12 --why "same lead twice" --who "Andy"   # fold a duplicate in; it's marked merged, never deleted
arepo open --db CASE.db N12 --history         # a note (or front, evidence item, draft) with every earlier version
arepo move-in --db CASE.db --who "Andy" [--dry-run]   # move the old next actions, standing items, theories, strategy and held vs not held in
arepo review --db CASE.db [--stalled-days 21] [--memories] [--json]   # the workbench review
arepo fronts --db CASE.db                     # the strategy lane
arepo front-add --db CASE.db --title "Deposit" --position "..." [--aim ...] [--win-if ...] [--lose-if ...] [--top] --who "Andy"
arepo front-edit --db CASE.db FR2 --why "..." [--position ...] [--aim ...] [--state paused] --who "Andy"
arepo hang --db CASE.db FR2 N12 L22 DR3 HILL000123 --who "Andy"   # hang things on a front (pages and facts: what it rests on)
arepo take-off --db CASE.db FR2 N12 DR3 --why "belongs on FR4" --who "Andy"   # only on the person's yes: each is kept, and its take-off recorded
arepo evidence --db CASE.db [--state all|live|held ...]          # evidence wanted (everything by default, each with its label)
arepo evidence-add --db CASE.db --title "..." [--state "asked for"] [--coming-from "..."] [--link FR2] --who "Andy"
arepo evidence-edit --db CASE.db L22 --why "arrived" --state held --settled-by HILL000123 --who "Andy"
arepo ruling-edit --db CASE.db RU2 --why "..." [--status superseded --superseded-by RU5] [--words ...] --who "Andy"
arepo decision-edit --db CASE.db Q3 --why "..." [--answer "..."] [--status dropped] --who "Andy"
arepo labels-from-legacy --db CASE.db --who "Andy" [--dry-run]   # a record moved in before labels: each item gets its old words
arepo drafts --db CASE.db [--status filed] [--front FR2]          # drafts and filings
arepo draft-add --db CASE.db --title "..." --kind motion [--front FR1] [--file PATH --label v1] --who "Andy"
arepo draft-file --db CASE.db DR3 --file PATH --label v2 [--status sent] --why "sent 10/22" --who "Andy"
arepo draft-edit --db CASE.db DR3 --status filed --why "filed 2026-10-22" --who "Andy"
arepo drafts-plan --from FOLDER --out plan.csv                     # a plan for seeding drafts from old papers; records nothing
arepo tray --db CASE.db                                            # new documents waiting for intake, and intakes in progress
arepo intake-add --db CASE.db --file PATH [--source "..."] --who "Andy"   # put a new file in the tray
arepo intake-start --db CASE.db DOC0412 --who "Hermes"             # what the file really is; a stamp for each page
arepo intake-status --db CASE.db DOC0412                           # where it stands, page by page, with its check lines
arepo mark-read --db CASE.db HILL001010 --reading "..." --independent --who "Andy"   # your own reading of a load-bearing mark
arepo intake-done --db CASE.db DOC0412 --who "Hermes"              # finish: it joins the record, with what it may bear on
arepo drafts-seed --db CASE.db --plan plan.csv --who "Andy" [--dry-run]   # record the plan once a person has filled it in
arepo settle --db CASE.db N12 --who "Andy" [--text "..."] [--replaces ST2]   # settle your own account into the record
arepo setting --db CASE.db --name notes_filing --value "file and tell" --who "Andy"   # or "ask first"
arepo proposals --db CASE.db [--kind clock]   # what's waiting for a tick: facts, clocks, letters, contradictions
arepo accept --db CASE.db PR-xxxxxxxxxx --who "Andy"
arepo reject --db CASE.db PR-xxxxxxxxxx --who "Andy" --note "why"
arepo clocks --db CASE.db [--within 21]       # the clocks as written, or those due in the next N days, in both time zones
arepo progress --db CASE.db --who "Andy" [--no-mark]   # what's moved since the last update; moves the bookmark
arepo register --db CASE.db                   # the open register and its footer
arepo arrive --db CASE.db --file PATH --who "Andy" [--source "..."] [--transcript T --transcribed-by "..."]   # anything into the tray as a PDF
arepo mark-candidates --db CASE.db HILL001010  # the third source: other pages with the same kind of mark
arepo mark-compare --db CASE.db HILL001010 --with HILL000456 [--box 0.1,0.5,0.5,0.7] --who "Hermes"   # measure the two marks
arepo plug --db CASE.db                       # start the plug for an AI agent
```

## Plugging an AI in

Hermes, one profile per case (this is how Hillside is set up):

```
hermes profile create hillside-arepo --clone-from hillside
hermes -p hillside-arepo mcp add arepo --command /path/to/.venv/bin/arepo --args plug --db "/full/path/to/case.db"
hillside-arepo chat
```

Or by hand: add this to the profile's `config.yaml`, then type `/reload-mcp` in a Hermes chat.

```yaml
mcp_servers:
  arepo:
    command: "python3"
    args: ["-m", "arepo", "plug", "--db", "/full/path/to/case.db"]
```

Claude Desktop: add this to `claude_desktop_config.json`, then restart the app.

```json
{
  "mcpServers": {
    "arepo": {
      "command": "python3",
      "args": ["-m", "arepo", "plug", "--db", "/full/path/to/case.db"]
    }
  }
}
```

For an agent on another machine: `arepo plug --db CASE.db --transport streamable-http --port 8765`.

Answers go out as compact JSON. The ones that gather many things at once (`session_start`, `fronts_now`, `open_many`) stay
under 90,000 characters: they leave out whole parts, never cutting one, and say what they left out and which tool reads it.
Hermes shows an MCP answer whole only up to `tool_budget.mcp_result_size_chars` (its own default is 50,000), so the case's
profile sets it to 100,000: `hermes -p <profile> config set tool_budget.mcp_result_size_chars 100000`.

## The one rule about data

The code lives here. The case never does. Case databases, documents and anything copied from them stay outside this repo. The ignore file blocks them, and a test fails if one gets in.

Third-party parts and their licences are listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
