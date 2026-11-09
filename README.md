# Arepo

A case record you can trust. Every fact points at the page that proves it. Nothing enters without a person's tick. A checker with no AI in it can prove the record is whole. Any AI can plug in and work the case, but none of them can change the record.

A Provenance Labs project. The plan is in [SPEC.md](SPEC.md), the plain-English rule and glossary in [PLAIN_ENGLISH.md](PLAIN_ENGLISH.md), and what each build sitting did in [SITTINGS.md](SITTINGS.md).

## What works today

- Import an old timeline-and-appendix record into one case database, word for word.
- Load machine-read OCR text banks and join them to the pages that point at them, so every page's words are searchable.
- Take in a backup or a delivery of files: match every file against the case folder and the record, copy in only what's missing, and write a plain-English manifest. Nothing in the delivery or the case folder is changed.
- Keep a list of open items: things that need a person.
- Check the record (no AI involved): a plain-English report and a one-line summary, green or red.
- Search it, and open any fact, banked entry, page, letter, contradiction or deadline.
- The workbench: working notes beside the record (strategy, theories, ideas, leads, memories, observations, decisions, next steps, standing items, summaries). Every version is kept. A note is never a fact. The old timeline's next actions, standing items, strategy and theory bank move in word for word.
- Settled statements: a person's own account, settled by them from a memory or observation note, in their words as of that day. Part of the record; a fact tagged testimony can stand on one.
- The plug: a server any AI agent can connect to (Hermes, Claude Desktop, Claude Code). It can look, propose facts and keep the workbench. It can't change the record.
- Tick proposals in or out, and settle statements, from the command line.

## Setting it up

Needs Python 3.11 or newer. From this folder:

```
pip install -e .
```

To run the tests as well: `pip install -e ".[dev]"`, then `pytest`.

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
arepo finish-intake --db CASE.db --batch "NAME"                  # finish an intake that was interrupted
arepo search --db CASE.db "words to find"     # results are pointers, not reads
arepo open --db CASE.db F0001                 # a fact; also S6.13 or P6.13.2 (banked text), C12, D4, K1, DOC0001, N12, ST3, or a page stamp
arepo notes --db CASE.db [--kind theory] [--status open]          # the workbench, most recently changed first
arepo note-add --db CASE.db --kind lead --title "..." --body "..." --who "Andy" [--jogged-by HILL000123] [--link C12]
arepo note-edit --db CASE.db N12 --why "more came back" [--body "..."] [--status "dead end"] --who "Andy"
arepo open --db CASE.db N12 --history         # a note with the words of every earlier version
arepo notes-from-legacy --db CASE.db --who "Andy" [--dry-run]    # move the old next actions, standing items, strategy and theories in
arepo settle --db CASE.db N12 --who "Andy" [--text "..."] [--replaces ST2]   # settle your own account into the record
arepo setting --db CASE.db --name notes_filing --value "file and tell" --who "Andy"   # or "ask first"
arepo proposals --db CASE.db                  # what's waiting for a tick
arepo accept --db CASE.db PR-xxxxxxxxxx --who "Andy"
arepo reject --db CASE.db PR-xxxxxxxxxx --who "Andy" --note "why"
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

## The one rule about data

The code lives here. The case never does. Case databases, documents and anything copied from them stay outside this repo. The ignore file blocks them, and a test fails if one gets in.

Third-party parts and their licences are listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
