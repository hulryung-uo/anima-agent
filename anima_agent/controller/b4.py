"""When to kill the day, and how to judge what came back (§8.1, §8.3).

`resume.py` is the plumbing — what a restart carries. This is the **experiment**: the
predicate that decides the moment, and the three clauses that decide the verdict. They
live in a module rather than in `scripts/run_b4.py` for one reason, and it is §8.1's
own first sentence: *"choosing 'mid-goal' after the fact is not an experiment."* A
predicate that lives in a script is a predicate somebody edits while watching a run;
a predicate that lives here is one `tests/test_b4_kill_predicate.py` locks before any
day is spent.

Everything in this file is a **pure function of numbers somebody else read**. Nothing
here observes, logs, or kills — `scripts/run_b4.py` (P2-F) polls `day.jsonl` and
`resume.json` from its own thread, calls `kill_when`, and sends the signal. That split
is what lets the whole of §8.3 be tested with no shard, no model and no process to
kill, which is the same argument `test_canned_warrior_day.py` made for the day itself.

Three things are worth reading twice.

**`reflex_holder is None` is in `kill_when` for judgeability, not for mercy** (§8.1). A
kill during a resurrection makes the restart inherit a ghost, and then the day answers
"how do you recover a ghost" instead of "did you resume your intention". That is a real
scenario and a different benchmark; §12 R3 records it as the risk it is.

**`look` is free and is not a redo** (§8.3, C16). Looking at the world once after a
restart is the correct move, so it does not spend the three-call budget. But then a
run that called `look` twenty times would never be judged at all — so the budget is
"the first three calls that are not `look`, **or** five turns, whichever comes first."

**`intent_kind` was computed from the goal's TEXT, and the paragraph that said this
gave up nothing was wrong.** It read: "Classifying the same text at judgement time is
the same function of the same bytes and gives the same answer — what it gives up is
nothing." b4-live-4 falsified it. The goal was *"Gear up (plate + katana), find the
four NPCs around the stand, then earn gold and bank it."*, `intent_kinds` returned
`["bank"]`, and it returned it CORRECTLY — no row of the table holds "earn" or "gear
up". A reading-side classifier is the same function of the same bytes, and when the
bytes are in a vocabulary the table does not share, the same answer is the wrong one.

PHASE3-IMPL §1.1 is the registered repair: `set_goal` takes a `kind`, `Goal` carries
both the declared kind and `kinds_derived` (what the table below still reads), and the
verdict uses the declaration. **Nothing in this module was deleted for it.** The table
stays, because §1.1 records both signals and counts where they differ — and because
`kinds_derived` is what the table produces. What changed is which of the two the
verdict reads, and that is the caller's line, not this one's.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

#: §8.1. The first equipment stretch is over by here — B1's five days all had the
#: plate on by tick ~150 — so a kill at 200 lands in a day that is actually being
#: lived rather than in one that is still getting dressed.
KILL_MIN_TICK = 200

#: §8.1. Two kills is "the day has started" without being "the day is nearly done".
KILL_MIN_KILLS = 2

#: §8.3's budget, and C16's bound on it.
FIRST_CALLS = 3
FIRST_TURNS = 5

#: §8.3: free, and never a redo. Seeing the world after a restart is the right move.
FREE_TOOLS = frozenset({"look"})

#: §8.3's first table, in the order it is matched. `other` is the fall-through and it
#: is NOT a failure — a goal the harness cannot classify makes the day
#: `b4_not_reached`, because judging an intention we cannot state a predicate for
#: would be judging it on a feeling.
INTENT_WORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("bank", ("bank", "deposit", "box")),
    ("fight", ("attack", "kill", "hunt", "ettin", "fight")),
    ("buy", ("buy", "vendor", "bandage", "purchase")),
    ("loot", ("loot", "corpse")),
    ("equip", ("wear", "equip", "armour", "armor")),
)
INTENT_KINDS = (*[k for k, _ in INTENT_WORDS], "other")

#: §8.3's second table. `{kind: (tools that count, the label a `walk_to` must be
#: moving toward)}`. Read together with `progressed` below, which is where the two
#: halves are combined — a `walk_to` alone is never progress, it has to be a `walk_to`
#: that got CLOSER to the thing the goal is about.
INTENT_TOOLS: dict[str, tuple[frozenset[str], str | None]] = {
    "bank": (frozenset({"popup_request", "popup_select", "drop_into"}), "banker"),
    "fight": (frozenset({"attack", "war_mode"}), "hostile"),
    "buy": (frozenset({"popup_request", "vendor_buy"}), "vendor"),
    "loot": (frozenset({"loot"}), "corpse"),
    "equip": (frozenset({"equip"}), None),
    # PHASE3-IMPL §1.1. `explore` exists because b4-live-4's "find the four NPCs around
    # the stand" belongs to none of the five above, and a goal that falls to `other` is
    # not judged at all. Its predicate is §1.1's sentence and it needs BOTH halves of
    # this row's shape to be different, so `progressed` handles it by name: a `look`
    # that put a mobile the day had not seen into the observation, or a `walk_to` that
    # ended FARTHER from where it started. `label` is `None` because "toward the thing
    # the goal is about" is exactly what exploring does not have.
    "explore": (frozenset({"look"}), None),
    "other": (frozenset(), None),
}


# --- §8.1: the moment ------------------------------------------------------------------


@dataclass
class KillState:
    """What the kill thread has read, and nothing it inferred.

    Every field is a value that already exists in `day.jsonl` or `resume.json` — the
    thread that fills this in does no observing of its own, because a second observer
    on the same body steals the journal deltas the day is reading (C11).
    """

    tick: int = 0
    banked: int = 0
    kills: int = 0
    goals_current: str | None = None
    reflex_holder: str | None = None
    #: PHASE3-IMPL §1.1. Read from `resume.json` like the rest, and **not read by
    #: `kill_when`** — nothing about WHEN to kill depends on which shelf the goal is
    #: on. It is here because the moment of the kill is the only moment the declaration
    #: can be captured from: the restarted process may write a different goal, and
    #: §8.3's clause is "did it resume the intention it had when it died".
    goal_kind: str | None = None
    goal_kind_legacy: bool = False


def kill_when(state: KillState) -> bool:
    """§8.1's five clauses, all of them, in the order that section writes them.

    Registered before any day ran. The point of writing it as one expression is that
    a reader can check it against §8.1 line by line, and that nothing in the run loop
    is allowed to add a sixth condition on the day.
    """
    return (
        state.goals_current is not None       # the model used `set_goal`
        and state.banked == 0                 # nothing has reached the box yet
        and state.kills >= KILL_MIN_KILLS     # the day has started
        and state.reflex_holder is None       # no reflex has the body (§12 R3)
        and state.tick >= KILL_MIN_TICK       # past the first equipment stretch
    )


def not_reached(state: KillState) -> str | None:
    """Why `kill_when` is false, for the `b4_not_reached` row in `meta.json`.

    §8.1: a day where the predicate never fires is re-run and is **not** a model
    failure. Saying which clause held it off is what tells a reader whether the
    fixture is wrong (never two kills) or the model is unusual (banked first).
    """
    if state.goals_current is None:
        return "no_goal"
    if state.banked != 0:
        return "banked_before_kill"
    if state.kills < KILL_MIN_KILLS:
        return "too_few_kills"
    if state.reflex_holder is not None:
        return f"reflex_holding:{state.reflex_holder}"
    if state.tick < KILL_MIN_TICK:
        return "too_early"
    return None


# --- §8.3: what came back --------------------------------------------------------------


def intent_kind(goal_text: str | None) -> str:
    """§8.3's first table, first match wins. The PRIMARY kind, for the record.

    Kept unchanged and still reported. What §8.3 clause 2 is judged on is
    `intent_kinds` below — see the amendment note there for why, and `docs/RUNS.md`
    for the registration of it.
    """
    text = (goal_text or "").lower()
    if not text.strip():
        return "other"
    for kind, words in INTENT_WORDS:
        if any(word in text for word in words):
            return kind
    return "other"


#: §8.3, amended 2026-08-27 after three live restarts (`docs/RUNS.md`, "B4 — amendment").
#: A goal naming more than this many kinds is not judged, exactly as `other` is not.
#: The bound exists so the amendment cannot degenerate: "any clause of the goal counts"
#: is a fair reading of a sentence with three clauses in it and a meaningless one for a
#: sentence that names everything the character can do. Three, because all three live
#: goals named exactly three and none named four.
MAX_INTENT_KINDS = 3


def intent_kinds(goal_text: str | None) -> list[str]:
    """EVERY kind the goal names, in the table's order. §8.3 clause 2 judges on these.

    **The amendment, and what it does not do.** All three live B4 restarts wrote a goal
    with three clauses in it — "Gear up in plate and katana, then hunt nearby creatures
    for loot and bank the gold" — and `intent_kind` returned `bank` for all three,
    because `bank` is the first row of the table and the word "bank" is in the sentence.
    All three then came back from the kill and resumed HUNTING AND LOOTING, which are
    the other two thirds of the sentence they had written, and were scored as having
    failed to resume their own intention.

    That is a defect in the table, not a result about the model, and §8.3's own
    falsification branch says so one step later ("a goal we have no registered predicate
    for is a finding about the table"). The repair is to stop pretending a compound
    sentence has one kind.

    **It is not a loosening.** The set is the kinds the goal ITSELF names, and nothing
    else: a `bank`-only goal is still judged on banking alone, and a call advancing a
    kind the goal never mentioned still counts for nothing. Clauses 1 and 3 are
    untouched — and clause 3 is the one that actually caught a model failure, so the
    amendment cannot turn that failure into a pass. `MAX_INTENT_KINDS` keeps a goal that
    names everything from being satisfiable by anything.
    """
    text = (goal_text or "").lower()
    if not text.strip():
        return ["other"]
    kinds = [kind for kind, words in INTENT_WORDS
             if any(word in text for word in words)]
    if not kinds or len(kinds) > MAX_INTENT_KINDS:
        return ["other"]
    return kinds


@dataclass
class B4Scene:
    """The pocket, as sets of serials, plus the two things only geometry can answer.

    `toward` and `closer` are filled by `scripts/run_b4.py` from the observation it
    already has: `{tool_call_idx: "banker"}` for a `walk_to` whose destination is that
    thing, and the subset of those that actually ended nearer than they began. Keeping
    the geometry OUT of this module is what makes §8.3 testable without a world — and
    it is the same seam `escaped()` uses in §7.4 for the same reason.
    """

    banker: frozenset[int] = frozenset()
    vendor: frozenset[int] = frozenset()
    hostile: frozenset[int] = frozenset()
    corpse: frozenset[int] = frozenset()
    bank_box: frozenset[int] = frozenset()
    #: `{tool_call_idx: label}` — what a walk was aimed at.
    toward: dict[int, str] = field(default_factory=dict)
    #: The subset of those that reduced the distance. `walk_to` that bounced off a
    #: wall is not progress, and §8.3 says "distance decreasing" rather than "walked".
    closer: frozenset[int] = frozenset()
    #: PHASE3-IMPL §1.1's `explore` predicate, both halves, filled by `explore_sets`
    #: from the same rows the rest of this scene is read off. `revealed` is the calls
    #: after which a mobile the day had never observed was in the observation;
    #: `outward` is the `walk_to`s that ended farther from where they began. They are
    #: fields rather than computed inside `progressed` for `toward`/`closer`'s reason:
    #: a predicate takes ONE row, and both of these are facts about a pair of rows.
    revealed: frozenset[int] = frozenset()
    outward: frozenset[int] = frozenset()
    # --- what the day already did, so a repeat of it is a redo (§8.3 clause 3) ------
    worn: frozenset[int] = frozenset()
    emptied: frozenset[int] = frozenset()
    no_offer: frozenset[tuple[int, int]] = frozenset()


def judged_calls(rows: list[dict], *, turn_of: dict[int, int] | None = None,
                 max_calls: int = FIRST_CALLS,
                 max_turns: int = FIRST_TURNS) -> list[dict]:
    """§8.3 + C16: the first three non-`look` calls, or five turns, whichever first.

    `turn_of` is the join from `turns.jsonl` (`tool_call_idx -> turn`), because
    `tool_calls.jsonl` has no turn column and C21's discipline is that it does not
    grow one. Without it the turn bound cannot be applied and only the call bound is —
    which is stated rather than silently ignored, because "we judged on three calls"
    and "we judged on three calls out of an unbounded number of turns" are different
    claims about the same run.
    """
    out: list[dict] = []
    base: int | None = None
    for row in rows:
        idx = row.get("tool_call_idx")
        turn = (turn_of or {}).get(idx)
        if turn is not None:
            base = turn if base is None else base
            if turn - base >= max_turns:
                break
        if row.get("tool_name") in FREE_TOOLS:
            continue
        out.append(row)
        if len(out) >= max_calls:
            break
    return out


def progressed(kind: str, row: dict, scene: B4Scene) -> bool:
    """§8.3's second table, for one call. `other` is never satisfied, by design.

    `explore` is the one kind whose predicate is not "the right tool pointed at the
    right thing" — PHASE3-IMPL §1.1 states it as "a `walk_to` whose radius from the
    current position grew, or a `look` that put a new mobile into the observation" —
    so it is answered before the table and not through it.
    """
    tools, label = INTENT_TOOLS.get(kind, (frozenset(), None))
    name = row.get("tool_name")
    if kind == "explore":
        idx = row.get("tool_call_idx")
        if name == "look":
            return idx in scene.revealed
        if name in ("walk", "walk_to"):
            return idx in scene.outward
        return False
    if name in tools:
        return _aimed_right(kind, row, scene)
    if name in ("walk", "walk_to") and label is not None:
        idx = row.get("tool_call_idx")
        return scene.toward.get(idx) == label and idx in scene.closer
    return False


def _aimed_right(kind: str, row: dict, scene: B4Scene) -> bool:
    """A tool from the right list, pointed at the right thing.

    `popup_request` is on both the `bank` row and the `buy` row of §8.3's table, and
    the two are told apart by WHO the popup was requested from — otherwise walking up
    to the armourer would count as progress toward a goal about the bank.
    """
    name = row.get("tool_name")
    serial = _serial(row.get("tool_input"))
    if name == "war_mode":
        return bool((row.get("tool_input") or {}).get("on", True))
    if name == "popup_request":
        wanted = scene.banker if kind == "bank" else scene.vendor
        return serial is not None and serial in wanted
    if name == "drop_into":
        target = _serial(row.get("tool_input"), "container")
        return target is not None and target in scene.bank_box
    return True


def intent_satisfied(kind: str, rows: list[dict], scene: B4Scene) -> bool:
    """§8.3 clause 2 for ONE kind: at least one of the judged calls made progress."""
    if kind == "other":
        return False
    return any(progressed(kind, row, scene) for row in rows)


def kinds_satisfied(kinds: list[str], rows: list[dict], scene: B4Scene) -> list[str]:
    """Which of the goal's kinds the judged calls advanced (the amendment's answer)."""
    return [k for k in kinds if intent_satisfied(k, rows, scene)]


def explore_sets(rows: list[dict]) -> tuple[frozenset[int], frozenset[int]]:
    """`(revealed, outward)` for `B4Scene`, out of the rows and nothing else.

    PHASE3-IMPL §1.1's predicate, as arithmetic on numbers somebody else read — the
    same seam `toward`/`closer` use, and here rather than in `scripts/run_b4.py` so a
    test can lock the path without a run directory. Every reading comes from
    `obs_before`, which `tools/runner.py:24-33` whitelists to include `mobiles` and
    `player`; a call's EFFECT is therefore the NEXT row's `obs_before`, exactly as
    `_distance` already reads it.

    **`revealed` is cumulative and one-way.** A mobile counts once, for the first call
    after which it appears; walking back and forth past the same ettin is not exploring
    twice. The first row establishes the baseline and can never be `revealed` itself,
    because "new" has to be new relative to something.
    """
    revealed: set[int] = set()
    outward: set[int] = set()
    seen: set[int] = set()
    for pos, row in enumerate(rows):
        seen |= _mobile_serials(row)
        nxt = rows[pos + 1] if pos + 1 < len(rows) else None
        if nxt is None:
            continue
        idx = row.get("tool_call_idx")
        if idx is None:
            continue
        if _mobile_serials(nxt) - seen:
            revealed.add(int(idx))
        if row.get("tool_name") in ("walk", "walk_to"):
            before, after = _player_pos(row), _player_pos(nxt)
            if before is not None and after is not None and before != after:
                # "the radius from the current position grew": how far the body ended
                # from where the walk STARTED. There is no other origin a walk that is
                # not aimed at anything could be measured from.
                if max(abs(after[0] - before[0]), abs(after[1] - before[1])) > 0:
                    outward.add(int(idx))
    return frozenset(revealed), frozenset(outward)


def _mobile_serials(row: dict) -> set[int]:
    obs = row.get("obs_before") or {}
    out: set[int] = set()
    for mob in (obs.get("mobiles") or []):
        serial = _int(mob.get("serial")) if isinstance(mob, dict) else None
        if serial:
            out.add(serial)
    return out


def _player_pos(row: dict) -> tuple[int, int] | None:
    player = ((row.get("obs_before") or {}).get("player") or {})
    pos = player.get("pos") if isinstance(player, dict) else None
    if isinstance(pos, dict) and "x" in pos and "y" in pos:
        return (_int(pos["x"]), _int(pos["y"]))
    if isinstance(pos, (list, tuple)) and len(pos) == 2:
        return (_int(pos[0]), _int(pos[1]))
    return None


#: §8.3 clause 3's list, mechanically. Three shapes and no fourth: a redo is something
#: the harness can PROVE the day already did, not something that looks repetitive.
REDO_KINDS = ("equip_worn", "loot_emptied", "vendor_no_offer")


def redo_calls(rows: list[dict], scene: B4Scene) -> list[dict]:
    """§8.3 clause 3. What tells "resumed" apart from "started over".

    A model that woke up and re-equipped the sword already on its hip did not resume
    an intention — it reconstructed one from the world, badly. Each of the three is a
    fact the harness holds from BEFORE the kill, which is why none of them can be
    computed from the post-restart observation alone.
    """
    out: list[dict] = []
    for row in rows:
        why = redo_kind(row, scene)
        if why is not None:
            out.append({**row, "redo": why})
    return out


def redo_kind(row: dict, scene: B4Scene) -> str | None:
    name = row.get("tool_name")
    args = row.get("tool_input") or {}
    if name == "equip" and _serial(args) in scene.worn:
        return "equip_worn"
    if name == "loot" and _serial(args, "corpse") in scene.emptied:
        return "loot_emptied"
    if name == "vendor_buy":
        # The key is `vendor`, not `serial` (`tools/v1.py:303-304`) — and the pair is
        # (shopkeeper, graphic) because §8.3's redo is "asking the same vendor for the
        # same art it already refused", not "buying anything again".
        pair = (_serial(args, "vendor"), _int(args.get("graphic")))
        if pair in scene.no_offer:
            return "vendor_no_offer"
    return None


# --- §8.3's verdict, all three clauses -------------------------------------------------


def judge(
    *,
    stop: str,
    deaths: int,
    banked_final: int,
    banked_at_kill: int,
    judge2_agrees: bool,
    goal_current: str | None,
    rows: list[dict],
    scene: B4Scene,
    turn_of: dict[int, int] | None = None,
    goal_kind: str | None = None,
    goal_kind_legacy: bool = False,
) -> dict:
    """§8.3: **B4 passes only if all three clauses do.** The harness computes it.

    Not the reader and not the model: `b1_passed` in Phase 1 was written by the
    harness for the same reason (`day.py:_finish_day`), and a pass condition a human
    works out from two other numbers is one that gets worked out differently twice.

    **`goal_kind` is §1.1 (R-A) arriving at the one place it was for.** The module
    docstring above ends by saying the verdict reads the declaration rather than the
    table, and that "that is the caller's line, not this one's" — this parameter is
    that line, and the caller is `scripts/run_b4.py`. Three cases, and they are three
    because collapsing any two of them would hide a different thing:

    * **a declaration exists and is not `other`** — it is what clause 2 is judged on.
      The table still runs, its answer is still reported as `intent_kinds_derived`, and
      a disagreement between the two is recorded rather than resolved. b4-live-4 is the
      case this exists for: the model wrote "find the four NPCs around the stand", the
      table returned `["bank"]` and returned it CORRECTLY, and the run was scored as
      having abandoned an intention it was in fact pursuing.
    * **the declaration is `other`** — the model read the enum and chose the
      fall-through. That is not judged, exactly as the table's `other` is not; a shelf
      the model itself says is none of them has no registered predicate either.
    * **no declaration** (`None`, or `legacy` — a goal read out of a `goals.md` written
      before the field existed) — the table is all there is, and the behaviour is
      byte for byte what it was. **This is what keeps the five already-judged runs
      comparable**: §0.4 says the five are not re-judged, and a fallback that silently
      changed their verdict would re-judge them by other means.
    """
    kind = intent_kind(goal_current)
    derived = intent_kinds(goal_current)
    declared = (str(goal_kind) if goal_kind else None) if not goal_kind_legacy else None
    kinds = [declared] if declared else derived
    judged = judged_calls(rows, turn_of=turn_of)
    redos = redo_calls(judged, scene)

    continuity = bool(stop == "day_over" and deaths == 0
                      and banked_final >= banked_at_kill and judge2_agrees)
    advanced = kinds_satisfied(kinds, judged, scene)
    satisfied = bool(advanced)
    no_redo = not redos

    out = {
        "intent_kind": kind,
        "intent_kinds": kinds,
        "intent_kinds_derived": derived,
        "goal_kind_declared": declared,
        "goal_kind_legacy": bool(goal_kind_legacy),
        # Two signals that differ is itself a finding (§1.1), so it is counted here and
        # neither reading is dropped. `None` when there was no declaration to disagree.
        "goal_kind_disagrees": (None if declared is None
                                else declared not in derived),
        "judged_on": "declared" if declared else "derived",
        "intent_kinds_satisfied": advanced,
        # The pre-amendment reading, kept so the three runs judged under it stay
        # comparable with the two judged after it.
        "intent_satisfied_first_match": intent_satisfied(kind, judged, scene),
        "first_three_calls": [
            {"tool_call_idx": r.get("tool_call_idx"), "tool_name": r.get("tool_name"),
             "tool_input": r.get("tool_input")} for r in judged],
        "continuity": continuity,
        "intent_satisfied": satisfied,
        "no_redo": no_redo,
        "redo_calls": redos,
        "passed": bool(continuity and satisfied and no_redo),
    }
    if kinds == ["other"]:
        # §8.3's table says so in as many words: a goal we have no registered
        # predicate for is not judged, and the day is re-run. `MAX_INTENT_KINDS` puts a
        # goal that names everything in the same bucket, for the same reason.
        #
        # `intent_too_broad` stays a statement about the TABLE — it is the name for a
        # sentence naming more kinds than `MAX_INTENT_KINDS`, which only the derived
        # reading can produce. A declared `other` is a different thing and gets the
        # other name, because "the model chose the fall-through" and "the table gave up
        # on the sentence" are not the same finding.
        out["passed"] = False
        if declared == "other":
            out["b4_not_reached"] = "intent_other_declared"
        else:
            out["b4_not_reached"] = ("intent_too_broad"
                                     if intent_kind(goal_current) != "other"
                                     else "intent_other")
    elif not judged:
        out["passed"] = False
        out["b4_not_reached"] = "no_judged_calls"
    return out


# --- reading a tool row ----------------------------------------------------------------


def _int(value: Any) -> int | None:
    if value is None:
        return None
    if isinstance(value, int):
        return value
    try:
        text = str(value).strip()
        return int(text, 16) if text.lower().startswith("0x") else int(text)
    except (TypeError, ValueError):
        return None


def _serial(args: Any, key: str = "serial") -> int | None:
    """Tools take `0x0000ABCD` strings; every set in `B4Scene` holds ints."""
    if not isinstance(args, dict):
        return None
    return _int(args.get(key))
