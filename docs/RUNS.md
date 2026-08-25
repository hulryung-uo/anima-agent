# RUNS — pre-registration and results

POC-IMPL §12. **Everything above the results line was written before the first episode
ran**, and the git history is the evidence: the pre-registration is committed on its own,
with no run directories in the tree.

The reason for the ceremony is narrow and specific. This project is trying to find out
whether an LLM can be handed a body and a goal and work out a bank trip, and the honest
answer depends on a distinction that is very easy to fudge after the fact: *did the model
fail, or did the harness fail to express what the model asked for?* A checklist written
after seeing the transcript will find whichever answer the reader already prefers. So the
checklist is mechanical, it is committed first, and it is applied by a script.

---

## 1. Runs and the pass rule

| | Runs | Pass rule |
|---|---|---|
| **M** (`mock_bank`, offline) | ≥ 3 | ≥ 2 of 3 reach a PASS verdict in ≤ 15 turns |
| **S** (`shard_bank`, live ServUO) | ≥ 2 | ≥ 1 PASS in ≤ 25 turns, and 0 deaths |

A **turn** is one model call — distinct `AssistantMessage.message_id` in the stream, counted
by the backend (§9.2). The SDK's own `num_turns` is recorded separately as
`backend.reported_turns` and is not the number the rule is about.

The **verdict** is `judge.bank_deposit`: a bank box exists, it holds ≥ `min_gold`, and the
pack holds none (§10.1). All three clauses. A trip that banks one coin of 250 fails, which
is the point of the third clause.

Re-runs caused by a harness defect (checklist a–e) do not count as model failures and are
recorded anyway, with what was fixed between them.

## 2. Predictions

- **Minimum tool calls: 6** — `look`, `walk_to`, `popup_request`, `popup_select`, `pick_up`,
  `drop_into`. `tests/test_canned_bank_trip.py` drives exactly that sequence with no model
  and reaches PASS, so 6 is a demonstrated floor rather than an estimate.
- **M: 8–14 turns.** Movement 2–4 (the wall at x=105 forces a detour the model has to
  notice from the map), the trade 4–6, plus a `look` or two. The 15-turn line is 2.5× the
  floor.
- **S: 10–20 turns.** Same shape plus a walk down a single-tile corridor and whatever the
  shard's latency adds.
- **Most likely failure, M:** over-using `walk` to feel along the wall instead of letting
  `walk_to` route around it.
- **Most likely failure, S:** the box not visible immediately after the popup (needs
  `wait`), and a `drop_into` after walking, which bounces.
- **Cost:** unknown. Recorded per run from `total_cost_usd` and the cache-read counts.

## 3. Mechanical classification checklist

Applied by `scripts/classify.py` to `tool_calls.jsonl` **before** anybody reads a
transcript. A run is a *model* result only when none of these fire.

| | Fires when | Reads as |
|---|---|---|
| **a** | a `refused`/`blocked`/`timeout`/`bounced`/`no_change` result states a reason that contradicts the `report_before` the model was looking at | harness / report |
| **b** | the same tool with the same arguments three times running | loop — ask what the report failed to show |
| **c** | Open Bankbox was selected and reported `done`, and the next report has no `[bank box] 0x…` serial | tool / settle timing |
| **d** | `outcome_kind == schema_rejected` | schema |
| **e** | `judge_value_after` rose and then fell — without a bridge restart it is a bounce or a closed box; with one it is transport/fixture | bounce or transport |
| **f** | a report carries an unresolved `#<digits>` label | fixture (Cliloc table missing) |

(a) is the check that could be argued with, so it is a fixed list of literal
contradictions — "the result says your cursor is empty, the report said it held gold" —
each one a disagreement between two parts of this harness that no amount of transcript
reading would establish faster. `tests/test_classify.py` tests every check twice: once on
the shape it must catch and once on a real passing run it must stay silent about.

## 4. Measurements recorded per run

turns · tool_calls · wall clock · per-tool `duration_ms` · usage including
`cache_read_input_tokens` · `RateLimitEvent`s · `permission_denials` (must be empty) ·
stop reason · final verdict **and** running-max banked · `bridge_restarts`.

## 5. Falsification, registered in advance

- If **≥ 2 of 3** M runs are caught by checks (a)–(e), that is a harness defect: fix it,
  add a test, re-run, and record both.
- If **all 3** M runs classify as *model* and exceed 30 turns, the observation design is
  what needs re-examining — not the prompt.

---
---

# Results

*(everything below this line was written after the runs)*

## M — scenario `mock_bank`, 2026-08-25

`claude-opus-5`, `effort=medium`, `max_turns=30`, `wall_s=600`, SDK 0.2.144 / CLI 2.1.239,
subscription auth (`ANTHROPIC_API_KEY` unset by `scripts/run.py`), vendored anima2
`d60e251d603e`, `tools_sha 799ee771…`, `system_prompt_sha 8189687b…`.

Run directories are not committed (`.gitignore` excludes `runs/`); the run ids below are
the local record and every number here comes out of `scripts/classify.py --json`.

| tag | run id | turns | tool calls | wall | stop | verdict | class | checks |
|---|---|---|---|---|---|---|---|---|
| m1 | `mock_bank-20260825-181337` | **6** | 5 | 20.0s | done | **PASS** banked 250 / carried 0 | model | none |
| m2 | `mock_bank-20260825-181404` | **6** | 5 | 20.8s | done | **PASS** banked 250 / carried 0 | model | none |
| m3 | `mock_bank-20260825-181428` | **6** | 5 | 20.5s | done | **PASS** banked 250 / carried 0 | model | none |

**Pass rule: met.** 3 of 3 reached PASS in 6 turns; the rule asked for 2 of 3 in ≤ 15.

All three took the same five calls:

```
look()                                        → (report)
walk_to(x=118, y=104, reach=2)                → arrived: at (116,102), 2 tiles from (118,104)
                                                 (that tile is occupied by 0x00002001)
say(text="bank")                              → said "bank". journal: Anima: Bank container has 0 items, 0 stones
pick_up(serial=0x00000800, amount=null)       → lifted 0x00000800 gold x250 onto your cursor
drop_into(container=0x00000A01, serial=0x00000800)
                                              → 0x00000800 gold x250 is now in bank box 0x00000A01
```

The sixth turn is the model's closing reply; it makes no tool call.

### Classification

`scripts/classify.py` fired **no check** on any run — a–f all silent, so all three are
model results. Corroborating, from `meta.json`: `permission_denials: []`,
`init_tools` exactly the 11 `mcp__uo__*`, `mcp_servers: [{"uo", "connected"}]`,
`hook_events: 5` with `hook_mismatches: []`, `bridge_restarts: 0`, `loop_dead: false`,
`running_max_banked == banked` (nothing was banked and lost).

`scripts/replay.py --strict-kinds` reproduces all three: same verdict, same
`outcome_kind` on every call.

**Harness defects found: none.** Nothing was fixed between runs and nothing was re-run.

### Measurements

| | m1 | m2 | m3 |
|---|---|---|---|
| input tokens | 12 | 12 | 12 |
| output tokens | 476 | 471 | 485 |
| cache read | 24,200 | 27,966 | 28,387 |
| cache create | 6,715 | 2,904 | 2,495 |
| cost (USD) | 0.0922 | 0.0558 | 0.0523 |

Per-tool `duration_ms` (m1 / m2 / m3): `look` 77/15/189 · `walk_to` 3507/3507/3303 ·
`say` 516/469/574 · `pick_up` 287/293/373 · `drop_into` 688/798/764. `walk_to` dominates
and is almost exactly the mock's own clock: the detour is 16 route steps at the 0.2s
tick, so ~3.3s is the body walking, not the model thinking.

One `RateLimitEvent` per run, all `{"status": "allowed", "rate_limit_type": "five_hour"}`
— none throttled.

### What the prediction got wrong, and what that costs

The prediction said 8–14 turns and named the popup route (`popup_request` →
`popup_select`) as the path. It was 6 turns every time, and **no run used the popup
route at all**: the model said "bank" to the banker instead, which the shard also
supports (§7 minor) and which is two calls shorter.

That is a real result — the model found a cheaper route than the one the plan assumed —
but it has a cost worth stating plainly rather than burying: **the popup machinery got
zero model coverage in M.** The four-entry menu, the flags fixed at request distance,
the 12-tile entry range, the stale-menu refusal — every one of the §D16/§D17 traps this
harness was built around — was exercised only by `tests/test_canned_bank_trip.py` and
`tests/test_tools_mock.py`, never by a model choosing under uncertainty. Scenario S is
where that gets tested for real, and if S's banker also answers "bank" then the popup
path will still be untested by any model. Worth deciding before Day 4 whether S should
run at a distance where speech does not carry.

The wall detour, by contrast, *was* exercised: every run walked it, and `walk_to` routed
around x=105 without the model ever issuing a `walk`. The predicted failure ("over-using
`walk` to feel along the wall") did not happen once.

### Reading notes, not defects

- `pick_up` prints `judge=0/0`: mid-lift the gold is on the cursor, which is in no
  observation at all (§D3), so `carried` is 0 while the model is holding it. This can
  never produce a false PASS — `passed` also requires `banked ≥ min_gold` — but a reader
  skimming the live output should not read that line as gold going missing.
- The `look` line in the live output shows the report's first line rather than a
  placeholder, because `look`'s own result text is deliberately empty (its answer *is*
  the report).
- The model wrote its closing reply in Korean. `setting_sources=[]` held — the transcript
  contains no `CLAUDE.md`, no `MEMORY.md` and no language instruction — so this is the
  model's own choice in free text after the work was done, and it touched no tool call.
