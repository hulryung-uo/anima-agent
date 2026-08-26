"""The world KB's index: patch 12 held, twelve pages are there, and search finds them.

PHASE2-IMPL §10. Three layers, and the split matters:

1. **Patch 12 held.** Asserted against the *installed* module, so it holds on a clone
   with no anima2 checkout anywhere — the same discipline `test_vendored.py` uses, and
   what stops a re-sync from silently dropping the patch. The strong re-derivation
   (`sync_anima2.py --check`) already runs in `test_vendored.py`; it is not repeated.
2. **The pages exist and are shaped right.** Twelve of them, every one carrying
   `sources:`. What those sources SAY is `test_world_kb_facts.py`'s question.
3. **The index and the two tools behave.** Including the regression that is the whole
   reason §4.3 vendored this rather than calling the uowiki MCP server: a `ko/` tree
   under the root must not be indexed.
"""

from __future__ import annotations

import inspect
import json
import time
from pathlib import Path

import pytest
import yaml

from anima_agent.kb import Wiki, wiki as wiki_mod
from anima_agent.kb.tools import (
    EXCERPT_MAX,
    WIKI_READ,
    WIKI_SEARCH,
    WIKI_TOOLS,
    kb,
    set_kb,
)

REPO = Path(__file__).resolve().parents[1]
PAGES = REPO / "anima_agent" / "kb" / "pages"
VENDORED_JSON = REPO / "anima_agent" / "anima2" / "VENDORED.json"

#: §4.2's twelve. Written out rather than counted from the directory: a test that reads
#: the directory it is checking would pass just as happily on eleven.
EXPECTED_SLUGS = {
    "walking-and-what-blocks-a-step",
    "what-you-can-see",
    "ground-that-is-not-ground",
    "bandages-on-this-shard",
    "bestiary/ettin",
    "who-stocks-what",
    "a-vendor-window-shows-part-of-the-stock",
    "resources-come-back",
    "dying-and-coming-back",
    "the-words-the-world-says",
    "your-bank-box-is-not-on-you",
    "logging-back-in",
}


class _Loop:
    """Just enough of a `BodyLoop` for `_recording` — these two tools never touch one.

    `wiki_search`/`wiki_read` reach no body and no world; the only thing they owe the
    loop is the `[last actions]` line every tool leaves (`tools/v0.py::_recording`), and
    `test_a_lookup_shows_up_in_last_actions` is what holds them to it.
    """

    tick_s = 0.1

    def __init__(self) -> None:
        self.actions: list[tuple] = []
        self.sensed = None

    def record_action(self, name, args, kind, head, turn) -> None:
        self.actions.append((name, args, kind, head, turn))


class _Ctx:
    def __init__(self) -> None:
        self.loop = _Loop()


@pytest.fixture
def ctx() -> _Ctx:
    return _Ctx()


@pytest.fixture(autouse=True)
def _clean_singleton():
    """`kb()` memoizes a `Wiki`; a test that repointed it must not leak into the next."""
    set_kb(None)
    yield
    set_kb(None)


def _pages() -> dict[str, dict]:
    """{slug: frontmatter} for every committed page."""
    out = {}
    for path in sorted(PAGES.rglob("*.md")):
        text = path.read_text(encoding="utf-8")
        assert text.startswith("---\n"), f"{path.name}: no frontmatter"
        front = text.split("---\n", 2)[1]
        out[path.relative_to(PAGES).with_suffix("").as_posix()] = yaml.safe_load(front)
    return out


# --- 1. patch 12 held -----------------------------------------------------------------


def test_patch12_is_recorded_in_the_manifest():
    manifest = json.loads(VENDORED_JSON.read_text(encoding="utf-8"))
    patch = next(p for p in manifest["patches"] if p["id"] == 12)
    assert patch["files"] == ["kb/wiki.py", "kb/_textindex.py", "kb/circuit_breaker.py"]
    assert manifest["kb_files"] == ["_textindex.py", "circuit_breaker.py", "wiki.py"]
    assert manifest["kb_source"] == "anima_agent/kb"


def test_patch12_the_root_is_ours_and_the_env_var_is_ours():
    """`ANIMA2_WIKI_ROOT` pointing this at a 2,412-page checkout would change what every
    run retrieves without changing a single line of our code (§4.4a)."""
    assert wiki_mod._DEFAULT_ROOT == PAGES
    source = inspect.getsource(Wiki.__init__)
    assert 'os.environ.get("ANIMA_KB_ROOT")' in source
    assert 'os.environ.get("ANIMA2_WIKI_ROOT")' not in source


def test_patch12_the_env_var_actually_wins(monkeypatch, tmp_path):
    monkeypatch.setenv("ANIMA_KB_ROOT", str(tmp_path))
    assert Wiki().root == tmp_path


def test_patch12_no_git_path_survived():
    """§4.3 reason 2. Vendoring `file_report` and never calling it would leave a `git`
    subprocess one typo away from a live day, so it is gone, not unused."""
    source = Path(wiki_mod.__file__).read_text(encoding="utf-8")
    assert not hasattr(Wiki, "file_report")
    for name in ("def file_report", "subprocess", "repo_root", "hashlib.", "CircuitBreaker"):
        assert name not in source, f"patch 12 left {name!r} in kb/wiki.py"
    params = inspect.signature(Wiki.__init__).parameters
    assert list(params) == ["self", "root"]


def test_patch12_the_read_only_half_is_all_there():
    """The parts §4.4 keeps: the excluded dirs, and the slug helpers §1.3's lessons use."""
    assert wiki_mod._EXCLUDED_TOP_DIRS == frozenset({"ja", "ko", "templates", "essays"})
    assert wiki_mod._slugify("The banker's ray is walkable only going south") == (
        "the-bankers-ray-is-walkable-only")
    assert callable(wiki_mod._unique_path)
    assert callable(Wiki._resolve_page)


def test_patch12_brought_the_shared_scoring_across():
    """§4.3: `recall` and `wiki_search` score through one `_textindex`, not two."""
    from anima_agent.kb import _textindex

    assert _textindex._stem("miners") == "min"
    assert _textindex.score_terms(["min"], _textindex.weighted_terms(("mining", 30))) > 0


# --- 2. the pages ---------------------------------------------------------------------


def test_there_are_exactly_twelve_pages_and_they_are_the_twelve():
    assert set(_pages()) == EXPECTED_SLUGS


@pytest.mark.parametrize("slug", sorted(EXPECTED_SLUGS))
def test_every_page_carries_sources_and_says_it_is_generated(slug):
    """§4.1: a page can be wrong, and the answer to a wrong page is to re-read its
    sources. A page with none is a constant with extra steps."""
    front = _pages()[slug]
    assert front["generated"] is True
    assert front["status"] in {"source-verified", "field-verified"}
    assert front["sources"], f"{slug} has no sources"
    for source in front["sources"]:
        assert source.startswith(("servuo: ", "anima2: ")), source
    assert front["title"] and front["description"]
    assert str(front["last_verified"])


def test_not_every_page_claims_the_servuo_source_it_does_not_have():
    """§13 C7. If all twelve said `source-verified`, that would be the first lie in the
    tree: two of them are anima2's live measurements and cite no ServUO line."""
    pages = _pages()
    field = {s for s, f in pages.items() if f["status"] == "field-verified"}
    assert field == {"ground-that-is-not-ground",
                     "a-vendor-window-shows-part-of-the-stock"}
    for slug in field:
        assert any(s.startswith("anima2: ") for s in pages[slug]["sources"])
    vendor = pages["a-vendor-window-shows-part-of-the-stock"]["sources"]
    assert not any(s.startswith("servuo: ") for s in vendor)


def test_every_servuo_source_names_a_line():
    """A citation without a line is what `Mobile.cs:6754-6758` was allowed to become
    (§13 C1). Every one of these was located by regex, so every one has a line."""
    for slug, front in _pages().items():
        for source in front["sources"]:
            if source.startswith("servuo: "):
                assert source.rsplit(":", 1)[-1].isdigit(), f"{slug}: {source}"


# --- 3. the index and the two tools ---------------------------------------------------


def test_the_index_builds_in_well_under_200ms():
    """§11's completion bar. Twelve files, so the real margin is two orders of
    magnitude — the number is here to catch the day somebody points the root at a
    2,412-page tree and the day loop starts paying for it."""
    index = Wiki()
    start = time.perf_counter()
    pages, terms = index._ensure_index()
    elapsed_ms = (time.perf_counter() - start) * 1000
    assert len(pages) == len(terms) == len(EXPECTED_SLUGS)
    assert elapsed_ms < 200, f"index build took {elapsed_ms:.0f}ms"


def test_the_index_is_built_once_however_many_queries():
    index = Wiki()
    index.search("step")
    after_first = index.files_read
    for query in ("bandage", "ettin", "bank", "healer"):
        index.search(query)
    assert index.files_read == after_first == len(EXPECTED_SLUGS)


def test_search_for_step_ranks_the_walking_page_first():
    assert kb().search("step", 3)[0].slug == "walking-and-what-blocks-a-step"


@pytest.mark.parametrize("query,slug", [
    ("bandage slips", "bandages-on-this-shard"),
    ("ettin", "bestiary/ettin"),
    ("line of sight", "what-you-can-see"),
    ("bank box gold", "your-bank-box-is-not-on-you"),
    ("ore respawn", "resources-come-back"),
    ("resurrection healer", "dying-and-coming-back"),
])
def test_the_queries_a_stuck_day_would_actually_issue(query, slug):
    """Not a ranking benchmark — a floor. Each of these is a question B5 expects the
    model to ask, and a top-3 that does not contain the answer makes the page useless
    however good the page is."""
    assert slug in [p.slug for p in kb().search(query, 3)]


def test_a_ko_tree_under_the_root_is_never_indexed(tmp_path):
    """§4.3 reason 3 and §4.4c, as a regression rather than a promise. The uowiki MCP
    server's search does not exclude `ja/`/`ko/`, so an English query there can come
    back Korean; this index excludes them, and our tree having none today is exactly
    why the guard has to be tested with a planted one."""
    (tmp_path / "ko").mkdir()
    (tmp_path / "ja").mkdir()
    for locale in ("ko", "ja"):
        (tmp_path / locale / "walking.md").write_text(
            f'---\ntitle: "걷기 {locale}"\n---\nstep step step step step\n', encoding="utf-8")
    (tmp_path / "walking.md").write_text(
        '---\ntitle: "Walking"\n---\nstep\n', encoding="utf-8")

    index = Wiki(tmp_path)
    hits = index.search("step", 5)
    assert [p.slug for p in hits] == ["walking"]
    assert index.files_read == 1


def test_a_missing_root_is_empty_results_and_not_an_exception(tmp_path):
    index = Wiki(tmp_path / "nope")
    assert index.available is False
    assert index.search("step") == []


def test_the_two_tools_are_the_two_and_they_are_read_only():
    assert WIKI_TOOLS == (WIKI_SEARCH, WIKI_READ)
    for spec in WIKI_TOOLS:
        assert spec.read_only is True
        assert spec.input_schema["additionalProperties"] is False
        assert set(spec.input_schema["required"]) == set(spec.input_schema["properties"])


def test_wiki_search_answers_with_slugs_a_wiki_read_can_take(ctx):
    result = WIKI_SEARCH.run(ctx, {"query": "step", "k": 2})
    assert result.ok and result.outcome.kind == "done"
    assert result.text.startswith("2 pages:")
    for slug in result.data["slugs"]:
        assert WIKI_READ.run(ctx, {"page": slug}).outcome.kind == "done"


def test_wiki_search_excerpts_are_bounded(ctx):
    result = WIKI_SEARCH.run(ctx, {"query": "bandage", "k": 5})
    for line in result.text.splitlines()[1:]:
        assert len(line.split(": ", 1)[-1]) <= EXCERPT_MAX + 1  # +1 for the ellipsis


def test_wiki_search_that_matches_nothing_says_what_the_shelf_is(ctx):
    """A bare "no results" is indistinguishable from "this shard has no such rule", and
    it is not that."""
    result = WIKI_SEARCH.run(ctx, {"query": "zzzqqq", "k": None})
    assert result.data["hits"] == 0
    assert "zzzqqq" in result.text
    assert "walking" in result.text


def test_wiki_read_returns_the_whole_file_sources_included(ctx):
    result = WIKI_READ.run(ctx, {"page": "bestiary/ettin"})
    assert result.data["truncated"] is False
    assert "sources:" in result.text
    assert "Scripts/Mobiles/Normal/Ettin.cs:" in result.text
    assert "82" in result.text and "99" in result.text


def test_wiki_read_refuses_a_slug_it_does_not_have(ctx):
    result = WIKI_READ.run(ctx, {"page": "combat/parry"})
    assert result.ok and result.outcome.kind == "refused"
    assert result.text == 'refused: no page "combat/parry" — wiki_search first'


@pytest.mark.parametrize("slug", ["../../../etc/passwd", "/etc/passwd", "../wiki"])
def test_wiki_read_cannot_be_walked_out_of_the_pages_directory(ctx, slug):
    """The argument comes from the model. Membership in the index — not string
    scrubbing — is what keeps it inside the tree."""
    result = WIKI_READ.run(ctx, {"page": slug})
    assert result.outcome.kind == "refused"


def test_set_kb_points_both_tools_at_another_tree(ctx, tmp_path):
    (tmp_path / "made-up.md").write_text(
        '---\ntitle: "Made up"\n---\nnothing real here\n', encoding="utf-8")
    set_kb(Wiki(tmp_path))
    assert WIKI_SEARCH.run(ctx, {"query": "made up", "k": None}).data["slugs"] == ["made-up"]
    assert WIKI_READ.run(ctx, {"page": "bestiary/ettin"}).outcome.kind == "refused"


def test_a_lookup_shows_up_in_last_actions(ctx):
    """§5 puts the history at the tool level. A lookup the model made and a lookup it
    did not make have to be distinguishable in the transcript — that row is the whole
    evidentiary point of §4.1, and `memory.jsonl` gets it from here."""
    WIKI_SEARCH.run(ctx, {"query": "step", "k": None})
    WIKI_READ.run(ctx, {"page": "walking-and-what-blocks-a-step"})
    names = [a[0] for a in ctx.loop.actions]
    assert names == ["wiki_search", "wiki_read"]
    assert ctx.loop.actions[0][2] == "done"
    # `_recording` keeps only the first line: the head of a search is its count.
    assert ctx.loop.actions[0][3] == "3 pages:"
    assert ctx.loop.actions[1][1] == {"page": "walking-and-what-blocks-a-step"}
