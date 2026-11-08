# Arepo

A case record you can trust. Every fact points at the page that proves it. Nothing enters without a person's tick. A checker with no AI in it can prove the record is whole. Any AI can plug in and work the case, but none of them can change the record.

A Provenance Labs project. The plan is in [SPEC.md](SPEC.md), the plain-English rule and glossary in [PLAIN_ENGLISH.md](PLAIN_ENGLISH.md), and what each build sitting did in [SITTINGS.md](SITTINGS.md).

## What works today

- Import an old timeline-and-appendix record into one case database, word for word.
- Check the record (no AI involved): a plain-English report and a one-line summary, green or red.
- Search it, and open any fact, banked entry, page, letter, contradiction or deadline.
- The plug: a server any AI agent can connect to (Hermes, Claude Desktop, Claude Code). It can look and propose. It can't change the record.
- Tick proposals in or out from the command line.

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
arepo check --db CASE.db                      # the record check, no AI
arepo search --db CASE.db "words to find"     # results are pointers, not reads
arepo open --db CASE.db F0001                 # a fact; also S6.13 or P6.13.2 (banked text), C12, D4, K1, DOC0001, or a page stamp
arepo proposals --db CASE.db                  # what's waiting for a tick
arepo accept --db CASE.db PR-xxxxxxxxxx --who "Andy"
arepo reject --db CASE.db PR-xxxxxxxxxx --who "Andy" --note "why"
arepo plug --db CASE.db                       # start the plug for an AI agent
```

## Plugging an AI in

Hermes: add this to `~/.hermes/config.yaml`, then type `/reload-mcp` in a Hermes chat.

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
