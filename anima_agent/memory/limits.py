"""§1.2's table, as constants — and why a memory that cannot fill up is useless.

Every number here is a REFUSAL, not a truncation. `remember` that silently dropped
the tail of a lesson would leave a file whose author believed it said more than it
does, and §1.3's whole argument is that a memory file has to be readable as evidence
years later. So the tool says no and says which number it hit.

The caps are load-bearing for §2.5 rather than for context (§5.3 shows memory adds
about 1.9k tokens to a day of 148k). An unbounded `lessons/` grows a mixture of what
the model wrote and what reflection wrote, and by the time B6 asks which of the two
moved the second day, the answer is a directory nobody can hold in their head.
Bounded, it has to be tidied; tidying is L3's job (§2.6); and every tidy is a row in
`memory.jsonl`.
"""

from __future__ import annotations

KB = 1024

#: `identity.md` — the harness's own sentence about who this character is. §13 C14:
#: **the same bytes on D1 and D2**, so it may not carry a date or a run id.
IDENTITY_MAX = 1 * KB

#: `goals.md` whole, and the `## current` block inside it. The block cap is also the
#: `set_goal` argument cap — one number, checked in one place (`store.set_goal`).
GOALS_MAX = 2 * KB
GOAL_TEXT_MAX = 200

#: `places.md` / `people.md`: one line one fact, and the file is a shelf not a log.
PLACES_MAX = 4 * KB
PEOPLE_MAX = 4 * KB

#: One lesson: 600 bytes of file (frontmatter included) and 60 files in the folder.
#: The 600 is §1.3's "one sentence"; the 60 is what §2.6's LRU eviction defends.
LESSON_MAX = 600
LESSON_FILES_MAX = 60

#: What `remember` accepts before it has written anything — the tool's own argument
#: caps (§1.4). `TEXT_MAX` is the body; `LESSON_MAX` above is the body plus what the
#: harness stamps on top of it, and a body that fits here can still overflow there.
TEXT_MAX = 600
EVIDENCE_MAX = 200

#: `journal/<date>.md`, a day at a time. Read by L3 and by nothing else (§1.4).
JOURNAL_DAY_MAX = 16 * KB

#: Everything above, added up. `.attic/` does NOT count: it is what eviction moved
#: out of the way, and a memory that could not evict once it was full would be a
#: memory that fills up permanently on its sixtieth lesson (§2.6).
TOTAL_MAX = 256 * KB

#: How the refusals name a size. `256 KB`, not `262144 B` — the model reads these.
def human(n: int) -> str:
    """`262144` -> `"256 KB"`; below a kilobyte, bytes."""
    return f"{n // KB} KB" if n >= KB else f"{n} B"
