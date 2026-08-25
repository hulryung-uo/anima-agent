# anima-agent

LLM-first agent that plays Ultima Online — the brain on top of the
[`anima-core`](https://github.com/hulryung-uo/anima-client) body. Successor to
[`anima2`](../anima2) (rule-based); see `docs/PLAN.md` for why, `docs/POC.md` for the
proof of concept, and `docs/POC-IMPL.md` for the implementation spec that governs the code.

```bash
uv venv && uv pip install -e ".[dev]"
uv run pytest -q
```
