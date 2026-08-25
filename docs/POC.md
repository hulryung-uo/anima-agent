# PoC — "규칙 0줄로 LLM이 은행에 입금한다"

> **2026-08-25 검토 후**: 이 문서는 PoC의 목표·범위·시나리오 골격이다. 구현은 검토 결과를 반영한 **[`POC-IMPL.md`](POC-IMPL.md)** 를 따른다 — 도구 목록(11개, `drop`이 `drop_into`/`drop_at`로 분리), Situation Report v1, BodyLoop 실행 모델, 판정기, 스테이징 상수, 테스트·사전 등록은 그쪽이 우선한다. 두 문서가 다르면 POC-IMPL.md가 맞다.

작성일 2026-08-25. `docs/PLAN.md` Phase 0의 실행 계획. 목표는 **이 프로젝트 역사상 처음으로 LLM이 캐릭터를 직접 플레이하는 날**을 만드는 것이고, 가장 편하고 싼 경로를 쓴다.

---

## 1. 결정: 지금 상태에서 가장 편한 경로

확인된 현재 상태(2026-08-25):

| 항목 | 상태 |
|---|---|
| Claude 구독 | **Max 20x** (`~/.claude.json`의 `organizationType: claude_max`, rate tier `default_claude_max_20x`) |
| `claude` CLI | 2.1.241 설치·로그인됨 |
| `ANTHROPIC_API_KEY` | 없음 |
| 로컬 LLM 스택 | 없음(Ollama/llama.cpp/LM Studio/MLX 미설치) |
| 머신 | Apple M5(기본형, GPU 10코어), 24GB, 디스크 94GB 여유 |
| Body | `../anima-client/target/debug/anima-agent` 빌드됨(schema 31) |
| 샤드 | ServUO(T2A) `127.0.0.1:2594` 실행 중 |

**선택: Claude Agent SDK(Python) + 인프로세스 MCP 도구, 인증은 기존 Claude Code 로그인.** 근거:
- 설치 한 줄(`uv add claude-agent-sdk`), 키 발급·결제·모델 다운로드 없음. 구독 한도에서 차감되므로 **추가 비용 0**(Anthropic 도움말 "Use the Claude Agent SDK with your Claude plan"). PoC 전체가 100턴 안팎이라 Max 20x 한도에 흔적도 안 남는다.
- SDK가 툴 루프·재시도·세션·로그를 다 갖고 있어 하네스 코드가 가장 적다.
- **도구 계층은 SDK와 독립적으로 만든다**(순수 함수 + JSON 스키마). 나중에 로컬 모델/저가 클라우드(PLAN §13)로 바꿀 때 어댑터 한 파일만 교체한다.

버린 대안: API 키 발급(결제 설정 필요, 구독보다 비쌈), 로컬 모델(설치 + bake-off에 2–3일 — PoC 다음 단계), `claude -p` 셸 호출(SDK가 같은 것을 더 깔끔하게 감쌈).

### 1.1 구독 경로 검증 (2026-08-25 실측)

문서가 상충한다: SDK 퀵스타트는 "`ANTHROPIC_API_KEY` 필요"라 쓰고, Anthropic 도움말 *Use the Claude Agent SDK with your Claude plan*은 "Agent SDK와 `claude -p` 사용은 구독 한도에서 차감"이라 쓴다. 그래서 실측했다:

```
$ env -u ANTHROPIC_API_KEY claude -p "Reply with exactly the word OK" --output-format json --max-turns 1
{'subtype': 'success', 'result': 'OK', 'num_turns': 1, 'duration_ms': 1768, 'is_error': False}
usage: input 2, output 4, cache_read 15820   model: claude-fable-5
```

키 없이 성공했다. Agent SDK는 같은 CLI를 자식 프로세스로 띄우므로 같은 인증을 쓴다(1일차 첫 작업으로 SDK `query()` 스모크 테스트를 한 번 더 한다). 두 가지 메모: (1) `total_cost_usd`는 명목값이며 구독에서는 청구되지 않는다 ; (2) 캐시 읽기 15.8k는 Claude Code 자체 시스템 프롬프트다 — 턴마다 Claude Code 한 턴의 오버헤드가 붙지만 PoC에는 무관하고, Phase 1부터는 얇은 백엔드(§9)로 바꾼다. 기본 모델이 `claude-fable-5`로 잡혀 있으므로 PoC는 `model="claude-opus-5"`를 명시한다(한도 절약).

### 1.2 SDK 골격 (Python, `claude-agent-sdk`)

```python
from claude_agent_sdk import tool, create_sdk_mcp_server, ClaudeAgentOptions, ClaudeSDKClient
from claude_agent_sdk import AssistantMessage, ToolUseBlock, ResultMessage

@tool("look", "Refresh your senses and return the current situation report.", {})
async def look(args):                       # SDK 래퍼는 한 줄: 순수 함수 호출 + 포맷
    return {"content": [{"type": "text", "text": tools.look(body)}]}

@tool("walk_to", "Walk toward a tile. Returns arrived / blocked / timeout.",
      {"type": "object", "properties": {"x": {"type": "integer"}, "y": {"type": "integer"}},
       "required": ["x", "y"], "additionalProperties": False})
async def walk_to(args):
    r = tools.walk_to(body, args["x"], args["y"])
    return {"content": [{"type": "text", "text": r.text}], "is_error": r.failed}

server = create_sdk_mcp_server(name="uo", version="0.1.0", tools=[look, walk_to, ...])
options = ClaudeAgentOptions(
    model="claude-opus-5",
    system_prompt=SYSTEM,                   # 페르소나 + 목표 + "도구 결과만 믿어라"
    tools=[],                               # 내장 도구(Read/Bash/…) 전부 끔
    mcp_servers={"uo": server},
    allowed_tools=["mcp__uo__*"],
    permission_mode="dontAsk",
    max_turns=30,
    hooks={"PostToolUse": [HookMatcher(hooks=[log_turn])]},   # JSONL 기록
)
async with ClaudeSDKClient(options=options) as client:
    await client.query("Deposit all the gold you carry into the bank. Start with `look`.")
    async for msg in client.receive_response():
        ...   # AssistantMessage/ToolUseBlock 스트림, ResultMessage(num_turns, session_id)
verdict = judge.bank_deposit(body.observe())   # 합격 판정은 코드가 관측으로
```

도구 결과 형식은 `{"content":[{"type":"text","text":...}], "is_error": bool}`. 인자 스키마는 JSON Schema 전체를 넘겨 `additionalProperties: false`로 잠근다.

## 2. 범위

**안(in)**
1. 레포 스캐폴드: `uv`, Python 3.12+, `claude-agent-sdk`, `pyyaml`, `pytest`, `ruff`.
2. `anima_agent/body/`: anima2에서 `contract.py`, `body.py`, `ipc_body.py`, `mock_body.py`, `geometry.py` 복사 + `constants.py`(mock이 `skills/`에서 지연 임포트하던 상수 6개: `BACKPACK_LAYER=0x15`, `BANKBOX_LAYER=0x1D`, `GOLD_GRAPHIC=0x0EED`, `BUY/SELL/BANK_CLILOC=3_006_103/104/105`). 스키마 31 잠금 테스트.
3. `anima_agent/obs/report.py`: **Situation Report v0** — LLM이 보는 전부.
4. `anima_agent/tools/`: 원시 도구 9개(§4). 은행 절차는 **한 줄도 코드에 없다.**
5. `anima_agent/controller/`: Agent SDK 세션 하나 = 에피소드 하나. 시스템 프롬프트(페르소나 + 목표 + 도구 안내 최소), 턴 상한, 모든 턴 JSONL 기록.
6. 시나리오 M(MockBody)과 S(샤드), 합격 판정은 코드가 관측으로(§5).
7. `docs/RUNS.md`: 실행 **전** 예측, 실행 후 결과.

**밖(out)**: 리플렉스/전투/사망, 메모리·반성, 로컬 모델, Foundry, 멀티 캐릭터. 단, 로그 형식은 나중 증류(PLAN §13.6)에 그대로 쓰이도록 "관측 → 툴콜 → 결과" 쌍으로 남긴다.

## 3. Situation Report v0 (매 `look`마다 갱신, 300–800 토큰)

```
[you] Anima  hp 80/80  gold-in-pack 250  weight 12  pos (100,100)  facing E
[nearby mobiles]
  0x2001 Bertram (Banker)  at (112,104)  dist 12  notoriety innocent
[your backpack 0x0401]
  0x0800 gold x250
[worn]
  (none)
[bank box]  not open
[ground within 3]  (none)
[open ui]  popup: none · target cursor: none · gumps: none
[journal]  (nothing new)
[last actions]  look → ok
```

규칙: 컨테이너는 "backpack / bank box(worn layer 0x1D) / 기타 열린 컨테이너"로 나눠 보여 주고 시리얼을 항상 붙인다(도구 인자는 시리얼). 팝업 메뉴는 엔트리의 `cliloc`를 아는 범위에서 이름으로 바꿔 준다(`3006103 Buy`, `3006104 Sell`, `3006105 Bank`) — 이것은 UI 텍스트 해석이지 은행 규칙이 아니다. 샤드에서는 저널 텍스트를 브릿지가 이미 cliloc 해석해 준다.

## 4. 도구 v0 (모두 strict JSON 스키마, 결과는 구조화 텍스트)

| 도구 | 인자 | 하는 일 | 결과 |
|---|---|---|---|
| `look` | — | 관측 갱신, Situation Report 반환 | 리포트 |
| `walk_to` | `x, y` | 샤드: `WalkTo` 발행 후 pump/observe 폴링 ; Mock: 탐욕 `Walk` 스텝 | `arrived (dist N)` / `blocked at (x,y) after K steps` / `timeout` |
| `walk` | `dir(0–7), steps` | 원시 걷기(막힌 곳 우회용) | 이동 결과 |
| `say` | `text` | `Say` | 저널 델타 |
| `use` | `serial` | 더블클릭(`Use`) | 관측 변화 요약 |
| `popup_request` | `serial` | 컨텍스트 메뉴 요청 | 메뉴 엔트리 목록(index, 이름) |
| `popup_select` | `serial, index` | 메뉴 항목 선택 | 관측 변화 요약(예: "bank box 0x0A01 now open") |
| `pick_up` | `serial, amount?` | 커서로 들기 | 든 것 / 거부 |
| `drop` | `serial, container?` 또는 `x,y,z` | 컨테이너에 넣기 / 바닥에 놓기 | 아이템 위치 변화 |
| `wait` | `seconds(≤10)` | 샤드: pump ; Mock: no-op | 관측 변화 요약 |

원칙(PLAN §3.4): 도구는 **관측으로 자기 결과를 판정**하고 실패 이유를 문장으로 돌려준다. LLM 쪽에 준비조건 사본은 없다. 각 도구는 `(body) -> dict` 순수 함수이고, SDK `@tool` 래퍼는 한 줄이다.

## 5. 시나리오와 합격 판정

### M — MockBody (오프라인, 먼저)
- 플레이어 `Anima` (100,100), 가방 0x0401에 골드 250(0x0800). 은행원 `Bertram`(0x2001) (112,104), `MockBanker(box_serial=0x0A01)`. 은행원과 플레이어 사이에 짧은 벽(`blocked` 5타일)을 두어 우회가 필요하게 한다.
- 시스템 프롬프트의 목표: "가지고 있는 금을 은행에 맡겨라."
- **합격**: 관측에서 `container == 0x0A01`(layer 0x1D 박스)인 골드 합 ≥ 250, 가방의 골드 0. 판정은 코드가 관측으로 한다(LLM의 "다 했다"는 무시).
- 턴 상한 30.

### S — 샤드 (Mock 통과 후)
- 스테이징은 anima2 `live_bank_goal.py`의 블록을 그대로 재사용: `ResilientIpcBody.spawn` → `GmControl.spawn` → `hide` → `wipe_area` → `stage(serial, x, y)` → 시작 골드 `[Delete` → `[AddToPack Gold 100` → `stage_npc("Banker", BANKER_SPOT[-1])` → **GM 연결 종료 후** 에이전트 시작(신뢰 경계 유지).
- **합격**: 같은 판정(우리 layer 0x1D 박스 안 골드 ≥ 100), 사망 0, `[Get`으로 GM 독립 확인은 이번엔 생략(PoC).
- 턴 상한 40, 벽시계 10분.

### 측정
턴 수, 툴콜 수, 벽시계, `ResultMessage`가 보고하는 사용량/비용(구독이라 0 또는 명목), 실패 시 마지막 5턴. 전부 `runs/<ts>/turns.jsonl`에 기록 → 리플레이 가능.

## 6. 예측 (실행 전에 적는다 — RUNS.md로 옮김)

- **M**: 8–15턴에 합격. 가장 유력한 실패: 리포트가 "은행 박스가 열렸다"를 보여 주지 못해 LLM이 `popup_select` 후 박스 시리얼을 못 찾음 → 리포트의 `[bank box]` 줄이 첫 용의자. 두 번째: `drop`의 컨테이너 인자를 가방 시리얼과 혼동.
- **S**: 12–25턴에 합격. 추가 실패 후보: `BankBox.Open()` 반영에 한 틱 필요(anima2 `market.py` 주석) → `popup_select` 직후 `look`에 박스가 없어 보임 → `wait` 1–2초 후 재확인해야 함. 이것을 LLM이 스스로 하면 좋고, 못 하면 `popup_select` 도구가 결과를 돌려주기 전에 pump 2회를 하도록 고친다(도구 쪽 수정, 규칙 아님).
- **반증 분기**: 30턴 안에 못 하면 "관측 설계 문제"(리포트 수정)와 "모델 능력 문제"를 구분하기 위해 마지막 5턴의 툴콜을 사람이 읽는다. 이 PoC는 Opus급이므로 후자면 하네스가 정보를 숨기고 있는 것이다.

## 7. 작업 순서 (3일)

| 일 | 작업 | 산출물 |
|---|---|---|
| 1 | 스캐폴드 · body 복사 + constants · 스키마 31 테스트 · Situation Report + 스냅샷 테스트 · 도구 9개 + Mock 단위 테스트 | `pytest` 통과, `anima_agent/` 골격 |
| 2 | Agent SDK 컨트롤러 · JSONL 로그 · 시나리오 M 실행 · RUNS.md에 예측→결과 | **M 합격** |
| 3 | 샤드 스테이징 재사용 · 시나리오 S 실행 · 결과 기록 · PLAN §9 Phase 0 상태 갱신 | **S 합격**, 첫 "LLM이 플레이한 날" |

## 8. 이 PoC가 답하는 질문과 답하지 않는 질문

**답한다**: LLM이 관측만 보고 원시 도구로 UO의 다단계 UI 거래를 스스로 구성하는가 ; 하네스(리포트·도구·로그)가 최소로 작동하는가 ; 구독 경로의 실용성(지연, 한도).
**답하지 않는다**: 비용 최적화(로컬 모델은 다음 단계에서 같은 도구 계층 위에 교체), 생존, 장기 자율성, 귀속의 통계적 엄밀성(한 번 성공은 한 번이다).

## 9. 다음 단계(PoC 합격 후)

> **상태 2026-08-25 — PoC 합격.** M 3/3 PASS(6턴), S 2/2 PASS(6턴), 사망 0·브릿지 재시작 0 ;
> 다섯 에피소드 전부 §12 체크리스트 a–f 무발화로 "model" 분류. 직업 규칙 0줄, 절차는 전부
> 모델이 구성했다. 유일한 하네스 결함은 S 실행 전에 잡아 고쳤다(`terrain.origin` 이 창의
> 좌상단인데 중심으로 읽어 샤드 맵이 6타일씩 어긋남 — 목이 같은 실수를 해서 오프라인
> 411개 테스트와 M 3회를 통과했다). 근거·수치·분류는 `docs/RUNS.md`.
>
> **팝업 경로도 닫혔다(P 프로브, 같은 날).** 처음 다섯 에피소드는 모두 `say("bank")`
> 지름길을 택해 팝업 경로에 모델 커버리지가 0이었다. 그래서 `--exclude-tools say` 로
> `say` 만 뺀 열 개 도구로 M ×2 · S ×2 를 다시 돌렸다 — **4/4 PASS, 7턴, 6콜, 체크리스트
> a–f 무발화**. 모델은 매번 은행원 옆(2타일)까지 걸어간 뒤 `popup_request` →
> `popup_select([1] Open Bankbox)` → `pick_up` → `drop_into` 로 입금했다. 즉 **살아 있는
> 샤드에서 모델이 직접 컨텍스트 메뉴를 열어 은행에 넣은 것이 확인됐다**(§D16 4항목 메뉴,
> Cliloc 라벨 해석, 선택 후 박스 등장까지). 도구를 뺀 사실은 세션 `init` 메시지의
> `init_tools` 열 개로 하네스 밖에서 확인된다.
>
> 남은 구멍은 하나이고, 시작 거리로는 못 메운다: **`(disabled)` 표시와 stale 메뉴는
> 여전히 모델이 밟은 적이 없다.** M 의 시작 타일은 은행원에게서 정확히 18타일이라
> 그 자리에서 요청했으면 `[1] Open Bankbox (disabled)` 가 왔겠지만, 모델은 언제나
> **먼저 접근한 다음 행동한다**(s3 거리 프로브가 실패한 이유와 같다). 이 두 함정은
> `tests/test_tools_mock.py` · `tests/test_activities.py` 가 양방향으로 덮고 있고,
> 샤드 쪽 팝업 전 구간은 `tests/test_live_bank_trip.py` 의 캔드 시퀀스가 덮는다.

1. LLM 백엔드 어댑터 추가: OpenAI 호환(로컬 llama.cpp / LM Studio) — 도구 계층은 그대로. 같은 시나리오 M을 Qwen3.5-9B로 돌려 **능력 격차를 숫자로**.
2. Phase 1: 리플렉스 이식 + 전사 하루 벤치마크.
