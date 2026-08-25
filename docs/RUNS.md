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
