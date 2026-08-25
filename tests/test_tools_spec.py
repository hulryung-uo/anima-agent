"""ToolSpec adapters and the shared serial argument schema (POC-IMPL §9.1, D19)."""

from __future__ import annotations

import asyncio

import jsonschema
import pytest

from anima_agent.body.protocols import Outcome
from anima_agent.tools.spec import (
    SERIAL_SCHEMA,
    ToolResult,
    ToolSpec,
    parse_serial,
    to_anthropic_tool,
    to_openai_tool,
    to_sdk_tool,
)

SPEC = ToolSpec(
    name="pick_up",
    description="Lift an item onto your cursor.",
    input_schema={
        "type": "object",
        "properties": {"serial": SERIAL_SCHEMA, "amount": {"type": "integer"}},
        "required": ["serial"],
        "additionalProperties": False,
    },
    run=lambda ctx, args: ToolResult(ok=True, text="lifted"),
)


@pytest.mark.parametrize("value", ["0x0800", "0x00000800", "2048", "0", "4294967295"])
def test_serial_schema_accepts_hex_and_decimal(value):
    jsonschema.validate({"serial": value}, {"type": "object", "properties": {"serial": SERIAL_SCHEMA}})


@pytest.mark.parametrize("value", ["0x", "0xGG", "", "0x123456789", " 0x800", "12345678901", 2048])
def test_serial_schema_rejects_junk(value):
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(
            {"serial": value},
            {"type": "object", "properties": {"serial": SERIAL_SCHEMA}},
        )


def test_parse_serial_handles_both_bases():
    assert parse_serial("0x0800") == 2048
    assert parse_serial("2048") == 2048
    assert parse_serial("0X00000800") == 2048
    with pytest.raises(ValueError):
        parse_serial("gold")


def test_openai_adapter_is_strict():
    t = to_openai_tool(SPEC)
    assert t["type"] == "function"
    assert t["function"]["name"] == "pick_up"
    assert t["function"]["parameters"] is SPEC.input_schema
    assert t["function"]["strict"] is True


def test_anthropic_adapter_shape():
    t = to_anthropic_tool(SPEC)
    assert t == {
        "name": "pick_up",
        "description": SPEC.description,
        "input_schema": SPEC.input_schema,
        "strict": True,
    }


def test_sdk_adapter_is_one_generic_factory():
    """The handler must hand the blocking dispatch to a worker thread (D9)."""

    class FakeRunner:
        def __init__(self):
            self.calls = []

        def dispatch(self, name, args):
            self.calls.append((name, args))
            return ToolResult(ok=True, text="lifted 0x0800 gold x250")

    runner = FakeRunner()
    sdk_tool = to_sdk_tool(SPEC, runner)
    assert sdk_tool.name == "pick_up"
    assert sdk_tool.input_schema is SPEC.input_schema

    out = asyncio.run(sdk_tool.handler({"serial": "0x0800"}))
    assert runner.calls == [("pick_up", {"serial": "0x0800"})]
    assert out == {
        "content": [{"type": "text", "text": "lifted 0x0800 gold x250"}],
        "is_error": False,
    }


def test_tool_result_to_mcp_marks_errors():
    r = ToolResult(ok=False, text="boom", outcome=Outcome("body_error", "boom"))
    assert r.to_mcp()["is_error"] is True
    assert r.to_mcp()["content"] == [{"type": "text", "text": "boom"}]
