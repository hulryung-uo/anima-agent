# P3-A — 등록된 수리 3건 (PHASE3-IMPL §1)

커밋 `d84cf59`. 1372 통과 · 4 skip · ruff clean · `sync_anima2.py --check` 초록.

## 완료 기준 (§11 P3-A 행)

| 기준 | 결과 |
|---|---|
| `pytest tests/test_goal_kind.py tests/test_memory_in_report.py tests/test_deeds.py tests/test_classify.py` | **147 통과** (report_v2 포함 시) — 각각 24 / 26 / 24 / 39 |
| `test_report_v2.py` 기존 스냅샷 | **안 깨짐.** `test_memory_in_report.py::test_the_report_v2_snapshot_still_passes` 가 같은 단언을 한 번 더 한다 |
| b4-live-2 재현 `redo_calls == 0` | `test_deeds.py::test_b4_live_2_reproduced_and_the_restart_does_not_redo` |
| 기존 1172 | 유지 (전체 1372, 증가분은 내 79 + 다른 워커) |

## 세 수리

### R-A — `set_goal(kind)` (§1.1)

- `Goal` 에 `kind` / `kinds_derived` / `legacy` + `disagrees` 프로퍼티.
- `GOAL_KINDS` 는 `b4.INTENT_WORDS` 키에서 **생성**한다(`+ explore, other`). 같은 여섯
  단어의 두 목록이 어긋나는 것이 R-A 가 고치는 결함이라 사본을 안 만들었다.
- `goals.md` 스탬프: `— set on <run> at tick <n> as <kind> (derived: a b)`.
  `as` 가 없으면 §1.1 의 legacy 경로 → 유도값으로 폴백 + `legacy=True`.
- **하네스가 세운 목표(`set_goal(text)`, kind 없음)는 legacy 형태로 쓴다.** `as other` 를
  찍으면 B1 회귀 하루마다 "자기 텍스트와 불일치"가 한 건씩 쌓여 §1.1 이 만들려는 유일한
  숫자에 잡음이 된다.
- `memory.jsonl` 의 `set_goal` 행에 `kind` / `kinds_derived` / `goal_kind_disagreement`.

### R-B — `[you wrote]` 를 리포트 뒤에 (§1.2)

- **스위치는 기본 OFF.** 사전 등록이 P3-F 의 단독 커밋이므로 켜는 것은 P3-F 다.
- `make_report_fn(loop, *, watchers, day_fn, memory=None, memory_in_report=False)`.
- 조건 1·3 은 `tools/v0.py::_carried_block`, 조건 2(집합이 안 바뀌었으면 안 싣는다)는
  `MemoryStore.report_block` 이 `_last_wake` 커서를 웨이크와 **공유**해서 지킨다.
- 리포트 렌더러는 한 글자도 안 바뀐다. 블록은 렌더된 문자열 **뒤에** 빈 줄 하나 두고 붙는다.
- 직전 결과 종류는 `tools/v0.py` 의 **thread-local** 로 전달된다(`_note_outcome` /
  `_take_outcome`). `ToolRunner._run_locked` 가 `spec.run` 과 `report_fn` 을 한 스레드에서
  부르고 day 컨트롤러는 자기 스레드에서 렌더하므로, 웨이크 리포트가 툴 결과의 종류를
  주워갈 수 없다. 읽으면 **비운다** — 스위치가 꺼져 있어도 비운다(두 팔의 누적 상태가
  같아야 쌍이 비교 가능하다). `runner.py` 는 안 건드렸다.

### R-C — `deeds.jsonl` (§1.3)

- `anima_agent/memory/deeds.py` 신규. `DEED_KINDS = (emptied, worn, no_offer,
  blocked_tile, banked)`, `DeedsLog`, `set_active`/`active`/`note`/`has`.
- 훅 5곳: `v1._loot`(emptied), `v1._equip`(worn), `v1._vendor_buy`/`_vendor_sell`
  (no_offer, `(vendor, graphic)` 쌍), `v0._walk_to`(blocked_tile, **목적지** 타일),
  `v0._drop_into`(banked, **은행 상자일 때만**).
- `emptied` 판정은 결과 텍스트가 아니라 관측이다: `no_change` 이거나, `done` 뒤 시체
  내용물이 0. (`LootActivity` 는 `left` 를 `Outcome.data` 에 안 넣고 `activities.py` 는
  내 파일이 아니라서 툴 쪽 스냅샷으로 셌다.)
- 보존: 최근 3일 **또는** 4,000행 중 **큰 쪽**. `prune()` 은 `run_day.open_deeds` 에서
  **들어올 때** 돈다(SIGKILL 당하는 하루는 자기 cleanup 에 도달 못 한다).
- 모델은 못 쓴다(도구 없음 — 테스트가 25종 전부를 훑는다). 256 KB 총량에 안 센다.

## 다른 태스크가 알아야 할 인터페이스

```python
# anima_agent/memory/store.py
GOAL_KINDS: tuple[str, ...]                 # ("bank","fight","buy","loot","equip","explore","other")
GOAL_KIND_DEFAULT = "other"
REPORT_MAX_CHARS = 200
derived_kinds(text) -> tuple[str, ...]
MemoryStore.set_goal(text, kind: str | None = None) -> WriteResult
MemoryStore.report_block(text, *, k=2, budget=200) -> str
MemoryStore.reached_messages / .carried_in_report / .goal_kind_disagreements   # int
Goal(text, run, tick, kind, kinds_derived, legacy); Goal.disagrees -> bool

# anima_agent/memory/deeds.py
DEED_KINDS, KEEP_DAYS=3, KEEP_ROWS=4000, RESTART_SERIALS=12
DeedsLog(root, *, run_id="", seg=0, tick_fn=None, log=None)
  .note(kind, *, serial=None, graphic=None, where=None, detail="") -> Deed | None
  .has(kind, key) -> bool          # key = serial | (vendor, graphic) | (x, y)
  .today(*kinds, run=None) -> list[Deed]
  .restart_line(*, run=None, max_serials=12) -> str
  .prune(*, days=3, rows=4000, today=None) -> int
  .stat() -> dict
set_active(log) / active() / note(kind, **f) / has(kind, key)

# anima_agent/tools/v0.py
make_report_fn(loop, *, watchers=None, day_fn=None, memory=None, memory_in_report=False)
MEMORY_IN_REPORT_KINDS  # {blocked,timeout,no_offer,bounced,refused,no_change}
MEMORY_IN_REPORT_MAX = 8 ; MEMORY_IN_REPORT_K = 2
```

**P3-B 에게**: `deeds(kind, serial)` 읽기 프리미티브(§2.2)는 `deeds_mod.has(kind, key)`
를 그대로 쓰면 된다. 스킬 런타임이 프리미티브를 부르면 `v0`/`v1` 훅이 자동으로 행을 남기니
스킬 쪽에서 따로 쓸 것이 없다. `_note_outcome` 은 `_recording` 안에 있으므로 스킬이
`ToolSpec.run` 을 직접 부르면(§2.5) 그것도 통과한다 — 스킬 안의 프리미티브 실패가
`[you wrote]` 를 뽑아 올 수 있다는 뜻이고, 원치 않으면 P3-B 가 그 자리에서 비워라.

**P3-E 에게**: `meta.json.memory` 블록에 `reached_messages` / `carried_in_report` /
`goal_kind_disagreements` / `deeds` 가 추가됐다. `_close_meta`(day.py:1719-1732) 에
`meta.json.skills` 를 넣을 때 같은 dict 를 쓰면 된다 — 내 네 줄은 `block[...] = ...`
형태라 위치 충돌이 없다. 커리큘럼의 "미완 갈래가 `kind` 를 읽는다"는
`MemoryStore.current_goal().kind` 다.

## 목록 밖 파일에서 바꾼 정확한 위치 (코디네이터 승인분 + 2)

| 파일 | 줄 | 무엇 |
|---|---|---|
| `controller/resume.py` | **532** | `restart_message(state, *, deeds: Any = None) -> str` — 순수 추가, `deeds=None` 이면 이전과 바이트 동일 |
| | **570** | `_deeds_line(deeds) -> str` 신규 (예외 삼킴) |
| | **562-565** | `Since this day started, <line>.` 을 `[your goal]` **앞**에 삽입 |
| `controller/day.py` | **224** | `DayController.__init__` 에 keyword-only `deeds: Any = None` |
| | **251** | `self.deeds = deeds` |
| | **669** | `opening()` 이 `restart_message(self.resumed, deeds=self.deeds)` |
| | **1353** | `run(...)` 에 keyword-only `deeds: Any = None` |
| | **1482** | 컨트롤러 생성에 `deeds=deeds` |
| | **1719-1732** | `_close_meta` 의 memory 블록에 네 키 추가 |
| `controller/b4.py` | 28-41 | 모듈 독스트링의 "gives up nothing" 문단을 b4-live-4 가 반증했다고 고쳐 씀 |
| | **96** | `INTENT_TOOLS["explore"] = (frozenset({"look"}), None)` |
| | **244-245** | `B4Scene.revealed` / `.outward` (기본값 빈 집합) |
| | **291-297** | `progressed` 의 explore 분기 |
| | **338-390** | `explore_sets(rows)` + `_mobile_serials` + `_player_pos` |
| `scripts/run_b4.py` | **321-330** | `build_scene` 이 `explore_sets(rows)` 로 두 필드를 채운다 |
| `scripts/run_day.py` | **194-217** | `open_deeds(args, store, log, state)` 신규 |
| | **624 / 672 / 678-681** | 호출 · `day_mod.run(deeds=deeds)` · 종료 시 `set_active_deeds(None)` |
| `tests/test_tools_memory.py`, `tests/test_canned_memory_day.py` | — | `set_goal` 호출에 `kind=` 추가(스키마가 required 라 불가피) |

`run_b4.py` / `run_day.py` 둘은 승인 목록 밖이다. **왜 넣었는지**: 각각 없으면 §1.1 의
`explore` 와 §1.3 의 `deeds` 가 라이브에서 한 번도 안 돈다 — 코디네이터가 (3)에 대해
경고한 "선언은 되는데 판정 경로가 없는" 모양 그대로다. 되돌리기는 각각 한 hunk 다.

## 명세와 다른 결정

1. **§1.1 `explore` 의 진전 술어를 `b4.py` 에 넣었다.** §11 P3-A 행은 `b4.py` 를 안 적었지만
   enum 에만 넣으면 구조상 절대 satisfied 가 안 되는 kind 가 생긴다. 코디네이터 승인.
   `explore_sets` 는 `run_b4.py` 가 아니라 `b4.py` 에 뒀다 — 스테이징 메타가 필요 없고
   행만으로 계산되므로, 테스트가 런 디렉터리 없이 잠글 수 있어야 했다.
2. **하네스 `set_goal(text)` 은 `as other` 를 안 찍는다** (위 R-A 참조).
3. **`memory_reached_messages` 를 `MemoryStore` 에서 센다.** §1.2 표는 "`day.jsonl` +
   `memory.jsonl`, 하네스가 센다"라고만 했다. 블록이 **만들어지는** 자리에서 세지 않으면
   나중에 렌더러가 뭘 포함했는지로 역추론해야 하고, 그 숫자가 R-B 의 합격 조건이다.
   같은 자리에서 `op: "carried"` 행도 쓴다(§1.2 네 번째 지표).
4. **`_note_outcome` 을 `_recording` 에 넣었다** — `ToolRunner` 가 아니라. `report_fn` 은
   §9.1 이래 `(snapshot) -> str` 이고 웨이크 경로가 같은 함수를 쓴다. 인자를 늘리면 결과가
   없는 경로의 시그니처까지 바뀐다.

## 남은 것 / 주의

- **`.gitignore:13` 의 `memory/` 가 `anima_agent/memory/` 도 무시한다.** 커밋 384f5f2 이
  넣은 줄에 선행 슬래시가 없다. `deeds.py` 는 `git add -f` 로 넣었다. `/memory/` 로
  고쳐야 하는데 공유 파일이라 안 건드렸다 — 앞으로 `anima_agent/memory/` 에 새 파일을
  만드는 워커는 전부 `-f` 가 필요하다.
- **R-B 는 꺼져 있다.** P3-F 가 사전 등록 커밋 뒤에
  `make_report_fn(..., memory=store, memory_in_report=True)` 로 켜라. 지금
  `scripts/run_day.py` 는 `memory=` 도 `make_report_fn` 에 안 넘긴다 — `day.py:296` 의
  `self.report_fn = make_report_fn(loop, watchers=..., day_fn=...)` 에 두 인자를 더하는
  것이 P3-F 의 스위치다(플래그 하나 = 실험 변경 하나).
- `lost_on_cursor`, B5-E 는 §0.4 대로 손대지 않았다.
- `meta.json.b4` 가 `goal.kind` 를 판정에 쓰도록 바꾸는 것(§1.1 "판정" 행)은
  `scripts/run_b4.py` 의 판정 경로이고 P3-F 소관으로 남겼다 — 이미 판정된 5회를
  재판정하지 않는다는 §0.4 와 같은 선이다.
