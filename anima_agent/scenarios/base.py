"""What a scenario is: a world, a goal, a judge, and two budgets (POC-IMPL §10).

Scenario M (mock) and scenario S (shard) differ in exactly three things — how the body
is made, how much gold counts as a deposit, and how long the episode may take. Making
that the whole of the type is the point: if the mock run and the live run were scored
or prompted differently, a mock pass would say nothing about the shard, which is the
gap §D7 found in anima2's own gates.

The system prompt lives here rather than in the runner because it is part of the
scenario's definition and gets written verbatim to `system_prompt.txt` for the run
record (§9.4). It contains no procedure — see `SYSTEM_PROMPT` below.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

from ..judge import Verdict, baseline, bank_deposit

#: §8, verbatim. Two substitutions: `{goal}` and `{player_serial}`.
#:
#: Everything after "How to read your senses" is a fact about the INTERFACE — that a
#: serial is an opaque handle, that the cursor holds one item, that walking closes a
#: bank box. None of it is a procedure. anima2 kept these same facts as constants
#: buried inside skill code, where they were unavailable to anything that had not
#: already been told what to do; declaring them is what lets the model work out a bank
#: trip instead of being handed one (§D27).
SYSTEM_PROMPT = """\
You are Anima, a character living in Britannia (Ultima Online). You act only through \
the tools.
Goal: {goal}

How to read your senses (facts about the interface, not instructions):
- You are serial {player_serial}. Serials are opaque hex handles like 0x4001A3F7 — copy \
them verbatim from the report; never compute them.
- Things you carry are inside your backpack container (worn on you). Lines indented \
under a
  container are inside it. Any line marked "container" can be a drop target.
- Your cursor holds at most one item: pick_up lifts it, drop_into (needs only the \
container) or drop_at places it. You can walk and use menus while holding, but you \
cannot lift anything else until you drop it.
- A bank box accepts drops only while it is open; walking closes it (the report says so).
- A popup menu belongs to one object; answer by index; it closes after you choose.
- Directions: 0=N(y-1) 1=NE 2=E(x+1) 3=SE 4=S(y+1) 5=SW 6=W 7=NW. Lifting/dropping on \
the ground
  needs ≤2 tiles; menus ≤ about 12.
- Trust only tool results. Every result ends with a fresh situation report. Call look \
when unsure.
- One tool per message; read its result before the next.
"""

#: §9, verbatim, appended to `SYSTEM_PROMPT` for a scenario that runs a DAY.
#:
#: Seven sentences, and every one of them is a fact about the interface or the body —
#: what war mode is, how long a bandage takes, what a corpse is, what a vendor window
#: does, when you are awake, and where to read what your own body did without asking.
#: §9 lists what is deliberately absent, and the list is longer than the text: when to
#: bank, how much to keep, what to buy, which enemy to pick, what HP to withdraw at,
#: how many bandages to hold. Every one of those is a DECISION, and Phase 1's whole
#: experiment is whether the model makes them (§1.1's last row: `decide_mode` is the
#: thing we are not porting).
#:
#: The nine seconds and the "every hit takes points off the heal" are §1.3's corrected
#: numbers, not anima2's — the 0.35 multiplier it quotes everywhere is the AOS branch
#: and this shard is T2A, where the penalty is a flat 4 HP per slip. The prompt says
#: neither number, only the shape, because a model that is told 4 will do arithmetic
#: with it and the arithmetic is the body's job.
DAY_PROMPT = """\
- You swing only in war mode. attack turns it on and walks you into reach first; a \
sword reaches one tile.
- Bandaging takes about nine seconds and every hit you take while it runs takes points \
off the heal. Your body does this for itself when it is badly hurt: it steps out of \
reach first, then bandages. While it has the body your tools wait, and the report says so.
- When you die you are a ghost and can do nothing. Your body recovers itself — healer, \
resurrection, your corpse, and re-wearing what it got back — and wakes you when it is \
done, with a line saying what it could not recover.
- A corpse is a container lying on the ground. loot empties it into your backpack. It \
does not last.
- A vendor trades through a window that vendor_buy/vendor_sell opens and closes for \
you. The window shows only part of what the vendor owns, and a different part each time \
it opens; the tool reopens it a few times before it tells you the offer is not there.
- You are woken by what happens to you: damage, a death, something said near you, a \
corpse you made, an alarm, or a stretch of nothing. Between wakings you are not watching.
- The report's [reflexes] line is what your own body did without asking you. Read it \
before you explain a change in your hp or your position to yourself.
"""

#: PHASE2-IMPL §5.1, verbatim. THREE sentences, appended only to a day that has the
#: six memory verbs — so `--tools v1 --memory none` still renders `SYSTEM_PROMPT_DAY`
#: byte for byte and its `system_prompt_sha` is still the five B1 days' (§0.2, §7.4).
#:
#: Like the seven above them these are facts and not procedure. What is deliberately
#: absent is the whole of the method: WHAT to remember, WHEN to reflect, WHAT to look
#: up, and how often. The third sentence exists for B4 and says only what `set_goal`
#: is for — never when to call it — because a prompt that said when would make §8.3's
#: intent clause a test of instruction-following.
MIND_PROMPT = """\
- What you write with remember is the only thing that outlives the day. Your senses do \
not.
- recall searches what you have written; wiki_search searches what this world's rules \
say. They are different shelves and the results say which is which.
- set_goal is how you tell your own body what you are in the middle of. If you are \
interrupted, that sentence is what comes back with you.
"""

#: The whole prompt a day is run with. One string so that `system_prompt_sha` in
#: `meta.json` names a file a reader can diff, rather than two halves joined somewhere.
SYSTEM_PROMPT_DAY = SYSTEM_PROMPT + DAY_PROMPT

#: The same day, run by something that can remember it (§5.1). A SECOND constant rather
#: than a flag on the first, so that the two prompts are two files a reader can diff and
#: two `system_prompt_sha` values a `meta.json` can be sorted by.
SYSTEM_PROMPT_DAY_MIND = SYSTEM_PROMPT_DAY + MIND_PROMPT


@dataclass(frozen=True)
class Scenario:
    """One runnable episode definition."""

    name: str
    #: Builds a fresh body. Called once per episode, and once more per replay — which
    #: is why it is a factory and not a body.
    make_body: Callable[[], Any]
    goal: str
    #: How much gold must be in the box for a pass. 250 on the mock, 100 on the shard,
    #: for no better reason than what the staging puts in the pack.
    min_gold: int
    #: What the pack must hold before the episode starts. `baseline` asserts it.
    expected_gold: int
    max_turns: int
    wall_s: float
    #: A DAY rather than an episode, and how long it is in `BodyLoop.ticks` (§2.1,
    #: C27). `None` is the PoC's shape: one `query`, `max_turns`/`wall_s`, done. The
    #: field is on `Scenario` rather than on a subclass because a day and an episode
    #: differ in the clock and the judge and nothing else — and because
    #: `scripts/run_day.py` and `scripts/run.py` have to be able to refuse the wrong
    #: one by asking a question rather than by catching an error.
    day_ticks: int | None = None
    #: The body's own pump, in seconds: 0.2 for the mock, 0.4 for the shard. Every
    #: activity budget is converted through this, so one tool means the same thing on
    #: both (§4).
    tick_s: float = 0.2
    system_prompt_template: str = SYSTEM_PROMPT
    judge: Callable[..., Verdict] = field(default=bank_deposit)
    meta: dict = field(default_factory=dict)

    def system_prompt(self, player_serial: int | None) -> str:
        """The rendered prompt. `player_serial` comes from the first observation."""
        serial = "0x????????" if player_serial is None else f"0x{player_serial:08X}"
        return self.system_prompt_template.format(goal=self.goal, player_serial=serial)

    def verdict(self, obs: Any) -> Verdict:
        return self.judge(obs, min_gold=self.min_gold)

    def baseline(self, obs: Any) -> Verdict:
        return baseline(obs, self.expected_gold)
