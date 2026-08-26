"""The AST check: thirty forbidden things, each refused by NAME (§2.3, §10, §11 P3-B).

The completion criterion is not "these are rejected". It is that **every rejection
carries the name of the rule it broke**, because the reader is the authoring agent and
§3.3's repair loop is iterative prompting: it gets the sentence, edits the source, and
tries again. A rejection that says "invalid" teaches it nothing, and §3.4 counts
REPEATS OF A RULE NAME to decide that the DSL, and not the model, is what failed.

So `_rejects` asserts three things at once for all thirty: the check said no, it named
a rule that is in `RULES`, and the rule's name is inside the sentence a model reads.
"""

from __future__ import annotations

import pytest

from anima_agent.skills import RULES, check
from anima_agent.skills.runtime import (
    SKILL_CALL_CAP,
    SKILL_DEPTH_MAX,
    SKILL_SOURCE_MAX,
    SKILL_STATEMENT_MAX,
)
from anima_agent.skills.spec import SkillArg, SkillMeta


def wrap(body: str, name: str = "s", args: str = "") -> str:
    """One function, so that what a case is testing is the line inside it."""
    return f"def {name}({args}):\n" + "\n".join(f"    {ln}" for ln in body.splitlines())


def _rejects(source: str, rule: str | None = None, meta=None):
    result = check(source, meta)
    assert not result.ok, f"accepted:\n{source}"
    assert result.rule in RULES, f"unknown rule {result.rule!r}"
    assert result.rule in result.sentence, (
        f"the sentence does not name the rule: {result.sentence!r}")
    if rule is not None:
        assert result.rule == rule, f"{result.rule} != {rule}: {result.sentence}"
    return result


# =====================================================================================
# §10's thirty. Fifteen banned NODES and fifteen banned NAMES.
# =====================================================================================

BANNED_NODE_CASES: tuple[tuple[str, str, str], ...] = (
    ("import", "no-import", "import os\ndef s():\n    return {}"),
    ("from-import", "no-import", "from os import path\ndef s():\n    return {}"),
    ("class", "no-class", "class C:\n    pass\ndef s():\n    return {}"),
    ("lambda", "no-lambda", wrap("f = lambda x: x\nreturn {}")),
    ("with", "no-with", wrap("with me() as m:\n    pass\nreturn {}")),
    ("try", "no-try", wrap("try:\n    x = 1\nexcept Exception:\n    x = 2\nreturn {}")),
    ("raise", "no-raise", wrap("raise ValueError('no')")),
    ("assert", "no-assert", wrap("assert me()\nreturn {}")),
    ("del", "no-delete", wrap("x = 1\ndel x\nreturn {}")),
    ("global", "no-global", wrap("global x\nreturn {}")),
    ("yield", "no-yield", wrap("yield 1")),
    ("await", "no-await", "async def s():\n    x = await me()\n    return {}"),
    ("walrus", "no-walrus", wrap("if (n := len(pack())) > 0:\n    return {}\nreturn {}")),
    ("starred", "no-starred", wrap("x = [1, 2]\ny = [*x]\nreturn {}")),
    ("nonlocal", "no-nonlocal", wrap("nonlocal x\nreturn {}")),
)

BANNED_NAME_CASES: tuple[tuple[str, str, str], ...] = (
    ("eval", "banned-name", wrap("x = eval('1')\nreturn {}")),
    ("exec", "banned-name", wrap("exec('x = 1')\nreturn {}")),
    ("compile", "banned-name", wrap("c = compile('1', 'x', 'eval')\nreturn {}")),
    ("__import__", "dunder-name", wrap("m = __import__('os')\nreturn {}")),
    ("open", "banned-name", wrap("f = open('/etc/passwd')\nreturn {}")),
    ("getattr", "banned-name", wrap("x = getattr(me(), 'kind')\nreturn {}")),
    ("setattr", "banned-name", wrap("setattr(me(), 'hp', 0)\nreturn {}")),
    ("globals", "banned-name", wrap("g = globals()\nreturn {}")),
    ("locals", "banned-name", wrap("g = locals()\nreturn {}")),
    ("vars", "banned-name", wrap("g = vars()\nreturn {}")),
    ("dir", "banned-name", wrap("g = dir()\nreturn {}")),
    ("type", "banned-name", wrap("t = type(me())\nreturn {}")),
    ("super", "banned-name", wrap("s = super()\nreturn {}")),
    ("__class__", "dunder-name", wrap("r = look()\nc = r.__class__\nreturn {}")),
    ("__globals__", "dunder-name", wrap("r = look()\ng = r.__globals__\nreturn {}")),
)

THIRTY = BANNED_NODE_CASES + BANNED_NAME_CASES


def test_there_are_thirty_of_them():
    """§10's list, counted rather than trusted — the same rule `len(TOOLS_V2)` follows."""
    assert len(THIRTY) == 30
    assert len({label for label, _, _ in THIRTY}) == 30


@pytest.mark.parametrize("label,rule,source", THIRTY, ids=[c[0] for c in THIRTY])
def test_thirty_forbidden_things_are_refused_by_name(label, rule, source):
    """§11 P3-B's completion criterion, one case at a time."""
    _rejects(source, rule)


def test_a_dunder_attribute_through_a_dictionary_is_refused_too():
    """§10's thirtieth shape: `_.__dict__`, where `_` is not a result object at all."""
    _rejects(wrap("m = me()\nd = m.__dict__\nreturn {}"), "dunder-name")


def test_every_rejection_sentence_names_a_rule_a_reader_can_act_on():
    """The sentences are an interface. Each is `rejected [rule]: ...` and each says
    what to do instead — that second half is what §3.3's next iteration reads."""
    for _label, _rule, source in THIRTY:
        result = check(source)
        assert result.sentence.startswith(f"rejected [{result.rule}]: ")
        assert len(result.sentence) > len(result.rule) + 20


# =====================================================================================
# what IS a skill (§10: "허용 프로그램 다섯 개가 통과")
# =====================================================================================

GEAR_UP = '''
def gear_up():
    worn_now = [w["graphic"] for w in worn()]
    put_on = []
    for item in pack():
        if item["layer"] is None or item["graphic"] in worn_now:
            continue
        r = equip(serial=item["serial"], layer=None)
        if r.kind == "interrupted":
            return {"note": "a reflex took the body", "put_on": put_on}
        if r.kind == "done":
            put_on = put_on + [item["serial"]]
    return {"put_on": put_on}
'''

HUNT_ONE = '''
def hunt_one(serial):
    r = war_mode(on=True)
    fight = attack(serial=serial, max_seconds=60)
    if fight.kind != "killed":
        return {"killed": False, "why": fight.text}
    took = 0
    for body in corpses(max_dist=2):
        if body["mine"]:
            loot(corpse=body["serial"], what="valuables")
            took = took + 1
    return {"killed": True, "corpses": took, "war": r.kind}
'''

BANK_ALL = '''
def bank_all(box):
    moved = []
    n = 0
    while n < 6 and ticks_left() > 20:
        n = n + 1
        gold = [i for i in pack() if i["name"] == "gold"]
        if not gold:
            return {"moved": moved, "done": True}
        r = drop_into(serial=gold[0]["serial"], container=box, amount=None)
        moved = moved + [r.kind]
    return {"moved": moved, "done": False}
'''

WAIT_OUT = '''
def wait_out(seconds):
    r = wait(seconds=seconds)
    return {"kind": r.kind, "hp": me()["hp"]}
'''

LOOK_AROUND = '''
def look_around():
    look()
    threats = nearby(notoriety=5, max_dist=10)
    return {"threats": len(threats), "alarms": len(alarms())}
'''

ALLOWED = (
    ("gear_up", GEAR_UP, ()),
    ("hunt_one", HUNT_ONE, ("serial",)),
    ("bank_all", BANK_ALL, ("box",)),
    ("wait_out", WAIT_OUT, ("seconds",)),
    ("look_around", LOOK_AROUND, ()),
)


@pytest.mark.parametrize("name,source,args", ALLOWED, ids=[a[0] for a in ALLOWED])
def test_five_real_skills_pass(name, source, args):
    result = check(source, SkillMeta(name=name, description="x",
                                     args=tuple(SkillArg(a) for a in args)))
    assert result.ok, getattr(result, "sentence", "")
    assert result.name == name
    assert result.args == args


def test_the_specs_own_gear_up_needs_two_edits_to_be_legal():
    """A finding, pinned so it cannot drift: §2.6's worked example does not pass §2.3.

    It uses a set comprehension (`{w["graphic"] for w in worn()}`) — `SetComp` is not
    on §2.3's node list, only `ListComp` is — and `put_on.append(...)` — `.append` is
    not one of the three attributes §2.3 allows. Both rules are enforced as written,
    because §12 R10 says a DSL that cannot express something is a FINDING and not a
    reason to widen the DSL mid-flight. `GEAR_UP` above is the same skill, legal.
    """
    _rejects("def gear_up():\n    w = {x['graphic'] for x in worn()}\n    return {}",
             "node-whitelist")
    _rejects("def gear_up():\n    p = []\n    p.append(1)\n    return {}",
             "attribute-whitelist")


def test_the_three_result_fields_are_readable_and_nothing_else_is():
    for field in ("kind", "text", "data"):
        result = check(wrap(f"r = look()\nx = r.{field}\nreturn {{}}"))
        assert result.ok, result.sentence
    _rejects(wrap("r = look()\nx = r.ok\nreturn {}"), "attribute-whitelist")


def test_a_dictionary_is_read_with_a_subscript_and_never_a_dot():
    assert check(wrap('m = me()\nreturn {"hp": m["hp"]}')).ok
    _rejects(wrap('m = me()\nreturn {"hp": m.hp}'), "attribute-whitelist")


# =====================================================================================
# §2.3's four extra checks
# =====================================================================================

def test_a_skill_is_exactly_one_top_level_function():
    _rejects("x = 1\ndef s():\n    return {}", "one-function")
    _rejects("def s():\n    return {}\ndef t():\n    return {}", "one-function")
    _rejects("def s():\n    def t():\n        return {}\n    return {}", "one-function")
    _rejects("", "one-function")


def test_the_name_is_snake_case_and_is_the_declared_one():
    _rejects("def GearUp():\n    return {}", "function-name")
    _rejects("def gear_up():\n    return {}", "function-name",
             SkillMeta(name="bank_all", description="x"))


def test_the_arguments_are_the_declared_ones():
    meta = SkillMeta(name="s", description="x", args=(SkillArg("serial"),))
    _rejects("def s():\n    return {}", "arg-mismatch", meta)
    _rejects("def s(a, b):\n    return {}", "arg-mismatch", meta)
    _rejects("def s(*args):\n    return {}", "arg-mismatch")
    _rejects("def s(**kw):\n    return {}", "arg-mismatch")
    _rejects("def s(a=1):\n    return {}", "arg-mismatch")
    assert check("def s(serial):\n    return {}", meta).ok


def test_the_size_cap_is_wiki_reads_eight_kilobytes():
    """The same 8 KB, for the same reason: it is how much a person will read before
    promoting it (§4.4)."""
    fat = "def s():\n" + "".join(f"    x{i} = {i}\n" for i in range(2000))
    assert len(fat.encode()) > SKILL_SOURCE_MAX
    _rejects(fat, "size-cap")


def test_the_statement_cap():
    body = "\n".join(f"x{i} = {i}" for i in range(SKILL_STATEMENT_MAX + 1))
    result = _rejects(wrap(body + "\nreturn {}"), "statement-cap")
    assert str(SKILL_STATEMENT_MAX) in result.sentence


def test_the_depth_cap():
    lines, pad = [], ""
    for i in range(SKILL_DEPTH_MAX + 1):
        lines.append(f"{pad}if {i} > -1:")
        pad += "    "
    lines.append(f"{pad}x = 1")
    result = _rejects(wrap("\n".join(lines) + "\nreturn {}"), "depth-cap")
    assert str(SKILL_DEPTH_MAX) in result.sentence


def test_the_static_call_cap_is_the_same_number_as_the_dynamic_one():
    """§2.3: "정적으로 이미 넘으면 실행할 이유가 없다". One number, one home
    (`runtime.SKILL_CALL_CAP`), read by both the checker and the sandbox."""
    body = "\n".join(["look()"] * (SKILL_CALL_CAP + 1))
    result = _rejects(wrap(body + "\nreturn {}"), "static-call-cap")
    assert str(SKILL_CALL_CAP) in result.sentence
    assert check(wrap("\n".join(["look()"] * SKILL_CALL_CAP) + "\nreturn {}")).ok


def test_a_while_has_to_say_what_ends_it():
    _rejects(wrap("while True:\n    look()\nreturn {}"), "while-bound")
    _rejects(wrap("n = 0\nwhile me()['hp'] < 100:\n    look()\nreturn {}"),
             "while-bound")
    assert check(wrap("while ticks_left() > 10:\n    look()\nreturn {}")).ok
    assert check(wrap("n = 0\nwhile n < 5:\n    n = n + 1\nreturn {}")).ok


def test_a_name_nothing_defines_is_refused():
    """The whitelist is the namespace's, so a typo is a sentence and not a
    `NameError` inside the body's own thread."""
    _rejects(wrap("x = walk_too(x=1, y=2)\nreturn {}"), "unknown-name")
    _rejects(wrap("return {'a': undefined_thing}"), "unknown-name")


def test_the_mind_verbs_are_not_in_the_namespace():
    """§2.2: speech, memory and goals are not primitives. A skill that tries reads as
    an unknown name, which is the same answer as a typo — deliberately, because from
    inside the sandbox they are the same fact: there is no such verb here."""
    for verb in ("say", "remember", "recall", "set_goal", "goal_done",
                 "wiki_search", "wiki_read"):
        _rejects(wrap(f"{verb}(text='hi')\nreturn {{}}"), "unknown-name")


def test_a_syntax_error_is_a_sentence_and_not_a_traceback():
    result = _rejects("def s(:\n    return {}", "syntax")
    assert "does not parse" in result.sentence


def test_an_unknown_node_fails_closed():
    """The whitelist is over node types, so a construct nobody wrote a rule for is
    refused rather than allowed — the half of the design that survives a new Python."""
    _rejects(wrap("x = {k: 1 for k in range(3)}\nreturn {}"), "node-whitelist")
    _rejects(wrap("x = (i for i in range(3))\nreturn {}"), "node-whitelist")


def test_check_can_be_called_with_no_declaration_at_all():
    """§3.3's first iteration has a source and no schema yet."""
    result = check(GEAR_UP)
    assert result.ok and result.name == "gear_up"


def test_a_skill_cannot_take_a_tools_name():
    """§2.1's depth of 1, defended where it can be. A skill only ever sees the
    nineteen primitive NAMES, and the runtime resolves each one out of the runner's
    own table — so a skill called `equip` would be resolved by a skill calling
    `equip()`, and that is the one path back into itself the namespace leaves open."""
    for taken in ("equip", "look", "say", "remember", "gump_reply"):
        result = _rejects(f"def {taken}(x):\n    return {{}}", "name-taken")
        assert taken in result.sentence
