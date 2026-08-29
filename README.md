# anima-agent

LLM-first agent that plays Ultima Online — the brain on top of the
[`anima-core`](https://github.com/hulryung-uo/anima-client) body. Successor to
[`anima2`](https://github.com/hulryung-uo/anima2) (rule-based), which the model decorated
rather than played: 77% of its 45k lines were profession rules and live gates, and an
Anthropic key was never once provisioned. Here the model *is* the player. There are no
profession rules.

The design, the evidence for it, and every run that has been made are in `docs/` —
`PLAN.md` for why, `PHASE{1,2,3}-IMPL.md` for the specs the code answers to, and
`RUNS.md` for what actually happened, including the parts that failed.

---

## How it is layered

The model decides on the scale of seconds; code acts on the scale of milliseconds. A
tool call blocks until the world resolves it, which is what makes mode-switching
mid-trade structurally impossible.

```
minutes  L3  Reflector · Curriculum · Skill Author      memory files, next task, new skills
             (Claude Agent SDK, worktree sandbox)
              ▲ insights, skills                │ next task
seconds  L2  Cognitive Controller               one conversation per character
             reads a Situation Report → calls ONE tool → gets a structured outcome
              ▲ outcome / interrupted           │ tool call
millis   L1  Skills-as-Tools    bounded FSMs with deadlines, judged by observation
         L0  Reflexes           survive · recover_death · cure · reconnect · stuck
             Watchers           progress · loop · budget · schema
              ▲ observe 200ms                   │ act
         Body  anima-core bridge (schema 31, NDJSON)     unchanged
```

**Tools** (`anima_agent/tools/`), all `strict`, each judging its own success from
observation rather than from a copy of its preconditions held by the model:

| set | tools |
|---|---|
| `v0` | `look` `walk_to` `walk` `say` `use` `popup_request` `popup_select` `pick_up` `drop_into` `drop_at` `wait` |
| `v1` | + `war_mode` `attack` `loot` `equip` `target` `vendor_buy` `vendor_sell` `wait_for_event` |
| `v2` | + `remember` `recall` `set_goal` `goal_done` `wiki_search` `wiki_read` |
| `v3` | + `gump_reply` |

---

## Status

Every phase carries a prediction and a falsification condition written **before** the
runs, in a standalone commit. Failures below are reported as failures.

| Phase | | Result |
|---|---|---|
| **0** — first LLM play | ✅ pass, 2026-08-25 | Mock 3/3, live shard 2/2. Walked to the bank and deposited in 6 turns for $0.05–0.11 a run. Falsification line was 20 turns / $5. |
| **1** — survive and earn | ✅ pass, 2026-08-26 | B1, five live days: `deaths=0` and `banked>0` on all five (1561 / 1940 / **2309** / 1602 / 2218 gold), $2.45–4.02 a day. anima2's best day was 2446, after 15 days of tuning; day 3 here reached 94% of it. |
| **2** — memory, reflection, continuity | ◐ one of three | B5 (observer fixtures) passed 10/12 — but `bare` scored 9/12, so memory is **not** shown to have helped. B4 (continuity) failed 1-of-5, though `set_goal` text survived `SIGKILL` byte-identical, 8/8. B6 (day-2 improvement) came out **underpowered**, not negative. |
| **3** — skill authoring loop | ◔ in progress | The model authored skills that passed the AST check and stage 1 3/3 for $1.17; two of them (`hunt_one`, `bank_all`) then passed the live gates and the fitness kernel and were promoted into `library.json`. B7 has not run: the hand-written ceiling arm lost `hunt_one` to the 150-tick skill cap, and the cap is **not** being widened mid-benchmark. |

Skills are registered by a human typing `scripts/skill_promote.py`, never by the loop
itself — `anima_agent/skills/generated/` is deliberately untracked, so a skill waits
there until someone reviews it.

---

## Getting started

```bash
uv venv && uv pip install -e ".[dev]"
uv run pytest -q          # live tests are excluded by default (-m 'not live')
```

Everything below runs against `MockBody` unless a scenario says otherwise — no shard and
no bridge, only a Claude backend (`--backend claude_sdk`).

```bash
# one episode, one line per tool call
python scripts/run.py --scenario mock_bank --model claude-opus-5 --effort medium --tag m1

# one day, one line per wake
python scripts/run_day.py --scenario mock_day --day-ticks 200 --tag d-m1

# same day again in a fresh world, from the recorded calls — deterministic
python scripts/replay.py <run_dir>
```

A live day needs the ServUO shard and the `anima-core` bridge:

```bash
python scripts/run_day.py --scenario warrior_day --day-ticks 1200 --max-cost-usd 10 --tag b1-d1
```

| variable | what it points at |
|---|---|
| `ANIMA_BRIDGE` | the built `anima-agent` bridge binary (falls back to the sibling repo) |
| `ANIMA_UO_DATA` | UO client data root, for `uomap` |
| `ANIMA_KB_ROOT` | world-KB pages (default `anima_agent/kb/pages`) |
| `ANIMA_WORKTREE_ROOT` | sandbox root for the skill-authoring worktrees (default `/tmp`) |

### The rest of the scripts

| | |
|---|---|
| `classify.py` | applies the pre-registered checklist to a run's `tool_calls.jsonl` before anyone reads it |
| `curriculum.py` | reads finished days and proposes what to author tonight |
| `author_skill.py` | one task, one worktree, up to four iterations |
| `skill_gate.py` | the three-stage ladder: mock → live window vs a `noop` control → fitness kernel |
| `skill_promote.py` | human registration into `library.json` |
| `distill.py` · `memory_audit.py` | training pairs out of a run; who wrote what under `memory/<persona>/` |
| `gate_death.py` · `gate_cure.py` · `gate_reconnect.py` · `gate_compaction.py` | force the states that had never occurred naturally |
| `run_b4.py` · `run_b5.py` · `run_b6.py` · `run_b7.py` | the benchmarks |
| `extract_world_kb.py` · `sync_anima2.py` | pull world facts out of `../servuo`; re-vendor the ten anima2 modules, patched, deterministically |

---

## Layout

```
anima_agent/
  anima2/      vendored from anima2, patched and pinned (contract, IPC, mock body, uomap)
  body/        fast loop, reflexes, activities, sensed state
  obs/         Situation Report — what the model sees each turn
  tools/       v0–v3 tool surface
  controller/  episode and day drivers, resume, budget circuit breaker
  cognition/   L3 reflection
  memory/      the character's memory directory protocol
  kb/          world KB extracted from ServUO source, plus wiki_search/wiki_read
  skills/      DSL, authoring, three-stage verification, library
  gates/       forced-state harnesses
  watchers/    progress · loop · budget · wedge · board
  scenarios/   mock_bank · mock_day · warrior_day · shard_bank · probe
  staging/     shard staging (GM control) for live runs
docs/          PLAN · POC · PHASE1-IMPL · PHASE2-IMPL · PHASE3-IMPL · RUNS
runs/          run directories (untracked)
```

`runs/` and `memory/<persona>/` are run state and are not committed. What a day produced
lives in that day's `meta.json`, and what it *meant* is quoted into `docs/RUNS.md`.

---

## Method

Three rules this repository does not bend, all of them inherited from anima2's audit:

1. **Predictions are committed before the run**, alone, and the falsification condition
   with them. When a result lands inside the noise band it is recorded as
   *indistinguishable*, not as a win.
2. **One fact lives in one place.** No rule/gate pairs — a tool that cannot do something
   says why, and the model holds no copy of its preconditions.
3. **The evaluator is out of the agent's reach**: the fitness kernel reads the world
   through GM commands, and nothing the agent writes can score it.

---

## Related

- [`anima-client`](https://github.com/hulryung-uo/anima-client) — the Rust body this drives
- [`anima2`](https://github.com/hulryung-uo/anima2) — the rule-based predecessor (frozen)
- [`anima`](https://github.com/hulryung-uo/anima) — v1, an AI that mutated agent code
- [`uowiki`](https://github.com/hulryung-uo/uowiki) — the world knowledge base
- [`servuo`](https://github.com/hulryung-uo/servuo) — the shard the runs happen on
