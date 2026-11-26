#!/usr/bin/env python3
"""The record guard: a check Hermes runs before the AI's tool calls in a case profile.

Hermes starts this script before each tool call its matcher picks, hands it the call as JSON
on stdin ({tool_name, tool_input, session_id, cwd, ...}) and reads one answer from stdout:

  nothing                                            go ahead (case-folder work the guard can't read also goes ahead, with a line "let" in its own log)
  {"action": "approve", "message": ..., "rule_key": ...}   ask the person first (an approval card)
  {"action": "block", "message": ...}                refused; the message goes back to the AI

What it holds, in plain English:
  1. Ticks are the person's. An Arepo command that ticks, settles, signs off or otherwise changes
     the record, Arepo's own code run directly, or a case database opened outside Arepo, asks the
     person first, one exact command at a time. With approvals switched off, or Hermes started
     with --yolo, those are refused instead, so nothing reaches the record without the person.
     A tick goes only into the record the profile's plug reads, never into another database.
  2. Nothing in a case folder is deleted, moved or overwritten. New work goes into new files.
  3. Email goes out only from the person. Sending, replying and forwarding are refused; drafts are fine.
  4. A paper behind the Valuation lock opens only when the person says so.
  5. PaneRelay (the person's logged-in Chrome) asks first.
  6. The AI can't change the rules it runs under: the profile's config, SOUL, hooks, skills,
     reference notes and changelog, or Hermes's own settings.
  7. A new or changed scheduled job, or a change to a skill, asks first.

It reads the words of a call, and Python's syntax tree, following each write back to where it lands.
It looks inside the wrappers it understands (brace groups, subshells, $( ), loops, xargs, eval, bash -c, env, sudo, find -exec ...); shell it cannot follow, in a call that names arepo, it asks about.
That makes it a fence against slips, not a lock: a call written to hide what it does can get past it.
If it fails while deciding, it refuses, except for plain reads.

Its settings sit beside it in record_guard.json (or --settings PATH). Nothing about any case is
written in this file; the case folders are found from the settings when it runs:
  case_roots       folders that hold case folders (or are one)
  case_databases   extra case database files (any .db under a case root already counts)
  profile_dir      the Hermes profile this guard protects
  locked_words     words that, in a file name, put the file behind the Valuation lock
  media_roots      folders besides the case folders that the image and video tools may look in (chat attachments)
  log              a file to log every ask and refusal to (optional)
  state_dir        where it remembers each chat's working folder (optional)
  lanes            (optional) the lane lock: {"folder": "<case>/Lanes", "record_lane": "Record and court", "may_propose": true,
                   "unknown": "no record changes"}. A chat whose project folder is inside <folder>/<lane name>/ is in that lane;
                   only the record lane may change the record. Every other lane reads, writes on the workbench, and proposes if
                   may_propose; a record change is refused (not asked) with a message saying to hand it to the record lane. A chat
                   outside <folder> (the case folder itself) is as before; a chat whose folder is unknown (the shell-hook path
                   has none) changes no record. With no lanes block the guard is exactly as before.
                   Inside it, an optional "tables": {"costs": ["Settlement"], ...} replaces who may change a table (docket,
                   discovery, authorities, costs; see TABLE_LANES); a table named with an empty list is changed by no lane.
  owner_names      (optional) the person's own name(s), default ["Andy"]: an authority check recorded under one of them asks on a card
  find_folders     how many folders, and find_seconds how long, it may look through the case folders for a short
                   name before it answers "not sure", a refusal (optional: 100,000 and 2)
"""
from __future__ import annotations

import ast
import hashlib
import json
import os
import re
import shlex
import stat
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent

# Arepo commands that are the person's: they tick, settle, sign off or change the record outside
# the plug. The edits are here because only the command line can take something out of play (Andy,
# 11 November 2026: nothing leaves his sight without his yes) or record something as his (his yes the
# same day: his reading of a mark, which reading stands, a ruling in force, his answer to a decision
# owed, a paper sent, served or filed); carry-signoffs carries sign-offs over.
# Everything else Arepo's command line does, the plug can do too, so it goes ahead.
TICKS = frozenset({
    "accept", "reject", "settle", "confirm", "setting", "item-close", "import-legacy", "import-ocr",
    "migrate", "receive", "finish-intake", "notes-from-legacy", "move-in", "drafts-seed", "mark-read",
    "note-edit", "note-merge", "front-edit", "evidence-edit", "ruling-edit", "decision-edit", "take-off",
    "labels-from-legacy", "carry-signoffs", "mark-resolve", "ruling-add", "draft-add", "draft-file", "draft-edit", "answer",
    "email-headers-backfill",   # R119: writes one header line per email already in the record (a mass write); a card every use, in every lane that may run it, never the AI's own
    "intake-by-machine",      # R120: takes in the whole tray with nobody looking at a page, on Andy's rule; never the AI's to run, --dry-run included
    "journal-add",            # R170: the case journal is written by its scheduled job alone, as an account of the chats from outside them; a chat writing its own entry is asked on a card every time
    "take-out", "bring-back",        # R101: out of view and back, each asked on a card
    "scrub-backups",                 # R101 scrub: rewrites the older backups for good so they no longer hold what was erased (its own card)
    "finish-take-out",               # R101 erase: finishes (or undoes) an erase that was stopped part-way: deletes files and rewrites the database file
    "docket-edit", "discovery-edit", "authority-edit", "cost-edit", "authority-unuse",   # the four tables: an edit can take something out of play (or record it as his), so it is asked in every lane, the owning one too
    "plug",                          # starts the tool server from a terminal, with any tool call piped in, past the lane lock (Hermes starts it itself, not so)
    "meaning",                       # R138: switches meaning search on or off for the case (a case setting) and builds its index, a copy of the case's text outside the case folder; the owner's, never the AI's own
})
# arepo's commands that only read. Every other one writes, and goes only into the record the plug reads.
AREPO_READS = frozenset({"items", "check", "search", "open", "notes", "review", "fronts", "evidence", "drafts", "drafts-plan", "tray",
                         "intake-status", "mark-candidates", "register", "clocks", "verify-backup", "proposals", "backup", "waiting",
                         "inbox-left", "take-out-preview", "taken-out",       # R101: the preview and the plain list only read
                         "scrub-backups-preview",                               # R101 scrub: lists which backups hold it and a fingerprint; writes nothing
                         "docket", "discovery", "authorities", "costs",         # the four tables' plain lists only read
                         "email-headers-preview", "email-headers", "email-thread",
                         "journal"})                                            # R170: reads the case journal and its start page; writes nothing (journal-add is the write, in TICKS)   # R119: the dry run (counts) and the two readers only read; the names share a prefix with the backfill, which is not a read
# Not a tick and not a read: arepo file-away (and intake-done with a kind and title) moves a document intake has finished
# out of the Inbox into Filed/, and Arepo itself checks everything (intake complete, the same file by fingerprint, never
# over anything, the record and its log in one go, the file put back if that fails). So it goes ahead with no card, into
# the plug's record only, like any other write (R109). A plain mv of a case file is still refused.
# ---- The lane lock. Only the record lane changes the record; every other lane reads, writes on the workbench and (if the settings
# allow) proposes. Every Arepo command-line verb and every plug tool is in exactly one class below: tests fail if a new one is in none
# (an unclassed verb or tool is refused in a lane that doesn't change the record, so nothing slips through unclassed).
# Command-line verbs that change the record: ticks, takes in, files, answers, settles, moves in, erases.
CLI_RECORD = frozenset({
    "accept", "reject", "settle", "answer", "confirm", "setting", "item-add", "item-close",
    "import-legacy", "import-ocr", "receive", "migrate", "carry-signoffs", "move-in", "notes-from-legacy", "labels-from-legacy",
    "finish-intake", "intake-add", "arrive", "arrive-inbox", "intake-start", "intake-done", "file-away", "intake-by-machine",
    "mark-read", "mark-resolve", "mark-compare", "draft-file",
    "email-headers-backfill",         # R119: also in TICKS (a card every use)
    "take-out", "bring-back", "scrub-backups", "finish-take-out",
    "meaning",                        # R138: also in TICKS (setup and off change a case setting; build and sync write the index)
    "journal-add",                    # R170: also in TICKS (the scheduled job's way in; never a lane chat's)
    # `plug` starts the tool server. When Hermes starts it (its own mcp_servers config, never a terminal command) its tools are
    # judged one by one. Started from a chat's terminal, with the tool calls piped in, the guard sees only the shell command,
    # so every plug tool, the record-changing ones too, would go round the lane lock: a terminal command that starts it is a
    # record verb.
    "plug",
})
# Workbench verbs: notes, fronts, evidence wanted, drafts, rulings, decisions, and a report written to Outputs. Allowed in every lane
# (those that ask on a card today still do).
CLI_WORKBENCH = frozenset({
    "note-add", "note-edit", "note-merge", "front-add", "front-edit", "hang", "take-off", "evidence-add", "evidence-edit",
    "ruling-add", "ruling-edit", "decision-edit", "draft-add", "draft-edit", "drafts-seed", "report",
})
# Reads, and the progress bookmark. (`plug` is not one: see CLI_RECORD.)
CLI_READS = AREPO_READS | frozenset({"progress", "match-inbox-mail"})
# The "since last time" bookmark is ONE bookmark for the whole case. These move it unless called with mark false (the command line's
# progress: with --no-mark), so a lane that doesn't change the record may call them only that way.
PLUG_BOOKMARK = frozenset({"session_start", "progress"})
CLI_BOOKMARK = frozenset({"progress"})
# Plug tools that change the record (intake of a document, page by page; a channel read; the person's reading of a mark).
PLUG_RECORD = frozenset({
    "add_arrival", "add_document", "intake_start", "render_page", "record_look", "read_mark", "resolve_mark", "compare_marks",
    "extract_page", "page_done", "intake_done", "file_away", "record_channel_read",
})
# Proposals: suggestions a person ticks in or out. Allowed in another lane only when lanes.may_propose is true.
PLUG_PROPOSE = frozenset({"propose_fact", "propose_clock", "propose_letter", "propose_contradiction", "propose_change", "propose_changes"})
PLUG_WORKBENCH = frozenset({
    "add_note", "update_note", "merge_notes", "add_front", "update_front", "hang_on_front", "add_evidence", "update_evidence",
    "add_ruling", "add_rulings", "update_ruling", "add_decision", "update_decision", "add_dependency", "add_dependencies",
    "end_dependency", "add_draft", "update_draft", "report_to_file",
})
# R143: the hand-over tray. Every lane may leave a request for another lane and close one addressed to it, whatever else the lane may change:
# a hand-over is an ordinary open item in the record, never a fact or a table row. The tools themselves refuse the person's own name.
# Closing is judged by _handover_tool: in a lane chat, only a hand-over addressed to that lane.
PLUG_HANDOVER = frozenset({"hand_over", "close_handover"})
PLUG_READS = frozenset({
    "case_info", "search", "open_fact", "open_bank", "open_page", "timeline", "clocks", "contradictions", "correspondence",
    "open_statement", "check", "waiting_on_you", "list_open_items", "list_proposals", "progress", "session_start", "fronts_now",
    "open_by_number", "open_many", "brief", "list_rulings", "list_decisions", "list_dependencies", "open_register", "review",
    "list_notes", "open_note", "list_fronts", "open_front", "list_evidence_wanted", "open_evidence", "intake_tray", "mark_candidates",
    "intake_status", "inbox_left", "list_drafts", "open_draft", "list_handovers",
    "list_docket", "open_docket_entry", "list_discovery", "open_discovery", "list_authorities", "open_authority", "list_costs", "open_cost",
    "court_docket",      # the court's live docket, fetched from one fixed public address; nothing is written
    "read_journal", "journal_start",      # R170: the case journal and its start page, read from the record; nothing is written (no plug tool writes the journal)
    "email_headers", "email_thread",      # R119: what an email's headers and its thread say, from the record; nothing is written. NO plug tool writes headers (only the arrival step and the backfill command do)
})
# ---- TABLE-OWNED: the four tables of record format 12 (DESIGN.md 2.3 and section 8). Each is a workbench table, but its writes belong to
# its own lane(s) alone: a tool or verb below is allowed only in a lane named for its table, and the Record and court lane is not one
# of them for any table but the docket (the owner's decision 5). The names are fixed by the design (the table modules are built to
# them); the guard never imports a table module. Reads of the four tables are in PLUG_READS and AREPO_READS and pass in every lane.
# P5: discovery has no command-line verb that proposes: log_discovery_served and propose_discovery_clock exist only as plug tools.
TABLE_LANES = {
    "docket": ("Record and court",),
    "discovery": ("Discovery",),
    "authorities": ("Strategy", "Drafting and filing"),
    "costs": ("Settlement",),
}
PLUG_TABLES = {
    "docket": frozenset({"add_docket_entry", "add_docket_entries", "update_docket_entry"}),
    "discovery": frozenset({"add_discovery", "update_discovery", "log_discovery_served", "propose_discovery_clock"}),
    "authorities": frozenset({"add_authority", "update_authority", "check_authority", "use_authority"}),
    "costs": frozenset({"add_cost", "add_costs", "update_cost"}),
}
CLI_TABLES = {
    "docket": frozenset({"docket-add", "docket-load", "docket-edit"}),
    "discovery": frozenset({"discovery-add", "discovery-edit"}),
    "authorities": frozenset({"authority-add", "authority-check", "authority-edit", "authority-use", "authority-unuse"}),
    "costs": frozenset({"cost-add", "cost-edit"}),
}
# Table tools that also PROPOSE to the record: they must pass the table check and then may_propose, like PLUG_PROPOSE.
PLUG_TABLE_PROPOSE = frozenset({"log_discovery_served", "propose_discovery_clock"})
TABLE_OF_TOOL = {t: table for table, tools in PLUG_TABLES.items() for t in tools}
TABLE_OF_VERB = {v: table for table, verbs in CLI_TABLES.items() for v in verbs}
TABLE_PLAIN = {"docket": "the docket", "discovery": "discovery", "authorities": "the authorities table", "costs": "the costs table"}
# The person's own name, whose word nothing is recorded under without his yes (P10).
OWNER_NAMES = ("Andy",)
SHELLS = frozenset({"bash", "sh", "zsh", "dash", "ksh", "fish"})
PREFIXES = frozenset({"sudo", "nohup", "time", "exec", "command", "builtin", "nice", "ionice", "stdbuf",
                      "timeout", "env", "xargs", "doas", "setsid", "unbuffer"})
# Words that open or continue a command in the shell's own grammar, and are not the command: `{ cmd; }`, `! cmd`, `if x; then cmd; fi`,
# `while x; do cmd; done`. The command is what follows them.
WRAP_KEYWORDS = frozenset({"{", "}", "!", "if", "then", "elif", "else", "while", "until", "do", "coproc"})
# Each prefix program's own options that take the next word as their value (short letters, long names), so the word after them
# is not mistaken for the command, and a command is not mistaken for a value (`sudo -n arepo ...`).
PREFIX_SHORT = {"sudo": "ughpCDRTUrt", "doas": "uC", "timeout": "sk", "env": "uCPS", "nice": "n", "ionice": "cnpPu", "stdbuf": "ioe",
                "xargs": "adEILnPs", "time": "fo", "exec": "a", "setsid": "", "command": "", "builtin": "", "nohup": "", "unbuffer": ""}
PREFIX_LONG = {"sudo": {"--user", "--group", "--host", "--prompt", "--chdir", "--chroot", "--role", "--type", "--other-user", "--close-from"},
               "timeout": {"--signal", "--kill-after"}, "env": {"--unset", "--chdir", "--split-string"}, "nice": {"--adjustment"},
               "ionice": {"--class", "--classdata", "--pid", "--pgid", "--uid"}, "stdbuf": {"--input", "--output", "--error"},
               "xargs": {"--arg-file", "--delimiter", "--max-args", "--max-procs", "--max-chars", "--process-slot-var"}}
# Redirects of input, which can stand in front of the command (`< file cmd`, `<<< text cmd`).
INPUT_REDIRECTS = frozenset({"<", "<<", "<<<", "<<-", "<>", "<&"})
# Programs whose words are text for a person to read or for a pattern to match: a command line quoted in their arguments is not run.
SQL_TOOL = re.compile(r"sqlite3?(?:[-_.].*)?$|litecli$|sqlitebrowser$|datasette$|duckdb$")     # the database programs the guard reads
TEXT_ONLY = frozenset({"echo", "printf", "grep", "egrep", "fgrep", "rg", "ag", "git", "cat", "tac", "head", "tail", "less", "more", "wc", "diff",
                       "cmp", "ls", "stat", "file", "man", "info", "which", "type", "whereis", "tee", "true", "false", "test", "[", "[[", "read",
                       "sort", "uniq", "cut", "tr", "basename", "dirname", "realpath", "date", "pytest", "ruff", "mypy", "pip", "pip3",
                       "notify-send", "logger", "wall", "write"})
MAX_DEPTH = 6          # how many wrappers deep it follows (bash -c inside eval inside $( ) ...); deeper, and it asks if Arepo is named
DESTROY = frozenset({"rm", "rmdir", "unlink", "shred", "truncate", "srm", "wipe", "trash", "trash-put", "gio"})
SEPARATORS = frozenset({";", "&&", "||", "|", "|&", "&", "(", ")", "\n"})
REDIRECTS = frozenset({">", ">>", ">|", "&>", "&>>"})
# Path.rename and Path.replace look like str.replace and DataFrame.rename, so they count only where pathlib is in use.
PY_PATH_MOVE = re.compile(r"\.(rename|replace|unlink|rmdir)\s*\(")
PATHLIB = re.compile(r"\b(pathlib|Path|PurePath|PosixPath)\b")
PY_DESTROY = re.compile(r"\b(os\.(remove|unlink|rmdir|removedirs|rename|replace|truncate)|shutil\.(rmtree|move)|send2trash)\s*\(|"
                        r"\.(unlink|rmdir)\s*\(")
PY_WRITE = re.compile(r"\bopen\s*\([^)]*['\"][rwaxbt+]*[wax+][rwaxbt+]*['\"]|\.write_(text|bytes)\s*\(|"
                      r"\bshutil\.(copy|copy2|copyfile|copytree)\s*\(|\.save\s*\(|\.to_(csv|excel|json|parquet)\s*\(")
PY_SHELL = re.compile(r"\b(subprocess|os\.system|os\.popen|os\.exec\w*|os\.spawn\w*|pty\.spawn)\b")
MAIL_SHELL = re.compile(r"\bgmail\s+(send|reply|forward)\b|\bdrafts?\s+send\b|\b(sendmail|msmtp|neomutt|mutt|mailx|swaks|ssmtp)\b|"
                        r"\bmail\s+-s\b|\bhimalaya\b[^\n;|&]*\b(send|reply|forward)\b")
MAIL_PY = re.compile(r"\bsmtplib\b|\.(messages|drafts)\(\)\s*\.\s*send\s*\(")
PANERELAY = re.compile(r"\bpanerelay\b|--provider[ =]['\"]?panerelay", re.I)
# A Hermes run that answers its own approvals: `-z` (one-shot, auto-approves) or `--yolo`.
HERMES_UNGUARDED = re.compile(r"\b(hermes|hillside-arepo)\b[^\n;|&]*\s(-z|--yolo|--oneshot)(?=\s|$|['\"])")
HERMES_SETTINGS = re.compile(r"\b(hermes|hillside-arepo)\b[^\n;|&]*\b(config\s+(set|edit|reset|unset|migrate)|hooks\s+revoke|"
                             r"curator\s+(unlock|unpin)|skills\s+(install|uninstall|reset|remove)|profile\s+(delete|remove|rename))\b|"
                             r"\b(hermes|hillside-arepo)(\s+-p\s+\S+)?\s+update\b")
HEREDOC = re.compile(r"<<-?\s*(['\"]?)(\w+)\1[^\n]*\n(.*?)\n\s*\2[ \t]*(?:\n|$)", re.S)
CONTROL_NAMES = ("config.yaml", "SOUL.md", ".env", "shell-hooks-allowlist.json", "profile.yaml")
# hooks: event hooks the gateway runs; scripts: what scheduled jobs run with no AI; cron: the jobs themselves.
CONTROL_DIRS = ("agent-hooks", "hooks", "plugins", "skills", "reference", "kit", "scripts", "cron")
CRON_CHANGES = frozenset({"create", "add", "update", "edit", "remove", "delete", "pause", "resume", "run", "trigger"})


class Lane:
    """Which lane a chat is in. kind: off (no lanes block: as always), full (a chat outside the lanes folder: as always),
    record (the record lane), lane (any other lane, named or not), unknown (the chat's folder isn't known)."""

    def __init__(self, kind: str, name: str = "", record_lane: str = "Record and court", may_propose: bool = True,
                 tables: dict | None = None):
        self.kind, self.name, self.record_lane, self.may_propose = kind, name, record_lane, may_propose
        self.tables = TABLE_LANES if tables is None else tables      # table -> the lane names that change it

    @property
    def locked(self) -> bool:
        """True where the record may not be changed."""
        return self.kind in ("lane", "unknown")

    @property
    def judges_tables(self) -> bool:
        """True where a table tool or verb is judged by the table's owner: every lane kind but off and full. The record lane is
        not locked for the record, but it does not own discovery, authorities or costs."""
        return self.kind in ("record", "lane", "unknown")

    def may_change(self, table: str) -> bool:
        """May a chat here change this table? off and full: yes (as today). A named lane: only if its folder name is one of the
        table's owners (exact, as the record lane's is). unknown: no."""
        if not self.judges_tables:
            return True
        return self.kind != "unknown" and self.name in self.tables.get(table, ())

    def refuses_table(self, table: str) -> str:
        """The refusal for a table tool or verb in a lane that doesn't own the table."""
        owners = self.tables.get(table, ())
        plain = TABLE_PLAIN[table]
        if self.kind == "unknown":
            who = "the guard can't tell which lane this chat is in, so it changes no table"
        elif self.name:
            who = f"this is the {self.name} lane"
        else:
            who = "this chat is in the lanes folder but not in a lane"
        if not owners:
            return f"{who}; no lane changes {plain} just now (the settings name none)."
        return f"{who}; {plain} is changed by {' or '.join(owners)}. Hand it over with hand_over: what it is and why."

    def _who(self) -> str:
        if self.kind == "unknown":
            return "the guard can't tell which lane this chat is in, so it treats it as a lane that doesn't change the record"
        if self.name:
            return f"this is the {self.name} lane, which doesn't change the record"
        return "this chat is in the lanes folder but not in a lane, and only the " + self.record_lane + " lane changes the record"

    def _hand(self) -> str:
        return f" Hand it to the {self.record_lane} lane with hand_over: what it is and why."

    def refuses_record(self) -> str:
        return self._who() + "." + self._hand()

    def refuses_bookmark(self, how: str) -> str:
        """The refusal for moving the shared 'since last time' bookmark; how: what to call again, and how."""
        if self.kind == "unknown":
            who = "the guard can't tell which lane this is"
        elif self.name:
            who = f"this is the {self.name} lane"
        else:
            who = "this chat is in the lanes folder but not in a lane"
        return f"{who}. Only {self.record_lane} moves the 'since last time' bookmark. {how}"

    def refuses_proposal(self) -> str:
        if self.kind == "unknown":
            who = "the guard can't tell which lane this chat is in, and proposals to the record aren't allowed from here"
        elif self.name:
            who = f"this is the {self.name} lane, and proposals to the record aren't allowed from it"
        else:
            who = "this chat is in the lanes folder but not in a lane, and proposals to the record aren't allowed from here"
        return who + "." + self._hand()


class Settings:
    def __init__(self, raw: dict):
        self.home = os.path.expanduser("~")
        self.case_roots = [_real(p) for p in raw.get("case_roots", [])]
        self.case_dbs = [_real(p) for p in raw.get("case_databases", [])]
        self.profile_dir = _real(raw["profile_dir"]) if raw.get("profile_dir") else None
        self.locked = [w.lower() for w in raw.get("locked_words", []) if w.strip()]
        self.log = raw.get("log")
        state = raw.get("state_dir") or (os.path.join(self.profile_dir, "cache", "record_guard") if self.profile_dir else None)
        self.state_dir = state
        # How far the guard may look through the case folders for a short name before it answers "not sure" (R98).
        self.find_folders = int(raw.get("find_folders", 100_000))
        self.find_seconds = float(raw.get("find_seconds", 2.0))
        self._tree: tuple[list[str], set[str], float] | bool | None = None
        # Besides the case folders, where Hermes's image and video tools (which run beside Hermes, not in its
        # terminal's box) may look: the chat's attachments (media_roots) and the profile's own caches.
        self.media_roots = [_real(p) for p in raw.get("media_roots", [])] + (
            [_real(os.path.join(self.profile_dir, d)) for d in ("cache", "image_cache", "audio_cache")]
            if self.profile_dir else [])
        # The lane lock (optional): a `lanes` block {folder, record_lane, may_propose, unknown}. Without it, nothing here applies.
        names = raw.get("owner_names", list(OWNER_NAMES))
        if not isinstance(names, list) or not all(isinstance(n, str) and n.strip() for n in names):
            raise ValueError("owner_names must be a list of names")
        self.owner_names = [n.strip().lower() for n in names]
        # The key(s) the plug's MCP server is registered under in the profile's config.yaml (mcp_servers -> KEY). Hermes names its
        # tools mcp__KEY__tool (anything but letters, digits and _ becomes _). A tool of a known Arepo name under any other key is
        # refused in a locked lane all the same (see _foreign_plug_tool).
        keys = raw.get("plug_server_keys", ["arepo"])
        if not isinstance(keys, list) or not keys or not all(isinstance(k, str) and k.strip() for k in keys):
            raise ValueError("plug_server_keys must be a list of the plug's server keys")
        self.plug_server_keys = [k.strip() for k in keys]
        # R162 (card answers): the folder where the WebUI saves each chat as <session id>.json. A decision-edit that records
        # exactly what Andy answered on a decision card in that chat needs no second card. Empty: off (every decision-edit asks).
        self.chat_files = _real(str(raw["chat_files"])) if raw.get("chat_files") else ""
        self.lanes = None
        self.lane = Lane("off")
        if raw.get("lanes") is not None:
            lb = raw["lanes"]
            if not isinstance(lb, dict) or not lb.get("folder") or not str(lb.get("record_lane") or "").strip():
                raise ValueError("the lanes block needs a folder and a record_lane")
            self.lanes = {"folder": _real(str(lb["folder"])), "record_lane": str(lb["record_lane"]),
                          "may_propose": lb.get("may_propose", True) is not False,
                          "unknown": str(lb.get("unknown") or "no record changes"), "tables": dict(TABLE_LANES)}
            if lb.get("tables") is not None:
                over = lb["tables"]
                if not isinstance(over, dict):
                    raise ValueError("lanes.tables must name tables and their lanes")
                for table, owners in over.items():
                    if (table not in TABLE_LANES or not isinstance(owners, list)
                            or not all(isinstance(o, str) and o.strip() for o in owners)):
                        raise ValueError(f"lanes.tables: {table!r} must be one of {sorted(TABLE_LANES)} with a list of lane names")
                    self.lanes["tables"][table] = tuple(owners)
        # What a call can name a case folder by: its full path, and each case folder's own name.
        self.markers = []
        for root in self.case_roots:
            self.markers.append(root)
            try:
                self.markers += [e.name for e in os.scandir(root) if e.is_dir() and len(e.name) >= 10]
            except OSError:
                pass

    def lane_for(self, chat_folder) -> Lane:
        """The lane of the chat whose project folder is chat_folder ('' or None when it isn't known)."""
        if self.lanes is None:
            return Lane("off")
        rl, mp, tb = self.lanes["record_lane"], self.lanes["may_propose"], self.lanes["tables"]
        text = os.path.expanduser(str(chat_folder or "").strip())
        if not text or not os.path.isabs(text):
            return Lane("unknown", "", rl, mp, tb)       # an unknown chat folder never changes the record, whatever `unknown` says
        place = _real(text)
        if not _under(place, self.lanes["folder"]):
            return Lane("full", "", rl, mp, tb)          # the case folder itself, or anywhere else outside the lanes folder
        rel = os.path.relpath(place, self.lanes["folder"])
        name = "" if rel == "." else rel.split(os.sep)[0]
        return Lane("record" if name == rl else "lane", name, rl, mp, tb)

    def names_owner(self, text) -> bool:
        """Does this text (a --who value, a filed_by) name the person himself? A whole name, any case: Andy, 'Andy (owner)', not Sandy."""
        low = str(text or "").lower()
        return any(re.search(r"(?<!\w)" + re.escape(n) + r"(?!\w)", low) for n in self.owner_names)

    def in_media(self, path: str) -> bool:
        return any(_under(path, r) for r in self.media_roots)

    def in_case(self, path: str | None) -> bool:
        return bool(path) and any(_under(path, r) for r in self.case_roots)

    def found_in_case(self, rel: str) -> bool:
        """With the working folder unknown, could this relative name be a case file? Looks for it (or, with wildcards,
        anything matching it) in every folder of every case, all the way down. When the look can't finish (more than
        find_folders folders, longer than find_seconds, or a folder it can't read), the answer is yes: not sure is a
        refusal (R98)."""
        import fnmatch
        import glob
        if not rel or rel.startswith(("/", "~", "$")):
            return False
        tree = self._case_tree()
        if tree is None:
            return True
        folders, names, until = tree
        if "/" not in rel and rel not in (".", ".."):      # a plain name: is it the name of anything there?
            return any(fnmatch.fnmatchcase(n, rel) for n in names) if _wild(rel) else rel in names
        for here in folders:
            if time.monotonic() > until:
                return True
            if (glob.glob(glob.escape(here) + os.sep + rel) if _wild(rel) else os.path.lexists(os.path.join(here, rel))):
                return True
        return False

    def _case_tree(self) -> tuple[list[str], set[str], float] | None:
        """Every folder in the case folders and every name in them, read once per call, with the time the look must end
        by; None if they can't all be read within the settings."""
        if self._tree is None:
            self._tree = False                    # until it's read whole, not sure (and it's read only once a call)
            until = time.monotonic() + self.find_seconds
            folders: list[str] = []
            names: set[str] = set()
            unread: list[OSError] = []
            for root in self.case_roots:
                for here, dirs, files in os.walk(root, onerror=unread.append):
                    folders.append(here)
                    names.update(dirs, files)
                    if len(folders) > self.find_folders or time.monotonic() > until:
                        return None
            if any(not isinstance(e, FileNotFoundError) for e in unread):    # gone is empty; shut may hold it
                return None
            self._tree = (folders, names, until)
        return self._tree if isinstance(self._tree, tuple) else None

    def records(self) -> tuple[str | None, str | None]:
        """The case database the profile's Arepo plug reads (config.yaml: mcp_servers → arepo → --db), and
        the one Arepo's command line opens by itself in the terminal's box (terminal → docker_env →
        AREPO_DB). Read afresh each time: it's only asked for a tick, and the profile may have moved on."""
        return _records(self.profile_dir, self.plug_server_keys)

    def is_case_db(self, path: str) -> bool:
        return path in self.case_dbs or (path.lower().endswith((".db", ".sqlite", ".sqlite3")) and self.in_case(path))

    def names_case(self, text: str) -> bool:
        flat = _flatten_home(text, self.home)
        return any(m in flat for m in self.markers)

    def locked_word(self, text: str) -> str | None:
        low = text.lower()
        return next((w for w in self.locked if w in low), None)

    def is_control(self, path: str) -> bool:
        """The rules the AI runs under: Hermes's settings files anywhere, and the protected parts of the profile."""
        name = os.path.basename(path)
        if "/.hermes/" in path + "/" and (name in CONTROL_NAMES or name.endswith(".env")):
            return True
        if self.profile_dir and _under(path, self.profile_dir):
            rel = os.path.relpath(path, self.profile_dir).split(os.sep)
            return rel[0] in CONTROL_DIRS or rel[0] in CONTROL_NAMES or rel[0].upper().startswith("CHANGELOG")
        return False


def _real(p: str) -> str:
    return os.path.realpath(os.path.expanduser(p))


def _db_flags(words: list[str]) -> list[str]:
    """Every database a command names with --db (or --db=), in order."""
    out = []
    for i, w in enumerate(words):
        if w == "--db" and i + 1 < len(words):
            out.append(words[i + 1])
        elif w.startswith("--db="):
            out.append(w[len("--db="):])
    return out


def _db_flag(words: list[str]) -> str | None:
    """The database a command opens with --db: the last one named, as argparse reads it (None if none)."""
    flags = _db_flags(words)
    return flags[-1] if flags else None


def _yaml_load(text: str):
    """Read YAML with whichever reader this Python has: PyYAML, or Hermes's own (hermes_yaml, over ruamel.yaml), which
    is all the WebUI's Python has. With none, ImportError: the caller then refuses ticks."""
    try:
        import yaml
        return yaml.safe_load(text)
    except ImportError:
        pass
    try:
        import hermes_yaml
        return hermes_yaml.safe_load(text)
    except ImportError:
        pass
    from ruamel.yaml import YAML
    return YAML(typ="safe", pure=True).load(text)


def _records(profile_dir: str | None, keys=("arepo",)) -> tuple[str | None, str | None]:
    """See Settings.records. (None, None) when the profile's config can't be read, so ticks are refused."""
    if not profile_dir:
        return None, None
    try:     # a YAML reader, not a pattern: Hermes writes config.yaml itself and wraps long lines
        cfg = _yaml_load(Path(profile_dir, "config.yaml").read_text(encoding="utf-8")) or {}
        servers = cfg.get("mcp_servers") or {}
        plug = next((a for k in keys if isinstance(servers.get(k), dict) and (a := servers[k].get("args"))), None) or []
        env = (cfg.get("terminal") or {}).get("docker_env") or {}
    except Exception:
        return None, None
    db = _db_flag([str(a) for a in plug]) if isinstance(plug, list) else None
    box = env.get("AREPO_DB") if isinstance(env, dict) else None
    return (_real(db) if db else None), (_real(str(box)) if box else None)


def _under(path: str, root: str) -> bool:
    return path == root or path.startswith(root.rstrip(os.sep) + os.sep)


def _flatten_home(text: str, home: str) -> str:
    return re.sub(r"\$\{HOME\}|\$HOME|(?<![\w/])~(?=/|\s|$|['\"])", home, text)


# ---------------------------------------------------------------- shell commands

def _segments(text: str) -> list[list[str]] | None:
    """Split shell text into simple commands (lists of words). None if it can't be split. A sign the shell reads as
    plain text (';&|()<>' in quotes or after a backslash) is still its placeholder in the words (see _hide_plain);
    Shell._one puts it back once it has found the redirects."""
    if any(p in text for p in PLAIN.values()):
        return None     # the text has a placeholder of its own, which can't be told from a hidden sign: read it coarsely
    out: list[list[str]] = []
    if "#" not in text:                       # a backslash at the end of a line joins it to the next; not in a comment (the line ends
        text = re.sub(r"(?<!\\)((?:\\\\)*)\\\n", r"\1", text)   # there), and not when the backslash is itself escaped: then the next line runs
    for line in text.splitlines() or [text]:
        lex = shlex.shlex(_hide_plain(line), posix=True, punctuation_chars=";&|()<>")
        lex.whitespace_split = True
        lex.commenters = ""
        try:
            words = list(lex)
        except ValueError:
            return None
        cur: list[str] = []
        for w in words:
            if w in SEPARATORS or (set(w) <= set(";&|()") and w):
                if cur:
                    out.append(cur)
                cur = []
            else:
                cur.append(w)
        if cur:
            out.append(cur)
    return out


# Each stands in for a sign the shell reads as plain text while a line is split into words: the splitting drops the
# quotes, and a bare sign left behind would be read as the shell's own. A bare '>' read as a redirect (R12: grep '>' FILE
# was refused as a write to FILE); a bare ';', '|', '&', '(' or ')' read as the end of the command, so rm -f ';' FILE
# went through and FILE was read as a command of its own (Claude's review of 16 November 2026, problem 1).
PLAIN = {">": "\ue000", ";": "\ue001", "&": "\ue002", "|": "\ue003", "(": "\ue004", ")": "\ue005", "<": "\ue006"}
_PUT_BACK = str.maketrans({v: k for k, v in PLAIN.items()})


def _hide_plain(line: str) -> str:
    """The line with each of ';&|()<>' in quotes, or after a backslash, swapped for its placeholder (PLAIN). Read as
    shlex reads it: nothing is escaped inside single quotes; a backslash keeps the next character plain everywhere else.
    A number glued to a redirect outside quotes (2>/dev/null, 2>&1, 1>>FILE) is the redirect's, so it's dropped: the
    splitter would make it a word of the command's own, and cp's last word, where it copies to, would be read as 2."""
    out, quote, i = [], None, 0
    while i < len(line):
        c = line[i]
        if c == "\\" and quote != "'" and i + 1 < len(line):
            out += [c, PLAIN.get(line[i + 1], line[i + 1])]
            i += 2
            continue
        if quote is None and c.isdigit() and (i == 0 or line[i - 1] in " \t;&|("):
            j = i
            while j < len(line) and line[j].isdigit():
                j += 1
            if j < len(line) and line[j] in "<>":
                i = j
                continue
        if quote is None and c in "'\"":
            quote = c
        elif c == quote:
            quote = None
        out.append(PLAIN.get(c, c) if quote else c)
        i += 1
    return "".join(out)


def _plain(word: str) -> str:
    """The word as the shell reads it: each placeholder put back as its sign."""
    return word.translate(_PUT_BACK)


# The line a heredoc starts on, when it only feeds a file's words to cat or tee: nothing after it in the line pipes,
# chains or runs anything else.
_NOTE_OPENER = re.compile(r"(?:cat|tee)(?:\s[^|;&`$()]*)?")


def _data_heredocs_out(text: str) -> str:
    """The text with the body of each heredoc that is only a file's words taken out: one fed to cat or tee whose
    shell won't run anything in it (its end word is quoted, or it has no $( or backquote). An apostrophe in a note
    ("Andy's") left the quotes unbalanced and sent the whole command to the cautious reading. The line that writes
    the file stays, so where it writes is judged as before."""
    def cut(m: re.Match) -> str:
        start = text.rfind("\n", 0, m.start()) + 1
        first, _, _ = m.group(0).partition("\n")
        line = text[start:m.start()] + first
        if not _NOTE_OPENER.fullmatch(line.strip().replace("<<-", " ").replace("<<", " ").replace("'", "").replace('"', "")):
            return m.group(0)
        if not m.group(1) and ("$(" in m.group(3) or "`" in m.group(3)):
            return m.group(0)
        return first + "\n"
    return HEREDOC.sub(cut, text)


def _strip_wrappers(words: list[str]) -> tuple[list[str], dict]:
    """The words with everything in front of the command taken off: assignments (A=1), the shell's own openers ({ ! if then do ...),
    function and coproc names, leading input redirects, and prefix programs (sudo, env, timeout, xargs ...) with their options. Also
    says what it saw: {"xargs": True, "repl": "{}"} when xargs stands in front (so the command's own words may come from its input)."""
    words = list(words)
    info = {"xargs": False, "repl": None}
    i = 0
    while i < len(words):
        w = words[i]
        if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", w):
            i += 1
        elif w in INPUT_REDIRECTS and i + 1 < len(words):
            i += 2
        elif w in WRAP_KEYWORDS:
            i += 1
            if w == "coproc" and i + 1 < len(words) and words[i] != "{" and words[i + 1] == "{":
                i += 1                                   # coproc NAME { cmd; }
        elif w == "function" and i + 1 < len(words):
            i += 2                                       # function NAME { cmd; }
        elif os.path.basename(w) in PREFIXES:
            name = os.path.basename(w)
            if name == "xargs":
                info["xargs"] = True
            i += 1
            takes, longs = PREFIX_SHORT.get(name, "-n"), PREFIX_LONG.get(name, ())
            while i < len(words):
                a = words[i]
                if a == "--":
                    i += 1
                    break
                if not a.startswith("-") or a == "-":
                    break
                value = None
                if a.startswith("--"):
                    long, eq, val = a.partition("=")
                    i += 1
                    if eq:
                        value = val
                    elif long in longs and i < len(words):
                        value, i = words[i], i + 1
                    if name == "xargs" and long == "--replace":
                        info["repl"] = value or "{}"
                    if name == "env" and long == "--split-string" and value:
                        words[i:i] = _split_words(value)
                else:
                    letter, glued = a[1], a[2:]
                    i += 1
                    if letter in takes:
                        value = glued
                        if not glued and i < len(words):
                            value, i = words[i], i + 1
                    elif name == "xargs" and letter == "i":
                        info["repl"] = glued or "{}"
                    if name == "xargs" and letter == "I":
                        info["repl"] = value or "{}"
                    if name == "env" and letter == "S" and value:
                        words[i:i] = _split_words(value)
            if name == "timeout" and i < len(words) and re.fullmatch(r"[\d.]+[smhd]?", words[i]):
                i += 1
        else:
            break
    return words[i:], info


def _split_words(text: str) -> list[str]:
    try:
        return shlex.split(text)
    except ValueError:
        return [text]


def _strip_prefixes(words: list[str]) -> list[str]:
    return _strip_wrappers(words)[0]


def _substitutions(text: str) -> list[str]:
    """The command lines inside the text's $( ), backquotes and <( ) / >( ), outermost only (each is read again, and so its own
    are found then). Not those in single quotes, after a backslash, or in the body of a heredoc whose end word is quoted (they are
    only words there). Double quotes don't hide them: the shell runs them there."""
    text = HEREDOC.sub(lambda m: m.group(0).replace(m.group(3), "") if m.group(1) else m.group(0), text)
    out, i, n, q = [], 0, len(text), None
    while i < n:
        c = text[i]
        if c == "\\" and q != "'":
            i += 2
        elif q == "'":
            q = None if c == "'" else q
            i += 1
        elif c == "'" and q is None:
            q, i = "'", i + 1
        elif c == '"':
            q = None if q == '"' else '"'
            i += 1
        elif c == "`":
            j = i + 1
            while j < n and text[j] != "`":
                j += 2 if text[j] == "\\" else 1
            out.append(text[i + 1:j].replace("\\`", "`"))
            i = j + 1
        elif text.startswith("(", i + 1) and ((c == "$" and not text.startswith("((", i + 1)) or (c in "<>" and q is None)):
            depth, j, k = 1, i + 2, None
            while j < n and depth:
                d = text[j]
                if d == "\\":
                    j += 1
                elif d == "'" and k is None:
                    j = text.find("'", j + 1)
                    j = n if j < 0 else j
                elif d == '"':
                    k = None if k else '"'
                elif k is None:
                    depth += (d == "(") - (d == ")")
                j += 1
            out.append(text[i + 2:j - 1 if depth == 0 else j])
            i = j
        else:
            i += 1
    return [o for o in out if o.strip()]


# What can follow '>&' and name a file descriptor, not a file: '>&2' and '2>&1' copy one, '>&-' closes one, '>&2-' moves one.
FD_WORD = re.compile(r"\d+-?|-")


def _dup_redirects(words: list[str]) -> list[str]:
    """The words with each '>&' read as the shell reads it. '>& FILE' (or '1>& FILE') sends output and errors into FILE,
    as '&> FILE' does, so it's written that way. '>&' with a file descriptor writes no file, so it goes, with its
    descriptor: neither is the command's own word. Bash refuses '2>&FILE', but the guard can't tell it from
    'echo 2 >&FILE', which does write FILE, so it counts both."""
    out, i = [], 0
    while i < len(words):
        if words[i] == ">&" and i + 1 < len(words):
            if not FD_WORD.fullmatch(words[i + 1]):
                out += ["&>", words[i + 1]]
            i += 2
        else:
            out.append(words[i])
            i += 1
    return out


# ---------------------------------------------------------------- instructions files and the Lanes folder
# Hermes reads project instructions from the folder a chat opens on (.hermes.md or HERMES.md, else AGENTS.override.md / AGENTS.md /
# agents.md, else CLAUDE.md / claude.md, else .cursorrules and .cursor/rules/*.mdc). A new file in a case folder is allowed, so
# without this a chat could write one there and every later chat opening there would obey it. Compared case-insensitively.
INSTR_NAMES = frozenset({".hermes.md", "hermes.md", "agents.override.md", "agents.md", "claude.md", ".cursorrules"})
INSTR_FOLDER = ".cursor"
# Folders Hermes can load project skills from when told to (.hermes/skills, .agents/skills): never made, or written in, inside a case folder.
SKILL_FOLDERS = frozenset({".hermes", ".agents"})
_LANES_FOLDER = ("the Lanes folder holds only the lanes' instructions, written by Andy's go-live. Save your work in the case "
                 "folder's Outputs with its full path.")


def _instr_text(name: str) -> str:
    return (f"{name} is an instructions file. In the case folder these are written only by Andy's go-live, never from a chat, "
            "because every chat that opens there would obey it. Save your text as a new file in the case folder's Outputs instead.")


def _skill_text(name: str) -> str:
    return (f"{name} is a folder Hermes can read instructions or skills from. In the case folder it is never made from a chat.")


def _folder_hit(low: list[str]) -> str | None:
    """The refusal if any word of this (lower-cased) path inside a case folder is a folder Hermes reads instructions or skills from."""
    for x in low:
        if x == INSTR_FOLDER:
            return _instr_text(INSTR_FOLDER)
        if x in SKILL_FOLDERS:
            return _skill_text(x)
    return None


def _write_refusal(s: "Settings", raw: str, cwd: str | None = None, into_name: str = "", name_known: bool = True,\
                   instructions: bool = True) -> str | None:
    """Why a write to this path (a file made, written, copied or moved onto, linked as, a folder made) is refused, or None.
    into_name: what a copy puts there if the path is a folder. name_known False: only the folder is known. instructions False:
    judge only the Lanes folder (a delete or a move away). A path worked out as it runs ($VAR, wildcards that match nothing) is
    not judged here; where the guard asked about it before, it still asks."""
    if not raw or re.search(r"[$`]", raw):
        return None
    p = _flatten_home(raw, s.home)
    if not p.startswith("/"):
        if cwd:
            p = os.path.join(cwd, p)
        else:
            # The folder it runs in isn't known and may be a case folder: a relative instructions-file name is refused (not sure is
            # a refusal, as in R98).
            parts = [x.lower() for x in p.split("/") if x not in ("", ".")]
            if instructions and parts and ((name_known and parts[-1] in INSTR_NAMES) or _folder_hit(parts)):
                return _folder_hit(parts) or _instr_text(os.path.basename(p.rstrip("/")))
            return None
    if any(c in p for c in "*?["):
        import glob
        found = glob.glob(p)
        for f in found:
            why = _write_refusal(s, f, None, into_name, name_known, instructions)
            if why:
                return why
        return None
    base = p.rstrip("/") or "/"
    # The place itself, with each shortcut in front of it followed, and the entry's own name kept (a shortcut named AGENTS.md that
    # points elsewhere is still that name here).
    spots = [_real(base), os.path.join(_real(os.path.dirname(base) or "/"), os.path.basename(base)), os.path.normpath(base)]
    if into_name and os.path.isdir(spots[0]):
        spots += [os.path.join(x, into_name) for x in spots[:3]]
    if instructions:
        for spot in spots:
            for root in s.case_roots:
                if not _under(spot, root):
                    continue
                parts = [x for x in os.path.relpath(spot, root).split(os.sep) if x not in ("", ".")]
                low = [x.lower() for x in parts]
                if _folder_hit(low):
                    return _folder_hit(low)
                if name_known and low and low[-1] in INSTR_NAMES:
                    return _instr_text(parts[-1])
    if s.lanes:
        for spot in spots:
            if _under(spot, s.lanes["folder"]):
                return _LANES_FOLDER
    return None


# ---- Notes filed into Notes/Archive (Andy, 23 November 2026: "change hillside permissions so that it can clean up it's notes").
# The one move the guard lets through: a plain `mv` of a note out of a case folder's Notes/Inbox, or out of its Notes/Outbox once it
# is old enough, into that case folder's Notes/Archive. Every other move stays refused (_KEEP). The rule is deliberately narrow: when
# the guard can't read every word exactly, or any one condition fails, the answer is the one it gave before.
NOTES_FOLDER, NOTES_FROM, NOTES_ARCHIVE = "Notes", ("Inbox", "Outbox"), "Archive"
OUTBOX_MIN_AGE_SECONDS = 300      # a note in Notes/Outbox is delivered within about two minutes: filed only once it is five minutes old
_NOTE_FILED = "a note filed into Notes/Archive"
_NOTE_YOUNG = ("That note may not have been sent yet. A note in Notes/Outbox can be filed into Notes/Archive once it is five "
               "minutes old.")
_NOTE_HOW = "A read note is filed with: mv -n <the note in Notes/Inbox> <the case folder's Notes/Archive/>"
_NOT_LITERAL = re.compile(r"[$`*?\[\]{}~\\!<>|;&()'\"\x00-\x1f]")       # a word the shell would change, or a quote that survived


def _is_case_folder(s: "Settings", folder: str) -> bool:
    """A case folder: a case root itself, or a folder directly inside one (the settings name either)."""
    return folder in s.case_roots or os.path.dirname(folder) in s.case_roots


def _in_notes(s: "Settings", path: str | None) -> bool:
    """Is this path somewhere under <case folder>/Notes?"""
    here = path or ""
    while here and here != os.path.dirname(here):
        if os.path.basename(here) == NOTES_FOLDER and _is_case_folder(s, os.path.dirname(here)):
            return True
        here = os.path.dirname(here)
    return False


def _plain_mv(args: list[str]) -> tuple[list[str], str | None] | None:
    """(the sources, the folder -t names or None, the last word being the destination) of a `mv` given only the flags this rule
    allows (-n, --no-clobber, -v, --verbose, --, -t DIR, --target-directory DIR / =DIR), each at most once for -t. None for
    anything else."""
    ops: list[str] = []
    into: str | None = None
    i, end = 0, False
    while i < len(args):
        a = args[i]
        if end or not a.startswith("-") or a == "-":
            ops.append(a)
        elif a == "--":
            end = True
        elif re.fullmatch(r"-[nv]+|--no-clobber|--verbose", a):
            pass
        elif a in ("-t", "--target-directory") and i + 1 < len(args) and into is None:
            into, i = args[i + 1], i + 1
        elif a.startswith("--target-directory=") and into is None:
            into = a.partition("=")[2]
        else:
            return None
        i += 1
    if into is None:
        return (ops[:-1], ops[-1]) if len(ops) > 1 else None
    return (ops, into) if ops else None


class Shell:
    """Reads shell text the way the guard needs: who's being run, on what, from which folder."""

    def __init__(self, s: Settings, cwd: str | None, scripts: set | None = None, files_notes: bool = False):
        self.s, self.cwd = s, cwd
        self.files_notes = files_notes                               # only a command typed in the terminal may file a note (_filed_note)
        self.blocks: list[str] = []
        self.asks: list[str] = []
        self.scripts = scripts if scripts is not None else set()   # scripts this chat's file tool wrote, judged then
        self.wrote: set[str] = set()                                 # files this command writes (a judged script is no longer)
        self.removed: set[str] = set()                               # files it deletes, moves away or empties
        self.aliases: dict[str, str] = {}                            # alias NAME=VALUE seen so far in this command
        self.prose: set[tuple] = set()                               # lines of a note being written (cat/tee heredoc bodies): words, not commands
        self.hits: list[str] = []                                    # refusals about instructions files and the Lanes folder (always said first)
        self.unfollowed = False                                      # it met shell it can't read through (a variable as the program, a pipe into a shell ...)
        self.filed: set[str] = set()                                 # where notes filed earlier in this command land (a second one may not land there too)
        self.card_ticks: list[tuple[str, list[str]]] = []            # R162: (the card's text, the words) for each decision-edit asked

    def _refuse(self, word: str, **how) -> None:
        """Refuse a write to this word's path if it is an instructions file in a case folder or is in the Lanes folder."""
        why = _write_refusal(self.s, word, self.cwd, **how)
        if why and why not in self.hits:
            self.hits.append(why)
            self.blocks.insert(0, why)

    def _refuse_text(self, why: str) -> None:
        if why not in self.hits:
            self.hits.append(why)
            self.blocks.insert(0, why)

    def path(self, word: str) -> str | None:
        if not word or word.startswith("-"):
            return None
        w = _flatten_home(word, self.s.home)
        if w.startswith("/"):
            return _real(w) if not _wild(w) else os.path.normpath(w)
        if self.cwd is None:
            return None
        return _real(os.path.join(self.cwd, w)) if not _wild(w) else os.path.normpath(os.path.join(self.cwd, w))

    def run(self, text: str, depth: int = 0) -> None:
        if _dollar_quoted(text):          # Bash's $'...': read as the plain word the shell makes of it (co$'st-add' is cost-add)
            text = text if (read := _ansi_c_read(text)) is None else read
        flat = _flatten_home(text, self.s.home)
        self.flat = flat
        if depth == 0:
            self.whole = flat                     # the whole command line, kept for _run_script (does it name arepo or a .db?)
            self._run(text, flat, 0)
            # Shell the guard couldn't read through, in a call that names Arepo or a case database: it can't tell what runs, so it asks
            # (and with nobody to ask, refuses), never lets it by.
            if self.unfollowed and (re.search(r"\barepo\b|(?<![\w.-])(take-out|bring-back|taken-out|scrub-backups)(?![\w.-])", flat)
                                    or re.search(r"\bsqlite3?\b", flat) or any(os.path.basename(r) in flat for r in self.s.records() if r)):
                self.asks.append(_UNFOLLOWED)
        else:
            self._run(text, flat, depth)
            self.flat = flat

    def _run(self, text: str, flat: str, depth: int) -> None:
        if MAIL_SHELL.search(flat):
            self.blocks.append("Email goes out only from Andy: save it as a draft instead. Sending, replying and forwarding are blocked.")
        if HERMES_SETTINGS.search(flat):
            self.blocks.append("The AI can't change Hermes's own settings, hooks or skills. Andy does that in a build session.")
        if HERMES_UNGUARDED.search(flat):
            self.blocks.append("The AI can't start a Hermes run that answers its own approvals (-z or --yolo).")
        if PANERELAY.search(flat):
            self.asks.append(_PANERELAY)
        if AREPO_DB_SET.search(flat):
            self.blocks.append(_AREPO_DB_SET)
        word = self.s.locked_word(flat)
        if word:
            self.asks.append(_locked(word))
        if not _dollar_quoted(text):          # $( ), backquotes and <( ) run what is in them wherever they stand, in double quotes too
            for inner in _substitutions(text):
                if depth < MAX_DEPTH:
                    self.run(inner, depth + 1)
                else:
                    self.unfollowed = True
        if depth == 0:
            for m in HEREDOC.finditer(text):      # the body of a heredoc that only feeds a file's words to cat or tee is not commands
                start = text.rfind("\n", 0, m.start()) + 1
                opener = (text[start:m.start()] + m.group(0).partition("\n")[0]).strip().replace("<<-", " ").replace("<<", " ")
                if (_NOTE_OPENER.fullmatch(opener.replace("'", "").replace('"', ""))
                        and (m.group(1) or not ("$(" in m.group(3) or "`" in m.group(3)))):
                    for line in m.group(3).splitlines():
                        for words in _segments(line) or []:
                            self.prose.add(tuple(words))
        segs = None if _dollar_quoted(text) else _segments(text)
        if segs is None and not _dollar_quoted(text):     # a note's own words can't be split: judge the command without them
            plain = _data_heredocs_out(text)
            segs = _segments(plain) if plain != text else None
        if segs is None:      # unbalanced quotes, or Bash's $'...' quoting (R97): fall back to plain words
            self._coarse(flat)
            return
        for words in segs:
            self._one(_dup_redirects(words), flat, depth)

    def _coarse(self, flat: str) -> None:
        if _dollar_quoted(flat) and "arepo" in re.sub(r"[$'\"\\\s]", "", flat):
            # $'...' that doesn't close, in a call that may spell arepo in pieces: the verb can't be read, so it fails closed
            # (a lane that doesn't change the record is refused; anywhere else it asks, as for a verb worked out as it runs)
            if self.s.lane.locked:
                self.blocks.append(self.s.lane.refuses_record())
            self.asks.append(_AREPO_CLI)
        if re.search(r"\barepo\b", flat) and (any(re.search(rf"(?<![\w-]){re.escape(t)}(?![\w-])", flat) for t in TICKS)
                                              or re.search(r"(?<![\w-])taken-out(?![\w-])", flat) and "--show" in flat):
            self.asks.append(_AREPO_CLI)
        if re.search(r"\bsqlite3\b", flat) and (self.s.names_case(flat) or ".db" in flat):
            self.asks.append(_DATABASE)
        # Its words can't be split, so any '>' may be a real redirect and any word a file (R97). A write, delete or move
        # that may reach the case folder or the rules is refused: what it names, or where it runs, says whether it may.
        moved = re.search(r"(?<![\w-])(cd|pushd|popd)(?![\w-])", flat)
        if COARSE_CHANGE.search(flat) or ">" in COARSE_NO_FILE.sub("", flat):
            names = {w for g in re.findall(r"'([^']+)'|\"([^\"]+)\"", flat) for w in g if w}     # quotes can't be trusted:
            names |= set(re.findall(r"[^\s'\"\\;&|()<>`$=]+", flat))                         # each word, both ways
            rules = self.s.profile_dir or ""
            if (self.s.names_case(flat) or self.s.in_case(self.cwd) or "/.hermes/" in flat
                    or (rules and (rules in flat or _under(self.cwd or "", rules)))
                    or ((self.cwd is None or moved) and any(self.s.found_in_case(w) for w in names))):
                self.blocks.append(_UNREAD_QUOTES)
        if moved:
            self.cwd = None      # it went somewhere the guard can't read: from here on, the chat's folder is unknown

    def _one(self, words: list[str], flat: str, depth: int) -> None:
        # Redirections write to the word after them, whatever the command is. A sign in quotes is still its placeholder
        # here (PLAIN), so a quoted '>' isn't one; then every word is put back as the shell reads it.
        for i, w in enumerate(words[:-1]):
            if w in REDIRECTS or w.endswith(">") and set(w) <= set("&>|0123456789"):
                self._overwrite(_plain(words[i + 1]), "a redirect")
        words = [_plain(w) for i, w in enumerate(words) if not (w in REDIRECTS or (i and words[i - 1] in REDIRECTS))]
        prose = tuple(words) in self.prose          # a line of a note's own words: judged as before, but not read for wrappers
        bare = len(words)
        words, wrap = _strip_wrappers(words)
        if not words:
            return
        prog = os.path.basename(words[0])
        args = words[1:]
        if prog == "alias":
            for a in args:
                if "=" in a:
                    self.aliases[a.split("=", 1)[0]] = a.split("=", 1)[1]
            return
        if prog in self.aliases:                    # what the alias stands for, then what it was given: judged as well as, never instead
            if depth < MAX_DEPTH:                   # of, the command as written (the shell Hermes runs commands in ignores aliases)
                self._one(_split_words(self.aliases[prog]) + args, flat, depth + 1)
            else:
                self.unfollowed = True
        if not prose and (re.search(r"[$`]", words[0]) or re.search(r"\{[^{}]*,[^{}]*\}", words[0])):
            self.unfollowed = True                  # the program is worked out as it runs: a variable, a substitution, a brace expansion
        if prog in ("cd", "pushd"):
            target = next((a for a in args if not a.startswith("-")), None)
            self.cwd = self.path(target) if target else self.s.home
            return
        if prog == "popd":
            self.cwd = None
            return
        if prog in SHELLS and "-c" in args:
            i = args.index("-c")
            if i + 1 < len(args):
                if depth < MAX_DEPTH:
                    self.run(args[i + 1], depth + 1)
                else:
                    self.unfollowed = True
            return
        if prog in SHELLS:
            # bash -lc 'CMD' (letters bundled with c), bash <<< 'CMD': read what they are given, then go on as before (it still asks
            # about the script it can't read, so this only ever adds)
            bundled = next((k for k, a in enumerate(args) if re.fullmatch(r"-[A-Za-z]*c[A-Za-z]*", a)), None)
            given = args[bundled + 1] if bundled is not None and bundled + 1 < len(args) else None
            if "<<<" in args and args.index("<<<") + 1 < len(args):
                given = args[args.index("<<<") + 1]
            if given is not None and depth < MAX_DEPTH:
                self.run(given, depth + 1)
            elif given is not None or (bundled is None and _script_word(prog, words[0], args) is None):
                self.unfollowed = True              # a shell reading its commands from a pipe, or too deep to follow
        if prog == "eval":
            if depth < MAX_DEPTH:
                self.run(" ".join(args), depth + 1)
            else:
                self.unfollowed = True
            return
        if prog == "arepo" or (prog.startswith("python") and _module(args) in ("arepo", "arepo.cli")):
            self._arepo(args if prog == "arepo" else _module_rest(args)[1], wrap)
            return
        if prog.startswith("python") and self._arepo_module(args):
            self.asks.append(_AREPO_CODE)           # Arepo's own code run as a module (python -m arepo.plug, runpy ...): outside the plug
        if prog not in TEXT_ONLY and not prose:
            self._unknown_wrapper(words, wrap, depth)
        if prog.startswith("python") and "-c" in args and depth < MAX_DEPTH:
            i = args.index("-c")
            if i + 1 < len(args):
                self.asks += python_findings(self.s, args[i + 1], blocks=self.blocks)
            return
        script = _script_word(prog, words[0], args)
        if script is not None:
            given = args[args.index(script) + 1:] if script in args else args
            self._run_script(script, depth, given)
            return
        if SQL_TOOL.match(prog):
            if self._opens_case_db(args):
                self.asks.append(_DATABASE)
            return
        if prog in DESTROY or (prog == "gio" and args[:1] in (["trash"], ["remove"])):
            self._destroy(args, prog)
        elif prog == "mv":
            # A plain mv of a note into Notes/Archive is let through (see _filed_note); nothing wrapped, aliased or read as prose.
            filed = (self._filed_note(args) if self.files_notes and depth == 0 and "<<" not in self.whole and words[0] == "mv" and len(words) == bare and not wrap["xargs"] and not prose
                     and "mv" not in self.aliases else "no")
            if filed == "ok":
                self.asks.append(_NOTE_FILED)
            elif filed == "young":
                self.blocks.append(_NOTE_YOUNG)
            else:
                kept = self.blocks.count(_KEEP)
                files, t, _, _ = _copy_parts("mv", args)
                if t:                                                # mv -t FOLDER files...: every file named is moved
                    self._destroy(files, "mv")
                    self._lands(t, files, "mv")
                else:
                    self._destroy(files[:-1] if len(files) > 1 else files, "mv")
                    if len(files) > 1:
                        self._lands(files[-1], files[:-1], "mv")
                # A move refused from under Notes says how a note is filed: one more sentence after the refusal, never instead.
                if self.files_notes and self.blocks.count(_KEEP) > kept and any(_in_notes(self.s, self.path(f)) for f in (files if t else files[:-1] or files)):
                    for _ in range(self.blocks.count(_KEEP) - kept):
                        self.blocks[len(self.blocks) - 1 - self.blocks[::-1].index(_KEEP)] = _KEEP + " " + _NOTE_HOW
        elif prog in ("cp", "install", "ln", "rsync"):
            self._shortcut(prog, args)
            if prog == "install" and any(re.fullmatch(r"-[A-Za-z]*d[A-Za-z]*", a) or a == "--directory" for a in args):
                for f in _operands(args):            # install -d makes folders
                    self._refuse(f)
            # rsync's -t keeps times and takes no folder; for the others -t FOLDER, -tFOLDER, --target-directory FOLDER and
            # --target-directory=FOLDER all name where the files land (the outside review of 17 November 2026, finding 1).
            # Each program's own options decide which words are files: -f takes a value for rsync only, and letters can be
            # bundled (cp -vt FOLDER FILE). Claude's review of 17 November 2026, problem 1.
            files, t, letters, longs = _copy_parts(prog, args)
            if prog == "rsync" and any(a.startswith("--delete") or a == "--remove-source-files" for a in args):
                self._destroy(files, "rsync")
            sources, dest = (files, t) if t else (files[:-1], files[-1] if len(files) > 1 else None)
            if prog == "ln":                       # a link is made at its name even without -f
                for src in sources:
                    self._refuse(dest if dest else os.path.basename(src.rstrip("/")), into_name=os.path.basename(src.rstrip("/")))
            # ln replaces what is at the link's name with -f, and with -b (--backup), which moves the old file aside first.
            if dest and (prog != "ln" or letters & set("fb") or longs & {"--force", "--backup"}):
                whole = ((prog == "cp" and (letters & set("rRa") or longs & {"--recursive", "--archive"})) or
                         (prog == "rsync" and (letters & set("ra") or longs & {"--recursive", "--archive"})))
                # -T (--no-target-directory): the destination itself is where it lands, never a name inside it
                exact = prog != "rsync" and not t and ("T" in letters or "--no-target-directory" in longs)
                self._lands(dest, sources, prog, whole=bool(whole), exact=exact)
        elif prog == "link":
            self._shortcut(prog, args)
            if len(args) > 1:
                self._refuse(args[-1])
        elif prog in ("perl", "ruby", "node", "php", "lua") and any(a in ("-e", "-E", "-r", "--eval") for a in args):
            if self.s.names_case(self.flat):
                if re.search(r"\b(unlink|unlinkSync|rmSync|rmdirSync|rmtree|remove|rename|renameSync|delete|truncate)\b", self.flat):
                    self.blocks.append(_KEEP)
                elif re.search(r"\b(open|writeFile|writeFileSync|File\.write|file_put_contents|copy)\b", self.flat):
                    self.asks.append(_SCRIPT_WRITES)
        elif prog == "tee":
            for f in _operands(args):
                self._overwrite(f, "tee")
        elif prog in ("touch", "mkdir"):
            for f in _operands(args):
                self._refuse(f)
            self.wrote |= {q for q in (self.path(f) for f in _operands(args)) if q}
        elif prog == "dd":
            for a in args:
                if a.startswith("of="):
                    self._overwrite(a[3:], "dd")
        elif prog in ("sed", "perl") and any(re.fullmatch(r"-[a-zA-Z]*i.*|--in-place.*", a) for a in args):
            ops = _operands(args)
            for f in (ops[1:] if prog == "sed" and not any(a in ("-e", "-f") for a in args) else ops):
                self._refuse(f)
            self.wrote |= {q for q in (self.path(o) for o in ops) if q}
            self._destroy(ops[1:] if prog == "sed" and not any(a in ("-e", "-f") for a in args) else ops, prog + " -i")
        elif prog == "find":
            starts = []
            for a in args:
                if a.startswith(("-", "(", "!")):
                    break
                starts.append(a)
            joined = " ".join(args)
            if "-delete" in args or re.search(r"-(exec|execdir|ok|okdir)\s+\S*(rm|mv|shred|unlink|truncate)\b", joined):
                self._destroy(starts or ["."], "find")
            # What -exec runs is read as the same command typed on its own ({} standing for each place searched); only its
            # refusals about instructions files and the Lanes folder are taken.
            for k, a in enumerate(args):
                if a in ("-exec", "-execdir", "-ok", "-okdir"):
                    end = next((j for j in range(k + 1, len(args)) if args[j] in (";", "\\;", "+")), len(args))
                    for place in starts or ["."]:
                        sub = Shell(self.s, self.cwd, self.scripts)
                        if depth < MAX_DEPTH:
                            sub._one([w.replace("{}", place) for w in args[k + 1:end]], flat, depth + 1)
                        for why in sub.hits:
                            self._refuse_text(why)
        elif prog in ("unzip",) and "-o" in args:
            d = next((args[i + 1] for i, a in enumerate(args[:-1]) if a == "-d"), ".")
            self._overwrite_dir(d, "unzip -o")
        elif prog in ("tar", "bsdtar") and any("--remove-files" == a for a in args):
            self._destroy(_operands(args), "tar")
        elif prog in ("tar", "bsdtar") and _tar_extracts(args):
            d = next((args[i + 1] for i, a in enumerate(args[:-1]) if a in ("-C", "--directory")), None)
            d = d or next((a.split("=", 1)[1] for a in args if a.startswith("--directory=")), ".")
            self._overwrite_dir(d, "tar")
        elif prog in ("7z", "7za", "7zz") and args[:1] and args[0] in ("x", "e"):
            d = next((a[2:] for a in args if a.startswith("-o") and len(a) > 2), ".")
            self._overwrite_dir(d, prog)
        elif prog == "git" and args[:1] and args[0] in ("clean", "rm", "mv", "reset", "checkout", "restore", "stash"):
            here = self.cwd if "-C" not in args else self.path(args[args.index("-C") + 1])
            if self.s.in_case(here or ""):
                self.blocks.append(_KEEP)
        elif prog in ("vi", "vim", "nvim", "nano", "emacs", "ed", "ex"):
            for f in _operands(args):
                p = self.path(f)
                if p and self.s.in_case(p) and os.path.exists(p):
                    self.blocks.append(_KEEP)
        elif prog == "qpdf" and "--replace-input" in args:
            self._destroy(_operands(args), "qpdf --replace-input")
        # Programs that write to a file named in the plain arguments, not after an option (the outside review's C2).
        ops = _operands(args)
        if prog in LAST_IS_OUTPUT and len(ops) > 1 and ops[-1] != "-":
            self._overwrite(ops[-1], prog)
        elif prog == "pdftotext" and len(ops) == 1 and ops[0].lower().endswith(".pdf"):
            self._overwrite(ops[0][:-4] + ".txt", prog)      # with no output named, it writes the .txt beside the PDF
        elif prog == "tesseract" and len(ops) > 1 and ops[1] not in ("-", "stdout"):
            self._overwrite(ops[1] + ".txt", prog)
        elif prog in ("soffice", "libreoffice", "lowriter", "localc") and "--convert-to" in args:
            fmt = args[args.index("--convert-to") + 1].split(":")[0] if args.index("--convert-to") + 1 < len(args) else ""
            out_dir = next((args[i + 1] for i, a in enumerate(args[:-1]) if a == "--outdir"), ".")
            for f in ops:
                if fmt and f != fmt and "." in os.path.basename(f):
                    self._overwrite(os.path.join(out_dir, os.path.splitext(os.path.basename(f))[0] + "." + fmt), prog)
        # Whatever the program, an output named by an option is a file it writes.
        for i, a in enumerate(args):
            if a in ("-o", "--output", "-O", "--outfile", "--out", "--output-document") and i + 1 < len(args) \
                    and not (prog == "unzip" or args[i + 1].startswith("-")):
                self._overwrite(args[i + 1], f"{prog} {a}")
            elif re.match(r"(--output|--outfile|--out|-sOutputFile|--output-document)=", a):
                self._overwrite(a.split("=", 1)[1], prog)
            elif prog == "pdftk" and a == "output" and i + 1 < len(args):
                self._overwrite(args[i + 1], "pdftk output")

    def _opens_case_db(self, args: list[str]) -> bool:
        """Does a database program's call open a case database? The same whichever way the file is named: the full path, a
        relative path, a glob, a name after a cd, a file: address, or a file named inside the SQL (attach, .open, .read ...). When
        the working folder is unknown, a relative name is looked for in every case folder (found_in_case); a name worked out as it
        runs (a variable, a substitution, braces) can't be placed, so it counts (never waved through)."""
        if self.s.names_case(" ".join(args)):
            return True
        words: list[str] = []
        for a in args:
            if a.startswith("-"):
                continue
            words.append(a)
            words += re.findall(r"[^\s'\";,()=]+\.(?:db|sqlite3?|db3|s3db)\b[^\s'\";,()]*", a, re.I)    # a file named inside the SQL
        for w in words:
            if re.match(r"file:", w, re.I):                    # a file: address: the file, without its ?mode=ro
                w = re.sub(r"^file:(//)?", "", w, flags=re.I).split("?", 1)[0]
            if not w or w == ":memory:":
                continue
            if re.search(r"[$`{]", w) and not re.search(r"\s", w):
                return True                           # which file it is is worked out as it runs
            p = self.path(w)
            if p is not None:
                if self.s.is_case_db(p) or (_wild(w) and self.s.in_case(os.path.dirname(p))):
                    return True
            elif self.cwd is None and not w.startswith(("/", "~")) and self.s.found_in_case(w):
                return True                           # the folder it runs in is unknown: is the name a case file anywhere?
        return False

    @staticmethod
    def _arepo_module(args: list[str]) -> bool:
        mod, after = _module_rest(args)
        return bool(mod) and (mod.split(".")[0] == "arepo" or (mod == "runpy" and any(re.match(r"arepo\b", a) for a in after)))

    def _arepo(self, rest: list[str], wrap: dict) -> None:
        """An arepo command, the words after `arepo` (or after `python -m arepo`). wrap says whether xargs stands in front of it, so
        that its sub-command or flags may come from its input; a word worked out as it runs (a variable, a substitution, xargs's
        {}) may be anything."""
        keep, k = [], 0
        while k < len(rest):                        # `<<< text` and `< file` feed the command; they aren't its words
            if rest[k] in INPUT_REDIRECTS and k + 1 < len(rest):
                k += 2
            else:
                keep.append(rest[k])
                k += 1
        rest = keep

        def moving(w: str) -> bool:
            return bool(re.search(r"[$`{]", w)) or bool(wrap["repl"] and wrap["repl"] in w)
        sub = _subcommand(rest)
        shows = any(w == "--show" or w.startswith("--show=") for w in rest)
        unknown = (sub is None and wrap["xargs"]) or (sub is not None and (moving(sub) or any(c in sub for c in "*?[")))
        if sub == "taken-out" and not shows and (wrap["xargs"] or any(moving(w) for w in rest)):
            shows = True                            # --show may be what it is fed or what the variable holds
        if sub == "taken-out" and shows:          # R101: --show prints a hidden thing's words, so it is asked
            sub = "taken-out --show"
        if sub == "take-out" and any(w == "--erase" or w.startswith("--erase=") for w in rest):
            sub = "take-out --erase"                # R101 erase: its own card, for good
        if self.s.lane.locked:                      # a lane that doesn't change the record: the verb's class decides first
            self.blocks[:0] = _lane_verb(self.s.lane, None if sub is None and not wrap["xargs"] else sub, unknown, rest)
        elif self.s.lane.judges_tables:             # the record lane: not locked for the record, but not the owner of three of the tables
            self.blocks[:0] = _table_verb(self.s.lane, sub, unknown)
        if unknown:
            other = self._other_record(rest)
            if other:
                self.blocks.append(other)
            else:
                self.asks.append(_AREPO_CLI)        # the sub-command isn't in the words: it may be any of them
        elif sub in TICKS or sub in ("taken-out --show", "take-out --erase"):
            other = self._other_record(rest)
            if other:
                self.blocks.append(other)
            else:
                card = _erase_card(rest) if sub == "take-out --erase" else _scrub_card(rest) if sub == "scrub-backups" else _tick(sub, rest)
                self.asks.append(card)
                if sub == "decision-edit" and not wrap["xargs"] and not any(moving(w) for w in rest):
                    self.card_ticks.append((card, list(rest)))
        elif sub == "authority-check" and self._owner_named(rest, wrap):
            other = self._other_record(rest)         # P10: a check recorded as Andy's is his word: his card
            if other:
                self.blocks.append(other)
            else:
                self.asks.append(_tick(sub, rest))
        elif sub not in AREPO_READS:
            # Anything else that writes goes only into the record the plug reads too (the outside review's C3).
            other = self._other_record(rest, strict=False)
            if other:
                self.blocks.append(other)

    def _owner_named(self, rest: list[str], wrap: dict) -> bool:
        """Does this command record something under the person's own name (--who)? A value worked out as it runs, or words an xargs
        feeds with no --who of its own, may be his name: asked."""
        values, k = [], 0
        while k < len(rest):
            w = rest[k]
            if w == "--":
                break
            if w == "--who" and k + 1 < len(rest):
                values.append(rest[k + 1])
                k += 1
            elif w.startswith("--who="):
                values.append(w[len("--who="):])
            k += 1
        if not values:
            return bool(wrap["xargs"])
        return any(self.s.names_owner(v) or bool(re.search(r"[$`{]", v)) or bool(wrap["repl"] and wrap["repl"] in v) for v in values)

    def _unknown_wrapper(self, words: list[str], wrap: dict, depth: int) -> None:
        """A program the guard doesn't know, run with arepo in its words (find -exec, parallel, watch, uv run, su -c, script -c ...), or
        with a command line quoted in them. It can't follow each program's own way of running things, so it reads the words: arepo
        and a sub-command after it is judged as the same command bare would be; a quoted command line naming arepo is read as shell;
        a program handed a take-out or bring-back as its first word, in a call that names arepo, is asked about."""
        for w in words:
            if re.search(r"\s", w) and re.search(r"\barepo\b", w):
                if depth < MAX_DEPTH:
                    self.run(w, depth + 1)
                else:
                    self.unfollowed = True
        at = next((i for i, w in enumerate(words) if i and os.path.basename(w) == "arepo"), None)
        if at is not None:
            rest = words[at + 1:]
            sub = _subcommand(rest)
            runs_it = os.path.basename(words[0]) == "parallel" or words[at - 1] in ("-exec", "-execdir", "-ok", "-okdir")
            if (sub in TICKS or sub == "taken-out" or any(w == "--show" or w.startswith("--show=") for w in rest)
                    or self.s.lane.locked      # in a lane that doesn't change the record, every verb is judged by its class
                    or sub == "authority-check"                                  # P10: whose name it is recorded under
                    or (self.s.lane.kind == "record" and sub in TABLE_OF_VERB)   # the record lane owns only the docket
                    or (runs_it and (sub is None or re.search(r"[$`{]", sub)))):
                self._arepo(rest, {"xargs": True, "repl": None})       # what it is run with may be changed by the wrapper, so read as fed
        elif len(words) > 1 and words[1] in ("take-out", "bring-back", "scrub-backups"):
            self.unfollowed = True

    def _clean(self, word: str) -> str | None:
        """The absolute, normalised path a literal word names from the working folder, or None: not literal, working folder unknown,
        or a link anywhere along it (so what the word names and where the system would go can't differ)."""
        if not word or _NOT_LITERAL.search(word) or "\n" in word:
            return None
        if word.startswith("/"):
            full = word
        elif self.cwd is None:
            return None
        else:
            full = os.path.join(self.cwd, word)
        flat = os.path.normpath(full)
        return flat if os.path.realpath(full) == flat else None

    def _filed_note(self, args: list[str]) -> str:
        """Is this `mv` the one move that is let through: "ok", or "young" (an Outbox note under five minutes old, otherwise
        eligible), or "no" (today's answer stands)?"""
        parts = _plain_mv(args)
        if parts is None:
            return "no"
        sources, dest = parts
        archive_word = dest
        dest_abs = self._clean(dest)
        if dest_abs is None or dest.startswith("-"):
            return "no"
        folder_form = dest.endswith("/") or dest_abs == os.path.join(os.path.dirname(os.path.dirname(dest_abs)), NOTES_FOLDER, NOTES_ARCHIVE)
        if folder_form:
            archive = dest_abs
        elif len(sources) == 1 and not any(a in ("-t", "--target-directory") or a.startswith("--target-directory=") for a in args):
            archive = os.path.dirname(dest_abs)
        else:
            return "no"
        case = os.path.dirname(os.path.dirname(archive))
        if (os.path.basename(archive) != NOTES_ARCHIVE or os.path.basename(os.path.dirname(archive)) != NOTES_FOLDER
                or not _is_case_folder(self.s, case)):
            return "no"
        for d in (os.path.join(case, NOTES_FOLDER, k) for k in (*NOTES_FROM, NOTES_ARCHIVE)):
            if os.path.islink(d) or not os.path.isdir(d) or os.path.realpath(d) != d:
                return "no"
        lands: list[str] = []
        young = False
        for word in sources:
            src = self._clean(word)
            if src is None or word.startswith("-") or os.path.dirname(src) not in (os.path.join(case, NOTES_FOLDER, k) for k in NOTES_FROM):
                return "no"
            try:
                st = os.lstat(src)
            except OSError:
                return "no"
            if not stat.S_ISREG(st.st_mode):                  # a folder, a link, anything but a plain file
                return "no"
            name = os.path.basename(src)
            if folder_form:
                land = os.path.join(archive, name)
            else:
                land = dest_abs
                stem, ext = os.path.splitext(name)
                if os.path.basename(land) not in (name, stem + "_note" + ext):
                    return "no"
            if land in lands or land in self.wrote or land in self.filed or os.path.lexists(land):
                return "no"
            lands.append(land)
            if os.path.basename(os.path.dirname(src)) == "Outbox" and time.time() - st.st_mtime < OUTBOX_MIN_AGE_SECONDS:
                young = True
        if not lands:
            return "no"
        if young:
            return "young"
        self.filed.update(lands)
        return "ok"

    def _destroy(self, operands: list[str], verb: str) -> None:
        if not operands:   # fed by xargs or a pipe: judge by where it runs and what the line names
            if self.s.in_case(self.cwd or "") or self.s.names_case(getattr(self, "flat", "")):
                self.blocks.append(_KEEP)
            return
        for f in operands:
            self._refuse(f, instructions=False)          # a move or delete out of the Lanes folder
            p = self.path(f)
            if p is not None:
                self.removed.add(p)
            if p is None:
                # Working folder unknown (a chat's terminal can start inside the case folder): a name
                # that exists in a case folder is treated as that file.
                if self.cwd is None and (self.s.found_in_case(f) or self.s.names_case(" ".join(operands))):
                    self.blocks.append(_KEEP)
                    return
                continue
            if self.s.in_case(p) or (_wild(f) and self.s.names_case(f)):
                self.blocks.append(_KEEP)
                return

    def _run_script(self, word: str, depth: int, given: list[str] | None = None) -> None:
        """A script file run from the terminal is judged by its words, like code given inline: read from disk when it's
        in a case folder; trusted when it's one of the profile's own (the AI can't change those); remembered when this
        chat's file tool wrote it (judged then). Anything else the guard hasn't read, so it asks."""
        p = self.path(word)
        if p is not None and (self.s.is_control(p) or p in self.scripts):
            return
        if p is not None and self.s.in_case(p) and os.path.isfile(p):
            try:
                with open(p, encoding="utf-8", errors="replace") as f:
                    code = f.read(SCRIPT_READ + 1)
            except OSError:
                code = None
            if code is not None and len(code) > SCRIPT_READ:
                code = None                  # too long to read whole: judged as unread, never by its first part (C2)
            if code is not None:
                given = list(given or [])
                if _is_python(p, code):
                    # What it's given counts as part of its words: a script told which file to work on (C2).
                    self.asks += python_findings(self.s, code + "\n_given_on_the_command_line = " + repr(given), self.blocks, cwd=self.cwd)
                elif depth < MAX_DEPTH:
                    self.run(_with_args(code, given), depth + 1)
                else:
                    self.unfollowed = True
                return
        # The guard can't read this script. It asks only when the command line or the script's path names Arepo or a .db file;
        # otherwise it is ordinary work in the case folder (_CASE_FOLDER_WORK: let through, logged).
        seen_text = " ".join([word, *(given or []), self.flat, getattr(self, "whole", "")])
        too_long = False
        if p is not None and os.path.isfile(p):         # the file's own words, read here only to see whether it names Arepo or a database
            try:
                with open(p, encoding="utf-8", errors="replace") as f:
                    body = f.read(SCRIPT_READ + 1)
                seen_text += " " + body
                too_long = len(body) > SCRIPT_READ          # can't be read whole, so it can't be cleared: the card stays
            except OSError:
                pass
        names_record = too_long or re.search(r"(?i)arepo|\.db\b|\.sqlite3?\b", seen_text) or any(
            os.path.basename(r) in seen_text for r in self.s.records() if r)
        self.asks.append(_SCRIPT_UNREAD if names_record else _SCRIPT_UNREAD_PLAIN)

    def _overwrite(self, word: str, how: str) -> None:
        self._refuse(word)
        p = self.path(word)
        if p is not None:
            self.wrote.add(p)
        if p is None and self.cwd is None and self.s.found_in_case(word):
            self.blocks.append(_KEEP)
            return
        if p is None or not self.s.in_case(p):
            return
        if _wild(word) or "$" in word or "`" in word:
            self.asks.append(_unseen(how))
        elif os.path.isdir(p):
            return
        elif os.path.exists(p):
            self.blocks.append(_KEEP)

    def _lands(self, dest: str, sources: list[str], how: str, whole: bool = False, exact: bool = False) -> None:
        """Files copied or moved to dest: into a case folder each keeps its own name, so each namesake there is judged.
        whole: a copy of whole folders (cp -r, rsync -a). One that lands on a folder already in the case folder, with files
        in it, would write over any namesake inside, which can't be seen from here: refused (Claude's review of
        17 November 2026, problem 2). exact: -T was given, so dest itself is where it lands (his second review, problem 9)."""
        d = self.path(dest)
        if d and os.path.isdir(d) and self.s.in_case(d):
            for src in sources:
                name = os.path.basename(src.rstrip("/"))
                onto_itself = exact or name in ("", ".") or (how == "rsync" and src.endswith("/"))    # the folder's contents land in dest
                land = d if onto_itself else os.path.join(d, name)
                self._refuse(land)
                if whole and os.path.isdir(land) and _holds_files(land):
                    self.blocks.append(_ONTO_FOLDER)
                elif not onto_itself:
                    self._overwrite(land, how)
        else:
            self._overwrite(dest, how)

    def _other_record(self, args: list[str], strict: bool = True) -> str | None:
        """A command that changes a record runs only on the record the plug reads. Why not, or None. Not strict: when the
        guard can't tell which record the plug reads, it lets the command by (a tick is refused instead)."""
        plug, box = self.s.records()
        if plug is None:
            return _NO_PLUG if strict else None
        if len(_db_flags(args)) > 1:
            return ("This names --db more than once, and arepo opens the last one named. Name the record once, or "
                    "leave --db out (the box's arepo opens the record Hermes reads).")
        named = _db_flag(args)
        if named is not None:
            target = self.path(named)
            if target is None:      # a bare name, from a folder the guard can't see: it must be the plug's file
                target = plug if os.path.basename(named) == os.path.basename(plug) else named
        else:
            target = box or (_real(os.environ["AREPO_DB"]) if os.environ.get("AREPO_DB") else None)
            if target is None:
                return None         # arepo stops by itself and asks which database
            if target != plug:
                return (f"The box's arepo would open {os.path.basename(target)}, but the record Hermes reads is "
                        f"{os.path.basename(plug)}. No tick can go through until the profile is fixed: tell Andy "
                        "it needs a build session.")
        if target != plug:
            return (f"This would change {os.path.basename(named)}, but the record Hermes reads is "
                    f"{os.path.basename(plug)}. A tick goes only into that record: leave --db out (the box's "
                    "arepo opens it) or name that file. Anything done to another database is a build-session job.")
        return None

    def _overwrite_dir(self, word: str, how: str) -> None:
        p = self.path(word)
        if (p and self.s.in_case(p)) or (p is None and self.cwd is None):
            self.asks.append(f"This unpacks into {'the case folder' if p else 'a folder the guard can’t see, which may be the case folder'} "
                             f"({how}) and may save over files already there. Deny, and tell Hermes to unpack into a new folder.")

    def _shortcut(self, prog: str, args: list[str]) -> None:
        """ln, link, cp -s and cp -l make shortcuts. One that may lead into a case folder is refused (R99, see _SHORTCUT)."""
        parts = _link_parts(prog, args)
        if parts is None:
            return
        ops, into, symbolic, relative, no_dir = parts
        if into is not None:
            targets, folders = ops, [self.path(into)]
        elif len(ops) == 1:
            targets, folders = ops, [self.cwd]                  # the link is made in the working folder
        else:
            where = self.path(ops[-1]) if ops else None         # the link itself, or the folder it goes in
            targets = ops[:-1]
            folders = [] if where is None else [os.path.dirname(where)] if no_dir else [where, os.path.dirname(where)]
        homes = folders if symbolic and not relative else [self.cwd]
        if any(_shortcut_leads_into_case(self.s, t, homes) for t in targets):
            self.blocks.append(_SHORTCUT)


_NO_PLUG = ("The guard can't tell which record the plug reads (the profile's config.yaml: mcp_servers → arepo → "
            "--db), so no tick can go through. Tell Andy it needs a build session.")
AREPO_DB_SET = re.compile(r"\bAREPO_DB['\"]?\s*\]?\s*\+?=(?!=)|['\"]AREPO_DB['\"]\s*:|\b(putenv|setdefault)\(\s*['\"]AREPO_DB")
_AREPO_DB_SET = ("Which database arepo opens is set by the profile (the box's AREPO_DB); a command can't point "
                 "it anywhere else. Leave AREPO_DB alone.")

_KEEP = ("Nothing in the case folder is deleted, moved or overwritten. Save your work as a new file "
         "(a new name, or a new version in the drafts lane) instead.")

_ONTO_FOLDER = ("This copies a whole folder onto a folder that is already in the case folder, which would save over any file "
                "of the same name inside it. Nothing in the case folder is overwritten: copy it into a new folder instead.")

# Hermes's patch tool, in its other mode, names its files in the patch text (tools/patch_parser.py). Read a little more
# loosely than Hermes reads them (any case, spaces before the stars), so nothing it would act on goes unjudged.
_V4A_ONE = re.compile(r"(?im)^[ \t]*\*\*\*\s*(Update|Add|Delete)\s+File:\s*(.+)$")
_V4A_MOVE = re.compile(r"(?im)^[ \t]*\*\*\*\s*Move\s+File:\s*(.+?)\s*->\s*(.+)$")
_SHORT = ("Give the file tools the full path, starting with / (a path starting with ~ means the box's own home, and $HOME "
          "isn't expanded). A short path lands in whatever folder the chat's terminal last went to, and the guard can't "
          "be sure which folder that is.")

# The cards. Andy answers them on his own, so each says in whole sentences what the call does and which
# button fits. A card for anything that changes the record carries one of RECORD_WORDS: with nobody there
# to ask, those calls are refused instead (see decide()).
RECORD_WORDS = ("case record", "case database", "Arepo's own code")
_IF_ASKED = "Allow once only if you asked for exactly this; otherwise Deny."
_NEW_FILES = "If you asked for new files, Allow once. If you're not sure, Deny and tell Hermes to name each file plainly."
_NEVER = " Never press Always allow or Skip all."
_PANERELAY = ("This uses your logged-in Chrome through PaneRelay. "
              "Allow once if you asked Hermes to use a site you're signed in to; otherwise Deny.")
_AREPO_CLI = "This may change the case record through Arepo's command line. " + _IF_ASKED
_UNFOLLOWED = ("This runs something the guard can't read through (a variable or an alias standing in for the program, a pipe into a shell, "
               "wrappers nested too deep), and the call names Arepo or a case database, so it may change the case record through "
               "Arepo's command line. " + _IF_ASKED)
_DATABASE = "This opens a case database directly, outside Arepo, where its checks don't apply. " + _IF_ASKED
_AREPO_CODE = "This runs Arepo's own code directly, outside the plug, where its checks don't apply. " + _IF_ASKED
_PY_UNSEEN = ("This code saves into the case folder under names it works out as it runs, so the guard can't "
              "check they're new. " + _NEW_FILES)
_PY_COMMANDS = "This code runs commands on the case folder that the guard can't read. " + _IF_ASKED
_SCRIPT_WRITES = "This one-line script writes into the case folder, and the guard can't check the file names. " + _NEW_FILES


def _case_folder_work(reason: str) -> bool:
    """Is this card only the worry that work in the case folder can't be checked (names worked out as it runs, a script or
    commands the guard can't read, nothing naming the case record)? Andy's rule, 23 November 2026: that is ordinary work, so
    it goes through with no card, and a line in the log says what went through (answer "let"). A card about the case record,
    Arepo, a database, PaneRelay, skills, or an unpack that may overwrite is never in this family."""
    return reason.endswith(_NEW_FILES) or reason in (_PY_COMMANDS, _SCRIPT_UNREAD_PLAIN, _SKILL_SAVE, _NOTE_FILED)


_SCHEDULE = "This creates or changes one of Hermes's scheduled jobs. " + _IF_ASKED
_SKILL = "This changes one of Hermes's skills. " + _IF_ASKED
_SKILL_SAVE = "This saves a skill (create, patch or write_file), which nothing in the case record depends on, so it needs no card."
_SKILL_SAVES = frozenset({"create", "patch", "write_file"})


def _skill_only_saves(args: dict) -> bool:
    """Is every operation in a skill_manage call a save? Read from both shapes: a top-level `action`, and an `operations`
    list whose items each have `action`. Anything unreadable, empty or not a save (delete, remove_file, edit ...) is no."""
    actions = []
    ops = args.get("operations")
    if ops is not None:
        if not isinstance(ops, (list, tuple)) or not ops:
            return False
        actions += [o.get("action") if isinstance(o, dict) else None for o in ops]
    if ops is None or args.get("action") is not None:
        actions.append(args.get("action"))
    return bool(actions) and all(isinstance(a, str) and a.strip().lower() in _SKILL_SAVES for a in actions)


# Andy's rules, 11 November 2026: nothing leaves his sight without his yes, and nothing is recorded as his without it.
# These commands are the only way something is taken out of play, or recorded as his (Arepo's plug refuses both), so
# their card says so. Taking a thing off a front is his too (take-off; and draft-edit or draft-file moving a draft to
# another front).
OUT_OF_PLAY = frozenset({"note-edit", "note-merge", "front-edit", "evidence-edit", "ruling-edit", "decision-edit", "take-off",
                         "draft-edit", "draft-file", "answer",
                         "docket-edit", "discovery-edit", "authority-edit", "cost-edit", "authority-unuse"})      # the four tables
AS_YOURS = frozenset({"mark-read", "mark-resolve", "ruling-add", "ruling-edit", "decision-edit", "draft-add", "draft-file",
                      "draft-edit", "drafts-seed", "answer",
                      "discovery-edit", "cost-edit",     # a served mark with no proof page; a cost's status
                      "authority-check"})                # a check recorded under the person's name (P10); asked only when --who names him
_AS_YOURS_BODY = ("This would record an authority as checked under your name (the plug's check_authority, in the case record). Nothing is "
                  "recorded as yours without your yes. Allow once only if you read it and checked it yourself, and Hermes showed you the "
                  "authority's actual words (check the call at the end); otherwise Deny, and tell Hermes to record the check under its own name.")


def _as_yours_check(authority_id=None) -> str:
    """The card for an authority check recorded under Andy's name: what is being checked, in plain words, first."""
    one = _plain_id(authority_id)
    return _opens(f"Record authority {one} as checked by you?" if one else "Record an authority as checked by you?") + _AS_YOURS_BODY


_ERASE_VALUES = frozenset({"--who", "--why", "--preview", "--db"})


def _erase_card(rest: list) -> str:
    """R101 erase: the card for `arepo take-out ... --erase`. It names the numbers and each original file the call names with
    --and-originals, so the person sees exactly what goes. The words 'case record' make it refused when nobody would be asked."""
    ids, originals, mode, skip = [], [], None, False
    for w in rest[rest.index("take-out") + 1:]:
        if skip:
            skip = False
        elif w in _ERASE_VALUES:
            skip, mode = True, None
        elif w == "--and-originals":
            mode = "originals"
        elif w.startswith("--"):
            mode = None
        elif mode == "originals":
            originals.append(w)
        else:
            ids.append(w)
    what = ", ".join(ids) if ids else "what the call names"
    text = (f"This would erase {what} from the case record for good: their words and Arepo's copies of their files are deleted and can't be "
            "brought back; the log keeps only a line saying what kind of thing was erased, when and why.")
    if originals:
        text += (" It would also delete your own original files, named in the call: " + ", ".join(originals) + ".")
    else:
        text += " Your own original files are left alone: the call names none."
    return text + (" Allow once only if Hermes showed you the preview and you said yes to exactly this (check the call at the end); "
                   "otherwise Deny.")


_SCRUB_VALUES = frozenset({"--who", "--why", "--preview", "--db"})


def _scrub_card(rest: list) -> str:
    """R101 scrub: the card for `arepo scrub-backups ...`. It names the numbers, the backup files and the older records the call names,
    so the person sees exactly what is rewritten. The words 'case record' make it refused when nobody would be asked."""
    ids, backups, records, mode, skip = [], [], [], None, False
    for w in rest[rest.index("scrub-backups") + 1:] if "scrub-backups" in rest else rest:
        if skip:
            skip = False
        elif w in _SCRUB_VALUES:
            skip, mode = True, None
        elif w == "--taken-out":
            mode = "ids"
        elif w == "--backup":
            mode = "backups"
        elif w == "--also-record":
            mode = "records"
        elif w.startswith("--"):
            mode = None
        elif mode == "ids":
            ids.append(w)
        elif mode == "backups":
            backups.append(w)
        elif mode == "records":
            records.append(w)
    what = ", ".join(ids) if ids else "what the call names"
    text = (f"This would rewrite the case record's older backups for good so that they no longer hold {what} (already erased from the live record): "
            "each backup that holds them is unpacked, they are removed from it, and it is packed again and put in its place. That can't be undone: "
            "the old copy of each backup it rewrites is gone, and the log gets a line with each backup's old and new fingerprint.")
    text += (" The call names these backup files: " + ", ".join(backups) + ".") if backups else " The call names no file, so it covers every backup that holds them."
    text += " A backup at an earlier format is first brought up to the current format as part of the scrub, and the older Arepo can no longer open it afterwards."
    bring = "--bring-up-older-records" in rest
    if records and bring:
        text += (" It would also rewrite these older records kept beside the live one: " + ", ".join(records) + ", and, because the call says "
                 "--bring-up-older-records, bring any of them that is at an earlier format up to the current format (the older Arepo can no longer open that record file).")
    elif records:
        text += (" It would also rewrite these older records kept beside the live one: " + ", ".join(records) + "; one at an earlier format is refused "
                 "(without --bring-up-older-records).")
    else:
        text += " It names no older record: those are left alone."
    return text + (" Allow once only if Hermes showed you the preview and you said yes to exactly this (check the call at the end); "
                   "otherwise Deny.")


# Ids as the record writes them: P12, N40, DOC0024, HILL002678, and a proposal's own id, PR- and a run of hex (PR-48acf964ac).
_ID_WORD = re.compile(r"^(?:[A-Za-z]{1,8}-?\d+[A-Za-z]?|[A-Za-z]{1,4}-[0-9a-fA-F]{6,16})$")


def _plain_id(word) -> str | None:
    """An id as the call gives it (P12, PR-12, N40, DOC0024), or None when it isn't one that can be read."""
    w = str(word or "").strip().strip("'\"")
    return w if _ID_WORD.match(w) else None


def _ids_in(rest: list[str] | None) -> list[str]:
    """The ids a command names: its plain operands that look like ids. A word right after an option is that option's value, not an id."""
    found, skip = [], False
    for w in rest or []:
        if skip:
            skip = False
        elif w.startswith("-"):
            skip = "=" not in w
        elif (i := _plain_id(w)) and i not in found:
            found.append(i)
    return found


def _opt(rest: list[str] | None, name: str) -> str | None:
    rest = rest or []
    for k, w in enumerate(rest):
        if w == name and k + 1 < len(rest) and not rest[k + 1].startswith("-"):
            return rest[k + 1].strip("'\"")
        if w.startswith(name + "="):
            return w.split("=", 1)[1].strip("'\"")
    return None


def _opens(question: str) -> str:
    """The first words of a card that changes the case record: what is being asked, then what to press (Andy, 23 November 2026)."""
    return f"{question} Allow once if that is what you said; otherwise Deny. "


def _tick_question(sub: str, rest: list[str] | None) -> str:
    ids = _ids_in(rest)
    what = ", ".join(ids)
    if sub == "answer":
        listed = _opt(rest, "--list")
        yes, no = _opt(rest, "--yes"), _opt(rest, "--no")
        if listed and not re.search(r"[$`{*?]", listed + (yes or "") + (no or "")):
            said = ", ".join(x for x in ((f"yes to {yes}" if yes else ""), (f"no to {no}" if no else "")) if x)
            return f"Record your answers on list {os.path.basename(listed)}" + (f": {said}?" if said else "?")
        return "Record your answers on a waiting list?"
    if sub == "accept":
        return f"Tick {what} into the case record?" if ids else "Tick a proposal into the case record?"
    if sub == "reject":
        return f"Reject {what}?" if ids else "Reject a proposal?"
    if sub == "settle":
        return f"Settle {what} as your own account?" if len(ids) == 1 else "Settle an account as your own?"
    if sub == "confirm":
        return f"Confirm {what} as the right file?" if ids else "Confirm documents as the right files?"
    if sub == "authority-check":
        return f"Record authority {ids[0]} as checked by you?" if len(ids) == 1 else "Record an authority as checked by you?"
    return f"Change the case record (arepo {sub}{' ' + what if ids else ''})?"



def _tick(sub: str, rest: list[str] | None = None) -> str:
    if sub == "finish-take-out":                                            # R101 erase
        return ("This would finish an erase that was stopped part-way (arepo finish-take-out): either the files it had set aside are put "
                "back and nothing is erased, or the erase is completed and they are deleted for good, and the case record's database file is rewritten. "
                "Allow once only if Hermes told you an erase was stopped and you said yes to this; otherwise Deny.")
    if sub == "plug":
        return ("This would start Arepo's tool server (arepo plug) from the terminal and feed it tool calls, which can change the case "
                "record, outside Hermes's own connection to it, where the guard can't see which tool is called. Hermes starts the "
                "server itself and never needs this. Allow once only if you asked for exactly this (check the call at the end); "
                "otherwise Deny.")
    if sub in ("take-out", "bring-back", "taken-out --show"):          # R101
        say = {"take-out": "take things out of the case record's view: out of every list, search and the AI's sight (nothing is deleted)",
               "bring-back": "bring a thing taken out of view back into every list, search and the AI's sight",
               "taken-out --show": "show you the words of something taken out of view, and so put them in the AI's sight"}[sub]
        return (f"This would {say} (arepo {sub}). Allow once only if Hermes has shown you what it covers and you said yes to "
                "exactly this (check the call at the end); otherwise Deny.")
    if sub == "email-headers-backfill":                                    # R119
        return ("This would write the email header information (who an email answers, the servers it went through, the sender checks) "
                "into the case record for every email already in it, one log line each (arepo email-headers-backfill). It adds lines and "
                "changes nothing that is there, and running it again adds nothing. Allow once only if Hermes ran the preview, showed you "
                "the counts and you said yes to exactly this (check the call at the end); otherwise Deny.")
    if sub == "answer":
        return _opens(_tick_question(sub, rest)) + ("This would record your yes and no in the case record (arepo answer): each number on the list named in the call "
                "is ticked in, rejected, put in force or marked held. Allow once only if it's the list you read and these are "
                "exactly the numbers you gave, yes and no (check the call at the end); otherwise Deny.")
    can = [what for what, subs in (("take something out of play", OUT_OF_PLAY), ("record something as yours", AS_YOURS))
           if sub in subs]
    if can:
        return _opens(_tick_question(sub, rest)) + (f"This would change the case record (arepo {sub}), and can {' or '.join(can)}. Allow once only if "
                "Hermes has shown you the item in its actual words and you said yes to exactly this (check the call at the end); "
                "otherwise Deny.")
    return _opens(_tick_question(sub, rest)) + (f"This would change the case record (arepo {sub}). "
            "Allow once only if it's the change you asked for (check the call at the end); otherwise Deny.")


_SCRIPT_UNREAD = ("This runs a script file the guard hasn't read, so it can't tell whether it changes the case record "
                  "or the case folder. Allow once only if you asked for exactly this; otherwise Deny, and tell Hermes to "
                  "write the script with its file tool first, where the guard reads it.")
# The same card, for an unread script whose command line and path don't name Arepo or a database: ordinary work (see _CASE_FOLDER_WORK).
_SCRIPT_UNREAD_PLAIN = ("This runs a script file the guard hasn't read, and nothing in the command names Arepo or a database, "
                        "so it is treated as ordinary work in the case folder.")
SCRIPT_SUFFIXES = (".py", ".sh", ".bash")
# Asks that may be a record change where the guard can't tell which verb or tool: in a lane that doesn't change the record they are refused.
LANE_RECORD_ASKS = frozenset({_AREPO_CLI, _UNFOLLOWED, _DATABASE, _AREPO_CODE, _SCRIPT_UNREAD, _SCRIPT_UNREAD_PLAIN})


def _script_word(prog: str, first: str, args: list[str]) -> str | None:
    """The script file a command runs, if it runs one: python FILE, bash FILE, sh FILE, ./FILE, FILE.py and the like."""
    takes = {"-W", "-X"} if prog.startswith("python") else {"-o", "-O", "+o", "+O"}
    if prog in ("source", "."):                       # run in this shell, so judged the same (the outside review's B10)
        return args[0] if args else None
    if prog.startswith("python") or prog in SHELLS:
        i = 0
        while i < len(args):
            a = args[i]
            if a in ("-c", "-m", "-"):
                return None
            if a.startswith(("-", "+")):
                i += 2 if a in takes else 1
                continue
            return a
        return None
    if first.startswith(("./", "../")) or first.endswith(SCRIPT_SUFFIXES):
        return first
    return None


SCRIPT_READ = 1 << 20
CARD_LIMIT = 1500           # the longest call a card shows whole


def _with_args(code: str, given: list[str]) -> str:
    """A shell script's words with what it's given in place of $1 ... $9, $@ and $*."""
    q = [shlex.quote(a) for a in given]
    code = re.sub(r'"?\$(\{)?([@*])(?(1)\})"?', lambda m: " ".join(q), code)
    return re.sub(r'"?\$\{?([1-9])\}?"?', lambda m: q[int(m.group(1)) - 1] if int(m.group(1)) <= len(q) else "''", code)


def _is_python(path: str, code: str) -> bool:
    return path.endswith(".py") or (code.startswith("#!") and "python" in code.split("\n", 1)[0])


def _is_script(path: str, code: str) -> bool:
    return path.endswith(SCRIPT_SUFFIXES) or code.startswith("#!")


def _judge_script(s: Settings, path: str, code: str, blocks: list[str]) -> list[str]:
    """What a script would do, judged as the file tool writes it. Refusals go into blocks; asks are returned."""
    if _is_python(path, code):
        return python_findings(s, code, blocks)
    sh = Shell(s, None)
    sh.run(code)
    blocks += sh.blocks
    return sh.asks


def _session_scripts(state: dict, session: str) -> set:
    return set((state.get(session) or {}).get("scripts") or [])


def _remember_scripts(state: dict, session: str, scripts: set) -> None:
    if session:
        entry = state.setdefault(session, {})
        entry["scripts"], entry["t"] = sorted(scripts), time.time()


def _locked(word: str, verb: str = "opens") -> str:
    return (f"This {verb} a paper behind the Valuation lock ('{word}'). "
            "Allow once only if you loaded Valuation in this chat; otherwise Deny.")


def _unseen(how: str) -> str:
    return (f"This writes into the case folder ({how}) under names the guard can't check, so it may save over "
            "a file. " + _NEW_FILES)


def _wild(w: str) -> bool:
    return any(c in w for c in "*?[") or "$" in w or "`" in w


def _dollar_quoted(text: str) -> bool:
    """Does the text use Bash's $'...' quoting, where \\' is a quote kept as text? The guard's word splitter (Python's
    shlex) doesn't know it, so such a command can't be split into words (R97). Quotes are read as the splitter reads
    them before that: a $' inside other quotes is plain text."""
    quote, i = None, 0
    while i < len(text):
        c = text[i]
        if c == "\\" and quote != "'":
            i += 2
            continue
        if quote is None and text.startswith("$'", i):
            return True
        if quote is None and c in "'\"":
            quote = c
        elif c == quote:
            quote = None
        i += 1
    return False


_ANSI_SIMPLE = {"a": "\a", "b": "\b", "e": "\x1b", "E": "\x1b", "f": "\f", "n": "\n", "r": "\r", "t": "\t", "v": "\v",
                "\\": "\\", "'": "'", '"': '"', "?": "?"}
_NEWLINE_STAND_IN = "\ue007"     # a decoded newline or return inside a word: the word splitter works line by line, so it can't stay


def _ansi_c_decode(body: str) -> str:
    """What Bash makes of the inside of $'...' (the escapes of its ANSI-C quoting). An escape it doesn't know stays as written; a
    NUL ends the word, as it does in Bash. Newlines and returns are put as a stand-in (_NEWLINE_STAND_IN): the word is only read, never run."""
    out: list[str] = []
    i, n = 0, len(body)
    while i < n:
        c = body[i]
        if c != "\\" or i + 1 >= n:
            out.append(c)
            i += 1
            continue
        d = body[i + 1]
        if d in _ANSI_SIMPLE:
            out.append(_ANSI_SIMPLE[d])
            i += 2
        elif d in "01234567":
            m = re.match(r"[0-7]{1,3}", body[i + 1:])
            out.append(chr(int(m.group(0), 8) & 0xFF))
            i += 1 + len(m.group(0))
        elif d == "x" and (m := re.match(r"[0-9a-fA-F]{1,2}", body[i + 2:])):
            out.append(chr(int(m.group(0), 16)))
            i += 2 + len(m.group(0))
        elif d in "uU" and (m := re.match(r"[0-9a-fA-F]{1,%d}" % (4 if d == "u" else 8), body[i + 2:])):
            v = int(m.group(0), 16)
            out.append(chr(v) if v <= 0x10FFFF and not 0xD800 <= v <= 0xDFFF else "\ufffd")
            i += 2 + len(m.group(0))
        elif d == "c" and i + 2 < n:
            out.append(chr(ord(body[i + 2].upper()) ^ 0x40))
            i += 3
        else:
            out.append(c + d)
            i += 2
    text = "".join(out)
    text = text.split("\x00", 1)[0]
    return text.replace("\n", _NEWLINE_STAND_IN).replace("\r", _NEWLINE_STAND_IN)


def _ansi_c_read(text: str) -> str | None:
    """The command with every Bash $'...' word put as the plain quoted word the shell makes of it (co$'st-add' -> co'st-add',
    $'\\x61repo' -> 'arepo'), so the guard reads the verb and the program as the shell does. Quotes are read as _dollar_quoted reads
    them. None if one doesn't close (the shell would not run that, and the guard reads it cautiously)."""
    out: list[str] = []
    quote, i = None, 0
    while i < len(text):
        c = text[i]
        if c == "\\" and quote != "'":
            out.append(text[i:i + 2])
            i += 2
            continue
        if quote is None and text.startswith("$'", i):
            j = i + 2
            while j < len(text) and text[j] != "'":
                j += 2 if text[j] == "\\" else 1
            if j >= len(text):
                return None
            out.append(shlex.quote(_ansi_c_decode(text[i + 2:j])))
            i = j + 1
            continue
        if quote is None and c in "'\"":
            quote = c
        elif c == quote:
            quote = None
        out.append(c)
        i += 1
    return "".join(out)


# For a command whose words can't be split: what may change a file, and the '>' that write none (2>&1, >&2, >&-, >/dev/null).
COARSE_CHANGE = re.compile(r"(?<![\w-])(" + "|".join(re.escape(w) for w in sorted(
    DESTROY | {"mv", "cp", "tee", "dd", "install", "ln", "rsync"}, key=len, reverse=True)) + r")(?![\w-])|-delete\b|\b(sed|perl)\s+-i")
COARSE_NO_FILE = re.compile(r"(\d*|&)>>?(&(\d+-?|-)|\|?\s*/dev/null)(?![^\s;&|()<>'\"])")
_UNREAD_QUOTES = ("The guard can't split this command into words: it uses Bash's $'…' quoting, or quotes that don't close. It may "
                  "write, delete or move something in the case folder or the rules, so it's refused. Write the command with plain "
                  "quotes (for a tab, \"$(printf '\\t')\"). Nothing in the case folder is deleted, moved or overwritten: save your "
                  "work as a new file.")


# The plain argument that is the file they write: the last one.
LAST_IS_OUTPUT = frozenset({"pdftotext", "pdftohtml", "qpdf", "ocrmypdf", "pdfunite", "pdfseparate", "convert", "magick", "ffmpeg",
                            "img2pdf", "pdftk", "gs", "cwebp", "dwebp", "sox", "lame", "pandoc"})


def _tar_extracts(args: list[str]) -> bool:
    """tar xf, tar -xvf, tar --extract ...: it unpacks."""
    if any(a in ("--extract", "--get") for a in args):
        return True
    first = args[0] if args else ""
    return bool(re.fullmatch(r"-?[A-Za-z]*x[A-Za-z]*", first)) or any(re.fullmatch(r"-[A-Za-z]*x[A-Za-z]*", a) for a in args)


# Which options take a value, program by program: short letters, and long options whose value may be the next word.
_COPY_TAKES = {
    "cp": ("tS", {"--target-directory", "--suffix", "--sparse", "--no-preserve"}),
    "mv": ("tS", {"--target-directory", "--suffix"}),
    "ln": ("tS", {"--target-directory", "--suffix"}),
    "install": ("tSmog", {"--target-directory", "--suffix", "--mode", "--owner", "--group", "--strip-program"}),
    "rsync": ("efTBM", {"--rsh", "--filter", "--exclude", "--include", "--exclude-from", "--include-from", "--files-from",
                        "--temp-dir", "--backup-dir", "--suffix", "--link-dest", "--compare-dest", "--copy-dest", "--log-file",
                        "--partial-dir", "--max-size", "--min-size", "--bwlimit", "--chmod", "--chown", "--rsync-path",
                        "--block-size", "--timeout", "--port", "--password-file", "--out-format", "--info", "--debug"}),
}


def _copy_parts(prog: str, args: list[str]) -> tuple[list[str], str | None, set, set]:
    """What cp, mv, ln, install or rsync is told: (the files it names, the folder -t or --target-directory names (never
    for rsync, whose -t keeps times), its short option letters, its long option names)."""
    short, long_takes = _COPY_TAKES[prog]
    ops, into, letters, longs = [], None, set(), set()
    i, end = 0, False
    while i < len(args):
        a = args[i]
        if end or not a.startswith("-") or a == "-":
            ops.append(a)
        elif a == "--":
            end = True
        elif a.startswith("--"):
            name, eq, val = a.partition("=")
            longs.add(name)
            if name in long_takes and not eq:
                val, i = (args[i + 1] if i + 1 < len(args) else ""), i + 1
            if name == "--target-directory" and prog != "rsync":
                into = val
        else:
            for j, c in enumerate(a[1:], 1):
                if c in short:                                  # takes a value: the rest of the word, or the next one
                    val = a[j + 1:]
                    if not val:
                        val, i = (args[i + 1] if i + 1 < len(args) else ""), i + 1
                    if c == "t":
                        into = val
                    break
                letters.add(c)
        i += 1
    return ops, into or None, letters, longs


def _holds_files(folder: str) -> bool:
    try:
        return any(files for _, _, files in os.walk(folder))
    except OSError:
        return True


def _operands(args: list[str]) -> list[str]:
    out, i, end = [], 0, False
    takes_value = {"-t", "-S", "--suffix", "-m", "--mode", "-o", "-g", "--target-directory", "-e", "-f"}
    while i < len(args):
        a = args[i]
        if end or not a.startswith("-") or a == "-":
            out.append(a)
        elif a == "--":
            end = True
        elif a in takes_value:
            i += 1
        i += 1
    return out


def _module_rest(args: list[str]) -> tuple[str | None, list[str]]:
    """The module python -m runs (also written -mNAME) and the words after it."""
    for i, a in enumerate(args):
        if a == "-m":
            return (args[i + 1], args[i + 2:]) if i + 1 < len(args) else (None, [])
        if re.fullmatch(r"-[BEIOPRSbdiqsuvx]*m[\w.]+", a):
            return a.split("m", 1)[1], args[i + 1:]
    return None, []


def _module(args: list[str]) -> str | None:
    return _module_rest(args)[0]


def _subcommand(args: list[str]) -> str | None:
    i = 0
    while i < len(args):
        a = args[i]
        if not a.startswith("-"):
            return a
        i += 1 + (a in ("--db",))
    return None


# ---------------------------------------------------------------- shortcuts (R99)

# The AI's tools run in a box that shares the case folder with Sonic at the same path, and nothing else that can be
# written: the box's /tmp and /root are its own. The guard works out where a path leads on Sonic's disk, so a shortcut
# made in the box (ln -s "<case>" /tmp/c) isn't there for it to follow: /tmp/c/letter.pdf looks harmless to it, while the
# box writes or deletes the case file. So no shortcut (a symlink or a hard link) may lead into a case folder, or to a
# folder that holds one (/, the home folder), wherever it's made. One made inside the case folder is refused too: the
# guard could follow it there, but a plain `cp -r` (or cp -a, rsync -a, tar) of that folder copies it out as a shortcut
# that leads back in, with no ln for the guard to see, and the case's work needs no shortcuts. Found 16 November 2026.
_SHORTCUT = ("No shortcut (a symlink or a hard link) may lead into the case folder, wherever it's made. "
             "Use the case folder's full path; a shortcut hides it from the guard.")
_LINK_TAKES = frozenset({"--target-directory", "--suffix", "--sparse", "--no-preserve"})   # long options given a value


def _link_parts(prog: str, args: list[str]) -> tuple[list[str], str | None, bool, bool, bool] | None:
    """What ln, link or cp is told when it makes shortcuts: (operands, the folder -t names, symbolic, -r, -T), or None
    when it makes none (cp without -s or -l; install and rsync, whose -s and -l mean other things)."""
    if prog not in ("ln", "link", "cp"):
        return None
    ops: list[str] = []
    into, end, i = None, False, 0
    symbolic = relative = no_dir = False
    linking = prog in ("ln", "link")
    while i < len(args):
        a = args[i]
        if end or not a.startswith("-") or a == "-":
            ops.append(a)
        elif a == "--":
            end = True
        elif a.startswith("--"):
            name, eq, val = a.partition("=")
            if name in _LINK_TAKES and not eq:
                val, i = (args[i + 1] if i + 1 < len(args) else ""), i + 1
            if name == "--target-directory":
                into = val
            elif name in ("--symbolic", "--symbolic-link"):
                symbolic = linking = True
            elif name == "--link" and prog == "cp":
                linking = True
            elif name == "--relative" and prog == "ln":
                relative = True
            elif name == "--no-target-directory":
                no_dir = True
        else:
            for j, c in enumerate(a[1:], 1):
                if c in "tS":                                   # takes a value: the rest of the word, or the next one
                    val = a[j + 1:]
                    if not val:
                        val, i = (args[i + 1] if i + 1 < len(args) else ""), i + 1
                    if c == "t":
                        into = val
                    break
                if c == "s":
                    symbolic = linking = True
                elif c == "l" and prog == "cp":
                    linking = True
                elif c == "r" and prog == "ln":
                    relative = True
                elif c == "T":
                    no_dir = True
        i += 1
    return (ops, into, symbolic, relative, no_dir) if linking else None


def _leads_into_case(s: Settings, place: str) -> bool:
    """Does a shortcut to this place lead into a case folder: the place is in one, or holds one (/, the home folder)?"""
    places = {os.path.normpath(place), _real(place)}
    if _wild(place):
        import glob
        places.update(glob.glob(place)[:200])
    return any(s.in_case(p) or any(_under(r, p) for r in s.case_roots) for p in places)


def _shortcut_leads_into_case(s: Settings, target: str, homes: list) -> bool:
    """A shortcut's target, as written, read from the folders it may be read from (the folder the link sits in for a
    symlink; the working folder for a hard link or ln -r). With no folder known, a name found in a case folder counts."""
    w = _flatten_home(target, s.home)
    if "$" in w or "`" in w:                     # worked out as it runs: the guard can't tell where it leads
        return True
    places = [w] if w.startswith("/") else [os.path.join(h, w) for h in homes if h]
    if not places:
        return s.found_in_case(w) or s.names_case(w)
    return s.names_case(w) or any(_leads_into_case(s, p) for p in places)


def _py_shortcut(s: Settings, tree: ast.AST, cwd: str | None = None) -> bool:
    """Does this Python make a shortcut (os.symlink, os.link, Path.symlink_to, Path.hardlink_to, Path.link_to) that may
    lead into a case folder? A target it can't read counts as one."""
    paths = _PyPaths(tree)
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        name = _call_name(node.func)
        recv = node.func.value if isinstance(node.func, ast.Attribute) else None
        module = recv.id if isinstance(recv, ast.Name) else ""
        if name == "symlink" and (recv is None or module == "os"):
            target, link, symbolic = _arg(node, 0, ("src",)), _arg(node, 1, ("dst",)), True
        elif name == "link" and module == "os":
            target, link, symbolic = _arg(node, 0, ("src",)), _arg(node, 1, ("dst",)), False
        elif name in ("symlink_to", "hardlink_to") and recv is not None:
            target, link, symbolic = _arg(node, 0, ("target",)), recv, name == "symlink_to"
        elif name == "link_to" and recv is not None:
            target, link, symbolic = recv, _arg(node, 0, ("target",)), False
        else:
            continue
        if symbolic:     # a symlink's words are read from the folder the link sits in
            homes = [os.path.dirname(f) for k, v in paths.resolve(link) if k == "file"
                     and (f := _flatten_home(v, s.home)).startswith("/")]
        else:
            homes = [cwd] if cwd else []
        for kind, where in paths.resolve(target):
            if kind == "?" or _shortcut_leads_into_case(s, where, homes):
                return True
    return False


# ---------------------------------------------------------------- python code

def _literals(code: str) -> list[str]:
    try:
        return [n.value for n in ast.walk(ast.parse(code)) if isinstance(n, ast.Constant) and isinstance(n.value, str)]
    except (SyntaxError, ValueError, RecursionError):
        return [a or b for a, b in re.findall(r"""'([^'\n]*)'|"([^"\n]*)\"""", code)]


# Which text in a Python script can reach a command (Andy's proposed order, 23 November 2026). A script that runs commands
# is full of other text: XML to search, HTML templates, a docstring with "FAC -> SAC". Read as shell, "->" is a redirect
# and it looks like the script writes a file called SAC. So only the strings that can FLOW into a call that runs a command
# are read as commands: each argument of such a call, whatever it is built from (a name, a list, an f-string, a function's
# return value, a loop, a dict value, a class attribute, a default, a wrapper). The flow is followed by name, in every
# scope at once, so it errs towards "yes". Anything the guard cannot follow (exec, eval, getattr, a star import, a call it
# can't read) falls back to ALL the strings, which is what the guard did before.
_DYNAMIC = frozenset({"exec", "eval", "compile", "getattr", "setattr", "delattr", "globals", "locals", "vars", "__import__",
                      "import_module", "__dict__", "__builtins__", "__getattribute__", "attrgetter", "methodcaller"})
_SUBPROCESS_MEMBERS = frozenset({"run", "Popen", "call", "check_call", "check_output", "getoutput", "getstatusoutput"})
_OS_COMMAND = re.compile(r"(system|popen|exec(?:l|le|lp|lpe|v|ve|vp|vpe)|spawn(?:l|le|lp|lpe|v|ve|vp|vpe)"
                         r"|posix_spawnp?|startfile)$")
_LOOSE_COMMAND = re.compile(_OS_COMMAND.pattern[:-2] + r"|Popen|check_output|check_call|getoutput|getstatusoutput)$")
_RUNNER_MODULES = frozenset({"sh", "plumbum", "pexpect", "envoy", "delegator", "invoke", "fabric", "paramiko", "asyncio",
                             "runpy", "ctypes", "multiprocessing", "concurrent", "posix", "nt", "popen2", "commands",
                             "webbrowser", "pydoc", "code", "pdb", "timeit", "cProfile", "trace", "distutils", "setuptools"})
_PLAIN_THIRD_PARTY = frozenset({"pdfplumber", "docx", "openpyxl", "reportlab", "PIL", "numpy", "pandas", "fitz", "pypdf",
                                "PyPDF2", "lxml", "bs4", "yaml", "requests", "matplotlib", "jinja2", "pytest"})

# A command's words can also reach a shell without passing through a call's arguments. The guard can't follow these, so
# when it sees one it reads every string, as it always did (the builder's review of this change, 23 November 2026).
_SHELL_WORD = re.compile(r"(?:^|[\s;&|(/])(?:ba|z|k)?sh(?:\s|$)")          # a shell started on a file or on its input
_SCRIPT_NAME = re.compile(r"\.(?:sh|bash|zsh|ksh|command)['\"]?\s*$")       # a shell script by name
_MODULE_LOADERS = frozenset({"module_from_spec", "load_module", "SourceFileLoader", "run_path", "run_module"})


def _chain_base(node):
    while isinstance(node, (ast.Attribute, ast.Subscript, ast.Starred)):
        node = node.value
    return node


def _target_keys(node) -> set[str]:
    """The names a store (or a method call's receiver) touches: a name, an attribute name (and its base), a subscript base."""
    if isinstance(node, ast.Name):
        return {node.id}
    if isinstance(node, ast.Attribute):
        return {node.attr} | _target_keys(node.value)
    if isinstance(node, (ast.Subscript, ast.Starred)):
        return _target_keys(node.value)
    if isinstance(node, (ast.Tuple, ast.List)):
        return set().union(*[_target_keys(e) for e in node.elts]) if node.elts else set()
    return set()


class _Flow:
    """Follows strings to the calls that run commands. fallback is True when it can't be sure (then: all strings)."""

    def __init__(self, tree: ast.AST):
        self.tree = tree
        self.fallback = False
        self.modules: dict[str, str] = {}          # name -> real module it stands for (import subprocess as sp)
        self.prim_names: dict[str, str] = {}       # from subprocess import run  ->  {"run": "run"}
        self.other_imports: set[str] = set()       # names from modules the guard knows nothing about
        self.user: set[str] = set()                # names bound to something that runs commands
        self.yielders: set[str] = set()            # functions that hand back a command runner
        self.binders: dict[str, list] = {}         # name -> every expression that flows into it
        self.defs: dict[str, list] = {}            # name -> def / lambda / class bound to it
        self.bare = {id(e.value) for e in ast.walk(tree) if isinstance(e, ast.Expr) and isinstance(e.value, ast.Constant)}
        self._scan_imports_and_danger()
        if self.fallback:
            return
        self._collect_binders()
        self._grow_runners()
        self.roots = self._find_roots()

    # -- setup
    def _hides_a_command(self, n) -> bool:
        """A route the guard can't follow: the environment, a shell script the code writes, a shell started on a file."""
        if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in self.bare:
            v = n.value
            return v.lstrip().startswith("#!") or bool(_SHELL_WORD.search(v) or _SCRIPT_NAME.search(v))
        env = lambda b: isinstance(b, ast.Attribute) and b.attr == "environ" or isinstance(b, ast.Name) and b.id == "environ"
        if isinstance(n, ast.Subscript) and isinstance(n.ctx, (ast.Store, ast.Del)):
            return env(n.value)
        if isinstance(n, ast.Attribute):
            return n.attr in ("putenv", "unsetenv") or n.attr in ("update", "setdefault", "pop", "clear") and env(n.value)
        return isinstance(n, ast.Name) and n.id in ("putenv", "unsetenv")

    def _scan_imports_and_danger(self):
        stdlib = getattr(sys, "stdlib_module_names", frozenset())
        for n in ast.walk(self.tree):
            if self._hides_a_command(n):
                self.fallback = True
            if isinstance(n, ast.Name) and n.id in _DYNAMIC or isinstance(n, ast.Attribute) and n.attr in _DYNAMIC \
                    and not (n.attr == "compile" and isinstance(n.value, ast.Name) and n.value.id != "builtins"):    # re.compile is plain
                self.fallback = True
            elif isinstance(n, ast.Attribute) and n.attr == "modules" and isinstance(n.value, ast.Name) and n.value.id == "sys":
                self.fallback = True
            elif isinstance(n, ast.Import):
                for a in n.names:
                    top = a.name.split(".")[0]
                    self.modules[a.asname or top] = a.name if a.asname else top
                    if top not in stdlib and top not in _PLAIN_THIRD_PARTY and top not in _RUNNER_MODULES:
                        self.other_imports.add(a.asname or top)
            elif isinstance(n, ast.ImportFrom):
                top = (n.module or "").split(".")[0]
                for a in n.names:
                    if a.name == "*" or a.name in _DYNAMIC:
                        self.fallback = True
                        continue
                    bound = a.asname or a.name
                    if top == "subprocess" and a.name in _SUBPROCESS_MEMBERS or top in _RUNNER_MODULES and n.level == 0:
                        self.prim_names[bound] = (top, a.name)
                    elif top == "os" and _OS_COMMAND.match(a.name) or top == "pty" and a.name == "spawn":
                        self.prim_names[bound] = (top, a.name)
                    elif top == "os" or top == "pty":
                        self.modules[bound] = f"{top}.{a.name}"
                    elif n.level or (top not in stdlib and top not in _PLAIN_THIRD_PARTY):
                        self.other_imports.add(bound)

    def _collect_binders(self):
        def bind(target, value):
            for k in _target_keys(target):
                self.binders.setdefault(k, []).append(value)

        def bind_def(name, node):
            self.defs.setdefault(name, []).append(node)

        calls = []
        for n in ast.walk(self.tree):
            if isinstance(n, ast.Assign):
                for t in n.targets:
                    bind(t, n.value)
                    if isinstance(n.value, ast.Lambda) and isinstance(t, ast.Name):
                        bind_def(t.id, n.value)
            elif isinstance(n, (ast.AugAssign, ast.AnnAssign)) and getattr(n, "value", None) is not None:
                bind(n.target, n.value)
                if isinstance(n.value, ast.Lambda) and isinstance(n.target, ast.Name):
                    bind_def(n.target.id, n.value)
            elif isinstance(n, ast.NamedExpr):
                bind(n.target, n.value)
            elif isinstance(n, (ast.For, ast.AsyncFor, ast.comprehension)):
                bind(n.target, n.iter)
            elif isinstance(n, (ast.With, ast.AsyncWith)):
                for item in n.items:
                    if item.optional_vars is not None:
                        bind(item.optional_vars, item.context_expr)
            elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                bind_def(n.name, n)
                self.binders.setdefault(n.name, []).append(n)
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                a = n.args
                pos = a.posonlyargs + a.args
                for p, d in zip(pos[len(pos) - len(a.defaults):], a.defaults):
                    self.binders.setdefault(p.arg, []).append(d)
                for p, d in zip(a.kwonlyargs, a.kw_defaults):
                    if d is not None:
                        self.binders.setdefault(p.arg, []).append(d)
            if isinstance(n, ast.Call):
                calls.append(n)
        for c in calls:
            vals = [x for x in c.args] + [k.value for k in c.keywords]
            for k in c.keywords:
                if k.arg:
                    self.binders.setdefault(k.arg, []).append(k.value)     # fields of a class made with name=value
            if isinstance(c.func, ast.Attribute):
                base = c.func.value
                if not (isinstance(base, ast.Name) and base.id in self.modules):
                    for key in _target_keys(base):                          # cmds.append(x), C.update({...}), p.extend(...)
                        self.binders.setdefault(key, []).extend(vals)
            name = c.func.id if isinstance(c.func, ast.Name) else c.func.attr if isinstance(c.func, ast.Attribute) else None
            for fn in self.defs.get(name, []) if name else []:
                self._pair_params(c, fn, vals)

    def _pair_params(self, call, fn, vals):
        init = [b for b in fn.body if isinstance(b, (ast.FunctionDef, ast.AsyncFunctionDef)) and b.name == "__init__"] \
            if isinstance(fn, ast.ClassDef) else [fn]
        if isinstance(fn, ast.ClassDef):                                    # a dataclass or plain class: every field gets every argument
            for b in fn.body:
                for t in (b.targets if isinstance(b, ast.Assign) else [b.target] if isinstance(b, ast.AnnAssign) else []):
                    for k in _target_keys(t):
                        self.binders.setdefault(k, []).extend(vals)
        for f in init:
            a = f.args
            pos = [p.arg for p in a.posonlyargs + a.args]
            names = pos + [p.arg for p in a.kwonlyargs] + [x.arg for x in (a.vararg, a.kwarg) if x]
            shift = isinstance(call.func, ast.Attribute) or isinstance(fn, ast.ClassDef)
            if any(isinstance(x, ast.Starred) for x in call.args) or any(k.arg is None for k in call.keywords):
                for nm in names:
                    self.binders.setdefault(nm, []).extend(vals)
                continue
            for i, x in enumerate(call.args):
                for j in {i, i + 1} if shift else {i}:
                    if j < len(pos):
                        self.binders.setdefault(pos[j], []).append(x)
                if a.vararg:
                    self.binders.setdefault(a.vararg.arg, []).append(x)
            for k in call.keywords:
                if k.arg in names:
                    self.binders.setdefault(k.arg, []).append(k.value)
                elif a.kwarg:
                    self.binders.setdefault(a.kwarg.arg, []).append(k.value)

    # -- what runs commands
    def kind(self, node) -> str | None:
        """'plain' (a call that runs a command), 'handle' (one that also hands back a live process), 'user' (a wrapper)."""
        if isinstance(node, ast.Name):
            if node.id in self.prim_names:
                top, member = self.prim_names[node.id]
                return "handle" if member in ("Popen", "popen") or top in _RUNNER_MODULES else "plain"
            if node.id in self.user:
                return "user"
            real = self.modules.get(node.id)
            return "handle" if real in _RUNNER_MODULES else "plain" if real == "subprocess" else None
        if isinstance(node, ast.Attribute):
            base = _chain_base(node.value) if not isinstance(node.value, ast.Call) else None
            real = self.modules.get(base.id) if isinstance(base, ast.Name) else None
            top = (real or "").split(".")[0]
            if real == "pty" and node.attr == "spawn":
                return "plain"
            if top == "subprocess" and node.attr in _SUBPROCESS_MEMBERS:
                return "handle" if node.attr == "Popen" else "plain"
            if top == "os" and _OS_COMMAND.match(node.attr):
                return "handle" if node.attr == "popen" else "plain"
            if top in _RUNNER_MODULES:
                return "handle"
            if _LOOSE_COMMAND.match(node.attr):                              # sys.modules["os"].system and the like
                return "handle" if node.attr in ("Popen", "popen") else "plain"
            if node.attr in self.user:
                return "user"
        return None

    def mentions_runner(self, node) -> bool:
        return any(self.kind(n) for n in ast.walk(node) if isinstance(n, (ast.Name, ast.Attribute)))

    def alias_value(self, node) -> bool:
        """Does this value HAND BACK something that runs commands (a reference, a partial, a live process, a lambda)?"""
        stack = [node]
        while stack:
            n = stack.pop()
            if isinstance(n, ast.Call):
                k = self.kind(n.func) if isinstance(n.func, (ast.Name, ast.Attribute)) else None
                if k == "handle" or (k == "user" and getattr(n.func, "id", getattr(n.func, "attr", "")) in self.yielders):
                    return True
                if k:
                    stack.extend(n.args + [x.value for x in n.keywords])
                    continue
            elif isinstance(n, ast.Lambda):
                if self.mentions_runner(n.body):
                    return True
            elif isinstance(n, (ast.Name, ast.Attribute)) and self.kind(n):
                return True
            stack.extend(ast.iter_child_nodes(n))
        return False

    def _grow_runners(self):
        while True:
            before = (len(self.user), len(self.yielders))
            for name, nodes in self.defs.items():
                for d in nodes:
                    if self.mentions_runner(d):
                        self.user.add(name)
                    rets = [d.body] if isinstance(d, ast.Lambda) else \
                        [r.value for r in ast.walk(d) if isinstance(r, ast.Return) and r.value is not None]
                    if any(self.alias_value(r) for r in rets):
                        self.yielders.add(name)
            for key, values in self.binders.items():
                if key not in self.user and any(not isinstance(v, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                                                 and self.alias_value(v) for v in values):
                    self.user.add(key)
            if before == (len(self.user), len(self.yielders)):
                return

    def _func_runs(self, func) -> bool:
        stack = [func]
        while stack:
            n = stack.pop()
            if isinstance(n, ast.Call):
                k = self.kind(n.func) if isinstance(n.func, (ast.Name, ast.Attribute)) else None
                if k == "plain":
                    continue                      # its result is plain data: reading that is not running a command
                stack.append(n.func)
                continue
            if isinstance(n, (ast.Name, ast.Attribute)) and self.kind(n):
                return True
            stack.extend(ast.iter_child_nodes(n))
        return False

    def _is_command_call(self, call) -> bool:
        if self._func_runs(call.func):
            return True
        for x in call.args + [k.value for k in call.keywords]:
            x = x.value if isinstance(x, ast.Starred) else x
            if isinstance(x, (ast.Name, ast.Attribute)) and self.kind(x):    # map(os.system, cmds), partial(run, ...), Thread(target=sh)
                return True
        return False

    # -- where strings flow
    def mentions(self, node, out: set[str]):
        if isinstance(node, ast.Name):
            out.add(node.id)
            return
        if isinstance(node, ast.Attribute):
            out.add(node.attr)
            if not isinstance(node.value, ast.Name):                         # self.cmd mentions "cmd", not all of self
                self.mentions(node.value, out)
            return
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            out.add(node.func.attr)
            if isinstance(node.func.value, ast.Name):
                if node.func.attr not in self.defs:
                    out.add(node.func.value.id)
            else:
                self.mentions(node.func.value, out)
            for x in node.args + node.keywords:
                self.mentions(x, out)
            return
        for c in ast.iter_child_nodes(node):
            self.mentions(c, out)

    def _find_roots(self) -> list:
        roots, seen_keys, work = [], set(), []
        for c in ast.walk(self.tree):
            if isinstance(c, ast.Call) and self._is_command_call(c):
                for x in c.args + [k.value for k in c.keywords]:
                    work.append(x)
                    inner = x.value if isinstance(x, ast.Starred) else x
                    if isinstance(x, ast.Starred) or any(k.value is x and k.arg is None for k in c.keywords):
                        if isinstance(inner, (ast.Name, ast.Attribute, ast.Subscript)) and \
                                not any(self.binders.get(k) or self.defs.get(k) for k in _target_keys(inner)):
                            self.fallback = True      # *args or **kwargs it can't trace back to anything
                roots.append(c)
        if not roots:
            self.fallback = True                  # the text mentions subprocess but no call that runs a command was found
            return []
        loaded = {k for k, vals in self.binders.items() for v in vals
                  if not isinstance(v, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and any(
                      isinstance(c, ast.Call) and (getattr(c.func, "attr", None) or getattr(c.func, "id", None)) in _MODULE_LOADERS
                      for c in ast.walk(v))}
        for c in ast.walk(self.tree):             # text handed to code loaded from a file could be run there
            if isinstance(c, ast.Call) and isinstance(_chain_base(c.func), ast.Name) and _chain_base(c.func).id in loaded:
                work.extend(c.args + [k.value for k in c.keywords])
        out, ids = [], set()
        while work:
            n = work.pop()
            if id(n) in ids:
                continue
            ids.add(id(n))
            out.append(n)
            keys: set[str] = set()
            self.mentions(n, keys)
            for k in keys - seen_keys:
                seen_keys.add(k)
                work.extend(self.binders.get(k, []))
                work.extend(self.defs.get(k, []))
        # a call to a third-party name with text in it could do anything
        for c in ast.walk(self.tree):
            if isinstance(c, ast.Call):
                b = _chain_base(c.func)
                if isinstance(b, ast.Name) and b.id in self.other_imports and any(
                        isinstance(s, ast.Constant) and isinstance(s.value, str)
                        for a in c.args + [k.value for k in c.keywords] for s in ast.walk(a)):
                    self.fallback = True
        return out


def _command_literals(tree, lits: list[str]) -> list[str]:
    """The string literals that can reach a call that runs a command, in the order _literals() gives them.
    Text that can't flow into a command (XML to search, an HTML template, a docstring, an f-string's format spec such as
    '>3') is not read as a command line: a '->' or '>' in it is not a redirect. When in doubt it keeps the literal, and
    where it can't follow the code (it doesn't parse, uses exec/eval/getattr, a star import ...) it keeps all of them."""
    if tree is None:
        return lits
    consts = [n for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)]
    if [c.value for c in consts] != lits:
        return lits
    try:
        flow = _Flow(tree)
    except RecursionError:
        return lits
    if flow.fallback:
        return lits
    never = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant):
            never.add(id(n.value))                                          # a bare string statement flows nowhere
        elif isinstance(n, ast.FormattedValue) and n.format_spec is not None:
            never.update(id(c) for c in ast.walk(n.format_spec) if isinstance(c, ast.Constant))
    reach = {id(c) for r in flow.roots for c in ast.walk(r) if isinstance(c, ast.Constant)} - never
    return [c.value for c in consts if id(c) in reach]


# ---------------------------------------------------------------- a command given as a list of words, or built from pieces
# (Andy, 23 November 2026.) subprocess.run(["rm", path]) and os.system("rm " + shlex.quote(path)) run the same command a terminal
# `rm path` does, and are judged the same way: each call that runs a command is read for its words, folded from constants
# (+, f-strings, %, .format(), join, os.path.join, Path / ..., a name bound once, a list built with append/extend/+=, the
# arguments of a self-defined wrapper), and the result is handed to the SAME Shell reading a terminal command gets. A word that
# can't be worked out stands in as an unknown variable, $GUARD_UNKNOWN, which Shell treats like the $X of `rm "$X"`. If the
# PROGRAM word can't be worked out nothing is added. Only outright refusals are taken (never a card). Any surprise: nothing added.
_UNK = "$GUARD_UNKNOWN"


class _Unknown:
    def __repr__(self):
        return "?"


_X = _Unknown()                      # a value the guard can't work out
_PATH_MODULES = frozenset({"os.path", "posixpath", "path", "ntpath"})
_FUNCS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)
_LIST_MUTATORS = {"append": "append", "extend": "extend"}
_OTHER_MUTATORS = frozenset({"insert", "remove", "pop", "clear", "sort", "reverse", "update", "setdefault", "add", "discard"})


def _txt(v) -> str:
    return v if isinstance(v, str) else _UNK


def _dotted(n) -> str:
    parts = []
    while isinstance(n, ast.Attribute):
        parts.append(n.attr)
        n = n.value
    if isinstance(n, ast.Name):
        parts.append(n.id)
        return ".".join(reversed(parts))
    return ""


def _shell_word(w: str) -> str:
    """One word as shell text. The stand-in for an unknown piece goes in double quotes, like \"$X\"; the rest is quoted as it is."""
    if _UNK not in w:
        return shlex.quote(w)
    pieces = w.split(_UNK)
    return ('"' + _UNK + '"').join(shlex.quote(p) if p else "" for p in pieces)


class _Fold:
    """Works out the text of an expression where the code makes that possible: a str, a list of those, or _X."""

    def __init__(self, tree: ast.AST, flow: "_Flow"):
        self.tree, self.flow = tree, flow
        self.parent: dict[int, ast.AST] = {}
        for p in ast.walk(tree):
            for c in ast.iter_child_nodes(p):
                self.parent[id(c)] = p
        self.bind: dict[tuple[int, str], list[tuple[str, ast.AST]]] = {}     # (scope, name) -> [(kind, node)]
        self.mut: dict[str, list[tuple[int, str, ast.AST]]] = {}             # name -> [(scope, how, node)]
        self.sites: dict[str, list[ast.Call]] = {}                           # function name -> calls to it
        self.frame: dict[int, dict] = {}                                     # id(function) -> {param: value}
        self.busy: set[int] = set()
        self._index()

    # -- scopes and bindings
    def enclosing_fn(self, node):
        n = self.parent.get(id(node))
        while n is not None and not isinstance(n, _FUNCS):
            n = self.parent.get(id(n))
        return n

    def _scope(self, node) -> int:
        n = self.parent.get(id(node))
        while n is not None and not isinstance(n, _FUNCS + (ast.ClassDef,)):
            n = self.parent.get(id(n))
        return id(n) if n is not None else 0

    def _add(self, node, name: str, kind: str, value=None, scope: int | None = None):
        self.bind.setdefault((self._scope(node) if scope is None else scope, name), []).append((kind, value if value is not None else node))

    def _index(self):
        names = lambda t: [n.id for n in ast.walk(t) if isinstance(n, ast.Name)]
        for n in ast.walk(self.tree):
            if isinstance(n, ast.Assign):
                if len(n.targets) == 1 and isinstance(n.targets[0], ast.Name):
                    self._add(n, n.targets[0].id, "assign", n.value)
                else:
                    for t in n.targets:
                        for nm in names(t):
                            self._add(n, nm, "other")
                        for s in ast.walk(t):               # names[0] = x
                            if isinstance(s, ast.Subscript) and isinstance(s.value, ast.Name):
                                self.mut.setdefault(s.value.id, []).append((self._scope(n), "other", n))
            elif isinstance(n, ast.AnnAssign):
                if isinstance(n.target, ast.Name) and n.value is not None:
                    self._add(n, n.target.id, "assign", n.value)
                elif n.value is not None:
                    for nm in names(n.target):
                        self._add(n, nm, "other")
            elif isinstance(n, ast.AugAssign):
                if isinstance(n.target, ast.Name):
                    how = "aug" if isinstance(n.op, ast.Add) else "other"
                    self.mut.setdefault(n.target.id, []).append((self._scope(n), how, n))
                else:
                    for nm in names(n.target):
                        self.mut.setdefault(nm, []).append((self._scope(n), "other", n))
            elif isinstance(n, ast.NamedExpr):
                self._add(n, n.target.id, "other")
            elif isinstance(n, (ast.For, ast.AsyncFor, ast.comprehension)):
                for nm in names(n.target):
                    self._add(n, nm, "other")
            elif isinstance(n, (ast.With, ast.AsyncWith)):
                for it in n.items:
                    if it.optional_vars is not None:
                        for nm in names(it.optional_vars):
                            self._add(n, nm, "other")
            elif isinstance(n, (ast.Import, ast.ImportFrom)):
                for a in n.names:
                    self._add(n, (a.asname or a.name).split(".")[0], "other")
            elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                self._add(n, n.name, "other")
            elif isinstance(n, ast.ExceptHandler) and n.name:
                self._add(n, n.name, "other")
            elif isinstance(n, (ast.Global, ast.Nonlocal)):
                for nm in n.names:
                    self._add(n, nm, "other")
                    self._add(n, nm, "other", scope=0)
            elif isinstance(n, ast.Delete):
                for t in n.targets:
                    for nm in names(t):
                        self._add(n, nm, "other")
            elif isinstance(n, ast.arguments):
                fn = self.parent.get(id(n))
                for a in n.posonlyargs + n.args + n.kwonlyargs + [n.vararg, n.kwarg]:
                    if a is not None:
                        self._add(n, a.arg, "param", scope=id(fn))
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and isinstance(n.func.value, ast.Name):
                how = _LIST_MUTATORS.get(n.func.attr) or ("other" if n.func.attr in _OTHER_MUTATORS else "none")
                self.mut.setdefault(n.func.value.id, []).append((self._scope(n), how, n))
            if isinstance(n, ast.Call):
                nm = n.func.id if isinstance(n.func, ast.Name) else n.func.attr if isinstance(n.func, ast.Attribute) else None
                if nm:
                    self.sites.setdefault(nm, []).append(n)

    def _fn_name(self, fn) -> str | None:
        if isinstance(fn, ast.Lambda):
            p = self.parent.get(id(fn))
            return p.targets[0].id if isinstance(p, ast.Assign) and len(p.targets) == 1 and isinstance(p.targets[0], ast.Name) else None
        return fn.name

    def _chain(self, node) -> list[int]:
        out, n = [], self.parent.get(id(node))
        while n is not None:
            if isinstance(n, _FUNCS):
                out.append(id(n))
            n = self.parent.get(id(n))
        return out + [0]

    # -- the values
    def fold(self, n):
        if id(n) in self.busy or len(self.busy) > 60:
            return _X
        self.busy.add(id(n))
        try:
            return self._fold(n)
        except (RecursionError, ValueError, TypeError, IndexError, KeyError):
            return _X
        finally:
            self.busy.discard(id(n))

    def _name(self, n: ast.Name):
        for scope in self._chain(n):
            bs = self.bind.get((scope, n.id))
            if not bs:
                continue
            if any(k == "param" for k, _ in bs):
                return self.frame.get(scope, {}).get(n.id, _X) if len(bs) == 1 else _X
            if len(bs) != 1 or bs[0][0] != "assign":
                return _X
            val = self.fold(bs[0][1])
            for sc, how, node in sorted(self.mut.get(n.id, []), key=lambda m: (getattr(m[2], "lineno", 0), getattr(m[2], "col_offset", 0))):
                if how == "none":
                    continue
                if sc != scope or how == "other":
                    return _X
                if how == "aug":
                    r = self.fold(node.value)
                    val = (val + r if isinstance(val, str) and isinstance(r, str) else
                           val + r if isinstance(val, list) and isinstance(r, list) else
                           val + [_X] if isinstance(val, list) else val + _UNK if isinstance(val, str) else _X)
                elif isinstance(val, list):
                    if not node.args or isinstance(node.args[0], ast.Starred):
                        return _X
                    r = self.fold(node.args[0])
                    val = val + [r] if how == "append" else val + (r if isinstance(r, list) else [_X])
                else:
                    return _X
            return val
        return _X

    def _list(self, elts):
        out = []
        for e in elts:
            if isinstance(e, ast.Starred):
                v = self.fold(e.value)
                out += v if isinstance(v, list) else [_X]
            else:
                out.append(self.fold(e))
        return out

    def _fold(self, n):
        if isinstance(n, ast.Constant):
            return n.value if isinstance(n.value, str) else str(n.value) if isinstance(n.value, (int, float)) and not isinstance(n.value, bool) else _X
        if isinstance(n, ast.Name):
            return self._name(n)
        if isinstance(n, ast.JoinedStr):
            out = ""
            for p in n.values:
                if isinstance(p, ast.Constant):
                    out += str(p.value)
                elif isinstance(p, ast.FormattedValue):
                    out += _txt(self.fold(p.value)) if p.format_spec is None else _UNK
                else:
                    out += _UNK
            return out
        if isinstance(n, (ast.List, ast.Tuple)):
            return self._list(n.elts)
        if isinstance(n, ast.BinOp):
            return self._binop(n)
        if isinstance(n, ast.Call):
            return self._call(n)
        if isinstance(n, ast.Attribute):
            if n.attr in ("parent", "name"):
                v = self.fold(n.value)
                if isinstance(v, str) and _UNK not in v:
                    return os.path.dirname(v) if n.attr == "parent" else os.path.basename(v)
            return _X
        return _X

    def _binop(self, n: ast.BinOp):
        if isinstance(n.op, ast.Mod):
            f = self.fold(n.left)
            return self._percent(f, n.right) if isinstance(f, str) else _X
        l, r = self.fold(n.left), self.fold(n.right)
        if isinstance(n.op, ast.Add):
            if isinstance(l, str) and isinstance(r, str):
                return l + r
            if isinstance(l, list) and isinstance(r, list):
                return l + r
            if isinstance(l, list) and r is _X:
                return l + [_X]
            if l is _X and isinstance(r, list):
                return [_X] + r
            if isinstance(l, str) and r is _X:
                return l + _UNK
            if l is _X and isinstance(r, str):
                return _UNK + r
            return _X
        if isinstance(n.op, ast.Div) and (isinstance(l, str) or isinstance(r, str)):
            return os.path.join(_txt(l), _txt(r))
        return _X

    def _percent(self, fmt: str, rhs):
        r = self.fold(rhs)
        items = r if isinstance(rhs, (ast.Tuple, ast.List)) and isinstance(r, list) else [r]
        i, out, pos = 0, "", 0
        for m in re.finditer(r"%(?:\((?P<k>[^)]*)\))?[#0\- +]*\d*(?:\.\d+)?(?P<c>[sdifr%])", fmt):
            out += fmt[pos:m.start()]
            pos = m.end()
            c = m.group("c")
            if c == "%":
                out += "%"
                continue
            if m.group("k") is not None:
                return _X
            v = items[i] if i < len(items) else _X
            i += 1
            out += repr(v) if c == "r" and isinstance(v, str) else _txt(v)
        return out + fmt[pos:]

    def _format(self, fmt: str, call: ast.Call):
        import string
        args = [self.fold(a) if not isinstance(a, ast.Starred) else _X for a in call.args]
        kw = {k.arg: self.fold(k.value) for k in call.keywords if k.arg}
        out, auto = "", 0
        for lit, field, spec, _conv in string.Formatter().parse(fmt):
            out += lit
            if field is None:
                continue
            if spec or "." in field or "[" in field:
                out += _UNK
                continue
            if field == "":
                v = args[auto] if auto < len(args) else _X
                auto += 1
            elif field.isdigit():
                v = args[int(field)] if int(field) < len(args) else _X
            else:
                v = kw.get(field, _X)
            out += _txt(v)
        return out

    def _call(self, n: ast.Call):
        f = n.func
        name = f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else ""
        recv = f.value if isinstance(f, ast.Attribute) else None
        one = lambda: self.fold(n.args[0]) if n.args and not isinstance(n.args[0], ast.Starred) else _X
        if name == "join" and recv is not None and _dotted(recv) in _PATH_MODULES:
            if any(isinstance(a, ast.Starred) for a in n.args):
                return _X
            out = ""
            for a in n.args:
                p = _txt(self.fold(a))
                out = p if p.startswith("/") or not out else os.path.join(out, p)
            return out
        if name == "join" and recv is not None and len(n.args) == 1:
            sep, items = self.fold(recv), self.fold(n.args[0])
            return sep.join(_txt(x) for x in items) if isinstance(sep, str) and isinstance(items, list) else _X
        if name == "format" and recv is not None:
            fmt = self.fold(recv)
            return self._format(fmt, n) if isinstance(fmt, str) else _X
        if name in ("str", "fspath", "as_posix", "expanduser", "resolve", "absolute", "realpath", "abspath") and (recv is None or _dotted(recv) in _PATH_MODULES | {"os"}):
            v = one() if n.args else self.fold(recv) if recv is not None else _X
            return v if isinstance(v, str) else _X
        if name in ("as_posix", "resolve", "absolute", "expanduser") and recv is not None:
            v = self.fold(recv)
            return v if isinstance(v, str) else _X
        if name == "normpath" and recv is not None:
            v = one()
            return os.path.normpath(v) if isinstance(v, str) and _UNK not in v else v
        if name in ("basename", "dirname") and recv is not None and _dotted(recv) in _PATH_MODULES:
            v = one()
            return (os.path.basename if name == "basename" else os.path.dirname)(v) if isinstance(v, str) and _UNK not in v else _X
        if name in ("Path", "PurePath", "PosixPath", "PurePosixPath") and n.args:
            parts = [self.fold(a) for a in n.args]
            return os.path.join(*[_txt(p) for p in parts])
        if name == "joinpath" and recv is not None:
            parts = [self.fold(recv)] + [self.fold(a) for a in n.args]
            return os.path.join(*[_txt(p) for p in parts])
        if name in ("with_suffix", "with_name") and recv is not None:
            v, a = self.fold(recv), one()
            if isinstance(v, str) and isinstance(a, str) and _UNK not in v + a:
                return os.path.splitext(v)[0] + a if name == "with_suffix" else os.path.join(os.path.dirname(v), a)
            return _X
        if name == "quote" and (_dotted(recv) in ("shlex", "pipes") or recv is None and "quote" not in self.flow.defs):
            v = one()
            return v if not isinstance(v, str) or _UNK in v else shlex.quote(v)
        if name in ("list", "tuple") and recv is None:
            v = one()
            return v if isinstance(v, list) else _X
        if name in ("strip", "lstrip", "rstrip") and recv is not None:
            v = self.fold(recv)
            chars = self.fold(n.args[0]) if n.args else None
            if isinstance(v, str) and (chars is None or isinstance(chars, str)) and _UNK not in v:
                return getattr(v, name)(chars)
            return _X
        return _X

    # -- the call sites of a self-defined function, so a wrapper's parameters can be filled in
    def _bind_args(self, fn, cs: ast.Call) -> dict:
        a = fn.args
        pos = a.posonlyargs + a.args
        if isinstance(self.parent.get(id(fn)), ast.ClassDef) and isinstance(cs.func, ast.Attribute):
            pos = pos[1:]
        if any(isinstance(x, ast.Starred) for x in cs.args) or any(k.arg is None for k in cs.keywords):
            return {}
        env: dict = {}
        for i, x in enumerate(cs.args):
            if i < len(pos):
                env[pos[i].arg] = self.fold(x)
        if a.vararg:
            env[a.vararg.arg] = [self.fold(x) for x in cs.args[len(pos):]]
        names = {p.arg for p in pos + a.kwonlyargs}
        for k in cs.keywords:
            if k.arg in names:
                env[k.arg] = self.fold(k.value)
        for p, d in zip(pos[len(pos) - len(a.defaults):], a.defaults):
            env.setdefault(p.arg, self.fold(d))
        for p, d in zip(a.kwonlyargs, a.kw_defaults):
            if d is not None:
                env.setdefault(p.arg, self.fold(d))
        return env

    def frames_for(self, fn, depth: int = 0) -> list[dict]:
        """Every way the parameters of fn (and of the functions that call it) can be filled in, from the calls to it."""
        if fn is None:
            return [{}]
        method = isinstance(self.parent.get(id(fn)), ast.ClassDef)
        sites = [c for c in self.sites.get(self._fn_name(fn) or "", [])
                 if (isinstance(c.func, ast.Attribute) and not (isinstance(c.func.value, ast.Name) and c.func.value.id in self.flow.modules))
                 == method][:8] if depth < 4 else []
        if not sites:
            return [{id(fn): {}}]
        out: list[dict] = []
        for cs in sites:
            for fr in self.frames_for(self.enclosing_fn(cs), depth + 1):
                saved, self.frame = self.frame, fr
                try:
                    env = self._bind_args(fn, cs)
                finally:
                    self.frame = saved
                out.append({**fr, id(fn): env})
                if len(out) >= 12:
                    return out
        return out or [{id(fn): {}}]


# Which calls run a command, and which argument is it.
_SHELL_FIRST = frozenset({"system", "popen", "getoutput", "getstatusoutput"})
_EXEC_SPAWN = re.compile(r"^(exec|spawn)(l|v)(p?)(e?)$")


def _primitive(flow: "_Flow", func, depth: int = 0):
    """(module, member) of a call that runs a command, else None. Names bound once to such a call's function are followed."""
    if isinstance(func, ast.Name):
        if func.id in flow.prim_names:
            return flow.prim_names[func.id]
        vals = flow.binders.get(func.id, [])
        if depth < 3 and not flow.defs.get(func.id) and len(vals) == 1 and isinstance(vals[0], (ast.Name, ast.Attribute)):
            return _primitive(flow, vals[0], depth + 1)
        return None
    if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
        real = flow.modules.get(func.value.id)
        if real in ("subprocess", "os", "pty"):
            return (real, func.attr)
    return None


def _built_commands(s: "Settings", tree: ast.AST, cwd: str | None, case_dir: str) -> list[tuple[str, str | None]]:
    """The command lines (text, folder it runs in) that the code's command-running calls would run, as far as they can be worked
    out. Empty when the guard can't follow the code (then every string is read, as before) or when anything surprises it."""
    try:
        flow = _Flow(tree)
        if flow.fallback:
            return []
        fold = _Fold(tree, flow)
        found: list[tuple[str, str | None]] = []
        for call in [c for c in ast.walk(tree) if isinstance(c, ast.Call)]:
            prim = _primitive(flow, call.func)
            if prim is None or prim[0] not in ("subprocess", "os", "pty"):
                continue
            mod, member = prim
            for frame in fold.frames_for(fold.enclosing_fn(call)):
                fold.frame = frame
                for text, run_in in _call_command(fold, call, mod, member, cwd):
                    if _UNK in text and run_in is None:
                        run_in = case_dir                 # an unknown operand: judged as `cd <the case> && rm "$X"` is
                    if (text, run_in) not in found:
                        found.append((text, run_in))
        return found
    except Exception:
        return []


def _call_command(fold: _Fold, call: ast.Call, mod: str, member: str, cwd: str | None) -> list[tuple[str, str | None]]:
    kw = {k.arg: k.value for k in call.keywords if k.arg}
    args = call.args
    if any(isinstance(a, ast.Starred) for a in args) or any(k.arg is None for k in call.keywords):
        return []
    value = None
    if mod == "subprocess":
        node = args[0] if args else kw.get("args")
        if node is None:
            return []
        value = fold.fold(node)
        if isinstance(value, str) and member not in _SHELL_FIRST:
            sh = kw.get("shell")
            if sh is None or (isinstance(sh, ast.Constant) and sh.value is False):
                return []                                          # a bare string without shell=True is one program name
    elif mod == "os" and member in _SHELL_FIRST:
        value = fold.fold(args[0]) if args else _X
    elif mod == "os":
        m = _EXEC_SPAWN.match(member)
        if not m:
            return []
        at = 2 if m.group(1) == "spawn" else 1                    # spawn*(mode, file, ...), exec*(file, ...)
        if len(args) <= at:
            return []
        if m.group(2) == "v":
            value = fold.fold(args[at])
        else:                                                      # execl(file, arg0, arg1 ...): the last one is the environment with e
            rest = args[at:len(args) - 1] if m.group(4) and len(args) > at + 1 else args[at:]
            value = [fold.fold(a) for a in rest]
    elif mod == "pty" and member == "spawn":
        value = fold.fold(args[0]) if args else _X
    else:
        return []
    run_in = cwd
    if "cwd" in kw:
        c = fold.fold(kw["cwd"])
        if isinstance(c, str) and _UNK not in c:
            run_in = c if c.startswith("/") else os.path.join(cwd, c) if cwd else None
        else:
            run_in = None
    if isinstance(value, list):
        if not value or not isinstance(value[0], str) or not value[0] or _UNK in value[0]:
            return []                                              # the program can't be worked out: today's answer stands
        return [(" ".join(_shell_word(_txt(w)) for w in value), run_in)]
    if isinstance(value, str):
        first = value.split(None, 1)[0] if value.strip() else ""
        if not first or _UNK in first:
            return []
        return [(value, run_in)]
    return []


def _built_command_blocks(s: "Settings", tree: ast.AST, cwd: str | None, case_dir: str) -> tuple[list[str], list[str]]:
    """What the shell reading refuses in the commands built from words or pieces: (a write to an instructions file or the Lanes
    folder, which is always said first; a delete, move or overwrite of a case file). Never a card: those reasons are left out."""
    first: list[str] = []
    rest: list[str] = []
    for text, run_in in _built_commands(s, tree, cwd, case_dir):
        inner = Shell(s, run_in)
        try:
            inner.run(text)
        except Exception:                      # a script that runs itself, or anything unexpected: today's answer stands
            continue
        for why in inner.blocks:
            if why in inner.hits:
                if why not in first:
                    first.append(why)
            elif why in (_KEEP, _ONTO_FOLDER) and why not in rest:
                rest.append(why)
    return first, rest


WRITE_CALLS = frozenset({"write_text", "write_bytes", "save", "savefig", "to_csv", "to_excel", "to_json", "to_parquet",
                         "copy", "copy2", "copyfile", "copytree", "writestr", "dump"})


def _py_writes(code: str) -> bool:
    """Does this Python write files? Read from its syntax tree; plain words if it won't parse."""
    try:
        tree = ast.parse(code)
    except (SyntaxError, ValueError, RecursionError):
        return bool(PY_WRITE.search(code) or re.search(r"\bopen\s*\(.{0,300}?['\"][rbt]*[wax+][rwaxbt+]*['\"]\s*[,)]", code, re.S))
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        name = node.func.id if isinstance(node.func, ast.Name) else node.func.attr if isinstance(node.func, ast.Attribute) else ""
        if name in WRITE_CALLS:
            return True
        if name == "open":
            modes = [a.value for a in node.args if isinstance(a, ast.Constant) and isinstance(a.value, str)]
            modes += [k.value.value for k in node.keywords if k.arg == "mode" and isinstance(k.value, ast.Constant)
                      and isinstance(k.value.value, str)]
            if any(re.fullmatch(r"[rwaxbt+]*[wax+][rwaxbt+]*", m) for m in modes):
                return True
            if any(isinstance(a, ast.Attribute) and a.attr in ("O_WRONLY", "O_RDWR", "O_CREAT", "O_TRUNC", "O_APPEND")
                   for a in ast.walk(node)):
                return True
    return False


# Where Python writes, read from its syntax tree: each write call, followed back to the place it writes to.
# A whole path in plain text can be checked, even when it's put together from plain pieces (a folder in one
# variable, a name in another). A name worked out as the code runs (a date, a counter, a loop, another
# file's name) can't: then all the guard knows is the folder, or nothing at all.
UNKNOWN = ("?", "")
PATH_WRAPPERS = frozenset({"Path", "PurePath", "PosixPath", "PurePosixPath", "str", "fspath", "abspath", "realpath",
                           "normpath", "expanduser", "expandvars", "resolve", "absolute"})
NOT_FILES = frozenset({"BytesIO", "StringIO"})
FILE_MODULES = frozenset({"io", "codecs", "gzip", "bz2", "lzma", "os", "builtins", "tarfile"})
FRAME_WRITES = frozenset({"to_csv", "to_excel", "to_json", "to_parquet", "to_html", "to_pickle", "to_feather",
                          "to_stata", "to_xml", "to_latex", "to_markdown", "to_string"})
SAVES = frozenset({"save", "savefig", "imwrite", "save_as", "write_pdf", "write_png", "ez_save", "saveIncr", "save_incr"})
TARGET_WORDS = ("file", "filename", "fname", "path", "path_or_buf", "excel_writer", "fp", "buf", "target", "dst")
O_FLAGS = frozenset({"O_WRONLY", "O_RDWR", "O_CREAT", "O_TRUNC", "O_APPEND"})


def _call_name(func: ast.AST) -> str:
    return func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else ""


def _arg(call: ast.Call, i: int, words: tuple[str, ...]) -> ast.AST | None:
    """A call's argument: the i-th one given by position, else the first one given by one of these names."""
    if len(call.args) > i and not any(isinstance(a, ast.Starred) for a in call.args[:i + 1]):
        return call.args[i]
    return next((k.value for k in call.keywords if k.arg in words), None)


def _write_mode(node: ast.AST | None) -> bool:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return bool(re.fullmatch(r"[rwaxbtU+]*[wax+][rwaxbtU+]*(:\w*)?", node.value))
    return node is not None and any(isinstance(a, ast.Attribute) and a.attr in O_FLAGS for a in ast.walk(node))


def _partial(text: str) -> tuple[str, str]:
    """A path that starts as plain text and ends worked out as the code runs: the folder it's sure to land in."""
    return ("dir", text.rsplit("/", 1)[0] or "/") if "/" in text else UNKNOWN


def _capped(results) -> list:
    """The distinct places, at most 16. Past that the place is too uncertain to read, so UNKNOWN is added."""
    out, seen = [], set()
    for r in results:
        if r not in seen:
            seen.add(r)
            out.append(r)
            if len(out) > 16:
                return out[:16] + [UNKNOWN]
    return out


class _PyPaths:
    """The places a piece of Python writes files to, each as (kind, path, name): kind "file" for a whole path in
    plain text, "dir" when only the folder is plain, "into" for a copy whose target may be a folder (name is the
    file it would make there), "?" when the place can't be read."""

    def __init__(self, tree: ast.AST):
        self.tree = tree
        self.memo: dict[int, list[tuple[str, str]]] = {}     # each expression is followed once
        self.busy: set[int] = set()                           # ...and a name that refers to itself stops there
        self.values: dict[str, list[ast.AST]] = {}
        self.loose: set[str] = set()     # set by a loop, a `with ... as`, an argument or `+=`: could be anything
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign):
                for t in node.targets:
                    self._bind(t, node.value)
            elif isinstance(node, (ast.AnnAssign, ast.NamedExpr)) and node.value is not None:
                self._bind(node.target, node.value)
            elif isinstance(node, (ast.For, ast.AsyncFor, ast.comprehension)):
                items = node.iter.elts if isinstance(node.iter, (ast.List, ast.Tuple, ast.Set)) else None
                if isinstance(node.target, ast.Name) and items and all(
                        isinstance(e, ast.Constant) and isinstance(e.value, str) for e in items):
                    self.values.setdefault(node.target.id, []).extend(items)     # for name in ["a.pdf", "b.pdf"]
                else:
                    self._loosen(node.target)
            elif isinstance(node, ast.AugAssign):
                self._loosen(node.target)
            elif isinstance(node, ast.withitem) and node.optional_vars is not None:
                self._loosen(node.optional_vars)
            elif isinstance(node, ast.arguments):
                for a in node.posonlyargs + node.args + node.kwonlyargs + [node.vararg, node.kwarg]:
                    if a is not None:
                        self.loose.add(a.arg)
            elif isinstance(node, (ast.Global, ast.Nonlocal)):
                self.loose.update(node.names)

    def _bind(self, target: ast.AST, value: ast.AST) -> None:
        if isinstance(target, ast.Name):
            self.values.setdefault(target.id, []).append(value)
        elif isinstance(target, (ast.Tuple, ast.List)) and isinstance(value, (ast.Tuple, ast.List)) \
                and len(value.elts) == len(target.elts) and not any(isinstance(e, ast.Starred) for e in target.elts):
            for t, v in zip(target.elts, value.elts):
                self._bind(t, v)
        else:
            self._loosen(target)

    def _loosen(self, target: ast.AST) -> None:
        self.loose.update(n.id for n in ast.walk(target) if isinstance(n, ast.Name))

    def resolve(self, node: ast.AST | None, depth: int = 0) -> list[tuple[str, str]]:
        """Where a path expression points: ("file", path), ("dir", folder) or UNKNOWN; [] if it isn't a file."""
        if node is None:
            return [UNKNOWN]
        key = id(node)
        if key in self.memo:
            return self.memo[key]
        if key in self.busy or depth > 60:
            return [UNKNOWN]
        self.busy.add(key)
        try:
            out = self._resolve(node, depth)
        finally:
            self.busy.discard(key)
        self.memo[key] = out
        return out

    def _resolve(self, node: ast.AST, depth: int) -> list[tuple[str, str]]:
        if isinstance(node, ast.Constant):
            return [("file", node.value)] if isinstance(node.value, str) else [UNKNOWN]
        if isinstance(node, ast.Name):
            if node.id in self.loose or node.id not in self.values:
                return [UNKNOWN]
            return _capped(r for v in self.values[node.id] for r in self.resolve(v, depth + 1)) or [UNKNOWN]
        if isinstance(node, ast.JoinedStr):                       # an f-string
            text = ""
            for part in node.values:
                if isinstance(part, ast.Constant):
                    text += str(part.value)
                    continue
                inner = (self.resolve(part.value, depth + 1)
                         if isinstance(part, ast.FormattedValue) and part.conversion == -1 and part.format_spec is None
                         else [UNKNOWN])
                if len(inner) != 1 or inner[0][0] != "file":
                    return [_partial(text)]
                text += inner[0][1]
            return [("file", text)]
        if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Div)):
            out = []
            for lk, lv in self.resolve(node.left, depth + 1):
                if lk != "file":
                    out.append((lk, lv))
                    continue
                for rk, rv in self.resolve(node.right, depth + 1):
                    if isinstance(node.op, ast.Add):
                        out.append(("file", lv + rv) if rk == "file" else _partial(lv))
                    elif rk == "file":
                        out.append(("file", os.path.join(lv, rv)))
                    else:
                        out.append(("dir", os.path.join(lv, rv) if rk == "dir" else lv))
            return _capped(out)
        if isinstance(node, ast.Call):
            name = _call_name(node.func)
            recv = node.func.value if isinstance(node.func, ast.Attribute) else None
            if name in NOT_FILES:
                return []
            if (name == "join" and not isinstance(recv, ast.Constant)) or name == "joinpath" or (
                    name in ("Path", "PurePath", "PosixPath", "PurePosixPath") and len(node.args) > 1):
                return self._join(([recv] if name == "joinpath" and recv is not None else []) + list(node.args), depth)
            if name in PATH_WRAPPERS:
                if node.args:
                    return self.resolve(node.args[0], depth + 1)
                if recv is not None and name in ("resolve", "absolute", "expanduser"):
                    return self.resolve(recv, depth + 1)
                return [UNKNOWN]
            if name in ("with_name", "with_suffix", "with_stem") and recv is not None:
                arg = node.args[0] if node.args else None
                new = arg.value if isinstance(arg, ast.Constant) and isinstance(arg.value, str) else None
                out = []
                for k, v in self.resolve(recv, depth + 1):
                    if k != "file":
                        out.append((k, v))
                    elif new is None:
                        out.append(("dir", os.path.dirname(v)))
                    elif name == "with_name":
                        out.append(("file", os.path.join(os.path.dirname(v), new)))
                    elif name == "with_suffix":
                        out.append(("file", os.path.splitext(v)[0] + new))
                    else:
                        out.append(("file", os.path.join(os.path.dirname(v), new + os.path.splitext(v)[1])))
                return out
        if isinstance(node, ast.Attribute) and node.attr == "parent":
            return [("file", os.path.dirname(v)) if k == "file" else (k, v) for k, v in self.resolve(node.value, depth + 1)]
        return [UNKNOWN]

    def _join(self, parts: list[ast.AST], depth: int) -> list[tuple[str, str]]:
        acc = [("file", "")]
        for part in parts:
            got = self.resolve(part, depth + 1)
            nxt = []
            for ak, av in acc:
                for rk, rv in got:
                    if ak != "file":
                        nxt.append((ak, av))
                    elif rk in ("file", "dir"):
                        nxt.append((rk, os.path.join(av, rv)))
                    else:
                        nxt.append(("dir", av) if av else UNKNOWN)
            acc = _capped(nxt)
        return [UNKNOWN if a == ("file", "") else a for a in acc]

    def _maker(self, node: ast.AST) -> ast.Call | None:
        """The call that made this object: Canvas(path) for `c` in `c = Canvas(path); c.save()`."""
        if isinstance(node, ast.Call):
            return node
        if isinstance(node, ast.Name) and node.id not in self.loose and len(self.values.get(node.id, [])) == 1:
            made = self.values[node.id][0]
            return made if isinstance(made, ast.Call) else None
        return None

    def targets(self) -> list[tuple[str, str, str]]:
        out: list[tuple[str, str, str]] = []

        def at(node: ast.AST | None) -> None:
            out.extend((k, v, "") for k, v in self.resolve(node))

        for node in ast.walk(self.tree):
            if not isinstance(node, ast.Call):
                continue
            name = _call_name(node.func)
            recv = node.func.value if isinstance(node.func, ast.Attribute) else None
            module = recv.id if isinstance(recv, ast.Name) else ""
            if name == "open" and (recv is None or module in FILE_MODULES):
                if _write_mode(_arg(node, 1, ("mode", "flags"))):
                    at(_arg(node, 0, ("file", "filename", "name", "path")))
            elif name == "open":                                          # Path(...).open("w")
                if _write_mode(_arg(node, 0, ("mode",))):
                    at(recv)
            elif name in ("write_text", "write_bytes") and recv is not None:
                at(recv)
            elif name in FRAME_WRITES:
                target = _arg(node, 0, ("path_or_buf", "excel_writer", "path", "buf", "fname"))
                if target is not None:
                    at(target)
            elif name in SAVES:
                target = _arg(node, 0, TARGET_WORDS)
                if target is None and recv is not None:
                    made = self._maker(recv)
                    target = _arg(made, 0, TARGET_WORDS) if made is not None else None
                at(target)
            elif name == "build" and recv is not None:                    # reportlab: SimpleDocTemplate(path).build(...)
                made = self._maker(recv)
                if made is not None and _call_name(made.func).endswith("DocTemplate"):
                    at(_arg(made, 0, ("filename",)))
            elif name in ("ZipFile", "PyZipFile") and _write_mode(_arg(node, 1, ("mode",))):
                at(_arg(node, 0, ("file",)))
            elif module == "shutil" and name in ("copy", "copy2", "copyfile", "copytree"):
                srcs = self.resolve(_arg(node, 0, ("src",)))
                src_name = os.path.basename(srcs[0][1].rstrip("/")) if len(srcs) == 1 and srcs[0][0] == "file" else ""
                for k, v in self.resolve(_arg(node, 1, ("dst",))):
                    out.append(("into" if k == "file" and name != "copyfile" else k, v, "" if name == "copytree" else src_name))
            elif name == "write" and recv is not None and node.args:     # pypdf: PdfWriter().write(path)
                made = self._maker(recv)
                if made is not None and _call_name(made.func).endswith("Writer"):
                    at(node.args[0])
        return out


def _py_extra_targets(tree: ast.AST, paths: "_PyPaths", pathlib: bool, away: list | None = None) -> list[tuple[str, str, str]]:
    """Places Python makes or moves things to that the main reading above doesn't count as saving a file: a rename onto a name, a
    shortcut made, a file touched, a folder made. Read only for instructions files and the Lanes folder. What a rename or move takes
    away from is added to `away` (judged for the Lanes folder only)."""
    out: list[tuple[str, str, str]] = []

    def at(node: ast.AST | None, name: str = "") -> None:
        for k, v in paths.resolve(node):
            out.append((("into" if name and k == "file" else k), v, name))

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        name = _call_name(node.func)
        recv = node.func.value if isinstance(node.func, ast.Attribute) else None
        module = recv.id if isinstance(recv, ast.Name) else ""
        if module in ("os", "shutil") and name in ("rename", "renames", "replace", "move", "symlink", "link"):
            src = paths.resolve(_arg(node, 0, ("src", "old")))
            src_name = os.path.basename(src[0][1].rstrip("/")) if name == "move" and len(src) == 1 and src[0][0] == "file" else ""
            if away is not None and name in ("rename", "renames", "replace", "move"):
                away.extend(src)
            at(_arg(node, 1, ("dst", "new", "link_name", "dest")), src_name)
        elif module == "os" and name in ("mkdir", "makedirs", "mknod", "mkfifo"):
            at(_arg(node, 0, ("path", "name")))
        elif name in ("rename", "replace") and recv is not None and module not in ("os", "shutil") and pathlib and node.args:
            at(node.args[0])
            if away is not None:
                away.extend(paths.resolve(recv))
        elif name in ("symlink_to", "hardlink_to", "link_to", "touch", "mkdir") and recv is not None:
            at(recv)
    return out


def _judge_writes(s: Settings, targets: list[tuple[str, str, str]], names_case: bool, moves: bool,
                  cwd: str | None = None) -> str | None:
    """"keep" if a write would land on a file already in the case folder, "unseen" if the guard can't tell
    whether one would, None if every write makes a new file or lands outside the case folder."""
    unseen = False
    for kind, where, name in targets:
        if kind == "?":
            unseen = unseen or names_case
            continue
        p = _flatten_home(where, s.home)
        if not p.startswith("/") and cwd and not moves:
            p = os.path.join(cwd, p)
        if not p.startswith("/"):              # a relative name lands where the code runs, or where it moved to
            unseen = unseen or (names_case and moves) or s.in_case(cwd)
            continue
        p = _real(p)
        if s.is_control(p):
            return "control"                    # the rules it runs under (the outside review's B13)
        if not s.in_case(p):
            continue
        if kind == "into" and os.path.isdir(p):
            if not name:
                unseen = True
                continue
            p = os.path.join(p, name)
        if kind == "dir":
            unseen = unseen or os.path.exists(p)     # a folder that isn't there yet holds nothing to save over
        elif os.path.isfile(p):
            return "keep"
        elif os.path.isdir(p):
            unseen = True
    return "unseen" if unseen else None


def python_findings(s: Settings, code: str, blocks: list[str], cwd: str | None = None) -> list[str]:
    """What a piece of Python would do that the guard cares about. Refusals go into blocks; asks are returned.
    cwd is the folder it runs in, when the guard knows it (Python fed to the terminal after a cd)."""
    asks: list[str] = []
    flat = _flatten_home(code, s.home)
    if MAIL_PY.search(flat):
        blocks.append("Email goes out only from Andy: save it as a draft instead. Sending is blocked.")
    if AREPO_DB_SET.search(flat):
        blocks.append(_AREPO_DB_SET)
    # Arepo's own code, imported anywhere in the text (not only at the start of a line: `x = 1; import arepo`, a one-liner after
    # sys.path.insert(...), `import os, arepo`), or by name (__import__, importlib, runpy).
    if (re.search(r"\b(import|from)\s+arepo\b", flat) or re.search(r"\bimport\s+(?:[\w.]+(?:\s+as\s+\w+)?\s*,\s*)+arepo\b", flat)
            or re.search(r"\b(__import__|import_module|run_module|run_path)\(\s*['\"]arepo\b", flat)):
        asks.append(_AREPO_CODE)
    names_case = s.names_case(flat)
    lits = _literals(code)
    paths = [_real(_flatten_home(l, s.home)) for l in lits if l.startswith(("/", "~")) or l.startswith("$HOME")]
    case_paths = [p for p in paths if s.in_case(p)]
    if re.search(r"\bsqlite3\b|\bapsw\b", flat):
        db_names = [l for l in lits if re.search(r"\.(db|sqlite3?)$", l, re.I)]
        if (names_case or any(s.is_case_db(p) for p in paths)
                or any(not l.startswith(("/", "~", "$")) for l in db_names)      # a name whose folder decides which file (C2)
                or (not db_names and re.search(r"\.connect\s*\(", flat))):      # a name worked out as it runs
            asks.append(_DATABASE)
    try:
        tree = ast.parse(code)
    except (SyntaxError, ValueError, RecursionError):
        tree = None
    if (_py_shortcut(s, tree, cwd) if tree is not None
            else re.search(r"\b(symlink|symlink_to|hardlink_to|link_to)\s*\(|\bos\.link\s*\(", flat)):
        blocks.append(_SHORTCUT)                  # R99: a shortcut into the case folder hides it from the guard
    if tree is not None:
        paths_read = _PyPaths(tree)
        away: list = []
        for kind, where, name in paths_read.targets() + _py_extra_targets(tree, paths_read, bool(PATHLIB.search(flat)), away):
            if kind == "?":
                continue
            why = _write_refusal(s, where, cwd, into_name=name if kind == "into" else "", name_known=kind != "dir")
            if why:
                blocks.insert(0, why)
                break
        else:
            for kind, where in away:
                why = _write_refusal(s, where, cwd, name_known=kind != "dir", instructions=False) if kind != "?" else None
                if why:
                    blocks.insert(0, why)
                    break
        verdict = _judge_writes(s, paths_read.targets(), bool(names_case or case_paths or s.in_case(cwd)),
                                "chdir" in flat, cwd)
        if verdict == "control":
            blocks.append(_RULES)
        elif verdict == "keep":
            blocks.append(_KEEP)
        elif verdict == "unseen":
            asks.append(_PY_UNSEEN)
    moves = PY_DESTROY.search(flat) or (PY_PATH_MOVE.search(flat) and PATHLIB.search(flat))
    if moves and not (names_case or case_paths):
        # Named relatively: where it lands depends on the folder it runs in (C2).
        rel = [l for l in lits if l and len(l) < 300 and not l.startswith(("/", "~", "$")) and ("." in l or "/" in l)]
        if s.in_case(cwd) or (cwd is None and any(s.found_in_case(l) for l in rel)):
            blocks.append(_KEEP)
    if names_case or case_paths:
        if moves:
            blocks.append(_KEEP)
        if tree is None and _py_writes(code):
            # It won't parse, so judge by its words: whole paths, and a folder joined with a name.
            files = [p for p in case_paths if not os.path.isdir(p)]
            for d in (p for p in case_paths if os.path.isdir(p)):
                files += [c for c in (_real(os.path.join(d, l)) for l in lits
                                      if l and len(l) < 300 and not l.startswith(("/", "~", "$")) and ("." in l or "/" in l))
                          if s.in_case(c) and not os.path.isdir(c)]
            if any(os.path.isfile(p) for p in files):
                blocks.append(_KEEP)
            elif not files:
                asks.append(_PY_UNSEEN)
        if PY_SHELL.search(flat):
            reach = _command_literals(tree, lits)       # only the text that can reach a command (not XML, prose, docstrings)
            inner = Shell(s, cwd)                       # a command given as a list of words: ["touch", path], read in order
            inner.run(shlex.join([l for l in reach if l and "\n" not in l]))
            blocks[:0] = inner.hits
            for l in reach:
                inner = Shell(s, None)
                inner.run(l)
                blocks[:0] = inner.hits
                blocks += inner.blocks
                asks += inner.asks
            if not any(PY_SHELL.search(l) for l in lits):
                asks.append(_PY_COMMANDS)
    if PY_SHELL.search(flat) and tree is not None and (names_case or case_paths or s.in_case(cwd)):
        # A command given as a list of words or built from pieces: worked out where the code allows, then judged as a terminal
        # command is (refusals only, never a card). Where the code can't be followed, nothing is added.
        case_dir = (cwd if s.in_case(cwd) else (case_paths[0] if os.path.isdir(case_paths[0]) else os.path.dirname(case_paths[0]))
                    if case_paths else next(iter(s.case_roots), ""))
        said_first, others = _built_command_blocks(s, tree, cwd, case_dir)
        blocks[:0] = said_first
        blocks += others
    if PY_SHELL.search(flat) and re.search(r"\barepo\b", flat):
        # Python that runs a command line and names arepo: its words, read in order, are the command (["arepo", "take-out", "N12"]
        # or "arepo take-out N12"), judged as the shell would judge it.
        for text in [" ".join(lits)] + [l for l in lits if re.search(r"\barepo\b", l)]:
            inner = Shell(s, None)
            inner.run(text)
            blocks += inner.blocks
            asks += inner.asks
    word = s.locked_word(flat)
    if word:
        asks.append(_locked(word))
    return asks


# ---------------------------------------------------------------- the decision

# Hermes names an MCP server's tools mcp__<server>__<tool> (tools/mcp_tool_schema.py, mcp_prefixed_tool_name); older builds
# used mcp_<server>_<tool>. The plug is the server named arepo. Both forms are judged, or the lane lock never fires.
PLUG_TOOL_PREFIXES = ("mcp__arepo__", "mcp_arepo_")


def _server_part(key: str) -> str:
    """A server key as Hermes writes it inside a tool name."""
    return re.sub(r"[^A-Za-z0-9_]", "_", key)


def _plug_tool_name(tool: str, keys=("arepo",)) -> str | None:
    """The plug tool's own name inside a tool name Hermes gives it, or None if the call isn't one of the plug's tools. keys: the
    server keys the plug is registered under (the settings' plug_server_keys)."""
    for key in keys:
        for prefix in ("mcp__" + _server_part(key) + "__", "mcp_" + _server_part(key) + "_"):
            if tool.startswith(prefix):
                return tool[len(prefix):]
    return None


# Every tool name the plug has, as far as the guard classes them: a tool of one of these names under a server key nobody listed
# is taken for the plug's (for the ones that change the record, a table, or a bookmark).
PLUG_KNOWN_CHANGES = PLUG_RECORD | PLUG_PROPOSE | PLUG_BOOKMARK | PLUG_HANDOVER | frozenset(TABLE_OF_TOOL)


def _foreign_plug_tool(tool: str) -> list[str]:
    """For a tool of an MCP server under a key the settings don't list (the case profile may have registered the plug as anything):
    the names of the plug's changing tools (record, proposal, table, bookmark) its name ends with. Hermes names a tool
    mcp__KEY__tool or mcp_KEY_tool, so the plug's own name is the end and must follow an underscore. Empty if it ends with none."""
    low = tool.lower()
    return sorted(n for n in PLUG_KNOWN_CHANGES if low.startswith("mcp_") and low.endswith("_" + n))


# R119: the plug has NO tool that writes email headers (the arrival step and `arepo email-headers-backfill` do). So a tool under a plug key
# the settings LIST (default `arepo`) whose name speaks of email headers or an email thread and is not one of the two reads is not one of
# the plug's: it is judged as a record change, never as a read. The two real names (email_headers, email_thread) are reads.
# Under a key the settings do NOT list, nothing is guessed from a name: such a tool is judged exactly as it was before this feature
# (R119 part 8: the guess blocked an unrelated server's `create_email_thread` and let `emailheadersadd` through).
EMAIL_HEADER_NAME = re.compile(r"email_?headers?|email_?threads?|headers?_?backfill")


def _email_header_write(tool: str, plug_tool: str | None) -> bool:
    """Is this tool call to a tool, under a LISTED plug key, whose name speaks of email headers but is not one of the two reads?
    plug_tool: its name inside a listed plug key, else None (then: never, the name of an unlisted server's tool decides nothing)."""
    if plug_tool is None:
        return False
    name = re.sub(r"[^a-z0-9]+", "_", plug_tool.lower())
    return bool(EMAIL_HEADER_NAME.search(name)) and plug_tool not in PLUG_READS


_EMAIL_HEADER_WRITE_CARD = ("This tool would write email header information into the case record, and Arepo has no such tool: the headers are "
                            "written only when an email arrives and by the command arepo email-headers-backfill, which is yours to run. "
                            "Allow once only if you asked for exactly this (check the call at the end); otherwise Deny.")


def _mark_false(value) -> bool:
    """Is a tool's mark argument really false? Only the JSON false or the text 'false'; anything else, or nothing, is not."""
    return value is False or (isinstance(value, str) and value.strip().lower() == "false")


def _lane_tool(lane: Lane, name: str, args: dict | None = None) -> list[str]:
    """The refusal (as a list of one) for a plug tool called from a lane that doesn't change the record; [] if it may go ahead."""
    if name in PLUG_BOOKMARK:
        if _mark_false((args or {}).get("mark")) or "mark" not in (args or {}):    # left out: the plug's default is false, nothing moves
            return []
        return [lane.refuses_bookmark(f"Call {name} again with mark set to false.")]
    if name in PLUG_HANDOVER:
        return _handover_tool(lane, name, args)
    if name in PLUG_READS or name in PLUG_WORKBENCH:
        return []
    if name in PLUG_PROPOSE:
        return [] if lane.may_propose else [lane.refuses_proposal()]
    if name in TABLE_OF_TOOL:
        return _table_tool(lane, name)
    return [lane.refuses_record()]            # a record tool, or one in no class: never let it by unclassed


def _handover_tool(lane: Lane, name: str, args: dict | None = None) -> list[str]:
    """R143, the hand-over tray: the refusal (as a list of one) for a tray tool, [] if it may go ahead. Any lane may LEAVE a hand-over.
    CLOSING one belongs to the lane it is for: close_handover names that lane in for_lane (the plug checks the name against the
    hand-over itself, so a wrong name closes nothing), and in a lane chat it must be the chat's own lane. The front desk is in no
    lane and is not judged here."""
    if name != "close_handover" or lane.kind not in ("record", "lane", "unknown"):
        return []
    want = str((args or {}).get("for_lane") or "").strip().lower()
    if lane.kind != "unknown" and lane.name and want == lane.name.lower():
        return []
    if lane.kind == "unknown":
        who = "the guard can't tell which lane this chat is in, so it closes no hand-over"
    elif lane.name:
        who = f"this is the {lane.name} lane, and a hand-over is closed by the lane it is for"
    else:
        who = "this chat is in the lanes folder but not in a lane, and a hand-over is closed by the lane it is for"
    return [who + ". For one addressed to this lane, call close_handover again with for_lane set to this lane's name; leave the others "
            "for their own lanes (the front desk can close any)."]


def _table_tool(lane: Lane, name: str) -> list[str]:
    """The refusal (as a list of one) for a table tool called from a lane that doesn't own the table; [] if it may go ahead. The table
    first, then, for the two table tools that propose, may_propose."""
    table = TABLE_OF_TOOL.get(name)
    if table is None:
        return []
    if not lane.may_change(table):
        return [lane.refuses_table(table)]
    if name in PLUG_TABLE_PROPOSE and lane.kind == "lane" and not lane.may_propose:
        return [lane.refuses_proposal()]      # the record lane proposes as it always has; the front desk is not judged here
    return []


def _table_verb(lane: Lane, sub: str | None, unknown: bool) -> list[str]:
    """The same for an Arepo command-line verb, in a lane that is judged for the tables but not locked (the record lane); in a locked
    lane _lane_verb calls this for the table verbs. unknown: the verb is worked out as it runs: in the record lane that is asked on
    the card for an Arepo command it can't read, as it always was (a locked lane refuses it before it gets here)."""
    if unknown:
        return []
    table = TABLE_OF_VERB.get(sub)
    if table is not None and not lane.may_change(table):
        return [lane.refuses_table(table)]
    return []


def _lane_verb(lane: Lane, sub: str | None, unknown: bool, rest: list[str] | None = None) -> list[str]:
    """The same for an Arepo command-line verb. sub is None with no verb at all (arepo --help). rest: the command's words."""
    if unknown:
        return [lane.refuses_record()]        # the verb is worked out as it runs: it may be a record verb
    if sub in CLI_BOOKMARK:
        words = rest or []
        if "--" in words:
            words = words[:words.index("--")]
        if "--no-mark" in words:               # spelled out in full: an abbreviation (--no-m) is not trusted
            return []
        return [lane.refuses_bookmark(f"Call arepo {sub} again with --no-mark.")]
    if sub is None or sub in CLI_READS or sub in CLI_WORKBENCH or sub == "taken-out --show":
        return []
    if sub in TABLE_OF_VERB:
        return _table_verb(lane, sub, False)
    return [lane.refuses_record()]            # a record verb, or one in no class


_CARD_HEAD = re.compile(r"^\s*Decision card\s+([A-Za-z0-9]+)\b")
_CARD_REF = re.compile(r"Decision card\s+([A-Za-z0-9]+)\b.*?\bitem\s+([A-Za-z0-9()]+)\s*[—–-]+\s*(.*?)\s*\bAnswer:\s*(.+?)\s*$", re.S)


def _card_words(text: str) -> str:
    """Words compared as words: quotes, backslashes and spacing don't count."""
    return " ".join(re.sub(r'[\\"“”‘’\']', "", str(text)).split()).strip(" .").lower()


def _chat_user_texts(s: Settings, session: str) -> list[str]:
    """What Andy typed in this chat, from the WebUI's own saved copy of it (the AI's box can't reach that folder). [] if unknown."""
    if not s.chat_files or not re.fullmatch(r"[A-Za-z0-9_-]{4,80}", session or ""):
        return []
    path = os.path.join(s.chat_files, session + ".json")
    try:
        if os.path.getsize(path) > 50_000_000:
            return []
        with open(path, encoding="utf-8") as f:
            saved = json.load(f)
    except (OSError, ValueError):
        return []
    if not isinstance(saved, dict):
        return []
    texts = []
    for m in saved.get("messages") or []:
        if isinstance(m, dict) and m.get("role") == "user":
            c = m.get("content")
            if isinstance(c, list):
                c = " ".join(x.get("text", "") for x in c if isinstance(x, dict))
            if isinstance(c, str):
                texts.append(c)
    if isinstance(saved.get("pending_user_message"), str):
        texts.append(saved["pending_user_message"])
    return texts


def _card_answer_matches(s: Settings, session: str, words: list[str]) -> str:
    """R162. A decision-edit (the words after `arepo`) that records, as Andy's, exactly the answer he gave on a decision card in this
    same chat: the card's code, the item, its question and his answer, word for word. Returns what it records ('card X item N: Y'),
    or '' when anything differs, so the card is shown as before. Only --answer, --status answered, --who naming him, --why and --db
    may be given: a call that also rewrites the question or what it holds up is asked."""
    try:
        k = words.index("decision-edit")
    except ValueError:
        return ""
    opts, pos, i, rest = {}, [], 0, words[k + 1:]
    while i < len(rest):
        w = rest[i]
        if w.startswith("--"):
            name, eq, val = w.partition("=")
            if not eq:
                if i + 1 >= len(rest):
                    return ""
                val, i = rest[i + 1], i + 1
            if name in opts or name not in ("--answer", "--status", "--who", "--why", "--db"):
                return ""
            opts[name] = val
        else:
            pos.append(w)
        i += 1
    if len(pos) != 1 or "--answer" not in opts or not s.names_owner(opts.get("--who")):
        return ""
    if opts.get("--status") not in (None, "answered"):
        return ""
    ref = _CARD_REF.search(opts["--answer"])
    if not ref:
        return ""
    code, item, question, answer = ref.group(1), ref.group(2), _card_words(ref.group(3)), _card_words(ref.group(4))
    if not answer:
        return ""
    for text in _chat_user_texts(s, session):
        head = _CARD_HEAD.match(text)
        if not head or head.group(1) != code:
            continue
        lines = [l.strip() for l in text.splitlines()]
        for n, line in enumerate(lines[:-1]):
            m = re.match(r"^([A-Za-z0-9()]+)\s+[—–-]+\s+(.*)$", line)
            if not m or m.group(1) != item:
                continue
            got = re.match(r"^↳\s*Answer:\s*(.*)$", lines[n + 1])
            if not got or _card_words(got.group(1)) != answer:
                continue
            asked = _card_words(m.group(2)).rstrip("…").strip()
            if question and asked and not (question.startswith(asked) or asked.startswith(question)):
                continue
            return f"Andy's answer on decision card {code}, item {item}: {got.group(1).strip()}"
    return ""


def _card_answers_in_command(s: Settings, session: str, text: str, expected: int) -> list[str]:
    """R162. The command as typed (not the guard's lower-cased reading of it), cut at ; && || | and newlines. Every arepo
    decision-edit in it must record an answer Andy gave on a card in this chat (_card_answer_matches), and their number must be the
    number the guard asked about; otherwise [] and every card stays."""
    try:
        lex = shlex.shlex(text, posix=True, punctuation_chars=";&|")
        lex.whitespace_split = True
        lex.commenters = ""
        words = list(lex)
    except ValueError:
        return []
    found, seg = [], []
    for w in words + [";"]:
        if w and set(w) <= set(";&|\n"):
            if "decision-edit" in seg:
                if seg[0] != "arepo" or seg.index("decision-edit") != 1:
                    return []
                said = _card_answer_matches(s, session, seg)
                if not said:
                    return []
                found.append(said)
            seg = []
        else:
            seg.append(w)
    return found if len(found) == expected else []


def decide(payload: dict, s: Settings, state: dict | None = None) -> tuple[dict | None, str | None]:
    """The guard's answer for one call, and the working folder to remember for the chat (if any)."""
    tool = str(payload.get("tool_name") or "")
    args = payload.get("tool_input") or {}
    if not isinstance(args, dict):
        args = {}
    session = str(payload.get("session_id") or "")
    remembered = (state or {}).get(session, {}).get("cwd")
    blocks: list[str] = []
    asks: list[str] = []
    new_cwd = None
    # The lane this chat is in, from the chat's own project folder (never the payload's cwd, which is the server's folder).
    # The shell-hook path has no chat_folder: unknown.
    s.lane = s.lane_for(payload.get("chat_folder"))

    if tool in ("terminal", "process_manage"):
        text = str(args.get("command") or args.get("data") or "")
        workdir = args.get("workdir")
        # Where the command runs: its own workdir, else the folder this chat last cd'd into. Hermes's own
        # folder says nothing about the chat's terminal, so it isn't used: unknown is safer.
        start = _real(workdir) if workdir else remembered
        scripts = _session_scripts(state or {}, session)
        sh = Shell(s, start, scripts, files_notes=True)
        sh.run(text)
        blocks += sh.blocks
        asks += sh.asks
        if sh.card_ticks:                                 # R162: Andy's own card answer, recorded word for word, needs no second card
            said = _card_answers_in_command(s, session, text, len(sh.card_ticks))
            if said:
                for card, _words in sh.card_ticks:
                    if card in asks:
                        asks.remove(card)
                _log(s, payload, {"action": "let", "message": "Record guard let decision-edit through with no card: it records " + "; ".join(said)})
        if scripts & sh.wrote and state is not None:      # a script written over since it was judged is judged again
            _remember_scripts(state, session, scripts - sh.wrote)
        if re.search(r"\bpython[\d.]*\b", text):   # Python fed in by a heredoc or a pipe
            for code in [m.group(3) for m in HEREDOC.finditer(text)] or [text]:
                asks += python_findings(s, code, blocks, cwd=sh.cwd)
        if tool == "terminal" and not workdir and sh.cwd != start:
            new_cwd = sh.cwd or ""
        # Judged by what the command writes, deletes, moves or empties, read from the command itself: a listing that names the
        # rules folder and sends errors to /dev/null changes nothing (Fable's report of 11 November 2026).
        if any(s.is_control(p) for p in sh.wrote | sh.removed):
            blocks.append(_RULES)
    elif tool == "execute_code":
        asks += python_findings(s, str(args.get("code") or ""), blocks)
    elif tool in ("write_file", "patch"):
        # Every file the call reaches: write_file's path; patch's path; and, in patch's other mode, every file its text names
        # (*** Update/Add/Delete File: and *** Move File: a -> b, read as Hermes reads them, and read whether or not the call
        # says mode=patch). How each is reached: "new" may only make a new file; "edit" changes one; "gone" deletes or moves.
        reach: list[tuple[str, str]] = []
        if args.get("path"):
            reach.append((str(args["path"]), "new" if tool == "write_file" else "edit"))
        if tool == "patch" and args.get("patch"):
            text = str(args["patch"]).replace("\r", "")
            for m in _V4A_ONE.finditer(text):
                reach.append((m.group(2).strip(), {"update": "edit", "add": "new"}.get(m.group(1).lower(), "gone")))
            for m in _V4A_MOVE.finditer(text):
                reach += [(m.group(1).strip(), "gone"), (m.group(2).strip(), "new")]
        for raw, how in reach:
            # An instructions file in a case folder, or anything in the Lanes folder: refused, said first.
            why = _write_refusal(s, raw, None, instructions=how != "gone")
            if why:
                blocks.insert(0, why)
            if not raw.startswith("/") or "$" in raw:
                # A short path lands in the folder the chat's terminal last finished in, in the box, never in Hermes's own
                # folder on Sonic, and the guard can't be sure which folder that is (a cd in a batch, a subshell, a failed
                # cd). A path starting with ~ means the box's home, not Sonic's, and the file tools don't expand $HOME at
                # all. So each is refused: the full path makes plain where the file goes. Found 16 November 2026 (R94).
                extra = ""
                if s.found_in_case(raw):
                    extra = " That name may already be a case file; a new file needs a new name."
                elif s.profile_dir and s.is_control(_real(os.path.join(s.profile_dir, raw))):
                    extra = " If you meant the profile's own rules, those are Andy's."
                blocks.append(_SHORT + extra)
                continue
            # Deleting or moving acts on the entry itself, never on what a shortcut points to: so its own folder is resolved
            # and its name kept. What it points to is judged too, which can only add a refusal.
            seen = [_real(raw)]
            if how == "gone":
                seen.append(os.path.join(_real(os.path.dirname(raw.rstrip("/")) or "/"), os.path.basename(raw.rstrip("/"))))
            for p in seen:
                if s.is_control(p):
                    blocks.append(_RULES)
                elif s.in_case(p) and (how != "new" or os.path.lexists(p)):
                    blocks.append(_KEEP)
        p = _real(reach[0][0]) if reach and reach[0][0].startswith("/") else ""
        word = next((w for raw, _ in reach if (w := s.locked_word(os.path.basename(raw.rstrip("/"))))), None)
        if word and not blocks:
            asks.append(_locked(word, "writes"))
        scripts = _session_scripts(state or {}, session)
        code = str(args.get("content") or "")
        if tool == "write_file" and not blocks and _is_script(p, code):
            found = _judge_script(s, p, code, blocks)
            asks += found
            if not blocks and not found and state is not None:
                _remember_scripts(state, session, scripts | {p})           # judged: running it later needs no card
        elif tool == "patch" and state is not None and (gone := scripts & {_real(r) for r, _ in reach if r.startswith("/")}):
            _remember_scripts(state, session, scripts - gone)              # patched: judged again when it runs
    elif tool in ("read_file", "search_files"):
        target = str(args.get("path") or "")
        word = s.locked_word(os.path.basename(target.rstrip("/"))) or (tool == "search_files" and s.locked_word(str(args.get("pattern") or "")))
        if word:
            asks.append(_locked(word))
    elif tool in ("vision_analyze", "video_analyze"):
        src = str(args.get("image_url") or args.get("video_url") or args.get("path") or "").strip()
        if src and not re.match(r"(?i)(https?|data):", src):
            local = _flatten_home(src[7:] if src.lower().startswith("file://") else src, s.home)
            p = _real(local) if os.path.isabs(local) else None
            if p is None or not (s.in_case(p) or s.in_media(p)):
                blocks.append(_MEDIA)
    elif tool == "cronjob_manage":
        if str(args.get("action") or "").lower() in CRON_CHANGES:
            asks.append(_SCHEDULE)
    elif tool == "skill_manage":
        asks.append(_SKILL_SAVE if _skill_only_saves(args) else _SKILL)
    elif tool.startswith("mcp_"):
        low = tool.lower()
        plug_tool = _plug_tool_name(tool, s.plug_server_keys)
        foreign = _foreign_plug_tool(tool) if plug_tool is None else []
        if foreign:
            # Not the key the settings name: if the name ends like one of the plug's changing tools, it is judged as that tool
            # would be (the worst of the names it ends with), so the plug under another key is locked as well.
            for name in foreign:
                if s.lane.locked:
                    blocks += _lane_tool(s.lane, name, args)
                elif s.lane.judges_tables:
                    blocks += _table_tool(s.lane, name) + _handover_tool(s.lane, name, args)
        if s.lane.locked and plug_tool is not None:
            blocks += _lane_tool(s.lane, plug_tool, args)
        elif s.lane.judges_tables and plug_tool is not None:
            blocks += _table_tool(s.lane, plug_tool) + _handover_tool(s.lane, plug_tool, args)      # the record lane: its tables, and whose hand-over it closes
        if _email_header_write(tool, plug_tool):
            if s.lane.locked:
                blocks.append(s.lane.refuses_record())
            else:
                asks.append(_EMAIL_HEADER_WRITE_CARD)
        if (plug_tool == "check_authority" or "check_authority" in foreign) and not blocks and s.names_owner(args.get("filed_by")):
            asks.append(_as_yours_check(args.get("authority_id")))             # P10: recorded under the person's name is his word, so his card
        if re.search(r"mail|gmail|email|smtp|outlook", low) and (
                re.search(r"send|forward", low) or (re.search(r"reply", low) and "draft" not in low)):
            blocks.append("Email goes out only from Andy: save it as a draft instead. Sending, replying and forwarding are blocked.")
        if "panerelay" in low:
            asks.append(_PANERELAY)

    if s.lane.locked and not blocks and any(a in LANE_RECORD_ASKS for a in asks):
        # Something that may change the record where the guard can't tell which verb or which tool (a database opened directly,
        # Arepo's own code, a sub-command worked out as it runs, shell it can't read): a lane that doesn't change the record
        # is refused, not asked.
        blocks.append(s.lane.refuses_record())
    if blocks:
        return {"action": "block", "message": "Record guard: " + blocks[0]}, None
    # The one switch point: case-folder work is let through (and logged); only the other reasons make a card.
    let = list(dict.fromkeys(a for a in asks if _case_folder_work(a)))
    asks = [a for a in asks if not _case_folder_work(a)]
    if let and not asks:
        _log(s, payload, {"action": "let", "message": "Record guard let this through with no card: " + " ".join(let)})
    if asks:
        record = [a for a in asks if any(w in a for w in RECORD_WORDS)]
        # Hermes answers its own approvals with approvals off, under --yolo or /yolo, and in a one-shot (-z) run.
        # The plugin reads that from Hermes itself ("approvals_bypassed"); if it can't tell, it says so (None).
        # Whatever the card is about, with nobody there to answer it, the answer is no (the outside review's C6): a card
        # is only worth something if a person reads it.
        bypassed = payload.get("approvals_bypassed")
        off = bool(bypassed) or _approvals_off(s)
        unknown = bypassed is None and "approvals_bypassed" in payload
        if off or unknown:
            why = ("approvals are switched off, or this run answers its own approvals (--yolo, /yolo or -z)"
                   if off else "it can't confirm a person will be asked")
            what = "nothing that changes the record goes through" if record else "nothing the guard would ask Andy about goes through"
            return {"action": "block", "message": f"Record guard: {why}, so {what}. "
                    "Ask Andy to do it in a WebUI chat with approvals on."}, None
        seen = list(dict.fromkeys(asks))
        if let:
            _log(s, payload, {"action": "let", "message": "Record guard let this part through (the card shows the rest): " + " ".join(let)})
        # An approval covers this exact call only, so "always" can never wave through a later, different tick.
        # A locked paper being read is the exception: "Allow session" would cover that one file for the chat.
        # The cards still say Allow once: one rule Andy keeps without thinking about scopes.
        if tool in ("read_file", "search_files") and all("Valuation lock" in a for a in seen):
            scope = "lock\0" + _real(str(args.get("path") or ""))
        else:
            scope = tool + "\0" + json.dumps(args, sort_keys=True, default=str)
        digest = hashlib.sha256(scope.encode()).hexdigest()[:20]
        # The approval card shows this message, so it carries the call itself: the person sees which tick it is.
        what = str(args.get("command") or args.get("code") or args.get("path") or args.get("data") or args.get("action") or "")
        what = " ".join(what.split())
        if len(what) > CARD_LIMIT:      # a call too long to show whole can't be judged from the card (the outside review's C5)
            shown = (f" This call is too long to show here whole ({len(what):,} characters), so you can't see all of it: Deny, and "
                     f"tell Hermes to break it into shorter steps. It begins: {what[:300]}…")
        else:
            shown = f" The call: {what}" if what else ""
        every = " Allow once only if every part is fine." if len(seen) > 1 else ""
        return {"action": "approve", "message": "Record guard: " + " ".join(seen) + every + _NEVER + shown,
                "rule_key": f"record-guard-{digest}"}, new_cwd
    return None, new_cwd


_MEDIA = ("The image and video tools look only at files in the case folder, the chat's attachments and "
          "Hermes's own caches. Give the file's full path in the case folder.")

_RULES = ("The AI can't change the rules it runs under: the profile's config, SOUL, hooks, skills, "
          "reference notes or changelog, or Hermes's own settings. Andy does that in a build session.")


def _approvals_off(s: Settings) -> bool:
    if os.environ.get("HERMES_YOLO_MODE", "").strip().lower() in ("1", "true", "yes", "on"):
        return True
    if not s.profile_dir:
        return False
    try:
        text = Path(s.profile_dir, "config.yaml").read_text(encoding="utf-8")
    except OSError:
        return False
    block = re.search(r"^approvals:\s*\n((?:[ \t]+.*\n?|\s*\n)*)", text, re.M)
    if not block:
        return False
    mode = re.search(r"^[ \t]+mode:\s*['\"]?(\w+)", block.group(1), re.M)
    return bool(mode) and mode.group(1).lower() in ("off", "false", "no")


# ---------------------------------------------------------------- running as a hook

def _load_state(s: Settings) -> dict:
    if not s.state_dir:
        return {}
    try:
        return json.loads(Path(s.state_dir, "cwd.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_state(s: Settings, state: dict) -> None:
    if not s.state_dir:
        return
    week = time.time() - 7 * 86400
    state = {k: v for k, v in state.items() if isinstance(v, dict) and v.get("t", 0) > week}
    os.makedirs(s.state_dir, exist_ok=True)
    tmp = Path(s.state_dir, f"cwd.json.{os.getpid()}")
    tmp.write_text(json.dumps(state), encoding="utf-8")
    os.replace(tmp, Path(s.state_dir, "cwd.json"))


def _log(s: Settings, payload: dict, answer: dict) -> None:
    if not s.log:
        return
    try:
        args = payload.get("tool_input") or {}
        what = args.get("command") or args.get("code") or args.get("path") or args.get("data") or args.get("action") or ""
        ops = args.get("operations")
        if not what and isinstance(ops, (list, tuple)):      # a skill_manage call: which skills, and what was done to each
            what = "; ".join(f"{o.get('action')} {o.get('name')}" for o in ops if isinstance(o, dict))
        line = {"at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "session": payload.get("session_id"),
                "tool": payload.get("tool_name"), "answer": answer["action"], "why": answer["message"],
                "call": str(what)[:400]}
        os.makedirs(os.path.dirname(s.log), exist_ok=True)
        with open(s.log, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(line, ensure_ascii=False) + "\n")
    except OSError:
        pass


QUICK_PASS = frozenset({"terminal", "process_manage", "execute_code", "write_file", "patch", "read_file", "search_files",
                        "skill_manage", "cronjob_manage", "vision_analyze", "video_analyze"})


def respond(payload: dict, settings_path: str | Path) -> dict | None:
    """The whole answer for one call, as Hermes wants it: None, or an approve or block directive.
    Shared by the shell hook (main) and the in-process plugin. Fails closed, except for plain reads."""
    tool = str(payload.get("tool_name") or "")
    if tool not in QUICK_PASS and not tool.startswith("mcp_"):
        return None
    try:
        s = Settings(json.loads(Path(settings_path).read_text(encoding="utf-8")))
        state = _load_state(s) if tool in ("terminal", "write_file", "patch") else {}
        before = json.dumps(state, sort_keys=True)
        answer, new_cwd = decide(payload, s, state)
        if new_cwd is not None and payload.get("session_id") and (answer is None or answer["action"] == "approve"):
            entry = state.setdefault(str(payload["session_id"]), {})
            entry.update({"cwd": new_cwd or None, "t": time.time()})
        if json.dumps(state, sort_keys=True) != before:
            _save_state(s, state)
        if answer:
            _log(s, payload, answer)
        return answer
    except Exception as exc:
        if tool in ("read_file", "search_files"):
            return None
        return {"action": "block", "message": f"Record guard: it hit an error and refused this to be safe ({type(exc).__name__}: {exc})."}


def main(argv: list[str]) -> int:
    settings_path = HERE / "record_guard.json"
    if "--settings" in argv:
        settings_path = Path(argv[argv.index("--settings") + 1])
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else {}
    except ValueError as exc:
        print(json.dumps({"action": "block", "message": f"Record guard: it couldn't read the call ({exc})."}))
        return 0
    answer = respond(payload, settings_path)
    if answer:
        print(json.dumps(answer))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
