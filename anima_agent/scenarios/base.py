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
