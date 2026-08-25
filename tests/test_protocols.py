"""The two vocabularies every layer agrees on.

`Outcome.kind` is read by three things that never see each other: the tool result text,
`RunLogger`'s `outcome_kind` column, and `scripts/classify.py`'s checklist. A verb added
in `tools/v1.py` whose kind is missing from `OUTCOME_KINDS` still runs — it just becomes
invisible to the classifier, which is exactly the "the log cannot say what happened"
failure the run method exists to prevent. These tests lock the list against the code that
emits it.
"""

from __future__ import annotations

import re
from pathlib import Path

from anima_agent.body.protocols import OUTCOME_KINDS

SOURCES = (
    Path("anima_agent/body/activities.py"),
    Path("anima_agent/tools/v0.py"),
    Path("anima_agent/tools/v1.py"),
)


def _emitted_kinds() -> set[str]:
    """Every literal handed to `Outcome(kind=...)` or `Outcome("...")` in the tool layer."""
    kinds: set[str] = set()
    for path in SOURCES:
        text = path.read_text()
        kinds |= set(re.findall(r'Outcome\(\s*kind\s*=\s*"([a-z_]+)"', text))
        kinds |= set(re.findall(r'Outcome\(\s*"([a-z_]+)"', text))
    return kinds


def test_every_kind_the_tools_emit_is_in_the_vocabulary():
    emitted = _emitted_kinds()
    assert emitted, "found no Outcome literals — the regex or the layout moved"
    assert emitted <= OUTCOME_KINDS, f"emitted but undeclared: {sorted(emitted - OUTCOME_KINDS)}"


def test_the_phase_1_verbs_are_declared():
    assert {"killed", "no_offer"} <= OUTCOME_KINDS
