"""`wiki_search` and `wiki_read` — the two verbs that reach the world KB (§1.4, §4).

PHASE2-IMPL §4.3 settled where these read from and it was not the obvious place. The
`../uowiki` MCP server exists, has six tools, and already holds one of our twelve pages
— and it is not what these call. Four reasons, and the first is the one that decides:
the session's initialisation assertion (`llm/claude_sdk.py:627-647`) requires the tool
set to be exactly ours with exactly one connected server, and that assertion is the
only thing that has kept every run since the PoC comparable. A second server widens it.
The other three: the server's write tools `git commit`, its search re-reads 2,412 pages
per query, and it does not exclude `ja/`/`ko/` — so an English query can come back
Korean.

So these read a local index over twelve files (`anima_agent/kb/pages/`), built by
anima2's `wiki.py` vendored read-only as patch 12. The build is milliseconds and the
scoring is the same `_textindex` `recall` uses, which is the point: a ranking decided in
two places is a ranking that will disagree in one of them.

**Neither tool judges anything.** They return what a page says; whether to believe it,
and whether it applies here, is the model's. That is §4.1's whole argument — a world
fact inside a tool is a fact you can never ask whether the model knew, because the code
knew instead. These leave a row in `memory.jsonl` saying it went and looked, and that
row is the evidence either way.
"""

from __future__ import annotations

import threading

from ..body.protocols import Outcome
from ..tools.spec import ToolCtx, ToolResult, ToolSpec
from ..tools.v0 import _opt, _recording, _schema
from .wiki import Wiki, WikiPage

__all__ = ["WIKI_READ", "WIKI_SEARCH", "WIKI_TOOLS", "kb", "set_kb"]

#: `k` bounds, shared with `recall` (§1.4) so the two shelves answer in the same shape.
SEARCH_K_MIN = 1
SEARCH_K_MAX = 5
SEARCH_K_DEFAULT = 3
QUERY_MAX = 120

#: Per-hit excerpt in a search result (§1.4: "page-per title, status, 280-char excerpt").
EXCERPT_MAX = 280

#: `wiki_read`'s cap (§1.4). No page is near it today — the largest is about 3 KB — and
#: that is the reason to state it anyway: the day somebody adds a long page, the cap
#: should already be the thing that trims it rather than a context window.
READ_MAX = 8192

_lock = threading.Lock()
_kb: Wiki | None = None


def kb() -> Wiki:
    """The process's index over `anima_agent/kb/pages/`, built at most once.

    A module singleton and not a field on `ToolCtx`: `ToolCtx` is the seam between a
    tool and the *body*, and this index is neither in the body nor in the world. It is
    read-only and thread-safe (`Wiki._ensure_index` double-checks under its own lock),
    so sharing one is free, and building it per call would re-read twelve files for
    every query the model makes.
    """
    global _kb
    with _lock:
        if _kb is None:
            _kb = Wiki()
        return _kb


def set_kb(wiki: Wiki | None) -> None:
    """Point the tools at another index, or (with `None`) drop the built one.

    Tests use it; so would a run that wanted to read a different page tree. Not an
    env var, because `ANIMA_KB_ROOT` already is one and two knobs for one thing is how
    a fixture ends up disagreeing with the run it is supposed to model (§D7).
    """
    global _kb
    with _lock:
        _kb = wiki


def _done(text: str, data: dict | None = None) -> ToolResult:
    return ToolResult(ok=True, text=text, outcome=Outcome("done", text),
                      data=dict(data or {}))


def _refused(text: str) -> ToolResult:
    # `refused` and `ok=True`: the world said no, the harness did not break (§7).
    return ToolResult(ok=True, text=text, outcome=Outcome("refused", text))


def _label(page: WikiPage) -> str:
    """`slug — "Title" (status)`. The slug leads because it is what `wiki_read` takes.

    A result the model cannot act on without guessing an argument is a result that
    costs a turn to use, and "Walking and what blocks a step" is not the slug.
    """
    status = f" ({page.status})" if page.status else ""
    return f'{page.slug} — "{page.title}"{status}'


# --- wiki_search ---------------------------------------------------------------------

def _wiki_search(ctx: ToolCtx, args: dict) -> ToolResult:
    query = str(args["query"])
    k = _opt(args, "k")
    k = SEARCH_K_DEFAULT if k is None else max(SEARCH_K_MIN, min(SEARCH_K_MAX, int(k)))
    index = kb()
    hits = index.search(query, k)
    if not hits:
        # Says what the shelf IS, because an empty result is otherwise indistinguishable
        # from "this shard has no such rule" — and it is not that.
        return _done(
            f'nothing in the world notes matches "{query}" — they cover walking, '
            "seeing, bandages, vendors, dying, banking and the words the server says",
            {"hits": 0})
    head = f"{len(hits)} page{'s' if len(hits) != 1 else ''}:"
    body = "\n".join(f"  {_label(p)}: {index.excerpt(p, EXCERPT_MAX)}" for p in hits)
    return _done(f"{head}\n{body}", {"hits": len(hits), "slugs": [p.slug for p in hits]})


WIKI_SEARCH = ToolSpec(
    name="wiki_search",
    description=(
        "Look something up about how this world works — not what you remember, what the "
        "shard actually does. These are notes taken from the server's own source: how "
        "far you can step up, how far you can see, what a bandage does here, what a "
        "vendor might not be stocking, what happens when you die, why gold you banked "
        "stops showing on you. Search it BEFORE betting a day on a mechanic, and again "
        "when something refuses you for a reason you cannot explain. You get back the "
        "closest few with a slug to read in full. `k` is how many, 1 to 5."
    ),
    input_schema=_schema({
        "query": {"type": "string", "maxLength": QUERY_MAX},
        "k": {"anyOf": [{"type": "integer", "minimum": SEARCH_K_MIN,
                         "maximum": SEARCH_K_MAX}, {"type": "null"}],
              "description": f"null means {SEARCH_K_DEFAULT}"},
    }),
    run=_recording("wiki_search", _wiki_search),
    read_only=True,
)


# --- wiki_read -----------------------------------------------------------------------

def _wiki_read(ctx: ToolCtx, args: dict) -> ToolResult:
    slug = str(args["page"]).strip().strip("/")
    index = kb()
    pages, _terms = index._ensure_index()
    page = next((p for p in pages if p.slug == slug), None)
    if page is None:
        return _refused(f'refused: no page "{slug}" — wiki_search first')
    path = index._resolve_page(page.slug)
    if path is None:  # pragma: no cover - the slug came out of the index that read it
        return _refused(f'refused: no page "{slug}" — wiki_search first')

    # The WHOLE file, frontmatter and all. The frontmatter is where `sources:` and
    # `status:` live, and §4.1's answer to "these notes can be wrong" is that you can
    # go and read what the note was reading — which needs the citations to be IN the
    # answer, not behind it. `WikiPage.body` has them stripped; the file does not.
    # Membership in the index is also what keeps a `../` out of a slug: nothing that is
    # not a page this index built can reach the filesystem here.
    text = path.read_text(encoding="utf-8", errors="replace").strip()
    truncated = len(text) > READ_MAX
    if truncated:
        text = text[:READ_MAX].rstrip() + "\n… (page continues; it is longer than I show)"
    return _done(text, {"slug": page.slug, "status": page.status, "truncated": truncated})


WIKI_READ = ToolSpec(
    name="wiki_read",
    description=(
        "Read one of the world notes in full, by the slug `wiki_search` gave you. Every "
        "page ends up citing the server file and line it came from, so if a note and "
        "what you just saw disagree, you can see exactly what the note was reading — "
        "and a note that disagrees with the world is the note that is wrong."
    ),
    input_schema=_schema({
        "page": {"type": "string", "maxLength": QUERY_MAX,
                 "description": "the slug from a wiki_search result, e.g. bestiary/ettin"},
    }),
    run=_recording("wiki_read", _wiki_read),
    read_only=True,
)


#: The two P2-B owns. `tools/v2.py` imports this name; the tuple is the contract.
WIKI_TOOLS: tuple[ToolSpec, ...] = (WIKI_SEARCH, WIKI_READ)
