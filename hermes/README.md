# The Hermes kit

What a Hermes profile needs to work a case through Arepo, kept here so it's versioned and reviewed
with the code. Nothing about any case is written in these files; each profile's case settings live
only on the machine that runs it.

## The record guard (`record_guard.py`)

Hermes runs it before the AI's tool calls (a `pre_tool_call` hook in the profile's `config.yaml`).
It reads each call and answers: go ahead, ask the person first, or refuse.

- **Ticks are the person's.** An Arepo command that ticks, settles, signs off or otherwise changes
  the record (accept, reject, settle, confirm, setting, item-close, import-legacy, import-ocr,
  migrate, receive, finish-intake, notes-from-legacy, move-in, drafts-seed, mark-read), Arepo's own
  code run directly, or a case database opened outside Arepo: Hermes asks the person first, one
  exact command at a time, so "always" can never cover the next tick. Wherever Hermes would answer
  its own approval (approvals switched off, `--yolo`, a chat's `/yolo`, or a one-shot `-z` run,
  which approves everything by design) these are refused instead, and the AI can't start such a
  run itself. A scheduled job has nobody to ask, so Hermes refuses them there too. A tick goes only
  into the record the profile's plug reads (`config.yaml`, `mcp_servers` → `arepo` → `--db`): a
  command that names another database, or points `AREPO_DB` anywhere, is refused, and so is every
  tick while the box's `AREPO_DB` and the plug's `--db` disagree. A rebuilt record can sit beside
  the one it replaced, and an old one tells the AI to run `arepo migrate`; neither gets a tick.
- **Each of the four tables has its own lane** (when the settings have a `lanes` block). Docket, discovery, authorities and
  costs (record format 12) are workbench tables, but their write tools and verbs are allowed only in the lane that owns the
  table: docket, Record and court; discovery, Discovery; authorities, Strategy and Drafting and filing; costs, Settlement.
  Anywhere else the guard refuses (it doesn't ask, so it holds with approvals off) and says whose table it is. Record and court is
  refused the other three. Reading any of them is free in every lane. A chat in the case folder itself keeps what it has today,
  and a chat whose folder the guard can't tell changes no table. Every `*-edit` verb and `authority-unuse` still asks on a card
  in the owning lane, and so does a check of an authority recorded under the person's own name (`authority-check --who Andy`).
  Discovery has no command-line verb that proposes a clock: only the plug's tools do, and they also need `may_propose`. The
  default owners are `TABLE_LANES` in `record_guard.py`; the settings' `lanes.tables` can replace them, and `owner_names` (default
  `["Andy"]`) names the person.
- **Nothing in a case folder is deleted, moved or overwritten.** New work goes into new files.
  Python's file writes are followed back to where they land: a new file at a plain path goes ahead,
  a file already there is refused, and a name worked out as the code runs (a date, a counter, a
  loop), in a folder that already holds files, asks first. A folder that isn't there yet holds
  nothing to save over, so a batch of new files goes into a new folder without a card. A script
  file is judged the same way: as the file tool writes it (and remembered for that chat), or read
  from disk when it's in a case folder; the profile's own scripts are trusted; any other script
  file asks first.
- **Email goes out only from the person.** Sending, replying and forwarding are refused; drafts are fine.
- **The Valuation lock.** A paper whose name carries one of the profile's locked words opens only
  when the person approves. "Allow session" would cover reading that one paper for the chat; the
  card still says Allow once, so the person keeps one rule.
- **PaneRelay** (the person's logged-in Chrome) asks first.
- **The AI can't change the rules it runs under:** the profile's config, SOUL, hooks, skills,
  reference notes and changelog, or Hermes's own settings.
- **Scheduled jobs and skill changes** ask first.
- **Image and video tools** look only at the case folder, the chat's attachments and Hermes's own
  caches. They run beside Hermes, not in the box a sandboxed profile's terminal runs in.

What each layer stops and doesn't, each line with the test that proves it: `WHAT_IT_STOPS.md`.

**The cards** say in whole sentences what the call does and which button fits, so the person can
answer them alone: Allow once or Deny, never Always allow or Skip all. A card for anything that
changes the record carries one of `RECORD_WORDS`; that's how the guard knows to refuse those calls
when nobody would be asked.

It reads the words of a call (Python, its syntax tree), so it's a fence against slips, not a lock. A call written to hide
what it does can get past it. The record's own rule stands behind it: nothing changes the record
without a person's tick, and every tick is in the log. If the guard fails while deciding, it
refuses, except for plain reads.

Every ask and refusal is logged, one line each, to the file the settings name.

### Settings (`record_guard.json`, beside the script)

See `record_guard.example.json`. `case_roots` are the folders that hold case folders; any `.db`
under one counts as a case database. `profile_dir` is the profile to protect. `locked_words` are
the words that put a file behind the Valuation lock. `media_roots` are the folders besides the case
folders that the image and video tools may look in (the chat's attachments). `log`, `state_dir` and
`media_roots` are optional.

### Wiring it into a profile

It goes in as a Hermes plugin, because Hermes WebUI runs the AI inside its own process, where
plugins load but shell hooks don't. Copy the `record-guard` folder into the profile's `plugins/`
folder, put `record_guard.py` and the profile's `record_guard.json` inside it, and switch it on:

```yaml
plugins:
  enabled:
    - record-guard
approvals:
  cron_mode: deny
```

The same script also works as a shell hook (`python3 record_guard.py` reads the call on stdin),
for a Hermes that loads hooks but not plugins. After changing the plugin or the config, start a
new chat (or restart the WebUI and the gateway) so Hermes picks it up.

When it can't tell which folder a chat's terminal is in, a name that exists in a case folder is
treated as that file: `rm notes.md` is refused if a case folder holds a `notes.md`. Use a full path.

## Ticks from inside the box (`box/arepo`)

A sandboxed profile's terminal runs in a Docker box where Arepo isn't installed, so a tick ("tick P12")
would have nothing to run. The box gets Arepo's command line from the profile's `config.yaml`:

```yaml
terminal:
  docker_volumes:
  - /path/to/arepo/arepo:/path/to/arepo/arepo:ro              # the package only, read-only, at its own path
  - /path/to/arepo/hermes/box/arepo:/usr/local/bin/arepo:ro   # the launcher, on the box's PATH
  docker_env:
    PYTHONPATH: /path/to/arepo
    PYTHONDONTWRITEBYTECODE: '1'
    AREPO_DB: /the/same/database/as/the/plug.db               # mcp_servers → arepo → --db
```

Only the package goes in, not the checkout: the box sees no venv, no git history and not this kit (the guard's
code stays outside). The box's own Python runs it (3.11 or later; the command line needs only the standard
library, and Pillow for the mark close-ups). With `AREPO_DB` set, `arepo accept P12 P13 --who Andy` needs no `--db`;
several proposals in one command go in together or not at all. Switching to a new database means
changing both settings, then restarting the WebUI and the gateway: until they agree, the guard
refuses every tick. A changed mount list starts a new box for each chat; with `container_persistent`
the old ones are only stopped when idle, never deleted.

## The cost line (`cost_report.py`)

One line for the next-steps panel: the last turn, this chat and the month so far, read from Hermes's own cost
estimates in the profile's `state.db` (read-only). Install it in the profile's `kit/` folder. The month is what was
spent in it, using the cost watch's memory of where each chat stood before the 1st when the watch is running.

## Scheduled jobs that run with no AI (`jobs/`)

Each prints nothing when there's nothing to say, so its job stays silent. Install them in the profile's `scripts/`
folder (Hermes runs a job's script only from there) and run them with the Python that has Arepo installed (the job's
`--interpreter`). The case database is the one the profile's Arepo plug opens (`config.yaml`, `mcp_servers` → `arepo`
→ `--db`), unless `AREPO_DB` names another.

- `clock_alarms.py`: the live clocks falling due today, tomorrow, in 3 days or in 7 days, each in both time zones.
- `nightly_check.py`: the record check (no AI), reported only when something must be fixed; and, when the record has
  changed since the last one, a compressed backup of the database in `Backups/arepo/` beside it, with its fingerprint
  beside it (`NAME.sha256`), proved as soon as it's made. Nothing is deleted.

Any backup can be proved again at any time, without changing anything: `arepo verify-backup BACKUP…` (the database from
`AREPO_DB` or `--db`). Each proves out when its bytes match its fingerprint file, it opens whole, the record check finds
nothing to fix in it, and its log is the live record's own beginning (its last entry is in the live log with the same
fingerprint, so it wasn't rebuilt and didn't come from another record).
- `cost_watch.py`: one line when the month passes each $50, or one chat passes each $15. The month counts what was spent
  in it, so a chat that runs on past the 1st counts what it spent after the watch's last look before the 1st.
- `inbox_watch.py`: a few lines when new files have arrived in the case folder's Inbox and aren't in the record yet,
  each arrival said once, names only (Arepo's `inbox_left`, called with `look_for_missing=False`, so it never fingerprints
  a file to find a missing document; `inbox_left` called by the plug or the command line still does). It opens no case file, takes nothing in and changes nothing in
  the case folder; what it has said it remembers in the profile's `cache/inbox_watch/`. A delivery folder kept in the
  Inbox is left alone.

The guard treats the profile's `scripts/`, `cron/` and `hooks/` folders as rules: the AI can't change what a job runs.
