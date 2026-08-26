"""The six lines above a lesson, and the one field the model may never write.

§1.3 is the structural answer to anima2 audit item 8: `LLMReflection._fall_back`
(`../anima2/anima2/cognition.py:697-703`) counted its fallbacks and printed them, but
the insight it wrote carried no author, so asking "did the model write this, or did a
heuristic?" months later meant diffing prose against a template
(`../anima2/docs/AUDIT-2026-07-29.md:119-121`). Here the answer is the second line of
the file.

**`author` is stamped by the harness.** `remember` passes `model`, `Reflector` passes
`reflect`, its fallback passes `reflect-fallback`, staging passes `harness` — and
`parse`/`render` never take it from anywhere a model's text could reach. A `text`
argument that happens to contain `author: reflect` becomes a body line, because the
body is written after the fence and a fence is emitted exactly once.

Deliberately not YAML. A YAML parser would accept aliases, anchors, multi-line block
scalars and type coercion, all of which turn "what is in this file" into a question
about a library version; six known keys and one value per line is the whole grammar,
and anything that does not parse is reported rather than guessed at.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

FENCE = "---"

#: The only authors that exist. §2.5 (1) counts files by this field, so a fifth value
#: appearing would be a silent hole in that count rather than a new category.
AUTHORS = ("model", "reflect", "reflect-fallback", "harness")

#: Written in this order, always — a file diff between two days should show what
#: changed, not that the keys moved.
KEYS = ("author", "model", "session", "run", "tick", "evidence")


class FrontmatterError(ValueError):
    """A lesson file that does not parse. Never raised at a model; see §2.5."""


@dataclass(frozen=True)
class Frontmatter:
    """The stamped half of a lesson. Every field is a fact about the WRITING."""

    author: str = "model"
    model: str = ""
    session: str = ""
    run: str = ""
    tick: int = 0
    evidence: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "author": self.author, "model": self.model, "session": self.session,
            "run": self.run, "tick": self.tick, "evidence": self.evidence,
        }


def _quote(value: str) -> str:
    """Values ride on one line, so a newline or a `"` has to be spelled out."""
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    escaped = escaped.replace("\n", "\\n").replace("\r", "")
    return f'"{escaped}"'


def _unquote(raw: str) -> str:
    raw = raw.strip()
    if len(raw) >= 2 and raw[0] == '"' and raw[-1] == '"':
        body = raw[1:-1]
        out, i = [], 0
        while i < len(body):
            ch = body[i]
            if ch == "\\" and i + 1 < len(body):
                nxt = body[i + 1]
                out.append({"n": "\n", '"': '"', "\\": "\\"}.get(nxt, nxt))
                i += 2
                continue
            out.append(ch)
            i += 1
        return "".join(out)
    return raw


def render(fm: Frontmatter, body: str) -> str:
    """`---` + the six keys + `---` + one line of body, with a trailing newline.

    `author` is written from `fm` and `fm` is built by the store, which is the whole
    of §1.3's guarantee. Nothing in `body` can add a key: the closing fence is emitted
    before the body and a parser stops at the first one.
    """
    if fm.author not in AUTHORS:
        raise FrontmatterError(f"author must be one of {AUTHORS}, not {fm.author!r}")
    lines = [FENCE]
    for key in KEYS:
        value = getattr(fm, key)
        lines.append(f"{key}: {value}" if key == "tick" else f"{key}: {_quote(str(value))}")
    lines.append(FENCE)
    lines.append(one_line(body))
    return "\n".join(lines) + "\n"


def parse(text: str) -> tuple[Frontmatter, str]:
    """`(frontmatter, body)`. Raises `FrontmatterError` on a file without a fence."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != FENCE:
        raise FrontmatterError("no frontmatter fence")
    fields: dict[str, Any] = {}
    for i, line in enumerate(lines[1:], start=1):
        if line.strip() == FENCE:
            body = "\n".join(lines[i + 1:]).strip()
            fm = Frontmatter(
                author=str(fields.get("author", "model")),
                model=str(fields.get("model", "")),
                session=str(fields.get("session", "")),
                run=str(fields.get("run", "")),
                tick=_int(fields.get("tick", 0)),
                evidence=str(fields.get("evidence", "")),
            )
            return fm, body
        key, sep, raw = line.partition(":")
        if not sep:
            continue
        key = key.strip()
        if key in KEYS:
            fields[key] = _unquote(raw)
    raise FrontmatterError("frontmatter never closed")


def _int(value: Any) -> int:
    try:
        return int(str(value).strip().strip('"'))
    except (TypeError, ValueError):
        return 0


def one_line(text: str) -> str:
    """§1.3's "one sentence": newlines collapse to spaces rather than being refused.

    A refusal here would be a rule about prose shape, and the model has no way to know
    it before it writes. Collapsing is lossless for anything a lesson can be, and the
    600-byte cap already does the arguing about length.
    """
    return " ".join(str(text or "").split())
