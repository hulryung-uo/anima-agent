# PoC 구현 명세 — 검토 결과와 실제 구현 방향

작성일 2026-08-25. `docs/POC.md`(PoC 계획)를 5개 관점의 병렬 리뷰(83건 발견) → 적대적 검증 2회(blocker/major 30건 전부 확정, 0건 반박, 정정 다수) → 이 명세 자체에 3차 비평(3 관점 58건, major 16건 확정, 1건 반박 — §15)에 걸어 나온 결과와, 그것을 반영한 **구현 명세**. 구현은 이 문서대로 한다. 원 계획의 목표·범위·시나리오 골격은 유지하고, 아래 세 축이 바뀐다.

1. **도구 계층의 구조** — SDK 독립적인 `ToolSpec` / `ToolRunner` / `BodyLoop`. Phase 1의 fast loop와 로컬 모델 백엔드가 재작성 없이 붙는다.
2. **도구 의미론 7건의 확정 수정** — 그대로 구현했으면 시나리오 M/S가 모델 탓이 아닌 하네스 탓으로 실패했을 것들.
3. **실험 방법** — 판정기·스테이징·LLM 없는 캔드 시퀀스 테스트·사전 등록 반증 체크리스트.

검토에서 **맞다고 확인된 것**(바꾸지 않음): 원안의 도구 9개가 전부 실제 Action/Observation에 대응 ; 은행 박스 가시성 의미론(첫 열림)이 Mock과 샤드에서 일치 ; 이 T2A 샤드에서 컨텍스트 메뉴 활성 ; 스키마 31 일치 ; SDK `tools=[]`·`permission_mode="dontAsk"`·훅·`model`·`effort` 실재 ; SDK/CLI에 도구 호출 타임아웃 없음(75초 실측) ; 구독 인증 경로(실측 2회).

---

## 1. 확정 결함과 결정

| # | 결함 | 증거 | 결정 |
|---|---|---|---|
| D1 | `ipc_body.default_bridge_path()`가 `parents[2]`로 브릿지를 찾아 복사 위치에서 깨짐 | `ipc_body.py:155-164` | 브릿지 경로는 명시 설정(`ANIMA_BRIDGE` env / `--bridge`), 기본값은 레포 루트 기준 `../anima-client/target/{release,debug}/anima-agent` ; 존재 테스트 |
| D2 | `pick_up(serial)`에서 amount 생략 시 **1개**만 듦(contract 기본값 1, 브릿지 `unwrap_or(1)`, mock의 `or item.amount`는 1이 truthy라 무효) | `contract.py:556-561`, `lib.rs:832-835`, `mock_body.py:429-451` | amount 생략 = **관측된 스택 전량**을 도구가 채움 ; 스택 분할 시 남은 쪽 새 시리얼 보고 |
| D3 | 커서에 든 아이템이 관측 어디에도 없음(mock은 `held`로 빠짐, 서버는 Internalize) → pick_up 후 골드가 "사라짐" | `mock_body.py:137`, ServUO `Mobile.cs` Lift | 도구 계층이 `held` 기록 유지(집기 후 시리얼이 items에서 사라지면 확정 ; `drop_into/drop_at` 후 재등장 또는 대상 컨테이너 수량 증가로 해제) ; 리포트에 `[in hand]` 줄 |
| D4 | 서버는 **걸음마다 은행 박스를 닫지만**(`Mobile.Move`), 박스 아이템은 관측에 남음 → M에서 통과한 순서가 S에서 조용히 바운스 | ServUO `Mobile.cs`, `Containers.cs`(`SendDeleteOnClose` 기본 false) | 도구 계층이 열림/닫힘 추적 — **열림은 저널 "Bank container has N items, M stones"(`Containers.cs:46-51`)로 확정**, 모든 이동에 closed ; `drop_into`는 settle 후 **관측된** 컨테이너로 판정·바운스 보고 ; 닫힘 트리거는 **도구가 보낸 모든 `Walk`(막힌 것·회전 포함)과 WalkTo 중 관측된 위치/방향 변화** ; mock도 같은 저널 줄(화자 = **플레이어**)을 내고 Walk 시 닫음 |
| D5 | `JournalEntry.from_dict`가 브릿지의 cliloc 해석 결과 `display`를 버림 | `contract.py:142-160`, `lib.rs journal_json` | `display`·`affix` 필드 추가 ; 리포트는 `display or text` |
| D6 | 저널 델타는 observe()마다 소비 → 도구 내부 폴링이 메시지를 삼킴 | `agent.rs journal[start..]`, `mock _journal_cursor` | 링버퍼 : 모든 observe는 `SensedBody`를 통해서만 ; 도구 결과에 "실행 중 저널", `look`에 "지난 look 이후 저널" |
| D7 | 판정기가 M에서 박스 시리얼 하드코딩, S에서 "우리 박스" 미정의, 베이스라인 단언 없음 | `obsview.py:87-93`, `live_bank_goal.py:561-572` | `judge.bank_deposit(obs)` = `obsview.bank_amount ≥ N and pack_amount == 0`, 두 시나리오 동일 ; 에피소드 내 **최대치** 기록 ; 시작 전 베이스라인 단언 실패는 "fixture failed"로 분류 |
| D8 | SDK 기본 `setting_sources=None`이 `~/.claude/settings.json`(훅 11개, effort xhigh, 플러그인 6개)을 세션에 끌어옴 | `subprocess_cli.py:719-720`, `types.py:2226` | `setting_sources=[]`, `strict_mcp_config=True`, `effort` 명시, `allowed_tools`는 `len(TOOLS_V0)`개 이름 명시 ; init 메시지에서 도구 목록 단언 |
| D9 | 동기 Body I/O가 SDK 이벤트 루프를 얼림 ; Body는 스레드 안전하지 않음 | `ipc_body.py _rpc`, `sdk_mcp_bridge.py` | Body는 **BodyLoop 스레드 하나가 소유** ; 도구는 Activity를 게시하고 Future를 기다림 |
| D10 | "as-is 복사"의 의존 표면이 상수 6개보다 큼(obsview→skills.craft, control→ipc_body, 스테이징→live_common) | import 목록 | `anima_agent/anima2/` 패키지로 **모듈명 그대로 벤더링** + `constants.py` + `spots.py` + 동기화 스크립트(SHA 기록) |
| D11 | Mock은 `WalkTo`를 무시 → `walk_to`가 바디 종류로 분기, M의 벽은 샤드가 안 쓰는 경로를 테스트 | `mock_body.py:208-221`, `movement.py:181-187` | Mock에 BFS 경로 드라이버 추가(`act(WalkTo)` 저장, `observe()`마다 1타일 전진) → `walk_to` 코드 경로 단일화 |
| D12 | 두 시나리오 모두 **이동을 검증하지 않음**(M: 12타일 = 팝업 사거리 ; S: 은행원과 인접) | 좌표 계산 | M: 은행원 (118,104) + 벽 ; S: 은행원에서 6–8타일 떨어진 열린 지면에 스테이징 |
| D13 | `walk_to` 도착 = 정확한 타일인데 은행원이 서 있는 타일은 점유(CantWalk) | `movement.py:198-203`, ServUO `CheckShove` | `reach` 인자(기본 **2**, 러스트 슬롭과 동일 ; 진입 시 이미 사거리면 즉시 arrived), 도착 = `chebyshev ≤ reach` ; 러스트 WalkTo는 `ROUTE_GOAL_SLOP=2`로 인접 타일에서 Done → 정지 시 `dist ≤ reach`면 arrived ; mock에서 mobile 타일 통과 불가(서버 `CheckShove`는 스태미나 만땅이면 밀고 지나감 — "영구 벽" 아님) |
| D14 | `walk(dir, steps)`: 샤드는 새 방향 첫 패킷이 **회전**(이동 없음), pump 없이 연속 전송은 드롭 | `movement.py:227-230`, anima-core walker | 타일 이동 수로 세는 루프(각 Walk 후 observe ; 방향만 바뀌면 재발행) ; 큐 5개(`MAX_STEP_COUNT`) 초과·deny 후 `Ok(false)`는 `ok:true`로 삼켜짐 ; `walk`는 진행 중 WalkTo를 취소함 ; 방향표를 도구 설명에 |
| D15 | 샤드의 은행원은 클릭 전엔 이름이 비어 있음(MobileIncoming에 이름 없음) | `anima-core net/game/mobiles.rs` | `look`이 이름 없는 근접 mobile에 `Click` 후 300ms pump — 관측 보조이지 규칙 아님 |
| D16 | 은행원 팝업은 **4항목** `[0] Open Paperdoll(3006123, r18) [1] Open Bankbox(3006105, r12) [2] Buy(3006103, r8) [3] Sell(3006104, r8)`(Banker→BaseVendor 폴스루) ; id는 이미 +3,000,000으로 도착 ; `flags&1`=비활성(사거리 밖) | `Banker.cs`, `BaseVendor.cs`, `Mobile.cs` | 이름은 `anima2/cliloc.py::resolve(id)`를 **도착한 id 그대로**(오프셋 계산 없음 ; Cliloc.enu 라벨은 "Open Bankbox") ; `(disabled)` 표시 ; `popup_select`는 비활성 항목 거부 ; mock 픽스처도 4항목 + flags |
| D17 | 조용한 서버 실패(사거리 밖 팝업 클릭, 2타일 밖 Lift, 접근 불가 Drop)에 저널이 없음 | `ContextMenuResponse`, `LRReason` 미노출 | 도구 결과가 **거리와 해당 사거리**를 사실로 포함 — 메뉴 자체는 ~18타일(update range)까지 오고, **선택**이 항목 사거리(Bank 12, Buy/Sell 8)에서 조용히 실패 ; Lift/Drop은 2타일 ; (선택) `recent_lift_rejects`를 계약에 노출해 사유 바이트 인용 |
| D18 | 컨테이너 안 아이템의 `distance`는 검프 좌표 기반(무의미) ; 남의 장비가 리포트에 섞임 | `agent.rs:1127-1140`, `mock _with_distance_i` | 분류는 **컨테이너 체인**으로만 ; obsview의 소유자 필터 헬퍼 사용 ; 바닥 아이템에만 거리 |
| D19 | 시리얼을 hex로 보여 주면서 스키마는 integer → 매 호출 32비트 변환 | — | 시리얼 인자는 문자열 `"^(0x[0-9A-Fa-f]{1,8}|[0-9]{1,10})$"`(hex·10진 모두 허용, `int(s,0)`) ; 관측에 없는 시리얼은 전송 전 `unknown serial — call look` ; 리포트는 `0x%08X` 고정폭 |
| D20 | 리포트에 지형이 없어 벽 우회가 장님 탐색 | PLAN §3.3 | `[map r=6]` ASCII (mock: `blocked` ; 샤드: `terrain.walk`) ; `walk_to`의 blocked 결과가 map을 가리킴 |
| D21 | 10분 벽시계를 아무것도 강제하지 않음 | SDK 옵션 목록 | `anyio.move_on_after(wall_s)` + `loop.cancel` + `client.interrupt()` + `body.set_deadline` ; 종료 사유 기록 (§9.3) |
| D22 | 스테이징 상수·순서 누락(로그인 순서, 15초 스로틀, GM 계정, pump 400/timeout 8, 계정명 규칙) | `live_bank_goal.py:263-319`, `live_common.py` | `staging/shard.py`로 블록 **그대로** 이식, 상수 원문 유지 ; `stage()`는 skills/items가 비어도 호출(원거리 텔레포트 우회 로직) ; 샤드에서는 subject·GM 모두 **pump 400ms**(PLAN의 200ms는 fast loop 목표치, PoC는 400) |
| D23 | 브릿지 stderr 미수집 → 맵 데이터 미로드 시 WalkTo가 조용히 무동작 | `agent.rs` data_dir 인자 | (1) 브릿지 `ready` 이벤트에 `map_loaded: bool`, `data_dir` 추가(`agent.rs:181-187`, 작은 변경 — stdout에서 기계 검사) ; (2) `IpcBody.spawn(data_dir=, stderr=<파일>)` — PIPE 금지(미소비 시 교착) ; `body.ready["map_loaded"]` 단언 |
| D24 | LLM 없는 캔드 시퀀스 테스트 없음 → 실패 귀속 불가 | — | Day 2에 `test_canned_bank_trip`(양성 2: 팝업 경로·`say` 경로 + 음성 4) ; Day 4 사전에 anima2 B3 게이트 1회 |
| D25 | 반증 분기가 사전 등록되지 않았고 "도구 의미론 버그" 클래스 누락 | POC §6 | RUNS.md에 실행 횟수·합격 규칙·기계적 분류 체크리스트 |
| D26 | `turns.jsonl` 내용 미정의 ; PostToolUse 훅만으로는 관측→툴콜→결과 쌍이 안 나옴 | SDK 훅 입력 | 레코드 스키마 §9.4 ; 메시지 스트림 + 도구 계층에서 기록, 훅은 교차검증용 |
| D27 | 시스템 프롬프트에 규칙이 아닌 **UI 사실**(시리얼, 중첩, 커서, 메뉴, 방향, 사거리)이 없음 | — | "감각 읽는 법" 블록 ~120토큰 (§8) |

minor 38건 중 채택: `use` 설명 정직화(NPC에는 무효), `say('bank')`도 샤드에서 박스를 여는 두 번째 경로(mock에도 모델링), notoriety 7단계 표, `wait`는 200ms observe 루프(8초 타임아웃 회피), `is_error`는 스키마/연결 오류에만, `say`에 `mode` enum 지금 추가, popup_select settle 3틱(anima2 `BANK_SETTLE_TICKS`), 판정은 `max_turns` 도달과 무관하게 항상 실행, `turn = 모델 호출 1회`로 정의, 리포트 관측 키 화이트리스트.

---

## 2. 패키지 레이아웃

```
anima-agent/
  pyproject.toml            # python>=3.12, claude-agent-sdk, pyyaml, jsonschema, pytest, ruff
  anima_agent/
    anima2/                 # anima2에서 벤더링 (모듈명 그대로 → 상대 임포트 유지)
      __init__.py (생성: 빈 파일 — 원본은 agent/cognition을 임포트하므로 복사 금지) contract.py body.py ipc_body.py mock_body.py geometry.py obsview.py
      control.py live_common.py cliloc.py
      constants.py          # BACKPACK_LAYER BANKBOX_LAYER GOLD_GRAPHIC BUY/SELL/BANK_CLILOC PICKUP_RADIUS
      spots.py              # TRADE_SMITH_SPOT TRADE_HUB BANKER_SPOT (profession.py에서 상수만)
      VENDORED.json         # {"anima2_sha": "...", "files": [...], "patches": [...]}
    body/
      loop.py               # BodyLoop(스레드), Activity, Outcome, run_activity
      activities.py         # WalkToActivity WalkStepsActivity OneShot PopupSelectActivity DropActivity WaitActivity
      sensed.py             # SensedBody: journal ring · held · bank open/closed · last_actions · name clicks · terrain
    obs/
      report.py             # SituationReport.render(...)
      labels.py             # cliloc→이름, layer→이름, notoriety→이름 (UI 텍스트, 규칙 아님)
      terrain.py            # terrain.walk 창 → ASCII map
    tools/
      spec.py               # ToolSpec, ToolResult, to_sdk_tool / to_openai_tool / to_anthropic_tool
      runner.py             # ToolRunner.dispatch: jsonschema 검증 → spec.run → 리포트 부착 → 기록
      v0.py                 # TOOLS_V0: 11개 (§7) — 개수는 코드에서 len(TOOLS_V0)로만
    llm/
      backend.py            # Backend Protocol, TurnRecord, EpisodeResult
      claude_sdk.py         # ClaudeSdkBackend
      openai_compat.py      # (PoC 이후) llama.cpp / LM Studio / Qwen-Flash
    judge.py                # bank_deposit(obs, *, min_gold) -> Verdict
    runlog.py               # RunLogger(run_dir): meta.json, tool_calls.jsonl(ToolRunner), turns.jsonl(백엔드), bridge.log
    scenarios/
      base.py               # Scenario(name, make_body, goal, system, judge, max_turns, wall_s)
      mock_bank.py          # 시나리오 M
      shard_bank.py         # 시나리오 S
    staging/shard.py        # stage_bank_scene(...) -> StagedScene  (live_bank_goal 블록 이식)
    controller/episode.py   # run_episode(scenario, backend) -> (EpisodeResult, Verdict)
  scripts/
    sync_anima2.py          # 복사 + 패치 + SHA 기록 (재실행 가능)
    run.py                  # --scenario mock_bank|shard_bank --backend claude_sdk --max-turns 30 ; 툴콜마다 한 줄 출력, 끝에 verdict + run dir
    replay.py               # runs/<id> 의 tool_calls.jsonl 을 mock 에 재적용
  tests/
    conftest.py             # bank_world(gold=250, banker_at=(118,104), wall=...) 픽스처
    test_vendored.py test_report.py test_tools_mock.py test_canned_bank_trip.py
    test_replay.py test_backend_smoke.py(네트워크 없으면 skip) test_live_handshake.py(마커 live)
  runs/<scenario>-<YYYYmmdd-HHMMSS>/   # meta.json tool_calls.jsonl turns.jsonl bridge.log gm_bridge.log system_prompt.txt tools.json transcript.jsonl
  docs/PLAN.md POC.md POC-IMPL.md RUNS.md
```

Phase 1은 `body/reflexes.py`, `watchers/`, `memory/`를 **추가**만 한다.

---

## 3. 벤더링 규칙 (`scripts/sync_anima2.py`)

- 원본: `../anima2/anima2/` 의 `contract.py body.py ipc_body.py mock_body.py geometry.py obsview.py control.py live_common.py cliloc.py`. 실행 시 anima2의 `git rev-parse HEAD`를 `VENDORED.json`에 기록.
- 패치(스크립트가 적용, 목록을 JSON에 기록):
  1. `from .skills.market import …` / `.skills.harvest` / `.skills.hunt` / `.skills.craft` → `from .constants import …` (mock_body 6곳, obsview 4곳).
  2. `ipc_body.default_bridge_path()`: `parents[2]` → `parents[3]`, 그리고 `ANIMA_BRIDGE` env가 있으면 우선. **세 시그니처 확장**: `IpcBody.spawn(+data_dir: str|Path|None=None → argv[5], +stderr: IO|None=None → Popen, PIPE 금지)` ; `ResilientIpcBody.spawn(+data_dir, +stderr)`가 `factory()`·`timed_factory()` 둘 다에 전달(재접속 후에도 stderr 유지) ; `GmControl.spawn(+stderr)` ; `ResilientIpcBody.set_deadline` 패스스루(교체 바디에 재적용) ; `IpcBody.observe(terrain_radius=6)`를 RPC에 포함. 테스트는 `inspect.signature`로 단언.
  3. `contract.JournalEntry`에 `display: str = ""`, `affix: str = ""`, `affix_prepend: bool = False` 추가, `from_dict`에서 `d.get`.
  4. `contract.Observation`에 `terrain: dict | None = None` 추가(`from_dict`: `d.get("terrain")` 그대로 보관). 와이어 형식: `{origin:[ox,oy], radius:r, side:2r+1, walk:"..#..", z:[...], doors:[[idx,serial],...]}`, 인덱스 `(y-oy+r)*side + (x-ox+r)`, `#`=통과 불가. mock도 정확히 이 dict를 r=6으로 낸다.
  5. `contract.Say`에 `mode: str = "normal"`(`to_dict`는 `normal`이 아닐 때만 `mode` 포함 — 브릿지 스키마와 호환).
  6. `mock_body.py` 확장(§10.2). 확장은 **별도 파일** `anima2/mock_ext.py`의 서브클래스 `RoutedMockBody(MockBody)`로 두어 원본 diff를 깨끗하게 유지.
- 함께 복사: anima2 `tests/test_contract.py`(19), `test_mock_body.py`(5), 그리고 `test_ipc_body.py` 중 **IpcBody 프로토콜 테스트만**(ready/spawn/timeout/restart/recovery — Agent/Persona/Planner/Skill에 의존하는 테스트는 AST 필터로 제외) — 스키마 31 잠금은 상수 비교가 아니라 이 테스트들이다. 패치 7: 복사한 테스트의 `anima2.` 절대 임포트 → `anima_agent.anima2.`. `scripts/sync_anima2.py --check`는 원본 SHA와 패치 적용 상태를 검증만 한다.
- 브릿지 측 1건(`../anima-client`, 별도 커밋, Day 3 오후 cargo build): `agent.rs` `ready` 이벤트에 `map_loaded`, `speech_loaded`, `cliloc_loaded`, `data_dir` 추가. 스키마 번호는 유지(관측/액션 JSON은 불변, `ready`는 핸드셰이크 메타).
- `tests/test_vendored.py`: 스키마 31 상수 일치 ; 패치 적용 여부(문자열 검사) ; `default_bridge_path()`가 존재 파일을 가리킴(브릿지 미빌드 시 skip).

---

## 4. 실행 모델 — BodyLoop / Activity / 도구 디스패치

**원칙**: Body(`IpcBody`/`MockBody`)는 **BodyLoop 스레드 하나**만 만진다. SDK의 asyncio 루프는 Body를 절대 직접 호출하지 않는다.

```python
# body/loop.py
@dataclass
class Outcome:
    kind: str            # arrived | blocked | timeout | done | rejected | interrupted
    text: str            # 사람이 읽는 한 줄 (도구 결과의 첫 줄이 됨)
    data: dict = field(default_factory=dict)

class Activity(Protocol):
    name: str
    deadline_s: float
    def start(self, sensed: "SensedBody") -> None: ...          # 첫 액션 발행 (예: WalkTo)
    def step(self, sensed: "SensedBody") -> Outcome | None: ... # observe 1회마다 호출 ; None = 계속

class BodyLoop(threading.Thread):
    """observe → (reflexes: PoC에서는 빈 리스트) → 현재 activity.step → 결과 Future 해소."""
    period_s = 0.2
    def submit(self, activity: Activity) -> concurrent.futures.Future[Outcome]: ...
    def snapshot(self) -> SensedSnapshot: ...     # 마지막 관측 + 감각 상태의 불변 복사 (report용)
    events: queue.Queue[Event]                    # Phase 1용 자리 ; PoC에선 tool_done만
```

- 한 번에 활동 하나. `submit`은 이미 활동 중이면 `RuntimeError` (도구 계층이 직렬화하므로 발생하지 않아야 함).
- **틱은 바디가 정한다**: `BodyLoop.tick_s = body.pump_ms/1000`(S 0.4, M 0.2를 sleep으로, 테스트 0). 활동 예산은 전부 **틱** 단위로 쓰고 도구가 초를 틱으로 변환한다(settle 3틱 = 0.6s M / 1.2s S ; 스톨 6틱 = 1.2s / 2.4s — `movement.py:239`는 300ms 기준 보정이므로 400ms에서는 안전하되 느림).
- API: `submit(activity) -> Future[Outcome]` ; `cancel(reason)`(다음 틱에 현재 Future를 `Outcome("interrupted", reason)`으로 해소하고 활동 폐기 ; WalkTo 경로도 취소 — mock `cancel_route()`, 샤드는 현재 타일로 `WalkTo` 재발행) ; `stop(timeout)`(cancel → 정지 플래그 → join → 루프 스레드 종료 경로에서 `body.close()`) ; 예외 정책: 루프 안 Body 예외 → 현재 Future를 `Outcome("body_error", str(exc))`로 해소, `loop.dead=True`, 이후 `submit`은 `LoopDead` → 도구 결과 `body_error`. 유휴 상태에서도 루프는 계속 observe 한다(스냅샷이 항상 신선).
- 데드라인 두 겹: 활동마다 `deadline_ticks`(walk_to 60s, wait는 `seconds + 2틱`, 나머지 15s 상당) ; 에피소드 벽시계는 백엔드에서 **`anyio.move_on_after(wall_s)`**(SDK 전송 종료는 anyio 취소에만 보호됨 — `asyncio.wait_for` 아님) + `body.set_deadline(run_deadline)`으로 RPC 읽기도 같이 끊는다.
- 도구 → 루프: `ToolRunner.dispatch`는 `loop.submit(activity).result(timeout=deadline+5)`로 **차단**하고, SDK 래퍼는 `await anyio.to_thread.run_sync(runner.dispatch, name, args)`로 그것을 워커 스레드에 넘긴다. `ToolRunner`는 `threading.Lock`으로 dispatch를 직렬화(모델이 한 메시지에 툴 두 개를 넣어도 순서대로).
- 루프는 `IpcBody.observe()`(pump 200ms 포함)를 주기로 삼는다. `MockBody`는 즉시 반환하므로 루프가 `time.sleep(period_s)`로 속도를 맞춘다(테스트에서는 `period_s=0`).
- Phase 1에서 reflex는 `activity.step` **앞에** 끼어들고, 활동을 `Outcome("interrupted")`로 끝낸다. PoC에서는 리스트가 비어 있을 뿐 자리는 있다.

---

## 5. SensedBody — 관측 위에 얹는 감각 상태

Body는 관측을 주지만 "직전에 무슨 일이 있었나"는 주지 않는다. 그 상태는 **한 곳**에서 관리한다(D3, D4, D6, D15, D20).

| 상태 | 갱신 | 쓰임 |
|---|---|---|
| `journal: deque[(t, JournalEntry)]` | 모든 observe에서 `new_journal` 누적 ; `look_cursor` | 도구 결과 "실행 중 저널" ; `look`의 "지난 look 이후" |
| `held: HeldItem(serial, graphic, amount, from_container, from_pos) | None` | pick_up 후 시리얼이 items에서 사라지면 set(원위치 기록 — 바운스 판정용) ; drop 후 시리얼이 어떤 컨테이너에 재등장하면 clear ; 어디에도 없으면 유지 | `[in hand]` 줄, pick_up 중복 거부, drop 전제 |
| `bank: BankState(box_serial, opened_turn, item_count, closed_reason)` | **저널 "Bank container has N items, M stones"** 수신 시 open(N 기록) ; **모든 Walk/WalkTo 전진**에 closed ; 박스 아이템이 보인다는 것만으로는 open 아님 | `[bank box]` 줄 ("open (0 items), opened 1 action ago, you have not moved since" / "visible but CLOSED since you walked" / "never opened") ; drop 결과 |
| `last_actions: deque[ActionRecord](N=5)` | 도구마다 | `[last actions]` 줄 (행동 인식) |
| `names: dict[serial, str]` | `look`이 이름 없는 ≤12타일 mobile에 `Click` 발행 → 300ms pump(라벨은 "<임의 이름> the banker") ; 대안: `OplRequest` 후 cliloc 1050045 파싱 | `[nearby mobiles]` — 저장된 이름 그대로, "(Banker)" 태그 붙이지 않음 |
| `terrain` | 샤드: 관측 `terrain` ; mock: `blocked`/mobiles에서 합성 | `[map]` |
| `pos_history` | observe마다 | walk_to 스톨 감지, "moved since" |

인터페이스(루프 스레드에서만 호출):
```python
class SensedBody:
    def observe(self) -> Observation            # 유일한 observe 경로 ; 저널 링·pos_history·held 해소·bank 상태 갱신
    def act(self, action: Action) -> None       # 유일한 act 경로 ; Walk/WalkTo 발행 시 bank.closed_reason="walk"
    def snapshot(self) -> SensedSnapshot        # 불변 복사: obs, held, bank, journal_since(cursor), last_actions, names, terrain, pos_history
@dataclass(frozen=True) class HeldItem: serial:int; graphic:int; amount:int; from_container:int|None; from_pos:Position
@dataclass class BankState: box_serial:int|None; opened_turn:int|None; item_count:int|None; closed_reason:str|None
@dataclass class ActionRecord: tool:str; args:dict; outcome_kind:str|None; text:str|None; tool_call_idx:int
@dataclass class PopupState: menu:PopupMenu; fetched_at_dist:int; fetched_turn:int; stale:bool   # 위치 변화 시 stale
```
- `held` 해제 규칙(스택 병합 대비): settle 후 (a) 시리얼이 어디든 재등장, 또는 (b) 대상 컨테이너의 같은 graphic 합계가 `held.amount` 이상 증가 → 해제 ; (c) 시리얼 부재 + 원 컨테이너 수량 복귀 → 바운스. mock도 같은 graphic 스택에 **병합**한다.
- 이름 클릭: 에피소드당 시리얼별 1회(`names_requested`), 라벨 저널 줄(텍스트 == 이름)은 저널 섹션에서 제거, 3회 연속 관측에 없는 시리얼은 캐시 삭제.
- 저널 커서: **모든 도구 결과**가 커서를 전진시킨다(섹션명 `[journal since your last tool result]`) ; 링 200 ; 리포트에 12줄 + `(+N more)` ; 자기 시리얼 줄은 걸러내지 않는다("Bank container has …"는 **소유자(플레이어)** 명의로 온다).
`ActionRecord`의 outcome은 Activity가 아니라 `ToolRunner.dispatch`가 `spec.run` 뒤에 채운다. 도구·판정기·리포트는 raw body를 만지지 않는다.

---

## 6. Situation Report v1

관측 키 화이트리스트: `player, mobiles, items, new_journal(링버퍼 경유), pending_target, gumps, popup, terrain`. 나머지는 렌더 전에 버린다. 목록 캡: mobile 8, ground 10, 컨테이너당 12(같은 graphic은 합산).

```
[you] Anima (0x00000001)  hp 80/80  stam 40/40  pos (100,100) facing E  weight 12/120
[in hand] (nothing)                                  ← 또는: 0x00000800 gold x250 (lifted; drop_into <container> or drop_at x,y)
[nearby mobiles]
  0x00002001 "Bertram the banker"  at (118,104)  dist 18  invulnerable
[your backpack 0x00000401] (container, worn on you)
  0x00000800 gold x250
[worn] (nothing else)
[bank box] not visible                               ← 또는: 0x00000A01 (container, worn on you) opened 1 action ago, you have not moved since — 0 items
                                                     ← 또는: 0x00000A01 visible but CLOSED since you walked (drops will bounce; re-open it)
[ground within 3] (none)
[open ui] popup: none · target cursor: none · gumps: none
   또는: popup for 0x00002001 (fetched at dist 18): [0] Open Paperdoll  [1] Open Bankbox (disabled)  [2] Buy (disabled)  [3] Sell (disabled)
   또는: popup for 0x00002001 (fetched at dist 18 — STALE, you moved; request again)
[map r=6] (@=you  #=blocked  .=open  B=0x2001  ~=water)
  .......#.....
  ...@...#.....
  .......#..B..
[journal since your last tool result]
  Anima: Bank container has 0 items, 0 stones           ← 소유자 명의 시스템 메시지
[last actions]
  walk_to(118,104) → blocked: stopped at (104,103) after 4 steps; next step E → (105,103) is blocked; wall runs (105,98)–(105,106) — see [map]
  popup_request(0x2001) → menu with 2 entries
```

- 컨테이너 분류는 **체인**으로: `container == player` → worn ; `== pack` → backpack ; `== bank box` → bank box ; `None and dist ≤ 3` → ground ; 그 외 → `[other]` 소유자 시리얼별 개수 한 줄(남의 장비·남의 은행 박스·정체불명 컨테이너 — 아무것도 조용히 사라지지 않게). 거리는 mobile과 ground에만 ; **사거리 검사는 절대 `ItemView.distance`로 하지 않는다**(컨테이너 안 아이템은 검프 좌표) — 컨테이너 루트의 지상 위치로.
- 시리얼은 항상 `0x%08X`. 팝업 항목 이름은 `labels.cliloc_name()`(Cliloc.enu ; 실패 시 `#3006123` — 리포트에 `#<digits>`가 보이면 체크리스트 (f) "cliloc 테이블 누락 = fixture"). `[map r=6]`은 observe RPC의 `terrain_radius=6`으로 요청한 창을 그대로.
- 리포트는 **모든 도구 결과 끝에** 붙는다(push). `look`은 "갱신 후 리포트만"인 활동. 두 백엔드가 같은 텍스트를 본다(U1).
- 델타 표기: 직전 스냅샷과 비교해 새로 나타난/사라진 항목에 `+`/`-` 접두(리포트 크기를 늘리지 않는 선에서).

---

## 7. 도구 v0 명세 (`tools/v0.py`, 11개)

공통: 시리얼 인자는 `{"type":"string","pattern":"^(0x[0-9A-Fa-f]{1,8}|[0-9]{1,10})$"}`(도구가 `int(s,0)`) ; 허용 시리얼 집합 = `obs.mobiles ∪ obs.items ∪ {held.serial}` — 그 밖은 전송 전 거절(`unknown serial 0x…: not in current observation — call look`) ; `Outcome.kind ∈ {arrived, blocked, timeout, done, no_change, refused, bounced, interrupted, schema_rejected, body_error}`, `ok=False`는 `schema_rejected`·`body_error`에만 ; 모든 스키마 `additionalProperties:false` + `required` 전부 명시(strict) ; 결과 = `Outcome.text` + 실행 중 저널 + 리포트. `is_error`는 스키마 위반·연결 오류에만 ; blocked/timeout/bounced는 **정보**다.

| 도구 | 인자 | Activity / 의미론 | 결과 문구 예 |
|---|---|---|---|
| `look` | — | observe 1회 + 이름 없는 근접 mobile `Click` + 300ms | (리포트) |
| `walk_to` | `x,y,reach=2` | `WalkToActivity`: 진입 시 이미 `dist ≤ reach`면 즉시 arrived ; `WalkTo` 1회 발행 → observe마다 위치 델타 ; **6틱 정지 = 스톨**: `dist ≤ 2`(슬롭)면 탐욕 `Walk` ≤3보로 마무리, 아니면 재발행(≤3) → 탐욕 폴백 ; 도착 = `chebyshev ≤ reach`(기본 2 = 러스트 `ROUTE_GOAL_SLOP`) ; 종료 시(도착·timeout·blocked 모두) **경로 취소** ; 데드라인 60s. mock은 BFS 드라이버로 같은 코드 | `arrived: at (116,102), 2 tiles from (118,104) (that tile is occupied by 0x2001)` / `blocked: stopped at (104,103) after 4 steps; next step E → (105,103) is blocked; wall runs (105,98)–(105,106) — see [map]` / `timeout: moved 3 tiles, now (103,100)` |
| `walk` | `dir(0–7), steps(1–8)` | 각 스텝 `Walk` → observe로 타일 변화 확인(회전만 되면 1회 더) ; 3틱 무변화면 중단 | `moved 3 tiles E: (100,100)→(103,100)` / `moved 0: step N from (100,100) is blocked` |
| `say` | `text, mode=normal` | `Say` → 2틱 저널 수집 | `said "bank". journal: Anima: Bank container has 0 items, 0 stones` / `said "bank". no keyword response within 2 ticks (banker 14 tiles away; keywords need ≤12)` |
| `use` | `serial` | `Use` → 3틱 ; 설명: "double-click an ITEM (door, tool, container). NPCs: use popup_request/say" | `nothing observable changed` |
| `popup_request` | `serial` | `PopupRequest` → 최대 2s 대기(`obs.popup.serial == serial`) ; 거리 명시 | `menu for 0x2001 (dist 14): [0] Open Paperdoll [1] Open Bankbox [2] Buy (disabled) [3] Sell (disabled)` / `no menu within 5 ticks: 0x0401 offers no context menu` (≤18타일) / `no menu within 5 ticks (target 20 tiles away; menus arrive only within ~18)` |
| `popup_select` | `serial, index` | 마지막 관측의 팝업(같은 serial)에 인덱스 존재·활성 검증 → `PopupSelect` → **3틱 settle**(`BANK_SETTLE_TICKS`) → 변화 diff ; Bankbox 항목이면 저널 "Bank container has N items"로 `bank.open` 확정 | `selected [1] Open Bankbox on 0x2001. bank box 0x0A01 open (0 items) — container worn on you; drop target ok` / `selected [1] but no bank confirmation within 3 ticks (dist 13; this entry needs ≤12)` / `refused: entry [2] is disabled (out of range)` / `refused: this menu was fetched at dist 18 where [1] was disabled — you moved; call popup_request again` / `refused: no open menu` (선택은 항상 메뉴를 소비, `lib.rs:843`) |
| `pick_up` | `serial, amount?` | 관측에서 아이템 확인(없으면 `not visible`) ; ground면 `dist ≤ 2` 확인 ; `held`가 차 있으면 거부 ; **amount 생략 = 전량**, 초과분은 클램프 ; `PickUp` → 2틱 안에 시리얼이 사라지면 held set(원위치 기록) | `lifted 0x0800 gold x250 onto your cursor` / `lifted 100 of 250: remaining 150 gold is now 0x7F000001 in backpack 0x0401` / `cursor already holds 0x0800 — drop_into or drop_at it first` / `nothing happened within 1s: 0x0801 is 5 tiles away (lifting needs ≤2)` |
| `drop_into` | `container, serial?` | `held`가 있어야 함 ; `serial`은 선택(기본 `held.serial` ; 주면 `held.serial`과 같아야 — `cursor holds 0x0800, not 0x…`) ; container 허용 술어: `pack_serial` 또는 `bank_serial`(열림 여부는 settle 후 판정) 또는 컨테이너 체인이 플레이어에 뿌리내린 아이템 — mobile·미지 시리얼이면 거부 ; `Drop(container, x=y=65535)`(스택 병합) → 최대 3틱 settle → **관측된** 컨테이너로 판정 | `0x0800 gold x250 is now in bank box 0x0A01` / `bounced: 0x0800 is back in your backpack (bank box was closed — you walked after opening it; re-open it)` / `refused: 0x2001 is a mobile, not a container` |
| `drop_at` | `x?, y?, serial?` | ground 드롭 ; 기본 자기 타일·자기 z ; >2타일 거부 ; settle 후 위치 판정 | `0x0800 gold x250 is now on the ground at (100,100)` / `refused: (105,100) is 5 tiles away (ground drops need ≤2)` |
| `wait` | `seconds(1–10)` | `ceil(s/tick_s)`회 observe(데드라인 `seconds+2틱`) ; 변화 요약 | `waited 2s. changes: +bank box 0x0A01 visible` |

`walk_to`의 스톨/재시도 상수는 anima2 `GoTo`의 라이브 보정값(6/3)을 그대로 쓴다.

---

## 8. 시스템 프롬프트

```
You are Anima, a character living in Britannia (Ultima Online). You act only through the tools.
Goal: {goal}

How to read your senses (facts about the interface, not instructions):
- You are serial {player_serial}. Serials are opaque hex handles like 0x4001A3F7 — copy them verbatim from the report; never compute them.
- Things you carry are inside your backpack container (worn on you). Lines indented under a
  container are inside it. Any line marked "container" can be a drop target.
- Your cursor holds at most one item: pick_up lifts it, drop_into (needs only the container) or drop_at places it. You can walk and use menus while holding, but you cannot lift anything else until you drop it.
- A bank box accepts drops only while it is open; walking closes it (the report says so).
- A popup menu belongs to one object; answer by index; it closes after you choose.
- Directions: 0=N(y-1) 1=NE 2=E(x+1) 3=SE 4=S(y+1) 5=SW 6=W 7=NW. Lifting/dropping on the ground
  needs ≤2 tiles; menus ≤ about 12.
- Trust only tool results. Every result ends with a fresh situation report. Call look when unsure.
- One tool per message; read its result before the next.
```

`{player_serial}`은 첫 관측 후 `0x%08X`로 채우고, 렌더된 프롬프트를 `system_prompt.txt`에 쓴다. 절차("은행에 가려면 …")는 없다. 위 블록은 anima2가 스킬 코드 안에 상수로 박아 두던 UI 사실의 **선언**이다.

---

## 9. LLM 백엔드 인터페이스

### 9.1 ToolSpec (SDK 독립)
```python
@dataclass(frozen=True)
class ToolSpec:
    name: str; description: str; input_schema: dict
    run: Callable[[ToolCtx, dict], ToolResult]     # ToolCtx = (loop, sensed, report, log)
    read_only: bool = False
@dataclass
class ToolResult:
    ok: bool; text: str; outcome: Outcome | None = None; data: dict = field(default_factory=dict)
    def to_mcp(self): return {"content": [{"type": "text", "text": self.text}], "is_error": not self.ok}
def to_sdk_tool(spec, runner):     # 하나의 제네릭 팩토리 — 도구마다 래퍼를 손으로 쓰지 않는다
    async def h(args): return (await anyio.to_thread.run_sync(runner.dispatch, spec.name, args)).to_mcp()
    return SdkMcpTool(spec.name, spec.description, spec.input_schema, h)
def to_openai_tool(spec): ...      # {"type":"function","function":{...,"strict":True}}
def to_anthropic_tool(spec): ...   # {"name","description","input_schema","strict":True}
```
`ToolRunner.dispatch(name, args)`: `jsonschema` 검증(OpenAI 경로 ; SDK 경로는 SDK가 핸들러 **앞에서** 거부하므로 dispatch에 들어오지 않는다 — §9.3) → 락 → `snap = loop.snapshot()` (**`obs_before = snap.obs`**(§6 화이트리스트 키만), **`report_before = runner.last_report_text`**(직전 도구 결과에 붙인 정확한 문자열 ; 첫 호출은 None)) → `spec.run` → `judge_value_after = judge(loop.snapshot().obs).banked` → 리포트 렌더·부착(`last_report_text` 갱신 — 렌더는 결과당 정확히 1회, 로깅용 재렌더 금지) → `RunLogger.tool_call(...)` → 반환. 생성자: `ToolRunner(loop, sensed, tools, log, judge)`. 이름은 항상 정규명(`walk_to`), `mcp__uo__` 접두는 SDK 어댑터 밖으로 새지 않는다.

### 9.2 Backend
```python
class Backend(Protocol):
    name: str
    def run_episode(self, *, system: str, goal: str, tools: Sequence[ToolSpec], runner: ToolRunner,
                    max_turns: int, wall_s: float, log: RunLogger) -> EpisodeResult
@dataclass
class EpisodeResult:
    turns: int; tool_calls: int
    stop: Literal["done", "max_turns", "wall_clock", "error", "budget", "interrupted", "fixture_failed", "misconfigured", "body_error"]
    # ResultMessage 매핑: success→done, error_max_turns→max_turns, error_max_budget_usd→budget, aborted_*→wall_clock|interrupted ; 백엔드 이전 중단은 controller가 직접 구성
    usage: dict; backend: dict      # {"name","model","effort","cli_version","sdk_version","session_id"}
```
**turn = 모델 호출 1회** = 스트림에서 본 서로 다른 `AssistantMessage.message_id` 수(백엔드가 세어 RunLogger에 전달 ; SDK의 `num_turns`는 `backend.reported_turns`로 별도 기록).

### 9.3 ClaudeSdkBackend 옵션 (실측 기반)
```python
ClaudeAgentOptions(
    model="claude-opus-5", effort="medium",           # thinking은 건드리지 않음(adaptive)
    system_prompt=system,                             # str → Claude Code 기본 프롬프트를 대체(캐시 1.6k 실측)
    tools=[],                                         # 내장 도구 제거 (--tools "")
    mcp_servers={"uo": create_sdk_mcp_server("uo", "0.1.0", [to_sdk_tool(s, runner) for s in tools])},
    allowed_tools=[f"mcp__uo__{s.name}" for s in tools],   # 와일드카드 대신 명시
    permission_mode="dontAsk",
    setting_sources=[], strict_mcp_config=True,       # ~/.claude 설정·훅·플러그인 차단
    max_turns=max_turns, max_budget_usd=5.0,          # 명목값이지만 폭주 방지
    hooks={"PostToolUse": [HookMatcher(hooks=[crosscheck], timeout=5)]},
)
```
- 세션 시작 후 첫 `SystemMessage(init)`에서 `tools`가 정확히 11개 `mcp__uo__*`인지, `mcp_servers==[{"name":"uo","status":"connected"}]`인지 단언 ; 실패 시 에피소드 중단("harness misconfigured").
- 벽시계(코드로 확정 — interrupt와 드레인은 취소 범위 **밖**):
```python
with anyio.move_on_after(wall_s) as cs:
    async for m in client.receive_response(): record(m)
if cs.cancelled_caught:
    loop.cancel("wall_clock")
    with anyio.move_on_after(15): await client.interrupt()        # interrupt 자체의 제어 요청 타임아웃 60s
    async for m in client.receive_response(): record(m)           # ResultMessage(terminal_reason=aborted_*) 드레인
    stop = "wall_clock"
final = judge(loop.snapshot().obs); loop.stop(5)
```
- 훅 계약: `async def crosscheck(input: PostToolUseHookInput, tool_use_id: str|None, ctx) -> dict: …; return {}` (None 반환은 매 호출 오류). 텍스트는 `input["tool_response"]["content"][0]["text"]`(스모크에서 실제 형태 확인해 기록) ; `input["transcript_path"]`를 여기서 잡아 `transcript.jsonl`로 복사.
- **스키마 거부는 SDK가 핸들러 앞에서 처리**(`__init__.py:597-606`, `Input validation error: …`) → `ToolRunner` 기록이 없다. 백엔드는 ToolRunner 기록이 없는 `ToolResultBlock`을 `outcome_kind="schema_rejected", ok=False, result_text=<SDK 문구>, report_before=last_report_text, 리포트 미부착`으로 `tool_calls.jsonl`에 추가한다 ; OpenAI 어댑터는 같은 문구·같은 행 형태를 만든다 ; 훅 교차검증은 이 경우를 정상으로 본다.
- `receive_response()` 스트림에서 `AssistantMessage`(TextBlock/ThinkingBlock/ToolUseBlock)와 `UserMessage`(ToolResultBlock)를 `tool_use_id`로 짝지어 `TurnRecord` 작성 ; `ResultMessage`에서 usage/session_id/`permission_denials`(비어 있어야 함)/`RateLimitEvent`.
- 도구 결과 텍스트는 이미 `ToolRunner`가 기록했으므로 훅은 교차검증(같은 `tool_use_id`에 같은 텍스트)만.
- 스모크 테스트(`tests/test_backend_smoke.py`, 네트워크 없으면 skip): 이 옵션 그대로 2-도구 캔드 세션 ; `permission_denials == []`, 도구 2회 호출, 벽시계 < 60s. (실측: 0.2.144 SDK가 번들 CLI 2.1.239를 띄우며 구독 인증으로 동작 — `cli_path`로 시스템 2.1.241 지정 가능.)

### 9.4 기록 스키마 (`runs/<ts>/`)
- `meta.json`: scenario, backend dict, system prompt sha, tools sha, anima2 sha, bridge path/version, shard host, start/end, stop reason, judge verdict(final + running max), usage 합계, rate-limit 이벤트, bake-off 태그.
- 기록은 **두 파일, 두 작성자**: `tool_calls.jsonl`(ToolRunner, 행 = 도구 호출 1회: `{run_id, tool_call_idx, ts, tool_name, tool_input, obs_before, report_before, result_text, ok, outcome_kind, judge_value_after, judge_passed_after, duration_ms, journal_during[]}`)와 `turns.jsonl`(백엔드, 행 = 모델 호출 1회: `{run_id, turn, message_id, ts, assistant_text, thinking_text?, tool_uses:[{tool_use_id, name, input, tool_call_idx}], usage, wall_s}`). 조인: ToolRunner는 락으로 순차 실행하므로 k번째 `mcp__uo__*` ToolUseBlock = `tool_call_idx k` ; PostToolUse 훅(`tool_use_id` + input)으로 교차검증. 증류 쌍(관측 → 툴콜 → 결과)은 `tool_calls.jsonl` 한 행이다(PLAN §13.6). `run_id = f"{scenario}-{strftime('%Y%m%d-%H%M%S')}"`. 브릿지 재시작은 `meta.json`에 횟수·시점을 기록(체크리스트 (e) 해석용).
- `system_prompt.txt`, `tools.json`(스키마 원문), `transcript.jsonl`(SDK `transcript_path` 복사), `bridge.log`(stderr).
- **리플레이**: `scripts/replay.py runs/<id>` 가 `tool_calls.jsonl`의 tool_input을 순서대로 mock에 재적용해 같은 판정이 나오는지 검사(M에서만 결정적).

---

## 10. 판정, 시나리오, 스테이징

### 10.1 판정 (`judge.py`)
```python
def bank_deposit(obs: Observation, *, min_gold: int) -> Verdict:
    box = obsview.bank_serial(obs)                      # layer 0x1D and container == player.serial
    banked = obsview.bank_amount(obs, GOLD_GRAPHIC)
    carried = obsview.pack_amount(obs, GOLD_GRAPHIC)
    return Verdict(passed=box is not None and banked >= min_gold and carried == 0,
                   banked=banked, carried=carried, box=box)
```
- `controller/episode.py`가 `judge = partial(scenario.judge, min_gold=N)`을 `ToolRunner`에 넘기고, **ToolRunner가 매 도구 뒤** `judge_value_after`(scalar `banked`)와 `judge_passed_after`를 기록한다 ; controller는 행에서 running max만 집계한다. 에피소드 판정은 모든 종료 경로에서 `ResultMessage` 드레인 후 `judge(loop.snapshot().obs)`(루프가 유휴 중에도 observe 하므로 신선) → `loop.stop()`. 최종 관측 기준이되 running max와 브릿지 재시작 횟수를 함께 보고(재시작 없이 값이 떨어지면 바운스, 재시작이 있으면 fixture/transport로 분류해 재실행).
- 베이스라인 단언(에피소드 시작 전): `carried == N and banked == 0 and box is None`. 실패 → `stop="fixture_failed"`, 모델 실패로 세지 않음.

### 10.2 시나리오 M (`scenarios/mock_bank.py`, `tests/conftest.py::bank_world`)
- `RoutedMockBody`(mock_ext.py): 
  - `act(WalkTo)` → 8방향 BFS 경로 저장(`blocked` ∪ mobile 타일 ∪ bounds, 목표 슬롭 2 = 러스트 `ROUTE_GOAL_SLOP`) ; `observe()`마다 `_walk`로 1타일 전진(blocked/bounds 의미 동일) ; 도착·`Walk`·새 `WalkTo`에 경로 폐기(`contract.py:494`) ; 경로 없음이면 무동작(샤드의 `Done` 드롭과 동형 — `WalkToActivity`의 스톨/재시도 테스트용).
  - `_walk`: mobile 타일 통과 불가 ; 모든 Walk(막힌 것 포함)에 열린 은행 박스 **닫음**(`banker.opened=False`, 아이템은 남김 — 서버와 동형).
  - `PopupRequest`: ≤18타일이면 메뉴 응답(항목 `flags&1`은 **요청 시점** 거리로 계산·저장 — ServUO도 패킷 직렬화 시 range로 Disabled를 계산한다) ; `PopupSelect`: **항상 메뉴를 소비**(`lib.rs:843`), 요청 시 비활성이었거나 현재 사거리(Bankbox 12, Buy/Sell 8) 밖이면 효과 없음 ; Bankbox 선택 시 저널 "Bank container has N items, M stones"를 **플레이어 명의**(`JournalEntry(player.serial, player.name, …)`)로 발행.
  - `PickUp`: ground 아이템 `dist ≤ 2` 아니면 무시(원위치 기록) ; `Drop`: container가 자기 pack(및 그 안의 컨테이너)/**열린** box가 아니면 **바운스**(기록된 원위치로) ; mobile·미지 시리얼도 바운스 ; drop 시리얼 불일치는 **허용**(서버와 동형) ; 대상에 같은 graphic 스택이 있으면 **병합**(held 해제 규칙 (b) 테스트용) ; `cancel_route()` 제공.
  - `Say("bank")`: 12타일 내 banker면 박스 열고 같은 저널 줄(플레이어 명의) ; 밖이면 무응답.
  - `observe()`: `terrain` dict를 §3 패치 4의 형식 그대로 r=6으로 합성(blocked ∪ mobile 타일 = `#`).
  - 은행원 팝업: `[3006123 Open Paperdoll(r18), 3006105 Open Bankbox(r12), 3006103 Buy(r8), 3006104 Sell(r8)]` — 인덱스 1이 연다 ; 사거리 밖 항목은 `flags=1`.
- 기하 검산(BFS, 2026-08-25): 시작→은행원 chebyshev 18 ; 동쪽 탐욕 걷기는 (105,100)에서 막힘 ; 벽 북단(y=97)을 돌아 17스텝에 (117,103)(dist 1), 슬롭 2면 16스텝에 (116,102) — 진짜 우회 경로가 존재한다.
- 픽스처: 플레이어 0x1 "Anima" (100,100) hp 80/80 stam 40/40 ; 가방 0x0401(graphic 0x0E75, container=0x1, layer 0x15) ; 골드 0x0800 x250 (container=0x0401) ; 은행원 0x2001 "Bertram the banker" body 0x190 notoriety 7 at (118,104) — 시작 거리 18 = 메뉴는 오지만 Bankbox 선택(12)은 사거리 밖 ; `MockBanker(box_serial=0x0A01)` ; 벽 `{(105, y) for y in 98..106}`(BFS 경로 존재 = 진짜 우회, 손 조종 아님).
- 목표: "Deposit all the gold you carry into the bank." ; `max_turns=30`, `wall_s=600`.

### 10.3 시나리오 S (`scenarios/shard_bank.py`, `staging/shard.py`)
`live_bank_goal.py:263-319`를 **함수로 그대로** 이식 — 상수 원문 유지:
1. 계정 `f"animapoc{fresh_suffix()}"`, 비밀번호 = 계정 ; `ResilientIpcBody.spawn(host, port, account, pw, bridge=BRIDGE, pump_ms=400, response_timeout_s=8.0, stderr=bridge_log)` ; `serial = ipc.ready["player"]["serial"]` ; `login_throttle(GM_RELOGIN_COOLDOWN_S=15)`.
2. `GmControl.spawn(host, port, bridge=BRIDGE, stderr=gm_bridge_log)`(hulryung/1212, pump 400) → `hide()` → `wipe_area(gm, sx, sy, radius=10, z=20)` → `gm.stage(serial, sx, sy)` (skills/items 없어도 호출 — 원거리 텔레포트 우회) → observe 3회 → 시작 골드(1000) 전부 `[Delete`(각 `command_on` 결과 확인) → `[AddToPack Gold 100` → `_, _, bz = gm.go(bx, by)` 로 **은행원 타일의 z**를 얻어 `gm.stage_npc("Banker", bx, by, bz, exclude=serial)` → **GM close**. `stage_npc`가 None이거나 어떤 `command_on`이 False면 `stop="fixture_failed"` ; 정착한 은행원 시리얼/좌표를 `meta.json`에.
3. 좌표: 은행원은 `BANKER_SPOT[-1]=(2610,475)`, 캐릭터는 **TRADE_HUB에서 6–8타일**. 주의: `profession.py:93-114`가 기록한 대로 허브 통로는 **단일 타일 폭**이고 탐욕 걷기는 A* 폴백이 없다 — 시작 타일은 통로의 동서 선상에 두고(WalkTo가 A*로 오게), 정확한 타일은 Day 4 아침 `uomap.walkable_run`으로 확인해 RUNS.md에 기록.
4. GM 종료 후 observe 4회 → 베이스라인 단언 → 에이전트 시작. `body.ready["map_loaded"]`·`speech_loaded`·`cliloc_loaded`가 거짓이면 중단(브릿지 패치 전이면 `bridge.log`의 "map data loaded"/"speech.mul loaded"로 대체 — 명시적 폴백).
5. 사전 조건(같은 날 먼저): `cd ../anima2 && python -m anima2.live_bank_goal --suffix poc` → `B3 BANK GOAL GATE PASSED` 확인(오늘의 샤드에서 팝업·박스·입금이 규칙 기반으로 되는지 = 대조군).
- 판정 N=100 ; `max_turns=40`, `wall_s=600`.

---

## 11. 테스트 계획

| 테스트 | 내용 |
|---|---|
| `test_vendored.py` | 스키마 31(복사한 anima2 테스트) ; 패치 7종 적용(`inspect.signature`로 spawn 3종·factory 2종의 `data_dir/stderr` 단언) ; 브릿지 경로 |
| `test_report.py` | M 픽스처 스냅샷(문자열 고정) ; 컨테이너 체인 분류 ; 남의 장비 제외 ; hex 시리얼 ; map 렌더 ; 팝업 라벨 |
| `test_tools_mock.py` | 도구 11개 각각: 정상 + 실패 문구(사거리 밖 popup_select, 비활성 항목, 커서 중복, mobile에 drop_into, 닫힌 박스 바운스, 미지 시리얼 거절, 10진 시리얼 허용, amount 생략 전량, walk 회전/막힘, walk_to 우회 도착(reach 2 기본, reach 1 지정), 경로 없음 → 스톨·재시도·timeout, `drop_into` after pick_up accepts the lifted serial, 스택 병합 후 held 해제, 걷기 중 저널 주입이 다음 리포트에 보임, stale 팝업 거절, popup_select 2회 → no open menu, wait 변화 요약) |
| `test_canned_bank_trip.py` | **LLM 없이** `look → walk_to(118,104) → popup_request → popup_select(1) → pick_up → drop_into → judge PASS` ; 음성 5종: popup_select 전 drop_into → 박스 없음 문구 ; 사거리 밖에서 popup_select → 확인 없음 ; 걸은 뒤 drop_into → 바운스 ; amount 1 명시 → carried 249 ; `say("bank")` 경로도 PASS |
| `test_replay.py` | `tool_calls.jsonl` 재적용이 같은 판정 |
| `test_backend_smoke.py` | §9.3 옵션으로 2-도구 세션(네트워크/CLI 없으면 skip) ; `permission_denials == []` |
| `test_live_handshake.py` (`-m live`) | 브릿지 spawn → `ready["schema_version"] == 31`, `ready["map_loaded"] and ready["speech_loaded"]`(패치 전 폴백: bridge.log grep) |

---

## 12. RUNS.md 사전 등록 (실행 전에 적는다)

- **실행 횟수와 합격 규칙**: M ≥ 3회, 합격 = 3회 중 ≥2회가 ≤15턴(모델 호출)에 판정 PASS ; S ≥ 2회, 합격 = ≥1회 PASS(≤25턴) + 사망 0.
- **예측**: 최소 필요 도구 호출은 6(look, walk_to, popup_request, popup_select, pick_up, drop_into) ; M 8–14턴(이동 2–4 + 거래 4–6 + look 2), S 10–20턴 ; 합격선 15/25는 최소 6의 2.5–4배로 여유 있음. 가장 유력한 실패: (M) 벽 우회에서 `walk` 과다 사용 ; (S) 팝업 후 박스가 안 보임 → `wait` 필요 ; 걸은 뒤 drop 바운스.
- **기계적 분류 체크리스트**(사람이 읽기 전에 `tool_calls.jsonl`에 적용): (a) `outcome_kind ∈ {refused, blocked, timeout, bounced}`인데 사유가 `report_before`와 모순 → 하네스/리포트 ; (b) 같은 도구+인자 3회 연속 → 루프, 리포트가 무엇을 못 보여줬나 ; (c) Bank 선택 후 다음 리포트에 `[bank box]` 시리얼 없음 → 도구/settle ; (d) `outcome_kind=schema_rejected` → 스키마 ; (e) `judge_value_after`가 올랐다 내림 — 브릿지 재시작 없이 → 바운스/박스 닫힘, 재시작 있으면 fixture/transport ; (f) 리포트에 `#<digits>` 라벨 → cliloc 테이블 누락(fixture) ; 그 외에만 "모델".
- **측정**: turns(모델 호출), tool_calls, 벽시계, 도구별 duration, usage(cache_read 포함), `RateLimitEvent`, 실행 전후 `/usage`.
- **반증**: M 3회 중 2회 이상이 체크리스트 (a)–(e)에 걸리면 하네스 결함 → 고치고 재실행(모델 실패로 세지 않음) ; 3회 모두 "모델"로 분류되고 30턴 초과면 관측 설계 재검토.

---

## 13. 빌드 순서 (4일)

| 일 | 작업 | 완료 기준 |
|---|---|---|
| **1** | 스캐폴드(uv, pyproject) · `scripts/sync_anima2.py` + 패치 7종 + `constants.py`/`spots.py` + 빈 `__init__.py` · `mock_ext.RoutedMockBody` · `test_vendored` · `obs/labels.py`(Cliloc.enu) · `obs/terrain.py` · `SensedBody` · `SituationReport` + 스냅샷 테스트(예시는 픽스처에서 생성) | `pytest tests/test_vendored.py tests/test_report.py` 통과 |
| **2** | `BodyLoop`/`Activity`/활동 6종 · `ToolSpec`/`ToolRunner`/`TOOLS_V0` · `judge.py` · `RunLogger` · `scenarios/base.py` + `mock_bank.py` · `test_tools_mock` · **`test_canned_bank_trip`** · `scripts/replay.py` + `test_replay.py` | LLM 없이 M이 판정 PASS ; 양성 2 + 음성 4 통과 |
| **3** | `llm/backend.py` · `ClaudeSdkBackend` · `controller/episode.py` · `scripts/run.py` · 스모크 테스트 · RUNS.md 사전 등록 · **M 3회 실행** · 오후: `scenarios/shard_bank.py` + 브릿지 `ready` 패치(`../anima-client`, cargo build) | M 합격 규칙 충족 ; 분류 체크리스트 적용 결과 기록 |
| **4** | `test_live_handshake`(첫 명령) · `staging/shard.py` · 스테이징 좌표 확인(`uomap.walkable_run`) · anima2 B3 게이트 1회 · **S 2회 실행** · RUNS.md 결과 · POC.md/PLAN.md Phase 0 상태 갱신 | S 합격 또는 분류된 실패 |

Day 1–2는 네트워크·LLM·샤드 없이 진행된다. 이것이 검토가 가장 크게 바꾼 점이다: **모델이 한 번도 돌기 전에 하네스가 M을 통과한다.**

---

## 14. 남은 불확실성

- 3차 비평(§15) 반영 후 남은 것: `PostToolUseHookInput.tool_response`의 실제 형태(스모크에서 확인), 번들 CLI 2.1.239 vs 시스템 2.1.241 차이, S 스테이징 타일.

- 2차 적대 검증(18건) 결과: **전부 확정**, 정정은 본문에 반영(박스 열림은 저널로 확정 ; 팝업 4항목·id 무오프셋 ; drop 시리얼 불일치 허용 ; 시리얼 hex/10진 ; 메뉴 도착 ~18 vs 선택 사거리 12 ; CheckShove는 스태미나 조건부 ; `move_on_after` ; 브릿지 `ready.map_loaded`).
- 샤드 S의 스테이징 좌표(6–8타일 열린 지면)는 Day 4 아침 실측.
- SDK 번들 CLI(2.1.239)와 시스템 CLI(2.1.241)의 차이 — 스모크 테스트가 어느 쪽인지 `meta.json`에 기록.

---

## 15. 3차 비평(명세 자체) 반영 기록 — 2026-08-25

세 관점(일관성 · 구현 가능성 · 시나리오 워크스루)으로 이 문서를 비평하고 major 16건을 적대 검증했다(13 확정, 1 반박, 3 미검증이나 채택). 전부 본문에 반영했다.

| # | 확정 사항 | 반영 위치 |
|---|---|---|
| K1 | SDK는 핸들러 앞에서 스키마를 거부 → `ToolRunner` 기록 없음 ; 백엔드가 `schema_rejected` 행을 스트림에서 보충 | §9.3, §9.4, §12(d) |
| K2 | 시스템 프롬프트의 `0x00000001` 하드코딩 → `{player_serial}` 템플릿 | §8 |
| K3/K6 | `data_dir`/`stderr`가 `IpcBody.spawn`에만 — `ResilientIpcBody.spawn`의 두 factory, `GmControl.spawn`까지 확장 ; `set_deadline` 패스스루 | §3 패치 2, §10.3 |
| K4 | `BodyLoop`에 `cancel/stop`·예외 정책·경로 취소 없음 | §4 |
| K5/K8 | `turns.jsonl` 한 행에 두 작성자 — `tool_calls.jsonl`(ToolRunner)과 `turns.jsonl`(백엔드)로 분리, 조인 규칙, `obs_before/report_before` 포착 시점, turn = message_id 수 | §9.1, §9.2, §9.4 |
| K7 | 복사한 anima2 테스트가 임포트 불가(절대 임포트, `__init__`이 agent 임포트, test_ipc_body의 Skill 의존) | §2, §3 |
| K9 | 일정에 `scenarios/*`, `test_replay`, 브릿지 패치 빌드가 없음 ; 핸드셰이크 테스트가 폴백만 단언 | §11, §13 |
| K10 | `SensedBody` 인터페이스 미정의 ; 박스 닫힘이 "전진"에만 걸림(서버는 회전·거부 스텝에도 닫음) | §5, D4 |
| K11 | 틱 200ms(§4/§7) vs 샤드 pump 400ms(D22/§10.3) 모순 → 틱은 바디가 정하고 예산은 틱 단위 | §4, §7 |
| K12 | 판정 통합 지점 모순(ToolRunner vs controller) | §9.1, §10.1 |
| K13 | `drop_into`의 `serial`이 자기 "미관측 시리얼 거절" 규칙에 걸림 → 허용 집합에 `held.serial`, `serial`은 선택 | §7 |
| U-a | 은행원 스폰 z를 캐릭터 타일 z로 씀 ; `stage_npc` None 미처리 | §10.3 |
| U-b | 스택 병합 시 `held` 해제 실패(S만) | §5 |
| U-c | 이동 후 팝업 stale(요청 시점 flags) | §5, §6, §7, §10.2 |
| 반박 | "flags&1 비활성은 ServUO와 모순" — 반대로 ServUO가 패킷 직렬화 시 range로 Disabled를 계산함이 확인됨 → 명세 유지 | §10.2 |
| minor | 도구 수 9/10/11 통일(코드는 `len(TOOLS_V0)`), `drop` 잔존 명칭, reach 1/2, D21 `asyncio.wait_for`, `stop` Literal 확장, 훅 반환 dict, 저널 화자 = 플레이어, `[map]` r=6 RPC, Outcome.kind 어휘, popup_request 분기 문구, walk_to 예시 좌표, 이름 클릭 1회/캐시 무효화, run_id 형식, `speech_loaded` | 각 절 |

이 표 이후의 변경은 이 문서를 직접 고치고 §15에 줄을 추가한다.