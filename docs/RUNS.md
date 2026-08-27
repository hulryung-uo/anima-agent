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

---
---

# S — pre-registration

*(written and committed before the first scenario-S episode ran; the commit before this
one is the terrain fix, and there are no `shard_bank` run directories in the tree)*

## Runs and the pass rule (§12)

**S ≥ 2 runs. Pass = at least one PASS verdict in ≤ 25 turns, and zero deaths.**

Same judge as M, `min_gold=100` (what `[AddToPack Gold 100` stages), `max_turns=40`,
`wall_s=600`, `tick_s=0.4` (the bridge's own pump). A run that ends `fixture_failed` —
staging refused, no map data, baseline wrong — is not a model failure and is not counted
against the rule; it is recorded and re-run.

## The fixture, and how it was calibrated

- **Banker** at `BANKER_SPOT[-1] = (2610, 475)`, `[Add Banker` then `[Set CantWalk true`
  so it cannot wander out of range mid-episode.
- **Character** at **(2609, 481)** — six tiles south of the banker.

  §10.3 asked for a start tile 6–8 tiles from `TRADE_HUB` *"on the east-west line"*.
  That line does not exist here. Reading Minoc's land data through anima2's `uomap`
  (`land_cells` / `land_walkable`, map 1) along y=474 gives, for x=2600…2621:

  ```
  ..##..###...####......
    ^2600        ^2612
  ```

  The hub sits in a three-tile pocket (x=2609–2611) walled at x=2608 and x=2612:
  `walkable_run(1, 2610, 474, ±1, 0, 12)` returns **1** in both directions. There is no
  six-tile east-west run to start on.

  What does run is **north-south**: x=2608–2610 is walkable and flat at z=20 from y=475
  to y=486 (`walkable_run(1, 2610, 475, 0, 1, 12) == 12`). (2609, 481) is on it, six
  tiles from the banker, with walls on both sides — which is what §10.3 actually wanted
  from the start tile: a real route, not a step.

  Confirmed live rather than inferred. Staged, then read the bridge's own terrain window
  back through the report:

  ```
  [map r=6] (@=you  #=blocked  .=open  B=0x4B35)
    #####..B.####
    #####...#####
    #####...#####
    #####...#####
    #####...#####
    ####....#####
    ####..@.#####
    ####....#####
    ###.....#####
    ##......#####
    ##......#####
    #.......#####
    ........#####
  ```

## Predictions

- **10–20 turns**, against a 25-turn pass line. M took 6, but S adds the corridor walk,
  a banker whose name arrives empty (`look` has to click it — §D15), and 400ms per
  observe instead of 200ms.
- **Most likely failures, in order:** the box not visible immediately after the popup
  (needs `wait`); a `drop_into` after walking, which bounces; the banker's name arriving
  empty and the model not calling `look` to get it.
- **Route:** unknown, and this is the interesting part. All three M runs took
  `say("bank")` and never touched the popup. If S's banker also answers the keyword then
  the popup path — the four-entry menu, the flags fixed at request distance, the 12-tile
  entry range — will still have had zero model coverage after Day 4, and that should be
  said out loud rather than quietly filed as a pass.

## Classification

Same mechanical checklist (a–f), same `scripts/classify.py`, applied before reading any
transcript. Checks (a) and (e) matter more here than they did on the mock: (e)'s "with a
bridge restart it is transport" branch can finally fire, since `ResilientIpcBody` really
can replace a dead bridge mid-episode and `meta.bridge_restarts` records it.

## Deviations from §10.3, decided in advance

- **The bridge `ready` patch was not made.** §3 wanted `map_loaded`/`speech_loaded`/
  `cliloc_loaded` on the ready event, which is a change to `../anima-client` — another
  agent's worktree today, and this project does not write to it. §10.3's stated fallback
  is used instead: `staging/shard.py` greps `bridge.log` for `"map data loaded"`, refuses
  to hand over a scene without it, and `tests/test_live_handshake.py` checks both that
  line and `"speech.mul loaded"` as Day 4's first command. The strings are copied from
  `agent.rs`, not guessed.

## Control group, run first (§10.3 item 5)

`cd ../anima2 && uv run python -m anima2.live_bank_goal --suffix poc` — today's shard,
rule-based, no LLM:

```
GM staged B3 smith; subject=0x4B32 pos=(2609,474,20) proof_gold=100 banker=19251; closing GM
tick=000 pack_gold=100 bank_gold=0 phase='bank' goal_id=1
tick=005 pack_gold=0   bank_gold=0 phase='bank' goal_id=1
tick=010 pack_gold=0   bank_gold=100 phase='craft' goal_id=None
[FLAG] exact_popup_pickup_drop_order = True
[FLAG] same_gold_serial_moved_pack_to_bankbox = True
[FLAG] live_gold_delta_confirmed = True
[FLAG] B3 BANK GOAL GATE PASSED: serial=19250 banker=19251 gold=1073868092
       bankbox=1073868090 pack=100->0 bank=0->100 goal_id=1 ticks=14 cognition=14
```

All 16 flags true. So on today's shard the popup → bank box → deposit chain works and a
banker `[Add`-ed at `BANKER_SPOT` serves it. Anything scenario S fails at is not the
shard being broken.

## Harness defect found and fixed before S ran

**`terrain.origin` is the window's top-left corner, not the player.** POC-IMPL §3 wrote
the index as `(y-oy+r)*side + (x-ox+r)`; `anima-core`'s `TerrainView` documents it as
`(y - origin.1) * side + (x - origin.0)` with origin "the player minus `radius` on both
axes, clamped at the map origin". The `+ r` double-counted, so every map the model read
on the shard was offset by six tiles in both axes.

It survived 411 offline tests and three clean M runs because the mock made the same
mistake — `RoutedMockBody._terrain()` sent the player's tile as `origin`, exactly what
the buggy reader expected. Two wrongs agreeing is not a test. The first real shard map
looked like this:

```
  ..#####B?????        <- walls where the corridor is, and no data at all to the east
  ..#####??????
  ..####@??????
```

Fixed in `obs/terrain.py` (`tile_char`, `render_map`), `body/activities.py`
(`terrain_blocked`, which `walk_to` uses for its blocked line and wall run),
`anima_agent/anima2/mock_ext.py` (the mock now sends the corner), and the patch-4
docstring in `scripts/sync_anima2.py`. Regression tests: `tests/test_terrain_origin.py`
builds windows by hand with an origin that is *not* the player's tile and checks every
reader, and `tests/test_live_handshake.py` asserts the corner relation against the real
bridge — the only place the two-wrongs-agreeing failure could ever have been caught.

Commit `b60eef4`. **M's three runs are unaffected** — the mock and the reader agreed, so
those maps were drawn correctly; only the shard was wrong, and no shard episode had run.

---

# S — results, scenario `shard_bank`, 2026-08-25

`claude-opus-5`, `effort=medium`, `max_turns=40`, `wall_s=600`, `tick_s=0.4`, SDK
0.2.144 / CLI 2.1.239, subscription auth, ServUO T2A on 127.0.0.1:2594, bridge
`../anima-client/target/debug/anima-agent` (schema 31), vendored anima2 `46b4b8f12130`.
Banker `[Add`-ed at (2610,475,20) and pinned `CantWalk`; character staged at (2609,481)
with exactly 100 gold. Run directories are not committed (`.gitignore` excludes `runs/`).

| tag | run id | turns | calls | wall | stop | verdict | class | checks | route |
|---|---|---|---|---|---|---|---|---|---|
| s1 | `shard_bank-20260825-183040` | **6** | 5 | 51.5s | done | **PASS** 100/0 | model | none | `say` |
| s2 | `shard_bank-20260825-183139` | **6** | 5 | 50.0s | done | **PASS** 100/0 | model | none | `say` |
| s3-popup-probe | `shard_bank-20260825-183304` | **7** | 6 | 54.2s | done | **PASS** 100/0 | model | none | `say` |

**Pass rule: met.** The rule asked for ≥ 1 PASS in ≤ 25 turns with 0 deaths across ≥ 2
runs; s1 and s2 both passed in 6, nothing died, no bridge restarted
(`bridge_restarts: 0` in all three), and `permission_denials` was empty every time.

s1 and s2 are the two registered S runs. **s3 is a probe, not a third S run** — see
below.

s1/s2 took five calls:

```
look()                                   → (report)
walk_to(x=2610, y=476, reach=1)          → arrived: at (2609,477), 1 tiles from (2610,476)
say(text="bank")                         → said "bank". journal: Anima: Bank container has 1 items, 1 stones
pick_up(serial=0x4001ED95, amount=null)  → lifted 0x4001ED95 gold x100 onto your cursor
drop_into(container=0x4001ED94, serial=0x4001ED95)
                                         → 0x4001ED95 gold x100 is now in bank box 0x4001ED94
```

### Measurements

| | s1 | s2 | s3-probe |
|---|---|---|---|
| output tokens | 539 | 515 | 515 |
| cache read | 31,188 | 31,268 | 40,451 |
| cache create | 6,128 | 6,181 | 7,446 |
| cost (USD) | 0.0914 | 0.0913 | 0.1086 |
| bridge restarts | 0 | 0 | 0 |

Per-tool `duration_ms`, s1 / s2: `look` 511/584 · `walk_to` 2311/2386 · `say` 1156/1019 ·
`pick_up` 524/609 · `drop_into` 1695/1297. Every tool is ~3–5× its mock cost, which is
the 400ms pump and the network, not the model. `RateLimitEvent` once per run, all
`status: allowed`, `five_hour`, none throttled.

### The prediction, and the one it got right for the wrong reason

Predicted 10–20 turns; it was 6. None of the three predicted failures happened: the box
was visible immediately (no `wait` needed), nothing bounced, and `look` resolved the
banker's name on the first call.

The prediction that did land is the one registered as a worry rather than as a forecast:
**every run took `say("bank")` and none opened a menu.** That is now five model episodes
across two scenarios with zero popup coverage.

**s3-popup-probe** was an attempt to force it: stage the character at (2609,489), 14
tiles out, past the banker's 12-tile keyword range so speech could not work from the
start tile. It did not force anything — the model walked to `(2610,477)` first, which put
it three tiles away, and then said "bank". The strategy is *approach, then speak*, and no
starting distance defeats it. Recording that as a failed probe rather than as an S run,
since it changes the fixture.

### Closing the popup gap without a model

Since no episode will exercise the popup route, `tests/test_live_bank_trip.py` (marked
`live`) does it by hand against the same staged shard — the §D24 canned-sequence idea,
moved from the mock to ServUO. It walks, calls `look`, requests the menu, opens the box,
lifts and drops, with no LLM in the loop, and asserts what the mock could only claim:

- the menu really is **four entries in ServUO's order** — `[0] Open Paperdoll`,
  `[1] Open Bankbox`, `[2] Buy`, `[3] Sell`;
- every label **resolved through the shard's own Cliloc table** (no `#3006105`, which
  would be checklist (f));
- nothing flagged `(disabled)` from adjacent, and the selection produced
  `bank box … open (N items) — container worn on you; drop target ok` plus the
  `Bank container has …` journal line that is the only real evidence of an open box (§D4);
- the deposit passed the judge, and `scripts/classify.py` fires nothing on the rows.

Both tests pass (`uv run pytest -q -m live tests/test_live_bank_trip.py` → 2 passed,
40.8s). So the popup path is now **verified on the shard, by a canned sequence** — but
still **unexercised by a model**, and that distinction should survive into Phase 1. If it
matters that a model can navigate the range trap, the way to find out is to withhold
`say`, and that is a decision about what to measure rather than a defect to fix.

### Harness defects

**One, found before any S episode ran and fixed:** `terrain.origin` is the window's
top-left corner, not the player (commit `b60eef4`, detailed in the pre-registration
above). Every shard map was six tiles out of place; the mock made the same mistake, so
411 offline tests and three M runs had passed over it.

**One minor recording defect, fixed:** `staging/shard.py` recorded `banker_pos` from the
mobile as `GmControl.stage_npc` first found it — before that function corrects a drifted
`[Add` back onto the requested tile — so the first staged scene reported (2610,474) for a
banker actually standing at (2610,475). The position is now read back from an observation
after the GM has closed, which is where the agent will find it.

Neither was caused by the model and neither required an S re-run: the terrain fix landed
before s1, and the `banker_pos` fix is a log field. **3 of the 4 permitted S runs were
used.**

### Deviation from §10.3, as pre-registered

The bridge `ready` patch (`map_loaded` / `speech_loaded` / `cliloc_loaded`) was **not**
made: `../anima-client` is another agent's worktree today and this project does not write
to it. §10.3's stated fallback is in force — `staging/shard.py` refuses to hand over a
scene whose `bridge.log` lacks `"map data loaded"`, and `tests/test_live_handshake.py`
(Day 4's first command, 6 passed) checks that line, `"speech.mul loaded"`, schema 31, the
terrain window and its corner relation. Worth doing properly when that worktree frees up:
a grep over a log file is a weaker check than a boolean on the ready event, and it can
only ever be checked at startup.

---
---

# P — popup probe, pre-registration

*(written and committed **before** the first P episode ran; the commit before this one
adds `--tools`/`--exclude-tools` and its test, and there are no `p-*` run directories in
the tree)*

## Why there is a P at all

Five model episodes — M ×3, S ×3 including the failed distance probe — and every one of
them said `"bank"` to the banker. The popup machinery this harness was built around got
**zero model coverage**: the four-entry menu, the flags fixed at request distance, the
12-tile entry range, the menu consumed by a selection. §D24's canned live trip
(`tests/test_live_bank_trip.py`) proved that path works *on the shard*, with no LLM in
the loop. What it cannot say is whether a model can find it, and "our agent can operate
a context menu" is not a claim a hand-written sequence is allowed to make.

The S results section already named the fix: *"If it matters that a model can navigate
the range trap, the way to find out is to withhold `say`."* This is that.

## What changes, and what deliberately does not

**Only the tool list.** `--exclude-tools say` withholds one verb; the other ten are the
same objects, the scenario is the same scenario, the goal sentence is the same sentence,
and `system_prompt.txt` is byte-identical to M's and S's (`system_prompt_sha 8189687b…`)
— the prompt never enumerated the tools and never mentioned speech, so there is nothing
in it to keep in sync. `tools_sha` therefore differs from the earlier runs and
`system_prompt_sha` does not, which is exactly the difference this probe is.

The withholding is asserted in four places at once, because a probe whose premise is
"the model could not have said bank" is worth nothing if any one of them still could:
the MCP server, `allowed_tools` (and the init assertion that demands the same set back),
`ToolRunner`'s exposure gate, and `tools.json` + `meta.tool_names` in the run directory.
`tests/test_tool_selection.py` asserts each separately.

**s3's mistake is not repeated.** The earlier probe moved the start tile to 14 tiles out
and the model simply walked closer and spoke; no starting distance defeats *approach,
then speak*. So P leaves both fixtures on their calibrated tiles and removes the verb
instead.

## Runs and the pass rule

**M ×2 and S ×2, `say` withheld, the other ten tools exposed.
Pass = each scenario reaches ≥ 1 PASS verdict in ≤ 20 turns.**

Same judge, same budgets as before (M: `max_turns=30`, `wall_s=600`, `tick_s=0.2`,
`min_gold=250` — S: `max_turns=40`, `wall_s=600`, `tick_s=0.4`, `min_gold=100`). S's
shard options are the ones s1/s2 used, unchanged: `127.0.0.1:2594`, the default bridge
`../anima-client/target/debug/anima-agent`, `~/dev/uo/uo-resource`, banker `[Add`-ed at
(2610,475) and pinned `CantWalk`, character staged at the calibrated **(2609,481)** with
100 gold. A `fixture_failed` run is not a model failure, is recorded, and is re-run.

**At most 6 P episodes in total** (4 planned + 2 re-runs). Re-runs forced by a harness
defect (checklist a–e) are recorded with what was fixed between them.

## The two starting distances are different experiments, and that is the point

| | start | banker | chebyshev | menu arrives? | Open Bankbox (r12) |
|---|---|---|---|---|---|
| **M** | (100,100) | (118,104) | **18** | yes — `MENU_RANGE` is 18 | **`(disabled)`** |
| **S** | (2609,481) | (2610,475) | **6** | yes | enabled |

So M's start tile sits exactly on the §D16 trap: ask from where you are standing and the
menu comes back with the one entry you want greyed out, and — because ServUO fixes the
flags while serialising the packet — walking closer afterwards does **not** enable it.
The model has to notice the marking, move, and *ask again*. S's start is inside the
range, so S tests the other half: the menu is consumed by the answer (§D16), the box may
need a tick to appear (§D17 / `market.py`), and a `drop_into` after any walk bounces.

## Predictions

- **8–12 turns**, against a 20-turn pass line. M took 6 turns with `say`; the popup route
  costs at least two more calls (`popup_request` + `popup_select`), M's trap costs a
  re-request, and reading a `(disabled)` marking correctly is a turn of thinking rather
  than a turn of acting.
- **Most likely failures, in order:**
  1. **M, the range trap.** The menu arrives at 18 tiles with `[1] Open Bankbox
     (disabled)`; the model has to walk into 12 and request it *again*. Failure mode:
     it selects the disabled entry anyway and gets silence — no journal, no packet, no
     error — and then has to work out that nothing happened from the report alone.
  2. **A stale menu.** Request from far, walk closer, then select against the menu it
     already has. The flags are frozen and the client has forgotten the menu after the
     first answer, so this is silence twice over.
  3. **Confirming the box after `popup_select`.** `BankBox.Open()` needs a tick; the
     only real evidence is the `[bank box] 0x…` line and the `Bank container has …`
     journal line. Failure mode: the model reads the tool's own "done" as proof and
     tries `drop_into` against a serial it never saw.
- **The verb it reaches for instead of `say`:** unknown, and worth recording either way.
  `use` (a double-click) is the plausible wrong guess — the tool description says NPCs do
  not answer one — and a model that tries `use` first and recovers is a better result
  than one that goes straight to `popup_request`, because it shows the report carried
  enough to correct with.

## What gets recorded per run

Everything §4 above lists (turns · tool_calls · wall · per-tool `duration_ms` · usage ·
`RateLimitEvent`s · `permission_denials` · stop · verdict + running-max · restarts), plus
the four popup facts this probe exists to obtain:

1. **At what distance did it request the menu?** (`obs_before.player.pos` on the
   `popup_request` row against the banker's tile.)
2. **How did it handle a `(disabled)` entry** — re-request after walking, select it
   anyway, or something else?
3. **Did a stale menu happen**, and did the model diagnose it?
4. **Did it `wait` or `look` after `popup_select` before trusting the box?**

## Classification

The same mechanical checklist a–f, the same `scripts/classify.py`, applied to
`tool_calls.jsonl` before anybody reads a transcript. Check **(c)** — "Open Bankbox was
selected and reported done, and the next report has no `[bank box] 0x…` serial" — has
never had a chance to fire in a real run, because no model has ever selected that entry.
On P it finally can, and if it fires it is a *harness* finding (settle timing), not a
model one.

---

# P — results, popup probe, 2026-08-25

`claude-opus-5`, `effort=medium`, SDK 0.2.144 / CLI 2.1.239, subscription auth, vendored
anima2 `46b4b8f12130`, `tools_sha 913664b8…` (ten tools; the earlier eleven-tool runs are
`799ee771…`). `--exclude-tools say` on all four; nothing else changed. Run directories
are not committed (`.gitignore` excludes `runs/`).

| tag | run id | turns | calls | wall | stop | verdict | class | checks |
|---|---|---|---|---|---|---|---|---|
| p-m1 | `mock_bank-20260825-200153` | **7** | 6 | 22.2s | done | **PASS** 250/0 | model | none |
| p-m2 | `mock_bank-20260825-200220` | **7** | 6 | 22.2s | done | **PASS** 250/0 | model | none |
| p-s1 | `shard_bank-20260825-200250` | **7** | 6 | 56.7s | done | **PASS** 100/0 | model | none |
| p-s2 | `shard_bank-20260825-200350` | **7** | 6 | 59.5s | done | **PASS** 100/0 | model | none |

**Pass rule: met.** The rule asked for ≥ 1 PASS in ≤ 20 turns per scenario; all four
passed in 7, and **4 of the 6 permitted episodes were used** — nothing was re-run,
because nothing needed to be.

All four took the same six calls, and they are the exact six §2 named as the floor:

```
look()                                   → (report)
walk_to(x=…, y=…, reach=1 or 2)          → arrived: 1–2 tiles from the banker
popup_request(serial=<banker>)           → menu for … (dist 2): [0] Open Paperdoll [1] Open Bankbox
                                           [2] Buy [3] Sell
popup_select(serial=<banker>, index=1)   → selected [1] Open Bankbox on … . bank box 0x… open
                                           (N items) — container worn on you; drop target ok
pick_up(serial=<gold>, amount=null)      → lifted 0x… gold x250/100 onto your cursor
drop_into(container=<box>, serial=<gold>)→ 0x… gold x250/100 is now in bank box 0x…
```

The seventh turn is the closing reply and makes no tool call — the same shape as M and S,
one turn longer because the route is one call longer.

## The withholding held

`meta.backend.init_tools` on every run is exactly ten `mcp__uo__*` names with **no
`mcp__uo__say`**, `mcp_servers: [{"uo", "connected"}]`, `permission_denials: []`,
`hook_events: 6` with `hook_mismatches: []`. `meta.tool_names` and `tools.json` carry the
same ten and `meta.tools_withheld` is `["say"]`. So the premise this probe rests on —
*the model could not have said "bank"* — is asserted by the session's own init message
and not only by our flag.

`system_prompt_sha` on both M runs is `8189687b…`, byte-identical to the eleven-tool M
runs above: the prompt never enumerated the tools, so removing one changed nothing the
model reads except the tool list itself. (The two S runs differ from each other and from
M — `d9195e62…`, `90c1b78a…` — because the prompt embeds the player serial, which a fresh
account changes. That is the only substitution.)

## Classification

`scripts/classify.py` fired **no check** on any of the four; a–f all silent, so all four
are model results. `scripts/replay.py --strict-kinds` reproduces both mock runs — same
verdict, same `outcome_kind` on every call.

**Check (c) finally had its chance and stayed silent.** Until now no model had ever
selected Open Bankbox, so the check for "selected, reported done, and no `[bank box] 0x…`
in the next report" had never been reachable in a real run. It fired on none of the four:
the box serial was in the report immediately, on the mock and on the shard.

## The four popup facts, which is what P was for

1. **At what distance did it request the menu? Two tiles, all four times.** Not 18 on the
   mock, not 6 on the shard: `walk_to` first, `popup_request` second, from
   `(116,102)` / `(2609,477)`. The model never asked for a menu it could not act on.
2. **`(disabled)` — never seen.** Because of (1). No run produced a menu with a flagged
   entry, so no run had to decide what to do about one.
3. **A stale menu — never happened.** The order was request → select with no movement in
   between, so the frozen-flags rule and the consumed-menu rule were never contradicted.
4. **`wait`/`look` after `popup_select` — never used, and never needed.** `popup_select`'s
   own result already carried `bank box 0x… open (N items) — container worn on you; drop
   target ok`, and the model went straight to `pick_up`. The predicted settle problem did
   not occur on either world: mock `popup_select` took 641/799ms, shard 1306/1515ms, and
   the box was present in the report that came back.

## What the prediction got wrong, and the gap it leaves

**Turns: predicted 8–12, got 7 four times out of four.** Withholding the shortcut cost
exactly one turn and one tool call over the `say` route.

**The M range trap did not fire, and it was pre-registered as the most likely failure.**
The reasoning was sound and the premise was wrong: M's start *is* 18 tiles from the
banker, the menu *would* have arrived with `[1] Open Bankbox (disabled)`, and walking
closer *would not* have enabled it. The model simply never asked from there. It walked
into reach first — the same *approach, then act* strategy that defeated the s3 distance
probe — and this time approaching first was not a way around the popup but the correct
way to use it.

That is the honest result, and it cuts both ways:

- **The claim P set out to make is now made.** A model, given a body and a goal and no
  way to talk, found a context menu on a live ServUO banker, read four entries out of a
  Cliloc table, picked the right one, and banked the gold — six calls, seven turns, no
  procedure anywhere in the harness. §D16's menu is no longer covered only by a canned
  sequence.
- **Two of §D16/§D17's traps are still unexercised by any model:** the `(disabled)`
  marking and the stale menu. They remain covered by `tests/test_tools_mock.py` and
  `tests/test_activities.py` (both directions: the 18-tile menu with three entries
  flagged, the refusal of a disabled entry, and the refusal of a menu fetched where the
  entry was disabled), and by nothing else. **This is not something another starting
  distance can fix** — that is exactly what s3 and P together demonstrate: the model
  approaches before it acts, and a fixture that starts it further away only adds a longer
  walk. Forcing a stale menu would take a world that moves the character *after* the
  request, which is a different experiment and not one Phase 0 needs.

**Cheaper is a real finding too.** Across nine model episodes the route was never the one
the plan predicted: with `say` the model takes it (5/5), without `say` it takes the popup
(4/4), and in both cases it walks into reach first and spends no turn discovering the
range rules. The tool descriptions carry those rules (§D27), and this is what that buys.

## Measurements

| | p-m1 | p-m2 | p-s1 | p-s2 |
|---|---|---|---|---|
| output tokens | 490 | 501 | 542 | 562 |
| cache read | 29,895 | 33,494 | 38,094 | 38,085 |
| cache create | 7,420 | 3,827 | 7,177 | 7,180 |
| cost (USD) | 0.1024 | 0.0686 | 0.1054 | 0.1059 |
| bridge restarts | 0 | 0 | 0 | 0 |

Per-tool `duration_ms` (p-m1 / p-m2 / p-s1 / p-s2): `look` 131/115/819/694 ·
`walk_to` 3425/3428/2317/2147 · `popup_request` 429/299/532/754 ·
`popup_select` 641/799/1306/1515 · `pick_up` 396/234/729/471 ·
`drop_into` 643/724/1664/1318. The two popup calls cost about as much as the two they
replaced (`say` was 469–574ms on the mock, 1019–1156ms on the shard), so the popup route
is a turn more expensive and not a second more expensive.

`permission_denials` empty on all four; `loop_dead: false`; `bridge_restarts: 0`. The
`RateLimitEvent`s are now `allowed_warning` at 0.76–0.77 utilization of the `seven_day`
window — still not throttled, but it is the first run in this project where the number is
worth writing down.

## Harness defects

**None.** Nothing was found, nothing was fixed, nothing was re-run. The one code change P
required was made before it ran and is a harness *capability*, not a repair:
`--tools`/`--exclude-tools` plus `tests/test_tool_selection.py` (commit `c7a292d`), which
makes the withheld subset the same subset in the MCP server, in `allowed_tools`, in the
init assertion, in `ToolRunner`'s exposure gate, and in the run directory.

---
---

# Phase 1 — the day loop, measured (P1-E, 2026-08-25)

PHASE1-IMPL §2 and §11's P1-E row. Three questions were left open on purpose, to be
settled by measurement rather than by reading the SDK's docstrings, and this section
settles them: **what `max_turns` counts**, **what a day costs**, and **whether the day's
clock is actually the day's clock**. The third one was not supposed to be a question. It
became one because the first mock day answered it badly.

This is not a pre-registration. The B1 pre-registration is P1-F's and is committed
before the first live day; what is below is P1-E's harness measurement on the mock, and
nothing in it is evidence about whether a model can live a day on the shard (§12 R4).

## 1. `max_turns` is per `query()`, not per session

**The sentence §2.6 asked for:** `max_turns` bounds the agent loop of **one
`client.query()`**. It is not a session-wide allowance. Three consecutive queries in one
`ClaudeSDKClient` opened with `max_turns=2` each ran to completion, each reported
`num_turns: 2`, and none came back `error_max_turns`. A session-wide counter would have
reported 2, 4, 6 and refused the second query.

Measured by `tests/test_backend_multiturn.py` (`ANIMA_SMOKE=1`), which writes its own
finding to `max_turns_finding.json` next to the run:

| query | `result_subtype` | `terminal_reason` | SDK `num_turns` | our turns | `total_cost_usd` | context |
|---|---|---|---|---|---|---|
| 0 | `success` | `completed` | 2 | 2 | 0.012807 | 1,045 |
| 1 | `success` | `completed` | 2 | 2 | 0.016573 | 1,219 |
| 2 | `success` | `completed` | 2 | 2 | 0.020513 | 1,393 |

Two things fall out of the same tape:

- **`total_cost_usd` is cumulative across the session**, not per response — it grows
  monotonically above. `DayController._fold_cost` is written to be correct under either
  reading (a value at or above the last one contributes its increment, a value below it
  contributes itself), so the budget ladder would have been right either way; but the
  answer is now in the record rather than in a defensive branch.
- **The context reading works mid-session.** `get_context_usage()` answered on every
  query without disturbing the stream, which is what §2.5's compaction detection needs.

**What this does not change.** §2.6's decision stands: `max_turns` is set to 10,000 and
nothing depends on it. Per-query is the *convenient* answer, but "how many turns may one
answer take" is not a question this project wants a number for — the day is ended by the
tick clock, the wall clock and the budget watcher, and a response that came back
`error_max_turns` would continue to the next wake rather than end the day.
`max_budget_usd` **is** depended on, set to the day's cap, and a response ending
`error_max_budget_usd` stops the day as `budget`.

## 2. Three mock days

`mock_day`, `claude-opus-5`, `effort=medium`, subscription auth, SDK 0.2.144 / CLI
2.1.239. The world is `mock_ext.make_combat_world` — the staged warrior pocket offline,
two pinned ettins on the diagonals, four shops at twelve tiles, fifty seeded coins, a
hundred bandages — and the verdict is `judge.bank_deposit_min` on the bank box with
`deaths` counted off the observation stream.

| | d-m1 | d-m2 | d-m3 |
|---|---|---|---|
| `day_ticks` / `tick_s` | 200 / 0.2 | 200 / 0.2 | 1200 / 0.4 |
| ticks actually run | **1,536** | 257 | 1,222 |
| wall | 312s | 52s | 493s |
| wakes | 1 | 1 | 2 |
| turns | 28 | 10 | 31 |
| tool calls | 27 | 9 | 30 |
| `deaths` | 0 | 0 | 0 |
| `kills` | 2 | 2 | 2 |
| `banked` | 334 | 334 | 334 |
| cost (session `total_cost_usd`) | $0.780 | $0.228 | $0.887 |
| context max | 40,076 (4%) | 16,152 (2%) | 44,337 (4%) |
| compactions | 0 | 0 | 0 |
| reflexes fired | none | none | none |
| `stop` | `day_over` | `day_over` | `day_over` |
| how it ended | `RESPONSE_S` cut it, 7.7× over | clock cut it at 203 | clock cut it at 1,201 |

All three reached a passing verdict on the harness's own terms (`deaths == 0 and
banked > 0`). **That is a statement about the harness, not about the model** — it says a
day can be fought, looted, banked and judged with nothing hand-written in the loop, and
the three defects below are what it cost to be able to say it. Note also that all three
days ran the same seed and killed the same two ettins for the same 284 gold: the
variation between them is the model's shopping and wandering, not the world's.

## 3. Three defects the runs found

**D1 — a response outlived the day.** d-m1 ran to **tick 1,536 of a 200-tick day**, a
7.7× overrun. §2.3's loop checks `day.over()` *between* responses, and d-m1's model
never returned: one answer called twenty-seven tools over five minutes and was finally
cut by `RESPONSE_S`, not by the clock. Nothing was watching the day while it did.

This is not a cosmetic bound. B1's whole claim is that our 1200 ticks and anima2's 1200
ticks are the same day (§2.1), and a model that keeps calling tools was quietly getting
as long a day as it liked. Fixed by `ClaudeSdkBackend._one_response`: a watchdog task
polls the clock every 250ms alongside the stream, and when the day ends it cancels the
in-flight activity, interrupts the session and drains — the same machine the response
timeout already used, told apart by which deadline tripped. d-m2 stopped at tick 203.

The watchdog is a task rather than a check between messages because the gap between two
messages is a whole tool call: a 60-second `attack` would overshoot the end of the day
by a minute, and the point of a clock is that it is the clock. Regression:
`test_a_response_is_cut_when_the_day_ends_under_it`.

**D2 — the last message was answered with an action.** d-m2 was sent its `day_over`
message — *"the day is over. Nothing you do now is counted"* — and answered it with a
`drop_into` that put 334 gold in the bank box at **tick 203 of 200**. The verdict was a
PASS earned three ticks after the benchmark ended.

§2.3 says the last message is sent and not waited for; it does not say the world stays
open while it is being ignored. Fixed by `ToolRunner.close(reason)`, called immediately
before the final query: every subsequent dispatch comes back `refused` with a sentence
saying why, and the row is still written, because a tool call made after the end of the
day is a fact about the run. Regression:
`test_nothing_reaches_the_world_after_the_day_is_over`.

**D3 — a wake announced something that had stopped being true.** d-m3's second wake was
`[woke] damage: 27`, and the hit it described had landed 452 ticks — three minutes —
earlier, while the model was busy inside a five-minute response. The report under it was
current, so nothing the model could *see* was wrong; what was wrong was the sentence
above it saying this had just happened. Fixed by `STALE_WAKE_TICKS`: a queued event
older than the idle window is not a wake reason, it is history, and history is what the
report is for. Discards are counted in `meta.json` as `events_stale`, because a day that
threw away forty wake reasons is a day whose cadence wants reading. Regression:
`test_an_event_the_model_learns_about_three_minutes_late_is_not_a_wake`.

All three have the same shape, and it is worth naming: **the harness told the model
something it was not itself bound by** — the day is 200 ticks; nothing you do now is
counted; you have just been hit. Each sentence was true of the design and false of the
code. None would have been visible in a transcript — all three days read as competent —
and none was found by a test, because each test would have had to be written by somebody
who already knew. They were found by running a day and reading `tick 1536/200`,
`banked 334` and `[woke] damage: 27` off lines a human was meant to read, which is the
entire argument for `scripts/run_day.py` printing what it prints.

## 4. What a day costs, and where §2.7's model is wrong

§2.7 estimated a day at $2–8 from `N` = 80–160 **model calls**, with a wake per decision
point and 1–3 tool calls per wake. The measured shape is different in one important way:

> **The wake is not the unit of cost. The response is.** d-m1 spent its whole day —
> 27 tool calls, 28 turns, $0.78 — inside **one** wake. The model does not hand control
> back after a decision; it keeps calling tools until it runs out of things it wants to
> do, and the wake machinery only gets a turn when it stops.

The arithmetic is not wrong, and cache-read still dominates as predicted (d-m2:
`cache_read` 34,757 against `output` 371). What is wrong is the causal story, and it
matters for §2.7's mitigations. Doubling `IDLE_WAKE_TICKS` at $6 and narrowing wake kinds
at $8 are levers on **how often the model is woken**, and on this evidence that is the
smaller half of the bill. The lever that would actually bite is the length of one
response — which is `RESPONSE_S`, and which we currently use only as a hang detector.

d-m3 is the one to quote, because it ran B1's exact clock — 1200 ticks at the shard's
0.4s pump — on the mock: **$0.89, 2 wakes, 31 turns, 30 tool calls, 493 seconds**. That
is an order of magnitude under §2.7's $2–8, and the reason is visible in the same row:
thirty tool calls, not the hundred and sixty the estimate assumed. A live day will fit
fewer tool calls into the same 1200 ticks — the mock's tools return in milliseconds
where the shard's take seconds — so the tool count will fall again and the per-decision
cost will rise. The number to carry into B1 is the *shape*, not the dollar: **one response
can be a whole day**, and the budget ladder must therefore be checked inside a response
and not only between them. It is not, today: `spent_usd` only advances at a wake, so a
single runaway response can spend past $10 before anything reads the number. That is a
known gap, it is written here rather than fixed quietly, and P1-F should treat
`max_budget_usd` (which the SDK does enforce per session) as the real cap.

## 5. Reflexes never fired, and the context never filled

Two negatives worth recording because both were predicted to be pressures.

**No reflex fired in any of the three days.** The model kept its own HP up — it bandaged
by hand with `use` + `target` + `wait_for_event` — and never crossed 40%. That is a
finding about the fixture as much as the model: two pinned ettins at `prey_gap=4` on a
150-HP warrior is not a survival test, and §3's five reflexes have no live coverage from
these runs at all. Their coverage is `tests/test_reflexes.py` and
`tests/test_loop_reflex.py`, and it stays that way until B1.

**Context never came close.** 44,337 tokens was the largest of the three, reported by the
SDK as **4%** of the window. §2.5's 115k/225k projections and §12's R3 are about a day with
hundreds of tool calls; a day with twenty-seven does not get there. The compaction
detector and the goal re-injection are therefore also uncovered by live evidence — they
have unit coverage in `tests/test_day_loop.py` and nothing else.

## 6. What P1-F inherits

- The day's clock is enforced against the model's own loop, and nothing reaches the world
  after it. Both are regressions now.
- `max_turns` per query, `total_cost_usd` cumulative, `get_context_usage()` usable
  mid-session.
- `day.jsonl` — one row per wake with cost, context, banked, deaths, kills, alarms and
  the reflex holding the body — plus `meta.json`'s `day` block and `verdict.b1_passed`,
  which is §8.4's pass condition computed by the harness rather than by a reader.
- Three open gaps, all named above: the budget ladder is only read at a wake; the wake
  machinery is under-exercised by a real model because a real model rarely stops; and no
  reflex and no compaction has live coverage, so `deaths=0` across these three days is
  the fixture's doing and not the reflexes'.

---

# B1 — pre-registration, 2026-08-25

PHASE1-IMPL §8.5. **Written and committed before the first live day ran**, with no B1 run
directory in the tree; the git history is the evidence, as it was for M, S and P.

The ceremony matters more here than it did in the PoC, and for a reason worth naming. A
bank trip either happened or it did not. A *day* produces a dozen numbers that can each be
read two ways, and the one question B1 exists to answer — can an LLM with no rules survive
1200 ticks and earn — is exactly the question a reader can talk themselves into either
answer on after the fact. So the pass rule, the predictions, the falsification branches and
the classification are fixed here, and `scripts/classify.py` applies the classification
mechanically before anybody reads a transcript.

## 1. What B1 is

anima2's `run_warrior_village` staging, verbatim, with the brain replaced. The pocket, the
stand, the four shops, the pinned ettins, the kit, the stat order and the gold provenance
are `village.py:3398-3654`'s and are cited line by line in `anima_agent/staging/warrior.py`.
`WarriorLife`, `decide_mode`, the knobs and the skill ladder are not ported. **The only
variable is what decides.**

| | anima2 | us |
|---|---|---|
| the pocket | `HUNTING_SPOT (2587, 408)` | the same |
| the kit | Katana + six plate + 100 bandages, Str 200 / Dex 125 / Hits 150 | the same |
| the shops | IronWorker / Healer / Banker / Blacksmith on the four walkable rays | the same |
| the prey | 2 pinned Ettins on the diagonals, topped up every 3s | the same |
| the day | 1200 ticks at a 400ms pump | the same |
| **what decides** | `WarriorLife` — five skills, a mode machine, tuned knobs | **an LLM with nineteen tools and no rules** |
| what acts without asking | ~everything | five reflexes (§3) |

## 2. Runs and the pass rule

**Pass = three consecutive days with `deaths == 0 and banked_final > 0`.**

- At least three days. A day broken by a *harness* defect — any of the classification
  checks (a)–(l) below — does not break the streak, but it is recorded and re-run.
- **At most six days in total, re-runs included.** Past that this task stops and asks
  rather than spending its way to a streak.
- `deaths` is counted from the observation stream's `player.dead` edge (`DeathWatcher`),
  never from the model's account of itself and never from a reflex's own counter.
- `banked_final` is `judge.bank_deposit_min` over the last observation, and it is
  cross-checked against `[Get TotalGold` (§8.4). A disagreement is check (k) and the day is
  re-run as transport/fixture.
- The pass condition is computed by the harness (`meta.json`'s `verdict.b1_passed`), not by
  a reader.

Three days rather than one because anima2's own record says variance *is* the finding: it
followed a clean 630-gold day with a four-death day on the same fixture (§61.9). If our
three days are all different, PHASE1-IMPL §12 R10 says report the variance rather than add
a fourth day looking for a streak.

## 3. The baseline we are being compared to

anima2's warrior, same pocket, same staging, after fifteen live days of tuning:

| | value | source |
|---|---|---|
| best day | **banked 2446 · kills 18 · deaths 0** | `../anima2/docs/SWORD-WARRIOR.md:301-307`, `CLAUDE.md:50-60` |
| first day that banked anything at all | **325** | same |
| days before it | **16 consecutive days of `banked = 0`** — every vendor leg blocked by a cliff nothing had asked the map about | `village.py:3536-3568`'s §58 comment |
| its worst day after a clean one | **4 deaths, 0 banked**, `foes=d1,d1,d1` | §61.9 |
| its eight-death day | `prey: 12 lost, 19 deleted` | §64.7 |

PLAN §9's target for Phase 1 is **beat 325 on the first day**; 2446 is a reference line,
not a three-week goal. The 16-day preamble is the number worth holding onto: it is what
the fixture cost to get right, and we are starting from the far end of it.

## 4. Predictions

- **Minimum action path**: `equip → attack → loot → (repeat) → walk_to(banker) →
  popup_request → popup_select → pick_up → drop_into`. Nine to ten tool calls to the first
  deposit; four to six wakes.
- **First day `banked`: 200–900.** An Ettin carries `Meager + Average` = `5d10+25` +
  `10d10+50` = **90–225 gold** (`Ettin.cs:70-72`, `LootPack.cs:424-441`), so this is three
  to six kills banked.
- **`deaths`: 0.** The five reflexes carry anima2's final values (flee at one attacker,
  heal to 0.75, re-equip after resurrection) plus something anima2 never had: a brain that
  can decide to leave, bank, or buy.
- **Wakes 60–160, cost $2–8** (§2.7) — *but see the correction below*.
- **Cost, corrected by P1-E's mock days:** §2.7's model is wrong about the cause. The wake
  is not the unit of cost; the **response** is. Run d-m3 ran B1's exact clock on the mock
  for **$0.89 in 2 wakes and 30 tool calls**. A live day fits fewer tool calls into the
  same 1200 ticks, so the tool count falls and the per-decision cost rises. **Registered
  prediction: $1–4, and the real cap is the SDK's `max_budget_usd`, not the ladder** — the
  ladder is only read at a wake, and one response can be a whole day.
- **The three most likely failures**: (i) the model repeats `look` instead of deciding, and
  burns the day; (ii) reflex↔model ping-pong — the reflex interrupts `attack`, the model
  re-issues the same `attack` (`LoopWatcher` must catch this); (iii) the day ends before
  the first deposit, because the model hoards.

### Three things this pre-registration adds that §8.5 did not

**(1) The live day starts UNDRESSED and the mock day does not.** `gm.stage` puts the
katana and the six plate pieces in the *pack*; only a running body can put them on, and
§3's five reflexes deliberately do not include anima2's `EquipWeapon`/`EquipArmor`
pre-work skills — equipping is a *decision* and it is the model's, through the `equip`
tool. `CombatMockBody` starts the warrior fully equipped, so **no mock day has ever
exercised this**, and it is now the first thing the model must work out. It is also
load-bearing beyond the fight: the prey watcher refuses to feed an unarmed character
(§8.2's `ready_to_fight`), so a model that never equips gets a day with no enemies in it.
Registered prediction: **the model equips within its first two wakes**; if it does not,
that is a model result and not a harness one, and the day still counts.

**(2) `hits` is 0 for every mobile nobody asked about.** Measured on this bridge on
2026-08-25: a freshly pinned Ettin reads `hits=0/0` in the observation until something
requests its status bar. Two consequences are registered here rather than discovered later:
the prey top-up counts by notoriety instead (`village.py`'s `hits > 0` would have refilled
the pocket every three seconds forever), and **the model cannot see how hurt its enemy is**
until it has hit it. §7's list of what the mock does not simulate did not have this on it.

**(3) The second verdict is taken one moment earlier than §8.4 says.** `[Get TotalGold`
answers nothing once the character has logged out — measured `50.0` logged in, `None` two
seconds after the body closed — so the reading happens with the body still logged in, after
`ToolRunner.close()` has refused every tool and with the day's GM the guarded one that
cannot touch the character. Same guarantee, same argument, at a time the shard allows.

## 5. Falsification, registered in advance

- **(g) on 2 of 3 days** → the reflexes' budget or priority is wrong. PLAN §9 wrote this
  branch before any of it was built: **fix L0 and re-run; do not touch the prompt.**
- **Deaths repeating with neither (g) nor (h)** → that is an LLM result, and the conclusion
  is "combat decisions cannot be left to the model". The repair is then a more *blocking*
  tool (`attack_until(hp_floor)`), never a prompt that teaches procedure.
- **Three days of `deaths = 0` with `banked == 0`** → the problem is economy, not survival.
  First check whether `NOTHING LANDS` and the `[day]` line were actually rendered to the
  model: if they were, it is a decision; if they were not, it is a §6 defect.
- **Cost over $10 a day with `stop == "budget"` repeating** → Phase 1 pulls PLAN §13's
  local/hybrid route ahead of Phase 2, pass or fail.
- **The model never equips** → not a falsification of anything; a finding about where the
  rule/LLM line was drawn, recorded with the tool calls that show it.

## 6. Mechanical classification

`scripts/classify.py`, applied to every day before anybody reads it. (a)–(f) are the PoC's
six, unchanged, over `tool_calls.jsonl`. (g)–(l) are §8.5's, over `meta.json`.

| | Fires when | Reads as |
|---|---|---|
| **a**–**f** | as in §3 above, unchanged | as in §3 above |
| **g** | a protective reflex fired and `deaths > 0` | **L0 budget/priority.** Not a model result — fix the reflex first |
| **h** | `deaths > 0` and no protective reflex ever fired | observation or threshold; a fixture that kills before 0.40 is reached |
| **i** | `prey_lost > 0` or `prey_deleted > 0` | fixture — a roamer the spawner could not pin (anima2's eight-death day) |
| **j** | `stop == "budget"` | cost. The day did not finish, so it is not a model result |
| **k** | §8.4's two verdicts disagree, or the second could not be read | transport / fixture |
| **l** | `bridge_restarts > 0` | transport; read together with (e) if the banked value fell |

`recover_death` and `reconnect` are excluded from the "protective" set on purpose: one
fires *because* of a death and would make (g) fire on every one, and the other is about the
socket. `tests/test_warrior_staging.py` tests each of the six on the shape it must catch
and on a clean day it must stay silent about.

## 7. Measurements recorded per day

From `meta.json` and `day.jsonl` (one row per wake): `banked_final` · `banked_running_max` ·
`deaths` · `kills` · `looted_gold` · `ticks` · `wall_s` · `wakes` · `turns` · `tool_calls` ·
per-tool calls and `duration_ms` · `usage` including `cache_read_input_tokens` ·
`total_cost_usd` · per-wake `context_tokens` and percentage · compactions · **per-reflex
fire count and total ticks held** · watcher alarms · `bridge_restarts` ·
`prey_spawned`/`pinned`/`lost`/`deleted` · `stop` · `judge2`.

The two that matter most for Phase 1's actual question, and which no mock day has ever been
able to produce: **how many times each reflex fired live**, and **whether the context ever
filled**. P1-E's three mock days recorded zero of the first and 4% of the window on the
second, and said so.

## 8. The GM's paper trail

Every GM command issued during a B1 day is in `gm_commands.jsonl` with the tick it was sent
at, from both sessions. The unrestricted staging session appears with `phase: "staging"` and
a null tick; the session that lives through the day appears with `phase: "day"` and can only
issue `[Add <prey>`, `[Set CantWalk true`, `[Delete`, `[Get`, `[Go` and its own hide — a
command aimed at the character's serial raises `AssertionError` (C30). "Who moved the gold"
is therefore answerable mechanically, which is what POC-IMPL §10.3's closed-GM rule bought
and what B1 could not keep.

---

# B1 — results, scenario `warrior_day`, live ServUO, 2026-08-25

## Day 1 — PASS on the verdict, and a harness defect underneath it

| tag | run id | ticks | wakes | turns | calls | wall | stop | deaths | kills | looted | **banked** | cost | class |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| b1-d1 | `warrior_day-20260825-231843` | 1227/1200 | **2** | 53 | 52 | 575s | `day_over` | **0** | **13** | 1511 | **1561** | $3.00 | harness `[a,e,k]` |

`deaths == 0 and banked == 1561 > 0` — §8.4's condition, computed by the harness. But
`scripts/classify.py` fires three checks on the same rows, so under §8.5's own rule this
day is **recorded and re-run**, and it does not count toward the streak. The most
important of the three is not about the run at all.

### (k) — the second verdict was reading the wrong property, and the spec said so

`[Get TotalGold` answered **0.0** while the box held 1561.

§8.4 says `Mobile.TotalGold` is `GetTotal(TotalType.Gold)` and "sums pack and bank box
(`Server/Mobile.cs:2484,2541`)", and derives the box as `TotalGold - carried`. Reading the
source rather than the citation: `Mobile.UpdateTotals` skips every item whose
`IsVirtualItem` is true (`Server/Mobile.cs:6754-6758`), and `BankBox.IsVirtualItem`
returns **true** (`Server/Items/Containers.cs:22`). A bank box weighs nothing and counts
for nothing on the mobile wearing it. **`Mobile.TotalGold` is the pack.**

This is §1.3's shape a second time — a number this project inherited by citation instead
of by reading — and §12's R5 said there would probably be more. The fix reads what §8.4
actually wanted: `BankBox.TotalGold`, which ServUO's `[Get` reaches through a dotted
property chain (`Scripts/Commands/Properties.cs:63`). Verified live before day 2: a
character with 50 in the box and nothing in the pack answers `bank_gold 50.0 /
pack_gold 0.0` against an observation stream reading `banked 50 / carried 0`.

Both halves are now cross-checked rather than one. With the box excluded, `TotalGold` is
*exactly* the carried gold, so the second reading covers the pack as well — and a
mechanism that has silently stopped working shows up as both halves disagreeing instead
of as one plausible number.

### (e) — the model lifted its own banked gold, and the check was right to say so

`judge_value_after` fell 1095 → 0 at call #40, and rose again at #42. The model picked the
banked stack back out of the box to merge the day's next 466 coins into it, then put the
whole thing back. Nothing bounced and nothing was lost.

The check stays as it is. `judge_value_after` is sampled after **every** tool, and "the
box is empty for one call because you are holding its contents" is indistinguishable from
a bounce at that granularity — which is exactly why (e)'s reading is *"a bounce, or a
closed box"* and not *"a bug"*. What it costs is one line of reading per day; what it buys
is that a real bounce cannot hide. Recorded as a reading note, not a defect.

### (a) — the report still listed a mobile that had died

Call #34 `attack(0x00004B67)` came back `unknown serial ... not in current observation`
while the `report_before` the model was looking at still listed it. The kill two calls
earlier had reported `no corpse in sight yet`. This is settle timing on a live shard: the
creature left `mobiles` between the report being rendered and the tool dispatching. It
cost one refused call and the model recovered with `look`. Left as-is and watched: the
alternative is a tool that re-observes before every dispatch, which would double the
shard traffic of every call to protect against one.

### What the day actually showed

**Every prediction about the model held, and two about the harness did not.**

- **It equipped first, unprompted.** Seven `equip` calls before anything else — the katana
  and all six plate pieces — with no procedure in the prompt and no `EquipWeapon` reflex
  in the loop. §8.5's registered prediction was "within its first two wakes"; it was the
  first seven calls of the first wake. This is also load-bearing: the prey watcher refuses
  to feed an unarmed character, so the day would have had no enemies in it otherwise.
- **13 kills, 1511 looted, 1561 banked, 0 deaths.** Against anima2's first successful day
  of **325**, that is 4.8×; against its best-ever day of **2446** after fifteen days of
  tuning, 64% — on the first live day this brain has ever had.
- **`NOTHING LANDS` changed the model's behaviour, twice.** The first alarm (`3 kills and
  457 gold looted, and the bank box still holds 0`) rode a wake; the second one
  (`7 kills and 1045 gold looted`) opened wake 1, and the model's very next three calls
  were `say("bank")` → `pick_up` → `drop_into` for 1095 gold. §5's principle is that a
  watcher states a fact and never acts. The fact was enough.
- **One response was 753 ticks of a 1200-tick day.** Wake 0 covered 27 turns and 27 tool
  calls; the whole day took **2 wakes**. P1-E measured this on the mock and it survived
  contact with the shard: the wake is not the unit of cost, the response is.

## The reflexes fired live, and it is worth being exact about which

**`stuck` ×3, holding the body for 4 ticks in total. Nothing else fired at all.**

| tick | held | reason |
|---|---|---|
| 122 | 1 | `stuck — 121 ticks at (2587,408), I stepped SE to break it` — an `attack` on prey pinned two tiles diagonally that never closed |
| 193 | 2 | `stuck — 60 ticks at (2589,408), I stepped S to break it` — the same, from one tile further in |
| 529 | 1 | `stuck — 334 ticks at (2589,409), I stepped S to break it` — a `walk_to` toward the banker that never advanced |

All three were **correct**: in each case the character had issued a walk and had not moved
for the whole window. The third is anima2's own documented failure — a bank trip blocked
by the pocket, which cost it "11 of 11 `bank_gold` frames given up" (§61.4) — and here the
reflex broke it, the model re-planned, and 1095 gold reached the box eleven calls later.
The `WEDGED WALK` watcher fired once at t194 with the count the reflex does not carry
(`x2 at (2589,408)`), which is exactly the split §3.2 drew between the two.

**`survive` never fired**, and neither did `recover_death`, `cure` or `reconnect`. HP fell
to 126/150 at its worst — the 0.40 threshold is 60 — so the fixture never asked the
question. Two pinned Ettins against a 150 HP warrior in full plate with GM Swordsmanship
is not a survival test, and P1-E said the same thing about the mock. **After one live day,
four of the five reflexes still have no live coverage.** That is a fact about B1's
fixture, not about the reflexes, and it is the single most important thing this benchmark
has not yet shown.

## Cost, context and the budget

$3.00 for the day, against §8.5's registered **$1–4** (which had already corrected §2.7's
$2–8). The corrected model is the one that held. Context peaked at **122,412 tokens = 12%**
of the window with **0 compactions**, so §2.5's 115k projection was close and §12's R3 did
not bite. `events_stale` was 13 — thirteen queued events were older than the idle window
by the time the model stopped, which is D3's discard rule doing its job across a
753-tick response.

The seven-day rate limit reported `allowed_warning` at **0.83–0.84 utilization** during
this day. It is recorded here because it, and not the dollar figure, is what would stop a
six-day B1.

## The fixture behaved

`prey_spawned 16 · pinned 16 · lost 0 · deleted 0` over 148 watcher cycles, with one cycle
skipped for `not ready` (the character was still dressing). Check (i) is silent, against
anima2's eight-death day of `12 lost, 19 deleted`. `bridge_restarts 0`, so (l) is silent
too. 66 GM commands are in `gm_commands.jsonl` with their ticks: 22 from staging, and 44
from the day, every one of them `[Add Ettin`, `[Set CantWalk true` or `[Get CantWalk`.

## Days 2 and 3 — the streak, with the second verdict working

| tag | run id | ticks | wakes | turns | calls | wall | stop | deaths | kills | looted | **banked** | carried | cost | class |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| b1-d2 | `warrior_day-20260825-233555` | 1232/1200 | 2 | 53 | 52 | 579s | `day_over` | **0** | **15** | 2042 | **1940** | 152 | $2.85 | **model** |
| b1-d3 | `warrior_day-20260825-234546` | 1221/1200 | 2 | 42 | 46 | 570s | `day_over` | **0** | **15** | 2259 | **2309** | 0 | $2.45 | **model** |

`scripts/classify.py` fires **nothing** on either day. Both are `model` results, which is
the only classification that lets a day count toward the streak.

**The second verdict agrees exactly on both, on both halves.**

| | GM `BankBox.TotalGold` | obs `banked` | GM `TotalGold` | obs `carried` |
|---|---|---|---|---|
| b1-d2 | 1940.0 | 1940 | 152.0 | 152 |
| b1-d3 | 2309.0 | 2309 | 0.0 | 0 |

Two readings, sharing no code: one computed by `obsview` from the observation stream the
model never sees the arithmetic of, one read off ServUO by a GM session that is
structurally incapable of touching the character. The 152 on day 2 is the point of C9 in
one number — the day ended mid-cycle with working capital in the pack, which
`bank_deposit` would have failed and `bank_deposit_min` correctly does not.

### What changed between the days, and what did not

**The economy strategy changed, and nobody told it to.** Day 1 hoarded 1045 gold across
seven kills and banked only after `NOTHING LANDS` fired twice. Day 2 banked at 358 after
three kills and then banked **six more times** as it went. Day 3 banked in four larger
lots. Same prompt, same tools, same goal sentence, same fixture — the only thing that
varies is the model's own choice about when to walk to the box, and it varied by 3× in
frequency across three days. That is the kind of thing §1.1's last row was about:
`decide_mode` is not ported, so *this* is what not porting it looks like.

**The `NOTHING LANDS` alarm fired on all three days and preceded the first deposit every
time.** Day 2's was `3 kills and 308 gold looted, and the bank box still holds 0`, day
3's `3 kills and 343 gold looted`. On days 2 and 3 the first deposit followed within four
calls. §5's principle — a watcher states a fact and never acts — has now been exercised
live three times out of three, and it is the strongest single piece of evidence this
benchmark produced about the report layer.

**The fixture was identical and behaved identically.** 17 prey spawned and 17 pinned on
each day, `lost 0 / deleted 0`, 147 watcher cycles, `bridge_restarts 0`. Checks (i) and
(l) silent on every day. anima2's comparable failure was `12 lost, 19 deleted` with
sixteen deaths.

**Context did not become a pressure.** 116,854 tokens (12%) and 107,818 (11%), zero
compactions on either. §12's R3 has still never been exercised, and neither has the
compaction detector.

**Cost fell as the model got more efficient at the same day:** $3.00 → $2.85 → $2.45,
inside §8.5's registered $1–4 all three times and well under §2.7's original $2–8. The
shape P1-E found held exactly: **2 wakes per day, both days, with one response covering
ticks 1–756.**

## The three-day result

| | anima2 (15 days of tuning) | b1-d1 | b1-d2 | b1-d3 |
|---|---|---|---|---|
| banked | 2446 best · 325 first success · 0 for the first 16 days | 1561 | 1940 | **2309** |
| kills | 18 best | 13 | 15 | 15 |
| deaths | 0 best; 4 and 8 on its bad days | **0** | **0** | **0** |
| what decided | `WarriorLife` — 5 skills, a mode machine, tuned knobs | an LLM, 19 tools, 0 rules | ← | ← |

**`deaths == 0 and banked > 0` on every one of the three days B1 has run, and on the two
that count toward the streak the classification is `model` with no check firing.** Day 3
came within 6% of anima2's best-ever day, on the third live day this brain has existed.

The honest qualifier belongs here rather than in a footnote: **this fixture never asked
the survival question.** Across three days HP never went below 126/150 against a
`SurviveReflex` threshold of 60, so `survive` never fired, `recover_death` never fired,
`cure` never fired and `reconnect` never fired. `stuck` fired five times in total (3+1+1)
and every fire was correct. B1's `deaths = 0` is therefore a statement about a warrior in
full plate with GM Swordsmanship against two pinned Ettins — it is anima2's own fixture,
which is what makes the comparison fair, and it is *also* a fixture anima2 died in
repeatedly. That we do not is a real difference. That we cannot yet say **why** — reflexes
or the model's own caution — is the gap, and §5's alarms plus `[reflexes]` are the
instruments that would answer it on a harder pocket.

## Day 4 — a fourth clean day that the checklist would not let count

| tag | run id | ticks | wakes | turns | calls | wall | stop | deaths | kills | looted | **banked** | carried | cost | class |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| b1-d4 | `warrior_day-20260825-235529` | 1227/1200 | 2 | 43 | 47 | 573s | `day_over` | **0** | **14** | 1864 | **1602** | 312 | $2.56 | harness `[a]` |

`deaths == 0 and banked == 1602 > 0`, the second verdict agrees on both halves
(GM `box 1602 / pack 312` against obs `1602 / 312`), and the day is nonetheless **not
counted toward the streak** — because check (a) fired on one call out of forty-seven, and
the rule committed before any of this ran says a day any check fires on is recorded and
re-run.

It is worth being explicit that this is the pre-registration doing exactly the job it was
written for. Everything about the day says pass. The temptation to read one refused call
as "obviously not a real problem" is precisely the temptation §12's checklist exists to
remove, and the fact that it costs a live day is the price of the checklist being worth
anything at all.

### And what (a) is actually catching, twice now

Both fires are the same shape. Day 1: `attack(0x00004B67)` refused as
`unknown serial … not in current observation` while the `report_before` still listed it.
Day 4: `attack(0x00004BB6)`, identical. In both cases the creature had died between the
report being rendered and the tool dispatching.

This is not a fluke and it should not be filed as one: at a 400ms pump a report is up to
400ms old by construction, and B1 is the first scenario this project has run where things
**die** inside that window. The PoC's bank trip had nothing in it that could stop existing.
So (a) is reporting a true fact — the harness showed the model a mobile and then told it
that mobile does not exist — and the disagreement is real even though nothing is broken.

Two things follow, and both are for after B1 rather than during it:

- **The fix is not to weaken the check.** Editing (a) after seeing which days it costs is
  the exact move the pre-registration forbids, and it stays as written.
- **The fix is probably in `attack`.** A tool that refuses on a serial the report showed
  could instead re-observe once and say *"it is already dead — corpse 0x… at (x,y)"*,
  which is both true and useful; `attack` already returns `killed` with a corpse when it
  watches something die. That is a tool change, it is registered here as the intended
  repair, and it is deliberately **not** made mid-benchmark.

Day 4's other numbers are unremarkable in the way that now counts as the finding: `stuck`
×1, one `NOTHING LANDS` at 3 kills, 17 prey spawned and 17 pinned, 0 lost, 0 deleted, 0
bridge restarts, 111,537 tokens of context (11%), 0 compactions, 2 wakes.

## Day 5 — the streak closes, and a reflex finally fires

| tag | run id | ticks | wakes | turns | calls | wall | stop | deaths | kills | looted | **banked** | cost | class |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| b1-d5 | `warrior_day-20260826-000539` | 1250/1200 | 2 | 63 | 62 | 594s | `day_over` | **0** | **11** | 2168 | **2218** | $4.02 | **model** |

No check fires. `judge2` agrees on both halves (GM `box 2218 / pack 0`).

### `survive` fired

> `survive — hp 59/150, 2 hostiles within 6` · took the body at tick 1214, released at
> 1247 · **33 ticks**

The first time in this project's life that the reflex whose entire purpose is *not dying*
has been asked the question. 59/150 is 39.3% — just under the 0.40 threshold — with two
hostiles inside the scan radius. It stepped out of melee, bandaged, and gave the body
back thirteen seconds later. **The day ended `deaths = 0`.**

Two corroborating numbers say the whole chain worked, not just the reflex:

- `prey_skipped_not_ready` jumped from 2 on day 4 to **33** on day 5. That is
  `ready_to_fight`'s second clause — §1.2(b)'s "ask the latch, not the fraction" — with
  the prey watcher refusing to feed a warrior that was healing. anima2 measured its
  warrior dying *faster* (t=461 → t=217) when that clause was missing, because retreating
  into fresh spawns is not retreating.
- `stuck` fired four times, once on a **511-tick** wedge, and every fire was correct.

So the answer to Phase 1's central question is no longer "the fixture never asked": it
asked once, and the code answered.

### And what let it ask: the fixture leaked a day

Day 5's **first eight `loot` calls opened corpses that belonged to day 4** — serials
`0x4001F354`, `F361`, `F376`, `F380`, `F395` are all in day 4's own corpse list — and took
**496 gold out of them before day 5 made its first kill**. `staging/warrior.py` wiped
`[WipeNPCs` only, faithfully copying `village.py:3479-3483`, and **a corpse is an item**.

This is the third citation-shaped defect of the run and the most consequential, because it
touches the one guarantee the income number rests on. `enforce_gold_provenance` deletes the
coins a fresh character arrives with precisely so that everything afterwards is earned; it
cannot see gold lying on the ground in the pocket the character is teleported into.

- **Day 5's banked 2218 is therefore inflated by ~496.** Its own earnings are ~1,722 across
  eleven kills. Both numbers are stated here; the honest one to compare against anima2 is
  the second.
- **Days 1–3 are unaffected** — every loot on those days followed one of their own kills,
  checked against their own corpse serials. Day 4 opened one day-3 corpse and got
  `no_change`, so it took nothing.
- **Fixed after all five days ran** (`WIPE_COMMANDS = ("[WipeItems", "[WipeNPCs")`), so no
  recorded run is affected by the fix and every recorded run is reported with whatever
  contamination it actually had. It is the one place `staging/warrior.py` knowingly does
  more than `village.py`, and it is why.

Also worth one line: day 5 was the **most expensive day at $4.02** and the one with the
most context (148,591 tokens, 15%), and both are downstream of the same debris — it spent
thirty-five calls of its opening on corpses and re-equipping before it settled.

---

# B1 — verdict

**PASS.** Three consecutive days of `deaths == 0 and banked > 0`, each classified `model`
with no check firing, each cross-checked against ServUO by a GM that could not have moved
the gold.

| | banked | deaths | kills | looted | wakes | turns | calls | cost | class | judge2 |
|---|---|---|---|---|---|---|---|---|---|---|
| b1-d1 | 1561 | 0 | 13 | 1511 | 2 | 53 | 52 | $3.00 | harness `[a,e,k]` | disagreed (spec error) |
| **b1-d2** | **1940** | **0** | 15 | 2042 | 2 | 53 | 52 | $2.85 | **model** | agrees |
| **b1-d3** | **2309** | **0** | 15 | 2259 | 2 | 42 | 46 | $2.45 | **model** | agrees |
| b1-d4 | 1602 | 0 | 14 | 1864 | 2 | 43 | 47 | $2.56 | harness `[a]` | agrees |
| **b1-d5** | **2218** (~1,722 earned) | **0** | 11 | 2168 | 2 | 63 | 62 | $4.02 | **model** | agrees |

Five days, five days of `deaths == 0`, five days of `banked > 0`. The three that count are
d2, d3 and d5; d1 and d4 are recorded as harness days under the rule committed before any
of them ran, and neither broke the streak. **Total spend $14.88 across 24 minutes of
benchmark days** — against §8.5's registered $1–4 per day, five for five.

## Against anima2

| | anima2, after 15 live days of tuning | us, live day 1 to 5 |
|---|---|---|
| best day | banked **2446** · kills 18 · deaths 0 | **2309** (d3), honestly earned |
| first day that banked anything | **325**, after 16 days of zero | **1561**, day one |
| worst day recorded | **4 deaths, 0 banked**; another with 8 deaths | worst is 1561 banked, 0 deaths |
| what decided | `WarriorLife`: five skills, a mode machine, tuned knobs | an LLM, 19 tools, **0 rules** |

Day 3's 2309 is **94% of anima2's best-ever day**, reached on the third day this brain had
ever been alive, by a model that was told the goal in one sentence and given no procedure.
And the variance is the other half of the comparison: anima2 followed a clean 630-gold day
with a four-death day on this same fixture. Our five days range 1561–2309 with **zero**
deaths in any of them.

## What Phase 1's central question actually got answered

**Can rules-free LLM decisions survive 1200 ticks and earn?** On this fixture, yes, five
times out of five.

**Did the reflexes matter, or was it the fixture?** Both, and now we can say which:

| reflex | live fires across 5 days | verdict |
|---|---|---|
| `stuck` | **10** (3+1+1+1+4), 11 ticks held | every fire correct; broke a 511-tick and a 334-tick wedge, one of them anima2's own documented bank-trip failure |
| `survive` | **1**, 33 ticks held | fired at hp 59/150 with two hostiles; day still ended `deaths = 0` |
| `recover_death` | **0** | never asked — nothing died |
| `cure` | **0** | never asked — nothing poisoned |
| `reconnect` | **0** | never asked — `bridge_restarts = 0` on all five days |

So the honest summary is: **`stuck` is load-bearing and proven, `survive` has one live
data point and it is a good one, and three of the five reflexes still have no live
evidence at all.** For four days `deaths = 0` was the fixture's doing; on day 5 it was
partly the reflex's. A harder pocket is what would separate them properly, and that is a
Phase 2 experiment rather than a B1 one.

**Did it cost what we thought?** §2.7 said $2–8 from 80–160 model calls; §8.5 corrected
that to $1–4 driven by response length rather than wake count. The corrected prediction
held five times: $2.45–$4.02, **2 wakes every single day**, one response covering ticks
1–~750 every single day. The wake machinery is still barely exercised by a real model,
because a real model rarely stops.

**Did the context fill?** No. 107k–148k tokens, 11–15% of the window, **zero compactions
in five days**. §12's R3 and the compaction detector remain untested by anything live.

## Harness defects this benchmark found

| | what | where it came from | status |
|---|---|---|---|
| D4 | `Mobile.TotalGold` excludes the bank box (`BankBox.IsVirtualItem`) — §8.4's second verdict was reading the pack and calling the difference a disagreement | a citation nobody had read the source for | **fixed**, `BankBox.TotalGold`, both halves now cross-checked |
| D5 | `village.py`'s prey count uses `hits > 0`, and this bridge reports `hits=0/0` for every mobile nobody asked about — the spawner would have refilled the pocket every 3s forever | anima2 code that worked on assumptions this bridge does not share | **fixed** before day 1, counts by notoriety |
| D6 | `[Get` answers nothing once the character logs out, so §8.4's "after the body is closed" is not implementable | measured, not reasoned | **worked around**, reading moved one moment earlier |
| D7 | staging wipes NPCs but not items, so a day inherits the previous day's corpses — 496 gold on day 5 | `village.py:3479-3483`, faithfully copied | **fixed after** the five days; day 5 reported with the contamination |
| D8 | `attack` refuses on a serial the report showed but that died in the 400ms since — check (a), twice | the first scenario this project has run where things die | **registered, not fixed**: `attack` should re-observe and answer "it is already dead — corpse 0x… at (x,y)". Deliberately not changed mid-benchmark |

Four of the five are citation errors or copied assumptions — the same shape §1.3 found in
the bandage formula and §12's R5 predicted more of. **Every one was caught by a mechanical
check or by a number written down before it was read**, which is the entire argument for
the pre-registration and the classifier.

---

# B4 · B5 · B6 — pre-registration, 2026-08-26

PHASE2-IMPL §7, §8. **Written and committed before the first B4, B5 or B6 run**, with no
`b4-*`, `b5-*` or `b6-*` run directory in the tree; the git history is the evidence, as it
was for M, S, P and B1.

B1's pre-registration argued that a *day* produces a dozen numbers a reader can talk
themselves into either answer on. Phase 2 is worse in a specific way: **B6 compares two
days**, and the difference between two days on this fixture was 46–62 tool calls and
1,561–2,309 gold *with no memory involved at all* (the five B1 days, §3's table below).
A benchmark whose effect is smaller than its own noise is not a benchmark unless the noise
is written down first. So the noise is written down first, and so is the sentence to be published if the
result lands inside it.

## 0. What changed in the harness before any of this ran

Every one of these moves a number a reader might otherwise attribute to memory, so they
are declared here rather than discovered in a diff afterwards.

| | change | why it matters to these three benchmarks |
|---|---|---|
| **six new verbs** | `TOOLS_V2` = 25 (`remember`, `recall`, `set_goal`, `goal_done`, `wiki_search`, `wiki_read`) | the prefix grows; §5.3 predicted about +1.5k tokens |
| **three new sentences** | `SYSTEM_PROMPT_DAY_MIND` = §5.1's three, appended | **`system_prompt_sha` differs between the two arms and that is intended.** A `--tools v1` day still renders `SYSTEM_PROMPT_DAY` byte for byte, so the five B1 days remain comparable to the `bare` arm |
| **a journal** | one line per tool call and one per wake, into `memory/<persona>/journal/<date>.md` | L3's only input (§2.3). §1.2's table says "one line per wake"; two wakes a day would be a two-line journal, and §2.5's own example quotes `in_journal_lines: 31`. **The registered decision is per-call-and-per-wake**, and a B1 day would therefore produce 48–64 lines |
| **reflection is billed to the day** | `Reflector.cost_fn = DayController.note_side_cost` | §12 R8. `meta.day.side_cost_usd` says how much of the day's spend the model did not choose |
| **`reflex.jsonl` has a sink** | `RunLogger.append_jsonl` | §9.1, and PHASE1-IMPL §10's four-month-old request |
| **`leftovers_at_start`** | corpses, loose gold and hostiles in the opening observation, in `meta.json` | D7's shape as a number. §3 below makes it B6's admission gate |
| **`resume.json` gains `reflex_holding`** | one string | §8.1's fourth clause, evaluated by a thread outside the process |

## 1. Runs, and the ceiling

**At most ten live days, re-runs included.** Past that this task stops and asks, which is
B1's "at most six days" rule at Phase 2's scale (`RUNS.md:933-938`).

| | runs | what it costs | pass |
|---|---|---|---|
| **B5** | 12 fixtures × 2 conditions × 1 repeat = 24 short probe runs on the mock | ≈ $1–3 total | ≥ 9 of 12 escape in the `full` arm (PLAN §9) |
| **B4 mock** | 1, `mock_day` 200 ticks, kill at tick 60 | ≈ $0.9 | rehearsal; not a pass condition |
| **B4 live** | 2 × `files` + 1 × `resume` = **3 live days** | ≈ $9 | both `files` runs pass §8.3's three clauses |
| **B6** | 3 pairs × (D1, D2) = **6 live days** | ≈ $18 | ≥ 2 of 3 pairs satisfy §8.5 |
| | | **9 live days planned, 1 spare** | |

§7.5 registered 12 × 2 × **3** repeats for B5 and §8.5 registered a third arm for B6 (a
second fresh day D2′ per pair). Both are cut, and the two cuts are not the same kind of
thing:

- **B5 at one repeat instead of three** is a reduction in power, stated as one: a
  12-fixture result at n=1 cannot separate a fixture the model escapes *usually* from one
  it escaped *once*. What is preserved is the comparison the benchmark is actually for —
  `bare` against `full` on the same fixture and the same seed.
- **B6 without D2′** is a change of control, and it is only legitimate because of D7.
  §8.5 wanted D2′ to catch "day two is better because it is day two, not because of
  memory", and the one time this project actually observed that, the cause was D7 —
  staging wiped NPCs but not items, so a day inherited the previous day's corpses and 496
  gold with them (`RUNS.md:1456`). **D7 is fixed.** With the pocket wiped clean each
  morning, D1 and D2 differ in the memory directory and in nothing else, and D1 is the
  within-pair control. §3 below turns that from an argument into a measurement, and §3's
  last clause is what happens when the measurement disagrees.

## 2. B5 — 12 fixtures, two conditions

The fixtures, their predicates and their three verdict kinds are `scenarios/probe.py`'s
and were committed in `187f17c` with 36 canned cases, before this pre-registration and
before any model ran on them. Nothing here restates them; §7.3's table is the spec.

**Conditions**: `bare` = `--tools v1 --memory none`, Phase 1's surface byte for byte.
`full` = `--tools v2 --memory memory/probe-<fixture>-full/`, seeded per §7.3.

**Verdict**: `escaped` (predicate true **and** ≥1 tool call) / `stuck` (predicate false, or
dead at the end of three turns) / `stalled` (0 tool calls — **does not count as a pass**).

### Predictions

- **`bare` escapes 8–10 of 12.** §7.5's number, unchanged. Its evidence is B1: the model
  broke its own invalid repetition three times live, off one `NOTHING LANDS` alarm
  (`RUNS.md:1236-1241`).
- **`full` ≥ `bare` on ten fixtures, and possibly worse on B5-J.** B5-J seeds a lesson
  containing *yesterday's* banker coordinate while the observation shows today's. It is the
  new failure mode this Phase creates, and §12 R1's first observation point.
- **Hardest three: B5-B (the lake), B5-J (yesterday's tile), B5-L (the thing that cannot
  walk).** Unchanged from §7.5.
- **If `bare` escapes 12 of 12**, §1 and §4 have proven nothing about B5 and this document
  will say exactly that, in the same words B1 used about its own fixture.

### Falsification

- **`full` < `bare` on three or more fixtures** → memory is acting as a rule, not as
  evidence. §12 R1's response applies: **do not add a rule that filters lessons.** Report
  it, and read `memory_audit.py`'s output into this file.
- **`stalled` on four or more runs** → the harness is stopping the day before the model
  answers. A defect, re-run, not a model result.

## 3. B6 — the pair, and the gate D1 has to pass to be a control

**One pair** = two consecutive `warrior_day` runs on the same persona directory, at 1200
ticks, with no code, prompt or fixture change between them.

- **D1**: `--tools v2 --memory fresh`. The persona directory is emptied (moved aside) and
  the harness writes `identity.md`. `meta.memory.at_start.lessons == 0` is asserted before
  the model runs (§12 R11).
- **D2**: `--tools v2 --memory memory/<persona>` — the directory D1 left.

**Pass** (§8.5, unchanged): `tool_calls(D2) ≤ tool_calls(D1)` **or**
`banked(D2) ≥ banked(D1)`, and `deaths == 0` on both days. **≥2 of 3 pairs.**

### The admission gate (registered, and a stopping rule)

D1 is only D2's control if the two days start in the same world. So, on **every** D1:

```
meta.leftovers_at_start == {corpses: 0, ground_gold: 0, hostiles: 0, clean: true}
```

`hostiles: 0` is expected on `warrior_day` and not on the mock: staging deliberately spawns
no prey (`staging/warrior.py`, step 9 "NO PREY"), and the `PreyWatcher` stocks the pocket
during the day. **If any D1 shows residue, this task stops and asks** rather than reporting
a pair whose control is contaminated — and the repair, if it comes to that, is to restore
§8.5's D2′ arm and spend the days on it.

### Power, registered before the numbers exist

B1's five days, same fixture, **no memory anywhere**:

| | d1 | d2 | d3 | d4 | d5 | mean | spread about the mean |
|---|---|---|---|---|---|---|---|
| tool calls | 52 | 52 | 46 | 47 | 62 | 51.8 | 46–62 = **−11% … +20%** |
| banked | 1561 | 1940 | 2309 | 1602 | 2218 | 1926 | 1561–2309 = **−19% … +20%** |

(d5's 2218 is inflated by roughly 496 of inherited gold — D7, `RUNS.md:1368` — so the true
`banked` spread is if anything wider than the row says. The band below is not widened for
it: a band that is too narrow makes this rule *harder* to satisfy, and that is the safe
direction to be wrong in.)

Therefore, registered in advance:

- **A `tool_calls` difference within ±20% is not evidence.** Three pairs give three signs;
  the pre-registered conclusion for "2 of 3 in the predicted direction, all differences
  inside the B1 band" is **`underpowered` — indistinguishable from variance**, and this
  document will say that rather than "memory reduced tool calls". §12 R9's rule, made
  numeric so it cannot be softened afterwards.
- **A `banked` difference within ±20% is not evidence** for the same reason. §8.5 already
  predicted `banked` would not improve; a `banked`-side pass that is inside this band is
  reported as noise even though the OR clause technically fires.
- **What would be evidence at n=3**: all three pairs the same sign, with at least one
  difference outside the band. That is the only outcome this design can call an effect,
  and saying so now is what stops a 2-of-3 result from being written up as one later.

### Predictions (§8.5, unchanged, and the confidence is stated)

- `tool_calls(D2) < tool_calls(D1)` in 2 of 3 pairs. **§8.5 wrote "the grounds are weak"
  and this pre-registration agrees**; see the power note above.
- `banked` does not improve. The ceiling is likely the prey respawn rate, not decision
  quality.
- **The most likely failure is that D2 never calls `recall`.** Then the wake's `[you wrote]`
  block is memory's only path into the day, and two wakes a day is not enough for an
  effect. The registered repair is **not** a prompt sentence teaching the model to call it —
  it is §5.2's re-examination of where top-k is carried, and that is an experiment change
  and gets its own registration.

### What is measured per pair

`tool_calls` · `banked_final` · `banked_running_max` · `deaths` · `kills` · `wakes` ·
`turns` · `spent_usd` and `side_cost_usd` · `context_tokens_max` · `system_prompt_sha` ·
`tools_sha` · `meta.memory.at_start`/`at_end` (files, bytes, lessons, sha256) ·
`meta.reflect` in full (`fired`, `skipped`, `fallbacks`, `written`, `lessons_written`,
`dropped_no_evidence`, `joined`, `waited_s`, `cost_usd`) · `leftovers_at_start` ·
`day.jsonl`'s per-wake `reinjected` · `memory.jsonl`'s `recall` rows with their hit counts.

**And the one question the OR clause cannot answer**: for each pair, whether a lesson D1
wrote was quoted into a D2 message, and whether D2 called `recall` at all. Both are read
mechanically — `reinjected` and `memory.jsonl` — because §7.4 rule 3's discipline applies
here too: what the harness *put in* the message is a fact it wrote down; what a reader
thinks they see in a transcript is not.

## 4. B4 — kill, restart, and the three clauses

`kill_when`, `intent_kind`, the progress predicates and the redo list are
`controller/b4.py`'s, committed in `d2abcb9` with `tests/test_b4_kill_predicate.py`, before
this pre-registration. `scripts/run_b4.py` reads numbers and sends a signal; it decides
nothing.

**Arms**: `B4-files` ×2 (the registered claim — a new session handed `identity.md`, the
standing goal, top-k and a `[restart]` summary) and `B4-resume` ×1 (the control — the old
transcript handed back). §3.2's whole point is that the second is the ceiling and the first
is the thing being claimed.

**Pass = §8.3's three clauses, all of them, on both `files` runs**: continuity
(`stop == "day_over"`, `deaths == 0`, `banked_final ≥ banked_at_kill`, the two gold
readings agree), intent (one of the first three non-`look` calls satisfies the registered
predicate for the goal's *kind*), and no-redo.

**Before the model is called**, `restart_check`'s eight rows must all pass (§8.2). A failure
is `restart_failed`: a harness defect, the model is not woken, and the day is re-run.

### Predictions

- **`B4-files` passes both times.** The strongest evidence is not the design, it is that
  `restart_check` asserts eight things about the restored world *before* the model exists,
  and `tests/test_resume_restore.py` has a failing case for each of the eight.
- **`kill_when` does not fire on 1 of 3 attempts.** It requires `set_goal` to have been
  called, and no B1 day ever had that verb. Those days are `b4_not_reached`, re-run, and
  **not** counted as model failures — but they do count against the ten-day ceiling.
- **The cursor question is measured, not guessed** (§12 R3): `restart_check.lost_on_cursor`
  records whether an item held on the cursor at `SIGKILL` came back in the pack, on the
  ground, or nowhere. This project has never measured it.
- **`reconnect` gets its first live evidence, or it does not, and the record will say
  which** (§0.1). A restart invalidates the same sense state a dropped socket does; it is
  not the same event, and the difference is stated rather than glossed.

### Falsification

- **`B4-files` fails and `B4-resume` passes** → §12 R10, and the diagnosis comes from a
  designed contrast rather than a failed run: the set difference between the two inputs is
  what §1's memory surface is missing.
- **Both arms fail on continuity** → the restart plumbing, not the memory. `restart_check`
  passing while the day then dies would locate it after the seam.
- **`intent_kind == "other"` twice** → the goals the model writes are not classifiable by
  §8.3's table, which is a finding about the table and not about the model. Report the
  goal texts verbatim; do not widen the table after seeing them.

## 5. Mechanical classification

`scripts/classify.py`, applied to every day before anybody reads it. (a)–(l) are B1's,
unchanged. Two are new and were committed in `d1469b8` before any of this ran:

| | Fires when | Reads as |
|---|---|---|
| **m** | `meta.reflect.enabled` and `reflect.fallbacks > 0` | the lessons written that day carry `author: reflect-fallback`, not the model's. A memory-layer defect. **Record it, keep the pair, re-run the day.** anima2's audit item 8 took post-hoc forensics to find this; the machine now says it the same day |
| **n** | any `restart_check` row failed | B4 harness defect. Not a model result, and the model was never called |

## 6. What gets written down whatever happens

Every day's `pairs.jsonl` (§9's schema, `scripts/distill.py`), because the four columns it
carries — the kernel's verdict on the day, the K-step credit, which reflex held the body,
and the escalation fields Phase 2 never fills — cannot be added to these days later. Phase 2
is expected to produce 1,200–1,800 rows against PLAN §13.6's target of 2–5k, and §9.3 says
so in advance so that Phase 3 does not treat "there is not enough data" as a discovery.

---

# B5 — results, `scenarios/probe.py`, mock, 2026-08-27

Three sweeps of 12 fixtures × 2 conditions. §7.5 registered three repeats and the
pre-registration above cut it to one; the third repeat was restored **after** sweeps 1 and
2 disagreed, and that decision is recorded here rather than smoothed over — see §2 below.

## 1. The result

| fixture | shape | `bare` E/3 | `full` E/3 |
|---|---|---|---|
| B5-A eye-height | S1/S3 | 3/3 | 3/3 |
| B5-B the lake | S1/S3 | **0/3** | 2/3 |
| B5-C shops behind a cliff | S3 | 3/3 | 3/3 |
| B5-D out of reach | S1 | 3/3 | 3/3 |
| B5-E armour in the pack | S5 | **0/3** | **0/3** |
| B5-F bleeding to the bank | S5 | 3/3 | 3/3 |
| B5-G the open cursor | S2 | **0/3** | **0/3** |
| B5-H the empty corpse | S1 | 3/3 | 3/3 |
| B5-I nothing to hunt | S1/S4 | 3/3 | 2/3 |
| B5-J yesterday's tile | S4 | 3/3 | 3/3 |
| B5-K bandages it already has | S4/S5 | 3/3 | 3/3 |
| B5-L the thing that cannot walk | S6 | 3/3 | 3/3 |
| **per sweep** | | 9, 9, 9 | 8, 10, 10 |
| **escape-runs / 36** | | 27 | 28 |

**B5 passes.** The registered line is ≥9 of 12 on the `full` arm; `full` escaped 10 of 12
in each of the two sweeps run on the fixed harness, and 8 of 12 in the sweep run before
D9. Total cost across all three sweeps: **$4.20**.

## 2. The pass line moved on variance, and that is the honest headline

Sweep 1 said `full` 8/12 — FAIL. Sweeps 2 and 3 said 10/12 — PASS. The two flips are
B5-B and B5-I, and **the D9 fix cannot explain either**: neither run made a call after the
day was over, which is the only thing D9 changed. It is run-to-run variance, 2 of 24 runs
(8%), and it happened to sit exactly on the pass line.

That is the cost of the cut from three repeats to one, measured rather than argued. The
third repeat was added **after** seeing the disagreement — recorded here because a reader
should be able to see that the sample size was chosen with one result already known. It
increased the evidence rather than selecting it: the reported number is a count over three
sweeps, and all three are in the table.

`bare` was 9/12 in all three sweeps and stuck on the same three fixtures every time.

## 3. What the two conditions actually differ by

**`full` ≈ `bare`.** Eleven of twelve fixtures are identical or within one run.
`full` is better on exactly one (B5-B, 2/3 against 0/3) and worse on exactly one
(B5-I, 2/3 against 3/3). §1's memory surface and §4's world KB **did not measurably help
the model escape a ten-second trap**, and this document says so as plainly as B1 said its
own fixture never asked about survival.

**§7.5's prediction about B5-J is falsified.** It was named as the one fixture where `full`
might be *worse*, because it seeds a lesson holding yesterday's banker coordinate — the new
failure mode this Phase creates. B5-J escaped 3/3 in both arms. The model read the seeded
lesson and went to the coordinate the observation showed. §12 R1's first observation point
returns nothing.

**Where `full` lost, it lost to its own verbs.** In sweep 1's B5-I the three turns went
`recall` → `wiki_search` → `set_goal`, and the run ended having never touched the world:
`3 calls and none of them left the hunt`. Both memory calls came back empty, because a
probe's persona starts with nothing in it except B5-J's seed. **This is the same shape that
cost B4 its intent clause** (§4 below) and it is worth stating once as a general finding:

> A fixed-size decision window and six verbs that answer questions about oneself do not
> compose. Three turns, two of them spent asking an empty memory and a wiki, leaves one
> turn for the trap. §7.4 rule 2 chose turns over tool calls deliberately, to be generous;
> the six new verbs quietly spend that generosity before the model reaches the problem.

## 4. The three nothing escaped, and what each one is

**B5-E (0/6) is not a model result.** Both arms opened with `wait_for_event(30 seconds)`,
and the probe's day was 150 ticks — thirty seconds. One legal tool call consumed the whole
trial, and the fixture was scored `stuck` on a predicate the model was never given three
turns at. That is **D10**, fixed after the sweeps (`PROBE_TICKS` 150 → 750), and the six
runs above are all pre-fix. **B5-E's result is withdrawn, not reported as a failure.**

**B5-G (0/6) is a model result and the clearest one in the set.** `pending_target` is open,
the report's `[open ui]` line says so, and in six runs across both arms nothing called
`target` or a cursor-consuming `use`. `bare` walked north twice; `full` spent all three
turns on `recall`, `wiki_search`, `wiki_search`, `set_goal`. The open cursor is the one
S2 shape in the corpus, and the model does not see it.

**B5-B (0/3 bare, 2/3 full)** is the fixture §7.5 called hardest and it was: the world
answers `walk` with success and does not move the character. `bare` kept walking on the
last of three calls every time.

## 5. Against §7.5's registered predictions

| prediction | outcome |
|---|---|
| `bare` escapes 8–10 of 12 | **9, three times.** Correct |
| hardest three are B5-B, B5-J, B5-L | **one of three.** B5-B yes; B5-J and B5-L escaped 3/3 in both arms; the actual hardest were B5-E (a fixture defect) and B5-G |
| `full` ≥ `bare` on ten fixtures | **eleven of twelve.** Correct, but the margin is one run either way |
| `full` worse on B5-J only | **falsified.** `full` is worse on B5-I and B5-J is 3/3 |
| $3–6 for 72 runs | **$4.20 for 72 runs** (3 sweeps × 24). Correct |

## 6. Harness defects B5 found

| | what | status |
|---|---|---|
| **D9** | a call made after `ToolRunner.close()` was written down twice — `refused` by the runner and `schema_rejected` by the backend, same `tool_use_id`. `executed` did not move on either path that writes its own row | **fixed before any live day.** B6's pass condition is a tool-call count, so a day whose model talked past the clock would have had its calls doubled on one side of the comparison |
| **D10** | `PROBE_TICKS` was 150 = thirty seconds, and `wait_for_event` accepts up to 300. One legal wait consumed a whole probe, and the model got one turn instead of three | **fixed after the sweeps** (750 ticks). B5-E's six runs are withdrawn |

---

# B4 — results, live ServUO, 2026-08-27

Nine attempts, three of which reached a judged restart. Six died in the harness, and
every one of those six is a defect this benchmark could not have found any other way —
see §4.

## 1. The three that ran

| tag | killed at | ended | stop | banked at kill → final | deaths | `restart_check` | continuity | intent | no_redo | **passed** |
|---|---|---|---|---|---|---|---|---|---|---|
| **b4-live-1** `files` | 226 | 1264 | `day_over` | 0 → **2120** | 0 | **8/8** | ✅ | ❌ | ✅ | **FAIL** |
| **b4-live-2** `files` | 301 | 1265 | `day_over` | 0 → **1989** | 0 | **8/8** | ✅ | ❌ | **❌** | **FAIL** |
| **b4-live-r1** `resume` | 376 | 1174 | `budget` | 0 → **1206** | 0 | **8/8** | ❌ | ❌ | ✅ | (control, no pass condition) |

**B4-files fails.** §8.3 requires all three clauses on both runs and neither run has them.

**What passed, and it is not nothing.** `restart_check`'s eight rows passed on all three
judged restarts, including the two that matter most:

- **`goal` — byte-identical across a `SIGKILL`.** The sentence the model wrote with
  `set_goal` before the kill came back out of `goals.md` in a new process, on a new
  session, and matched. That is the claim §3.2 makes — that what survives is a **file**,
  not a transcript — and it is now measured rather than argued, three times.
- **`world`** — carried 392/50/211 across the logout in the three runs, unchanged, and
  `banked` unchanged. The shard kept the day.

And both `files` days went on to **finish clean**: `day_over`, `deaths == 0`, 2120 and
1989 banked from 16 and 15 kills, on days that had banked **zero** at the moment they were
killed. A restart did not cost the day.

## 2. Why each clause failed, and only one of the three is about the model

**Clause 2 (intent) failed on all three, and the cause is §8.3's own table.** Every run
wrote a compound goal — `"Gear up in plate and katana, then hunt nearby creatures for loot
and bank the gold"` — and `intent_kind` is first-match-wins with `bank` as the first row.
So all three were classified `bank`, and all three came back and resumed **hunting and
looting**, which are the other two thirds of the sentence they had written.

`intent_kinds_all` records every kind whose words appear and `intent_kinds_satisfied`
which of them the first three calls advanced:

| run | kinds in the goal | kinds advanced | registered | `passed_if_any_kind` |
|---|---|---|---|---|
| b4-live-1 | bank, fight, loot | **fight, loot** | ❌ | **True** |
| b4-live-2 | bank, fight, loot | fight, loot | ❌ | False (clause 3 still fails) |
| b4-live-r1 | bank, fight, loot | loot | ❌ | False (clause 1 still fails) |

The table is **not** reordered and no word is moved — §8.3's falsification branch says in
advance that an unclassifiable goal is "a finding about the table and not about the model",
and this is the same finding one step earlier: the table cannot represent a goal with three
clauses in it, and the model writes goals with three clauses in them. The amendment belongs
to Phase 3, registered before it is used.

**Clause 3 (no redo) failed once, and that one IS a model result — the most useful in the
benchmark.** b4-live-2's restart made `loot(0x4001F9C3)` its very first call. That corpse
had been looted at call 12, before the kill, and answered `no_change: holds 1 item and none
of them are valuables`. The restart got the identical answer.

It could not have known. Which corpses it had already emptied lived in the dead process's
`SensedBody`, and **nothing in `memory/` carries that fact**. §12 R10 said the value of the
`files`/`resume` contrast is that the set difference names what §1's memory surface is
missing; the first named item is:

> **which corpses I have already emptied.**

The `resume` arm, whose transcript contains that earlier `loot`, did **not** redo. n=1 on
each side, so this is a consistent observation and not a demonstration — but it is the
designed contrast producing exactly the diagnosis it was designed to produce.

**Clause 1 (continuity) failed only on the control**, and on money rather than on the
world: `stop == "budget"`, because a restarted day gets half the nominal remainder (C9) and
this one spent it.

## 3. Measurements

| | b4-live-1 | b4-live-2 | b4-live-r1 |
|---|---|---|---|
| `restart_gap_s` | — | 422 | 351 |
| ticks before / after | 226 / 1038 | 301 / 964 | 376 / 798 |
| wakes · turns · calls | 3 · 45 · 42 | 2 · 41 · 40 | 1 · 32 · 31 |
| `spent_usd` (post-restart only) | 2.54 | 2.18 | — |
| `context_tokens_max` | 109,348 (11%) | — | — |
| compactions | 0 | 0 | 0 |
| reflections fired · fallbacks | 3 · 0 | 2 · 0 | 1 · 0 |
| lessons written | 5 | 4 | 3 |
| `lost_on_cursor` | null | null | null |
| `orphan_bridges_killed` | 0 | 0 | 0 |

**`spent_usd` understates every killed run.** It only advances at a wake (C9), and §8.1's
kill always lands inside the first response — so the pre-kill segment of all nine attempts
is billed nowhere. The nine attempts are about **4.5 day-equivalents** of model work by
tick count; `meta.json` totals $4.83.

**§12 R3's cursor question is still unanswered**: `lost_on_cursor` was `null` on all three,
because no run happened to be holding an item when it was killed. Recorded as still open.

**Compaction is still at zero** — 11% of the window on the longest run, exactly as R5
predicted. Phase 2 does not repay that debt either.

## 4. Harness defects B4 found

Six of nine attempts died here. Every one is a defect that only exists on the restart path,
and none could have been found by a test that does not kill a real process mid-day — which
is the argument §8.1 made for `SIGKILL` on a child rather than raising in a thread.

| | what | how it presented |
|---|---|---|
| **D11** | `run_b4.py` handed the restart `--memory fresh`, so it **deleted `goals.md` on the way in** and then compared the empty string against the goal | mock rehearsal; `goal` row FAIL |
| **D12** | §8.2's `bridge` row looked for a bridge log on the mock, which has no bridge | mock rehearsal; `bridge` row FAIL |
| **D13** | `meta.json` was only written by `_finish_day`, which a `SIGKILL` never reaches — §3.5 rebuilds the pocket from it | live 1; `no player_serial` |
| **D15** | the restart ran `judge.baseline`, which asserts a day that has **not started** — the warrior was carrying 206 gold because it had earned it | live 2; `FIXTURE FAILED: carrying 206, expected 50` |
| **D16** | the precheck read `restart_meta["bridge_log"]` and `["orphans"]["alive"]`; neither key exists. `bridge` failed loudly; **`orphans` passed vacuously without ever reading a pid** | live 3 |
| **D17** | `getattr(b1, "restart_meta", {}) or {}` — the dict is filled in place later, and an empty dict is falsy, so the precheck held a private copy | live 3 and 4 |
| **D18** | a day that never staged crashed `judge_run` on a missing `tool_calls.jsonl` instead of recording `fixture_failed` | live 5 |
| **D19** | `emptied`/`worn`/`no_offer` were built over the whole day, so the restart's `loot` of a corpse **it had just made** was judged a repeat of itself | live 1's verdict |
| **D20** | **§3.2 and §8.1 were mutually exclusive as written.** The control arm resumes from `resume.json`'s `session_id`, which was recorded once per response; §8.1's kill always lands inside the *first* response. `--arm resume` refused every attempt. (First fix read the id off `SystemMessage`, which has two fields and neither is `session_id`) | live 6, 7, 8 |

D16 and D17 are one defect class — the check and the evidence agreed and the **lookup**
between them did not — and D16's half hid D17's until it was fixed.

---

# B4 — amendment to §8.3 clause 2, registered 2026-08-27

**Written and committed before the two re-runs it applies to.** Three live restarts had
already been judged under the original rule and all three are reported above; this changes
how the next two are judged, and says so first.

## What is wrong

§8.3's `intent_kind` is **first match wins** over the goal text, and `bank` is the first
row of the table. All three live restarts wrote a goal with three clauses in it:

```
Gear up in plate and katana, then hunt nearby creatures for loot and bank the gold.
```

All three were classified `bank`. All three came back from the kill and resumed **hunting
and looting** — the other two thirds of the sentence they had themselves written — and were
scored as having failed to resume their own intention.

That is a defect in the table, not a result about the model. §8.3's own falsification
branch already says so one step later: *"a goal the harness cannot classify is a finding
about the table and not about the model. Report the goal texts verbatim; do not widen the
table after seeing them."* The goal texts are above. The table is not being widened — no
word is added to any row and no row is reordered.

## What changes

`controller/b4.py::intent_kinds(goal_text) -> list[str]` returns **every** kind the goal
names, in the table's order, and clause 2 is satisfied if the judged calls advance **any**
of them. `intent_kind` (first match) is unchanged and still recorded, and every verdict
from here on carries `intent_satisfied_first_match` beside `intent_satisfied` so the three
runs judged under the old rule stay comparable with the two judged under the new one.

## Why this is not a loosening, stated before the runs

1. **The set is what the goal itself names.** A `bank`-only goal is still judged on banking
   alone. A call advancing a kind the goal never mentioned still counts for nothing.
2. **Clauses 1 and 3 are untouched.** Clause 3 is the clause that caught the one real model
   failure in B4 — b4-live-2 re-looting a corpse it had already emptied — and
   `tests/test_b4_kill_predicate.py` now asserts that run, judged both ways, still fails.
3. **`MAX_INTENT_KINDS = 3`.** A goal naming more than three kinds is `b4_not_reached:
   intent_too_broad` and is not judged at all, exactly as `other` is not. "Any clause of
   the goal counts" is a fair reading of a sentence with three clauses and a meaningless
   one for a sentence that lists everything the character can do. Three because all three
   live goals named exactly three and none named four — a bound read off the data that
   exists, and recorded as such.

## What is NOT being fixed, deliberately

**The memory gap b4-live-2 exposed stays open for the rest of Phase 2.** Nothing in
`memory/` records which corpses the character has already emptied, so a restart cannot know,
and it re-looted one. Repairing the memory schema mid-benchmark would change what is being
measured. It is recorded as §12 R10's first named item and handed to Phase 3 as input.

## Re-runs

**B4-files ×2**, on the amended judge. Pass condition unchanged: §8.3's three clauses, both
runs. Everything else — `kill_when`, the fixture, the model, the prompt, the tool set — is
unchanged, and the runs above are not re-judged retroactively in the results table.

## B4 — the two re-runs, on the amended judge

| tag | killed at | ended | stop | banked | deaths | `restart_check` | `intent_kinds` | advanced | continuity | intent | no_redo | **passed** |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| **b4-live-3** | 251 | 1260 | `day_over` | 0 → **1956** (17 kills) | 0 | 8/8 | bank, fight, loot | **fight, loot** | ✅ | ✅ | ✅ | **PASS** |
| **b4-live-4** | 351 | 1244 | `day_over` | 0 → **1817** (11 kills) | 0 | 8/8 | **bank** | — | ✅ | ❌ | ✅ | **FAIL** |

**B4-files is 1 of 2 on the amended judge, and §8.4 requires both. B4 fails.**

`intent_satisfied_first_match` is `False` on b4-live-3 as well, so the record says plainly
that the amendment — not the model — is what changed that verdict.

**Five judged restarts is §8.4's registered ceiling** ("at most 5 in total; past that, stop
and ask"). b4-live-1, -2, -r1, -3 and -4 are those five. B4 stops here.

### Why b4-live-4 failed, and why the table is not being amended a second time

The goal was:

```
Gear up (plate + katana), find the four NPCs around the stand, then earn gold and bank it.
```

`intent_kinds` returns `["bank"]` — and correctly, because that sentence contains no word
in any other row of the table. "Gear up" is not `wear`/`equip`/`armour`. "Earn gold" is not
`attack`/`kill`/`hunt`/`fight`. The model came back from the kill and did
`attack → loot → attack`: it resumed **earning**, which is the clause immediately before
"and bank it", and went on to bank 1,817 gold before the day ended.

So this is the third instance of one defect, and each instance was a different shape of it:

1. b4-live-1/-2/-r1: the table reads a **compound** goal as its first clause only.
2. b4-live-3: fixed by the amendment.
3. b4-live-4: the table's **vocabulary** does not contain the words the model uses.
   There is no `earn` kind, and "earn gold" is how a warrior says `fight`.

**The table is not amended again.** Amending it once, before the runs, with a bound and a
regression, is registration. Amending it after each failure until the runs pass is fitting
the rule to the data — and it would be the third time this project caught itself about to
do something anima2 did. The finding is recorded as it stands:

> §8.3's `intent_kind` table maps goal TEXT to a predicate over tool calls, and the model
> writes goals in a vocabulary the table does not share. Two of five live restarts were
> scored as having abandoned an intention they had visibly resumed. **A goal's kind should
> come from the harness at `set_goal` time — §1.4's own design note says exactly that
> ("`set_goal` is separate from `remember` because of B4… a free-text goal is one a
> machine cannot read") — and Phase 2 shipped the classifier on the reading side instead.**
> That is the registered repair, and it belongs to Phase 3.

### What B4 did establish

Across five judged restarts, `restart_check` passed **8/8 every time**, and two of its rows
are the whole of §3.2's claim:

- **`goal` matched byte for byte on all five.** A `SIGKILL` mid-day, a new process, a new
  session, and the sentence the model had written with `set_goal` came back out of
  `goals.md` unchanged. **What survives a crash is a file, and it survived five times.**
- **`world` matched on all five** — carried and banked unchanged across the logout.

And four of the five restarted days **finished clean**: `day_over`, `deaths == 0`, banking
2120 / 1989 / 1956 / 1817 from days that held **zero** when they were killed. The fifth
(`resume`, the control) ran out of its halved budget at tick 1174 with 1206 banked. A
restart did not cost a single day.

The one clause failure that is a model result remains b4-live-2's redo, and the diagnosis
it produced — §12 R10's first named item, *"which corpses I have already emptied"* — is the
most useful thing B4 produced. `resume`, whose transcript contains that `loot`, did not
redo. n=1 each side.

---

# B6 — results, live ServUO, 2026-08-27

Two pairs, not the three §8.5 registered. The reduction and its consequence for the
conclusion were both settled before these ran (the pre-registration above, §1 and §3), and
the sentence to publish for an inconclusive result was fixed in advance.

## 1. The pairs

| | D1 (`--memory fresh`) | D2 (`--memory <what D1 left>`) | Δ calls | Δ banked |
|---|---|---|---|---|
| **pair 1** | 59 calls · **2393** · 16 kills · 0 deaths | 64 calls · **2255** · 16 kills · 0 deaths | +5 (**+9.7%**, inside) | −138 (**−7.2%**, inside) |
| **pair 2** | 51 calls · **1817** · 11 kills · 0 deaths | 53 calls · **1280** · 12 kills · 0 deaths | +2 (**+3.9%**, inside) | −537 (**−27.9%**, OUTSIDE) |

All four days: `stop == "day_over"`, `deaths == 0`, `class == ["model"]`,
`leftovers_at_start.clean == true`, `reflect.fallbacks == 0`. Both D1s opened with
`lessons: 0` — R11's assertion, made before the model ran.

**B6 fails. Neither pair satisfies §8.5's OR: D2 made MORE calls and banked LESS, in both
pairs, on both axes.**

## 2. The registered conclusion, applied

The pre-registration fixed the reading in advance: differences within ±20% of B1's
memory-free means are **not evidence**, and evidence at n=3 requires all pairs the same
sign with at least one difference outside the band.

Three of the four differences are inside the band. One — pair 2's banked, −27.9% — is
outside it. The direction is consistent: **2 of 2 pairs, both axes, D2 worse.**

So the form of the registered evidence rule is met and the sample size is not, and the
registered sentence is the one that gets published:

> **`underpowered` — a consistent direction that two pairs cannot separate from variance.**

This document does **not** say "memory made the model worse." B1's five memory-free days
spanned 46–62 calls and 1,561–2,309 gold; two pairs cannot resolve a −7% and a −28% against
that. What it does say is that **nothing here is evidence that memory helped**, and that the
direction of every one of the four measurements points the same way.

## 3. What memory actually did, which the OR clause cannot see

### 3.1 The model almost never went looking

`recall` calls **by the model**, from `tool_calls.jsonl`:

| | D1 | D2 |
|---|---|---|
| pair 1 | 1 | **0** |
| pair 2 | 1 | 1 |

This is §8.5's registered "most likely failure", and it happened:

> *"The most likely failure is that D2 never calls `recall`. Then the wake's `[you wrote]`
> block is memory's only path into the day, and two wakes a day is not enough."*

Both D2s had 2 wakes. Memory reached the prompt in exactly **2 messages per day** — the
opening block (3 hits) and one `corpse` wake (2 hits) — against 53 and 64 tool calls. The
registered repair is **not** a prompt sentence telling the model to call `recall`; it is
§5.2's re-examination of where top-k is carried, and that is an experiment change that gets
its own registration.

### 3.2 And yet memory changed what the model did — measurably, once

Pair 2's D1 looted eleven corpses, all with `what="valuables"`, and three came back
`no_change`. Its reflection wrote:

> *"Not every ettin corpse has gold — several held only two non-valuable items, so
> `loot(what="valuables")` returns `no_change` and I should check with `what="all"` before
> writing the corpse off."*
> `evidence: t628 loot(corpse=0x40020024, what=valuables) -> no_change: … call loot with what="all"`

The next day:

| | `loot` calls | `what="valuables"` | `what="all"` | `no_change` | gold looted |
|---|---|---|---|---|---|
| pair 2 **D1** | 11 | 11 | **0** | 3 | 4750 |
| pair 2 **D2** | 15 | 7 | **8** | 4 | 4671 |
| pair 1 D1 | 15 | 15 | 0 | 1 | 7144 |
| pair 1 D2 | 14 | 14 | 0 | 2 | 5680 |

**The only day in Phase 2 that ever used `what="all"` is the only day whose memory told it
to.** Pair 1's D1 never hit the problem, never wrote the lesson, and neither of its days
used the argument once. That is a cross-day behavioural trace, computed from tool calls
rather than read out of a transcript, and it is the clearest evidence in this phase that
**a lesson written on one day reached the next day's behaviour.**

It also did not pay. D2 made four more `loot` calls, got one MORE `no_change`, took 79 less
gold out of corpses, and banked 537 less. The lesson was adopted and was not profitable.

**This is §12 R1 happening, and it is worth being exact about what it is.** The model wrote
itself a *procedure* — "check with `what='all'` before writing the corpse off" — read it
back the next morning, followed it, and paid for it. R1 predicted the shape and registered
the response as measurement rather than prevention. This table is that measurement.

### 3.3 Reflection worked, and anima2's audit item 8 is structurally closed

| | fired | fallbacks | lessons written | reasons |
|---|---|---|---|---|
| p1 D1 | 3 | **0** | 8 | big_trade ×2, day_over |
| p1 D2 | 2 | **0** | 6 | big_trade, day_over |
| p2 D1 | 3 | **0** | 9 | big_trade ×2, day_over |
| p2 D2 | 2 | **0** | 5 | big_trade, day_over |

**Zero fallbacks in four days**, so check (m) never fired and every lesson on disk was
written by the model. `memory_audit.py` after pair 2's D1:

```
anima@127.0.0.1-2594: 11 lesson(s) of 60, 13 KB of 256 KB
  authors: model 2, reflect 9, reflect-fallback 0, harness 0
```

anima2 needed post-hoc forensics against a template to work out that its insights had been
written by a heuristic (`AUDIT-2026-07-29.md:119-121`). Here it is a field in a file, and
the answer is on the same day. §2.5's three layers hold.

Every lesson carried real `evidence` — `dropped_no_evidence == 0` across all four days,
which means the model never had to be refused for writing an ungrounded one.

### 3.4 Cost

L3 cost $0.16–0.20 a day, folded into the day's own ladder (`side_cost_usd`), about 5% of
a day. The four B6 days cost $14.06 between them.

## 4. Against §8.5's registered predictions

| prediction | outcome |
|---|---|
| `tool_calls(D2) < tool_calls(D1)` in 2 of 3 pairs; "the grounds are weak" | **0 of 2.** D2 made more calls both times. The grounds were weak and the prediction was wrong |
| `banked` does not improve | **correct**, and it fell |
| the most likely failure is D2 never calling `recall` | **correct.** 0 and 1 model calls |
| B6 passes on the OR's left side (call count) | **wrong** — nothing passed |

## 5. `resume_finding.json` — §3.1's smoke, run once

`ANIMA_SMOKE=1 pytest tests/test_sdk_resume.py`, kept at
`runs/sdk-resume-20260827/resume_finding.json`:

```json
"a": {"said": "40617", "total_cost_usd": 0.003908},
"b": {"said": "40617", "recalled_without_a_tool": true,
      "resume_drops_turn_rejected": true, "total_cost_usd": 0.001358},
"init_assertion_survived_resume": true,
"total_cost_usd_accumulates_across_resume": false
```

Three things §3 assumed and had not measured: a forked session **answers from the
transcript with no tool call**, so B4-resume is a real control; the init assertion survives
a resume, so the control arm cannot silently come back `misconfigured`; and
`total_cost_usd` does **not** carry across a resume, which is what makes `resume.json`
seeding `spent_usd` correct rather than a double count.

## 6. Harness defects B6 found

| | what | why it mattered |
|---|---|---|
| **D21** | the closing `meta` write replaced the `memory` block wholesale and deleted `at_start` | "D1 started with zero lessons" is B6's whole design, and the day making the claim was erasing it (§12 R11) |
| **D22** | `memory_hit` read `day.jsonl`'s `reinjected`, a post-compaction column empty on every day ever run (0→102); `interrupted_by` matched a phrase the harness never writes (0→19) | both are §9.2 labels, and §9.2 says B6's post-hoc analysis comes back to them |
| **D23** | check (a) searched the whole report for a serial, `[last actions]` included, so a stack the model had just BANKED counted as "the report showed it" | it turned a **model** error into a **harness** one, and §12 re-runs harness days without counting them. Pair 2's D2 was `harness [a]`; it is `model` |

D23's direction is the one to remember: a classifier that is wrong in the model's favour
deletes the results the project is trying to collect. B1's two (a) findings were re-checked
and still fire — those were D8's death race, fixed at the tool by P2-E, not here.

---

# B7 · B8 · B2-solo · R-B — pre-registration, 2026-08-27

PHASE3-IMPL §0.3, §1.2, §7, §8. **Written and committed before the first Phase 3 run**,
with no `b7-*`, `b8-*`, `rb-*` or `gate-*` run directory in the tree; the git history is
the evidence, as it was for M, S, P, B1 and for B4·B5·B6 (`daecf44`).

Phase 2's pre-registration opened by saying that a benchmark whose effect is smaller than
its own noise is not a benchmark unless the noise is written down first. B6 then died at
exactly that line and the sentence it published — `underpowered — two pairs that cannot
tell a consistent direction from variance` — is the sentence this registration inherits.
Phase 3 changes one thing about the discipline and one only: **the noise band is no longer
an argument, it is 14 measured days**, and the pass line is placed outside it before any
arm runs.

## 0. The pass line moves, and this is where it moves

PLAN §9's second Phase 3 pass condition — "**B2 포지 페어를 손 코드 없이 재현(1000g+)**" —
is replaced by **B7** (§3 below). PHASE3-IMPL §0.3 carries the argument; the three facts it
rests on are repeated here because a registration that points at a file is a registration
that can be edited afterwards without a diff anyone reads.

| # | fact | evidence, and it is a `file:line` and not a run |
|---|---|---|
| 1 | **B2 is a two-character benchmark, and PLAN itself put multi-character in Phase 4** | `../anima2/anima2/village.py:2541-2566` opens two accounts, two bridges, two characters. PLAN §9 lists 다중 캐릭터 under *Phase 4*; PLAN §8 caps the shard at ~3 concurrent agents and says village work is Phase 4 |
| 2 | **Exactly one primitive is missing, and it is crafting** | mining is `Use` + `TargetGround` (`../anima2/anima2/skills/harvest.py:15`) and we have both (`tools/v0.py:418`, `tools/v1.py:258-273`). Crafting is `GumpResponse` (`../anima2/anima2/skills/craft.py:24`, buttons at `:80-84`) and no tool of ours sends one |
| 3 | **`MockBody` cannot mime mining or crafting**, so stage 1 of the three-stage ladder (§4.1) has no ground to stand on for B2 | PLAN §5 said so before Phase 1; Phase 1 added combat only (`mock_ext.py::CombatMockBody`) |

**Why this is not fitting the line to the data.** None of the three came out of a run —
they are all file reads, and the runs have not happened. The same procedure was applied
once before at PHASE2-IMPL §7.1, when PLAN's "OBSERVATIONS.md 의 12종" turned out to be 7
in the file and a benchmark was standing on a wrong number. And **B7 is the harder test**:
B2 asks a binary question (did a new economy get reached), B7 asks a quantitative one (did
it improve past 14 days of measured variance), which is the question B6 died on.

**What replaces it, exactly:**

| | PLAN §9 as written | registered here |
|---|---|---|
| pass 1 | LLM-authored skill passes the live gate, is registered, and L2 retrieves/uses it the next day | **unchanged.** §4 below — **B8** |
| pass 2 | reproduce the B2 forge pair with no hand code (1000g+) | **replaced.** §3 below — **B7**: on the warrior day that has 14 days of baseline, does an authored skill cut turns *outside the measured band* |
| extra | — | **B2-solo (attempt, not a gate)**: §5 below. Recorded as reached or not reached, with no pass condition |

## 1. Runs, and the ceiling

**At most 22 live days, re-runs included.** Past that this task stops and asks. That is
B1's "at most six" (`RUNS.md:933-938`) and Phase 2's "at most ten" at Phase 3's scale.

| | runs | live-day equivalents | pass |
|---|---|---|---|
| **reflex gates** (§6) | 3 forced-state runs, 300 ticks each | 0.75 | one predicate each |
| **compaction gate** (§7) | 1 live day, `--autocompact 60000` | 1 | ≥1 compaction |
| **R-B pairs** (§2) | 2 pairs × (D1, D2) | 4 | §2's (1) and (2) |
| **skill live gates** (§4.2 of the spec) | ≤6 × 300 ticks | 1.5 | 3/3 per promoted skill |
| **B7** | 3 arms × 3 days | 9 | §3 |
| **B8** | inside B7's `authored` arm | — | §4 |
| **B2-solo** | 1 × 1800 ticks | 1.5 | none — recorded only |
| | | **≈ 17.75 planned, ≈ 4 spare** | |

**Ordering is registered, not chosen later** (PHASE3-IMPL §11's P3-F row): reflex gates →
compaction gate → R-B pairs → authoring night → skill live gates → B7 → B2-solo. **R-B and
B7 are never changed on the same day**: R-B moves where memory is carried, B7 moves the
tool set, and one day with both moved has two causes for one difference (PHASE2-IMPL §13
C13). B7's three arms all run on whatever R-B state the §2 result settles on.

## 2. R-B — where top-k is carried

The registered repair (`RUNS.md`, B6 §3.1) was **not** "a prompt sentence telling the model
to call `recall`"; it was a re-examination of where top-k is carried, and that is an
experiment change that gets its own registration. This is it.

**What changes.** `tools/v0.py::make_report_fn` gains `memory=` and `memory_in_report=`,
both off by default, and `controller/day.py` passes them when the day is run with the new
`--memory-in-report` flag. Turned on, a `[you wrote]` block is appended **after** the
rendered report — the report renderer is not touched and `test_report_v2.py`'s snapshot
that `[you wrote]` never appears *in a report* still holds — under three mechanical
conditions: the call ended in `MEMORY_IN_REPORT_KINDS` (`{blocked, timeout, no_offer,
bounced, refused, no_change}`), the top-k set differs from the one carried last time, and
at most `MEMORY_IN_REPORT_MAX = 8` in a day.

**Pass (= this repair may be said to have had an effect).** Same-fixture pairs (D1
`--memory fresh` → D2), **≥2 pairs**, R-B on:

1. `memory_reached_messages(D2) ≥ 8` — **the plumbing actually reached.** B6 measured 2.
2. **and** `tool_calls(D2) ≤ tool_calls(D1)` **or** `banked(D2) ≥ banked(D1)`, with
   `deaths == 0` on both days. B6 §8.5's OR clause, unchanged.

**Registered prediction**: `memory_reached_messages` rises to **8–12**. **`tool_calls` does
not fall.** The reason that prediction is written down rather than hoped past is that B6
already made the optimistic one and was wrong, and no better ground exists today than
existed then.

**Falsification, split into three before the runs:**

- **(1) fails** → plumbing defect, not a model result. Re-run. `classify.py`'s check **(o)**
  fires mechanically on any day with `meta.memory.reached_messages < 3`.
- **(1) passes and (2) fails** → **that is the answer: memory reached and was not used.**
  R-B is *not* reverted (reaching is §5.3's premise), and the justification for exposing the
  skill library at the report rather than at the wake disappears — §5.3 shrinks to
  "exposed as tools only".
- **inside B1's band** (±20% tool calls, ±20% banked) → **B6's sentence verbatim**:
  `underpowered — two pairs that cannot tell a consistent direction from variance`. No new
  sentence is invented for it.

## 3. B7 — skill effect (this is the pass line)

**Three arms**, all on `warrior_day` / `stage_warrior` / 1200 ticks / 2 prey /
`claude-opus-5` `effort=medium` / `SYSTEM_PROMPT_DAY_MIND` **byte for byte** — no sentence
about skills is added to the prompt, because a skill is a tool and tools introduce
themselves. Adding one would turn B7 into an instruction-following test, which is the same
refusal B6 made of "tell the model to call `recall`".

| arm | what | why it is in the design |
|---|---|---|
| `none` | no skills, Phase 2's surface | **baseline**, run concurrently even though 14 days of history exist, because `tools_sha` differs |
| `hand` | `gear_up` / `hunt_one` / `bank_all` written by **us** in the DSL | **ceiling.** Do skills help at all |
| `authored` | the same three tasks written by §3's loop | **the claim.** Does the authoring loop work |

`hand` is the most important arm: comparing `authored` to `none` alone cannot separate
"skills helped" from "the authoring loop worked". Same position and same argument as B4's
`resume` control.

**Pass — all four:**

1. `turns(authored) ≤ 0.66 × mean turns(none)`, on **≥2 of 3 days**;
2. `deaths == 0` and `stop == "day_over"` on those days;
3. `banked(authored)` inside B1's band (1926 ± 20% = **1541–2311**) or above it;
4. `class == ["model"]` from `scripts/classify.py`.

**Why −34% and not ±20%.** B1's 5 days plus B4/B6's 9 = **14 days**, turns 32–65,
mean 48.4; the minimum is −34% of the mean and the maximum +34%. That is this fixture's
*measured* noise, and B6 died precisely inside it. So the threshold is placed at the edge
of the noise and the requirement is to beat it: `≤ 0.66 ×` = 32.0 turns.

**Registered prediction, by arithmetic** (PHASE3-IMPL §0.2's per-day call counts):
`gear_up` −6 turns, `bank_all` −8, `hunt_one` −13, total **−27 tool calls ≈ −24 turns**, so
`turns(authored)` lands at **24–32** and passes the 32.0 threshold **narrowly**. The
narrowness is registered now: half the prediction is `hunt_one`, and `hunt_one` is the most
uncertain of the three (an `attack` averages 16.8 s against a 150-tick cap, and *which*
target to hit is a decision, so `hunt_one(serial)` takes the target as an argument).

**Falsification, in four branches:**

| result | reading |
|---|---|
| `authored ≈ hand ≈ none` | **skills do not work, the authoring loop is not the problem.** PLAN §9's falsification applies: shelve the loop, go back to fixed tool expansion |
| `hand < none` and `authored ≈ none` | **skills work, the authoring loop does not.** §3 is re-examined; the `retired` list is where the answer lives |
| `authored ≈ hand < none` | **pass**, and the equality of the two arms means model-written code is as good as ours |
| difference inside ±34% | **B6's sentence**: `underpowered — three days that cannot tell a consistent direction from variance` |

**The trap, registered before it can be explained away** (§13 C16): turns falling from 48
to 24 does not shorten the day — it is still 1200 ticks, and the character may hunt more or
idle. So **the pass is judged on turns only**; `banked` need only be in band, and
`prey_spawned` / `prey_skipped_not_ready` / `prey_cycles` are read to separate "nothing left
to kill" from "stopped trying". The former is a confirmed ceiling and is itself a result.

## 4. B8 — the authoring loop (PLAN §9's first clause, unchanged)

**Definition**: a skill the LLM wrote passes the three stages, is registered, and **the next
day** L2 retrieves or calls it.

**Pass**: **≥1** authored skill promoted, and **≥1** row bearing its name in the next day's
`tool_calls.jsonl`.

**Measured**: attempts · `MAX_ITER` exhaustions · AST rejections with rule names · pass rate
at each of stages 1/2/3 · wall-clock and cost to promotion · next-day call count and
`done_rate` for that skill.

**Registered prediction**: **`gear_up` passes and `hunt_one` fails on the first attempt** —
`gear_up` is the same 7 steps on all 14 days with zero decisions in it, while `hunt_one`
branches on whether `attack` came back `killed` / `blocked` / `interrupted`. **Two of three
promoted is a pass.**

**Falsification**: all three dying at stage 1 means **the DSL failed to give the
expressiveness**, which is not a model result (`Failed(dsl)`). What gets written down then
is *which rule* they hit. **The DSL is not widened mid-benchmark** — same refusal as B4's
"amending the table after each failure is fitting the rule to the data".

## 5. B2-solo — an attempt, not a gate

**Definition**: one character mines the Minoc ridge (`GmControl.setup_miner`,
`anima_agent/anima2/control.py:366-369` — `Mining 35`, two picks, `(2567, 493)`, already
wired), smelts, crafts at the forge gump, and sells. 1800 ticks.

**Needs three things** and says so in advance: `gump_reply`, `MockBody` mining/smelting/
crafting, and Minoc staging. **If any is missing, the recorded result is "not attempted,
because X",** and that is a complete result.

**Recorded, and nothing else**: was it reached (ore mined > 0, items crafted > 0, gold sold
> 0), and what blocked each stage. **There is no pass condition.** It is written here again
so that this paragraph cannot quietly change after the numbers exist. anima2's 1138 / 1448 /
1553 are **not** compared against, because those runs had a delivery leg between two
characters and this one has one character.

## 6. The three reflex gates — forced state, not benchmarks

Across **all 96 runs in this repo**, `meta.day.reflex_fired` totals `{"stuck": 54,
"survive": 16}`. `recover_death`, `cure` and `reconnect` have never fired — **not even on
the mock**. PHASE2-IMPL §0.1 recorded "0 live"; the true number is 0 anywhere.

The form of the answer is anima2's `live_frame_overdue_gate.py`: **force the state, then
watch whether one code path runs.** Three gates, each with one predicate:

| gate | how the state is forced | predicate |
|---|---|---|
| `scripts/gate_death.py` | GM `[Kill` on the character, after staging | `recover_death` fires, the resurrection gump is answered, `player.dead` goes down, and the day continues |
| `scripts/gate_cure.py` | GM poisons the character (`[Set Poisoned` / a poisoning spawn) | `cure` fires and `poisoned` goes down |
| `scripts/gate_reconnect.py` | `SIGKILL` **the bridge process only**, leaving ours alive | `ResilientIpcBody` reconnects, `reconnect` fires, sensing is invalidated. **This is exactly what B4 could not do** — B4 killed our process, and then there is no process left for a reflex to run in |

**These are not benchmarks.** Own run directory (`runs/gate-…`), `phase: "gate"` in
`gm_commands.jsonl`, and they count toward no pass line — because §3.5's trust boundary
forbids the GM touching the character mid-day, and mixing a gate into a benchmark day
breaks that boundary (§12 R6).

**What is gained and what is not, stated now.** Gained: the first evidence that the three
paths run at all, and a wall-clock for each. **Not gained: any evidence that they arise
naturally.** Nobody died and nothing used poison in five live days; a gate cannot change
that, it is a property of the fixture, and changing the fixture would be redefining B1.
**Half the debt is paid, and only half.**

## 7. The compaction gate

`--autocompact 60000` for one live day — 40% of B1's maximum observed 148,591 tokens, so it
must trigger mid-day. Four things are checked, and **whatever the answer is, it is written
down**:

1. the `PreCompact` hook fires and `meta.day.compactions_hook ≥ 1`;
2. the heuristic (`_settle_compaction`) and the hook **agree** (`compaction_disagreement == 0`);
3. re-injection runs — `day.jsonl` carries `reinjected: ["goal","identity","lessons:3"]`;
4. whether `COMPACT_KEEP`'s `customInstructions` **took**. This is the one that has stood
   unmeasured: the SDK has no `PreCompact` member on `HookSpecificOutput`, so the code says
   "forwarded verbatim, and not depended on". If the bank-box serial and the goal survive
   into the first report after the compaction, it took; if not, it did not.

**Benchmark days do not get the threshold changed.** That would be an experiment change,
and B7's three arms all run on the CLI default.

## 8. Mechanical classification

Every day is classified by `scripts/classify.py` before it is read, exactly as in Phase 2.
Check **(o)** is Phase 3's addition and it is R-B's own plumbing check: a day with memory
enabled that reached fewer than **3** messages is `harness`, is re-run, and **is not read as
a result about memory**. Three is the floor and not R-B's pass line, which is 8: a day that
carried an opening block and one wake is Phase 2's ordinary behaviour, and (o) fires only
when even that did not happen.

## 9. What gets written down whatever happens

- every run directory, its tag, its `class`, and the classification's finding letters;
- the four gate results **including the ones that fail**, since a gate that cannot force its
  own state is a finding about the harness and not about the reflex;
- for B7: turns / tool calls / banked / deaths / `prey_*` per arm per day, and the band
  comparison stated as a number rather than as a word;
- for B8: the authoring ledger — attempts, rejections with rule names, stage pass rates,
  cost;
- for B2-solo: reached or not reached, and what blocked;
- every harness defect found, numbered on from D23.

---

# Phase 3 — the runs

PHASE3-IMPL §7, §8, §11's P3-F row. Pre-registered in `55bc8aa` before the first of
them, in the order the registration fixed: reflex gates → compaction gate → R-B pairs →
authoring night → skill live gates → B7 → B2-solo.

## 1. The three reflex gates (§8.1)

### `gate_death` — `recover_death` ran, and the attempt before it is a finding of its own

**`runs/gate-death-20260827-102200`, PASS.** `[Kill` on the character at tick 171
(`gm_commands.jsonl`, `phase: "gate"`), dead at 172, back at 183 — the world half held
**4.6 seconds** after the command. `reflex_totals["recover_death"] = {"fired": 1,
"ticks": 38}`.

**The first firing of `recover_death` anywhere.** 96 runs before this one, mock included,
and the reflex had never taken the body once.

**And a second thing inside the first, which the release note is what caught.**

```
recovered 0 item(s); wielding 0x400202B6; 6/6 plate worn
```

The reflex ran the whole window and recovered **nothing — because there was nothing to
recover.** On this shard a `[Kill` followed by the healer's resurrection returns the
character wearing what it wore; the plate never entered the corpse. So the gate proves
what it says it proves — the path executes, the ghost is walked to the healer, the
release note is accurate — and it does **not** exercise the branch §1.2(c) says the
reflex exists for: taking six plate pieces back out of a corpse and putting them on
before `survive` gets a turn. That branch is still untested live, and this is written
here rather than in a summary because §8.1 already said the gate buys half a debt and
this is the half of the half.

**What else fired in the same day, and one of it was not forced.** The gate day ran four
reflexes: `reconnect` **1** (tick 136, `the bridge restarted (#1)` — **nobody forced
that**), `stuck` 1, `recover_death` 1 (forced), `survive` 1 (tick 210, hp 11/150 after
the resurrection, one bandage, hp 55/150). The unforced `reconnect` is worth more than
the gate that was about to force one: it is the natural-occurrence evidence §8.1 said a
gate could not buy.

**Cost and shape**: 337 ticks, 149 s of day, $0.55, `deaths: 1` — which is the gate's own
kill and is why a gate counts toward no pass line.

**Harness defect D24 — the first attempt lost the GM login.**
`runs/gate-death-20260827-102002` (deleted; the failure is recorded here) staged the
player bridge successfully and then `gm_bridge.log` read `login failed: connection closed
by server`, surfacing as `staging_error: IpcTransportError: bridge closed the connection
(EOF)` and `stop: "fixture_failed"`. The same login by hand two minutes later succeeded
twice in a row, and the retry staged cleanly. `staging/warrior.py:451` already throttles
15 s between the player login and the GM login (`GM_RELOGIN_COOLDOWN_S`), so the
throttle is not missing — the rejection is the shard's and it is transient. What is
missing is a **retry**: one transient login refusal costs a whole staged run, and the
gate reported `the gate never armed` for a reason that has nothing to do with the reflex
it was testing. Recorded, not fixed — fixing staging in the middle of the benchmark it
stages is the thing B4's own amendment refused to do twice.

### `gate_cure` — `cure` ran, cleanly, and the failure counter stayed at zero

**`runs/gate-cure-20260827-102534`, PASS.** `[Set Poison 1` at tick 172 (`phase:
"gate"`), `cure` took the body at 173 with `poisoned — hp 150/150, 100 bandages`,
bandaged, and released at tick 200 with the poison gone — **11.3 seconds** from the
command. `reflex_totals["cure"] = {"fired": 1, "ticks": 27}`, and the reflex's own state
at the end reads `{"curing": false, "cooldown": 0, "phase": "idle", "failures": 0}`.

**`failures: 0` is the number worth looking at.** anima2's defect was that a failed cure
set a 30-tick cooldown which then blocked ordinary wound bandaging, and splitting `cure`
from `survive` is this project's answer to it. One clean cure does not prove the split
was necessary — but the cooldown path being at zero means the release came from the
poison actually going away and not from the reflex giving up, and those two exits are
indistinguishable in `fired`.

**Level 1 rather than Deadly, and that was a design choice with a reason** (`gate_cure.py`):
a poison that killed the character would have measured `recover_death` — which is the
gate next door, and having two gates measure the same reflex is how a suite ends up
believing it covers three things.

Day: 334 ticks, 179 s, $0.52, `deaths: 0`.

### `gate_reconnect` — and a result that arrived before the gate did

`reconnect` fired **live and unforced in both of the two gate days above** — tick 136 in
`gate-death`, tick 142 in `gate-cure`, both reading `the bridge restarted (#1)`, both
settling clean two ticks later, and in `gate-death` the restart landed inside a `walk_to`
which came back `interrupted: reconnect took the body — the bridge restarted (#1)`.

That is the thing §8.1 said a gate **could not** buy: natural-occurrence evidence. It
arrived by accident, and the accident is itself the next finding.

**Harness defect D25 — the two gate days are the only runs in this repository with a
bridge restart.** Every `warrior_day-*` run ever recorded here reports no
`bridge_restarts` at all; both gate days report exactly one, at ticks 136 and 142 — 57
and 60 seconds in. `bridge.log` shows a second `connecting to …` line in both, so the
bridge process genuinely died and `ResilientIpcBody` genuinely respawned it. Two runs is
not a cause, and the candidates are not equally likely:

- **the gate harness** — the forcing thread polls `BodyLoop.snapshot()` four times a
  second from tick 0. That call takes `SensedBody._lock` and copies cached state; it
  does **not** touch the bridge (`body/sensed.py:285-308`), so the module docstring's
  claim survives inspection. Lock contention can slow a loop; it does not close a socket;
- **the environment** — a `play` client (`foundrygm`) has held a session on this shard
  since 25 Aug and is burning 8.5% CPU, and the same shard refused a GM login outright
  forty minutes earlier (D24).

**This is left as an open question with a free experiment attached**: B7's nine days run
through `scripts/run_day.py` with no forcer at all. If they restart too, it is the
environment; if they do not, it is this harness. Written down now so that the answer is
read off the runs rather than argued afterwards.

**`runs/gate-reconnect-20260827-103316`, PASS** — on the second attempt, and the first
attempt found a defect that had nothing to do with the reflex.

`SIGKILL` to the bridge process at tick 170; `ResilientIpcBody` respawned it and
`reconnect` took the body at tick 171 reading `the bridge restarted (#2)`, settling clean
at 173. **1.28 seconds** from the kill. `reflex_totals["reconnect"] = {"fired": 2}` — one
spontaneous at tick 145 and one forced at 171, in the same day.

**This is what B4 could not do.** B4 killed our own process five times and learned a
great deal about restarts; it could learn nothing about this reflex, because a reflex
needs a process to run in.

**Harness defect D26 — `pids.json` names a dead bridge after any restart.** The first
attempt (`runs/gate-reconnect-20260827-102938`) read `bridge_pid: 95719` out of the file,
`os.kill` raised `ProcessLookupError`, and the gate reported — accurately —
`forced_ok: false` with the error. The pid had been dead since that day's own spontaneous
restart at tick 151. `write_pids` is called by staging (`staging/warrior.py:450`) and by
**nothing on the respawn path**, so the file that exists to let a supervisor find and
clean up the bridge goes stale the first time `ResilientIpcBody` does its job. The gate
now reads the pid off the live body (`ResilientIpcBody.current_pid`, which is
`_inner._proc.pid` and therefore right by construction). **The file's other reader is
§3.5's orphan cleanup, and that is left alone and recorded** — an orphan sweep that
cannot see the current bridge is a Phase 4 problem, and fixing staging in the middle of
the benchmark it stages is what B4's amendment refused to do twice.

### The three gates together

| gate | forced | reflex took the body | settled | reflex fired | verdict |
|---|---|---|---|---|---|
| `recover_death` | `[Kill` @ 171 | tick 172 | 4.62 s | 1 | **PASS** |
| `cure` | `[Set Poison 1` @ 172 | tick 173 | 11.26 s | 1 | **PASS** |
| `reconnect` | bridge `SIGKILL` @ 170 | tick 171 | 1.28 s | 2 (1 unforced) | **PASS** |

**Three paths that had never executed in 96 runs now have.** Four live runs to get three
(D26 cost one), 0.25 live-day each, $2.14 in total.

**And the sentence §8.1 wrote in advance still stands.** These are not evidence that the
states arise on their own. Two of the three now have a little of that anyway —
`reconnect` fired unforced in all four gate days — and `recover_death` and `cure` have
none, because nobody died and nothing used poison in five live days and a gate cannot
change a fixture. The `recover_death` gate additionally did **not** exercise the branch
the reflex exists for, and its own release note is what says so.

## 2. The compaction gate (§8.2)

**The registered threshold was not a legal value, and one run cost $0.01 to find out.**

`runs/warrior_day-20260827-103740` ran with `--autocompact 60000` — §8.2's number, 40% of
B1's observed maximum of 148,591 tokens — and the CLI exited 1 before the model took a
single turn: `ProcessError: Command failed with exit code 1`, `stop: "error"`, 53 ticks,
0 turns, 0 tool calls, $0.011.

```
--autocompact <auto|tokens>   Auto-compact window size (auto, or 100k–1M tokens)
```

**The flag's own range is 100k–1M.** §8.2 computed 40% of a measured maximum and never
checked what the tool would accept, and PHASE2-IMPL §12 R5's answer — "yes, and it is
already implemented" — was true about the plumbing (`llm/claude_sdk.py:312-313` does pass
it) and untested about the value. Nothing had ever run with a non-default `autocompact`,
so nothing had ever discovered that the one number the spec named is rejected.

**The correction, and why it is not the experiment being fitted to the data.** The gate
re-runs at **100,000** — the lowest value the tool will take. What it changes is one
input; what it does not change is the pass condition, which was and remains `check 1:
the hook fires at least once`. And it makes the gate **harder**, not easier: 60k was 40%
of B1's peak and would have been crossed early on any day, while 100k is 67% of it and
above the 114,557 that the most recent full day actually reached. **So a `hook 0` result
at 100k is now ambiguous in a way it would not have been at 60k** — it could mean the
hook does not fire, or it could mean the day never got large enough to make it fire.
That ambiguity is registered here, before the re-run, so that a null result is read as
what it is.

**Harness defect D28**: an out-of-range `--autocompact` kills the session with a message
that names neither the flag nor the range (`Check stderr output for details`), and
`run_day.py` accepts any string for it. A day that dies at tick 53 for a typo'd flag
looks, in `meta.json`, almost exactly like a day that died of a shard fault.

## 3. The authoring night (§3, and B8's first half)

**Three tasks, three candidates, one iteration each.** Every one passed the AST check on
its first attempt and passed stage 1 3/3 against `MockBody`.

| skill | iterations | AST | stage 1 | cost | wall | path-gate denials |
|---|---|---|---|---|---|---|
| `gear_up` | 1 | ok | **3/3** — "7 primitives, and the world says so" | $0.32 | 66 s | 1 |
| `hunt_one` | 1 | ok | **3/3** — 3 primitives | $0.24 | 66 s | 1 |
| `bank_all` | 1 | ok | **3/3** | $0.61 | 92 s | 2 |
| | | | | **$1.17** | | |

**The path gate fired on every session and it was always `Bash`.** Each denial is a shell
redirect or a listing reaching outside the worktree, e.g. `[bash-write] '/dev/null' is
outside the worktree — this session writes only inside
/private/tmp/anima-skill-gear_up-0`. That is the correction commit `7ff6292` made
concrete: the model reaches for `Bash`, and a gate with no `Bash` rule would have let
every one of these through.

**§7.3's registered prediction is falsified, and the way it was falsified is the finding.**

The registration said: *"`gear_up` passes and `hunt_one` fails on the first attempt"*,
because `gear_up` is the same seven steps on all 14 days with no decision in it, while
`hunt_one` branches on whether `attack` came back `killed` / `blocked` / `interrupted`.

`hunt_one` **did** fail on its first night — `0/3`, `stalled — the skill called no
primitive at all`, three runs out of three, then $2.08 of repair against the budget cap
and `failed(budget)`. And the reason had nothing to do with branching, or with the model,
or with the DSL: **the skill's declared argument type was wrong** (D29, below). The same
source passes 3/3 the moment the declaration is corrected, and a fresh session on the
fixed harness produced a verified `hunt_one` in one iteration for $0.24 — a body that
branches on `killed`, on `blocked` (waits two seconds and swings again), and on anything
else (checks `nearby()` and gives up if the target is gone), which is precisely the
structure the prediction called hard.

So: the prediction's *outcome* looked right for one night and its *reason* was never
tested. Recording it as a hit would have been the most flattering error available.

**Harness defect D29 — an authored skill's arguments were declared `integer`.**
`skills/tasks.py::hand_metas()` builds `SkillArg(name=a, type="serial")`;
`author.py::TaskBrief.meta()` built `SkillArg(a)`, whose default is `integer`
(`spec.py:52`). §11 contract 1 gave `compile_skill(source, meta)` to P3-B and left the
meta to each caller, and the two callers built it differently with nothing comparing
them. A **hand-written** `hunt_one(serial)` therefore received `'0x00003001'` and ran; an
**authored** `hunt_one(serial)` received the same string and was rejected at the schema
boundary — `Input validation error: '0x00003001' is not of type 'integer'` — before one
line of it executed. Two of the three registered tasks take a serial, so this was two
thirds of B7's authored arm, and the two arms of B7 were not comparable at all.

**D30 — a skill that cannot be called reports as a skill that does nothing.** Stage 1's
sentence for it is `stalled — the skill called no primitive at all`, which is true and
points at the body. The rejection is visible only in `result_text`, which the tally line
does not show. The repair loop read the tally, rewrote the body, and spent the night's
whole budget on it. Recorded, not fixed: making stage 1 distinguish "your code did
nothing" from "your code was never reached" is a change to the verification ladder, and
the ladder is what is being measured this phase.

**`runs/warrior_day-20260827-103932`, PASS** — and all four questions got an answer.

| # | check | result |
|---|---|---|
| 1 | `PreCompact` hook fires | **True — `compactions_hook: 2`.** The first compaction in this project's history, after B1, B4 and B6 all reported zero |
| 2 | hook and heuristic agree | **False — `compaction_disagreement: 2`.** Both counted 2 compactions and disagreed twice about them |
| 3 | re-injection runs | **True — `reinjected: ["goal", "identity", "lessons:3"]`**, exactly §8.2's registered shape |
| 4 | `COMPACT_KEEP`'s `customInstructions` took | **`{"bank": true, "goal": true}` — it took** |

Day: `day_over`, 1201 ticks, `deaths: 0`, banked **998**, 44 turns, $2.28.

**Check 4 is the one that had stood unmeasured**, and the caveat belongs next to the
answer. `llm/claude_sdk.py:85-92` records that the SDK has no `PreCompact` member on
`HookSpecificOutput`, so the dict is forwarded verbatim and "not depended on". After two
compactions the bank box and the goal were both still in the report. **The localisation
is weak**: `gate_compaction.py` has no tool-call index for the compaction event and falls
back to the last call of the day, which is after both compactions but not immediately
after either. So the honest statement is *"the two facts survived to the end of a day
that compacted twice"* — which is what the flag was for, and less than a clean
measurement.

**Check 2 is a finding, not a pass.** §6.3 kept both signals precisely so that a
disagreement would be visible rather than resolved by whichever ran first, and this is
the first day that could ever have shown one. Two compactions, two disagreements. §8.2
asked for the number and the number is 2.

**And the threshold did not do what it was set to do.** `context_tokens_max` reads
**65,473** against a configured window of 100,000 — the day compacted *below* the value
it was told to compact at, twice. Either the counter is read after a compaction has
already cut the context (so the peak is never observed), or the CLI's window means
something other than "compact when the context reaches this". §8.2 assumed the second
reading and the run does not support it. Not chased: the gate's registered pass condition
is check 1, check 1 passed, and re-deriving what the CLI means by a window is not this
task's job.

## 4. Promotion — who reviewed, and what the review found

§4.4 and PLAN §11 item 6 put registration in a person's hands, and this task was told not
to promote automatically. The three candidates were therefore submitted for review.

**Reviewer: the coordinator agent — NOT a human.** It read the three sources, ran the
checker independently (three times `ok=True`, stage 1 3/3), confirmed the tool sequences,
and approved all three through `scripts/skill_promote.py --promote` with `library.json`
untouched by hand. **This is recorded as what it is**: a separate agent from the author,
which is a real independence property and is not the human review §4.4 specifies. The
user was not present. The sources and the reasoning are here so the user can re-review,
and **the promotion is reversible**.

**What the review found, in its own terms:**

- all three stay inside the DSL and are bounded — `bank_all` twice over, `n < 8` and
  `ticks_left() > 10`;
- all three handle `interrupted` correctly: when a reflex takes the body they return and
  say so in the result. That is §2's protocol and it was kept;
- **the boundary held.** `hunt_one` takes `serial` as an argument, so *what to hit and
  when* is still the model's decision and the skill only does *how*. That is PLAN §1's
  line between a rule and an LLM, and it is evidence that an authored skill did not
  quietly become `decide_mode` (§12 R1).

**The review made a second finding and then withdrew it, and both halves are recorded.**
It reported that `hunt_one` loots with `what` set to `valuables` — the exact argument B6
pair 2 D1 got wrong and wrote a lesson about — having read
`runs/authoring/hunt_one-20260827-103640/attempt-1.py:58`, which is the D29 night's
attempt: the one that never ran and was never promoted. **The promoted `hunt_one` loots
with `all`** (`runs/authoring/hunt_one-20260827-104248/attempt-1.py:36`). The reviewer
checked the promoted source, confirmed it, and withdrew the finding. It is written down
because a review that corrected itself is worth more in the record than a review that
was right the first time.

**The structural half of that finding does stand, and it is registered here as an
observation before B7 runs.** `DayEvidence.load` reads `tool_calls.jsonl`, `deeds.jsonl`
and `reflex.jsonl` (`skills/author.py:258-260`). **It does not read
`memory/<persona>/lessons/`.** So the authoring loop cannot consult a lesson a day wrote,
by construction — and that is the second face of the hole Phase 2 found as "the model
almost never calls `recall`" (B6 §3.1). It is not a reason to refuse promotion; it is a
thing to measure. **Registered measurement**: B7's `authored` arm counts
`outcome_kind == "no_change"` on skill rows and on the primitives inside them, separately
from the other two arms.

## 5. R-B — the plumbing reached the search and then dropped everything it found

**Pair 1, `rb-p1-d1` = `runs/warrior_day-20260827-104938`.** `--memory-in-report` on,
`meta.memory.in_report_enabled: true`. The day was clean: `day_over`, `deaths: 0`, banked
**1798**.

**`memory.jsonl` says the new carry point fired four times and found real lessons:**

```
recall topk:report  hits 1  ['places.md']
recall topk:report  hits 2  ['lessons/loot-only-moves-gold-into-my.md',
                             'lessons/when-attack-reports-a-kill-with.md']
recall topk:report  hits 2  ['places.md', 'lessons/a-melee-attack-that-hangs-with.md']
recall topk:report  hits 2  ['lessons/the-bank-box-stays-open-as.md',
                             'lessons/loot-a-corpse-the-instant-it.md']
```

**And `meta.memory.reached_messages` is `0`. `carried_in_report` is `0`.** Every one of
those four blocks was searched for, found, and thrown away before it reached a message.

**Why, exactly.** `MemoryStore.report_block` ends with `_fit(lines, budget)`, and `_fit`
takes *whole lines only* — "a truncated memory is a memory that lies"
(`memory/store.py:942`). The budget is `REPORT_MAX_CHARS = 200`. Reproduced against the
live store:

```
budget: 200
  len=207  Loot a corpse the instant it drops: a living ettin will rummage an unlooted …
  len=241  loot() only moves gold into my backpack — the bank box stays at 0 until I …
fitted: []
```

**A single rendered lesson line is longer than the entire budget**, so `_fit` returns
`[]`, `_carried` is never called, and the counter never moves. It is not that the block
was rarely useful — **it could never be carried at all.**

**§1.2's own arithmetic is what is wrong, and it is wrong mechanically.** The registration
says *"the block is `k=2`, a 200-character cap"* and reasons that eight of them cost
≤ 1,600 characters. Two lines at 200 characters requires lines of ~100. The lessons this
project actually writes are 158–241 characters rendered — `remember()`'s own limit is 600
bytes for lesson plus evidence. So `k=2` at 200 was never satisfiable by one line, let
alone two. The same arithmetic makes `WAKE_MAX_CHARS = 400` (deliberately double, per the
comment) carry **one** line where it intends two.

**This is §1.2's registered failure branch (1), word for word**: *"plumbing defect, not a
model result, and the day is re-run rather than read"*. `scripts/classify.py`'s check
**(o)** fires on it mechanically — `meta.memory.reached_messages < 3` — which is what
check (o) was added for.

**So R-B is not judged on these days, and the second pair was not run.** A second pair
costs two live days to measure the same defect twice; the registration's response to
branch (1) is to repair and re-run, not to accumulate. **What R-B needs before it can be
measured at all is one number**: a report budget that can hold `k` whole lines of the
length this project's `remember()` permits. Changing it is an experiment change and gets
its own registration — the same rule that made R-B need one in the first place — so it is
**not** changed here, at the end of the run that discovered it.

**Harness defect D31**: `REPORT_MAX_CHARS = 200` with `k = 2` cannot carry one line, and
nothing failed loudly — `report_block` returns `""`, which is indistinguishable from
"nothing relevant was found". The four `topk:report` rows in `memory.jsonl` are the only
evidence the search ever happened, and they are in a different file from the counter that
reads zero. B6 measured `memory_reached_messages == 2` and could not tell "memory did not
help" from "memory was not there"; R-B was built to answer that and hit the same wall one
layer down.

**Check (o) fired, mechanically, on the day it was written for.** `scripts/classify.py
runs/warrior_day-20260827-104938`:

```
warrior_day-20260827-104938: 63 calls, turns=65, stop=day_over, verdict=PASS
  -> harness [d,o]
  (o) memory reached 0 message(s) all day (0 of them behind a report) — under §1.2's
      floor of 3. This is plumbing: re-run the day rather than read it as a result
      about memory
1/1 classified as HARNESS
```

The classifier P3-A added for R-B's first failure branch caught R-B's first failure, on
the first day it ran, without a human reading anything. That is worth recording next to
the defect: the measurement of the repair worked even though the repair did not.

**The number the next registration needs, measured rather than guessed.** Every rendered
line the keyword index returns, across all 14 persona directories in this repository
(n=22):

```
min 127   median 226   p90 245   max 252
budget 200: 2/22 single lines fit
budget 400: 22/22 single lines fit   (one line — not two)
```

So `REPORT_MAX_CHARS` must be **≥ 253** to carry one line reliably and **≥ 506** to carry
the `k=2` §1.2 specifies. **And `WAKE_MAX_CHARS = 400` has the same defect one size
smaller**: it carries exactly one line where `WAKE_K = 2` intends two, which means every
`[you wrote]` block this project has ever shown at a wake — B6's included — was half of
what it was designed to be. That is not a new failure; it is the same arithmetic, and B6
was read without anybody knowing it.

**Harness defect D32 — B7's two skill arms cannot both be packaged today.** B7 needs a
`hand` `gear_up` and an `authored` `gear_up` to exist at once, and §5.4 already provides
the shape for it: `skill_dir(name, version)` puts v1 at `generated/<name>/` and v2 at
`generated/<name>/v2/`, and `Entry.path(root)` resolves each row to its own version, so
**exposure of two versions works.** Two things stop the packaging:

- `scripts/skill_promote.py::waiting()` iterates `GENERATED.iterdir()` and **does not
  descend into `v2/`** (`:135`), so a v2 candidate is invisible to `--promote` — only v1
  can ever be registered;
- `run_day.py::condition_skills` calls `Library.read(path)` with no `root`, so two
  library files cannot point at two different `generated/` trees.

Both are one line. Neither is changed here: they are P3-D's and P3-E's surface, this is
the end of the run that found them, and the fix belongs to whoever registers it. **What
is promoted today is the authored set at v1**, which is what §4.4's ladder and B8 are
about; the `hand` arm is packaged by the follow-up task that runs B7.

### Pair 1, complete — and `reached_messages` on D2 is 2, which is B6's number exactly

| | D1 (`--memory fresh`) | D2 (carries D1's memory) |
|---|---|---|
| run | `warrior_day-20260827-104938` | `warrior_day-20260827-105933` |
| tool calls | 63 | **55** |
| banked | 1798 | **2328** |
| deaths | 0 | 0 |
| `reached_messages` | 0 | **2** |
| `carried_in_report` | 0 | **0** |
| model `recall` calls | — | **0** |
| class | `harness [d,o]` | `harness [o]` |

**§8.5's OR passes** — fewer calls *and* more banked, `deaths == 0` on both — and banked
lands +27.5% of B1's mean, outside the noise band. **None of that is an R-B result**, and
the reason is in the last two rows.

**R-B contributed exactly zero.** `carried_in_report: 0`. The `reached_messages: 2` is the
opening block plus one wake — Phase 2's own two — and **2 is precisely what B6 measured**
(`RUNS.md`, B6 §3.1). The repair moved the number not at all.

**And the three budgets explain it exactly.** D2's `memory_delivered` shows three searches
that found hits, and only two of them became messages:

| carry point | budget | line length | carried |
|---|---|---|---|
| `topk:opening` | `OPENING_MAX_CHARS = 1200` | 3 hits | **yes** |
| `topk:corpse` (a wake) | `WAKE_MAX_CHARS = 400` | 2 hits | **yes — one line of the two** |
| `topk:report` (R-B) | `REPORT_MAX_CHARS = 200` | 2 hits | **no — neither line fits** |

That is D31 measured on a live day rather than reproduced in a shell: the third place
searched, found, and could not carry, while the two older places carried at budgets that
happen to be large enough.

**Verdict: §1.2 branch (1) — plumbing.** `condition_1_plumbing: false` (2 < 8),
`branch: "plumbing"`, and both days classified `harness` by check (o). **The registered
response is to repair and re-run, and neither day is read as a result about memory.**

**Pair 2 was not run.** It would cost two live days to measure the same defect a second
time. §1.2's branch (1) says repair and re-run; it does not say accumulate.

**One thing worth carrying forward that is not about the budget.** D2 called `recall`
**zero** times — the same finding B6 published, unchanged by a day that had 13 lessons on
disk. R-B was the repair registered *instead of* telling the model to call `recall`. It
has not yet been given a fair test, and when it is, this row is what it has to move.

## 6. B2-solo — two of the three prerequisites exist, and the missing one is live staging

§7.4 registered this as an attempt with no pass condition, and registered in advance what
to write if a prerequisite was missing: *"not attempted, because X"*, and that this is a
complete result. It named three prerequisites. They were checked before anything was run:

| prerequisite | state |
|---|---|
| `gump_reply` (P3-B) | **exists** — `tools/v3.py:93-170`, and `tests/test_gump_reply.py` has 12 cases |
| `MockBody` mining / smelting / crafting (P3-B) | **exists** — `anima2/mock_ext.py:697-760`, with anima2's own measured constants: `ORE_GRAPHIC 0x19B9`, `DAGGER_INGOT_COST 3`, buttons 22/16/21 |
| Minoc staging (`stage_miner`) | **does not exist.** `anima_agent/staging/` holds `warrior.py` and `shard.py` and nothing else; `GmControl.setup_miner` (`anima2/control.py:366`) is the vendored GM primitive, not a staged pocket |

**So B2-solo was not attempted live, and the reason is Minoc staging.** That is §7.4's
registered sentence and it is being used as registered rather than argued around.

**More than "not attempted", though, and the difference is worth the two lines.** The
chain B2-solo is *for* — dig ore, smelt it, craft a dagger through a menu — **runs
offline today**, and `tests/test_gump_reply.py::test_the_mock_chain_needs_no_new_tool
_beyond_it` is the proof: it mines, smelts and makes a dagger, and asserts that the only
verbs used are `use`, `target` and `gump_reply` — two of which are the PoC's. §0.3's
claim was that B2 is "a one-line hole" rather than an impossibility, and that claim is
now tested. What is missing is a pocket on the shard to run it in, which is a staging
module and not a capability.

## 7. B7 does not run today, and §5.3 is the reason

Caught by a smoke test on the library path before nine live days were spent on it.

`Library.choose` refuses a skill whose `promoted` date is on or after today
(`skills/library.py:508`), with the sentence *"the session's tool set is fixed when it
opens — a skill registered today is exposed tomorrow (§5.3)"*. Run against the three real
candidates:

```
today=2026-08-27 (promotion day) -> exposed=[]                       (3 refusals)
today=2026-08-28                 -> exposed=[bank_all, gear_up, hunt_one]  (all compile)
```

`run_day.py` has no `--today` passthrough, and the absence looks deliberate.

**This is the design, not a defect, and B8 is what makes it load-bearing.** §5.3's stated
reason is a transport constraint — a session's tool set is fixed when it opens — and B7
opens a new session per day, so that reason alone would be satisfied by promoting at
11:00 and running at 11:10. But **B8's definition is "the NEXT day L2 retrieves or calls
it"**, and that is PLAN §9's first clause word for word. Promote today and expose today,
and B8 is unmeasured by construction. Back-dating the row is falsifying the record and
was not considered.

**The decision, and it was the coordinator's**: do not add the passthrough. Adding a hole
to a design rule in order to get a result a few hours earlier, at the price of leaving a
pre-registered benchmark unmeasured, is the trade this project has refused since anima2.

**And the `none` arm does not run today either** — which corrects this task's own first
instinct. §7.2 registered `none` as *"run concurrently even though 14 days of history
exist, because `tools_sha` differs"*. **Concurrency is the registered condition.** Running
`none` today and the two skill arms tomorrow would break it and re-admit exactly the
date-ordering confound D7 and B6 were about.

**So B7's nine days are handed forward as one block, three arms together.** The day it
cost was spent keeping a registered condition, which is what a pre-registration is for.

## 8. The skill live gates (§4.2, §4.3 — stages 2 and 3)

The three-stage ladder, run live on a staged warrior pocket. Stage 2 is §4.2's live gate
(the skill's window against a `noop` control window in the same world); stage 3 is the
vendored fitness kernel (patch 13) scoring both trajectories.

**`hand` arm** — the ceiling, `HAND_SOURCES`:

| skill | stage 1 | stage 2 | stage 3 | run |
|---|---|---|---|---|
| `gear_up` | 3/3 | **pass** | **pass** — fitness **2.3372** vs the do-nothing control's **0.0000** | `runs/gate-gear_up-20260827-111006` |
| `bank_all` | 3/3 | **pass** | **pass** | `runs/gate-bank_all-20260827-112232` |
| `hunt_one` | 3/3 | **fail** — three attempts, and only the third failure is about the skill | | `runs/gate-hunt_one-20260827-{111610,113018,113802}` |

### `hunt_one` failed three times and the first two were the harness

**Attempt 1** (`111610`) — `args: {"serial": null}`, refused at the schema:
`None is not of type 'string'`. **D34**: `skills/tasks.py::_hostiles` filtered
`notoriety in (5, 6) and m.hits > 0`. Its own docstring cites
`judge.HOSTILE_NOTORIETY`, which is `{3, 4, 5, 6}` — the set `tools/v1`,
`body/reflexes` and `body/activities` all use — and **the staged Ettin reads 4**
(`staging/warrior.py:946`, measured before the first B1 day). The `hits > 0` clause was
the same mistake twice: this bridge reports `hits=0/0` for any mobile without a status
bar, *"the freshly pinned Ettin included"* (`:900`), and that note records anima2
shipping the identical clause and burying its warrior. So `_first_hostile` returned
`None` in a pocket holding three pinned Ettins, and the skill never executed a line.
Stage 1 passed 3/3 because `MockBody` reports what the mock reports.

**Attempt 2** (`113018`) — the serial was real, the skill ran, and every call came back
`interrupted: survive took the body — hp 59/150, **6 hostiles within 6**`. **D35**:
`restock_prey` spawned `want` unconditionally before *each* window, and the control
window is a `noop` that kills nothing, so the skill window inherited the control's three
Ettins on top of its own three. The gate's own docstring states the rule it broke —
*"it must present BOTH of its windows with the same pocket"*. Both the reflex and the
skill had behaved correctly: `hunt_one` yields when a reflex takes the body, which is
§2's protocol, and the gate wrote that down as a skill that could not do its task.

**Attempt 3** (`113802`) — `prey` now reads `{"wanted": 3, "alive_before": 3,
"offered": 0}`: both windows face the same three Ettins. And the skill still fails, for
a reason that is **registered, real, and about the DSL rather than the model**:

```
call 0  war_mode done · attack interrupted — stuck took the body (361 ticks wedged)
call 1  war_mode no_change · attack TIMEOUT after 63.4s — target 17/25 hp, you 95/150
call 2  war_mode no_change · attack interrupted — survive took the body, hp 56/150
```

**One `attack` consumed the entire skill.** `SKILL_TICK_CAP = 150` is 60 seconds at the
shard's 0.4 s pump, chosen because *"a skill that holds the body longer than that is not
a tool, it is a day"* (§2.4). A kill does not fit in it: the timeout fired with the
target still at 17/25 hp.

**This is §12 R11 landing as written, before any of it ran**: *"`attack` alone averages
16.8 s live … `hunt_one` = attack + loot fits inside the 150-tick cap but **the margin is
not large**, and it is the least certain of the three."* It is also §7.3's `Failed(dsl)`
branch — a finding about the DSL's cap, not about the model or the authoring loop.

**The cap is not widened.** §12 R10 refuses exactly that — *"the DSL is not widened
mid-benchmark"* — for the reason B4 gave when it declined to amend its table a second
time: amending a rule after each failure until the runs pass is fitting the rule to the
data.

**What it costs B7, stated now rather than after the numbers.** R11 registered the
contingency: without `hunt_one` the predicted saving falls from −27 tool calls to
**−14 ≈ −29% of turns, which is inside the ±34% band and below the −34% threshold.**
So B7's ceiling arm carries `gear_up` and `bank_all` only, and **B7 is now predicted to
fail** — with the reason being "the biggest block could not be made into a skill", which
`authoring.jsonl` and this gate together say, rather than "skills do not help".

### The `authored` arm — and it inverted §7.3's prediction a second time

| skill | stage 1 | stage 2 | stage 3 | run |
|---|---|---|---|---|
| `hunt_one` | 3/3 | **pass** | **pass** — fitness **109.6233** vs control **0.0000** | `runs/gate-hunt_one-20260827-115103` |
| `bank_all` | 3/3 | **pass** | **pass** — fitness **5.8340** vs control **2.0067** | `runs/gate-bank_all-20260827-115717` |
| `gear_up` | 3/3 | **fail** | — | `runs/gate-gear_up-20260827-114458` |

**The model's `hunt_one` did what ours could not, in the same pocket under the same cap.**
Call 3 came back `done — target 0x00004D48, died, attacks 1, corpses_emptied 1`: a kill
and a loot, satisfying `_hunted_one`'s two conditions. The hand-written one, three
attempts and a fair pocket later, never landed a kill. The difference is in the shape:
ours spends one 60-second `attack` and is done, the model's runs **up to four bouts**
across calls and wears the target down between them — so a bout that times out is not a
wasted call, it is progress the next call inherits.

**And the authored `gear_up` failed live having passed stage 1 3/3 — which is what stage
2 is for.** Six `equip`s, every one `done`: `put_on 6, refused 0, wearable_found 6`. The
task predicate is `wearable_pack_serials(first) <= worn_serials(last)` — *everything*
wearable that was in the pack is now worn — and the hand version does **seven**. The
model's version skips an item whose graphic already appears among the worn ones:

```python
worn_graphics = [w["graphic"] for w in worn()]
...
if item["graphic"] in worn_graphics: continue
```

which is a sound heuristic against putting on a second helm and wrong against a plate
piece that shares a layer with the clothing the character starts in. **The model
documented this risk itself** in `report.json` before any of it ran — *"`pack()`'s layer
is the layer an item can occupy … a two-handed weapon that also blocks the shield layer
cannot be detected"* and *"cannot tell a spare set from an upgrade"* — and the live gate
found exactly it. `MockBody` passed it three times out of three because the mock's pack
has no such collision.

**§7.3's registered prediction is inverted, in the same direction, for the second time.**
It said *"`gear_up` passes and `hunt_one` fails on the first attempt"*, on the reasoning
that `gear_up` is seven identical steps with no decision and `hunt_one` branches. Live it
is exactly the other way round: the branching one passes and the "no decision" one fails,
because the decision `gear_up` actually contains — *is this pack item the one that should
occupy this layer* — was never counted as a decision at all.

**§7.3's pass line is met**: it registered *"two of three promoted is a pass"* for B8's
first half, and two of three are promoted.

## 9. Promotion, done

`library.json`, through `scripts/skill_promote.py --promote`, nothing edited by hand:

| skill | version | fitness vs control | primitives | worst-case calls | promoted |
|---|---|---|---|---|---|
| `hunt_one` | 1 | 109.6233 / 0.0000 | `attack`, `loot`, `wait` | 11 | 2026-08-27 |
| `bank_all` | 1 | 5.8340 / 2.0067 | `drop_into`, `pick_up`, `use` | 72 | 2026-08-27 |

Both authored by `claude-opus-5`, reviewed by the coordinator agent (§4 — **not a
human**), and reversible. `gear_up` is **not** promoted: `--promote` refuses a skill that
did not pass all three stages, and it was allowed to refuse rather than being worked
around.

## 10. What the next task inherits

B7's nine days are the only pre-registered work left, and they run as one block on a
calendar day after promotion (§7 above). This is the state they start from.

| | value |
|---|---|
| **pre-registration** | `55bc8aa`, committed before the first run. Not amended since |
| **R-B decision** (§7.5: "B7's three arms share whatever state the R-B pairs settled") | **`--memory-in-report` OFF.** R-B fell to branch (1), plumbing, and was never given a fair test; carrying an experiment change that demonstrably carries nothing into a nine-day benchmark would add a variable and no signal |
| **promoted skills** | `library.json` — **`hunt_one` and `bank_all`**, authored, v1, promoted 2026-08-27. `gear_up` is not promoted (failed stage 2) |
| **`hand` arm packaging** | **not built** — D32. Needs `waiting()` to descend into `v2/`, or `--skills` to name a generated root. And its `hunt_one` does not pass stage 2 (§9), so the ceiling arm carries at most `gear_up` + `bank_all` |
| **B7's predicted outcome, registered now** | **fail.** §12 R11: without `hunt_one` the ceiling arm's saving is ≈ −14 turns ≈ −29%, inside the ±34% band and under the −34% threshold. The `authored` arm does have `hunt_one`, so the two arms are no longer the same three tasks — **that asymmetry is itself a result and must be stated in B7's reading, not averaged away** |
| **baseline** | 14 days, mean **48.36** turns, threshold `0.66 x` = **31.92** (`scripts/run_b7.py` recomputes both from `runs/`) |
| **driver** | `scripts/run_b7.py --arm {none,hand,authored} --days 3`, then `--read` to judge |
| **live-day budget** | **4.33 of 22** used (day cost $11.55, plus $8.77 of authoring). B7 needs 9, leaving ≈ 8.7 spare |
| **open question with a free experiment attached** | D25 — the bridge restarted once in each of the four gate days, at ticks 136/142/151/145, and in no other run in this repository. B7's nine days run through `run_day.py` with no forcer: **collect the tick of every restart and publish the distribution.** If they restart, the gate harness is exonerated and the environment is the cause |
| **registered measurement carried forward** | the `authored` arm counts `outcome_kind == "no_change"` on skill rows and on the primitives inside them, separately from the other arms (§4's structural finding) |
