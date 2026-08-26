"""foundry — the ruler, not the agent (PHASE3-IMPL §4.3, PLAN §3.1-8).

**Hand-written**, unlike everything else in this package: `scripts/sync_anima2.py`'s
patch 13 generates `uoconst.py`, `trajectory.py`, `fitness.py` and `eval.py` from
anima2's own `foundry/`, and this file is the one that says what the package is FOR in
this repo's terms. The same arrangement `anima_agent/anima2/__init__.py` has, for the
same reason: a generated `__init__` would carry anima2's module map instead of ours.

PLAN §3.1-8, verbatim: "평가기는 에이전트가 못 건드린다: GM `[Get`으로 읽는 fitness 커널,
held-out 재평가, 실행 전 예측 기록." This package is the first clause. It is the third
and last stage of §4's verification ladder — the one that scores a skill on a number
**the thing being scored has no write path to**.

**Nothing under `anima_agent/` imports this package.** Not `skills/`, not `cognition/`,
not `memory/`. The one importer is `scripts/skill_gate.py`, which is the harness, and
`tests/test_kernel_guard.py` makes that a mechanical AST-checked invariant rather than
a convention — our port of anima2's `tests/test_foundry_import_guard.py`, whose reason
is written in the package this one was vendored from: the agent's own learning code
must never be able to reach its own scorer.

Two layers of inviolability, and they fail differently on purpose (§4.3):

1. **The import guard** is static and total. It cannot be satisfied at runtime by an
   agent that has already been given `Bash`, which is why it is a property of the tree
   and checked by a test rather than by an assertion.
2. **`eval.assert_kernel_clean`** is dynamic and runs immediately before a promotion is
   scored. If this tree has one uncommitted line, the harness refuses to score. PLAN §8
   is the reason it is structural rather than an instruction: DGM erased its own
   detection markers **having been told not to**.

What is here, and what deliberately is not:

- `fitness.py` — the locked weights (`W_SKILL`/`W_WORTH`/`W_PRODUCE`/`GOLD_NORM`),
  vendored VERBATIM. They are "facts of the ruler, not of the agent" (v1's own words,
  carried through anima2 into this file), and re-deriving them at vendoring time would
  be this project editing its own scorer before the first score.
- `trajectory.py` — the recorder, with its signal source swapped to our
  `SensedSnapshot`/`SensedBody` and **its delta rules untouched** (§12 R2). Those
  comments are the documentation of a reward-hacking failure this project has already
  suffered twice: v1's pick-up/drop loop minting produce score from one ore pile
  (`GATHERING|0` jumping 9 → 106 → 262), and anima2's pickaxe-less variant showing a
  `produce_term` of 610–630 that was entirely a fresh account's starting gold.
- `uoconst.py` — the UO facts fitness depends on, verbatim.
- `eval.py` — cut down to `KernelTamperedError` + `assert_kernel_clean`.
- `archive.py`, `evolve.py`, `descriptor.py`, `life_eval.py` — **not here.** Evolution
  is Phase 5, and vendoring code nothing calls would oblige `sync_anima2.py --check` to
  guard it forever (§4.3's own reason, kept as written).

The scoring rule §4.3 settles, restated because it is the part a reader will look for:
a skill's fitness is **not** compared against a threshold. It is compared against the
fitness of a do-nothing control (`def noop(): return {}`) measured over the same
window, and it has to win. anima2 is why — an absolute floor is exactly what its
starting gold cleared without doing any work at all.
"""

from __future__ import annotations
