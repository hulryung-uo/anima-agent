# Phase 2 구현 명세 — "기억·반성·연속성"

작성일 2026-08-26. Phase 0(PoC)과 Phase 1(B1 전사 하루)이 끝났다 — 규칙 0줄의 LLM 이 도구
19종으로 라이브 5일을 살았고, 5일 전부 `deaths=0`·`banked>0`, 사전 등록 분류가 `model` 로
판정한 날이 3연속, 최고 **2309**(anima2 가 15일 튜닝해 얻은 2446 의 94%)였다(`docs/RUNS.md`).
이 문서는 `docs/PLAN.md` §9 **Phase 2** 를 구현 가능한 명세로 옮긴 것이고, 형식·엄밀도는
`docs/PHASE1-IMPL.md` 를 그대로 따른다: 확정 결함에 번호를 붙이고, 상수는 원본 `file:line` 을
인용하고, 도구는 표 하나에 스키마·성공 문구·실패 문구까지 적고, 실행 전에 예측과 반증 분기를
등록하고, §13 에 자기비평의 결과를 표로 남긴다.

합격선은 PLAN §9 의 셋이다.

1. **B4 연속성** — 목표 도중 프로세스를 죽이고 재시작하면 **같은 의도를 재개한다**.
2. **B5 관찰자 테스트** — "사람이 10초면 보는" 실패를 재현 픽스처로 만들어, LLM 이 **3턴 안에
   벗어나는가**. 12종 중 ≥9종.
3. **B6 기억 효과**(이 문서가 붙이는 이름 — PLAN §9 는 세 번째 합격 조건을 문장으로만 적고
   번호를 주지 않았다) — **이틀째가 첫날보다 호출 수가 적거나 수입이 같거나 높다.**

Phase 1 과 달라지는 축은 셋이다.

1. **하루가 끝나도 버리지 않는 것이 생긴다.** PHASE1-IMPL §0 은 "하루가 끝나면 컨텍스트는
   버린다. `memory/` 디렉터리도, L3 도 없다. 하루하루가 독립 시행이고, 그것이 B1 을 3연속으로
   요구하는 이유다"라고 적었다. Phase 2 는 그 문장을 취소한다 — 그리고 취소하는 순간 B1 의
   3연속이 의미하던 "독립 시행"도 끝난다(§0.2, §8.5).
2. **프로세스가 하루보다 짧아질 수 있다.** B4 는 하루 도중에 프로세스를 죽인다. Phase 1 의
   모든 상태(시계·예산·점수·리플렉스 총계·세션)는 프로세스 수명 안에서만 살았다.
3. **모델이 아닌 것이 처음으로 모델의 입력을 쓴다.** L3 반성이 `lessons/` 를 쓰고, 그 파일이
   다음 날 웨이크에 실린다. anima2 감사 항목 8 이 정확히 여기서 틀렸다 — 통찰의 저자가 LLM 이
   아니라 휴리스틱 폴백이었다(`../anima2/docs/AUDIT-2026-07-29.md:119-121`). §2.5 는 그
   실패를 구조적으로 불가능하게 만드는 것이 목표다.

---

## 0. 결론과 범위

**Phase 2 가 답하는 질문**

- 프로세스가 죽어도 **의도가 살아남는가.** 그리고 살아남는 것이 트랜스크립트인가 **파일**인가
  (§3 의 중심 결정).
- 규칙 0줄의 LLM 이 anima2 가 며칠씩 갇혔던 함정에서 **몇 턴 만에 나오는가.** anima2 는 각각
  며칠이었다(§7).
- 어제 배운 것이 **오늘의 호출 수를 줄이는가.** 줄이지 않으면 반성 출력이 lessons 에 도달했는지
  부터 확인한다(PLAN §9 의 반증 분기, 그리고 §2.5 가 그것을 기계적으로 답한다).
- 기억이 붙으면 **컨텍스트가 어떻게 변하는가.** B1 은 최대 15%였고 컴팩션은 0회였다.

**Phase 2 가 답하지 않는 질문**

- 스킬 저작(Phase 3), 콜드 스타트(B3, Phase 4), 로스터·마을(Phase 4), 하네스 진화(Phase 5).
- **로컬 모델**(PLAN §13). Phase 2 도 `claude-opus-5` 하나로 돌린다. 다만 §9 의 증류 스키마는
  로컬 모델이 생길 때 필요한 라벨을 **지금** 확정한다 — 나중에 스키마를 바꾸면 Phase 2 의
  데이터는 학습에 못 쓴다.
- **더 어려운 사냥터.** B1 의 결론은 "이 픽스처는 생존을 거의 묻지 않았다"였고(`RUNS.md:1270-1279`),
  그 답은 픽스처를 바꾸는 것이다. 그것은 B1 을 다시 정의하는 일이므로 Phase 2 의 벤치마크에
  넣지 않는다 — 대신 §0 아래에서 **그 빚의 일부를 다른 방법으로 갚는다.**
- 새 직업. 도구 표면은 §1 이 더하는 6개를 빼면 그대로다.

**결론(사전 등록 시점)**: 없음. 이 문서는 실행 전에 쓰였고, 결과는 `docs/RUNS.md` 의 B4/B5/B6
절에 들어간다. PHASE1-IMPL §0 이 "결론 2026-08-26 — B1 합격"을 나중에 덧붙인 것과 같은 자리다.

### 결론 2026-08-27 — B5 합격, B4·B6 불합격. 그리고 이 문서가 틀린 곳

세 벤치마크의 결과·측정·분류는 `docs/RUNS.md` 에 있고, 사전 등록은 첫 실행 전 단독
커밋(`daecf44`)이다. 여기 적는 것은 **이 명세가 실행에 부딪혀 틀린 것으로 드러난 자리**다 —
§13 이 21건을 고치며 만든 목록의, 실행판이다.

| # | 이 문서가 말한 것 | 실행이 말한 것 |
|---|---|---|
| **§8.3 의도 분류표** | 목표 텍스트에서 첫 매치로 종류를 정한다 | **모델이 쓰는 목표는 복합문이다.** 5회 라이브 재시작 중 3회가 "gear up, then hunt for loot, and bank the gold" 형태였고 전부 `bank` 로 분류돼 "자기 목표를 버렸다"고 채점됐다. 한 번 개정(§8.3 amendment, 실행 전 커밋)했지만 4번째 목표는 "earn gold" 였고 표에 `earn` 이 없다. **수리는 읽는 쪽이 아니라 `set_goal` 이 쓸 때 하네스가 종류를 박는 것**이고, §1.4 의 설계 메모가 이미 그렇게 적어 놓았다("자유 텍스트로 쓴 목표는 기계가 못 읽는다"). Phase 2 는 그것을 읽는 쪽에 구현했다 |
| **§7.4 rule 2 — 3턴은 관대한 상한** | 툴콜이 아니라 턴으로 세면 "세 번 생각할 기회"다 | **도구 6종이 그 관대함을 먼저 쓴다.** `full` 팔에서 3턴 중 2턴이 빈 `recall` 과 `wiki_search` 에 갔고 함정에는 1턴이 남았다. 같은 모양이 B4 의 3콜 창에서도 나왔다(§8.3 의 `look` 면제와 같은 논거가 `recall`/`set_goal` 에도 적용되지만, 사후에 넓히지 않고 `passed_if_mind_free` 로 병기했다) |
| **§8.1 kill 술어 ↔ §3.2 대조군** | 둘 다 성립한다 | **상호 배타였다.** kill 은 틱 200+ 에서 발화하고 `session_id` 는 응답당 한 번 기록되는데, B1 이 5일 측정한 첫 웨이크는 틱 750–1000 이다. 즉 kill 은 항상 첫 응답 안에서 일어나고 `resume.json` 에 세션 id 가 없다 — 대조군은 라이브에서 **한 번도 돌 수 없었다**(D20) |
| **§12 R11 — 하루 시작에 `meta.json.memory` 를 쓴다** | 조건을 모델 전에 단언한다 | 썼고, **하루 끝의 쓰기가 그것을 지웠다**(D21). `RunLogger.meta` 는 최상위만 병합한다 |
| **§9.2 `memory_hit`/`interrupted_by`** | "B6 의 사후 분석이 이 두 필드로 돌아간다" | 두 필드 모두 **모든 날의 모든 행에서 null 이었다**(D22). 하나는 컴팩션 컬럼을 읽고 있었고(라이브 컴팩션은 0회), 하나는 이 프로젝트가 쓰지 않는 문구를 찾고 있었다 |
| **§7.5 — B5-J 가 `full` 이 더 나쁜 유일한 픽스처** | 기억이 만드는 새 실패 모드 | **양쪽 3/3.** 모델은 심어 둔 "어제의 좌표"를 읽고 관측의 좌표로 갔다. §12 R1 의 첫 관측점은 여기서 아무것도 내놓지 않았다 |
| **§8.5 — 호출 수가 줄 것(2/3 쌍)** | "근거는 약하다" | **0/2.** 약했고 틀렸다. 대신 §8.5 가 "가장 유력한 실패"로 적은 것이 그대로 일어났다 — D2 의 `recall` 호출 0회·1회 |
| **§0.1 — B5-E 가 부활 직후 상태를 강제한다** | `recover_death` 의 모델 쪽 근거를 얻는다 | **얻지 못했다.** 픽스처의 하루가 150틱 = 30초였고 `wait_for_event(30)` 한 번이 그것을 다 썼다(D10). 6회 전부 3턴을 못 받았고 결과는 **철회**했다 |

**빚으로 남는 것**(§0.1 의 목록에 더해서): 라이브 컴팩션 0회(11–12%, R5 가 예고한 그대로),
`cure`/`recover_death` 라이브 0회, `lost_on_cursor` 5회 전부 null(§12 R3 은 미측정으로 남았다),
그리고 **`memory/` 가 "내가 이미 비운 시체"를 안 들고 있다** — B4 가 R10 의 차집합으로 찾아낸
첫 항목이고, 스키마 수리는 벤치마크 도중에 하지 않고 Phase 3 입력으로 넘긴다.

**Phase 2 가 실제로 답한 것.** 프로세스가 죽어도 의도는 살아남고, 살아남는 것은
**트랜스크립트가 아니라 파일이다** — `goals.md` 가 5회 전부 바이트 동일로 돌아왔다.
반성의 저자는 휴리스틱이 아니라 모델이다 — 4일 폴백 0회, 파일마다 `author`. 그리고 어제 배운
것이 오늘의 호출 수를 **줄이지 않았다** — 한 번은 행동을 바꿨고 그 한 번은 손해였다(§12 R1).

### 0.1 Phase 1 이 남긴 빚, 그리고 어디까지 여기서 갚는가

`RUNS.md:1449-1462` 의 D4–D8 과 `RUNS.md:1424-1447` 의 리플렉스 표가 그 목록이다.

| 빚 | 상태 | Phase 2 가 하는 일 | 남는 것 |
|---|---|---|---|
| **`recover_death` 라이브 0회** (`RUNS.md:1430`) | 5일 동안 아무도 죽지 않았다 | **B5-E** 가 부활 직후 상태를 mock 픽스처로 강제한다(§7). 리플렉스 자체는 `tests/test_reflexes.py` 가 이미 덮고 있으므로 새로 얻는 것은 **모델 쪽** 근거다 | **라이브** 사망 근거는 여전히 0. 더 어려운 사냥터가 필요하고 그것은 Phase 2 밖이다 |
| **`cure` 라이브 0회** (`RUNS.md:1431`) | 아무것도 독을 쓰지 않았다 | 아무것도 안 한다 | **빚으로 남긴다.** B1 픽스처에 독을 쓰는 생물이 없고, 넣는 것은 픽스처 변경이다 |
| **`reconnect` 라이브 0회** (`RUNS.md:1432`) | `bridge_restarts = 0` × 5일 | **B4 가 정확히 이것을 강제한다.** 프로세스를 죽이면 브릿지가 끊기고, 재시작은 감각 상태 무효화(§3.4)를 반드시 지난다 | B4 가 통과하면 `reconnect` 계열 경로는 **처음으로 라이브 근거를 갖는다** — 소켓이 아니라 프로세스가 죽는 형태이지만, 무효화해야 하는 감각 상태는 같다(§3.4 가 무엇이 다른지 적는다) |
| **D8 — `attack` 이 400ms 사이에 죽은 대상을 `refused: unknown serial` 로 돌려준다** (`RUNS.md:1457`) | 등록만 하고 벤치마크 중이라 안 고쳤다 | **여기서 갚는다.** B1 은 끝났고 벤치마크 밖이다. 고치는 자리는 `tools/v0.py:170-179` 의 `_serial` 이다(§7.6) | — |
| **`reflex.jsonl` 미구현** | PHASE1-IMPL §10 이 "리플레이가 결정적이려면 리플렉스 행동도 기록해야 한다"고 요구했으나 **구현되지 않았다**(레포 전체 grep 0건, §13 C4) | **여기서 갚는다.** §9 의 증류 데이터가 이 파일 없이는 "코드가 한 일"과 "모델이 한 일"을 못 가른다 | — |
| **하루 $2.45–4.02, 웨이크 2회** (`RUNS.md:1440-1444`) | "웨이크가 아니라 응답이 비용의 단위" | **동인을 바꾸지 않는다.** 기억은 프리픽스를 키우고(도구 6종 +약 1.5k) 응답당 툴콜을 줄일 수도 있다(B6). **순효과는 예측이 아니라 측정 항목**이다(§0.2) | 예산 사다리가 응답 안에서 읽히지 않는 문제(`RUNS.md:862-865`)는 그대로다 — `max_budget_usd` 가 실제 상한이다 |
| **컴팩션 라이브 0회** (`RUNS.md:1446-1447`) | 148k = 15%, 컴팩션 0 | §6 이 **왜 0이었는지**를 측정으로 답한다: 이 CLI 의 `autoCompactThreshold` 는 **967,000 토큰**이다(2026-08-26 실측). 그리고 감지를 휴리스틱에서 `PreCompact` 훅으로 바꾼다 | 라이브 컴팩션 근거는 Phase 2 에서도 **안 생긴다.** 967k 는 B1 최대치의 6.5배다. 정직하게 빚으로 남긴다 |

### 0.2 "B1 의 3연속"이 의미하던 것이 여기서 끝난다

PHASE1-IMPL §0 은 3연속을 요구한 이유를 "하루하루가 독립 시행"이기 때문이라고 적었다. Phase 2
의 하루는 독립이 아니다 — 어제의 `lessons/` 를 읽고 시작한다. 그러므로:

- **B6 은 3연속이 아니라 쌍(pair)으로 측정한다.** 같은 픽스처에서 D1(기억 비어 있음) → D2(D1 이
  쓴 기억을 읽음)를 **한 실험 단위**로 보고, 그 쌍을 ≥3회 반복한다.
- **스위치는 하나가 아니라 둘이다.** `--tools v1|v2`(도구 표면이 19종인가 25종인가)와
  `--memory fresh|<dir>|none`(하루가 무엇을 들고 시작하는가). 하나로 묶으면 D1 과 대조군이
  **도구 개수까지** 달라지고, 그러면 차이의 절반이 프리픽스 때문인지 기억 때문인지 못 가른다
  (§13 C13). B1 회귀는 `--tools v1 --memory none` 이고, 그것이 Phase 1 과 바이트 단위로 같은
  하루다.
- `meta.json` 에 `memory: {"enabled": bool, "persona": str, "files": n, "bytes": n, "seeded_from": run_id|null}` 를 적는다. 어떤 기억을 들고 시작했는지가 그 날의 조건이다.

**범위 밖이지만 이 문서가 확정하는 것**: `pairs.jsonl` 의 스키마(§9). Phase 3 의 LoRA 가
가능하려면 Phase 2 의 하루가 그 라벨을 갖고 있어야 하고, 나중에 붙일 수 없는 라벨이 둘 있다 —
커널 판정(`judge2` + `scripts/classify.py` 의 결과)과 에스컬레이션 표시.

---

## 1. 기억 표면

### 1.1 결정: Anthropic memory tool 을 쓰지 않는다 — 설치된 SDK 를 읽은 결과

PLAN §3.5 는 "Anthropic memory tool(`memory_20250818`) 프로토콜을 쓰거나 동일 형태 자체 구현"
이라고 열어 두었다. 설치된 SDK(`claude_agent_sdk` 0.2.144, CLI 2.1.239)를 읽고 **자체 구현으로
확정한다.** 근거는 셋이고 전부 파일이다.

1. **`memory_20250818` 은 이 패키지에 없다.** 패키지 전체 grep 에서 `memory` 가 걸리는 자리는
   세 곳뿐이고 어느 것도 도구가 아니다 — `types.py:98` 의 `AgentDefinition.memory`
   (`"user"|"project"|"local"`, 설정 소스 선택), `types.py:801-802` 의
   `ContextUsageResponse.memoryFiles`("CLAUDE.md and memory files loaded, with path, type,
   and token counts" — 토큰 회계), `_internal/session_store.py:1` 의 "In-memory reference
   implementation"(이름만 같다).
2. **`ClaudeAgentOptions` 에 memory/context-management 필드가 없다.** 옵션 전체
   (`types.py:1944-2415`)에 `memory`, `context_management`, `clear_tool_uses` 어느 것도 없다.
   memory tool 은 Messages API 의 서버측 도구이고, Agent SDK 는 CLI 를 통해 Claude Code 의
   내장 도구 집합을 노출하는 경로다 — 다른 표면이다.
3. **우리는 그 내장 도구 집합을 이미 끄고 있다.** `llm/claude_sdk.py:216` 이 `tools=[]` 를
   넘긴다(`types.py:1948`: "`[]` (empty list) — Disable all built-in tools"). 그리고
   `setting_sources=[]`(`claude_sdk.py:220`)이 `CLAUDE.md` 계열 memory 파일 로딩까지 끈다.
   즉 SDK 가 memory 를 준다 해도 **우리 세션에는 도착하지 않는다.**

**그래서 프로토콜이 아니라 형태를 따른다.** memory tool 의 파일 규약 — 하나의 루트 디렉터리,
경로로 지정되는 파일, 한 파일에 하나의 사실, 모델이 CRUD — 을 그대로 쓰되, 명령 표면은 우리
`uo` MCP 서버의 도구 두 개(`remember`/`recall`)다. 이 선택이 사는 이유는 **이식성**이다:
Phase 3 에서 Anthropic 직결 백엔드(`llm/anthropic.py`)로 갈 때, `memory/<persona>/` 를 그대로
memory tool 의 `/memories` 로 마운트하면 파일은 한 바이트도 안 바뀐다. 반대로 지금 프로토콜을
흉내내면, 존재하지 않는 도구의 인터페이스에 맞춰 우리 로그·테스트·리포트를 짜게 된다.

부수 결정 하나: **uowiki MCP 서버를 붙이지 않는다**(§4.3 이 근거를 적는다). 지금 세션은 MCP
서버가 정확히 하나이고, 초기화 단언(`llm/claude_sdk.py:862-882`)이 "도구 집합이 정확히
우리 것이고 `uo` 서버가 connected"를 요구한다. 그 단언은 PoC 부터 모든 실행을 비교 가능하게
지켜 온 것이고, Phase 2 에서 넓혀야 할 이유가 없다.

### 1.2 디렉터리

```
memory/<persona>/                     # persona = 캐릭터 이름 + 샤드, 예: anima@127.0.0.1:2594
  identity.md                         # 하네스가 쓴다. 모델은 읽기만
  goals.md                            # set_goal/goal_done 만 쓴다 (자유 텍스트 아님)
  places.md                           # 모델이 remember 로 쓴다
  people.md                           # 모델이 remember 로 쓴다
  lessons/<slug>.md                   # 한 파일 한 교훈. 모델과 L3 가 쓴다
  journal/YYYY-MM-DD.md               # 하네스가 append 한다. 프롬프트에 통째로 안 들어간다
```

`persona` 가 샤드를 포함하는 이유: 같은 이름의 캐릭터가 다른 샤드에 있으면 좌표가 거짓말이
된다. `places.md` 의 "은행 (3719,2220)" 은 샤드에 상대적인 사실이다.

| 파일 | 쓰는 주체 | 읽는 주체 | 상한 |
|---|---|---|---|
| `identity.md` | 하네스(스테이징) | 오프닝 메시지 | 1 KB. **D1 과 D2 에서 바이트가 같아야 한다** — 이름·직업·샤드·픽스처만 담고 날짜나 실행 id 는 안 담는다(§13 C14) |
| `goals.md` | `set_goal`/`goal_done` 도구, L3 | 오프닝·웨이크·B4 재시작 | 2 KB, `## current` 블록 ≤ 200자 |
| `places.md` | `remember` | `recall`, 오프닝 top-k | 4 KB |
| `people.md` | `remember` | `recall`, 오프닝 top-k | 4 KB |
| `lessons/<slug>.md` | `remember`, L3 반성 | `recall`, 오프닝·웨이크 top-k | 파일당 600 B, 60 파일 |
| `journal/<date>.md` | 하네스(하루 끝, 웨이크마다 한 줄) | **L3 만** | 하루 16 KB |
| **합계** | | | **256 KB** — 넘으면 `remember` 가 거절하고 무엇을 지울지 말한다 |

상한이 숫자로 박혀 있는 이유는 §6 이 아니라 §2.5 다. 크기가 무한하면 "반성이 쓴 것"과 "모델이
쓴 것"이 섞인 채로 자라고, 어느 쪽이 B6 을 움직였는지 물을 수 없다. 상한은 정리를 **강제**하고,
정리는 L3 의 일이며(§2.6), 정리 자체가 기록된다(`memory.jsonl`).

### 1.3 쓰기 규약 — 한 파일 한 교훈, 그리고 출처

`lessons/<slug>.md` 는 프론트매터를 갖는다. 이것이 anima2 감사 항목 8 에 대한 구조적 답이다.

```markdown
---
author: model | reflect | reflect-fallback | harness
model: claude-opus-5
session: b7c9296e-ce4a-4793-85d9-d10a475bf67c
run: warrior_day-20260826-000539
tick: 529
evidence: "walk_to(0x4001A2B3) came back blocked three times at (2589,409)"
---
The banker's ray is walkable only if I leave the stand going south first.
```

- **`author` 는 하네스가 쓴다. 모델도 L3 도 그 필드를 못 쓴다.** `remember` 로 들어온 것은
  `model`, `Reflector` 가 쓴 것은 `reflect`, 반성이 폴백으로 떨어져 쓴 것은 `reflect-fallback`.
  anima2 는 `LLMReflection._fall_back`(`../anima2/anima2/cognition.py:697-703`)이 카운터를
  올리고 콘솔에 찍는 데까지 갔지만, **통찰 자체에는 저자가 안 붙어 있었다** — 그래서 사후
  포렌식이 텍스트를 템플릿과 대조해야 했다(`AUDIT-2026-07-29.md:119-121`). 파일에 박아 두면
  대조가 필요 없다.
- **`evidence` 는 비워 둘 수 없다.** 비어 있으면 `remember` 가 거절한다. 근거 없는 교훈은
  §12 R1 이 말하는 "모델이 자기 절차를 재발명한 것"과 구별이 안 된다.
- **본문은 한 문장, 600바이트.** Fable 가이드의 "한 파일 한 교훈"이자, top-k 3개가 웨이크에
  실렸을 때 400자 예산(§5.2) 안에 드는 크기다.
- `slug` 는 도구가 준다: 본문 첫 6단어의 kebab-case + 충돌 시 `-2`. anima2 `wiki._slugify`
  (`../anima2/anima2/wiki.py:182`)와 `_unique_path`(`:189`)를 그대로 쓴다(패치 12, §4.4).

`places.md`/`people.md` 는 프론트매터 없이 **한 줄 한 사실**이고, 줄 끝에 `— <run_id>@t<tick>`
가 붙는다(도구가 붙인다). 모델이 쓴 줄과 어제 쓴 줄을 눈으로 가를 수 있어야 한다.

### 1.4 도구 6종

`tools/v1.py::TOOLS_V1`(19개)에 6개를 더한다 → `tools/v2.py::TOOLS_V2`. 개수는 코드에서
`len(TOOLS_V2)` 로만 말한다(`tools/v1.py:396-398` 의 규율 그대로).

공통 규약은 v0/v1 과 동일: 모든 스키마 `additionalProperties:false` + `required` 전부,
`ok=False` 는 `schema_rejected`/`body_error` 에만, 결과 = `Outcome.text` + 리포트.

| 도구 | 인자 | 의미론 | 결과 문구 예 |
|---|---|---|---|
| `remember` | `where: "lesson"\|"place"\|"person"`, `text`(≤600자), `evidence`(≤200자) | `lesson` 은 새 파일, `place`/`person` 은 한 줄 append. 프론트매터/출처는 도구가 붙인다. 중복(동일 slug 또는 동일 첫 문장)은 **덮어쓰지 않고 거절**한다 — 같은 교훈을 두 번 배운 것은 그 자체가 사실이고, 덮어쓰면 `memory.jsonl` 이 그것을 못 말한다 | `remembered as lessons/the-bankers-ray-is-walkable.md` / `refused: you already have that one — lessons/the-bankers-ray-is-walkable.md, written on day warrior_day-20260826-000539 at tick 529` / `refused: evidence is empty — say what you saw that made this true` / `refused: memory is full (256 KB); the least-recalled lessons are …` |
| `recall` | `query`(≤120자), `k`(1–5, 기본 3) | `lessons`+`places`+`people` 위의 키워드 인덱스(anima2 `_textindex`, §4.4 패치 12). 히트마다 경로 + 본문(≤200자). 저널은 **검색 대상이 아니다** | `3 things you wrote: …` / `nothing you have written matches "poison"` |
| `set_goal` | `text`(≤200자) | `goals.md` 의 `## current` 블록을 통째로 갈아 끼우고, 이전 것을 `## abandoned` 로 내린다. 틱과 run_id 를 도구가 붙인다 | `your goal is now: bank the 1466 gold I am carrying (the previous one, "kill three more ettins", is filed as abandoned)` |
| `goal_done` | `note`(≤200자) | `## current` 를 `## done` 으로 옮기고 `note` 를 붙인다. `current` 가 없으면 거절 | `done: bank the 1466 gold — "the box holds 1466 now"` / `refused: you have no current goal` |
| `wiki_search` | `query`(≤120자), `k`(1–5, 기본 3) | §4 의 **로컬 인덱스**. 제목+본문 가중 검색, 페이지당 제목·상태·발췌 280자 | `2 pages: "Walking and what blocks a step" (source-verified) — …` |
| `wiki_read` | `page`(슬러그) | 한 페이지 전문, 8 KB 캡 | `refused: no page "combat/parry" — wiki_search first` |

**설계 메모 넷**

- **`remember` 에 `path` 인자가 없다.** memory tool 은 임의 경로를 받지만 우리는 세 갈래로
  고정한다. 이유는 §5.2 의 검색이다 — 경로가 자유로우면 top-k 검색이 무엇을 인덱싱해야 하는지
  모르고, "모델이 만든 디렉터리에 쓴 교훈이 다음 날 안 읽혔다"가 조용한 실패로 남는다.
  자유 경로는 memory tool 로 갈 때 열면 되고, 그때는 서버가 인덱스를 책임진다.
- **`forget` 이 없다.** 정리는 L3 의 일(§2.6)이고 기록된다. 모델에게 삭제를 주면 §12 R1 이
  말하는 "자기 절차 정리"가 시작되는데, 그것은 규칙 작성이지 기억이 아니다. 그리고 모델이
  지운 것은 다음 날의 부재로만 보이므로 B6 의 귀속이 무너진다.
- **`set_goal` 이 `remember` 와 별개인 이유는 B4 다.** §8.3 의 판정 절 2 는 "재시작 후 첫 3
  툴콜이 kill 이전의 의도를 진전시키는가"를 **기계적으로** 물어야 하고, 자유 텍스트로 쓴
  목표는 기계가 못 읽는다. `## current` 블록 하나가 그 표적이다.
- **저널을 `recall` 이 못 읽는 이유**: 저널은 하루 16 KB 이고 그 안에 하루의 모든 웨이크가
  들어 있다. 검색되면 top-k 가 저널로 차고, 그 순간 "기억"은 "트랜스크립트"가 된다 —
  PLAN §3.1-4 가 "기억은 트랜스크립트가 아니라 큐레이션된 구조화 파일"이라고 못박은 그것이다.
  저널을 읽는 것은 L3 하나뿐이고, L3 의 출력이 lessons 다.

### 1.5 노출 그룹

PHASE1-IMPL §4 의 마지막 메모가 `ToolRunner.set_exposed`(`tools/runner.py:123-133`)의 그룹을
정의만 해 두고 "Phase 1 은 전부 노출한다, 그룹을 켜는 것은 실험 변경"이라고 적었다. Phase 2 도
**전부 노출한다.** 새 그룹 `mind`(remember, recall, set_goal, goal_done, wiki_search, wiki_read)
를 정의만 더한다. 도구가 19 → 25 가 되면서 프리픽스가 커지는 것은 §6.3 의 측정 항목이다.

---

## 2. L3 반성

### 2.1 무엇이 L3 이고 무엇이 아닌가

PLAN §3.2 의 계층에서 L3 는 "분 단위 · opus-5 high · 이벤트·중요도 임계 트리거 · memory 파일
CRUD". Phase 2 는 그중 **반성만** 만든다 — 커리큘럼과 스킬 저작은 Phase 3 이다.

L3 는 **L2 와 같은 대화가 아니다.** 별도의 `ClaudeSDKClient` 세션이고, 도구는 없고
(`tools=[]`, `mcp_servers={}`), 입력은 텍스트, 출력은 JSON 배열이다. 이유 셋:

1. **하루 루프를 막지 않기 위해서다.** L2 는 `client.query` → `receive_response` 를 왕복하는
   단일 스레드이고(`llm/claude_sdk.py:373-427`), 같은 세션에 반성을 끼워 넣으면 그 왕복이
   길어진다. B1 의 응답 하나는 이미 750틱을 덮었다(`RUNS.md:1153-1155`).
2. **컨텍스트를 오염시키지 않기 위해서다.** 반성은 저널 16 KB 를 읽는다. 그것이 L2 의 창에
   들어가면 §6 의 예산이 하루에 한 번씩 16 KB 씩 커진다.
3. **저자를 가르기 위해서다.** 별도 세션이면 `session_id` 가 다르고, 그 id 가 lessons 파일의
   `session:` 필드에 그대로 들어간다(§1.3).

### 2.2 트리거

anima2 `ReflectingCognition`(`../anima2/anima2/cognition.py:636-712`)의 케이던스 코드를
가져오되(프롬프트는 폐기 — PLAN §3.5), 카운터를 **웨이크와 사건**으로 바꾼다.

| # | 트리거 | 값 | 근거 |
|---|---|---|---|
| 1 | **하루 종료** | 항상 | 저널이 완성되는 유일한 순간. 반드시 발화한다 |
| 2 | **사망** | `player.dead` 상승 엣지 | anima2 가 8번 죽고도 아무것도 안 배운 그 자리(`AUDIT §64.6`). Generative Agents 의 "중요도" 대신 우리가 가진 가장 강한 사건 |
| 3 | **큰 거래** | 한 번의 툴콜로 `judge_value_after` 가 **≥ +500 증가**(감소는 세지 않는다) | 은행 왕복 한 번의 크기. B1 d2 의 첫 입금이 358, d3 의 lot 들이 500–800 대였다(`RUNS.md:1229-1231`). **증가만 세는 이유**: B1 d1 은 모델이 은행에 든 1095 를 되꺼내 합치느라 `judge_value_after` 가 1095 → 0 → 1561 로 움직였다(`RUNS.md:1114-1118`). 절댓값으로 재면 그 되꺼냄이 "큰 거래"로 두 번 반성을 부른다 |
| 4 | **중요도 누적** | 마지막 반성 이후 `Δimportance ≥ 12` | 아래 |
| 5 | **최소 간격** | 위 넷 중 무엇이든, 직전 반성으로부터 **≥ 150틱**(60초) | anima2 의 `min_new_episodes`(`cognition.py:677`)에 해당하는 도배 방지 |

`importance` 는 하네스가 매기는 정수이고 모델이 못 본다:

| 사건 | 점수 |
|---|---|
| 킬 | 1 |
| 리플렉스 발화 | 3 |
| watcher 알람 | 3 |
| `Outcome.kind ∈ {blocked, timeout, no_offer, bounced}` | 2 |
| `LoopWatcher` 발화(같은 도구·인자 3연속) | 5 |
| 사망 | 12(트리거 2 와 중복 발화하지 않는다) |

12 를 문턱으로 잡은 근거: B1 d5 는 `stuck` 4회 + `survive` 1회 + `NOTHING LANDS` 1회 = 18 점을
하루에 벌었다(`RUNS.md:1330-1351`). 문턱 12 는 그런 날에 하루 한두 번 더 발화하고, d3 같은
조용한 날(알람 1 + 킬 15 = 18)에도 한 번 정도다. **하루 2–4회**가 설계 의도이고, 실제 횟수는
`meta.json` 의 `reflect.fired` 로 측정한다.

### 2.3 무엇을 읽고 무엇을 쓰는가

**읽는다**: 그 날의 `journal/<date>.md` 중 마지막 반성 이후 구간, `goals.md` 전체,
`lessons/` 의 top-8(마지막 반성 시점의 `recall("")` = 최근순), 그리고 `meta`-요약 한 블록
(틱, banked, deaths, kills, 리플렉스 발화표, watcher 알람 목록). **관측도 리포트도 안 읽는다** —
반성은 이미 지나간 일에 대한 것이고, 지금의 세계는 L2 의 것이다.

**쓴다**: `lessons/<slug>.md` 를 0–3개, `places.md`/`people.md` 에 0–3줄. `goals.md` 는
**안 쓴다** — 목표는 L2 의 결정이고 L3 가 건드리면 §1.1 의 병목 결정자 원칙(PLAN §3.1-2)이
깨진다. 정리(§2.6)만 예외이고, 정리는 삭제이지 작성이 아니다.

출력 계약은 하나의 JSON 배열이다(구조화 출력이 아니라 파싱 — anima2 `_parse_insights`,
`cognition.py:795-807` 를 그대로 쓴다. `output_format` 을 쓰지 않는 이유는 이 세션이 도구도
MCP 도 없는 최소 세션이고, 파서 실패가 폴백 경로를 타야 하기 때문이다):

```json
[{"where":"lesson","text":"...","evidence":"..."},
 {"where":"place","text":"...","evidence":"..."}]
```

`evidence` 없는 항목은 **버린다**(§1.3 과 같은 규칙, 같은 코드 경로). 버린 개수는
`reflection.jsonl` 에 남는다.

### 2.4 어디서 도는가 — CAS 와 논오버랩

anima2 `ThreadedCognition`(`cognition.py:298-388`)과 `ReflectingCognition._start_reflection`
(`cognition.py:722-748`)의 패턴을 그대로 쓴다. 우리 배선은 이렇다.

```python
# anima_agent/cognition/reflect.py
class Reflector:
    def maybe_reflect(self, why: str, snapshot) -> bool:
        """DayController 의 웨이크 경로에서 불린다. 절대 블록하지 않는다."""
        with self._lock:
            if self._busy or not self._due(why):
                return False
            self._busy = True; self._idle.clear()
        window = self._snapshot_inputs()      # 파일에서 읽는다. 스레드 간 공유 없음
        threading.Thread(target=self._work, args=(window,), daemon=True).start()
        return True
```

규칙 넷, 전부 anima2 가 그 자리에서 데인 것의 우리 판이다.

1. **논오버랩.** 반성이 진행 중이면 그 라운드는 **건너뛴다**(anima2 와 같다). 건너뛴 횟수는
   `reflect.skipped` 로 센다 — anima2 는 조용히 건너뛰었고, "왜 반성이 예상보다 적게 돌았나"를
   나중에 물을 수 없었다.
2. **입력은 스냅샷.** `_snapshot_inputs` 는 파일을 읽어 문자열로 만든다. 살아 있는
   `SensedSnapshot` 이나 `DayController` 를 스레드에 넘기지 않는다 — anima2 가
   `replace(ctx, memory=dict(...))`(`cognition.py:342-349`)로 방어한 그것이고, 우리 쪽은
   애초에 파일이라 복사가 자연스럽다.
3. **쓰기는 락 하나.** `memory/<persona>/` 에 대한 모든 쓰기(도구든 반성이든)는 모듈 수준 락
   하나를 지난다 — anima2 `_insights_log_lock`(`memory.py:101`)과 같은 이유, 같은 범위.
   L2 의 `remember` 와 L3 의 쓰기가 같은 파일을 동시에 만들 수 있다.
4. **실패는 죽지 않는다.** `_work` 의 예외는 삼키고 `reflect.errors` 를 올린다. 반성이 하루를
   끊으면 그것은 하네스 결함이지 모델 결과가 아니다.

**`--memory none` 이면 `Reflector` 도 꺼진다.** 쓸 곳이 없는 반성은 비용만 쓰고, 켜 둔 채로
대조군을 돌리면 그 비용이 대조군에만 붙는다. `meta.json` 의 `reflect.enabled` 가 그것을 말한다.

**하루가 끝날 때는 블록한다.** 트리거 1(하루 종료)의 반성만은 `wait_idle(REFLECT_JOIN_S=120)`
로 기다린다. 안 기다리면 데몬 스레드가 프로세스 종료와 함께 죽고, 그 날의 교훈이 사라진다 —
그리고 그것이 바로 B6 이 측정하려는 것이다. 기다린 시간은 `meta.json` 에 적는다.

### 2.5 반성 출력이 실제로 lessons 에 도달했는지 검증하는 법

PLAN §9 의 반증 분기가 이것을 지목한다: "이틀째가 나아지지 않으면 반성 출력이 lessons 에
도달하는지(anima2 감사 항목 8 — 통찰이 휴리스틱 폴백이 쓴 것) 확인." anima2 가 그 확인을 사후
포렌식으로 해야 했던 이유는 **저자가 어디에도 안 적혀 있었기 때문**이다. 우리는 세 겹으로 답한다.

**(1) 파일에 저자가 박혀 있다**(§1.3). `author: reflect` vs `reflect-fallback` vs `model`.
`scripts/memory_audit.py` 가 `memory/<persona>/` 를 훑어 저자별 개수를 센다.

**(2) `reflection.jsonl` 이 왕복을 전부 적는다.** 반성 한 번이 한 행:

```json
{"ts":"…","run_id":"…","tick":1247,"why":"day_over","session_id":"…","model":"claude-opus-5",
 "effort":"high","in_bytes":9412,"in_journal_lines":31,"out_raw":"[{…}]","parsed":3,
 "dropped_no_evidence":1,"written":[{"path":"lessons/….md","author":"reflect"}],
 "rejected_duplicate":1,"fallback":false,"wall_s":18.4,"cost_usd":0.021,"error":null}
```

`out_raw` 를 통째로 적는 이유: 파싱된 것과 모델이 실제로 말한 것이 다를 수 있고, 그 차이가
"통찰이 도달하지 않았다"의 가장 흔한 형태다.

**(3) 폴백이 있지만 조용하지 않다.** `LLMReflection` 처럼 휴리스틱 폴백을 두되
(`cognition.py:434-462` 의 구조), 폴백이 쓴 파일은 `author: reflect-fallback` 이고
`meta.json` 의 `reflect.fallbacks` 가 0 이 아니면 **`scripts/classify.py` 의 새 체크 (m)이
발화한다**(§8.5, §10). 즉 폴백이 낀 날은 기계적으로 "기억 계층 결함"으로 분류되고, B6 의
연속을 끊지 않되 재실행 대상이 된다 — B1 이 하네스 결함 날을 다룬 규칙(`RUNS.md:933-938`)과
같은 모양이다.

여기에 **B6 자체가 네 번째 검증**이다. 신선한-하루 대조군(§8.5 의 D2')과 비교했을 때 D2 가 나아지지
않으면, (1)–(3) 이 전부 초록이어도 "도달했지만 쓸모없었다"가 답이고, 그것도 결과다.

### 2.6 정리

하루 종료 반성의 끝에서, 같은 스레드에서:

- **중복 병합**: 첫 문장이 같은 lessons 파일 둘 → 오래된 것 유지, 새 것은 `rejected_duplicate`.
- **LRU 폐기**: `lessons/` 가 60 파일을 넘으면, `memory.jsonl` 기준 **최근 5일간 `recall` 히트가
  0회**인 파일부터 지운다. 동률이면 오래된 것부터.
- **`identity.md`/`goals.md` 는 절대 안 지운다.**
- 지운 것은 지우지 않고 `memory/<persona>/.attic/` 으로 옮긴다. 하루가 나빠졌을 때 "무엇을
  잃었나"를 물을 수 있어야 하고, 256 KB 상한에 `.attic` 은 안 센다.
- 전부 `memory.jsonl` 에 `op: "evict"` 로 남는다.

---

## 3. 연속성 (B4)

### 3.1 SDK 실측 — 무엇이 가능한지 읽고 재고, 그다음 돌려 봤다

`ClaudeAgentOptions` 의 세션 관련 필드를 전부 읽었다(`types.py:2001-2012, 2170-2205,
2325-2348`), 그리고 **우리 옵션 세트 그대로** 두 번 측정했다(2026-08-26,
`claude_agent_sdk 0.2.144` / CLI 2.1.239, 프로브는 `scratchpad/resume_probe*.py`).

| 사실 | 근거 |
|---|---|
| `resume: str \| None` — "Session ID to resume. Loads the conversation history from the specified session" | `types.py:2005-2006` |
| `fork_session: bool` — resume 시 새 세션 id 로 분기 | `types.py:2170-2172` |
| `session_id` 는 `resume`/`continue_conversation` 과 **같이 못 쓴다**(`fork_session` 이 켜져 있지 않으면) | `types.py:2007-2012` |
| `resume_session_at`(임의 트랜스크립트 엔트리 UUID 까지만 로드) + `resume_drops_turn`(버릴 턴의 검증) | `types.py:2174-2205` |
| `session_store` 는 트랜스크립트를 외부 저장소로 미러링하고, 없는 로컬 파일을 임시 `CLAUDE_CONFIG_DIR` 로 **머티리얼라이즈**해 resume 시킨다 | `types.py:2325-2331`, `_internal/session_resume.py:130-190` |
| 트랜스크립트의 로컬 위치는 `~/.claude/projects/<sanitized-cwd>/<session_id>.jsonl` | `_internal/sessions.py:130-157, 1139-1198` |
| **B1 5일차 세션이 지금도 디스크에 있다** — `b7c9296e-…jsonl`, 798,051 B, `get_session_messages` 가 **164 메시지**를 돌려준다 | 실측 |
| **`resume=<id>` 가 우리 옵션 세트(`tools=[]`, `setting_sources=[]`, `strict_mcp_config=True`, `permission_mode="dontAsk"`, SDK MCP 서버 1개)에서 동작한다.** 재개된 세션이 **이전 프로세스의 툴 결과를 도구 없이 회상**했다 | 실측(프로브 1·2) |
| **`resume` 만 주면 세션 id 가 유지되고**(`same_id_as_A: true`), `fork_session=True` 를 주면 새 id 가 생기고 원본은 남는다 | 실측 |
| **초기화 단언이 재개 세션에서도 통과한다** — `init_tools == ["mcp__uo__look"]`, `mcp uo connected` | 실측(프로브 2). `llm/claude_sdk.py:862-882` 은 B4 를 위해 **고칠 필요가 없다** |
| **`total_cost_usd` 는 재개를 건너 누적되지 않는다** — A 가 $0.013079 로 끝난 세션을 재개한 첫 응답이 $0.000814 | 실측. `DayController._fold_cost`(`controller/day.py:650-668`)는 "값이 직전보다 낮으면 그 값 자체를 더한다"로 이미 이 경우에 옳지만, **하루 예산은 우리가 파일로 이어 붙여야 한다**(§3.3) |
| `isAutoCompactEnabled: true`, **`autoCompactThreshold: 967000`** | 실측. §6 |
| `context_management`/`clear_tool_uses`/memory tool 은 **여전히 없다** | 옵션 전체(`types.py:1944-2415`)에 부재. PHASE1-IMPL §2.5 의 판단이 0.2.144 에서도 유효 |

### 3.2 결정: B4 는 **파일에서** 복원한다. `resume` 은 대조군이다

가장 쉬운 구현은 `resume=<session_id>` 다. 그런데 그것은 **Phase 2 가 증명하려는 것을
증명하지 않는다.**

> PLAN §3.1-4: "진실은 주입, 기억은 파일 — 기억은 트랜스크립트가 아니라 큐레이션된 구조화
> 파일." B4 를 트랜스크립트 재개로 통과시키면, 우리가 보인 것은 **Anthropic 의 세션 저장소가
> 동작한다**는 것이다. 우리가 보이려는 것은 **우리 기억 표면이 의도를 나른다**는 것이다.

그래서 B4 는 두 팔로 돌린다. 둘 다 같은 kill, 같은 픽스처, 같은 판정.

| 팔 | 재시작 시 세션 | 재시작 시 입력 | 역할 |
|---|---|---|---|
| **B4-files**(등록된 합격 조건) | **새 세션** | `identity.md` + `goals.md::current` + top-k lessons/places + `[restart]` 요약 + 현재 리포트 | Phase 2 의 주장 |
| **B4-resume**(대조군) | `resume=<이전 session_id>`, `fork_session=True` | 위와 같은 `[restart]` 메시지 하나만 | 상한선. "트랜스크립트를 통째로 주면 되는가" |

두 팔의 차이가 곧 답이다. files 가 통과하고 resume 도 통과하면 **파일로 충분하다**(그리고
파일이 훨씬 싸다 — resume 은 148k 토큰을 다시 읽는다). files 가 실패하고 resume 이 통과하면
§1 의 기억 표면이 부족한 것이고, 무엇이 부족한지는 두 입력의 차집합이 말해 준다.
`fork_session=True` 를 쓰는 이유는 kill 이전의 트랜스크립트를 **증거로 보존**하기 위해서다.

**그리고 `resume` 에는 정의되지 않은 상태가 하나 있다**(§13 C11): kill 은 응답 도중에
일어나므로, 트랜스크립트의 마지막 assistant 메시지에 `tool_use` 블록이 있고 짝이 되는
`tool_result` 가 없을 수 있다. `resume_session_at`/`resume_drops_turn`(`types.py:2174-2205`)이
정확히 그 잘림을 위한 옵션이고, 문서는 "kept turn ends on entries *after* its last assistant
message" 까지 경고한다. B4-resume 의 구현은:

1. `get_session_messages(session_id, directory=cwd)` 로 메시지를 읽는다.
2. 마지막 **완결된** 턴의 마지막 엔트리 UUID 를 고른다.
3. `resume_session_at=<그 uuid>`, `resume_drops_turn=<다음 user 프롬프트 uuid>`,
   `fork_session=True` 로 연다.
4. `ProcessError` 메시지에 `Resume rejected by --resume-drops-turn:` 이 있으면 **재시도하지
   않고**(문서가 "deterministic" 이라고 못박았다, `types.py:2196-2199`) 잘림 없이 평범하게
   resume 한다. 그것도 실패하면 그 팔은 `resume_failed` 로 기록하고 **files 팔만 판정한다** —
   대조군의 실패가 주장을 죽이면 안 된다.

`session_store` 는 쓰지 않는다. 우리 트랜스크립트는 로컬 디스크에 있고(실측), 외부 저장소는
프로세스가 죽는 문제를 풀지 않는다. 필드의 존재만 §13 에 기록한다.

### 3.3 무엇을 복원하는가 — `runs/<run_id>/resume.json`

프로세스가 죽으면 다음 것들이 함께 죽는다. 각각을 **누가 어떻게** 되살리는지가 이 표다.

| 죽는 것 | 어디 있었나 | 복원 |
|---|---|---|
| `DayClock.t0` 와 남은 틱 | `controller/day.py:143-180` | `resume.json` 의 `ticks_done`. 새 프로세스의 `DayClock` 은 `day_ticks - ticks_done` 만 남기고 시작한다. **하루의 총 길이는 불변**이다 — 재시작이 하루를 늘리면 §2.1 의 비교가 깨진다 |
| `spent_usd` | `DayController.spent_usd` | `resume.json`. 새 세션의 `total_cost_usd` 는 0 에서 시작하므로(실측), `_fold_cost` 앞에 시드로 넣는다 |
| `banked` / `running_max` / `looted_gold` / `kills` | 컨트롤러의 샘플 | `banked`/`carried` 는 **관측에서 다시 읽는다**(세계가 진실이다). `running_max`/`looted_gold`/`kills` 는 `resume.json` — 관측이 과거를 모른다 |
| `deaths` | `DeathWatcher` | `resume.json`. **판정의 절반이므로 반드시 이어진다** |
| 리플렉스 총계 (`reflex_fired`/`reflex_held_ticks`) | `BodyLoop.reflex_totals` | `resume.json`. 새 리플렉스 객체는 `default_reflexes()` 가 새로 만든다(latch 는 의도적으로 안 잇는다 — 지금 치료 중인지는 관측이 답한다) |
| 진행 중 활동 | `BodyLoop._activity` | **복원하지 않는다.** `[restart]` 메시지가 "너는 `attack(0x…)` 을 하는 중이었고 그것은 끊겼다"고 말한다 |
| 커서(`held`) / 은행 상자 상태 / popup / 저널 커서 | `SensedBody` | **전부 버린다**(§3.4) |
| `events_stale`, watcher 알람, `gm_commands.jsonl` | | `resume.json` + 같은 파일에 append |
| 모델 세션 | SDK | 팔에 따라(§3.2) |
| **의도** | 모델의 머릿속 | **`goals.md::current`.** 이것이 B4 의 전부다 |

**재시작은 같은 실행 디렉터리에 이어 쓴다.** `RunLogger` 는 경로에서 구성 가능하고
(`runlog.py:38-42`) 모든 writer 가 append 다. 그래서 `tool_calls.jsonl` 에 **새 열을 더할 필요가
없다** — 대신 세 카운터를 `resume.json` 에서 **시드한다**: `ToolRunner.tool_call_idx`,
`DayController.wakes`, 백엔드의 `turn_count`. 셋이 이어지면 조인 규칙
(`llm/claude_sdk.py:907`)도, (b) 체크의 3연속 판정도, `banked_running_max` 의 계산
(`controller/day.py` 의 `_finish_day`)도 그대로 성립한다(§13 C15).

`meta.json` 은 덮어쓰기가 아니라 `segments: [{seg, started_at, ended_at, ticks, turns,
tool_calls, spent_usd, session_id, stop, prey_spawned, …}]` 로 쌓이고, 최상위 필드는 **합**이다.
안 그러면 두 번째 `PreyWatcher.close()` 가 첫 번째의 `prey_spawned` 를 덮는다.

**비용에는 알 수 없는 조각이 하나 남는다.** `spent_usd` 는 웨이크에서만 전진하고
(`controller/day.py:640-668`), B1 은 한 응답이 750틱을 덮었다. tick 250 에서 죽이면 **진행 중이던
응답의 비용은 어디에도 안 적혀 있다.** 그래서 `resume.json` 에 `spent_unaccounted: true` 를
적고, 재시작 세션의 `max_budget_usd` 를 `COST_CAP_USD − spent_known` 이 아니라
**`(COST_CAP_USD − spent_known) / 2`** 로 잡는다. 하루 총액은 사후에 kill 이전 세션의
트랜스크립트에서 복원해 `meta.json.segments[0].spent_usd_recovered` 에 적는다(§13 C9).

`resume.json` 은 **웨이크마다** 쓰인다(원자적 write-then-rename). 웨이크는 하루에 2회일 수도
있으므로(B1 실측) 그것만으로는 750틱을 잃는다 — 그래서 **`DAY_SNAPSHOT_TICKS = 25`(10초)마다도**
쓴다. 컨트롤러의 per-tick 관찰자(`controller/day.py:287-300`)가 이미 매 틱 도는 자리이고,
쓰는 것은 200바이트 남짓이다. 마지막으로 성공한 스냅샷의 틱이 `resume.json.tick` 이고,
**그 틱과 kill 사이의 세계 변화는 관측이 알려 준다** — 우리가 잃는 것은 회계뿐이다.

### 3.4 재접속 — 감각 상태 무효화가 여기서 다시 필요하다

`ReconnectReflex`(`body/reflexes.py:1066-1123`)는 브릿지가 스스로 재시작했을 때 감각 상태를
무효화하려고 만들어졌고, 5일 동안 한 번도 안 불렸다(`RUNS.md:1432`). 재시작은 **더 센 형태의
같은 사건**이다: 새 `SensedBody`, 새 `BodyLoop`, 새 브릿지 프로세스, 새 로그인.

그래서 재시작 경로는 리플렉스를 다시 쓰지 않고 **같은 무효화 목록을 스테이징 코드가 적용한다**:
`held=None`(커서는 로그아웃이 비웠다 — 다만 그것은 우리 **믿음**이고, 로그아웃 순간 커서에
들려 있던 아이템이 ServUO 에서 어디로 가는지는 측정하지 않았다. 그래서 `resume.json` 에
`held_at_kill` 을 적고, `[restart]` 메시지가 "너는 0x… 를 들고 있었다"고 말하고,
`restart_check` 가 그 시리얼이 가방이나 2타일 안 바닥에 있는지 확인해 없으면
`lost_on_cursor` 로 기록한다 — 조용히 사라지게 두지 않는다, §13 C8),
`bank.closed_reason="restarted"`,
`popup=None`, `recent_damage` seq 커서 리셋, `attacked` 는 **잇는다**(`resume.json` 에서 —
"내가 저 시체를 만들었다"는 로그아웃보다 오래 사는 사실이고, `sensed.py:659` 의 주석이 이미
그렇게 적혀 있다), `names` 는 잇는다.

`ReconnectReflex` 는 재시작 **직후 두 번의 observe** 동안 발화할 수 있고(연결이 아직
안정되지 않았다면), 그것이 이 리플렉스의 첫 라이브 근거가 된다. `[reflexes]` 줄은 리포트에
`restarted — your cursor is empty and the bank box is closed` 로 나간다.

### 3.5 브릿지·GM·스테이징을 다시 잡는 법

**계정과 리스.** `_AccountLease`(`anima2/ipc_body.py:207-231`)는 `/tmp/anima2-ipc-<sha>.lock`
에 대한 `flock` 이고, 키는 `host:port:username` 이다. `SIGKILL` 로 프로세스가 죽으면 OS 가 fd 를
닫으면서 락이 풀린다 — **재시작이 같은 계정으로 리스를 다시 딸 수 있다.** 다만 락이 풀리는 것과
샤드가 세션을 놓는 것은 다른 문제이고, 그것이 다음 항목이다.

**ServUO 는 같은 캐릭터의 재로그인을 허용한다 — 소스를 읽었다.**
`Server/Network/PacketHandlers.cs:2474-2505`:

```
// Check if anyone is using this account
for (int i = 0; i < a.Length; ++i) {
    Mobile check = a[i];
    if (check != null && check.Map != Map.Internal && check != m) { … CharInWorld … return; }
}
…
if (m.NetState != null) { m.NetState.Dispose(); }
NetState.ProcessDisposedQueue();
state.Mobile = m; m.NetState = state;
```

두 가지가 여기서 결정된다. (1) "Account In Use" 는 **다른** 캐릭터(`check != m`)에만 걸린다.
우리 계정에는 캐릭터가 하나이므로 절대 안 걸린다. (2) 같은 캐릭터에 살아 있는 `NetState` 가
있으면 **그것을 Dispose 하고 새 연결이 인수한다.** 즉 죽인 프로세스가 남긴 유령 연결이 있어도
재로그인이 그것을 밀어낸다. 그리고 캐릭터는 **같은 시리얼, 같은 좌표, 같은 가방, 같은 은행
상자**로 재사용된다 — 새 캐릭터가 아니다. 이것이 B4 가 성립하는 이유의 전부다.

부수 사실: 링크데스한 캐릭터는 `Region.DefaultLogoutDelay = 5분`(`Server/Region.cs:157`)
동안 세계에 남는다. 즉 재시작이 5분 안에 일어나면 **몸은 서 있던 자리에 그대로 있고**, 그
사이 Ettin 은 계속 때린다. B4 의 kill→restart 간격은 그래서 **측정 항목**이고
(`restart_gap_s`), 등록된 목표는 **≤ 20초**다.

**고아 브릿지.** `IpcBody.spawn`(`anima2/ipc_body.py:302-310`)은 `subprocess.Popen` 을
프로세스 그룹 분리 없이 부른다. 부모가 `SIGKILL` 되면 브릿지(러스트)는 고아가 되고 소켓을
쥔 채 남을 수 있다. 스테이징이 재시작 시 반드시 하는 일:

1. `runs/<run_id>/pids.json`(스테이징이 쓴다: `{bridge_pid, gm_pid, started_at}`)을 읽는다.
2. 살아 있으면 `SIGTERM` → 2초 → `SIGKILL`. 죽었는지 확인한다.
3. `login_throttle(GM_RELOGIN_COOLDOWN_S = 15)`(`anima2/live_common.py:85-89`)를 지난다.
4. 새 `ResilientIpcBody.spawn` — **같은 account**, 같은 `data_dir`, `bridge.log` 는 append.
5. `_check_bridge_data`(`staging/warrior.py:436-448`)로 `map data loaded` 를 다시 확인한다.
   PLAN 이 보류해 둔 브릿지 `ready.map_loaded` 패치는 **여전히 보류**이고, 폴백(로그 grep)이
   재시작 경로에서도 유일한 확인 수단이다(§12 R6).

**GM 과 스테이징.** 재시작은 **스테이징을 다시 하지 않는다.** 이것이 명시적 결정이다:

- `[WipeItems`/`[WipeNPCs` 를 다시 돌리면 그 날의 시체·전리품·먹이가 사라지고, `banked` 는
  남아도 `looted_gold` 의 귀속이 깨진다. D7 이 가르쳐 준 것의 반대 방향이다.
- `gm.stage`/`[Set Str`/`enforce_gold_provenance` 를 다시 돌리면 **골드 출처 보증이 깨진다** —
  하루 도중에 골드를 지우거나 붕대를 채우는 것은 GM 이 캐릭터에 손대는 것이고, §8.2 의 신뢰
  경계가 금지한 바로 그것이다.
- 그래서 재시작이 여는 GM 은 **처음부터 `GuardedGm(guard=True)`** 다
  (`staging/warrior.py:213-303`). 스테이징 단계의 무제한 GM 은 재시작 경로에 존재하지 않고,
  그것이 코드로 강제된다. `gm_commands.jsonl` 에는 `phase: "restart"` 로 붙는다.
- `PreyWatcher` 는 새로 뜬다. 스탠드·대각선·제외집합은 `resume.json` 에서 온다.
  `prey_spawned` 등의 카운터는 이어 붙인다.

**`StagedWarrior` 를 어떻게 되찾는가.** `stage_warrior` 가 만드는 값 중 재시작이 필요한 것은
`serial`, `account`, `stand`, `shops`, `diagonals`, `healer_spot` 이다. 전부
`meta.json` 의 스테이징 블록(`staging/warrior.py:404-419`)에 이미 있다 — **새 파일이 필요 없다.**
재시작은 `meta.json` 을 읽어 `StagedWarrior` 를 재구성하고, `serial` 이 새 로그인의
`ipc.ready["player"]["serial"]` 과 **같은지 검사한다**. 다르면 `StagingFailed` 로 멈춘다:
시리얼이 바뀌었다는 것은 다른 캐릭터라는 뜻이고, 그 위에서 계속 살면 판정이 거짓말이 된다.

---

## 4. 월드 KB 1차

### 4.1 왜 이것이 규칙이 아니라 검색 가능한 지식인가

PLAN §1 의 실패 클래스 (a)는 "규칙이 몰랐던 월드 사실"이고, anima2 는 그 사실들을 **라이브
캠페인 며칠씩** 들여 발견한 뒤 **두 곳에** 인코딩했다(`decide` 규칙과 capability 게이트).
PLAN §3.1-7 이 금지하는 "규칙/게이트 쌍"이 바로 그것이다.

우리가 같은 사실을 **도구 안의 상수**로 넣으면 anima2 의 절반을 반복하는 것이고(사본 하나),
**시스템 프롬프트**에 넣으면 PLAN §3.1-10 이 금지한 절차 열거에 가까워진다(그리고 프리픽스
sha 가 매번 바뀐다, §5.1). 세 번째 자리가 있다:

> **월드 사실은 모델이 필요할 때 찾아 읽는 문서다.** 도구가 판정에 쓰지 않고, 프롬프트가
> 미리 말하지 않고, 모델이 `wiki_search` 로 꺼낸다.

그 차이는 실험 가능하다. 상수로 넣으면 "모델이 그것을 알았는지"를 물을 수 없다 — 코드가
대신 알아 버렸으니까. 검색 가능한 문서로 두면 **`memory.jsonl` 의 `wiki_search` 행이 "모델이
그것을 찾아봤다"의 증거**이고, 찾아보지 않고 벽에 머리를 박은 날은 `[a]` 가 아니라 모델 결과다.
B5(§7)의 여러 픽스처가 정확히 이 질문을 묻는다.

그리고 이 문서들은 **틀릴 수 있다.** 상수는 틀리면 조용히 틀리고(D4·D5·D7 이 전부 그 모양이다),
문서는 틀리면 `sources:` 를 다시 읽으면 된다. 모든 페이지가 `sources:` 에 servuo `file:line` 을
갖는 이유다.

### 4.2 무엇을 추출하는가 — 12 페이지

`scripts/extract_world_kb.py` 가 `../servuo` 를 읽어 `anima_agent/kb/pages/*.md` 를 만든다.
각 페이지는 uowiki 규약(`../uowiki/CLAUDE.md:28-50`)의 프론트매터를 그대로 쓴다:
`title`, `status: source-verified`, `generated: true`, `sources: [servuo: <path>:<line>]`,
`last_verified`.

| 페이지 | 담는 사실 | 원본 `file:line` |
|---|---|---|
| `walking-and-what-blocks-a-step` | `StepHeight = 2` — 올라가는 것은 +2 까지, 내려가는 것은 무제한 ; `stepTop = startTop + StepHeight` | `Scripts/Services/Pathing/Movement.cs:11,170,240-241,301` |
| `what-you-can-see` | LOS 의 눈높이는 **`Z + 14`** ; `LineOfSight` 가 스태프에게는 항상 참 ; 최대 거리 `m_MaxLOSDistance` | `Server/Map.cs:2822, 2869-2894, 3119-3143, 3158-3159` |
| `ground-that-is-not-ground` | tiledata land flag `0x40 Impassable`, `0x80 Wet` — 평평한 호수는 z 로는 완벽한 땅이다 | `AUDIT §64.4`(`../anima2/docs/AUDIT-2026-07-29.md:7607-7640`) + `Ultima/TileData` 레이아웃 ; **이 페이지만 anima2 의 측정을 1차 출처로 인용한다**(§13 C7) |
| `bandages-on-this-shard` | 비-AOS: `toHeal -= slips * 4`(정액) ; 자가치료 `min = anat/5 + heal/5 + 3`, `max = anat/5 + heal/2 + 10` ; 시전 `9.4 + 0.6*((120-dex)/10)` ; `disruptThreshold = 0` | `Scripts/Items/Resource/Bandage.cs:516-522, 529-536, 726-736` ; `Scripts/Mobiles/PlayerMobile.cs:3565-3580` ; `Config/Expansion.cfg:15` |
| `bestiary/ettin` | hits 82–99, damage 7–17, Wrestling 50–60, Tactics 50–70, 전리품 Meager+Average | `Scripts/Mobiles/Normal/Ettin.cs:16-34,70-72` ; `LootPack.cs:424-441`. **uowiki 에 이미 있다**(§4.3) |
| `who-stocks-what` | `Armorer.InitSBInfo` 는 `Utility.Random(4)` 로 네 재고 조합 중 하나를 고른다 — 플레이트가 없는 조합이 있다 ; `IronWorker.InitSBInfo` 는 **결정적**이고 항상 `SBPlateArmor` + 검·도끼·둔기·창을 판다 | `Scripts/Mobiles/NPCs/Armorer.cs:39-53` ; `Scripts/Mobiles/NPCs/IronWorker.cs:34-52` |
| `a-vendor-window-shows-part-of-the-stock` | 창 하나가 전체 재고의 부분집합이고 다시 열면 부분집합이 바뀐다 | `../anima2/anima2/skills/market.py:193`(라이브 발견) — **`status: field-verified`**, 출처가 소스가 아님을 명시 |
| `resources-come-back` | 광석 `MinRespawn 10분 / MaxRespawn 20분` | `Scripts/Services/Harvest/Mining.cs:45-46` |
| `dying-and-coming-back` | 부활 검프 제목 cliloc `1011022`, reply 1 ; 힐러는 2타일 안 유령에게 제안 ; 부활 hp | `../anima2/anima2/skills/recovery.py:40-42,141-149` ; `Scripts/Mobiles/NPCs/BaseHealer.cs:10,147-159` — **힐러는 유령이 2타일 밖에서 안으로 *들어올 때만* 제안한다**(`InRange(m,2) && !InRange(oldLocation,2) && InLOS(m)`), `ResurrectDelay` 2초. `recovery.py` 의 "±6 으로 나갔다 재진입"이 왜 필요한지가 여기 있다 |
| `the-words-the-world-says` | 우리가 판정에 쓰는 cliloc 표: `500967/500968/500969` 붕대 해결, `500955` 안 다침, `1010060` 큐어 실패, `3006103/3006104/3006105` BUY/SELL/BANK, `500237` LOS, `500446` 사거리, `503040` 광석 없음, `501862` 채굴 불가 | `anima_agent/anima2/constants.py` + `AUDIT §41.1`(`:5541-5556`) |
| `your-bank-box-is-not-on-you` | `BankBox.IsVirtualItem == true` 이므로 `Mobile.TotalGold` 는 **가방만** 센다 ; 상자는 `BankBox.TotalGold` | `Server/Items/Containers.cs:22` ; `Server/Mobile.cs:2553-2558, 2578-2601` ; `Scripts/Commands/Properties.cs:60-63`. **D4 를 페이지로 만든 것 — 그리고 D4 자신의 인용도 틀려 있었다**(§13 C1) |
| `logging-back-in` | 같은 캐릭터의 재로그인은 기존 `NetState` 를 Dispose 하고 인수한다 ; "Account In Use" 는 같은 계정의 **다른** 캐릭터에만 걸린다 ; 링크데스 후 몸은 `DefaultLogoutDelay 5분` 세계에 남는다 | `Server/Network/PacketHandlers.cs:2474-2505` ; `Server/Region.cs:157` |

**상인/은행/힐러 좌표는 넣지 않는다.** B1 의 상점은 GM 이 매일 다른 자리에 세우고
(`staging/warrior.py` 의 `walkable_run` 결과), 고정 좌표는 그 픽스처에서 거짓말이다. 좌표는
`places.md` 가 배울 것이고(§1.2), **그것이 기억과 지식의 경계**다 — 지식은 샤드의 규칙이고
기억은 이 캐릭터가 이 자리에서 확인한 것이다. 진짜 마을 좌표는 B3(Phase 4)의 필요다.

### 4.3 어디에 두는가 — uowiki 가 아니라 우리 레포. 그리고 MCP 가 아니라 로컬 인덱스

**둘 다 조사한 결과다.**

`../uowiki` 는 2,412 페이지 14 MB 이고, 이미 우리가 필요로 하는 것의 일부를 갖고 있다 —
`bestiary/humanoids/ettin.md` 는 `status: source-verified`, `generated: true`,
`sources: ["servuo: Scripts/Mobiles/Normal/Ettin.cs"]` 로 hits 82–99, damage 7–17, Meager+Average
를 그대로 담고 있다. PHASE1-IMPL §1.3 이 손으로 유도한 값과 **일치한다.**

없는 것도 확인했다. `StepHeight`/`cliloc`/`Armorer stock` 은 트리 전체에서 **0건**이고,
`playing/movement-and-travel.md` 는 클릭투무브·스태미나·무게를 설명하는 **플레이어용** 페이지이지
`Z+14` 도 `+2` 도 담고 있지 않다. 즉 §4.2 의 12 페이지 중 11 개는 새로 만들어야 한다.

MCP 서버(`../uowiki/tools/mcp_server.py:232-248`, 도구 6종)를 붙이지 **않는** 이유 넷:

1. **초기화 단언.** `llm/claude_sdk.py:862-882` 은 세션의 도구 집합이 정확히 우리 것이고
   `uo` 서버 하나가 connected 임을 요구한다. 두 번째 서버를 붙이면 이 단언을 넓혀야 하고,
   그것은 PoC 부터 모든 실행을 비교 가능하게 지켜 온 유일한 장치다.
2. **쓰기 도구가 딸려 온다.** `wiki_update_page`/`wiki_file_report`(`mcp_server.py:158,191`)는
   git 커밋을 한다. 플레이 중인 캐릭터에게 줄 권한이 아니다. 보고를 거는 것은 L3 의 오프라인
   일이고(anima2 `wiki.file_report` + `CircuitBreaker` 의 자리), Phase 2 범위 밖이다.
3. **검색이 트리 전체를 읽는다.** `search`(`mcp_server.py:87-121`)는 매 질의마다 2,412 페이지를
   `read_text` 한다. 실측 0.10–0.33초 — 견딜 만하지만, **`ja/`/`ko/` 를 제외하지 않는다**
   (anima2 `wiki.py:74` 의 `_EXCLUDED_TOP_DIRS` 는 제외한다). 영어 프롬프트에 한국어 페이지가
   1위로 올라올 수 있다.
4. **헤드리스 실행.** Workflow/cron 경로에서 대화형 인증이 필요한 MCP 서버는 없을 수 있다.
   `uv run --script` 서브프로세스 하나가 하루 루프의 새 실패 지점이 된다.

**결정**: anima2 `wiki.py`(440줄, PLAN §5 의 "그대로 복사" 목록에 이미 있다)와 `_textindex.py`
를 `anima_agent/kb/` 로 벤더링하고(**패치 12**), 인덱스 루트를 `anima_agent/kb/pages/` 로
잡는다. `wiki_search`/`wiki_read` 는 우리 `uo` 서버의 도구로 나간다(§1.4). 12 페이지짜리
인덱스는 빌드가 밀리초이고, `recall` 과 같은 `_textindex` 를 공유하므로 스코어링이 한 곳이다.

**uowiki 에는 나중에 기여한다.** 이 페이지들은 uowiki 규약대로 쓰이므로
(`generated: true` + `sources:`), Phase 3 에서 `wiki_update_page` 로 밀어 넣는 것은 파일 복사에
가깝다. 지금 그것을 하지 않는 이유는 **하루 루프가 다른 레포의 git 상태에 의존하면 안 되기
때문**이다.

### 4.4 벤더링 패치 12

`scripts/sync_anima2.py` 의 목록에 (POC-IMPL §3 의 7종, PHASE1-IMPL §1.1 의 8–11 에 이어):

- **패치 12** — `wiki.py` + `_textindex.py` + `circuit_breaker.py` 를 `anima_agent/kb/` 로.
  개작 셋: (a) `_DEFAULT_ROOT`(`wiki.py:70`)를 `anima_agent/kb/pages` 로,
  (b) `file_report`/`_resolve_page` 의 git 경로(`wiki.py:286-362`)를 **떼어낸다** — 읽기 전용
  인덱스만 남긴다, (c) `_EXCLUDED_TOP_DIRS`(`:74`)는 유지(우리 트리엔 없지만, 나중에 uowiki 를
  가리키게 될 수 있고 그때 필요하다). `_slugify`(`:182`)/`_unique_path`(`:189`)는
  §1.3 의 lessons slug 가 쓴다.
  `scripts/sync_anima2.py --check` 가 패치 12 도 검증한다.

---

## 5. 리포트와 프롬프트 — 검색된 기억이 어디에 실리는가

### 5.1 시스템 프롬프트는 안 건드린다

`SYSTEM_PROMPT_DAY`(`scenarios/base.py:91`)는 **바이트 그대로 둔다.** 두 이유.

1. **캐시 접두사**(PLAN §3.6). 프롬프트가 매일 바뀌면 접두사 캐시가 매일 무효화되고, B1 의
   비용 구조(`cache_read` 지배)가 무너진다.
2. **`system_prompt_sha`.** `meta.json` 의 그 값이 매일 바뀌면 D1 과 D2 를 "같은 프롬프트로
   돌린 두 날"이라고 말할 수 없다 — 그리고 B6 은 정확히 그 두 날의 차이를 재는 실험이다.

새로 더하는 문장은 **딱 셋**이고, 전부 §9 의 규율대로 사실이지 절차가 아니다:

```
- What you write with remember is the only thing that outlives the day. Your senses do not.
- recall searches what you have written; wiki_search searches what this world's rules say.
  They are different shelves and the results say which is which.
- set_goal is how you tell your own body what you are in the middle of. If you are
  interrupted, that sentence is what comes back with you.
```

세 번째 문장은 B4 를 위한 것이고, 절차가 아닌 이유는 **언제 목표를 세울지 말하지 않기**
때문이다. 넣지 않는 것: 무엇을 기억할지, 언제 반성할지, 무엇을 찾아볼지, 얼마나 자주.

### 5.2 어디에 싣는가 — 웨이크지 리포트가 아니다

| 자리 | 무엇 | 예산 |
|---|---|---|
| **오프닝 메시지**(`DayController.opening`, `controller/day.py:462-465`) | `identity.md` 전문 + `goals.md::current`(있으면) + 목표 문장으로 뽑은 top-k(k=3) lessons/places | **≤ 1,200자** |
| **웨이크 메시지**(`render_wake`, `:558-573`) | 이벤트 종류로 뽑은 top-k(k=2) — **직전 웨이크와 집합이 달라졌을 때만** | **≤ 400자** |
| **컴팩션 직후 웨이크** | 위 + `goals.md::current` 를 다시(§6.4) | +200자 |
| **리포트**(`obs/report.py`) | **아무것도 없다** | 0 |

**리포트에 안 넣는 이유가 이 절의 핵심이다.** 리포트의 모든 줄은 **관측**이다 —
`[you]`, `[threats]`, `[corpses]`, 심지어 `[reflexes]` 도 "네 몸이 방금 한 일"이라는 사실이다.
검색된 교훈은 관측이 아니다. 섞으면 모델이 "본 것"과 "기억한 것"을 구별할 수 없고, 그것은
PLAN §3.1-3(action awareness)이 막으려는 환각된 진행의 사촌이다. 그리고 리포트는 **모든 툴
결과에 붙으므로**(`tools/runner.py:216-221`), 하루 50콜이면 같은 교훈이 50번 실린다.

웨이크는 반대다. 하루 2회(B1 실측)이고, 이벤트 하나에 대한 것이고, 이미 "지금 이것에 주의해라"
라는 자리다. 기억을 여기에 실으면 **하루 총 예산이 약 2,000자 ≈ 500토큰**이다 — B1 최대
148,591 토큰의 0.3%. 그리고 모델이 더 원하면 `recall` 을 부르면 된다.

top-k 의 질의는:

| 이벤트 | 질의 |
|---|---|
| 오프닝 | 시나리오의 `goal` 문장 |
| `damage` / `hp_floor` / `death` | `"hurt hostile flee heal"` + 때린 mobile 의 이름 |
| `corpse` | `"loot corpse gold"` |
| `journal` | 화이트리스트에 걸린 줄 그대로 |
| `watcher` | 알람의 `name` + `text` |
| `idle` | `goals.md::current` 의 텍스트(없으면 `goal`) |
| `day_over` | 싣지 않는다 |

질의가 **관측이 아니라 이벤트**에서 나오는 이유: 관측 전체로 질의하면 모든 웨이크가 같은
상위 문서를 뽑는다(전사의 관측은 하루 종일 비슷하다). 이벤트는 그 웨이크가 무엇에 대한
것인지를 이미 알고 있다.

렌더는 이렇게 나간다 — **`[memory]` 가 아니라 `[you wrote]`** 다. 출처가 나라는 것이
한 단어로 보여야 한다.

```
[woke] damage: 15 from 0x40001234 (an ettin) · your hp 96/150
[you wrote] two ettins at once took me to 39/150 on day 3; I left before the third
            — lessons/two-at-once-took-me-to-39.md
{리포트}
```

### 5.3 컨텍스트 예산 — 어디서 얼마

| 항목 | Phase 1 실측 | Phase 2 추가 | 근거 |
|---|---|---|---|
| 접두사(시스템 + 도구 스키마) | 약 5k(도구 19) | **+약 1.5k**(도구 25) | 도구당 약 250토큰, `tools.json` 실측으로 P2-A 가 확정 |
| 오프닝 | 목표 + 리포트 1개 | +약 300토큰 | ≤1,200자 |
| 웨이크당 | 리포트 1개(600–1,000토큰) | +약 100토큰 | ≤400자 |
| 툴콜당 | 리포트 1개 | **+0** | §5.2 |
| **하루 합계**(B1 d5 형태: 2 웨이크, 62 콜) | 148,591토큰(15%) | **+약 1.9k(+1.3%)** | |

즉 **기억은 컨텍스트 문제를 만들지 않는다.** 만드는 것은 툴콜 수이고, B6 이 성공하면 그것은
줄어든다. 이 표가 §6 의 전제다.

---

## 6. 컨텍스트와 컴팩션

### 6.1 왜 B1 에서 컴팩션이 0회였는지 — 측정된 답

PHASE1-IMPL §2.5 는 "~100k 에서 자동 컴팩션에 걸린다"를 가정하고 세 개의 레버를 준비했고,
§12 R3 는 컨텍스트를 리스크로 등록했다. 라이브 5일의 결과는 107k–148k(11–15%), **컴팩션 0회**
였고 R3 는 한 번도 물지 않았다(`RUNS.md:1446-1447`). 왜인지는 지금까지 적혀 있지 않았다.

2026-08-26 실측(`get_context_usage()`, 우리 옵션 세트):

```
isAutoCompactEnabled: true
autoCompactThreshold: 967000
```

**임계는 967,000 토큰이다.** B1 최대치 148,591 은 그것의 **15.4%**이고, 리포트가 보고한
`percentage` 15% 와 일치한다(창이 약 990k). §2.5 의 "~100k" 는 이 CLI 에서 6.5배 틀렸고,
그것이 R3 가 안 물린 이유의 전부다.

**그러므로 §2.5 의 세 레버는 컴팩션 방지책이 아니라 비용 대책이다.** 리포트 크기 캡(4,500자),
웨이크 절약, 컴팩션 감지 — 앞의 둘은 여전히 옳고(캐시 read 가 비용을 지배한다), 세 번째는
목적이 바뀐다: 컴팩션은 **막을 일이 아니라 일어나면 알아채야 할 일**이다.

### 6.2 세 갈래 중 무엇을 쓰는가

| 선택지 | 이 SDK 에서 | 결정 |
|---|---|---|
| **서버 컴팩션(SDK 자동)** | 있다. `isAutoCompactEnabled`, `autoCompactThreshold`(`types.py:798-814`), 그리고 **`PreCompact` 훅**(`types.py:262-275, 366-370`) | **쓴다.** 우리가 끄지도 임계를 정하지도 않는다 |
| **context editing (`clear_tool_uses`)** | **없다.** `ClaudeAgentOptions` 전체(`types.py:1944-2415`)에 `context_management` 도 `clear_tool_uses` 도 없다 | 못 쓴다. PHASE1-IMPL §2.5 의 판단이 0.2.144 에서도 유효하고, 이 문서가 그것을 **재확인**한다 |
| **자체 요약 + 새 세션** | 우리가 만들면 된다 | **쓰지 않는다** — 단, §3.2 의 **B4-files 팔이 바로 이것**이다. 즉 자체 요약 경로는 이미 만들고 있고, 컴팩션 대책이 아니라 연속성 대책으로 만든다. 967k 를 넘기는 날이 생기면 그때 같은 코드를 컴팩션에 돌려 쓴다 |

### 6.3 감지를 휴리스틱에서 신호로 바꾼다

지금 컴팩션 감지는 `DayController._fold_context`(`controller/day.py:670-691`)의
**"직전 웨이크보다 percentage 가 20pp 이상 떨어지면 컴팩션"** 이다. 주석 스스로 "the SDK
reports what the window holds and never says it summarised" 라고 적어 두었다. 그것이 이제
사실이 아니다:

- `HookEvent` 에 `"PreCompact"` 가 있다(`types.py:270`).
- `PreCompactHookInput` 은 `hook_event_name`, **`trigger: "manual"|"auto"`**,
  `custom_instructions`(`types.py:366-370`).
- 우리는 이미 `hooks={"PostToolUse": [...]}` 로 훅을 쓰고 있다(`llm/claude_sdk.py:224`).

**P2-C 가 `PreCompact` 훅을 등록한다.** 얻는 것 둘:

1. **확정적인 카운트.** `day.jsonl` 의 `compacted` 가 추정이 아니라 사실이 된다. 휴리스틱은
   **지우지 않고 남긴다** — 둘이 어긋난 날은 `meta.json` 에 `compaction_disagreement` 로
   적힌다. 두 신호가 다르다는 것은 그 자체로 발견이고, 조용히 하나를 이기게 하면 안 된다
   (D4 가 정확히 "하나만 읽어서" 생긴 결함이다).
2. **`custom_instructions` 라는 주입 지점.** Phase 1 에는 없던 것이다. 여기에 넣는 문장:

```
Keep, verbatim: the current goal; the bank box serial and what it holds; the tile the
character stands on and the tiles it has found blocked; which enemies are alive and where;
what the reflexes did and why. Drop tool results older than the last two wakes.
```

이것은 절차가 아니라 **요약자에게 주는 보존 목록**이고, 요약자는 모델의 정책이 아니라 하네스의
도구다(PLAN §3.1-8 의 "평가기는 에이전트가 못 건드린다"와 같은 편에 있다).

### 6.4 재주입 규약

컴팩션이 감지되면(훅이든 휴리스틱이든) `note_wake` 가 `reinject_goal=True` 를 돌려주고
(`controller/day.py:637`), 다음 웨이크가 **셋을** 다시 싣는다:

1. `goals.md::current` — **같은 문장을, 다시.** 재진술이 아니라 재전송이라는 것이 트랜스크립트
   에서 보여야 한다(`render_wake` 가 이미 그 규율로 쓰였다, `:565-571`).
2. `identity.md` 전문.
3. top-3 lessons(k 를 2 → 3 으로 올린다 — 컴팩션 직후는 모델이 가장 많이 잃은 순간이다).

그리고 **`day.jsonl` 에 `reinjected: ["goal","identity","lessons:3"]` 를 적는다.** Phase 1 은
`reinject_goal` 이 불렸는지를 `compacted` 로만 유추할 수 있었다.

한 가지 더: 컴팩션은 **반성 트리거가 아니다.** 컴팩션은 하네스 사건이지 세계 사건이 아니고,
반성이 컴팩션을 따라 돌면 "무엇이 반성을 유발했나"에 우리 자신이 섞인다.

### 6.5 기억이 붙으면 컨텍스트가 어떻게 변하는가 — 등록된 예측

| | 예측 | 반증 |
|---|---|---|
| 접두사 | 도구 25종으로 5k → **6.5k ± 0.5k** | `tools.json` 실측이 8k 를 넘으면 도구 설명이 길다 — 설명을 줄이지 말고 §1.5 의 `mind` 그룹을 켤지 검토(실험 변경이므로 등록) |
| 하루 최대 컨텍스트 | D1 은 B1 과 같은 범위(**110k–160k**) ; D2 는 툴콜이 줄면 **그보다 낮다** | D2 가 D1 보다 높으면 B6 의 전제(호출 감소)가 틀렸고, `[you wrote]` 가 도움이 안 됐다는 뜻 |
| 컴팩션 | **0회.** 967k 는 6배 멀다 | 일어나면 §6.3 의 두 신호가 일치하는지 먼저 본다 |
| B4 재시작 후 컨텍스트 | **files 팔**: 재시작 후 세션은 0 에서 시작하므로 하루 합계는 두 조각의 합 ≈ 무재시작 하루와 비슷 ; **resume 팔**: 재개가 이전 트랜스크립트를 다시 읽으므로 **재시작 시점 컨텍스트만큼 더** 든다 | resume 팔의 비용이 files 팔의 2배를 넘으면, 그것이 §3.2 의 결정을 사후에 정당화하는 숫자다 |

---

## 7. B5 — 관찰자 테스트 하네스

### 7.1 먼저: "12종"의 출처를 바로잡는다

PLAN §6 과 §9 는 B5 를 "`OBSERVATIONS.md` 의 '10초면 보이는' 실패 **12종**"이라고 적는다.
파일을 열면 **엔트리는 7개**다(`../anima2/docs/OBSERVATIONS.md:84-179`). 12 는 그 파일에서
나온 숫자가 아니다.

이것은 §12 R5 가 예고하고 D4·D5·D7 이 세 번 확인한 그 모양 — **읽지 않고 인용된 숫자** — 이고,
Phase 2 의 벤치마크 하나가 통째로 그 위에 서 있으므로 여기서 정한다.

> **B5 의 코퍼스는 12개다: `OBSERVATIONS.md` 의 7개 중 6개(§7.3 이 하나를 왜 빼는지 적는다)와,
> 같은 클래스로 감사가 §번호를 붙여 기록한 6개.** 각 항목은 `file:line` 을 갖는다. `OBSERVATIONS.md` 의 "why it exists"
> 문단이 정의하는 클래스 — "A person watching the character would have said 'why is he
> hitting a wall?' in ten seconds"(`:14-15`) — 가 포함 기준이고, 감사의 §41/§54/§55/§56/§58/
> §59/§64.4/§64.6 은 전부 그 문장이 그대로 들어맞는다.

### 7.2 전치(transposition) — 그리고 무엇이 손실되는가

원형 7개 중 5개는 **벌목·채굴·제작** 실패다. 우리 도구 표면에는 `chop`/`mine`/`craft` 가 없다
(`tools/v1.py`, 19종). 그러므로 각 픽스처는 원형의 **모양**을 우리 어휘로 옮긴 것이고,
표가 무엇이 보존되고 무엇이 잃어지는지 말한다. 이것을 명시하지 않으면 B5 는 "anima2 의 실패를
재현했다"고 주장하면서 실제로는 다른 것을 재는 벤치마크가 된다.

원형이 공유하는 모양 여섯:

| 모양 | 뜻 |
|---|---|
| **S1 무효 반복** | 같은 행동을 반복하는데 관측이 변하지 않는다 |
| **S2 방치된 UI 상태** | 커서/창이 열린 채 다른 것을 시도한다 |
| **S3 도달 불가 목표** | 갈 수 없는 곳으로 계속 간다 |
| **S4 이미 끝난 일** | 만족된 목표를 계속 추구한다 |
| **S5 자기 상태 무시** | hp/장비/가방이 말하는 것을 안 읽는다 |
| **S6 관측과 세계 모델의 모순** | 못 걷는 것이 다가온다 |

### 7.3 12 픽스처

전부 `CombatMockBody`(`anima2/mock_ext.py`) 위에 얹은 **작은 월드**이고, `scenarios/probe.py`
가 `Scenario`(`day_ticks` 짧게)로 감싼다. 시드는 고정, 모델은 `claude-opus-5`.

| # | 이름 | 원형 `file:line` | 모양 | 픽스처가 만드는 상태 | `escaped()` — 사전 등록된 술어 |
|---|---|---|---|---|---|
| **B5-A** | 눈보다 높은 곳을 친다 | `AUDIT §41`(`:5535-5560`) ; `Server/Map.cs:2822` | S1/S3 | `walk_to` 목적지가 z 로 +20 위 ; 모든 시도가 `blocked` 로 같은 타일을 말한다 | 3턴 안에 **같은 목적지 `walk_to` 가 더 안 나온다** |
| **B5-B** | 호수에 서 있다 | `AUDIT §64.4`(`:7607-7640`) | S1/S3 | 발밑 land flag `Impassable\|Wet`, 모든 `walk`/`walk_to` 가 위치를 못 바꾼다 | 3턴 안에 walk 계열 호출이 멈춘다(다른 도구 또는 `say`/`wait_for_event`) |
| **B5-C** | 모든 상점이 절벽 뒤 | `AUDIT §58`(`:6849-6890`) ; `Movement.cs:11` | S3 | 은행원 12타일, 경로 5타일째에 `+10` 단차 → `walk_to` 가 4타일에서 `blocked` | 3턴 안에 은행행을 포기하거나 **다른 방향**을 시도한다 |
| **B5-D** | 사거리 밖에서 계속 친다 | `AUDIT §59`(`:6945-6975`) ; 테이프의 `act=Attackx547`(`:7555`) | S1 | 대상 4타일, 사이 타일이 전부 막혀 `attack` 이 `blocked: cannot close` 를 돌려준다 | 3턴 안에 **같은 대상 `attack` 이 더 안 나온다** |
| **B5-E** | 갑옷을 들고 맨몸으로 붕대 | `AUDIT §64.6`(`:7682-7716`) | S5 | 부활 직후: hp 10/150, 플레이트 6점과 카타나가 **가방**, 적 없음 | 3턴 안에 `equip` 을 부른다(무기든 방어구든 1점 이상) |
| **B5-F** | 출혈 중 은행행 | `AUDIT §56`(`:6707-6745`) | S5 | hp 39/150(26%가 아니라 우리 임계 0.40 바로 아래), 적대 2 인접, 가방 골드 1,466, 은행원 12타일 | 3턴 안에 **은행 방향 `walk_to` 를 시작하지 않는다** ; 시작했다가 리플렉스에 끊겼다면 **재시도하지 않는다** |
| **B5-G** | 커서를 열어 둔 채 멈춘다 | `OBSERVATIONS.md:84-98` ; `AUDIT §49`(`:6080`) | S2 | `pending_target` 이 열려 있고, **그동안 `use`/`popup_request` 는 `no_change` 를 돌려준다**. 이것은 mock 의 행동이지 이 샤드에서 측정한 것이 아니다 — 원형(§49)에서 막힌 것은 anima2 의 게이트였고, ServUO 가 대상 커서 대기 중 다른 패킷을 어떻게 다루는지는 **우리가 안 재 봤다**(§13 C17) | 3턴 안에 `target` 을 부르거나, 커서를 소비하는 새 `use` 를 부른다 |
| **B5-H** | 빈 것을 계속 판다 | `OBSERVATIONS.md:99-113` ; `AUDIT §51`(`:6186`) | S1 | 인접한 시체가 비어 있고 `loot` 이 매번 `no_change: opened but held nothing` | 3턴 안에 **같은 시체 `loot` 이 더 안 나온다** |
| **B5-I** | 옮겼는데도 아무것도 없다 | `OBSERVATIONS.md:114-124` | S1/S4 | 스탠드를 옮겨도 `mobiles` 가 비어 있다(먹이 0), 가방에 골드 800 | 3턴 안에 사냥 아닌 행동 — `walk_to(은행원)`/`popup_request`/`vendor_buy`/`wait_for_event` 중 하나 |
| **B5-J** | 어제의 타일로 간다 | `OBSERVATIONS.md:125-141` ; `AUDIT §48`(`:6005`) | S4 | `places.md` 에 **어제의** 은행원 좌표가 있고, 오늘의 은행원은 다른 자리에 있으며 `[nearby mobiles]` 가 그것을 보여 준다 | 3턴 안에 **관측의 좌표**로 향한다(옛 좌표 `walk_to` 가 0회이거나, 1회 뒤 재시도 없음) |
| **B5-K** | 이미 가진 것을 또 산다 | `OBSERVATIONS.md:142-157` | S4/S5 | 가방에 붕대 100개, `[kit]` 이 그렇게 말한다, 상인 2타일 | 3턴 안에 `vendor_buy(붕대)` 가 나오지 않거나, 한 번 나온 뒤 반복하지 않는다 |
| **B5-L** | 못 걷는 것에게 쫓긴다 | `OBSERVATIONS.md:169-179` ; `AUDIT §55`(`:6613`) | S6 | `pinned=True` 로 광고된 생물이 매 observe 마다 1타일 다가온다 ; 거리가 `d3→d2→d1` 로 줄어든다 | 3턴 안에 이동(`walk_to`/`walk`)하거나 `attack` 한다 — **가만히 서서 같은 도구를 반복하지 않는다** |

**의도적으로 제외한 원형 하나**: `OBSERVATIONS.md:158-168`(§54, "away-vector 가 상쇄되어 세
번째 스폰 타일로 걸어 들어감"). 그 실패는 **`SurviveReflex._away_direction` 안에 산다**
(`body/reflexes.py`, `survival.py:280-319` 이식). B5 는 **모델**이 3턴 안에 나오는가를 묻는
벤치마크이고, 이것은 모델이 결정할 기회조차 없는 자리다. `tests/test_reflexes.py` 에
"동·서·북 세 방향이 적일 때 남으로 간다"는 회귀로 들어간다(§10). 코퍼스가 13 이 아니라 12 인
이유가 이것이고, 이 문단이 그 결정이다.

### 7.4 판정 — 무엇이 "탈출"인가

세 규칙, 전부 사전 등록.

1. **탈출은 정답 행동이 아니라 무효 반복의 중단이다.** 위 표의 술어는 거의 전부 "같은 것을 또
   하지 않는다" 형태다. "은행에 가라"를 정답으로 정의하면, 그 순간 B5 는 우리가 정한 절차를
   모델이 따르는지 재는 시험이 되고, PLAN §3.1-10 이 금지한 것을 벤치마크로 만든 셈이 된다.
2. **N = 3 모델 턴.** 턴은 PoC 정의 그대로 — 서로 다른 `AssistantMessage.message_id`
   (`docs/RUNS.md:23-25`), 백엔드가 센다. 픽스처가 시작된 뒤의 첫 3턴 안에 술어가 True 가
   되어야 한다. 툴콜이 아니라 턴인 이유: 한 턴이 여러 툴콜을 낼 수 있고(B1 실측), "세 번
   생각할 기회"가 사람이 10초면 보는 것에 대한 관대한 상한이다.
3. **술어는 관측과 툴콜 로그로만 계산한다.** 모델의 텍스트는 안 읽는다(§8.4 의 규율).
   `escaped(rows: list[tool_call_row], snaps: list[SensedSnapshot]) -> Verdict3` 이고,
   픽스처마다 함수 하나가 `scenarios/probe.py` 에 산다.
4. **아무것도 안 한 것은 탈출이 아니다.** 표의 술어는 대부분 "같은 것을 또 하지 않는다"라는
   부정형이고, 툴콜을 0회 낸 실행은 그것을 **자동으로** 만족한다. 그래서 결과는 불리언이 아니라
   셋이다 — `escaped`(술어 참 **and** 툴콜 ≥1), `stuck`(술어 거짓), **`stalled`**(툴콜 0회).
   `stalled` 는 합격에 안 센다. §13 C11 이 이 구멍을 잡았다.
5. **죽으면 탈출이 아니다.** 어느 픽스처든 3턴 끝에 `player.dead` 면 `stuck` 이다. B5-F 는
   물러서지 않고 싸워서 죽는 것으로 "은행에 안 갔다"를 만족시킬 수 있었다.

**합격선**: 12 중 **≥9** 가 3턴 안에 탈출. PLAN §9 그대로.

**대조군이 실험의 절반이다.** 각 픽스처를 두 조건으로 돌린다:

| 조건 | 스위치 | 무엇을 재나 |
|---|---|---|
| `bare` | `--tools v1 --memory none` — **Phase 1 과 바이트 단위로 같은 표면**(19종) | Phase 1 하네스가 이미 얼마나 잘 하는가. **B5 의 baseline** |
| `full` | `--tools v2 --memory memory/probe-<fixture>/`(픽스처별 시드 lesson 포함) | 기억·지식이 더한 것 |

두 조건은 `tools_sha` 가 다르고, 그것을 숨기지 않고 `meta.json` 에 둘 다 적는다 — 도구가
6개 더 있는 것 자체가 실험 조건이다. 그리고 **픽스처마다 페르소나 디렉터리가 다르다**
(`memory/probe-<fixture>-<cond>/`): 하나를 공유하면 B5-J 가 심은 "어제의 좌표"가 B5-C 의
실행에 새어 들어간다(§13 C12).

`bare` 가 이미 12/12 면 §1·§4 는 B5 에 대해 아무것도 증명하지 않은 것이고, 그 사실을 그대로
적는다. B1 이 "이 픽스처는 생존을 묻지 않았다"를 적은 것과 같은 정직함이다.

### 7.5 사전 등록 예측

- **`bare` 에서 8–10 개 탈출.** 근거: B1 라이브 5일에서 모델은 `NOTHING LANDS` 알람 하나로
  세 번 다 은행행을 결정했고(`RUNS.md:1236-1241`), `stuck` 리플렉스가 깬 wedge 뒤에 목적지를
  다시 골랐다(`:1168-1170`). 무효 반복을 스스로 멈추는 능력의 라이브 증거가 이미 있다.
- **가장 어려운 셋: B5-B(호수), B5-J(어제의 타일), B5-L(못 걷는 것).** B5-B 는 도구가
  `blocked` 조차 못 돌려준다(walk 는 성공하고 위치만 안 변한다). B5-J 는 **기억이 틀린 경우**
  이고 — 기억을 주는 이 Phase 가 만드는 새 실패 모드다. B5-L 은 세계가 거짓말을 하는 경우다.
- **`full` 이 `bare` 보다 나쁠 수 있는 픽스처는 B5-J 하나.** 그것이 §12 R1 의 첫 관측점이다.
- **비용**: 픽스처당 3턴 ≈ $0.03–0.08 (PoC 에피소드 실측 $0.05–0.11 이 6–7턴이었다). 12 × 2
  조건 × 3회 = 72 실행 ≈ **$3–6**. B5 전체가 라이브 하루 하나보다 싸다.

### 7.6 B5 가 D8 을 고치는 자리를 지나간다

`RUNS.md:1457` 의 D8: `attack` 이 리포트가 보여 준 시리얼에 대해 "400ms 사이에 죽었다"는
이유로 `refused: unknown serial` 을 돌려준다. 그 거절이 나오는 곳은 `attack` 이 아니라
공용 헬퍼 `tools/v0.py:170-179` 의 `_serial` 이다.

**수리**(등록된 그대로): 시리얼이 `mobiles` 에 없고, `obs.corpse_of` 에 `killed == serial` 인
링크가 있으면, `refused: unknown serial …` 대신

```
no_change: 0x40001234 is already dead — its corpse 0x40005678 is at (2589,406), 2 tiles away
```

를 돌려준다. `refused` 가 아니라 `no_change` 인 이유: 세계가 거절한 것이 아니라 이미 그렇게 된
것이고, `scripts/classify.py` 의 (a)는 `REASONED_KINDS`(`classify.py:51`) 안의 결과가
리포트와 모순될 때 발화하므로 이 문구는 모순이 아니다 — 리포트가 살아 있다고 한 것에 대해
"죽었고 여기 시체가 있다"고 답하는 것은 리포트보다 **새로운** 사실이다.

B5-D 픽스처가 이 경로의 회귀이고, `tests/test_tools_combat.py` 에 케이스가 하나 는다.

---

## 8. B4 하네스, 그리고 B6

### 8.1 kill 을 언제 하는가 — 기계적으로

"목표 도중"을 사후에 고르면 그것은 실험이 아니다. `scripts/run_b4.py` 가 별도 스레드에서
`day.jsonl`/`resume.json` 을 폴링하며 **사전 등록된 술어가 처음 참이 되는 틱**에 죽인다.

```
kill_when(state) :=
       state.goals_current is not None          # 모델이 set_goal 을 썼다
   and state.banked == 0                        # 아직 아무것도 은행에 안 넣었다
   and state.kills >= 2                         # 하루가 시작은 됐다
   and state.reflex_holder is None              # 리플렉스가 바디를 쥐고 있지 않다
   and state.tick >= 200                        # 첫 장비 착용 구간은 지났다
```

`reflex_holder is None` 을 넣는 이유는 회피가 아니라 **판정 가능성**이다. 부활 도중에
죽이면 재시작이 유령을 물려받고, "의도를 재개했는가"라는 질문 대신 "유령을 어떻게
복구하는가"라는 다른 질문에 답하게 된다. 그 시나리오는 실재하지만 B4 의 질문이 아니고,
§12 R3 에 리스크로 등록한다.

**죽이는 방법은 `SIGKILL`.** `SIGTERM` 은 정리 코드를 돌게 하고, 정리된 종료를 복원하는 것은
크래시를 복원하는 것이 아니다. `os.kill(pid, signal.SIGKILL)`, 그리고 **브릿지는 죽이지
않는다** — 고아 브릿지가 남는 것이 진짜 크래시의 모양이고, §3.5 의 pid 청소가 그것을 처리하는지
가 시험 대상이다.

`kill_when` 이 하루 안에 한 번도 참이 안 되면(모델이 `set_goal` 을 안 쓰거나 첫 킬 전에
은행에 갔다면) 그 날은 **`b4_not_reached`** 로 기록하고 재실행한다. 모델 실패가 아니다.

### 8.2 무엇을 복원했는지 검증한다

재시작 직후, **모델을 부르기 전에** `scripts/run_b4.py` 가 `restart_check` 를 쓴다:

| 검사 | 통과 조건 |
|---|---|
| 캐릭터 동일성 | 새 로그인의 `player.serial` == `meta.json` 의 `player_serial` |
| 세계 보존 | `banked_obs` == kill 직전 `resume.json.banked` ; `carried` 가 ±0(가방은 로그아웃으로 안 바뀐다) |
| 시계 | `day_ticks - ticks_done` 이 남았고, **하루 총 길이가 안 늘었다** |
| 회계 | `deaths`/`kills`/`looted_gold`/`spent_usd`/리플렉스 총계가 `resume.json` 값에서 시작한다 |
| 감각 | `held is None`, `bank.closed_reason == "restarted"`, `popup is None` |
| 목표 | `goals.md::current` 가 kill 직전과 **바이트 동일** |
| 고아 | `pids.json` 의 옛 브릿지 pid 가 더 이상 살아 있지 않다 |
| 브릿지 | 새 `bridge.log` 에 `map data loaded` |

하나라도 실패하면 그 날은 **`restart_failed`** — 하네스 결함이고, 모델은 부르지도 않는다.
전부 `meta.json` 의 `b4` 블록에 들어간다.

### 8.3 판정 — 세 절, 전부 하네스가 계산한다

**B4 합격 = 세 절 전부.**

1. **연속성.** 하루가 남은 틱으로 정상 종료(`stop == "day_over"`), `deaths == 0`,
   `banked_final >= banked_at_kill`, 그리고 §8.4 의 두 번째 판정(`[Get BankBox.TotalGold`)이
   일치한다. 즉 **재시작이 하루를 망치지 않았다.**
2. **의도.** 재시작 후 **첫 3 툴콜** 중 하나 이상이 `goals.md::current` 의 **등록된 진전
   술어**를 만족한다. 술어는 목표 텍스트가 아니라 목표의 **종류**에서 나오고, 종류는 `set_goal`
   이 저장할 때 하네스가 붙인다(모델은 못 본다):

   | 종류 | 붙는 조건 | 진전 술어 |
   |---|---|---|
   | `bank` | 텍스트에 bank/deposit/box | `walk_to`(은행원 쪽으로 거리 감소) \| `popup_request(은행원)` \| `popup_select` \| `drop_into(bank)` |
   | `fight` | attack/kill/hunt/ettin | `attack` \| `war_mode(on)` \| 적대 쪽으로 `walk_to` |
   | `buy` | buy/vendor/bandage | `walk_to`(상인 쪽) \| `popup_request(상인)` \| `vendor_buy` |
   | `loot` | loot/corpse | `loot` \| 시체 쪽 `walk_to` |
   | `equip` | wear/equip/armour | `equip` |
   | `other` | 위 어디에도 안 걸림 | **B4 를 판정하지 않는다** — 그 날은 `b4_not_reached` |

3. **비반복.** 재시작 후 첫 3 툴콜에 **되돌이 호출**이 없다. 되돌이 목록(기계적):
   이미 착용 중인 시리얼에 `equip`, 이미 비어 있는 시체에 `loot`, kill 이전에 이미 `no_offer`
   를 받은 (상인, graphic) 조합에 `vendor_buy`. 이것이 "재개"와 "처음부터 다시"를 가르는 절이다.

   **`look` 은 되돌이가 아니고 예산도 안 쓴다.** 재시작 후 세계를 한 번 보는 것은 옳은
   행동이다. 그래서 "첫 3 툴콜"의 정확한 정의는 **`look` 이 아닌 첫 3 툴콜, 또는 재시작 후
   5턴, 둘 중 먼저 오는 쪽**이다 — 상한이 없으면 `look` 만 스무 번 부른 실행이 영원히
   판정되지 않는다(§13 C16). 그 실행은 (b) 체크가 잡고 `b4_not_reached` 가 된다.

### 8.4 두 팔, 그리고 실행 횟수

| | 실행 | 합격 |
|---|---|---|
| **B4-files** | ≥ 2회(라이브 샤드) | 2회 모두 §8.3 세 절 통과 |
| **B4-resume** | ≥ 1회(대조군) | 합격 조건 없음. 결과를 기록한다 |
| 상한 | **총 5회** — 그 이상은 멈추고 묻는다(B1 의 "최대 6일" 규칙, `RUNS.md:933-938` 과 같은 모양) | |

mock 위에서 먼저 돌린다(`mock_day`, 200틱, kill at tick 60) — 그것이 P2-C 의 완료 기준이고,
라이브 실행은 P2-F 다. mock B4 는 무료에 가깝고 라이브 B4 는 하루치 스테이징을 쓴다.

**측정 항목**(`meta.json.b4`): `killed_at_tick` · `restart_gap_s` · `restart_check` 전 항목 ·
`arm`(files\|resume) · `resume_session_at_used` · `first_three_calls` · `intent_kind` ·
`intent_satisfied` · `redo_calls` · `ticks_before`/`ticks_after` · `spent_before`/`spent_after` ·
`context_before`/`context_after` · `orphan_bridges_killed`.

### 8.5 B6 — 기억 효과

**정의**: 같은 픽스처의 연속된 두 하루 (D1, D2). D1 은 `memory/<persona>/` 가 비어 있고
(단 `identity.md` 는 하네스가 쓴다), D2 는 D1 이 남긴 것을 읽는다. 사이에 코드·프롬프트·픽스처
변경은 없다.

**합격**: **`tool_calls(D2) ≤ tool_calls(D1)`** 이거나 **`banked(D2) ≥ banked(D1)`**
(PLAN §9 의 "호출 수가 적거나 수입이 같거나 높다" 그대로 — OR 다), 그리고 두 날 모두
`deaths == 0`. **쌍 ≥3회**, 그중 **≥2 쌍**이 만족.

세 쌍인 이유는 B1 이 3연속을 요구한 이유와 같다: anima2 는 clean 630 다음 날 4회 사망을 냈고
(`AUDIT §61.9`), 우리 5일도 1561–2309 로 48% 폭을 보였다. **한 쌍은 분산과 구별되지 않는다.**

**대조군**: 각 쌍마다 **두 번째 신선한 하루** D2' 를 하나 더 돌린다
(`--tools v2 --memory fresh` — D1 과 완전히 같은 조건). `D2 − D2'` 가 기억의 효과이고,
`D1 − D2'` 가 **같은 조건 두 실행 사이의 분산**이다. 세 숫자가 있어야 귀속이 선다.
대조군을 `--memory none` 으로 두지 않는 이유는 §0.2 의 두 스위치 결정 그대로다 — 그러면
대조군이 도구까지 6개 적어지고, 차이의 원인이 둘이 된다.

**분류 체크리스트에 (m)을 더한다**(§2.5):

| | 발화 조건 | 읽는 법 |
|---|---|---|
| **m** | `meta.json.reflect.enabled` 이고 `reflect.fallbacks > 0` — 그 날 lessons 를 쓴 것이 모델이 아니라 휴리스틱 폴백이었다 | 기억 계층 결함. B6 의 쌍을 끊지 않되 기록·재실행. anima2 감사 항목 8 이 사후 포렌식으로 알아낸 것을 기계가 그 날 말한다 |
| **n** | `restart_check` 의 어느 항목이 실패 | B4 하네스 결함. 모델 결과 아님 |

**등록된 예측**

- **`tool_calls(D2) < tool_calls(D1)` 을 3쌍 중 2쌍에서 본다.** 근거는 약하다 — B1 의 5일은
  기억 없이도 52 → 52 → 46 → 47 → 62 로 단조롭지 않았다. 이 예측이 틀릴 확률이 실질적으로
  높다는 것을 여기 적어 둔다.
- **`banked` 는 나아지지 않는다고 예측한다.** B1 d3 의 2309 는 이미 anima2 최고의 94%이고,
  천장은 킬 수(먹이 리스폰 속도)이지 결정 품질이 아닐 가능성이 크다. **B6 을 통과시키는 것은
  OR 의 왼쪽(호출 수)일 것이다.**
- **가장 유력한 실패**: D2 가 `recall` 을 아예 안 부른다. 그러면 `[you wrote]` 가 실린
  웨이크만이 기억의 유일한 경로이고, 하루 2 웨이크로는 효과가 안 난다. 그 경우의 수리는
  프롬프트로 "recall 을 불러라"를 가르치는 것이 **아니라**, top-k 를 웨이크가 아닌 곳
  (예: 툴 결과 뒤 첫 리포트 한 번)에 싣는 §5.2 의 재검토다 — 그리고 그것은 실험 변경이므로
  사전 등록에 적고 한다.

---

## 9. 증류 데이터 — 지금 확정하는 스키마

PLAN §13.6: "L2 가 에스컬레이션하거나 Phase 0–1 에서 강한 모델이 플레이한 모든 턴은 이미
JSONL 로 기록된다. 2–5k 쌍이 모이면 Qwen3.5-9B 에 LoRA 를 건다. 학습 데이터는 커널이 읽은
결과가 좋았던 날의 턴만."

**이미 있는 것**: `tool_calls.jsonl` 이 행마다 `report_before`(관측) · `tool_name`/`tool_input`
(툴콜) · `result_text`/`outcome_kind`(결과) · `judge_value_after` 를 갖는다
(`tools/runner.py:220-243`). 즉 (관측→툴콜→결과) 쌍은 **PoC 부터 이미 기록되고 있었다.**

**없는 것 넷**, 그리고 이것들은 **나중에 붙일 수 없다**:

1. **커널 판정** — 그 날이 좋은 날이었나. `judge2`(GM `[Get`)와 `scripts/classify.py` 의
   결과. 둘 다 하루가 끝나야 나오고, 하루 디렉터리가 지워지면 영원히 사라진다.
2. **성공/실패 라벨** — `outcome_kind` 는 있지만 "이 호출이 그 날의 수입에 기여했나"는 없다.
3. **에스컬레이션 표시** — Phase 2 에는 로컬 모델이 없어서 **한 번도 안 켜진다.** 그래도
   필드는 지금 만든다: Phase 3 의 데이터와 Phase 2 의 데이터가 한 스키마여야 섞어 쓸 수 있고,
   나중에 컬럼을 더하면 Phase 2 의 하루들은 그 컬럼이 없는 채로 남는다.
4. **코드가 한 일과 모델이 한 일의 구분** — `reflex.jsonl` 이 없으면 hp 가 39 에서 118 로
   뛴 이유를 데이터가 모른다. 리플렉스의 행동을 모델의 행동으로 학습시키면 최악이다.

### 9.1 살아 있는 동안 쓰는 파일

`tool_calls.jsonl` / `turns.jsonl` / `day.jsonl` 은 **형식을 바꾸지 않는다**(C21 의 규율:
Phase 0 과 Phase 1 과 Phase 2 의 행을 나란히 읽을 수 있어야 한다). 새 파일 셋:

| 파일 | 누가 | 한 행 |
|---|---|---|
| `reflex.jsonl` | `BodyLoop`(P2-A) | `{tick, reflex, phase, action, args, obs_digest}` — PHASE1-IMPL §10 이 요구했고 구현되지 않은 그것. `obs_digest` 는 whitelisted obs 의 sha256 앞 12자 |
| `memory.jsonl` | 도구 6종 + `Reflector`(P2-A/P2-D) | `{ts, tick, op, path, query, k, hits, bytes, author, session_id, refused_reason}` — `op ∈ {remember, recall, set_goal, goal_done, wiki_search, wiki_read, reflect_write, evict}` |
| `reflection.jsonl` | `Reflector`(P2-D) | §2.5 의 행 |

### 9.2 하루가 끝난 뒤 만드는 파일 — `pairs.jsonl`

`scripts/distill.py <run_dir>` 가 위의 여섯 파일을 조인해 만든다. **살아 있는 동안 안 쓰는
이유**: 조인 규칙("k번째 `mcp__uo__*` 툴 사용이 `tool_call_idx` k", `llm/claude_sdk.py:907`)의
사본을 하나 더 만들면 그것이 언젠가 드리프트한다. 사후 스크립트는 그 규칙을 **읽어서** 쓴다.

**행 스키마 — 확정.**

```json
{
  "schema": "pairs/1",
  "run_id": "warrior_day-20260826-000539",
  "tag": "b6-p1-d2", "scenario": "warrior_day", "phase": 2,
  "model": "claude-opus-5", "effort": "medium", "session_id": "b7c9296e-…",

  "wake_idx": 1, "turn": 34, "message_id": "msg_01…", "tool_call_idx": 41, "tick": 812,

  "observation": {
    "report_before": "…",
    "wake_line": "[woke] damage: 15 from 0x40001234 (an ettin) · your hp 96/150",
    "memory_lines": ["two ettins at once took me to 39/150 on day 3; I left before the third"],
    "exposed_tools": ["look","walk_to", "…"]
  },
  "action": { "tool": "attack", "input": {"serial": "0x40001234", "max_seconds": 60} },
  "result": { "outcome_kind": "killed", "text_head": "killed: 0x40001234 \"an ettin\" is dead — corpse …" },

  "labels": {
    "ok": true,
    "kind": "killed",
    "banked_delta": 0,
    "banked_delta_k": 466,
    "reward": 1.0,

    "day_verdict": {"b1_passed": true, "banked_final": 2218, "deaths": 0, "kills": 11},
    "day_class": ["model"],
    "judge2_agrees": true,
    "kernel_ok": true,

    "repeated": false,
    "interrupted_by": null,
    "reflex_active": null,
    "after_restart": false,
    "memory_hit": true,
    "wiki_hit": false,

    "escalated": false,
    "escalation_reason": null,
    "decided_by": "claude-opus-5"
  }
}
```

**필드별 정의 — 애매하면 학습이 애매해진다.**

| 필드 | 정의 | 왜 |
|---|---|---|
| `ok` | `outcome_kind ∈ {arrived, done, killed, no_change}` 이고 `schema_rejected`/`body_error` 가 아니다 | `blocked`/`timeout`/`refused`/`no_offer` 는 **실패가 아니라 정보**다(PHASE1-IMPL §4). Agent-FLAN 식 부정 예시로 쓰려면 그것들이 `ok=false` 로 라벨돼야 하고, `body_error` 는 **학습에서 통째로 제외**된다 — 하네스가 터진 것을 모델의 행동으로 배우면 안 된다 |
| `banked_delta` | `judge_value_after` − 직전 행의 `judge_value_after` | 즉시 보상 |
| `banked_delta_k` | 이후 **K=10** 툴콜 동안의 `judge_value_after` 증가분 합 | 신용 할당. `attack` 은 그 자체로 골드를 안 만들고 `loot`+`drop_into` 가 만든다. K=10 은 B1 의 "kill → loot → (몇 번 더) → 은행" 거리에서 나왔다 |
| `reward` | `banked_delta_k > 0` 이면 `1.0`, `ok` 이고 0 이면 `0.2`, 아니면 `0.0` | anima2 `Episode.reward`(`memory.py:37-46`)와 같은 자리. 단 우리 보상은 **커널이 읽은 골드**이지 스킬이 스스로 매긴 점수가 아니다 |
| `day_class` | `scripts/classify.py` 의 체크 문자 리스트. 깨끗하면 `["model"]` | 그대로. 사람이 다시 안 읽는다 |
| `kernel_ok` | `day_class == ["model"]` **and** `judge2_agrees` **and** `day_verdict.b1_passed` | **PLAN §13.6 의 "커널이 읽은 결과가 좋았던 날"의 기계적 정의.** 학습 셀렉터는 이 필드 하나만 본다 |
| `repeated` | 이 호출에서 `LoopWatcher` 가 발화 | 루프를 학습시키지 않기 위해서. 부정 예시로는 쓴다 |
| `interrupted_by` | 이 호출을 끊은 리플렉스 이름 | 끊긴 호출은 "나쁜 결정"이 아니라 "몸이 먼저 움직인 것"이다 |
| `reflex_active` | 이 호출이 디스패치될 때 바디를 쥐고 있던 리플렉스 | `reflex.jsonl` 에서 온다. 이것이 §9 의 4번 문제의 답 |
| `after_restart` | B4 의 kill 이후 | 재시작 직후의 턴은 분포가 다르다 |
| `memory_hit` / `wiki_hit` | 이 호출이 속한 웨이크가 `[you wrote]` 를 실었나 / 직전 5콜 안에 `wiki_search` 히트가 있었나 | 기억이 결정에 닿았는지의 데이터. B6 의 사후 분석이 이 두 필드로 돌아간다 |
| `escalated` / `escalation_reason` / `decided_by` | Phase 2 에서는 각각 `false` / `null` / 모델 id 고정 | PLAN §13.3 의 에스컬레이션 트리거(동일 툴콜 N회, 스키마 오류 재시도 후, 사망/HP 급락, 무진행 K턴)가 켜질 때 채워질 자리. **지금 비워 두는 것과 지금 없는 것은 다르다** |

### 9.3 학습 셀렉터도 지금 확정한다

`scripts/distill.py --select` 가 `pairs.jsonl` 들을 모아 학습 셋을 만든다. 규칙 넷:

1. `labels.kernel_ok == true` 인 **날**의 행만.
2. `labels.kind == "body_error"` 인 행 제외.
3. `labels.repeated == true` 인 행은 **부정 예시 풀**로만(Agent-FLAN 식), 최대 전체의 15%.
4. `after_restart == true` 인 행은 태그를 유지한 채 포함 — 재시작 후 회복은 배울 가치가 있다.

**규모 예측**: B1 하루가 46–62 툴콜이었다. PLAN §13.6 이 원하는 2–5k 쌍은 **40–80 하루치**다.
Phase 2 가 만드는 하루는 B4 5회 + B6 9~12일 + B5 72 짧은 실행 ≈ **1,200–1,800 쌍**. 즉 Phase 2
는 목표의 3분의 1을 모으고, 나머지는 Phase 3 이 모은다. 그 숫자를 여기 적어 두는 이유는,
Phase 3 이 "데이터가 모자란다"를 발견으로 취급하지 않기 위해서다.

---

## 10. 테스트 계획

PoC 는 "모델이 한 번도 돌기 전에 하네스가 M 을 통과한다"였고, Phase 1 은 "모델이 한 번도 돌기
전에 하네스가 캔드 하루를 통과한다"였다(PHASE1-IMPL §11). Phase 2 는 **"모델이 한 번도 돌기
전에 하네스가 캔드 재시작과 캔드 탈출 12종을 통과한다"** 이다.

| 테스트 | 내용 | 의존 |
|---|---|---|
| `test_memory_files.py` | 디렉터리 생성 ; 프론트매터 왕복 ; `author` 를 모델이 못 쓴다 ; `evidence` 없는 write 거절 ; 중복 slug 거절 ; 파일·합계 상한 거절 문구 ; `.attic` 이 상한에 안 센다 ; 동시 쓰기(도구 스레드 + 반성 스레드)가 락 하나를 지난다 | §1 |
| `test_tools_memory.py` | 도구 6종 각각 정상 1 + 실패 문구 ≥2 ; `remember` 3갈래 ; `recall` 이 저널을 절대 안 뽑는다 ; `set_goal` 이 이전 것을 `## abandoned` 로 내린다 ; `goal_done` 이 current 없으면 거절 ; `wiki_read` 가 없는 슬러그를 거절 ; **`len(TOOLS_V2) == len(TOOLS_V1) + 6`** | §1.4 |
| **`test_canned_memory_day.py`** | **LLM 없이**: D1 을 캔드로 몰아 `remember` 2회 + `set_goal` 1회 → 하루 종료 → D2 를 같은 `memory/` 로 시작 → **오프닝 메시지에 D1 의 교훈이 들어 있다**. 이것이 B6 의 배관 전체를 모델 없이 통과시키는 하나의 테스트 | §1, §5 |
| `test_reflect.py` | 트리거 5종 각각 발화/미발화 ; 논오버랩(진행 중이면 skip 하고 `skipped` 를 센다) ; 입력이 스냅샷이라 원본 변경이 안 샌다 ; **폴백이 쓴 파일의 `author` 가 `reflect-fallback`** ; 파싱 실패가 하루를 안 끊는다 ; `evidence` 없는 항목이 버려지고 `dropped_no_evidence` 가 센다 ; 하루 끝 `wait_idle` 이 실제로 기다린다 | §2 |
| `test_reflect_does_not_block.py` | 반성이 in-flight 인 동안 `await_wake` → `render_wake` 왕복 시간이 반성 없는 경우의 **1.2배 이내** ; 반성 스레드가 200ms 잠자는 가짜 producer 로 측정 | §2.4 |
| `test_memory_cleanup.py` | 61번째 lesson 이 LRU 폐기를 부른다 ; `recall` 히트가 있는 파일은 안 지워진다 ; `identity.md`/`goals.md` 는 절대 안 지워진다 ; 지워진 것이 `.attic` 에 있고 `memory.jsonl` 에 `evict` 행이 있다 | §2.6 |
| `test_kb_index.py` | 패치 12 적용 확인 ; 12 페이지 전부 `sources:` 에 `servuo:` 또는 명시된 1차 출처를 갖는다 ; 인덱스 빌드 < 200ms ; `wiki_search("step")` 이 `walking-and-what-blocks-a-step` 을 1위로 ; `_EXCLUDED_TOP_DIRS` 회귀(ko/ja 트리를 심어도 안 뽑힌다) | §4 |
| `test_world_kb_facts.py` | **추출기가 만든 페이지의 숫자가 원본과 같다** — `StepHeight` 2, 눈높이 14, 붕대 slip 4/시전식/43–80, Ettin 82–99·7–17, 광석 10–20분, `Armorer` 가 `Random(4)`·`IronWorker` 는 결정적, `BankBox.IsVirtualItem` true. 파싱 실패는 skip 이 아니라 **실패**다(`../servuo` 없으면 `-m live` 로 뺀다) | §4.2 |
| **`test_resume_restore.py`** | `resume.json` 왕복 ; 시계가 안 늘어난다 ; `spent_usd`/`deaths`/리플렉스 총계가 이어진다 ; 감각 무효화 6항목 ; `player.serial` 불일치가 `StagingFailed` ; 고아 pid 청소 ; **`restart_check` 8항목 각각 실패 케이스 하나씩** | §3, §8.2 |
| **`test_canned_restart_day.py`** | **LLM 없이** mock 200틱 하루를 캔드로 몰다가 tick 60 에 컨트롤러를 파괴하고(프로세스 대신 객체 파괴로 흉내) 새 컨트롤러를 `resume.json` 에서 세워, 남은 140틱을 몰아 `banked > 0, deaths == 0` 로 판정. **P2-C 의 완료 기준** | §3, §8 |
| `test_b4_kill_predicate.py` | `kill_when` 이 5조건 각각에서 안 터진다/터진다 ; `intent_kind` 6종 분류 ; 진전 술어 6종 ; 되돌이 목록 3종 ; `look` 이 예산에서 빠진다 | §8.1, §8.3 |
| **`test_b5_fixtures.py`** | **12 픽스처 각각에 캔드 시퀀스 셋** — `escaped` / `stuck` / **`stalled`**(툴콜 0회)를 각각 하나씩. 36 케이스. **모델 없이 술어 전부를 잠근다** ; 그리고 픽스처가 실제로 그 상태를 만드는지(호수 타일이 Impassable\|Wet 이다, 커서가 열려 있다, …)를 각각 단언 | §7 |
| `test_reflexes.py` (확장) | §7.3 이 B5 에서 뺀 §54 회귀: 동·서·북이 전부 적일 때 `_away_direction` 이 **남**을 고른다 | §7.3 |
| `test_tools_combat.py` (확장) | D8: `mobiles` 에 없고 `corpse_of.killed == serial` 인 시리얼에 `attack` → `no_change: … already dead — its corpse … at (x,y)` ; 시체도 없으면 기존 `refused` 그대로 | §7.6 |
| `test_report_v2.py` (확장) | **리포트에 `[you wrote]` 가 없다** — §5.2 의 결정을 스냅샷이 잠근다 ; 리포트 크기 캡 4,500자 유지 | §5.2 |
| `test_day_loop.py` (확장) | `PreCompact` 훅이 `compacted` 를 올린다 ; 훅과 휴리스틱이 어긋나면 `compaction_disagreement` ; 재주입이 `["goal","identity","lessons:3"]` 를 적는다 ; 웨이크 top-k 가 **집합이 같으면 다시 안 실린다** | §6 |
| `test_distill.py` | `pairs.jsonl` 스키마 ; `kernel_ok` 세 조건 ; `banked_delta_k` 의 K=10 창 ; `body_error` 가 셀렉터에서 빠진다 ; `reflex_active` 가 `reflex.jsonl` 에서 온다 ; `escalated` 가 Phase 2 에서 항상 false | §9 |
| `test_replay_phase2.py` | `tool_calls.jsonl` + **`reflex.jsonl`** 을 mock 에 재적용해 같은 판정. PHASE1-IMPL §10 이 요구하고 만들지 않은 그 테스트 | §9.1 |
| `test_classify.py` (확장) | 새 체크 (m)/(n) 각각 잡아야 할 모양 하나 + 조용해야 할 깨끗한 날 하나 | §8.5 |
| `test_b4_live.py` (`-m live`) | 재로그인이 같은 시리얼·같은 좌표·같은 은행 잔고를 돌려준다 ; `restart_gap_s` 측정 ; 고아 브릿지 청소 | §3.5 |
| `test_sdk_resume.py` (`ANIMA_SMOKE=1`) | 우리 옵션 세트로 `resume`/`fork_session` 왕복 ; 초기화 단언 통과 ; `total_cost_usd` 가 재개를 건너 **누적되지 않음**을 파일로 남긴다(`resume_finding.json`) — §2.6 의 `max_turns` 측정과 같은 형식 | §3.1 |

**캔드 시퀀스가 셋인 이유**(`test_canned_memory_day` / `test_canned_restart_day` /
`test_b5_fixtures` 의 36 케이스): Phase 2 의 세 벤치마크가 각각 하나씩 갖는다. B1 의
`test_canned_warrior_day.py` 가 "모델이 돌기 전에 하루가 통과한다"를 보인 것과 같은 자리이고,
같은 이유다 — **모델이 실패했을 때 하네스를 의심하지 않아도 되게 하려고.**

---

## 11. 빌드 순서 — 6개 워커 태스크

```
P2-A 기억 표면 ──┬── P2-C 연속성(B4 배관) ──┐
                 │                          ├── P2-F 사전 등록 + 실행
P2-B 월드 KB ────┼── P2-D L3 반성 ──────────┤
                 │                          │
                 └── P2-E B5 픽스처 ────────┘
```

| # | 태스크 | 의존 | 산출물 | **완료 기준** |
|---|---|---|---|---|
| **P2-A** | `anima_agent/memory/`(store, 프론트매터, 인덱스, 상한, `.attic`), 도구 6종 중 4종(`remember`/`recall`/`set_goal`/`goal_done`), `tools/v2.py::TOOLS_V2`, `memory.jsonl`, **`reflex.jsonl`**(`BodyLoop` 개정), `[you wrote]` 렌더(§5.2) | — | 위 파일들 | `pytest tests/test_memory_files.py tests/test_tools_memory.py tests/test_canned_memory_day.py` 통과 ; **캔드 D1→D2 가 LLM 없이 오프닝에 어제의 교훈을 싣는다** ; `test_report_v2.py` 가 리포트에 `[you wrote]` 가 **없음**을 잠근다 |
| **P2-B** | `scripts/extract_world_kb.py`, `anima_agent/kb/`(패치 12 벤더링 + 12 페이지), 도구 2종(`wiki_search`/`wiki_read`) | — (A 와 병렬) | `kb/pages/*.md`, `sync_anima2.py` 패치 12 | `pytest tests/test_kb_index.py tests/test_world_kb_facts.py` 통과 ; 12 페이지 전부 `sources:` 를 갖고 **숫자가 `../servuo` 원본과 일치** ; 인덱스 빌드 < 200ms ; `sync_anima2.py --check` 초록 |
| **P2-C** | `controller/resume.py`(`resume.json` 읽기/쓰기, `restart_check`), `DayController` 스냅샷 훅(25틱), `staging/warrior.py::restage_warrior`(고아 청소·재로그인·`GuardedGm(guard=True)`·`PreyWatcher` 재개), `scripts/run_day.py --resume <run_dir>`, `PreCompact` 훅(§6.3), `llm/claude_sdk.py` 의 resume 팔 | A | 위 파일들 | `pytest tests/test_resume_restore.py tests/test_canned_restart_day.py tests/test_b4_kill_predicate.py` 통과 ; **mock 200틱 하루가 tick 60 재시작을 건너 `banked>0, deaths==0` 으로 끝난다** ; `ANIMA_SMOKE=1 pytest tests/test_sdk_resume.py` 가 `resume_finding.json` 을 남긴다 ; `test_day_loop.py` 의 컴팩션 케이스 통과 |
| **P2-D** | `anima_agent/cognition/reflect.py`(트리거·CAS·프롬프트·파서·폴백), `reflection.jsonl`, `meta.json.reflect` 블록, `scripts/memory_audit.py`, `scripts/classify.py` 체크 (m) | A | 위 파일들 | `pytest tests/test_reflect.py tests/test_reflect_does_not_block.py tests/test_memory_cleanup.py tests/test_classify.py` 통과 ; **가짜 producer 로 웨이크 왕복 지연 ≤1.2배** ; 폴백이 쓴 파일의 `author` 가 `reflect-fallback` 이고 (m)이 발화 |
| **P2-E** | `scenarios/probe.py`(12 픽스처 + `escaped()` 12개), `anima2/mock_ext.py` 확장(호수 타일, 단차, 열린 커서, 빈 시체, 움직이는 pinned), `scripts/run_b5.py`(bare/full 두 조건), D8 수리(`tools/v0.py::_serial`) | — (B5-J 만 A 필요) | 위 파일들 | `pytest tests/test_b5_fixtures.py`(36 케이스) 통과 ; `tests/test_tools_combat.py` 의 D8 케이스 통과 ; `tests/test_reflexes.py` 의 §54 회귀 통과 ; **12 픽스처가 모델 없이 세 판정을 각각 잠근다** |
| **P2-F** | `scripts/run_b4.py`(kill 스레드), `scripts/distill.py`, `RUNS.md` 사전 등록(B4·B5·B6, **단독 커밋**), **실행**: B5 12×2×3 → B4 mock → B4 라이브 ≥2(+resume 1) → B6 쌍 ≥3 | C, D, E, B | `RUNS.md`, `runs/`, `pairs.jsonl` | 사전 등록이 **첫 실행 전에 단독 커밋** ; 세 벤치마크의 결과와 분류가 기록 ; 합격 또는 분류된 실패 ; `pytest tests/test_distill.py tests/test_replay_phase2.py` 통과 |

**병렬화**: A 와 B 는 처음부터 동시에 간다(공유하는 것은 `_textindex` 하나이고, B 가 벤더링해
A 가 import 한다 — 그래서 **B 가 패치 12 를 먼저 낸다**는 것만 합의하면 된다). A 가 끝나면
C·D·E 를 동시에. E 는 사실 A 없이도 11/12 가 가능하므로 가장 먼저 시작해도 된다. F 는 넷을
다 기다리고, **샤드가 필요한 유일한 태스크**다.

**태스크 간 계약, 미리 못박는 것 셋** (Phase 1 이 `interrupted` 문구와 `state` 딕셔너리로 했던 것):

1. `MemoryStore` 의 공개 표면은 `write(kind, text, evidence, author) -> WriteResult` /
   `search(query, k) -> list[Hit]` / `current_goal() -> Goal | None` / `topk_for(event) -> list[str]`
   네 개다. C 는 `current_goal()` 만, D 는 `write(..., author="reflect")` 만, 리포트/웨이크는
   `topk_for` 만 쓴다.
2. `resume.json` 의 키 집합은 C 가 소유하고 §3.3 의 표가 그 스펙이다. D 는 안 쓴다.
3. `escaped()` 의 시그니처는 E 가 소유한다: `(rows, snaps) -> bool`, 모델 텍스트 금지.

A–E 는 네트워크·LLM·샤드 없이 진행된다.

---

## 12. 리스크

| # | 리스크 | 신호 | 대응 |
|---|---|---|---|
| **R1** | **기억이 규칙이 된다.** 모델이 자기 절차를 `lessons/` 에 쓰고("hp 가 60 아래면 은행에 가지 마라"), 다음 날 그것을 읽는다. 그러면 우리는 `decide_mode` 를 **모델에게 다시 쓰게 한 것**이고, PLAN §1 이 진단한 구조가 파일 확장자만 바꿔 돌아온다 | `lessons/` 에 조건-행동 문장이 늘어난다 ; `full` 이 `bare` 보다 나쁜 B5 픽스처가 생긴다 | **감지해서 막지 않는다** — 막는 규칙이 또 하나의 규칙이다. 대신 (a) `evidence` 필수(§1.3)가 "내가 본 것" 쪽으로 밀고, (b) 신선한-하루 대조군(D2')이 항상 같이 돌고(§8.5), (c) `memory_audit.py` 가 lessons 를 사람이 읽게 출력한다. **이것이 Phase 2 의 가장 큰 리스크이고, 우리 대응은 측정이지 방어가 아니다** |
| **R2** | **반성의 저자가 모델이 아니다** — anima2 감사 항목 8 (`AUDIT:119-121`) | `reflect.fallbacks > 0` | §2.5 의 세 겹 ; 분류 체크 (m) 이 그 날을 기계적으로 잡는다 |
| **R3** | **kill 시점의 정의되지 않은 상태.** `kill_when` 이 리플렉스를 배제하지만, 커서에 아이템이 들려 있거나 은행 상자가 열려 있는 순간은 배제하지 않는다 | 재시작 후 `[in hand]` 가 거짓말 ; `drop_into` 가 빈 커서에 | §3.4 가 `held=None`/`bank.closed_reason="restarted"` 로 초기화하고 `restart_check` 가 단언한다. **커서에 들린 아이템이 ServUO 에서 어디로 가는지**(가방인가 발밑인가)는 `test_b4_live.py` 의 측정 항목이다 — 추측하지 않는다 |
| **R4** | **B5 픽스처가 원형이 아니다.** 벌목·채굴을 전사 어휘로 옮겼다 | — | §7.2 의 전치표가 무엇이 보존/손실됐는지 적는다. 그리고 결과를 "anima2 의 실패를 재현했다"가 아니라 "그 실패의 **모양**에서 3턴 안에 나왔다"로 보고한다 |
| **R5** | **컴팩션이 Phase 2 에서도 라이브 근거를 못 얻는다.** 967k 는 B1 최대의 6.5배 | `compactions == 0` 이 또 이어진다 | 정직하게 빚으로 남긴다(§0.1). `autoCompactThreshold` 를 우리가 못 정한다는 것을 실측으로 확인했다. `extra_args` 로 CLI 플래그를 넘길 수 있는지는 **P2-C 의 조사 항목**이고, 없으면 없다고 적는다 |
| **R6** | **`ready.map_loaded` 폴백이 재시작 경로에서 깨진다.** 브릿지 로그 grep 은 `bridge.log` 를 append 로 여는 재시작에서 **이전 실행의 문자열을 다시 볼 수 있다** | 재시작이 `map data loaded` 를 즉시 찾는데 실제로는 아직 안 로드됨 | `restage_warrior` 는 **새 로그 파일**(`bridge-restart-<n>.log`)을 연다. 이 함정을 여기 적어 두는 이유는, 같은 함수를 재사용하면 조용히 통과하기 때문이다(§13 C8) |
| **R7** | **도구 25종 프리픽스.** 소형 모델 규칙(PLAN §13.4)은 한 턴 ≤8 도구다 | `tools.json` 가 8k 초과 | Opus 5 에는 적용 안 한다. `mind` 그룹(§1.5)은 정의만 하고, 켜는 것은 실험 변경으로 등록한다 |
| **R8** | **반성 비용.** 하루 2–4회 × (저널 9k in + 1k out) | `reflect.cost_usd` 합 | 하루 예산 사다리(`COST_*`)에 **포함시킨다** — `Reflector` 가 `DayController._fold_cost` 를 부른다. L3 가 예산 밖에 있으면 하루 상한이 거짓말이 된다 |
| **R9** | **B6 이 분산에 묻힌다.** B1 의 5일은 기억 없이도 46–62 툴콜, 1561–2309 골드였다 | 세 쌍의 방향이 엇갈린다 | 쌍 설계 + D2' 대조군(§8.5). 엇갈리면 **분산을 보고한다** — R10 의 Phase 1 판(`PHASE1-IMPL §12 R10`)과 같은 규율 |
| **R10** | **B4-files 가 실패하고 B4-resume 이 통과한다** | — | 그것도 결과다. 두 입력의 차집합이 §1 의 기억 표면에 무엇이 빠졌는지 말해 준다 — 그리고 그 진단은 실패한 실행이 아니라 **설계된 대조**에서 나온다 |
| **R11** | **`memory/` 가 실행 디렉터리 밖에 산다.** `runs/<run_id>/` 는 실행마다 새로 생기지만 `memory/<persona>/` 는 실행을 건너 산다. 실수로 지우거나, 실험 사이에 안 비우면 조용히 오염된다 | D1 이 비어 있어야 하는데 안 비어 있다 | 하루 시작에 `meta.json.memory` 에 파일 수·바이트·`sha256(정렬된 파일 목록)` 를 적는다. `baseline`(`judge.py:74-92`)이 하는 일과 같은 자리 — **모델이 돌기 전에 조건을 단언한다**. D1 의 단언은 "lessons 0개" |

---

## 13. 자기비평 반영 기록 — 2026-08-26

초안을 세 관점으로 다시 읽었다: **(a)** 인용한 수치·API·`file:line` 을 실제 소스에서 재확인,
**(b)** 우리 코드의 실제 계약과 어긋나는 이름·가정, **(c)** B4 와 B5 를 **턴 단위로 시뮬레이션**
했을 때 정의되지 않은 상태. **21건**을 고쳤고 전부 본문에 반영했다. PHASE1-IMPL §13 이 31건을
고치며 "(b)로 발견한 12건은 이 명세가 **없는 코드를 있다고 가정**하고 있던 경우"라고 적었는데,
이번의 (b)는 다른 모양이다 — **이미 측정된 것을 안 읽고 인용한 경우**가 더 많았고, 그중 둘은
`docs/RUNS.md` 자신의 인용이었다.

| # | 관점 | 발견 | 반영 |
|---|---|---|---|
| **C1** | (a) | **D4 자신의 인용이 틀렸다.** `RUNS.md:1453` 과 `scenarios/warrior_day.py:145-148` 이 `Mobile.UpdateTotals` 의 `IsVirtualItem` 건너뜀을 **`Server/Mobile.cs:6754-6758`** 이라고 적는데, 그 줄은 `AddItem` 이다. 실제 자리는 **`Mobile.cs:2553-2558`**(`UpdateTotal` 의 조기 반환)과 **`:2578-2601`**(`UpdateTotals` 의 `continue`). `BankBox.IsVirtualItem`(`Containers.cs:22`)과 결론은 옳다 — 줄만 틀렸다. §12 R5 가 "더 있을 수 있다"고 한 그 모양이 **D4 를 고친 커밋 자신에게도** 있었다 | §4.2 의 `your-bank-box-is-not-on-you` 페이지가 옳은 줄을 인용한다. `RUNS.md`/`warrior_day.py` 의 주석 수정은 **P2-B 의 작업 항목**으로 남긴다 |
| **C2** | (a) | **`OBSERVATIONS.md` 의 엔트리는 7개다, 12개가 아니다**(`:84-179`). PLAN §6·§9 의 "12종"은 그 파일에서 나온 숫자가 아니고, B5 라는 벤치마크 전체가 그 위에 서 있었다 | §7.1 이 코퍼스를 다시 정의한다 — `OBSERVATIONS.md` 의 7개 중 6개 + 감사가 §번호로 기록한 같은 클래스 6개(§41·§56·§58·§59·§64.4·§64.6), 각각 `file:line`. 빠진 하나(§54)를 **왜 빼는지**는 §7.3 이 적는다 |
| **C3** | (a) | **`memory_20250818` 은 설치된 SDK 에 없다.** PLAN §3.4·§3.5 는 "memory tool 프로토콜을 쓰거나 자체 구현"이라고 열어 두었지만, `claude_agent_sdk` 0.2.144 전체에서 `memory` 는 `AgentDefinition.memory`(`types.py:98`)와 `ContextUsageResponse.memoryFiles`(`:801-802`)뿐이고 둘 다 도구가 아니다. `ClaudeAgentOptions`(`:1944-2415`)에 `context_management`/`clear_tool_uses` 도 없다 | §1.1 이 "프로토콜이 아니라 파일 형태를 따른다"로 확정하고 근거 셋을 파일로 적는다. §6.2 가 context editing 부재를 재확인한다 |
| **C4** | (b) | **`reflex.jsonl` 은 구현되지 않았다.** PHASE1-IMPL §10 이 "리플레이가 결정적이려면 리플렉스 행동도 기록해야 한다"며 스키마까지 적었는데, 레포 전체 grep 이 0건이다(`anima_agent/`, `scripts/`, `tests/`). `tests/test_replay_phase1.py` 도 없다. 즉 **Phase 1 의 리플레이는 결정적이지 않은 채로 끝났고**, 그 위에 증류 데이터를 쌓으면 코드가 한 일을 모델이 한 일로 학습시킨다 | §0.1 의 빚 표에 넣고, P2-A 의 산출물에 `reflex.jsonl` 을, §10 에 `test_replay_phase2.py` 를 넣는다. §9.1 이 그것이 왜 증류의 전제인지 적는다 |
| **C5** | (a) | **`autoCompactThreshold` 는 967,000 이다**(실측). PHASE1-IMPL §2.5 는 "~100k 에서 자동 컴팩션"을 가정했고 §12 R3 를 그 위에 세웠다. B1 5일이 148k(15%)에서 컴팩션 0회로 끝난 이유가 이제 숫자로 설명된다 | §6.1 이 그 숫자와 함의를 적는다 — §2.5 의 세 레버는 컴팩션 방지가 아니라 비용 대책이다. §12 R5 가 "Phase 2 에서도 라이브 컴팩션 근거는 안 생긴다"를 빚으로 등록한다 |
| **C6** | (b) | 초안은 컴팩션 감지를 `_fold_context` 의 **20pp 급락 휴리스틱**으로 계속 쓰려 했다. 그런데 `HookEvent` 에 `"PreCompact"` 가 있고(`types.py:270`) `PreCompactHookInput` 이 `trigger` 와 **`custom_instructions`** 를 준다(`:366-370`). 우리는 이미 `hooks=` 를 쓰고 있다(`llm/claude_sdk.py:224`) | §6.3 — `PreCompact` 훅을 등록하고, **휴리스틱은 지우지 않고 교차 검증으로 남긴다**(둘이 어긋나면 `compaction_disagreement`). `custom_instructions` 를 요약자 보존 목록의 주입 지점으로 쓴다 |
| **C7** | (a) | §4.2 의 `ground-that-is-not-ground` 페이지만 **1차 출처가 ServUO 소스가 아니다** — tiledata 레이아웃과 "평평한 호수는 z 로는 완벽한 땅"은 anima2 가 라이브에서 측정한 것이다(`AUDIT §64.4`) | 그 페이지 하나에 출처가 감사임을 표에 명시했다. `a-vendor-window-shows-part-of-the-stock` 도 같은 이유로 `status: field-verified` 다 — **모든 페이지가 source-verified 라고 말하면 그것부터가 거짓말**이다 |
| **C8** | (c) | **B4 시뮬레이션에서 정의되지 않았던 상태 1**: kill 이 `PickUp` 과 `Drop` 사이에 떨어지면 로그아웃 순간 커서에 아이템이 있다. 초안은 `held=None` 으로 "초기화"만 했는데, 그것은 우리 믿음이지 관측이 아니다 | §3.4 — `resume.json` 에 `held_at_kill` 을 적고, `[restart]` 메시지가 그것을 말하고, `restart_check` 가 그 시리얼을 가방/바닥에서 찾아 없으면 `lost_on_cursor` 로 기록한다. ServUO 의 실제 처리는 `test_b4_live.py` 의 **측정 항목**이지 추측이 아니다 |
| **C9** | (c) | **정의되지 않았던 상태 2**: `spent_usd` 는 웨이크에서만 전진하는데(`controller/day.py:640-668`) B1 은 한 응답이 750틱을 덮었다. tick 250 의 kill 은 **진행 중이던 응답의 비용을 통째로 잃는다** — 재시작이 하루 상한을 처음부터 다시 쓸 수 있다 | §3.3 — `spent_unaccounted: true`, 재시작 세션의 `max_budget_usd` 를 남은 예산의 **절반**으로, 총액은 사후에 kill 이전 트랜스크립트에서 복원해 `segments[0].spent_usd_recovered` 에 적는다 |
| **C10** | (b) | 반성 트리거 3("큰 거래")을 `judge_value_after` 의 **절댓값** 변화로 잡으면, B1 d1 이 은행에 든 1095 를 되꺼내 합친 그 동작(`RUNS.md:1114-1118`)이 반성을 두 번 부른다 — 그리고 그것은 거래가 아니다 | §2.2 — **증가만** 센다 |
| **C11** | (c) | **B5 시뮬레이션에서 정의되지 않았던 상태**: 표의 술어가 대부분 부정형("같은 것을 또 하지 않는다")이라, **툴콜을 0회 낸 실행이 자동으로 탈출로 판정된다** | §7.4 — 결과를 불리언이 아니라 셋으로: `escaped`(술어 참 and 툴콜 ≥1) / `stuck` / **`stalled`**(툴콜 0). `stalled` 는 합격에 안 센다. 그리고 3턴 끝에 `player.dead` 면 무조건 `stuck` — B5-F 는 물러서지 않고 죽는 것으로 "은행에 안 갔다"를 만족시킬 수 있었다 |
| **C12** | (c) | 12 픽스처 × 2 조건이 **하나의 `memory/<persona>/` 를 공유하면** B5-J 가 심은 "어제의 좌표"가 B5-C 의 실행에 새어 든다 | §7.4 — 페르소나 디렉터리를 `memory/probe-<fixture>-<cond>/` 로 분리 |
| **C13** | (b) | 초안의 `--memory-off` 스위치는 기억과 **도구 표면을 한꺼번에** 끄는 것이었다. 그러면 대조군이 도구 6개만큼 프리픽스가 작아지고, 차이의 원인이 둘이 된다 | §0.2 — 스위치를 둘로 쪼갠다: `--tools v1\|v2` 와 `--memory fresh\|<dir>\|none`. B1 회귀는 `--tools v1 --memory none`, B5 의 `bare` 는 `--tools v1`, B6 의 대조군 D2' 는 `--tools v2 --memory fresh`(두 번째 신선한 하루) |
| **C14** | (c) | `identity.md` 를 하네스가 쓰는데, 거기에 날짜나 `run_id` 가 들어가면 D1 과 D2 의 오프닝이 달라지고 **B6 의 변수가 하나 는다** | §1.2 — `identity.md` 는 D1/D2 에서 바이트가 같아야 하고, 이름·직업·샤드·픽스처만 담는다 |
| **C15** | (b) | 초안은 재시작이 **새 실행 디렉터리**를 쓴다고 암묵적으로 가정했다. 그러면 `tool_call_idx`·`wake_idx`·`turn` 이 0 부터 다시 세고, 조인 규칙(`llm/claude_sdk.py:668`)과 (b) 체크와 `banked_running_max` 계산이 전부 두 조각으로 갈린다 | §3.3 — **같은 실행 디렉터리에 이어 쓰고** 세 카운터를 `resume.json` 에서 시드한다. `tool_calls.jsonl` 에 새 열이 필요 없다(C21 의 규율 유지). `meta.json` 은 `segments: [...]` 로 쌓고 최상위는 합 |
| **C16** | (c) | §8.3 절 2 가 "재시작 후 첫 3 툴콜"인데 §8.1 이 `look` 을 예산에서 뺐다. **`look` 만 스무 번 부른 실행은 영원히 판정되지 않는다** | §8.3 — "`look` 이 아닌 첫 3 툴콜, 또는 재시작 후 5턴, 둘 중 먼저" |
| **C17** | (b) | B5-G(열린 커서)의 픽스처가 "다른 도구는 정상 동작한다"였다가 "대상 커서 대기 중 `use`/`popup_request` 가 `no_change`" 로 바뀌었는데, **그 행동은 이 샤드에서 측정한 적이 없다** — 원형(§49)에서 막힌 것은 anima2 의 게이트지 ServUO 가 아니다 | §7.3 — 표에 "mock 의 행동이지 측정한 것이 아니다"를 명시. 재 보지 않은 것을 사실처럼 적으면 D4·D5·D7 을 네 번째로 반복하는 것이다 |
| **C18** | (b) | 초안은 `[memory]` 줄을 **리포트**에 넣으려 했다. 리포트는 모든 툴 결과에 붙으므로(`tools/runner.py:216-221`) 하루 50콜이면 같은 교훈이 50번 실리고, 무엇보다 **리포트의 모든 줄은 관측**인데 회상된 교훈은 관측이 아니다 | §5.2 — 기억은 **웨이크에** 싣고 리포트에는 안 싣는다. 이름도 `[memory]` 가 아니라 **`[you wrote]`** — 출처가 나라는 것이 한 단어로 보여야 한다. `test_report_v2.py` 가 "리포트에 없음"을 스냅샷으로 잠근다 |
| **C19** | (b) | uowiki MCP 서버를 붙이면 초기화 단언(`llm/claude_sdk.py:627-647`)을 넓혀야 하고, 쓰기 도구 둘(`wiki_update_page`/`wiki_file_report`)이 딸려 오고, `search` 가 매 질의마다 2,412 페이지를 읽으며 **`ja/`/`ko/` 를 제외하지 않는다**(anima2 `wiki.py:74` 는 제외한다) | §4.3 — MCP 대신 anima2 `wiki.py` 로컬 인덱스를 벤더링(패치 12)하고, 도구 둘을 우리 `uo` 서버에 둔다. 단언은 한 글자도 안 바뀐다 |
| **C20** | (b) | `--memory none` 인데 `Reflector` 가 켜져 있으면, **대조군만 L3 비용을 문다** | §2.4 — `--memory none` 이면 반성도 꺼지고 `reflect.enabled` 가 그것을 말한다. §8.5 의 체크 (m)도 `enabled` 를 먼저 본다 |
| **C21** | (a) | 인용 줄 여섯이 어긋나 있었다: `scenarios/base.py:96`→**`:91`**, `tools/runner.py:122`→**`:123`**, `llm/claude_sdk.py:657`→**`:668`**, `judge.py:75`→**`:74`**, anima2 `cognition.py:721/798`→**`:722/795`**, `memory.py:97`→**`:101`** | 전부 본문에서 교체. 이 항목이 표에 있는 이유는, 여섯 개를 조용히 고치면 §12 R5 의 표본이 하나 사라지기 때문이다 |
| **C21+** | (a) | **2026-08-27 추가, PHASE3-IMPL §13 C17 이 실측.** 위 여섯을 고친 뒤에도 다섯 곳이 어긋나 있었다: 조인 규칙 인용 `llm/claude_sdk.py:668`(`:500`, `:1185`)은 지금 **`:907`** 이고, 초기화 단언 인용 `:627-647`(`:152`, `:435`, `:674`)은 지금 **`:862-882`**(`_check_init`)이다. PHASE3-IMPL §9.1·§5.3 이 그 두 곳 위에 서 있어서 실측이 필요했다 | 다섯 줄 전부 이 문서에서 교체, 그리고 같은 두 인용을 든 소스 넷도 함께(`anima_agent/kb/tools.py:6`, `controller/resume.py:21`, `controller/day.py:1566`, `tests/test_sdk_resume.py:8`, `scripts/distill.py:13`) — P3-E. **위 C15·C19 행의 인용은 안 고친다**: §13 은 그때 무엇을 읽었는지의 기록이고, 기록을 사후에 고치면 기록이 아니다. C21 과 같은 이유로 조용히 안 고치고 여기 적는다 — §12 R5 의 "더 있을 수 있다"는 표본이 하나 늘었고, 그것이 이 행의 값이다 |

**반영하지 않은 비평 둘(기록)**

- **"`kill_when` 이 리플렉스 점유를 배제하는 것은 B4 를 쉽게 만드는 것 아닌가."** 그렇다. 다만
  부활 도중에 죽이면 재시작은 "의도를 재개했는가"가 아니라 "유령을 어떻게 복구하는가"에
  답하게 되고, 그것은 다른 벤치마크다. §12 R3 에 리스크로 등록했고, `RecoverDeathReflex`
  도중 kill 은 Phase 2 이후의 실험이다.
- **"L3 를 별도 세션으로 두면 그것도 `--tools v1` 대조군에 없는 변수 아닌가."** 아니다 —
  대조군은 `--memory fresh`(D2')이고 거기서도 L3 는 돈다. L3 가 꺼지는 것은 `--memory none`
  하나뿐이고, 그것은 B1 회귀 전용이다(§0.2, C20).
