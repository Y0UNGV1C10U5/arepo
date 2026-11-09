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
  exact command at a time, so "always" can never cover the next tick. If approvals are switched
  off, or Hermes runs with `--yolo`, these are refused instead. A scheduled job has nobody to ask,
  so Hermes refuses them there too.
- **Nothing in a case folder is deleted, moved or overwritten.** New work goes into new files.
- **Email goes out only from the person.** Sending, replying and forwarding are refused; drafts are fine.
- **The Valuation lock.** A paper whose name carries one of the profile's locked words opens only
  when the person approves; one approval covers reading that one paper.
- **PaneRelay** (the person's logged-in Chrome) asks first.
- **The AI can't change the rules it runs under:** the profile's config, SOUL, hooks, skills,
  reference notes and changelog, or Hermes's own settings.
- **Scheduled jobs and skill changes** ask first.

It reads the words of a call, so it's a fence against slips, not a lock. A call written to hide
what it does can get past it. The record's own rule stands behind it: nothing changes the record
without a person's tick, and every tick is in the log. If the guard fails while deciding, it
refuses, except for plain reads.

Every ask and refusal is logged, one line each, to the file the settings name.

### Settings (`record_guard.json`, beside the script)

See `record_guard.example.json`. `case_roots` are the folders that hold case folders; any `.db`
under one counts as a case database. `profile_dir` is the profile to protect. `locked_words` are
the words that put a file behind the Valuation lock. `log` and `state_dir` are optional.

### Wiring it into a profile

```yaml
hooks:
  pre_tool_call:
    - matcher: "terminal|execute_code|process_manage|write_file|patch|read_file|search_files|skill_manage|cronjob_manage|mcp_(?!arepo_).*"
      command: "/usr/bin/python3 <profile>/agent-hooks/record_guard.py"
      timeout: 15
      fail_closed: true
approvals:
  cron_mode: deny
```

Hermes runs a hook only after it's been allowed once for that profile (its shell-hook allowlist).
After changing the hook or the config, start a new chat (or restart the WebUI) so Hermes picks it up.
