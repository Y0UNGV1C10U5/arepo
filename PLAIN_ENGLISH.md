# The plain-English rule

If Andy falls off, the whole thing falls off. Everything Arepo shows a person, and everything the builder reports to Andy, is in plain English.

## The rule

1. Say what the thing is, not what it's called inside the code. "The page that proves it", not "the source reference".
2. No jargon, no code numbers, no abbreviations a non-lawyer wouldn't know. If a technical word has to reach a person, its plain meaning goes in the same sentence.
3. Short sentences. One idea each.
4. Numbers only for things the reader must answer or do, counted 1, 2, 3 across the whole message, so a bare number in a reply is never ambiguous.
5. Errors say what happened and what to do next, in that order. Never a raw error string on its own.
6. Every build sitting ends with a plain-English note in `SITTINGS.md`: what changed, what works, what's next, and any numbered questions.
7. Breaking this rule is a bug, and it gets fixed like one.

## Glossary (the words that keep coming up)

- **The record**: everything Arepo knows about a case. Facts, pages, documents, dates, letters.
- **Fact**: one thing that happened, in one line, with a date and the page that proves it.
- **Page stamp**: the permanent ID printed on every page, like HILL000123. It never changes and is never reused, so it can be cited in court papers.
- **Bank**: the text of every page, kept word for word, so nobody has to re-read the original to know what it says.
- **Tick**: a person approving something into the record. Nothing gets in without one.
- **Proposal**: something an AI (or a person) suggests. It sits outside the record until someone ticks it.
- **Imported**: carried over from the old timeline. Counted as provisional until re-ticked in Arepo.
- **The checker**: a program with no AI in it that checks the whole record and says green or red.
- **The plug**: the socket an AI (Claude, Hermes, anything else) connects to so it can work the case. It can look, suggest facts, keep working notes and take in new documents page by page. It can never make or change a fact.
- **Search result**: a pointer to where something might be. It is not a read. You open the thing to read it.
- **Workbench**: the working notes beside the record. Where strategy, theories, leads, memories, decisions and next steps live. Thinking, not facts.
- **Working note**: one thing on the workbench, like N12. Every version is kept, with who changed it and why. Never a fact, and never cited as one.
- **Next move**: what moves a note on. For a lead, what would settle it; for a theory, what would prove or kill it; for strategy, the decision or step it's waiting on.
- **Live**: a note that's open or being worked on. Parked, dead-end, done and merged notes are kept and searchable, but out of the live view.
- **Merged**: a duplicate note folded into the note it repeats. It's kept, never deleted.
- **Front**: one line of strategy, like FR2: its aim, where it stands now, what would win or lose it, and whether it's active, paused, won, lost or dropped. Theories, leads, next steps, evidence and drafts hang off it.
- **Taking off**: taking something off a front, only on your yes. It's kept, and the front's page says when it came off, on whose word and why. Hanging it back on needs no yes.
- **Top of the lane**: what applies to every front: the ground rules, the orientation, carried lists.
- **Evidence wanted**: the list of evidence still to come into the record, like L22. Each item is held, not held or asked for, and names the document that settles it once it arrives.
- **Not sorted**: carried over from the old record, where its own words didn't say plainly what it is. It waits for a person, rather than being guessed.
- **Draft or filing**: a motion, letter, stipulation, pleading or discovery set, like DR3, with every version kept as a file and its status: draft, sent, served or filed.
- **The review**: the regular look over the workbench that keeps the live pile small and moving. The code finds things, the AI judges them, and you decide.
- **Stalled**: hasn't moved in three weeks. It comes to you as a one-line call: push it forward, park it, or call it a dead end.
- **Settled statement**: your own account, in your words, as of the day you settle it, like ST3. Only a person settles one. It's part of the record, and a fact can stand on it.
- **Testimony**: a fact that rests on someone's account rather than on a page. The record shows the difference at a glance.
- **Intake**: taking a new document into the record, page by page. Each page is looked at as a picture first, then its words are read by machine and banked. Until intake finishes, a new document is unread.
- **The tray**: where new documents wait for intake.
- **Look**: what the eyes saw on a page, written from the picture alone before any machine text: what kind of page it is, its marks, and whether anything is contested. Kept as written.
- **Close-up**: an enlarged picture of one mark (a signature, a tick, a stamp, a handwritten date), read before the machine text. A mark that decides something important is read a second time by someone else.
- **Machine-read text**: words a program read off a page. A finding aid for searching; the page itself is the evidence.
- **Flag**: a plain noun for something on a page, from a fixed list, like "signature line empty". Never a judgment about what it means.
- **Contradiction** (also a divergence, or a D-item): two things in the record that don't agree, kept side by side until resolved. A new one is proposed resting on both sides, and ticked in like a fact.
- **Clock**: a live date: something due, by whom, under which rule. Its words are kept as written; the day it falls due is worked out from them only when they name one day plainly, and it's always shown in both time zones.
- **Ticked in**: a clock, letter or contradiction that came from a proposal a person ticked. Kept as written, with who ticked it, when, and what it rests on.
- **Ticked change**: a change to a clock, letter or contradiction already in the record (a hearing vacated, a date moved, a divergence resolved), proposed with why and what shows it, and ticked by a person. The row moves to its next version; every earlier version is kept.
- **Record behind**: the line that says what's waiting to get into the record: documents in the tray, and proposals waiting for your tick. Nothing waiting, no line.
- **Progress update**: what's moved since the last one: what entered the record, what's waiting, which fronts moved, what's new or stalled, and the clocks coming up. Giving it moves a bookmark, so the next one starts there.
- **The open register**: what's open right now, in five parts: arrivals not taken in, papers drafted and not sent, live defects, clocks inside two weeks, and what's with you. Its one-line summary is the footer ("open: none" when it's all clear).
- **Arrival**: anything that reaches the case: an email, an attachment, an upload, a web page, a recording. It goes in the tray as a PDF, made offline, with the original kept beside it.
- **Third source**: when two readings of a mark that matters disagree, another instance of the same mark elsewhere in the record, measured against it (sizes, shapes, ink, how well the two overlap). A measurement, not an opinion: you decide which reading stands.
- **Red**: the mode that attacks your own case from the other side's seat.
- **Blue**: the mode that shows where every fact came from.
- **Pincer**: the view that runs the case forwards and backwards at once.
- **Repo**: the private GitHub folder that holds the code. Never the case.
- **Sitting**: one working session of the build, usually one to four hours.
