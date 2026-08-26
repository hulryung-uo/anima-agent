#!/usr/bin/env python3
"""`pairs.jsonl` — §9's schema, joined out of a finished run directory.

    python scripts/distill.py runs/warrior_day-20260826-000539
    python scripts/distill.py --select runs/*/ --out data/train.jsonl

One row per tool call: what the model saw, what it did, what came back, and — the four
things §9 says cannot be added later — whether the KERNEL thought that day was a good
one, whether the call earned anything, whether a reflex was holding the body while it
ran, and whether it was ever escalated.

**Why after the day and not during it** (§9.2). The join rule — "the k-th `mcp__uo__*`
tool use is `tool_call_idx` k" (`llm/claude_sdk.py:907`) — already exists once. A live
writer would need a second copy of it, and a second copy is a thing that drifts. This
script READS `turns.jsonl`, where the backend already applied it. (The line number was
`:864-865` here and `:668` in two places in PHASE2-IMPL; PHASE3-IMPL §13 C17 measured
all three against the file and made the correction a work item rather than a silent
edit — §12 R5's sample of drifted citations gets to keep this one.)

**`pairs/2`** (§9.1). A skill call is ONE row of `tool_calls.jsonl`, so a day that runs
three skills loses about half of the (observation → tool call) pairs §9 exists to
collect: **a successful skill library erases its own distillation data** (§13 C11). So
this script also reads `skill_steps.jsonl` and interleaves the two into one
chronological list (`skills/steps.py::interleave`, which owns that column set), and
every row carries two more columns: `by` (`"model"` or `"skill:<name>@<v>"`) and
`skill_call_idx` (the parent call, `null` when the model called the tool itself).
**`pairs/1` rows are still readable** — they meant `by: "model"`, `skill_call_idx:
null` all along, which is why the schema could grow instead of being replaced, and why
Phase 2's 1,200–1,800 pairs do not die.

**What is not recomputed.** `day_class` is `scripts/classify.py`'s output, called as a
function; `b1_passed` is `meta.json`'s, written by the harness at the end of the day;
`judge2_agrees` is the GM's second reading. This file computes exactly two things that
nobody else has: the K-step credit assignment (`banked_delta_k`) and `reward`, and both
are defined in §9.2's table rather than here.

**`--select`** applies §9.3's four rules and is the whole of the training selector: a
day whose `kernel_ok` is false contributes nothing, `body_error` rows are dropped
outright, `repeated` rows are capped at 15% of the output as negatives, and
`after_restart` rows are kept with their tag.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

sys.path.insert(0, str(Path(__file__).resolve().parent))

import classify as classify_mod  # noqa: E402

from anima_agent.skills.steps import SKILL_STEPS_FILE, interleave  # noqa: E402

SCHEMA = "pairs/2"

#: What a row from before §9.1 is. `select()` reads `by` through `_by`, so a file
#: written by the `pairs/1` version of this script selects exactly as it did then.
LEGACY_SCHEMA = "pairs/1"

#: §9.2. `ok` is a fact about the WORLD's answer, not about the model's luck:
#: `blocked`/`timeout`/`refused`/`no_offer` are information (PHASE1-IMPL §4) and are
#: labelled false so an Agent-FLAN-style negative pool can use them.
OK_KINDS = frozenset({"arrived", "done", "killed", "no_change"})

#: §9.2. Dropped from training outright — a harness that blew up is not a decision.
DROP_KINDS = frozenset({"body_error"})

#: §9.2's `banked_delta_k`. Ten calls is B1's measured distance from a kill to the box.
CREDIT_K = 10

#: §9.3 rule 3.
MAX_REPEATED_FRACTION = 0.15

#: How much of a result the row quotes. The whole text is in `tool_calls.jsonl`; this
#: file is meant to be read by a trainer, and a full situation report per row would make
#: the observation the report rather than the decision.
TEXT_HEAD = 400

#: `LoopWatcher`'s alarm name, for `labels.repeated`.
LOOP_ALARM = "LOOP"


# --- reading one run directory --------------------------------------------------------

def read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return out


def turn_join(turns: list[dict]) -> dict[int, dict]:
    """`{tool_call_idx: {turn, message_id, wake_idx}}` — §9.2's join, read not rebuilt."""
    out: dict[int, dict] = {}
    for row in turns:
        head = {"turn": row.get("turn"), "message_id": row.get("message_id"),
                "wake_idx": row.get("wake_idx")}
        for use in row.get("tool_uses") or ():
            idx = use.get("tool_call_idx") if isinstance(use, dict) else None
            if isinstance(idx, int):
                out[idx] = head
    return out


def wake_join(day_rows: list[dict]) -> dict[int, dict]:
    """`{wake_idx: day.jsonl row}` — where `[woke]`, the alarms and `reinjected` live."""
    return {int(r["wake_idx"]): r for r in day_rows if isinstance(r.get("wake_idx"), int)}


def reflex_spans(reflex_rows: list[dict]) -> list[tuple[str, str, str, int, int]]:
    """`(ts_from, ts_to, name, tick_from, tick_to)` from `reflex.jsonl` (§9.1).

    A reflex writes a row per action while it holds the body, so a span is the run of
    consecutive rows with the same name.

    **Joined on `ts`, not on `tick`, and that is the honest choice.** `tool_calls.jsonl`
    has never carried a tick and C21 says its shape does not grow one for Phase 2, so
    the only tick a pair row can quote is the one on the WAKE it belongs to — and a wake
    row is written when the wake ENDS, which on B1's measured cadence is several hundred
    ticks after some of its own tool calls. Both files carry `ts` at one-second
    resolution, and a reflex span is seconds long (a bandage is nine). One second of
    slop at the edge of a span is a smaller lie than six hundred ticks.
    """
    spans: list[tuple[str, str, str, int, int]] = []
    open_name: str | None = None
    start_ts = last_ts = ""
    start_tick = last_tick = 0
    for row in reflex_rows:
        name = str(row.get("reflex") or "")
        ts = str(row.get("ts") or "")
        tick = int(row.get("tick") or 0)
        if name != open_name:
            if open_name is not None:
                spans.append((start_ts, last_ts, open_name, start_tick, last_tick))
            open_name, start_ts, start_tick = name, ts, tick
        last_ts, last_tick = ts, tick
    if open_name is not None:
        spans.append((start_ts, last_ts, open_name, start_tick, last_tick))
    return spans


def reflex_at(spans: list, ts: str | None) -> str | None:
    """Which reflex held the body at `ts`. §9's fourth missing column."""
    if not ts:
        return None
    for start, end, name, _tf, _tt in spans:
        if start and end and start <= ts <= end:
            return name
    return None


def memory_wakes(memory_rows: list[dict], day_rows: list[dict]) -> set[int]:
    """Which wakes carried a `[you wrote]` block (§9.2's `memory_hit`).

    Off `memory.jsonl`'s own record of what the harness rendered, for the same reason
    §7.4 rule 3 forbids reading the model's text: what the harness PUT in the message is
    a fact it wrote down.

    **The `why` field is what makes this answerable**, and getting it wrong is how the
    first B6 pair reported "D2 called recall four times" about a day on which the model
    called it zero times. One op, three readers: `why == "recall"` is the MODEL's tool
    call, `why` starting `topk:` is the harness putting `[you wrote]` in a message
    (§5.2), and `why == "reflect"` is L3 reading the store. Only the middle one is
    `memory_hit`, and a `topk` that returned nothing is not a hit either.

    `day.jsonl`'s `reinjected` is NOT this. That column is §6.4's post-compaction
    reinjection and it is empty on every day that never compacted — which is every day
    this project has ever run.
    """
    hit: set[int] = set()
    ticks = sorted((int(d.get("tick") or 0), int(d["wake_idx"])) for d in day_rows
                   if isinstance(d.get("wake_idx"), int))
    for row in memory_rows:
        why = str(row.get("why") or "")
        if not why.startswith("topk:") or int(row.get("hits") or 0) <= 0:
            continue
        if why == "topk:opening":
            hit.add(0)
            continue
        # A wake row is written when the wake ENDS, so the block rendered at tick t
        # belongs to the first wake whose row is at or after t.
        tick = int(row.get("tick") or 0)
        later = [idx for t, idx in ticks if t >= tick]
        hit.add(later[0] if later else (ticks[-1][1] if ticks else 0))
    return hit


def wiki_recent(rows: list[dict], pos: int, window: int = 5) -> bool:
    """§9.2's `wiki_hit`: a `wiki_search` that returned something in the last 5 calls."""
    for row in rows[max(0, pos - window):pos]:
        if row.get("tool_name") in ("wiki_search", "wiki_read"):
            if row.get("outcome_kind") not in ("refused", "no_change"):
                return True
    return False


# --- the day's own verdict (§9.2's `labels.day_*`) -------------------------------------

def day_labels(run_dir: Path, meta: dict) -> dict:
    """`day_verdict`, `day_class`, `judge2_agrees`, `kernel_ok` — §9.2's kernel block.

    `kernel_ok` is PLAN §13.6's "a day the kernel read and liked", made mechanical:
    the classification is clean, the two independent gold readings agree, and the day
    passed. One field, and §9.3's selector reads only it.
    """
    verdict = meta.get("verdict") or {}
    judge2 = meta.get("judge2") or {}
    try:
        report = classify_mod.classify_run(run_dir)
        checks = list(report.checks_hit)
    except Exception as exc:  # noqa: BLE001 - an unclassifiable day is not a good day
        checks = [f"classify_error:{type(exc).__name__}:{exc}"]
    day_class = checks or ["model"]
    if judge2:
        agrees = bool(judge2.get("read")) and not judge2.get("disagreement")
    else:
        # A mock day has no GM and therefore no second reading. `None` rather than
        # `True`: "there was nothing to disagree with" and "two readings agreed" are
        # different facts, and `kernel_ok` below refuses the first.
        agrees = None
    return {
        "day_verdict": {
            "b1_passed": bool(verdict.get("b1_passed")),
            "banked_final": int(verdict.get("banked") or 0),
            "deaths": int(verdict.get("deaths") or 0),
            "kills": int((meta.get("day") or {}).get("kills") or 0),
        },
        "day_class": day_class,
        "judge2_agrees": agrees,
        "kernel_ok": bool(day_class == ["model"] and agrees is True
                          and verdict.get("b1_passed")),
    }


# --- one run directory -> pairs.jsonl -------------------------------------------------

def exec_order(rows: list[dict]) -> list[int]:
    """Positions of `rows` in the order the BODY saw them.

    `interleave` sorts a skill's parent row before its own children, which is what a
    reader wants: the call, then what it did. The body saw the opposite — the parent row
    of `tool_calls.jsonl` is written after `spec.run` returns (`tools/runner.py`), so
    every primitive inside the skill happened first.

    The credit columns have to use the second order and the file has to keep the first.
    Computing `banked_delta` down the display order would make the first step of every
    skill look like a loss of the whole skill's earnings, because the parent row ahead
    of it already carries the final number. So this returns the permutation, the value
    series is walked through it, and the rows go out unmoved.
    """
    def key(pair: tuple[int, dict]) -> tuple:
        pos, row = pair
        idx = row.get("skill_call_idx")
        if idx is None:
            idx = row.get("tool_call_idx")
        # A step sorts before its parent (0 < 1) and among steps by `step_idx`.
        step = row.get("step_idx")
        is_step = row.get("by", "model") != "model"
        return ((1 << 30) if idx is None else int(idx),
                0 if is_step else 1,
                int(step or 0) if is_step else 0,
                pos)
    return [pos for pos, _row in sorted(enumerate(rows), key=key)]


def distill(run_dir: Path) -> list[dict]:
    """§9.2's rows for one day. Every field is read; two are computed (see the header)."""
    run_dir = Path(run_dir)
    meta = json.loads((run_dir / "meta.json").read_text(encoding="utf-8"))
    calls = read_jsonl(run_dir / "tool_calls.jsonl")
    steps = read_jsonl(run_dir / SKILL_STEPS_FILE)
    # §9.1, and `skills/steps.py` owns the shape: one chronological list, each row
    # tagged `by` and `skill_call_idx`. A day with no skills gets its `tool_calls.jsonl`
    # back unchanged except for those two columns, which is exactly what `pairs/1` rows
    # always meant.
    rows = interleave(calls, steps)
    turns = turn_join(read_jsonl(run_dir / "turns.jsonl"))
    day_rows = read_jsonl(run_dir / "day.jsonl")
    wakes = wake_join(day_rows)
    spans = reflex_spans(read_jsonl(run_dir / "reflex.jsonl"))
    mem_rows = read_jsonl(run_dir / "memory.jsonl")
    hit_wakes = memory_wakes(mem_rows, day_rows)
    labels_day = day_labels(run_dir, meta)

    b4 = meta.get("b4") or {}
    restart_idx = None
    segments = meta.get("segments") or []
    if segments:
        restart_idx = int(segments[0].get("tool_calls") or 0)

    alarms_by_tick = {int(a.get("tick") or 0): str(a.get("name") or "")
                      for a in ((meta.get("day") or {}).get("watcher_alarms") or [])}

    # The credit window walks the body's order (see `exec_order`), so `values` is
    # indexed by RANK and `rank_of` maps a row back into it.
    order = exec_order(rows)
    rank_of = {pos: rank for rank, pos in enumerate(order)}
    values = [rows[pos].get("judge_value_after") for pos in order]

    def value_at(i: int) -> int | None:
        v = values[i] if 0 <= i < len(values) else None
        return v if isinstance(v, int) and not isinstance(v, bool) else None

    out: list[dict] = []
    for pos, row in enumerate(rows):
        by = str(row.get("by") or "model")
        parent = row.get("skill_call_idx")
        idx = row.get("tool_call_idx")
        # A step has no `tool_call_idx` of its own; it is joined to a turn through the
        # skill call that ran it, which IS the model's decision (§9.3 rule 5).
        join_idx = idx if by == "model" else parent
        join = turns.get(join_idx) if isinstance(join_idx, int) else None
        wake_idx = (join or {}).get("wake_idx")
        wake = wakes.get(wake_idx) if isinstance(wake_idx, int) else None
        tick = None if wake is None else int(wake.get("tick") or 0)
        kind = row.get("outcome_kind")

        rank = rank_of[pos]
        here = value_at(rank)
        prev = next((value_at(j) for j in range(rank - 1, -1, -1)
                     if value_at(j) is not None), None)
        delta = None if here is None or prev is None else here - prev
        ahead = [value_at(j) for j in range(rank, min(len(values), rank + CREDIT_K + 1))]
        seen = [v for v in ahead if v is not None]
        delta_k = (max(seen) - here) if (here is not None and seen) else None

        ok = bool(kind in OK_KINDS)
        if delta_k is not None and delta_k > 0:
            reward = 1.0
        elif ok:
            reward = 0.2
        else:
            reward = 0.0

        repeated = bool(tick is not None and alarms_by_tick.get(tick) == LOOP_ALARM)
        after_restart = bool(restart_idx is not None and isinstance(join_idx, int)
                             and join_idx >= restart_idx)

        out.append({
            "schema": SCHEMA,
            "run_id": meta.get("run_id"),
            "tag": meta.get("tag"),
            "scenario": meta.get("scenario"),
            "phase": 3 if steps else 2,
            "model": (meta.get("backend") or {}).get("model") or "claude-opus-5",
            "effort": (meta.get("backend") or {}).get("effort"),
            "session_id": (meta.get("backend") or {}).get("session_id"),

            "wake_idx": wake_idx,
            "turn": (join or {}).get("turn"),
            "message_id": (join or {}).get("message_id"),
            "tool_call_idx": idx,
            # §9.1's two new columns. `by` is `"model"` or `"skill:<name>@<v>"` and
            # `skill_call_idx` is the parent call — an equality against
            # `tool_call_idx`, not a reconstruction. `step_idx` rides along because a
            # reader who has the parent wants the primitives in order.
            "by": by,
            "skill_call_idx": parent,
            "step_idx": row.get("step_idx") if by != "model" else None,
            # The WAKE's tick (see `reflex_spans`): `tool_calls.jsonl` carries no tick
            # and C21 keeps it that way, so this locates the call to a wake and not to
            # a moment. `ts` below is the moment.
            "tick": tick,
            "ts": row.get("ts"),

            "observation": {
                "report_before": row.get("report_before"),
                "wake_line": None if wake is None else _wake_line(wake),
                "memory_lines": None if wake is None else list(wake.get("reinjected")
                                                               or ()),
                "exposed_tools": meta.get("tool_names") or [],
            },
            "action": {"tool": row.get("tool_name"), "input": row.get("tool_input")},
            "result": {"outcome_kind": kind,
                       "text_head": (row.get("result_text") or "")[:TEXT_HEAD]},

            "labels": {
                "ok": ok,
                "kind": kind,
                "banked_delta": delta,
                "banked_delta_k": delta_k,
                "reward": reward,
                **labels_day,
                "repeated": repeated,
                "interrupted_by": _interrupted_by(row),
                "reflex_active": reflex_at(spans, row.get("ts")),
                "after_restart": after_restart,
                "memory_hit": bool(wake_idx in hit_wakes),
                "wiki_hit": wiki_recent(rows, pos),
                # §9's third missing column. Phase 2 has no local model, so these are
                # constants — and writing them now is the point: a column added in
                # Phase 3 would leave every Phase 2 day without it.
                "escalated": False,
                "escalation_reason": None,
                "decided_by": (meta.get("backend") or {}).get("model")
                or "claude-opus-5",
                "arm": b4.get("arm"),
            },
        })
    return out


def _wake_line(wake: dict) -> str:
    data = wake.get("event_data") or {}
    bits = " ".join(f"{k}={v}" for k, v in data.items() if v is not None)
    return f"[woke] {wake.get('event')}{(' · ' + bits) if bits else ''}"


#: What `body/protocols.interrupted_took_body` actually writes, measured off five live
#: days: `interrupted: stuck took the body — stuck — 62 ticks at (2586,407)`. The label
#: was looking for "interrupted by ", which appears in no result this project produces,
#: so `interrupted_by` was null on every row of every day.
_TOOK_THE_BODY = " took the body"


def _interrupted_by(row: dict) -> str | None:
    """Which reflex cut this call short — the harness's own word for it (§9.2).

    §9.2's table: an interrupted call is "not a bad decision, it is the body moving
    first", and a trainer that could not tell the two apart would learn the wrong thing
    from every bandage. The name is parsed out of the result text because that is where
    the harness puts it, and the exact phrasing is asserted in `tests/test_distill.py`
    so a change to the sentence fails there rather than silently emptying this column.
    """
    text = (row.get("result_text") or "")
    if row.get("outcome_kind") != "interrupted" or _TOOK_THE_BODY not in text:
        return None
    head = text.split(_TOOK_THE_BODY, 1)[0]
    return head.split()[-1].strip(".,:;—") or None if head.split() else None


# --- §9.3's selector -------------------------------------------------------------------

def _by(pair: dict) -> str:
    """A row's `by`, with `pairs/1`'s answer for a row that predates the column.

    A `pairs/1` file has no `by` and every row in it was the model's — that is what the
    file meant. Defaulting here rather than migrating the files is the whole reason §9.1
    grew the schema instead of replacing it (§13 C11).
    """
    return str(pair.get("by") or "model")


def select(pairs: list[dict], max_repeated: float = MAX_REPEATED_FRACTION) -> dict:
    """§9.3's five rules, in order, with a count of what each one removed.

    Rule 5 is §9.1's: **a row whose `by` is `skill:*` does not go into L2's training
    set.** What L2 learns is "given this observation, which tool do I call", and a
    primitive inside a skill is not that decision — the code made it. The PARENT row is
    kept, because calling the skill IS the decision. It is the same cut `reflex.jsonl`
    exists to make, one level up.
    """
    stats = {"in": len(pairs)}
    kept = [p for p in pairs if p["labels"].get("kernel_ok")]
    stats["dropped_not_kernel_ok"] = len(pairs) - len(kept)
    before = len(kept)
    kept = [p for p in kept if p["labels"].get("kind") not in DROP_KINDS]
    stats["dropped_body_error"] = before - len(kept)
    before = len(kept)
    kept = [p for p in kept if not _by(p).startswith("skill:")]
    stats["dropped_skill_steps"] = before - len(kept)

    positives = [p for p in kept if not p["labels"].get("repeated")]
    negatives = [p for p in kept if p["labels"].get("repeated")]
    # Rule 3: the negatives are capped as a fraction of the OUTPUT, so a day that
    # looped for half of itself cannot become half the training set.
    cap = int(len(positives) * max_repeated / max(1e-9, 1 - max_repeated))
    stats["repeated_available"] = len(negatives)
    stats["repeated_kept"] = min(cap, len(negatives))
    out = positives + negatives[:cap]
    stats["out"] = len(out)
    stats["after_restart"] = sum(1 for p in out if p["labels"].get("after_restart"))
    return {"pairs": out, "stats": stats}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_dirs", nargs="+")
    parser.add_argument("--select", action="store_true",
                        help="§9.3's selector over every directory given")
    parser.add_argument("--out", default=None,
                        help="where --select writes; default is stdout summary only")
    args = parser.parse_args(argv)

    everything: list[dict] = []
    for name in args.run_dirs:
        run_dir = Path(name)
        if not (run_dir / "meta.json").exists():
            print(f"skip {run_dir}: no meta.json", flush=True)
            continue
        pairs = distill(run_dir)
        path = run_dir / "pairs.jsonl"
        path.write_text("".join(json.dumps(p, default=str, ensure_ascii=False) + "\n"
                                for p in pairs), encoding="utf-8")
        kernel = pairs[0]["labels"] if pairs else {}
        print(f"{run_dir.name}: {len(pairs)} pairs · kernel_ok="
              f"{kernel.get('kernel_ok')} · class={kernel.get('day_class')} → {path}",
              flush=True)
        everything.extend(pairs)

    if args.select:
        chosen = select(everything)
        print(json.dumps(chosen["stats"], indent=2), flush=True)
        if args.out:
            out = Path(args.out)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text("".join(json.dumps(p, default=str, ensure_ascii=False) + "\n"
                                   for p in chosen["pairs"]), encoding="utf-8")
            print(f"wrote {len(chosen['pairs'])} to {out}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
