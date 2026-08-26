"""The keyword index `recall` and the wake's top-k both read (§1.4, §5.2).

Three corpora and one scorer. A lesson is a file (`slug` weighted like a title, body
like a body); a place or a person is one LINE of `places.md`/`people.md`, indexed on
its own, because §1.3 made those files "one line one fact" precisely so that a hit
could be a fact rather than a four-kilobyte file.

**The journal is not here and cannot be added.** §1.4: a day's journal is 16 KB of
everything that happened, and a top-k that could reach it would fill with it — at
which point "memory" is a transcript again, which PLAN §3.1-4 spent its argument
refusing. `search` walks three explicit paths; there is no directory scan that a new
file could quietly join.

The scoring itself is anima2's `_textindex` (`weighted_terms` + `score_terms`), which
P2-B vendors as patch 12, and this module must never grow its own. §11's contract said
the memory index would carry a temporary copy until patch 12 landed and then swap it in
one line; patch 12 landed, so the import below is that line and the copy is gone. Two
indexes scoring the same words differently is the one thing §1.4's "they are different
shelves" must not be allowed to mean.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from ..kb._textindex import _terms, score_terms, weighted_terms
from . import frontmatter as fm_mod

#: What a hit shows of a lesson body or a fact line (§1.4: "본문(≤200자)").
EXCERPT_MAX = 200

#: `_textindex`'s field weights, chosen the way `wiki.py` chose its own: a slug is six
#: words the writer picked out of the sentence, so it is a title and gets a title's
#: weight. A place line has no title at all and is indexed once, at body weight — which
#: is why a one-word query like "bank" ranks a lesson ABOUT banking above the line that
#: merely records where the bank is, and that is the right way round for `recall`.
SLUG_WEIGHT = 30
BODY_WEIGHT = 1
EVIDENCE_WEIGHT = 2


@dataclass(frozen=True)
class Hit:
    """One thing you wrote. `path` is relative to `memory/<persona>/` (§1.4)."""

    path: str
    text: str
    kind: str = "lesson"
    score: int = 0
    author: str = ""
    tick: int = 0

    def excerpt(self, limit: int = EXCERPT_MAX) -> str:
        return _clip(self.text, limit)

    def line(self, limit: int = EXCERPT_MAX) -> str:
        """`<text> — <path>`, which is what `[you wrote]` renders (§5.2)."""
        return f"{self.excerpt(limit)} — {self.path}"


def _clip(text: str, limit: int) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[: max(0, limit - 1)].rstrip() + "…"


def _fact_lines(path: Path, kind: str) -> list[Hit]:
    """`places.md`/`people.md` -> one candidate per non-blank, non-heading line."""
    if not path.exists():
        return []
    out: list[Hit] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        out.append(Hit(path=path.name, text=stripped, kind=kind))
    return out


def _lessons(directory: Path) -> list[Hit]:
    """Every parseable lesson file. An unparseable one is skipped, not raised at.

    A file somebody hand-edited badly must not make `recall` fail — the model would
    read a `body_error` for a mistake it did not make, and §7's rule is that only the
    harness breaking is an error.
    """
    if not directory.is_dir():
        return []
    out: list[Hit] = []
    for path in sorted(directory.glob("*.md")):
        try:
            fm, body = fm_mod.parse(path.read_text(encoding="utf-8"))
        except (OSError, fm_mod.FrontmatterError):
            continue
        out.append(Hit(path=f"lessons/{path.name}", text=body, kind="lesson",
                       author=fm.author, tick=fm.tick))
    return out


def candidates(root: Path) -> list[Hit]:
    """The whole searchable corpus, in one list. Three paths, no directory walk."""
    return (
        _lessons(root / "lessons")
        + _fact_lines(root / "places.md", "place")
        + _fact_lines(root / "people.md", "person")
    )


def _counts(hit: Hit):
    slug = hit.path.rsplit("/", 1)[-1].removesuffix(".md").replace("-", " ")
    if hit.kind != "lesson":
        return weighted_terms((hit.text, BODY_WEIGHT))
    return weighted_terms((slug, SLUG_WEIGHT), (hit.text, BODY_WEIGHT))


def search(root: Path, query: str, k: int = 3) -> list[Hit]:
    """The top `k`, best first. A score of 0 is excluded, never merely ranked low.

    An empty query is not an error and not everything: it is "the most recent things
    you wrote", which is what §2.3 asks for when reflection wants the last eight
    lessons without having a subject in mind. Recency is `tick` for a lesson and file
    order for a fact line — both are the order they were written in.
    """
    pool = candidates(root)
    if not str(query or "").strip():
        recent = [h for h in pool if h.kind == "lesson"]
        recent.sort(key=lambda h: h.tick, reverse=True)
        return recent[:k]
    terms = _terms(query)
    if not terms:
        return []
    scored: list[Hit] = []
    for hit in pool:
        score = score_terms(terms, _counts(hit))
        if score > 0:
            scored.append(Hit(path=hit.path, text=hit.text, kind=hit.kind, score=score,
                              author=hit.author, tick=hit.tick))
    scored.sort(key=lambda h: (-h.score, h.path))
    return scored[:k]
