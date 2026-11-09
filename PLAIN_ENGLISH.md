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
- **The plug**: the socket an AI (Claude, Hermes, anything else) connects to so it can work the case. It can look, suggest facts and keep working notes. It can never change the record.
- **Search result**: a pointer to where something might be. It is not a read. You open the thing to read it.
- **Workbench**: the working notes beside the record. Where strategy, theories, leads, memories, decisions and next steps live. Thinking, not facts.
- **Working note**: one thing on the workbench, like N12. Every version is kept, with who changed it and why. Never a fact, and never cited as one.
- **Settled statement**: your own account, in your words, as of the day you settle it, like ST3. Only a person settles one. It's part of the record, and a fact can stand on it.
- **Testimony**: a fact that rests on someone's account rather than on a page. The record shows the difference at a glance.
- **Contradiction**: two things in the record that don't agree, kept side by side until resolved.
- **Clock**: a live date: something due, by whom, under which rule.
- **Red**: the mode that attacks your own case from the other side's seat.
- **Blue**: the mode that shows where every fact came from.
- **Pincer**: the view that runs the case forwards and backwards at once.
- **Repo**: the private GitHub folder that holds the code. Never the case.
- **Sitting**: one working session of the build, usually one to four hours.
