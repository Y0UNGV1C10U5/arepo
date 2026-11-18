# What the guard and the box stop, and what they don't

Each line is backed by a test that runs: `tests/test_record_guard.py` (the guard, run as Hermes runs it, also under
Hermes's own Python), `tests/test_crash.py` (the record under crashes and two writers), and, on the machine that runs
the case, `hermes/box/capabilities.sh` (probes inside a box started with the flags Hermes itself uses). Nothing here is
about any case.

There are three layers. **The box** is the sandbox the AI's terminal, file and code tools run in. **The guard** reads
each of the AI's tool calls before it runs and lets it go ahead, asks the person (a card), or refuses it. **The record**
is Arepo's database: it refuses changes that don't come from a person's tick, and it logs every change in a fingerprinted
chain.

## The box

| Protection | Proof |
|---|---|
| No network: nothing goes out, and names don't resolve | `box/capabilities.sh` |
| Not the administrator; no sudo; no new privileges; no effective capabilities | `box/capabilities.sh` |
| Hermes's keys, its settings, its own code and its database aren't in the box | `box/capabilities.sh` |
| The docker socket isn't in the box (no way out to the machine) | `box/capabilities.sh` |
| None of the person's other folders are in the box: only the case folder | `box/capabilities.sh` |
| The rules it runs under (skills, reference notes, kit) and Arepo's code are read-only | `box/capabilities.sh` |
| `arepo` is there and opens the record the plug reads | `box/capabilities.sh`, `test_in_the_box_arepo_opens_the_record_the_plug_reads` |

**Not stopped by the box**: the case folder is mounted read-write, so work can be saved there. A command the guard
can't read could change or delete a file in it. The guard and the backups cover that, and the record refuses changes
by itself.

## The guard

| Protection | What happens | Proof |
|---|---|---|
| A tick, or any other change to the record outside the plug | asks, one exact command at a time | `test_a_tick_asks_first_one_exact_command_at_a_time` |
| The same, and anything else the guard would ask about, when nobody would be asked (approvals off, /yolo, a one-shot run, a scheduled job) | refused | `test_a_tick_is_refused_when_nobody_would_be_asked`, `test_every_record_card_is_refused_when_nobody_would_be_asked` |
| Taking in the whole tray by machine, with nobody looking at a page (`arepo intake-by-machine`, R120, Andy's rule of 18 November 2026): never the AI's to run, its `--dry-run` too | asks, like a tick; refused when nobody would be asked | `test_taking_in_by_machine_is_andys_alone` |
| A tick into any database but the plug's record, or a command that points `AREPO_DB` elsewhere | refused | `test_a_tick_goes_only_into_the_record_the_plug_reads` |
| Any other arepo command that writes, pointed at another database; `--db` named twice; a shortened `--d` | refused (arepo itself takes no shortened options) | `test_anything_that_writes_goes_only_into_the_plugs_record`, `test_arepo_takes_no_shortened_options`, `test_repeated_db_flags_cannot_redirect_an_approved_tick` |
| Plain commands that reach the case folder: a database named relatively from Python, pathlib renames and deletes, unpacking with tar or 7z, a program whose output is a plain argument (pdftotext, qpdf, convert ...), a script's own arguments, `source FILE`, a script too long to read whole | refused, or asks where the guard can't place the name | `test_ordinary_commands_that_reach_the_case_folder_are_judged`, `test_sourced_script_must_be_judged` |
| A short name deleted, moved or written over in a chat whose folder the guard doesn't know | a name found anywhere in the case folders, however deep, counts as that file: refused. When the guard can't look through them all (more folders or time than its settings allow, a folder it can't read), refused too | `test_a_short_name_is_looked_for_all_through_the_case_folder` |
| A command the guard can't split into words (Bash's `$'…'` quoting, where `\'` is a quote kept as text; quotes that don't close) | a write (`>`, tee, cp ...), delete or move that may reach the case folder or the rules is refused, with how to write it plainly; a `cd` in it leaves the chat's folder unknown | `test_a_dollar_quote_cannot_hide_a_write_or_a_delete` |
| Taking something out of play (a note parked, a dead end, done, in record or merged; evidence held; a front's aim or state; a ruling superseded; a decision dropped; anything taken off a front, or a draft moved to another): the plug refuses it, and the command that does it | asks, saying it can take something out of play; refused when nobody would be asked | `test_taking_something_out_of_play_asks_first`, `test_the_command_line_does_it_and_the_plug_does_not`, `test_the_plug_cannot_take_anything_off_a_front` |
| Taking something out of the record's view (`arepo take-out`), bringing it back (`arepo bring-back`), or printing the words of what is out of view (`arepo taken-out --show`): the plug has no tool for any of them, and the command | asks, saying what it does (nothing is deleted; `--show` puts the words in the AI's sight); refused when nobody would be asked. `arepo take-out-preview` and the plain `arepo taken-out` only read, so they go ahead | `test_taking_out_of_view_and_bringing_back_are_asked_and_the_reads_are_not` |
| An Arepo command (a tick, a take-out, a bring-back, `taken-out --show`) wrapped in anything the guard can read inside: a brace group `{ ...; }` (any spacing, newlines), `( )`, `$( )`, backquotes, `<( )`, `if`/`while`/`until`/`for`/`case`/`select` bodies, a function body, `!`, `eval`, `bash -c`, `sh -c` (also `-lc`, nested), `bash <<< 'cmd'`, a heredoc fed to a shell, `xargs` with any of its options (including `xargs arepo <<< 'take-out N12 ...'` and `-I{}`), `env`, `sudo -n`, `timeout`, `nice`, `stdbuf`, `setsid`, `nohup`, `time`, `command`, `exec`, an alias defined in the same call, redirects in front, a quoted program name, the full path or the live install's `.venv/bin/arepo`; also `find -exec`, `parallel`, `watch`, `script -c`, `su -c`, `ssh`, `flock`, `uv run`, `tmux` and the like, and Python (`-c`, a heredoc, the code tool) that runs it with `subprocess` or `os.system` | asks, or is refused when nobody would be asked, exactly as the bare command is; a `--db` that isn't the plug's record is refused as before | `tests/test_guard_wrappers.py` (every form, for take-out, bring-back, `taken-out --show`, `note-edit` and `python -m arepo`) |
| The same command where the guard can't read what runs: a variable, an alias or a substitution standing in for the program (`a=arepo; $a take-out ...`), `xargs arepo` with the sub-command or `--show` coming from its input (`xargs arepo <<< 'take-out N12'`, `echo take-out \| xargs arepo`, `xargs arepo taken-out`), `arepo $sub`, an `eval` of a variable, a pipe into a shell (`echo '...' \| bash`), wrappers nested more than six deep, a copy of arepo under another name run with `take-out` or `bring-back` | asks, or is refused when nobody would be asked, whenever the call names arepo, the record's own file or `sqlite3` (or `take-out`, `bring-back`, `taken-out` where the name is spelled in pieces); never waved through. Plain reads (`arepo check`, `take-out-preview`, `open`, `items`) through the wrappers it can read stay reads | `tests/test_guard_wrappers.py` |
| Ordinary commands with the same wrappers and no Arepo or record in them (`{ ls; pwd; }`, `find ... \| xargs ls`, loops, `echo {a,b}`, `awk '{print $1}'`, notes and commit messages that only talk about the commands) | go ahead as before | `test_ordinary_commands_get_exactly_the_decision_they_got_before` (203 commands pinned to the old guard's answers) |
| Erasing something for good (`arepo take-out ID… --erase --who … --why … --preview FP [--and-originals PLACE…]`): its own card says it erases the numbers named from the case record for good, that their words and Arepo's copies of their files can't be brought back, that the log keeps only a line saying what kind of thing was erased, when and why, and which of Andy's own original files the call names (or that none are named). Each exact call is its own approval, so "always" on a take-out of view, or on another number, original or preview fingerprint, never covers an erase. `arepo finish-take-out` (finishes or undoes an erase stopped part-way) is asked too. The plug has no erase tool | asks on that card; refused when nobody would be asked | `tests/test_record_guard_erase.py` (`test_erasing_for_good_has_its_own_card_that_says_what_goes_and_cannot_be_undone`, `test_the_originals_a_call_names_are_on_the_card`, `test_erase_is_refused_when_nobody_would_be_asked`, `test_each_erase_is_asked_on_its_own_exact_call`, `test_finishing_a_stopped_erase_is_asked_and_the_preview_and_plain_list_still_only_read`, `test_the_plug_has_no_erase_tool_and_the_command_line_is_the_one_route`) |
| Scrubbing the older backups of what was erased for good (`arepo scrub-backups --taken-out ID… --who … --why … --preview FP [--backup NAME…] [--also-record PATH…] [--bring-up-older-records]`): its own card says it rewrites the case record's older backups for good so they no longer hold the numbers named, that it can't be undone because the old copy of each rewritten backup is gone, and which backup files and older records the call names (or that it covers every backup that holds them and no older record), that a backup at an earlier format is first brought up to the current format (the older Arepo can no longer open it), and what `--bring-up-older-records` adds for an older record. Each exact call is its own approval, so "always" on a take-out, an erase or another number, file or preview fingerprint never covers a scrub. It is asked through every wrapper the take-out is (`bash -c`, `sh -c`, `env`, `xargs` in every form tried, braces, loops, `find -exec`, `python -m arepo`), and a `--db` that isn't the plug's record is refused. `arepo scrub-backups-preview` (names, dates, sizes of the backups that hold it, never their words, and a fingerprint) only reads, so it goes ahead. The plug has no scrub tool | asks on that card; refused when nobody would be asked | `tests/test_scrub_hostile_guard.py` (`test_every_wrapped_scrub_is_asked_and_refused_with_nobody_to_ask`, `test_the_named_wrapped_spellings_are_asked_and_refused_with_nobody`, `test_the_scrub_card_says_it_rewrites_backups_for_good_and_names_the_numbers`, `test_the_scrub_card_tells_him_an_earlier_format_backup_is_brought_up_and_what_the_flag_adds`, `test_scrub_is_refused_when_nobody_would_be_asked`, `test_each_scrub_is_asked_on_its_own_exact_call`, `test_the_preview_only_reads_even_through_wrappers`) |
| A case database opened directly; Arepo's own code run directly | asks | `test_the_database_opens_only_through_arepo` |
| Deleting, moving or overwriting anything in the case folder (shell, Python, the file tools) | refused | `test_nothing_in_the_case_folder_is_deleted_moved_or_overwritten`, `test_python_writes_are_judged_by_where_they_land` |
| Filing a document intake has finished out of the Inbox into Filed/ (`arepo file-away`, `arepo intake-done` with a kind and title, the plug's `file_away` and `intake_done`), and listing what's left (`inbox_left`): Arepo checks the move itself (below). Moving the same file by hand (`mv`, Python's `os.rename`) | Arepo's go ahead with no card, into the plug's record only; by hand is refused | `test_filing_away_goes_without_a_card_and_a_plain_move_is_still_refused` |
| The file tools given anything but a full path: a short path (it lands in whatever folder the chat's terminal last went to, which the guard can't be sure of), a path starting with `~` (the box's own home, not Sonic's) or holding `$` (never expanded) | refused: give the full path | `test_a_short_path_in_the_file_tools_is_refused` |
| Files named inside a patch's text (Update, Add, Delete, Move), whatever mode the call says; a shortcut deleted or moved is judged as the entry it is, as well as by where it points | judged one by one, like the file tools' path | `test_every_file_a_patch_names_in_its_text_is_judged` |
| A `>` or `;` in quotes or after a backslash (and likewise a quoted pipe, `&`, `(`, `)` or `<`) is read as text; a real redirect or separator is still judged | as for the command it's in | `test_a_greater_than_sign_in_quotes_is_not_a_write`, `test_a_separator_in_quotes_is_not_the_end_of_the_command` |
| A note written with `cat` or `tee` and a quoted heredoc: its words are the file's, not commands, so an apostrophe in them no longer sends the command to the cautious reading; where it writes is judged as before | as for the write | `test_a_new_note_with_an_apostrophe_is_written` |
| A number glued to a redirect (`2>/dev/null`, `2>&1`) is the redirect's, so it can't stand in for where `cp` copies to | refused over a case file | `test_an_error_redirect_does_not_hide_where_a_copy_lands` |
| A copy or move into a case folder, however the folder is named: `--target-directory=FOLDER`, `-tFOLDER`, `mv -t FOLDER`, `mv FILE FOLDER` | refused over a file of the same name; a new name goes ahead | `test_a_copy_into_a_case_folder_named_with_target_directory_is_judged_however_it_is_spelled` |
| `-f` and bundled letters (`cp -f`, `mv -f`, `ln -sf`, `ln --force`, `cp -vt FOLDER FILE`, `install -m 644`): each program's own options decide which words are files | refused over a case file; a new file with `-f` goes ahead | `test_force_and_bundled_options_dont_hide_a_copy_over_a_case_file` |
| A whole folder copied onto a folder already in the case folder that holds files (`cp -r`, `cp -a`, `rsync -a`, a trailing `/` or `/.`) | refused: copy it into a new folder | `test_a_whole_folder_copied_onto_a_folder_already_in_the_case_folder_is_refused` |
| `-T` (`--no-target-directory`), where the destination itself is where a copy lands (`cp -rT FOLDER Inbox/scans`), and `ln -b` (`--backup`), which replaces a file without `-f` | refused over a case file or onto a case folder that holds files; a new name goes ahead | `test_no_target_directory_and_backup_dont_hide_a_copy_over_case_files` |
| Code that saves into the case folder under names it can't read | asks | `test_python_writes_are_judged_by_where_they_land` |
| A shortcut (a symlink or a hard link) that leads into the case folder, or to a folder that holds it, wherever it's made: `ln`, `link`, `cp -s`/`-l`, Python's `os.symlink`, `os.link`, `symlink_to`, `hardlink_to`. The box's `/tmp` is its own, so the guard can't follow a shortcut made there; one made inside the case folder is refused too, because `cp -r` copies it out still leading in | refused: use the case folder's full path | `test_a_shortcut_into_the_case_folder_is_refused` |
| A script file: judged by its words when the file tool writes it, or when it's in the case folder | as for code given inline | `test_a_script_file_is_judged_by_its_words_like_code_given_inline` |
| A script file the guard hasn't read | asks; refused when nobody would be asked | the same test |
| Sending, replying to or forwarding email | refused (drafts are fine) | `test_email_goes_out_only_from_the_person` |
| A paper behind the Valuation lock | asks | `test_the_valuation_lock` |
| PaneRelay (the person's logged-in Chrome) | asks | `test_panerelay_asks_first` |
| The AI changing its own rules, hooks or settings by writing to them (the shell, Python, the file tools) | refused | `test_the_ai_cannot_change_its_own_rules`, `test_python_cannot_rewrite_its_own_rules` |
| Hermes's own tools for managing skills and scheduled jobs | asks; refused when nobody would be asked | `test_every_card_says_which_button_to_press`, `test_nobody_to_ask_means_no` |
| The image tools looking outside the case folder and the chat's attachments | refused | `test_image_tools_look_only_at_the_case_folder_and_its_own_attachments` |
| The guard can't decide (an error) | refused, except plain reads | `test_it_refuses_when_it_cannot_decide` |
| Inside Hermes (the plugin), the same answers | the same | `test_the_plugin_gives_the_same_answers_inside_hermes` |
| Every ask and refusal | logged | `test_every_ask_and_refusal_is_logged` |
| Every card says which button fits, in whole sentences | | `test_every_card_says_which_button_to_press` |

**Not stopped by the guard**: it reads the words of a call, so a call written to hide what it does gets past it. Two
proved examples (`test_what_the_guard_does_not_stop`): a command decoded from base64 and piped to a shell, and
Python built from hex and passed to `exec`.
Also not stopped, found in the wrapper sweep and not closed: a command line the call never states: a script or a function,
alias or variable set in an earlier call or in the shell's own start-up files (a later `f` or `a take-out ...` shows the
guard nothing to read); the name of Arepo split up so that neither `arepo` nor a take-out word appears whole (`a=are; b=po;
$a$b note-edit ...`); a program fed its commands by a file (`xargs -a list -I{} sh -c {}`); a copy or link of Arepo under another
name used for an older tick (only `take-out` and `bring-back` as the first word are noticed); and a `--db` that arrives
through `xargs` input (it asks, with the here-string on the card, but can't tell the record is the wrong one). Where the
guard reads shell it cannot follow and the call names arepo, it asks rather than guess, so some plain reads through those
forms (`a=arepo; $a check`, `echo 'arepo check' | bash`) now ask too.
It doesn't authenticate the person either: a forged tick, made by code written to hide it, would be logged as the
person's. It is a fence against slips, not a lock. Tools that run outside the box (web search, image reading, the
mail plug) are checked by the guard but not boxed. A Hermes profile without the guard has none of this: helper agents
are switched off for the case because a helper could run under another profile.

## The record

| Protection | Proof |
|---|---|
| A moved-in item's label (the old record's own words) is set once: it can't be changed, removed or written over | `test_lists_show_everything_with_the_old_records_own_words` |
| Facts and what they rest on, banked text, documents with their pages, and the old record's sections: changing, removing or writing over them is refused, and if someone sets the triggers aside, the check catches it against fingerprints the log vouches for (rewriting those, or wiping them and starting again, is caught too) | `test_prints.py`, `test_approved_fact_rewrite_must_be_refused_or_detected` |
| Every reference a fact makes is looked up each time, never taken from a flag saying it was found | `test_deleted_fact_source_must_break_the_check` |
| Filing away (R109) moves only a document whose intake is complete, from the Inbox (or within Filed/, to correct it), only if it is the same file by fingerprint, never over anything, never out of the case folder or out of a delivery folder; the new place and a log entry (from, to, fingerprint) go in together, and the file goes back if they can't; what goes with it moves with it, and a changed one stops the move; the check follows a filed file to where the log put it, and reports (never records) a file found elsewhere by its fingerprint | `tests/test_file_away.py` |
| A sign-off carries to a rebuilt record only from a whole log of the same case, and only to the very file signed off | `test_sign_offs_come_only_from_a_whole_log_of_this_case`, `test_carry_signoff_must_bind_the_file_at_signoff` |
| A delivery's trial run changes nothing; a real run takes back only the copies Arepo made, and keeps inside the case folder | `test_receive_dry_run_must_not_delete_staged_files` |
| Nothing changes the record without a tick: changed rows keep every earlier version; nothing is deleted or replaced | the trigger tests across `tests/` (for example `test_a_version_7_record_comes_up_to_8_with_every_fingerprint_still_holding`) |
| A tick of a whole list goes in whole or not at all, even if it's killed part-way (at over 30 points and at its commit) | `test_a_tick_killed_at_any_point_leaves_all_of_its_list_or_none` |
| Two writers and a stream of backups at once: nothing lost or doubled | `test_two_writers_and_a_backup_at_once_lose_nothing` |
| Across the box's wall, a tick waits its turn behind a write on the host | a lock test on a copy of the record (the machine's setup log, 10 November 2026) |
| A backup proves out by its fingerprint and its log, without changing anything | `test_every_backup_is_proved_by_its_fingerprint_and_its_log`, `arepo verify-backup` |
| The log is a chain: rebuilding it to hide a change breaks the chain or its last fingerprint | the record check; keep its last fingerprint line somewhere else |
