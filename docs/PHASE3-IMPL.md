# Phase 3 구현 명세 — "스킬 저작 루프"

작성일 2026-08-27. Phase 0(PoC)·Phase 1(B1)·Phase 2(B4·B5·B6)가 끝났다. 규칙 0줄의 LLM 이
도구 25종으로 라이브 하루를 살고(`len(TOOLS_V2) == 25`, `tools/v2.py:224`), 프로세스를
`SIGKILL` 해도 `goals.md` 가 바이트 동일로 돌아오고(`RUNS.md`, B4 5회 전부), 반성의 저자가
휴리스틱이 아니라 모델이라는 것이 파일에 박혀 있다(4일 폴백 0회). 그리고 **기억이 도움이
됐다는 증거는 아직 없다**(B6 `underpowered`).

이 문서는 `docs/PLAN.md` §9 **Phase 3** 를 구현 가능한 명세로 옮긴 것이고, 형식·엄밀도는
`docs/PHASE1-IMPL.md`/`docs/PHASE2-IMPL.md` 를 그대로 따른다: 확정 결함에 번호를 붙이고,
상수는 원본 `file:line` 을 인용하고, 도구는 표 하나에 스키마·성공 문구·실패 문구까지 적고,
실행 전에 예측과 반증 분기를 등록하고, §13 에 자기비평의 결과를 표로 남긴다.

PLAN §9 의 Phase 3 는 이렇게 적혀 있다.

> 제한 파이썬 스킬 DSL(프리미티브 화이트리스트, AST 검사, 틱 캡) ; 저작 에이전트(Claude
> Agent SDK, 워크트리 샌드박스) ; 검증 3단 ; 라이브러리(코드+문서+임베딩) ; 자동 커리큘럼.
> **합격**: LLM이 작성한 스킬이 라이브 게이트를 통과해 등록되고 다음 날 L2가 검색·사용 ;
> B2 포지 페어를 손 코드 없이 재현(1000g+). **반증**: Voyager 절제처럼 라이브러리 없는
> 대조군 대비 향상이 없으면 저작 루프 보류, 고정 도구 확장으로 회귀.

**두 합격 조건 중 첫째는 그대로 쓰고, 둘째는 실행 전에 고친다.** 그 이유가 §0.3 이고, 그것이
이 명세가 내리는 가장 큰 결정이다.

---

## 0. 결론과 범위

**Phase 3 가 답하는 질문**

- 모델이 **자기 도구를 쓸 수 있는가.** 쓴 것이 세 단계 검증을 통과하고 라이브러리에 들어가고
  **다음 날** 검색되어 불리는가(PLAN §9 첫 절, 그대로).
- 스킬이 **하루의 턴 수를 줄이는가.** 그리고 그 감소가 **B1 이 측정한 분산 밖에 있는가** —
  B6 이 정확히 그 문턱에서 죽었다(§7).
- 향상이 있다면 그것은 **스킬 때문인가 저작 루프 때문인가.** 이 둘은 다른 주장이고, 대조군이
  다르다(§7.2 의 `hand` 팔).
- Phase 2 의 등록된 수리 3건은 **빚이 아니라 저작 루프의 부품이다.** 각각이 어느 부품인지
  §0.1 이 적는다.

**Phase 3 가 답하지 않는 질문**

- **하네스 진화**(PLAN §4 루프 3, Phase 5). 이 문서의 어떤 코드도 시스템 프롬프트·도구
  정의·watcher 를 모델이 고치게 하지 않는다.
- **콜드 스타트(B3)와 다중 캐릭터·마을**(Phase 4). 그리고 §0.3 이 보이듯 **anima2 의 B2
  포지 페어는 다중 캐릭터 벤치마크이므로 Phase 4 에 속한다.**
- **로컬 모델**(PLAN §13). Phase 3 도 `claude-opus-5` 하나로 돌린다. §9 는 저작 루프가 남기는
  라벨만 확정한다.
- **임베딩 검색.** PLAN §3.1-5 와 §4 는 "코드+문서+임베딩"이라 적었다. 이 레포에는 임베딩
  모델이 없고, `recall` 과 `wiki_search` 는 키워드 인덱스(`anima_agent/kb/_textindex.py`)를
  **공유한다**(PHASE2-IMPL §4.3). 스킬 라이브러리도 같은 인덱스를 쓴다 — 근거는 §5.2 이고,
  그것이 PLAN 으로부터의 의도적 이탈이라는 것을 여기 적는다(§13 C3).

### 0.1 순서 결정 — 그리고 그 근거

**질문**: 지금 스킬 저작을 바로 여는 것이 맞는가, 등록된 수리 3건과 남은 빚을 먼저 갚는
것이 맞는가.

PLAN §4 의 마지막 문장이 이 프로젝트가 두 번 데인 것의 요약이다.

> v1의 실패(4/21 셀에서 정체, 손으로 쓴 프리미티브가 구출)와 anima2의 실패(설정 공간 진화가
> 랜덤에 패배)의 공통 교훈: **평가기와 프리미티브가 먼저, 탐색은 나중.**

v1 쪽 근거는 파일에 있다. `../anima/foundry/HANDOFF.md:4-5` — "직전 10-cycle run은 자연
종료되었고 (grid 4/21, best 8.27, GATHERING/NONE 밖 진입 실패)" — 그리고 그것을 푼 것은 더
많은 탐색이 아니라 **사람이 쓴 직업 프리미티브 다섯 개**였다(`HANDOFF.md:18-27`:
`practice_hiding`/`practice_music`/`practice_magery`/`bandage_self`/`hunt_nearby`, 전부
라이브 검증, 네 개의 빈 셀이 그 자리에서 열렸다).

**결정, 세 문장.**

1. **등록된 수리 3건은 저작 루프의 부품이므로 먼저 한다 — 빚을 갚기 위해서가 아니라, 그것들
   없이는 §3·§5·§6 이 설계될 수 없기 때문이다.** 대응은 일대일이다.

   | 등록된 수리 | 어느 부품인가 |
   |---|---|
   | **1. `set_goal` 시점에 종류를 정한다** | **§6 자동 커리큘럼.** 커리큘럼은 "끝난 과제와 못 끝낸 과제"에서 다음 과제를 뽑는다(PLAN §9). 못 끝낸 과제를 기계가 세려면 목표가 기계가 읽는 것이어야 한다. 지금 그것은 목표 **텍스트**에 대한 정규식이고, b4-live-4 가 그 방식이 모델의 어휘를 못 읽는다는 것을 라이브에서 보였다 |
   | **2. top-k 적재 위치 재검토** | **§5.3 라이브러리 노출.** "검색된 것이 프롬프트에 어떻게 닿는가"는 기억과 스킬이 **같은 질문**이다. B6 이 측정한 답은 "하루 2개 메시지, 툴콜 53–64회에 대해"였다(`RUNS.md`, B6 §3.1). 그 배관을 안 고치고 스킬 인덱스를 같은 자리에 실으면, 라이브러리는 **같은 이유로 안 보인다** |
   | **3. `memory/` 가 "내가 이미 비운 시체"를 안 들고 있다** | **§2.6 스킬의 멱등성**과 **§3.2 저작 에이전트의 입력.** 스킬은 "이미 한 일"을 알아야 되돌이를 안 하고, 저작 에이전트는 실패한 하루를 읽을 때 "모델이 뭘 불렀나"가 아니라 "몸이 뭘 했나"를 봐야 한다. b4-live-2 의 유일한 진짜 모델 실패가 정확히 이 부재였다 |

2. **DSL·검증 사다리는 수리와 **병렬로** 시작한다.** §2(DSL)와 §4(3단 검증)는 기존 도구
   표면과 `MockBody` 위에만 서 있고 수리 3건에 의존하지 않는다. 순서를 직렬로 잡을 이유가
   없고, 직렬로 잡으면 Phase 3 이 4주가 아니라 6주가 된다(§11 의 의존 그래프).

3. **저작 루프가 실제로 여는 것(§6 커리큘럼, §5.3 노출)은 수리 뒤에 온다.** 이것이 순서
   결정의 실체다: **"수리를 먼저"가 아니라 "수리 없이는 만들 수 없는 부분을 뒤로"** 다.

**그리고 지금 스킬을 열 근거가 있다** — 이것이 "나중에"가 아닌 이유이고, §0.2 가 그 숫자다.

### 0.2 왜 지금인가 — 14 라이브 하루의 툴콜을 세어 본 결과

이 프로젝트는 이제 **같은 픽스처의 라이브 하루 14일**을 갖고 있다(B1 5일 + B4 5일 중 files/
resume 4일 + B6 4일 중 900틱 이상). 그 14일의 `tool_calls.jsonl` 을 그대로 센 결과다
(`runs/warrior_day-2026082*/tool_calls.jsonl`, 총 **755 툴콜**).

| 도구 | 호출 | 비중 |
|---|---|---|
| `attack` | 235 | 31.1% |
| `loot` | 187 | 24.8% |
| `equip` | 98 | 13.0% |
| `pick_up` | 65 | 8.6% |
| `drop_into` | 63 | 8.3% |
| **위 다섯** | **648** | **85.8%** |
| 나머지 20종 | 107 | 14.2% |

n-gram 은 더 뚜렷하다.

| 길이 | 가장 흔한 것 | 횟수 |
|---|---|---|
| 2 | `attack loot` | 154 |
| 2 | `loot attack` | 115 |
| 2 | `equip equip` | 83 |
| 2 | `pick_up drop_into` | 63 |
| 4 | `attack loot attack loot` | 72 |
| 4 | `equip equip equip equip` | 54 |
| 4 | `pick_up drop_into attack loot` | 30 |

하루별로 보면 더 좋다. **`equip` 은 14일 전부 정확히 7회다.**

| run | calls | turns | attack | loot | equip | pick_up | drop_into | 나머지 |
|---|---|---|---|---|---|---|---|---|
| `20260825-231843` | 52 | 53 | 16 | 10 | **7** | 6 | 6 | 7 |
| `20260825-233555` | 52 | 53 | 16 | 14 | **7** | 6 | 6 | 3 |
| `20260825-234546` | 46 | 42 | 16 | 14 | **7** | 4 | 4 | 1 |
| `20260825-235529` | 47 | 43 | 16 | 13 | **7** | 5 | 4 | 2 |
| `20260826-000539` | 62 | 63 | 16 | 19 | **7** | 6 | 6 | 8 |
| `20260827-004442` | 56 | 45 | 20 | 14 | **7** | 3 | 3 | 9 |
| `20260827-005723` | 55 | 41 | 18 | 14 | **7** | 3 | 3 | 10 |
| `20260827-012842` | 51 | 32 | 13 | 8 | **7** | 4 | 4 | 15 |
| `20260827-014610` | 57 | 45 | 21 | 14 | **7** | 4 | 4 | 7 |
| `20260827-015736` | 50 | 35 | 14 | 12 | **7** | 3 | 3 | 11 |
| `20260827-020947` | 59 | 60 | 18 | 15 | **7** | 6 | 6 | 7 |
| `20260827-021935` | 64 | 65 | 19 | 14 | **7** | 7 | 7 | 10 |
| `20260827-023724` | 51 | 52 | 17 | 11 | **7** | 3 | 3 | 10 |
| `20260827-024723` | 53 | 48 | 15 | 15 | **7** | 5 | 4 | 7 |

그 7회의 인자를 읽으면 결정 내용이 아예 없다(`runs/warrior_day-20260827-024723/tool_calls.jsonl`,
호출 1–7):

```
equip 0x4002008A -> done wearing platemail on your inner torso
equip 0x4002008B -> done wearing platemail legs on your pants
equip 0x4002008C -> done wearing platemail arms on your arms
equip 0x4002008D -> done wearing platemail gloves on your gloves
equip 0x40020089 -> done wearing a katana on your right hand
equip 0x4002008E -> done wearing a platemail gorget on your neck
equip 0x4002008F -> done wearing a platemail helm on your head
```

`pick_up`/`drop_into` 도 같다 — 가방의 골드 스택 하나를 은행 상자에 넣는 두 호출이, 하루에
3–7회 반복된다.

**그리고 턴이 비용의 단위다.** 같은 14일에서:

| | 값 |
|---|---|
| 총 턴 | 677 |
| 총 비용 | **$40.52** |
| **턴당 비용** | **$0.060** |
| 툴콜/턴 | 1.12 |
| 컨텍스트 최대 | 85,274 – 148,591 (9–15%) |

비용은 `cache_read` 가 지배한다(`meta.usage`: 한 응답에 `cache_read_input_tokens` 121,153 /
`output_tokens` 348). 즉 **한 턴의 값은 그 턴이 무엇을 하든 거의 같고, 턴 수를 줄이는 것이
비용을 줄이는 유일한 레버다.** PHASE1-IMPL §2.7 이 "웨이크가 아니라 응답이 비용의 단위"라고
적은 것의 Phase 2 판 숫자다.

**이 표가 §0.1 의 "지금"이다.** 하루의 85.8%가 다섯 개 동사이고, 그중 하나는 14일 전부
동일한 7단계 블록이며, 턴 하나가 6센트다. 스킬 라이브러리가 무엇을 위한 것인지를 이보다 잘
말하는 데이터를 이 프로젝트가 가진 적이 없다. **v1 이 4/21 에서 정체한 이유는 프리미티브가
없어서였고, 우리는 프리미티브가 있고 그것들이 어떻게 반복되는지를 세어 두었다.**

### 0.3 PLAN §9 의 두 번째 합격 조건은 도달 불가능하다 — 실행 전에 고친다

PLAN §9 의 Phase 3 합격 조건 둘째는 "**B2 포지 페어를 손 코드 없이 재현(1000g+)**"이다.
그것을 실제로 열어 보고 나서 적는다. 세 가지가 걸린다.

**(1) B2 는 두 캐릭터 벤치마크다.** anima2 의 `run_forge_pair`
(`../anima2/anima2/village.py:2541-2566`)는 계정 두 개, 브릿지 두 개, 캐릭터 두 개를 띄운다
— Grimm 이 캐고 배달하고 Pim 이 tongs 로 만든다. PLAN §9 자신이 **다중 캐릭터를 Phase 4 에**
놓았고(`Phase 4 — 스테이징 없는 삶과 마을`), PLAN §8 은 "샤드 동시 ~3 에이전트 상한 → 마을
실험은 Phase 4"라고 리스크로 적었다. **PLAN §9 의 Phase 3 합격 조건이 PLAN §9 의 Phase 4
범위를 요구한다.**

**(2) 제작에는 우리에게 없는 프리미티브가 하나 있다 — 정확히 하나.** 채굴은 된다:
anima2 `skills/harvest.py:15` 가 쓰는 것은 `Use` 와 `TargetGround` 이고, 우리 도구 표면에
`use`(`tools/v0.py:418`)와 `target(x, y)`(`tools/v1.py:258-273`, "give an x and y to pick a
spot on the ground")가 **둘 다 있다**. 제련도 `Use` + `TargetObject` 다. 막히는 것은
**제작**이다: anima2 `skills/craft.py:24` 는 `GumpResponse` 를 쓰고, 버튼 id 는
`craft.py:80-84`(`CATEGORY_BTN 22`, `DAGGER_BTN 16`, `MAKE_LAST_BTN 21`)이며, **우리 도구
25종 중 어느 것도 `GumpResponse` 를 보내지 않는다**(레포 전체 grep: `GumpResponse` 는
`anima2/contract.py:728` 의 정의와 `anima2/mock_ext.py:1131` 의 부활 검프 응답뿐).

좋은 소식은 이것이 **한 줄짜리 구멍**이라는 것이다. 브릿지는 이미 `GumpResponse` 를 말한다
(`../anima-client/crates/anima-contract-json/src/lib.rs:1072`). 필요한 것은 도구 하나
(`gump_reply`)와 `MockBody` 의 제작 검프 흉내이지, 새 계약도 새 브릿지도 아니다.

**(3) `MockBody` 는 채굴도 제작도 못 흉내낸다.** PLAN §5 가 이미 그렇게 적었다("MockBody는
전투·타겟팅·제작 검프·사망을 흉내내지 못하므로 오프라인 커버리지는 이동/상점/은행뿐"). Phase 1
이 전투를 더했고(`mock_ext.py::CombatMockBody`), 채광/제작은 아직 없다. 3단 검증의 1단
(§4.1)이 `MockBody` 위에 서 있으므로, 이것은 벤치마크의 문제가 아니라 **검증 사다리의**
문제다.

**그래서 합격선을 이렇게 다시 정한다 — 첫 실행 전에, 결과를 하나도 보기 전에.**

| | PLAN §9 원문 | 이 명세 |
|---|---|---|
| 합격 1 | LLM 이 작성한 스킬이 라이브 게이트를 통과해 등록되고 다음 날 L2 가 검색·사용 | **그대로.** §7.3 의 **B8** |
| 합격 2 | B2 포지 페어를 손 코드 없이 재현(1000g+) | **교체.** §7.2 의 **B7 — 스킬 효과**: 14일치 베이스라인이 있는 전사 하루에서, 저작된 스킬이 **턴 수를 B1 이 측정한 분산 밖으로** 줄이는가 |
| 부가 | — | **B2-solo(시도, 게이트 아님)**: 한 캐릭터가 캐고 제련하고 만들고 판다. 도달했는지 아닌지를 기록만 한다. `gump_reply` 와 mock 채광/제작이 P3-B 에서 나오면 시도하고, 안 나오면 안 했다고 적는다 |

**왜 교체가 정당하고 왜 이것이 "합격선을 결과에 맞추는 것"이 아닌가.**

- **첫 실행 전에, 단독 커밋으로 등록된다**(§11 P3-F). B4 의 §8.3 개정이 지킨 규율과 같은
  자리다(`RUNS.md`, "B4 — amendment ... Written and committed before the two re-runs").
- **근거가 결과가 아니라 파일이다.** 위 (1)(2)(3) 은 전부 `file:line` 이고, 하나도 실행에서
  나오지 않았다.
- **PHASE2-IMPL §7.1 이 같은 일을 한 번 했다.** PLAN §6/§9 의 "OBSERVATIONS.md 의 12종"은
  그 파일에 7개밖에 없어서 벤치마크 하나가 통째로 틀린 숫자 위에 서 있었고, §7.1 은 그것을
  **실행 전에** 다시 정의했다. 이것은 그 절차의 두 번째 적용이다.
- **B7 이 더 어려운 시험이다.** B2 는 "새 경제에 도달했는가"라는 이진 질문이고, B7 은
  "14일치 분산 밖으로 개선했는가"라는 정량 질문이다. B6 이 죽은 자리가 정확히 후자였고
  (`underpowered`), §7.2 는 그 문턱을 넘도록 설계된다.

### 0.4 Phase 2 가 남긴 빚 — 어디까지 갚는가

| 빚 | 출처 | Phase 3 가 하는 일 | 남는 것 |
|---|---|---|---|
| **등록된 수리 1** — `set_goal` 시점의 종류 | `RUNS.md` B4 §"What B4 did establish" | **갚는다.** §1.1 (R-A) | 이미 판정된 5회는 재판정하지 않는다 |
| **등록된 수리 2** — top-k 적재 위치 | `RUNS.md` B6 §3.1 | **갚는다.** §1.2 (R-B), **자체 사전 등록을 갖는다** | — |
| **등록된 수리 3** — 행위 이력 | `RUNS.md` B4 §2 / §12 R10 | **갚는다.** §1.3 (R-C) | — |
| **`recover_death`/`cure`/`reconnect` 라이브 0회** | `RUNS.md` B1 §"reflexes", B4 §3 | **강제 상태 게이트 3종**(§8.1). anima2 `live_frame_overdue_gate.py` 의 형식 | 게이트는 벤치마크가 아니다. "자연 발생 근거"는 여전히 0 |
| **컴팩션 라이브 0회** | `RUNS.md` B1·B4·B6 전부 | **갚는다.** `--autocompact <tokens>` 가 이미 배선돼 있다(`llm/claude_sdk.py:312-313`, `scripts/run_day.py:520`). 게이트 하루 하나(§8.2) | 벤치마크 날의 임계는 안 바꾼다 — 실험 변경이므로 |
| **`lost_on_cursor` 5회 전부 null** | `RUNS.md` B4 §3 | 아무것도 안 한다 | 빚으로 남긴다. B4 는 §8.4 의 상한(5회)에서 끝났고 다시 열지 않는다 |
| **B5-E 철회** | `RUNS.md` B5 §4 | 아무것도 안 한다 | `PROBE_TICKS` 는 750 으로 고쳐졌다(D10). 재실행은 Phase 3 의 일이 아니다 |
| **B5-G 0/6 — 열린 커서를 모델이 못 본다** | `RUNS.md` B5 §4 | **§6 커리큘럼의 첫 입력 중 하나로 넣는다** — 실패 목록에서 과제를 뽑는 것이 커리큘럼의 정의이고, 이것이 그 목록의 가장 깨끗한 항목이다 | 스킬이 그것을 고칠지는 예측하지 않는다 |

**결론(사전 등록 시점)**: 없음. 이 문서는 실행 전에 쓰였고 결과는 `docs/RUNS.md` 의 B7/B8
절에 들어간다. PHASE1-IMPL §0 과 PHASE2-IMPL §0 이 나중에 결론을 덧붙인 그 자리다.

### 0.5 결론 — 2026-08-27 (P3-F 1일차)

사전 등록은 첫 실행 전에 단독 커밋됐다(`55bc8aa`, 트리에 `b7-*`/`rb-*`/`gate-*` 런
디렉터리 0개). 아래는 그 등록에 대해 **실행이 답한 것**이고, 상세는 `docs/RUNS.md` 의
"Phase 3 — the runs" 다.

| | 결과 |
|---|---|
| **리플렉스 게이트 3종**(§8.1) | **3/3 PASS.** `recover_death` 4.62s · `cure` 11.26s · `reconnect` 1.28s. 96개 런에서 한 번도 안 돌던 세 경로가 실제로 돌았다 — **Phase 1·2 의 빚 중 이 절반은 갚혔다.** 못 갚은 절반도 그대로다: 자연 발생 근거는 `reconnect` 만 얻었고(게이트 4일 전부에서 강제 없이 발화), `recover_death` 는 부활이 장비를 벗기지 않아 §1.2(c) 의 **핵심 분기(시체에서 회수해 다시 입기)를 타지 않았다** |
| **컴팩션 게이트**(§8.2) | **PASS.** 이 프로젝트 최초의 컴팩션. hook 2회, 재주입 `["goal","identity","lessons:3"]` 확인, 그리고 미측정으로 남아 있던 **`COMPACT_KEEP` 의 `customInstructions` 가 먹었다.** 다만 훅·휴리스틱 **불일치 2회**(체크 2 실패)이고, 임계 100k 인데 65,473 에서 압축됐다 — §8.2 가 CLI 의 윈도우를 읽은 방식이 실행에 의해 지지되지 않는다 |
| **저작 루프**(§3) | **3/3 후보.** `gear_up`·`hunt_one`·`bank_all` 을 실제 SDK 세션이 썼고, 셋 다 AST 통과·1단 3/3·**각 1회 반복**·총 \$1.17. 경로 게이트는 세 세션 전부에서 `Bash` 를 막았다 |
| **§7.3 의 등록된 예측** | **반증.** "`hunt_one` 은 첫 시도에 실패한다" 는 결과로는 맞았으나 **이유가 틀렸다** — 실패 원인은 분기가 아니라 D29(인자 타입 선언이 `integer`)였고, 선언을 고치면 같은 소스가 3/3 이며 새 세션이 1회 만에 통과한다. 예측의 실제 주장(분기가 어렵다)은 **아직 시험되지 않았다** |
| **R-B**(§1.2) | **분기 (1) — 배관 결함.** `topk:report` 가 4회 발화해 실제 교훈을 찾았고 `reached_messages` 는 **0**. 렌더된 교훈 한 줄이 207·241자인데 `REPORT_MAX_CHARS = 200` 이라 `_fit` 이 전부 버린다. §1.2 의 "k=2, 200자" 산술이 이 레포가 실제로 쓰는 교훈 길이와 맞지 않는다. `classify.py` 체크 **(o)** 가 기계적으로 발화했다 — 수리는 실패했고 **수리의 측정 장치는 작동했다.** 쌍 2 는 같은 결함을 두 번 재는 것이라 실행하지 않았다 |
| **스킬 라이브 게이트**(§4.2·§4.3) | **저작 2/3 승격.** `hunt_one`(fitness 109.62 vs 0.00)과 `bank_all`(5.83 vs 2.01)이 3단 전부 통과해 `library.json` 에 등록됐다 — §7.3 이 B8 첫 절의 합격선으로 등록한 "셋 중 2개"다. `gear_up` 은 2단에서 떨어졌고 승격되지 않았다. **§7.3 의 예측이 두 번째로, 같은 방향으로 뒤집혔다**: 분기가 있는 `hunt_one` 이 통과하고 "결정이 0" 이라던 `gear_up` 이 떨어졌다 — `gear_up` 이 실제로 품고 있던 결정(어느 팩 아이템이 이 레이어를 차지해야 하는가)을 예측이 결정으로 안 셌기 때문이다. **손으로 쓴 `hunt_one` 은 같은 포켓·같은 캡에서 세 번 다 실패했다** |
| **B7 · B8** | **미실행 — 오늘 돌 수 없다는 것이 결과다.** §5.3 은 **오늘 승격된 스킬을 오늘 노출하지 않는다**(`library.py:508`, `today=2026-08-28` 이면 셋 다 노출·컴파일). B8 의 정의가 "**다음 날** L2 가 검색·사용"(PLAN §9 첫 절 원문)이므로 우회하면 B8 이 정의상 미측정이 된다. `--today` 구멍을 뚫지 않기로 했고, §7.2 가 `none` 팔을 "**동시 실행**"으로 등록했으므로 `none` 만 먼저 돌리지도 않는다. **9일 3팔은 승격 다음 날 한 덩어리로 간다** |
| **B2-solo**(§7.4) | **라이브 미시도 — 이유는 Minoc 스테이징 부재.** `gump_reply` 있음, `MockBody` 채굴·제련·제작 체인 있음(테스트로 증명). `stage_miner` 만 없다. §7.4 가 이 경우에 쓰라고 등록한 문장 그대로 |

**라이브 예산**: 22일 상한 중 약 **6.6일** 사용(게이트 4 × 0.25 + 컴팩션 2 + R-B 2).
남은 약 15일이 B7 9일 + 예비를 덮는다.

**하네스 결함 12건**(D24–D35). 그중 **다섯**(D29·D30·D31·D34·D35)은 **모델이나 스킬에
대한 진술처럼 읽히는 숫자를 만들어 내고 있었고 전부 발표 가능한 결과로 살아남았을 것이다.**
D34 는 `hunt_one` 에 null 인자를 줬고, D35 는 스킬 창에 대조 창의 두 배를 줬으며, 둘 다
스킬 실패로 기록됐다. **진짜 설계에 대한 결과 — `hunt_one` 이 60초 스킬 캡에 안 들어간다 —
는 그 넷을 치운 뒤에야 보였다.** 상세는 `RUNS.md`. 나머지: 상세는 `RUNS.md`. 그중 셋이 이 태스크가 아니었으면 조용히
지나갔을 종류다 — D29(저작된 스킬의 인자 타입)는 B7 의 authored 팔 3분의 2를 못 돌게
만들고 있었고, D30 은 그것을 **모델 탓처럼 보이는 문장**으로 보고했으며, D31 은 R-B 를
소리 없이 무력화하고 있었다.

---

## 1. 등록된 수리 3건

### 1.1 R-A — `set_goal` 이 종류를 **받는다**

**등록된 원문**(`docs/RUNS.md`, "B4 — the two re-runs" 의 마지막 인용 블록):

> §8.3's `intent_kind` table maps goal TEXT to a predicate over tool calls, and the model
> writes goals in a vocabulary the table does not share. Two of five live restarts were
> scored as having abandoned an intention they had visibly resumed. **A goal's kind should
> come from the harness at `set_goal` time — §1.4's own design note says exactly that
> ("`set_goal` is separate from `remember` because of B4… a free-text goal is one a
> machine cannot read") — and Phase 2 shipped the classifier on the reading side instead.**
> That is the registered repair, and it belongs to Phase 3.

**수리는 "분류기를 옮기는 것"이 아니다.** `controller/b4.py:167` 의 `intent_kinds` 독스트링
바로 위에 이렇게 적혀 있다(`b4.py:29-33`):

> **`intent_kind` is computed from the goal's TEXT, and the model never sees it.** §8.3
> puts the stamping inside `set_goal` … Classifying the same text at judgement time is the
> same function of the same bytes and gives the same answer — what it gives up is nothing.

**b4-live-4 가 그 문장을 반증했다.** 목표는 `"Gear up (plate + katana), find the four NPCs
around the stand, then earn gold and bank it."` 였고 `intent_kinds` 는 `["bank"]` 를
돌려줬다 — 그리고 **옳게** 돌려줬다. 표의 어느 행에도 "earn" 이 없고 "gear up" 이 없다.
읽는 쪽에 무엇을 갖다 놓아도, **텍스트가 어휘를 안 갖고 있으면 같은 함수는 같은 답을 준다.**

그래서 수리는 **모델에게 묻는 것**이다.

**설계.**

```python
# anima_agent/memory/store.py
@dataclass
class Goal:
    text: str
    run: str = ""
    tick: int = 0
    kind: str = "other"          # 모델이 선언한 것 (NEW)
    kinds_derived: tuple[str, ...] = ()   # 텍스트에서 유도한 것 (NEW, 기록 전용)
```

**인터페이스.** `set_goal` 의 스키마에 `kind` 를 더한다 — 열거형이고, `null` 이 없다.

| | Phase 2 | Phase 3 |
|---|---|---|
| 스키마 | `{text: str(≤200)}` | `{text: str(≤200), kind: enum}` |
| `enum` | — | `bank, fight, buy, loot, equip, explore, other` — `controller/b4.py:57-68` 의 `INTENT_WORDS` 키 + `explore` |
| 판정 | `intent_kinds(goal_text)` 가 텍스트를 읽는다 | `goal.kind` 를 그대로 쓴다 ; `kinds_derived` 는 **나란히 기록만** |

`explore` 를 더하는 이유: b4-live-4 의 "find the four NPCs around the stand" 는 여섯 종류
어디에도 안 들어가고, `other` 로 떨어지면 판정이 안 된다. `explore` 의 진전 술어는
"현재 위치에서 반경이 늘어난 `walk_to` 또는 `look` 이 새 mobile 을 관측에 넣었다"이다.

**도구 설명에는 언제 목표를 세울지도, 어느 종류를 고를지도 안 적는다.** §5.1 의 규율 그대로다.
설명에 더하는 것은 한 문장이다:

```
`kind` is which shelf this goal belongs on — it is how your body recognises the same
intention when it comes back to it.
```

**두 신호를 다 적고 어긋나면 센다.** `meta.json.b4` 와 `memory.jsonl` 의 `set_goal` 행이
`kind`(선언)와 `kinds_derived`(유도)를 둘 다 갖고, 다르면 `goal_kind_disagreement` 가 오른다.
PHASE2-IMPL §6.3 이 컴팩션 두 신호에 대해 한 것과 **같은 결정, 같은 이유**: 두 신호가 다른
것은 그 자체로 발견이고, 조용히 하나를 이기게 하면 그것이 D4 다.

**이것이 자기보고 시험이 되지 않는 이유.** 모델이 정하는 것은 **어느 선반인가**뿐이고,
"그 선반을 향해 나아갔는가"의 술어는 여전히 하네스의 것이다(`b4.py:256` `progressed`,
`b4.py:268` `_aimed_right` — `walk_to` 는 **거리가 줄어야** 진전이다). 모델은 자기 목표를
말할 수 있고, 자기가 그것을 했다고 말할 수는 없다.

**테스트**(`tests/test_goal_kind.py`): 일곱 종류 각각 왕복 ; `kind` 없는 옛 `goals.md` 를
읽으면 `kinds_derived` 로 폴백하고 `legacy: true` 를 적는다 ; b4-live-1/-2/-3/-4 의 목표
텍스트 네 개가 픽스처로 들어가 **선언과 유도의 차이가 각각 기록된다** ; `MAX_INTENT_KINDS`
(`b4.py:164`)는 선언 경로에선 의미가 없으므로 유도 경로에만 적용된다.

### 1.2 R-B — top-k 를 어디에 싣는가 · **자체 사전 등록**

**등록된 원문**(`docs/RUNS.md`, B6 §3.1):

> The registered repair is **not** a prompt sentence telling the model to call `recall`; it
> is §5.2's re-examination of where top-k is carried, and that is an experiment change that
> gets its own registration.

**측정된 사실.** B6 두 쌍의 D2 에서 모델의 `recall` 호출은 0회와 1회였다. 기억이 프롬프트에
닿은 것은 **하루 2개 메시지**(오프닝 3히트 + 시체 웨이크 1회 2히트)뿐이었고, 그 하루의
툴콜은 53회와 64회였다. 즉 **기억은 하루의 3.1–3.8% 의 메시지에만 존재했다.**

PHASE2-IMPL §5.2 가 그 배치를 고른 이유는 두 개였고, 둘 다 여전히 옳다:

> 리포트의 모든 줄은 **관측**이다 … 검색된 교훈은 관측이 아니다. 섞으면 모델이 "본 것"과
> "기억한 것"을 구별할 수 없고 … 그리고 리포트는 **모든 툴 결과에 붙으므로**, 하루 50콜이면
> 같은 교훈이 50번 실린다.

**그러므로 수리는 "리포트에 넣는다"가 아니다.** 그것은 §5.2 가 이미 거절한 것이고, 거절
이유는 측정에 의해 약해지지 않았다. 수리는 **세 번째 자리**를 만드는 것이다.

#### R-B 사전 등록 (실행 전 단독 커밋, §11 P3-F)

**무엇을 바꾸는가.** 웨이크에만 실리던 `[you wrote]` 블록을, **툴 결과 뒤 리포트에도 싣되
조건부로** 싣는다. 조건 셋, 전부 기계적이다.

| # | 조건 | 근거 |
|---|---|---|
| 1 | 직전 툴콜의 `Outcome.kind` 가 `{blocked, timeout, no_offer, bounced, refused, no_change}` 중 하나 | 무언가가 안 됐을 때가 "전에 이런 걸 적었다"가 쓸모 있는 유일한 순간이다. `cognition/reflect.py:97` 의 `BAD_OUTCOMES` 와 같은 집합에 `refused`/`no_change` 를 더한 것 |
| 2 | 그 결과 텍스트로 뽑은 top-k 의 **집합이 직전에 실은 것과 다르다** | `render_wake` 가 이미 쓰는 규율(`controller/day.py:755-784`). 같은 교훈이 50번 실리는 것을 막는 것이 §5.2 의 두 번째 이유였고, 이 조건이 그것을 그대로 막는다 |
| 3 | 하루 **최대 8회** (`MEMORY_IN_REPORT_MAX = 8`) | B1 의 나쁜 결과 수는 하루 5–15회다. 8 은 그 중앙이고, 하루 예산을 ≤ 8 × 200자 = 1,600자 ≈ 400토큰으로 묶는다 — 121k 하루의 0.33% |

블록은 `k=2`, 200자 캡, 이름은 웨이크와 **같이** `[you wrote]` 다. **`[you wrote]` 는 리포트의
마지막 줄 뒤에 오고 리포트의 일부가 아니다** — 렌더러는 리포트 문자열을 만들고, 그 뒤에
빈 줄과 블록을 붙인다. `test_report_v2.py` 의 "리포트에 `[you wrote]` 가 없다" 스냅샷은
**그대로 유지된다**(리포트 렌더러는 안 바뀐다). 붙이는 것은 `ToolRunner` 가 아니라 그 위의
`make_report_fn`(`tools/v0.py`)이고, 이 구분이 §5.2 의 첫 번째 이유 — "관측과 기억을 섞지
않는다" — 를 지킨다.

**무엇으로 측정하는가.**

| 지표 | 어디서 |
|---|---|
| `memory_reached_messages` — 그 날 기억이 실린 메시지 수 | `day.jsonl` + `memory.jsonl`, 하네스가 센다 |
| `recall` 모델 호출 수 | `tool_calls.jsonl` |
| `tool_calls`, `turns`, `banked`, `deaths` | `meta.json` |
| `[you wrote]` 블록에 실린 lesson 경로별 인용 횟수 | `memory.jsonl` 의 새 `op: "carried"` 행 |

**합격(= 이 수리가 효과가 있었다고 말할 수 있는 조건).** 같은 픽스처의 쌍
(D1 `--memory fresh` → D2) 을 **≥2 쌍**, R-B 켠 채로 돌려서:

1. `memory_reached_messages(D2) ≥ 8` — **배관이 실제로 닿았다.** B6 의 2 에 대해 4배.
2. 그리고 `tool_calls(D2) ≤ tool_calls(D1)` **또는** `banked(D2) ≥ banked(D1)`, 두 날 모두
   `deaths == 0` — B6 §8.5 의 OR 그대로.

**무엇이면 실패인가 — 세 갈래를 미리 나눈다.**

- **(1) 이 안 되면**: 배관 결함. 모델 결과가 아니고 재실행한다. `classify.py` 의 새 체크
  **(o)** 가 `meta.memory.reached_messages < 3` 인 날에 발화한다.
- **(1) 은 되는데 (2) 가 안 되면**: **그것이 답이다 — 기억은 닿았고 쓸모가 없었다.** 그러면
  R-B 는 되돌리지 않고(닿는 것 자체가 §5.3 의 전제다) **§5.3 의 라이브러리 노출을 웨이크가
  아니라 이 자리에 놓는 근거가 사라진다**. 그 경우 §5.3 은 "도구로만 노출"로 축소된다.
- **차이가 B1 밴드(±20% 툴콜, ±20% banked) 안이면**: B6 과 **같은 문장을 그대로 쓴다** —
  `underpowered — 두 쌍이 분산과 구별하지 못하는 일관된 방향`. 새 문장을 만들지 않는다.

**등록된 예측**: `memory_reached_messages` 는 **8–12** 로 오른다(조건 1 의 발화 빈도가 하루
나쁜 결과 5–15회이고 조건 3 이 8 로 자른다). **`tool_calls` 는 줄지 않는다고 예측한다** —
근거는 B6 이 이미 한 번 틀린 예측을 했고, 그때보다 나은 근거가 지금도 없기 때문이다. 이
예측을 여기 적는 이유는 §7 의 B7 과 R-B 를 **같은 날에 섞지 않기 위해서**다(§7.4).

**비용**: 쌍 2회 = 라이브 4일 ≈ **$12**.

### 1.3 R-C — `deeds` : 내가 한 일

**등록된 원문**(`docs/RUNS.md`, B4 §2):

> It could not have known. Which corpses it had already emptied lived in the dead process's
> `SensedBody`, and **nothing in `memory/` carries that fact**. §12 R10 said the value of the
> `files`/`resume` contrast is that the set difference names what §1's memory surface is
> missing; the first named item is: **which corpses I have already emptied.**

**진단을 한 단계 넓힌다.** 문제는 시체가 아니다. `memory/<persona>/` 의 네 선반
(`identity`/`goals`/`places`/`people`) 과 `lessons/` 는 전부 **모델이 쓴 문장**이고, **몸이
한 일**은 하나도 안 들고 있다. 그런데 하루의 되돌이를 막는 사실은 거의 전부 후자다: 어느
시체를 비웠는가, 어느 상인이 무엇을 안 팔았는가, 어느 타일이 막혔는가, 무엇을 이미 입었는가.
`controller/b4.py:300-302` 의 `REDO_KINDS` 가 정확히 그 세 가지를 이미 세고 있다 —
**하네스는 알고 있고, 캐릭터는 모른다.**

**설계 — 다섯 번째 선반, 모델이 못 쓰는 선반.**

```
memory/<persona>/
  deeds.jsonl        # 하네스만 쓴다. 모델은 못 쓴다. 프롬프트에 통째로 안 들어간다
```

한 행:

```json
{"ts":"…","run":"warrior_day-…","seg":0,"tick":628,"kind":"emptied",
 "serial":"0x40020024","graphic":8198,"where":[2589,406],"detail":"holds 1 item and none of them are valuables"}
```

`kind` 의 닫힌 어휘 — `REDO_KINDS` 에서 나오고 그 이상 넓히지 않는다:

| `kind` | 언제 | 누가 쓰나 |
|---|---|---|
| `emptied` | `loot` 가 `no_change` 또는 마지막 아이템을 가져갔다 | `tools/v1.py::_loot` |
| `worn` | `equip` 가 `done` | `tools/v1.py::_equip` |
| `no_offer` | `vendor_buy`/`vendor_sell` 가 `no_offer` | `tools/v1.py` |
| `blocked_tile` | `walk_to` 가 `blocked` 로 끝났고 목적지가 있다 | `tools/v0.py::_walk_to` |
| `banked` | `drop_into(bank)` 가 `done` | `tools/v0.py::_drop_into` |

**왜 `remember` 의 새 `where` 가 아닌가.** 세 이유.

1. **모델이 쓰면 안 되는 종류의 사실이다.** `remember` 는 `evidence` 를 요구하고 중복을
   거절한다(§1.3) — 그것은 **교훈**의 규약이다. "이 시체를 비웠다"는 교훈이 아니라 회계이고,
   회계를 모델에게 쓰게 하면 안 쓴 날이 "안 했다"와 구별이 안 된다.
2. **`KINDS`(`memory/store.py:48`)와 `remember` 스키마의 enum 이 한 몸이다.** 넓히면
   `tools_sha` 가 바뀌고 프리픽스가 커진다. `deeds.jsonl` 은 도구를 하나도 안 더한다.
3. **256 KB 상한(`memory/limits.py:51`)에 안 센다.** 하루 30–60행 × 200 B ≈ 12 KB/일이고,
   `.attic` 과 같은 취급이다. 대신 자체 보존 규칙을 갖는다: **최근 3일 또는 4,000행 중 큰 쪽**.

**어떻게 읽히는가 — 두 소비자, 프롬프트는 아니다.**

| 소비자 | 무엇을 |
|---|---|
| **재시작의 `[restart]` 메시지**(§3.3) | 오늘(`run` + 모든 `seg`)의 `emptied`/`worn` 만, **최대 12개 시리얼을 한 줄로**. `"you have already emptied 0x40020024, 0x4002003A, … (7 corpses)"`. 이것이 b4-live-2 를 불가능하게 만드는 자리다 |
| **스킬 런타임**(§2.6) | `deeds(kind, serial) -> bool` — DSL 의 읽기 프리미티브. `loot_all_corpses` 가 이미 비운 것을 건너뛰는 방법이고, 이것이 스킬이 멱등해지는 방법이다 |
| **저작 에이전트**(§3.2) | 실패한 하루의 입력. `tool_calls.jsonl` 이 "모델이 뭘 불렀나"라면 `deeds.jsonl` 은 "세계가 어떻게 됐나"다 |

**프롬프트에 실리지 않는 이유는 저널과 같다**(§1.4): 하루 4,000행짜리 회계가 top-k 에 들어가면
top-k 가 회계로 찬다.

**재시작을 건너 산다.** `deeds.jsonl` 은 `memory/<persona>/` 에 있으므로 프로세스 수명과
무관하고, 같은 파일에 append 된다. `resume.json` 에는 **아무것도 안 더한다** — §3.3 의 표는
"관측이 답하지 못하는 것"만 담고, 이것은 파일이 답한다.

**테스트**(`tests/test_deeds.py`): 다섯 `kind` 각각 한 줄씩 ; 모델이 못 쓴다(도구가 없다) ;
보존 규칙 ; `[restart]` 줄이 12개에서 잘린다 ; **b4-live-2 의 재현** — 캔드 하루가 시체를
비우고, 컨트롤러를 파괴하고, 새 컨트롤러의 `[restart]` 가 그 시리얼을 말하고, `redo_calls`
가 0 이다.

---

## 2. 스킬 DSL

### 2.1 왜 파이썬 부분집합인가 — 그리고 무엇이 스킬이 아닌가

**스킬은 도구다.** 등록되면 `ToolSpec` 이 되고(`tools/spec.py:52`), `mcp__uo__<name>` 으로
나가고, `ToolRunner.dispatch` 를 통과하고, `tool_calls.jsonl` 에 한 행을 남긴다. 새 실행
경로가 아니라 **기존 경로의 새 입주자**다. 이것이 결정이고, 그 값은 세 가지다: 초기화
단언(`llm/claude_sdk.py:862`)이 그대로 성립하고, `classify.py` 의 열두 체크가 그대로 돌고,
리플레이(`test_replay_phase2.py`)가 그대로 돈다.

**스킬이 아닌 것 셋.**

- **말과 기억과 목표는 스킬이 못 만진다.** `say`, `remember`, `recall`, `set_goal`,
  `goal_done`, `wiki_search`, `wiki_read` 는 프리미티브 화이트리스트에 **없다**. 근거는
  PLAN §3.1-2 의 병목 결정자다 — "채팅 모듈은 '곡괭이 줄게' 하고 행동 모듈은 딴짓하던 문제".
  코드가 쓴 교훈은 §12 R1 이 말하는 규칙이고, 코드가 세운 목표는 B4 가 측정하려던 것이
  아니다.
- **스킬은 다른 스킬을 못 부른다.** 깊이 1. 이유는 §2.4 의 캡이 합성 가능해야 하는데, 합성
  가능한 캡은 캡이 아니기 때문이다. 그리고 스킬 A 가 스킬 B 를 부르면 B 를 폐기할 때 A 가
  조용히 깨진다(§5.4).
- **스킬은 자기 성공을 선언 못 한다.** §2.6.

### 2.2 프리미티브 화이트리스트

**행동 프리미티브 — 18종.** `TOOLS_V2` 25종에서 `mind` 그룹 6종(`tools/v2.py:231`)과 `say`
를 뺀 것이다. 이름과 인자와 반환은 도구의 것과 **바이트 동일**하다 — 사본이 없다는 것이
요점이고, 스킬 런타임은 같은 `ToolSpec.run` 을 부른다.

```
look  walk_to  walk  use  popup_request  popup_select  pick_up  drop_into  drop_at  wait
war_mode  attack  loot  equip  target  vendor_buy  vendor_sell  wait_for_event
```

여기에 **P3-B 가 하나를 더한다**(§0.3):

| 도구 | 인자 | 의미론 | 결과 문구 예 |
|---|---|---|---|
| `gump_reply` | `serial`, `gump_id`, `button`(0–255), `switches`(≤8 int, null 허용) | 열린 검프에 버튼 하나로 답한다. 열린 검프가 없으면 거절 — 답을 삼키는 커서와 같은 이유(`target` 의 규약, `tools/v1.py:265-268`). `GumpResponse`(`anima2/contract.py:728`)를 보내고 다음 `POPUP_WAIT_TICKS` 동안 검프 목록의 변화를 관측으로 판정한다 | `done: gump 0x… answered with button 21 — the window closed` / `no_change: gump 0x… is still open and unchanged after 5 observes` / `refused: no gump is open — nothing is asking you anything` |

**읽기 프리미티브 — 세계를 묻는다, 세계를 안 건드린다.** `look` 은 도구이므로 틱을 쓰고
행을 남긴다. 스킬 안에서 상태를 읽는 것은 도구가 아니라 순수 함수여야 한다.

| 함수 | 반환 | 출처 |
|---|---|---|
| `me()` | `{hp, hp_max, mana, stam, gold, weight, pos, dead, war, poisoned}` | `SensedSnapshot.obs.player` |
| `pack()` | `[{serial, graphic, amount, name, layer}]` | `obsview.pack_items` |
| `worn()` | 같은 모양, 착용 중인 것 | `obsview` |
| `nearby(notoriety=None, max_dist=None)` | `[{serial, name, notoriety, dist, hp_frac}]` | `obs.mobiles` |
| `corpses(max_dist=None)` | `[{serial, pos, dist, mine}]` — `mine` 은 `SensedSnapshot.attacked` | `obs.items` + `obs.corpse_of` |
| `ground(graphic=None, max_dist=None)` | `[{serial, graphic, amount, pos, dist}]` | `obs.items` |
| `bank()` | `{serial, open, amount(graphic)}` 또는 `None` | `SensedSnapshot.bank` |
| `held()` | `{serial, graphic, amount}` 또는 `None` | `SensedSnapshot.held` |
| `deeds(kind, serial)` | `bool` (§1.3) | `deeds.jsonl` 의 인메모리 인덱스 |
| `alarms()` | `[{name, text}]` | `WatcherBoard.alarms` |
| `ticks_left()` | `int` — 이 스킬 호출에 남은 틱 (§2.4) | 런타임 |

전부 **딕셔너리와 스칼라만** 돌려준다. 관측 객체나 `SensedSnapshot` 을 스킬에 넘기지 않는
이유는 §2.3 의 속성 화이트리스트 때문이다 — 임의 객체가 들어오면 `.__class__` 한 번으로
AST 검사가 무의미해진다.

**표준 라이브러리는 없다.** `len`, `min`, `max`, `abs`, `sum`, `sorted`, `range`,
`int`, `str`, `float`, `bool`, `list`, `dict`, `set`, `any`, `all`, `enumerate`, `zip`
— 열여덟 개. `import` 는 §2.3 이 금지한다.

### 2.3 AST 검사 규칙 — 그리고 `eval`/`exec` 이 왜 특별한가

`anima_agent/skills/check.py::check(source) -> CheckResult`. 파싱 후 노드를 순회하며
**화이트리스트에 없는 것을 만나면 그 자리에서 실패**한다. 거부는 예외가 아니라 문장이다 —
저작 에이전트가 그것을 읽고 고쳐야 하기 때문이다(§3.3).

**허용 노드**: `Module`, `FunctionDef`(정확히 하나, 최상위), `arguments`/`arg`, `Return`,
`Assign`, `AugAssign`, `AnnAssign`, `Expr`, `If`, `For`, `While`, `Break`, `Continue`,
`Pass`, `Compare`, `BoolOp`, `UnaryOp`, `BinOp`, `IfExp`, `Call`, `Name`, `Constant`,
`Tuple`, `List`, `Dict`, `Set`, `Subscript`, `Slice`, `Attribute`, `JoinedStr`,
`FormattedValue`, `ListComp`/`comprehension`, 그리고 비교·산술 연산자 노드들.

**금지 노드**: `Import`, `ImportFrom`, `ClassDef`, `AsyncFunctionDef`, `Await`, `Yield`,
`YieldFrom`, `Lambda`, `Global`, `Nonlocal`, `With`, `AsyncWith`, `Try`, `TryStar`,
`Raise`, `Assert`, `Delete`, `Starred`, `NamedExpr`(월러스), `MatchStatement`.

**금지 이름**(`Name` 또는 `Attribute` 어디에 나오든): `eval`, `exec`, `compile`,
`__import__`, `open`, `getattr`, `setattr`, `delattr`, `globals`, `locals`, `vars`,
`dir`, `input`, `breakpoint`, `type`, `super`, `object`, `memoryview`, 그리고 **`__` 로
시작하는 모든 이름과 속성**.

**`Attribute` 는 화이트리스트 필드에만.** 읽기 프리미티브가 돌려주는 딕셔너리는 `["key"]`
로 읽는다. `.` 접근이 허용되는 것은 **결과 객체의 세 필드**뿐이다: `.kind`, `.text`,
`.data`. 다른 이름 뒤의 `.` 은 전부 거부다. (`_`, `.data["…"]` 를 통해 구조화 결과에
닿는다.)

**`eval`/`exec` 금지가 특별한 이유 셋 — 그리고 셋 다 이 프로젝트의 파일에 근거가 있다.**

1. **AST 화이트리스트는 런타임에 새 코드가 안 생길 때만 건전하다.** 위 목록 전체가
   `eval("__import__('os')...")` 한 줄에 무너진다. 노드 검사는 **텍스트가 곧 프로그램**일 때만
   성립하는 논증이고, `eval` 은 그 전제를 없앤다.
2. **§4.4 의 사람 리뷰가 리뷰하는 것과 실행되는 것이 같아야 한다.** PLAN §11 item 6 이
   "Phase 3 에선 리뷰 후"라고 정했고, 리뷰는 디스크의 텍스트를 본다. `exec` 은 리뷰된 것과
   실행된 것 사이의 연결을 끊는다. anima2 의 커널이 같은 이유로 **디스크 상태를 git 으로
   확인한다**(`../anima2/anima2/foundry/eval.py:115-155` `assert_kernel_clean` — "refuse to
   score if the kernel tree has any uncommitted change").
3. **지시로는 안 된다.** PLAN §8 이 기록한 대로 DGM 은 **지시받았음에도** 자기 탐지 마커를
   지웠다. 방어는 구조적이어야 하고, 문장이면 안 된다.

**추가 검사 넷** (AST 만으로는 안 잡히는 것):

| 검사 | 왜 |
|---|---|
| 함수는 정확히 하나, 이름은 파일명과 같고, `snake_case`, 인자는 선언된 스키마와 일치 | 등록 시 `ToolSpec` 을 기계로 만든다 |
| 소스 ≤ **8 KB**, 문(statement) ≤ **120**, 중첩 깊이 ≤ **4** | 사람 리뷰가 가능한 크기. `wiki_read` 의 8 KB 캡(`kb/tools.py:48`)과 같은 숫자, 같은 이유 |
| `while` 은 반드시 `ticks_left()` 또는 카운터를 조건에 포함 | 정적으로 검사 가능한 형태만 허용. 못 하면 거부하고 "`while` 조건에 `ticks_left()` 를 넣어라"라고 말한다 |
| 프리미티브 호출 문 개수 ≤ **24** (정적) | §2.4 의 동적 캡과 같은 숫자. 정적으로 이미 넘으면 실행할 이유가 없다 |

### 2.4 캡 — 틱·호출·반복·시계

| 캡 | 값 | 근거 |
|---|---|---|
| `SKILL_TICK_CAP` | **150 틱** | 라이브 0.4 s/틱에서 60초. `WALK_TO_DEADLINE_S = 60.0`(`body/activities.py:113`)과 같은 값 — 우리 도구 중 가장 관대한 데드라인이고, 스킬이 그보다 오래 몸을 쥐면 그것은 도구가 아니라 하루다 |
| `SKILL_CALL_CAP` | **24 프리미티브 호출** | 측정된 가장 긴 정형 블록이 7(`equip`)이고, 하루 평균 툴콜이 54다(§0.2). 24 는 전자의 3배이고 후자의 절반 미만이다 |
| `SKILL_LOOP_CAP` | **200 반복** | 어느 `for`/`while` 도. 캡에 닿으면 `blocked` 로 끝난다 |
| `SKILL_WALL_S` | **90.0 s** | 틱 캡의 벽시계 백스톱. 몸이 안 도는 동안(브릿지 정지) 틱이 안 늘어나는 경우를 위해서다 |

**초과는 예외가 아니라 결과다.** 캡에 닿으면 스킬은 그 자리에서 멈추고
`Outcome("timeout", …)` 을 돌려준다. `ok=False` 는 여전히 `schema_rejected`/`body_error`
전용이다(POC-IMPL §7).

**매 프리미티브 앞에서 네 가지를 검사한다** — 이 순서로:

1. `ToolRunner._closed_reason`(`runner.py:118`) — 하루가 끝났는가. 끝났으면 즉시 반환.
   run d-m2 가 200틱 하루의 203틱에 334골드를 은행에 넣은 그 모양이고(§`_say_goodnight`
   독스트링), 스킬은 이미 `dispatch` 의 게이트를 지나 안에 있으므로 **다시 봐야 한다**(C14).
2. 캡 넷.
3. 직전 프리미티브의 결과가 `interrupted` 였는가 — 리플렉스가 몸을 가져갔다. 즉시 반환하고
   **삼키지 않는다**(C13).
4. `loop.dead` — `LoopDead`.

### 2.5 실행 샌드박스 — 두 경계, 두 위협

**둘을 섞으면 둘 다 못 막는다.**

| | 저작 시점(§3) | 실행 시점(§2) |
|---|---|---|
| **위협** | 에이전트가 이 머신에서 임의 코드를 쓰고 돌린다 | 등록된 스킬이 세계에서 무한히 행동한다 |
| **경계** | git 워크트리 + Agent SDK `sandbox`(§3.1) + 네트워크 도메인 없음 | AST 화이트리스트 + §2.4 의 캡 + 프리미티브당 한 행 |
| **왜 반대로는 안 되나** | AST 검사는 저작 에이전트에겐 무의미하다 — 걔는 `Bash` 를 갖고 있다 | OS 샌드박스는 세계에서의 행동을 **전혀** 안 막는다. 그리고 몸은 스레드가 소유한다(`BodyLoop`, POC-IMPL §4) — 서브프로세스는 관측 스트림 전체를 IPC 로 넘겨야 하고, 그것은 새 계약이다 |

**그래서 스킬은 `ToolRunner` 의 스레드에서, 제한된 네임스페이스로, 인프로세스로 돈다.**
네임스페이스는 §2.2 의 세 목록(행동 19 + 읽기 11 + 빌트인 18)뿐이고 `__builtins__` 는
비어 있다.

**여기에 하나가 더 있고, 이것이 (b) 비평이 잡은 것이다**(§13 C6). `ToolRunner._lock` 은
평범한 `threading.Lock` 이고(`runner.py:119`) `_run_locked` 전체를 감싼다. **스킬이
`dispatch` 를 다시 부르면 데드락이다.** 그래서 스킬 런타임은 `dispatch` 가 아니라
`ToolSpec.run(ctx, args)` 를 직접 부르고, 자기 행을 `skill_steps.jsonl` 에 쓴다(§9.1).
`RLock` 으로 바꾸는 것은 **안 한다** — 그러면 스킬 안의 프리미티브가 `tool_call_idx` 를
소비하고, 조인 규칙(`llm/claude_sdk.py:907`: "k번째 `mcp__uo__*` 툴 사용이
`tool_call_idx` k")이 무너진다. 그 규칙은 리플레이와 (b) 체크와 `pairs.jsonl` 이 전부
서 있는 자리다(PHASE2-IMPL §13 C15).

### 2.6 반환 형식 — 그리고 스킬이 자기 성공을 선언 못 하는 법

스킬의 결과는 **마지막 프리미티브의 `Outcome` 과 관측 델타에서 계산**된다. 스킬 코드는
`Outcome` 을 만들 수 없다 — `return` 하는 것은 **딕셔너리 하나**이고, 런타임이 그것을
검증한다.

```python
def gear_up():
    worn_now = {w["graphic"] for w in worn()}
    put_on = []
    for item in pack():
        if item["layer"] is None or item["graphic"] in worn_now:
            continue
        r = equip(serial=item["serial"], layer=None)
        if r.kind == "interrupted":
            return {"note": "a reflex took the body", "put_on": put_on}
        if r.kind == "done":
            put_on.append(item["serial"])
    return {"put_on": put_on}
```

런타임이 붙이는 것:

| 필드 | 누가 |
|---|---|
| `kind` | **런타임.** 규칙 넷: 프리미티브를 0회 불렀으면 `no_change` ; 마지막 프리미티브가 `interrupted` 면 `interrupted` ; 캡에 닿았으면 `timeout` ; 그 외에는 **`done` 프리미티브가 하나라도 있으면 `done`, 아니면 마지막 프리미티브의 `kind`** |
| `text` | 런타임이 스킬 이름 + 반환 딕셔너리 + 프리미티브 요약으로 만든다: `done: gear_up put on 7 things (equip ×7, all done) in 34 ticks` |
| `data` | 스킬의 반환 딕셔너리 그대로. JSON 직렬화 가능해야 하고 ≤ 2 KB |

**스킬이 `kind` 를 못 정하는 이유**는 PLAN §1 의 실패 클래스 (c) 다 — "가짜 성공/실패:
정확한 홈 타일 요구 → 904g 날이 `landed=0/6`, 회계만 고쳤더니 수입 2배". 자기 성공을
선언하는 코드는 언젠가 거짓말을 하고, 그 거짓말은 `judge_value_after` 와 어긋날 때까지
안 보인다. 그래서 **`classify.py` 의 체크 (a) 가 스킬 안에서도 돈다** — `skill_steps.jsonl`
의 행 하나하나가 `tool_calls.jsonl` 의 행과 같은 모양이기 때문이다(§9.1).

**모델이 읽는 것.** `[last actions]` 의 다섯 슬롯에는 **한 줄만** 들어간다(C12):

```
gear_up() → done: put on 7 things (equip ×7, all done) in 34 ticks
```

일곱 줄을 넣으면 나머지 네 슬롯이 밀려나고, 한 줄만 넣으면 일곱 개의 행동이 숨는다. 해결은
**결과 텍스트가 단계별 흔적을 갖는 것**이다 — `[last actions]` 는 다섯 개의 *도구*에 대한
링이고(`tools/v0.py:273-283`), 행동 인식(PLAN §3.1-3)은 그 링이 아니라 방금 읽은 결과가
서비스한다.

---

## 3. 저작 루프

### 3.1 누가 쓰나 — 설치된 SDK 를 읽고 정했다

**모델**: `claude-opus-5`, `effort="high"`. L3 다(PLAN §3.2). **세션**: 하루 루프와도,
반성과도 **다른** 세션이다. **워크트리**: 매 시도마다 새로 만든다.

`ClaudeAgentOptions`(`claude_agent_sdk 0.2.144`, `types.py:1944-2415`)를 읽고 확정한 옵션
셋이다. 반성 세션(`cognition/reflect.py:445-501`)이 `tools=[]` 인 것과 대비해서 읽어야
한다 — **저작은 파일을 쓰고 테스트를 돌려야 하므로 정반대의 세션이다.**

| 옵션 | 값 | 근거 (`types.py`) |
|---|---|---|
| `cwd` | 워크트리 경로 | `:2061`. 저작 세션이 레포 본체를 못 보게 하는 첫 번째 벽 |
| `tools` | `["Read", "Write", "Edit", "Bash", "Glob", "Grep"]` | `:1944-1952` — 리스트로 내장 도구를 고른다. `WebFetch`/`WebSearch`/`Task` 는 **안 준다** |
| `allowed_tools` | 같은 여섯 | `:1955` |
| `mcp_servers` | `{}` | 저작은 세계를 안 만진다. `uo` 서버가 붙으면 저작 에이전트가 **살아 있는 캐릭터를 조종할 수 있다** |
| `setting_sources` | `[]` | `:2218`. 반성과 같은 이유 — 등록 안 된 `CLAUDE.md` 를 조용히 읽는 것을 막는다 |
| `strict_mcp_config` | `True` | `:1984` |
| `permission_mode` | `"acceptEdits"` | `:1991`, `PermissionMode`(`:25-27`). `bypassPermissions` 는 안 쓴다 — `can_use_tool` 을 가리기 때문(`:2110-2126` 의 `CanUseToolShadowedWarning`) |
| `sandbox` | `{"enabled": True, "autoAllowBashIfSandboxed": True, "allowUnsandboxedCommands": False, "network": {"allowedDomains": []}}` | `SandboxSettings`(`:887-931`), `SandboxNetworkConfig`(`:849-872`). `allowUnsandboxedCommands: False` 가 **모든** bash 를 샌드박스 안으로 강제한다 |
| `hooks` | `{"PreToolUse": [경로 게이트]}` | `:2128`. `can_use_tool` 이 아니라 훅인 이유는 SDK 자신이 적어 놓았다(`:2121-2126`): "To observe or gate *every* tool call regardless of permission rules, use a `PreToolUse` hook" |
| `max_turns` | 60 | `:2015` |
| `max_budget_usd` | **2.00 / 시도** | `:2021`. §12 R5 |
| `output_format` | `{"type": "json_schema", "schema": …}` | `:2309-2314`. 마지막 보고(무엇을 썼고 무엇이 실패했는지)를 파싱이 아니라 스키마로 받는다 |

**`PreToolUse` 훅이 막는 것 — 경로 하나.** 저작 세션이 쓸 수 있는 것은 워크트리 안의
`anima_agent/skills/generated/<name>/` 과 `tests/generated/<name>_test.py` 뿐이다. 그 밖의
`Write`/`Edit` 는 `PermissionResultDeny`(`types.py:247-252`)로 거부되고 **문장이 돌아간다**:
`"you may only write under anima_agent/skills/generated/<name>/"`.

특히 **`anima_agent/foundry/` 는 어떤 경로 규칙보다 강하게 막힌다**(§4.3). 두 겹이다: 위
훅이 경로로 막고, 승격 전에 `assert_kernel_clean`(§4.3)이 git 으로 확인한다. anima2 가
`tests/test_foundry_import_guard.py` 로 만든 그 불변량이고, PLAN §3.1-8 의 "평가기는
에이전트가 못 건드린다"의 코드다.

**워크트리.** `git worktree add /tmp/anima-skill-<name>-<n> HEAD`. 시도가 끝나면 diff 를
뽑아 본 레포에 **패치로** 적용하거나(승격, §4.4) 워크트리째 지운다. v1 `mutate.py` 의
패턴이고(`../anima/foundry/mutate.py:1-13`: "the kernel is reverted afterward by the
orchestrator so the mutation can never include a changed ruler"), 우리 쪽에서는 되돌릴 것이
아예 없다 — 커널이 워크트리 밖이 아니라 **훅에 의해 쓰기 불가**다.

### 3.2 무엇을 보고 쓰나

저작 세션의 프롬프트는 **네 조각**이고, 전부 파일에서 나오고 하나도 사람이 손으로 쓰지 않는다.

| 조각 | 어디서 | 왜 |
|---|---|---|
| **과제** | §6 커리큘럼의 한 행 | 이름, 한 문장 설명, 성공 조건(§4.1 의 단위 검증이 그것을 실행 가능하게 갖고 있다) |
| **프리미티브 카탈로그** | `tools.json`(런이 이미 쓴다, `llm/claude_sdk.py:227-243`) + §2.2 의 읽기 함수 표 | 19+11 의 이름·스키마·결과 문구. v1 이 `docs/actions.md` 를 만들어 준 그 자리(`../anima/foundry/HANDOFF.md:43-45`) |
| **DSL 규칙** | `anima_agent/skills/check.py` 의 화이트리스트를 **코드에서 렌더**한다 | 문서와 검사기가 두 곳이면 드리프트한다. PHASE2-IMPL §1.4 의 "개수는 `len()` 으로만 말한다"와 같은 규율 |
| **증거** | 아래 | 이것이 이 절의 실체다 |

**증거로 무엇을 주는가 — 하루 하나를, 세 파일로.**

| 파일 | 무엇 |
|---|---|
| `tool_calls.jsonl` | 모델이 무엇을 어떤 관측에서 불렀고 무엇이 돌아왔나 |
| `deeds.jsonl` (§1.3) | 세계가 어떻게 됐나 |
| `reflex.jsonl` | **코드가 한 일.** 이것이 없으면 저작 에이전트가 리플렉스의 행동을 모델의 행동으로 읽는다 — §9 가 증류에 대해 한 것과 같은 논거 |

**어느 하루인가**는 과제가 정한다. 압축 과제(§6 (a))는 **가장 최근의 성공한 하루**를 받는다
— 배울 것은 정형 블록이고, 실패한 하루의 블록은 정형이 아니다. 수리 과제(§6 (b))는 **그
실패가 일어난 하루**를 받는다.

**저널과 lessons 는 안 준다.** 그것은 모델이 자기에게 쓴 문장이고, 저작 에이전트가 그것을
읽으면 §12 R1 이 말하는 "모델이 자기 절차를 쓰고 그 절차가 코드가 되는" 경로가 **한 홉으로**
완성된다. 저작 에이전트가 보는 것은 **일어난 일**이지 모델의 해석이 아니다.

### 3.3 반복 수리 — Voyager 의 iterative prompting

Voyager(2305.16291)의 결과는 PLAN §2 가 인용한 그대로다: 스킬 라이브러리를 빼면 정체하고,
**자기검증을 빼면 −73%** 다. 자기검증의 실체는 "쓰고, 돌리고, 실패 메시지를 다시 넣어
고치는 루프"이고, 우리 판은 이렇다.

```
attempt(task, day_evidence):
    for i in 1..MAX_ITER:                       # MAX_ITER = 4
        source = author(prompt)                  # SDK 세션이 파일을 쓴다
        c = check(source)                        # §2.3 AST
        if not c.ok:      prompt += c.sentence   ; continue
        u = unit(source, task)                   # §4.1 MockBody
        if not u.ok:      prompt += u.report     ; continue
        return Candidate(source, u)
    return Failed(reason=마지막 실패, iterations=i)
```

**되먹임에 들어가는 것은 우리가 만든 문장이 아니라 하네스의 출력 그대로다.** AST 거부 문장,
`pytest` 의 실패 출력(≤ 4 KB), MockBody 단위 검증의 관측 델타. PLAN §3.1-10 의 "절차를
열거하지 말고 목표와 제약을 말한다"이고, DEPS 의 "실패 설명이 최대 이득"(PLAN §3.4)이다.

**`MAX_ITER = 4` 의 근거.** Voyager 의 보고된 반복 수는 대부분 3 이하이고, 우리의 상한은
비용에서도 나온다: 시도 하나가 `max_budget_usd = 2.00` 이고, 반복 4회면 한 과제가 최대 $2,
과제 6개면 **$12** — 라이브 하루 4일치(§0.2 의 $2.9/일 기준)보다 싸다.

### 3.4 언제 포기하나

| 조건 | 결과 |
|---|---|
| `MAX_ITER` 소진 | `Failed`. 과제는 커리큘럼에 `failed` 로 남고 **같은 날 다시 시도하지 않는다** |
| 같은 과제가 **3일 연속** `Failed` | `retired`. 커리큘럼이 다시 안 뽑는다. 그리고 **RUNS.md 에 적는다** — 못 만든 스킬 목록이 이 프로젝트가 배운 것의 절반이다 |
| `max_budget_usd` 초과 | `Failed(budget)`. 반복 카운트와 무관 |
| AST 거부가 **연속 3회 같은 규칙**에 걸림 | `Failed(dsl)` — 그리고 이것은 **모델 실패가 아니라 DSL 의 발견**이다. §12 R11, 그리고 RUNS.md 에 그 규칙 이름을 적는다. anima2 의 §8.3 이 표를 못 고친 것과 달리, DSL 은 **다음 Phase 에서** 고칠 수 있다 — 벤치마크 도중에는 안 고친다 |

---

## 4. 3단 검증

세 단계는 **점점 비싸지고 점점 현실적**이다. 각 단계는 **앞 단계를 통과한 것만** 본다.

| 단 | 어디서 | 무엇이 판정하나 | 비용 |
|---|---|---|---|
| 1. 단위 | `MockBody`/`CombatMockBody` | 과제의 성공 조건 술어 | ~0 |
| 2. 라이브 게이트 | 샤드, 스테이징된 주머니, **짧게** | 같은 술어 + 살아 있음 | ~$0.3/스킬 |
| 3. fitness 커널 | 라이브 게이트의 궤적 | 에이전트가 못 건드리는 점수 | 0 (계산) |

### 4.1 1단 — MockBody 단위

과제는 **실행 가능한 성공 조건**을 갖는다. 형식은 §7.4 의 `escaped()` 와 같은 자리, 같은
이유다(PHASE2-IMPL §11 계약 3: "`escaped()` 의 시그니처는 E 가 소유한다: `(rows, snaps) ->
bool`, 모델 텍스트 금지").

```python
# anima_agent/skills/tasks.py
@dataclass(frozen=True)
class Task:
    name: str
    one_line: str                                   # 저작 프롬프트에 그대로 들어간다
    world: Callable[[], Any]                        # CombatMockBody 를 만든다
    args: dict                                      # 스킬을 부를 인자
    succeeded: Callable[[list[dict], list[Any]], bool]   # (skill_steps rows, snapshots)
    max_ticks: int
```

**세 판정, `Verdict3` 와 같은 어휘**(`scenarios/probe.py:123`):

- `passed` — 술어 참 **and** 프리미티브 ≥ 1
- `failed` — 술어 거짓
- `stalled` — 프리미티브 0회. **합격에 안 센다.** B5 의 C11 이 잡은 그 구멍이고, 스킬은
  더 쉽게 그 구멍에 빠진다(빈 `for` 하나면 된다)

**같은 월드를 세 번 돌린다** — mock 이므로 공짜이고, `CombatMockBody` 의 전투는 결정적이지
않다(`_creatures_act`). 3/3 이 아니면 통과가 아니다.

### 4.2 2단 — 라이브 게이트 (anima2 `live_*` 형식)

anima2 의 게이트가 무엇인지부터 정확히 적는다. `../anima2/anima2/live_fitness_gate.py:1-42`
는 이렇게 시작한다:

> the non-vacuous proof that `foundry/fitness.py` is independent of self-report … Both run
> a **fixed, equal window** (`--ticks`, default 300; no early stop). Then three rankings are
> printed, with the raw `[Get` readbacks as evidence … Post-run, a **fresh** `GmControl`
> connection (never the one used during the run) re-reads both subjects' final
> `Skills.Mining.Base`/`TotalGold`/`Hits`.

**형식의 다섯 요소**를 그대로 가져온다: (1) 고정·동일 윈도우, 조기 종료 없음 (2) 사전에
적힌 기대 (3) 원시 `[Get` 읽기가 증거 (4) 실행에 쓰지 않은 **새 연결**로 사후 재확인
(5) `print_gate_verdict` 한 줄.

**우리 판** — `scripts/skill_gate.py <name>`:

```
1. stage_warrior 로 주머니를 세운다 (벤치마크 하루와 같은 스테이징, GuardedGm)
2. judge.baseline 으로 세계를 단언한다 (모델도 스킬도 돌기 전에)
3. GATE_TICKS = 300 고정. 조기 종료 없음
4. 모델을 안 부른다 — 하네스가 스킬을 직접 N회 부른다 (N 은 Task 가 정한다)
5. 같은 술어 + deaths == 0 + `Outcome.kind != body_error`
6. 사후: 새 GmControl 로 `[Get TotalGold` / `[Get Hits` / 필요하면 `[Get Skills.*`
7. print_gate_verdict
```

**모델을 안 부르는 것이 요점이다.** 게이트가 묻는 것은 "스킬이 진짜 세계에서 도는가"이지
"모델이 이 스킬을 잘 쓰는가"가 아니다. 후자는 §7 의 B7 이 묻고, 그때는 이미 등록된 뒤다.

**GM 은 `GuardedGm(guard=True)`**(`staging/warrior.py:237-330`)이고, 게이트의
`gm_commands.jsonl` 은 `phase: "gate"` 다. 게이트는 **자기 실행 디렉터리**(`runs/gate-…`)를
갖고 어느 벤치마크에도 안 센다(§12 R6).

### 4.3 3단 — fitness 커널

**PLAN §3.1-8**: "평가기는 에이전트가 못 건드린다: GM `[Get`으로 읽는 fitness 커널,
held-out 재평가, 실행 전 예측 기록."

**패치 13 — `../anima2/anima2/foundry/` 를 `anima_agent/foundry/` 로 벤더링한다.**

| 파일 | 개작 |
|---|---|
| `fitness.py` | **없다.** 잠긴 가중치(`W_SKILL=1.0`, `W_WORTH=0.3`, `W_PRODUCE=0.2`, `GOLD_NORM=20.0`)를 그대로 — "facts of the ruler, not of the agent"(`fitness.py:13-16`) |
| `trajectory.py` | 신호원을 우리 `SensedSnapshot` 으로. **델타 규칙은 한 글자도 안 바꾼다**(§12 R2 가 그 이유다) |
| `eval.py` | `assert_kernel_clean`(`:115-155`)만. `kernel_path="anima_agent/foundry"` |
| `uoconst.py` | 그대로 |
| `archive.py`/`evolve.py`/`descriptor.py`/`life_eval.py` | **안 가져온다.** 진화는 Phase 5 이고, 안 쓰는 코드를 벤더링하면 `sync_anima2.py --check` 가 그것도 지켜야 한다 |

**두 겹의 불가침.**

1. **임포트 가드.** `tests/test_kernel_guard.py` 가 AST 로 확인한다: `anima_agent/skills/`,
   `anima_agent/cognition/`, `anima_agent/memory/` 아래 어느 모듈도 `anima_agent.foundry`
   를 임포트하지 않는다. anima2 `tests/test_foundry_import_guard.py` 의 우리 판
   (`../anima2/anima2/foundry/__init__.py:5-9`).
2. **git 가드.** 승격(§4.4) 직전에 `assert_kernel_clean()`. 커널 트리에 커밋 안 된 변경이
   하나라도 있으면 **채점을 거부한다.**

**커널이 계산하는 것**: 게이트 윈도우의 `TrajectorySummary` 에서 `fitness` 하나. **합격
조건은 절댓값이 아니라 비교**다 — 같은 과제에 대해 **아무것도 안 하는 대조 스킬**
(`def noop(): return {}`)의 fitness 를 같은 윈도우로 재고, **`fitness(skill) > fitness(noop)`**
여야 한다. 절댓값 문턱을 두지 않는 이유는 anima2 가 그 자리에서 데였기 때문이다:
`../anima2/anima2/foundry/trajectory.py:330-347` 은 **곡괭이가 아예 없는** 변종조차
`produce_term` 610–630 을 보였고 그것은 전부 신규 계정의 시작 골드였다.

### 4.4 승격 정책

PLAN §11 item 6: "**스킬 저작 코드의 승격 정책**: 자동 등록 vs 사람 리뷰 후(제안: **Phase 3
에선 리뷰 후**)."

**그대로 한다.** 세 단계를 다 통과한 스킬은 `anima_agent/skills/generated/<name>/` 에
**커밋되지 않은 채로** 놓이고, `scripts/skill_promote.py --list` 가 무엇이 기다리는지
보여 준다. 승격은 사람이 `--promote <name>` 을 치는 것이고, 그것이 `library.json` 에 행을
더하는 유일한 경로다.

| 단계 | 자동 | 사람 |
|---|---|---|
| 저작·수리 | ✅ | |
| 1단 단위 | ✅ | |
| 2단 라이브 게이트 | ✅ | |
| 3단 커널 | ✅ | |
| **라이브러리 등록** | | ✅ **리뷰 후** |
| 폐기 (§5.4) | ✅ (승률 규칙) | 되돌리기는 사람 |

**리뷰가 봐야 할 것을 하네스가 준비한다** — `skill_promote.py --show <name>` 이 소스,
AST 검사 요약, 세 단계의 판정, 게이트의 `[Get` 원시 읽기, 그리고 **가장 중요한 것**: 이
스킬이 부르는 프리미티브 목록과 각각의 최악 반복 횟수를 한 화면에.

**Phase 4 에서 자동으로 넘어갈 조건도 지금 적어 둔다**: 승격된 스킬 **10개 연속**이 사람의
수정 없이 통과하면, 그때 자동 등록을 실험 변경으로 등록하고 연다. 지금 적는 이유는, 나중에
"귀찮으니 자동으로 하자"가 결정이 아니라 관찰이 되게 하기 위해서다.

---

## 5. 라이브러리

### 5.1 저장 형식

```
anima_agent/skills/generated/<name>/
  skill.py          # DSL 소스. 함수 하나
  skill.md          # 문서. 프론트매터 + 한 문단
  task.json         # 만들어진 이유 — Task 의 직렬화
  gate.json         # 세 단계의 판정, 게이트의 [Get 읽기, 커널 점수
library.json        # 인덱스. 등록된 것만
```

`skill.md` 의 프론트매터는 uowiki 규약(`../uowiki/CLAUDE.md:28-50`)과 lessons(§1.3)의 것을
합친 것이다 — **저자가 파일에 박혀 있어야 한다**, anima2 감사 항목 8 이 가르친 그대로:

```markdown
---
name: gear_up
version: 1
author: model | human
model: claude-opus-5
session: 4f2a…
authored_from: warrior_day-20260827-023724
task: compress-equip-block
primitives: [equip]
calls_max: 12
ticks_max: 40
gate: runs/gate-gear_up-20260828-101500
fitness: {skill: 3.41, noop: 0.02}
promoted: 2026-08-28
retired: null
---
Put on everything in the pack that can be worn and is not already worn. Returns the
serials it put on. Does nothing if the pack has nothing wearable.
```

**`skill.md` 본문이 도구 설명이 된다.** 사본이 없다 — 등록기가 이 파일에서 읽어
`ToolSpec.description` 을 만든다. PHASE2-IMPL §1.4 의 도구 설명들이 "무엇을 하는가"만 말하고
"언제 쓰라"를 안 말하는 규율을 여기서도 지킨다(§12 R1).

### 5.2 검색 — 임베딩이 아니라 같은 인덱스

PLAN §3.1-5 와 §4 는 "코드+문서+**임베딩** 검색"이라 적었다. **키워드 인덱스를 쓴다**
(`anima_agent/kb/_textindex.py`), 그리고 그 이유는 PHASE2-IMPL §4.3 이 uowiki MCP 를 안 붙인
이유와 같은 모양이다.

1. **임베딩 모델은 새 의존이고 새 실패 지점이다.** 로컬이면 서빙 스택 하나가 더 뜨고,
   원격이면 하루 루프가 네트워크에 의존한다.
2. **인덱스가 두 종류면 스코어링이 두 곳이다.** `recall` 과 `wiki_search` 는 **같은
   `_textindex` 를 공유하고**, 그 이유를 `kb/tools.py:17-19` 가 적어 놓았다: "the scoring is
   the same `_textindex` `recall` uses, which is the point: a ranking decided in two places
   is a ranking that will disagree in one of them."
3. **규모가 그것을 요구하지 않는다.** Phase 3 이 만드는 스킬은 한 자릿수다. 12 페이지짜리
   위키 인덱스가 밀리초인 것과 같은 논거(§4.3).

**임베딩이 필요해지는 조건도 적어 둔다**: 라이브러리가 **40개**를 넘거나, 검색 히트율
(`library.jsonl` 의 `searched` 대비 `used`)이 50% 아래로 떨어지면. 그때 실험 변경으로
등록하고 연다.

### 5.3 도구로의 노출 — 상한, 그리고 왜 오늘 만든 스킬은 오늘 못 쓰나

**하루의 도구 집합은 세션이 열릴 때 고정된다.** `allowed_tools` 는 `ClaudeAgentOptions` 에
들어가고(`llm/claude_sdk.py:296-313`), `_check_init`(`:862-882`)이 **정확히 그 집합**을
초기화 메시지에서 되돌려받기를 요구한다. 그러므로:

> **오늘 등록된 스킬은 내일부터 보인다.** 이것은 우회할 제약이 아니라 PLAN §9 의 합격 조건
> 문장("**다음 날** L2가 검색·사용")이 **전송 계층에 의해 강제되는 것**이다(§13 C9).

**상한.** `SKILL_EXPOSED_MAX = 6`, `TOOL_TOTAL_MAX = 32`.

| | 값 | 근거 |
|---|---|---|
| 도구 25종의 `tools.json` | **23,253 B** (실측, `runs/warrior_day-20260827-023724/tools.json`) | 도구당 약 930 B ≈ 230 토큰 |
| 32종이면 | 약 29,800 B ≈ 7.4k 토큰 | 하루 최대 컨텍스트 121k 의 **6.1%** |
| §13.4 의 소형 모델 규칙(한 턴 ≤8 도구) | 적용 안 함 | Opus 5 는 소형 모델이 아니다. §12 R7 그대로 |

**어느 6개인가**는 **전날 밤 커리큘럼이 고른다**(§6). 고르는 규칙 셋: (1) 최근 5일 승률
상위 (2) 오늘의 시나리오와 `task.json` 의 시나리오가 같은 것 (3) 동률이면 최근에 안 불린 것.
고른 목록은 `meta.json.skills.exposed` 에 들어가고 — **그 날의 조건**이다, `meta.memory`
가 그랬던 것과 같은 자리(PHASE2-IMPL §0.2).

**`mind` 그룹 게이트는 여전히 정의만 하고 안 켠다**(`tools/v2.py:231`, §1.5). 새 그룹
`skill` 을 **정의만** 더한다. 그것을 켜는 것은 실험 변경이다.

### 5.4 폐기와 버전

**버전.** 스킬의 소스가 바뀌면 `version` 이 오르고 **디렉터리가 갈린다**(`gear_up/v2/`).
이유는 §5.1 의 `authored_from` 이다 — v1 로 돌린 하루와 v2 로 돌린 하루를 나란히 못 읽으면
`pairs.jsonl` 의 행들이 뭘 뜻하는지 모른다. 도구 이름은 안 바뀐다(모델은 `gear_up` 을
부른다). `meta.json.skills.exposed` 가 `["gear_up@2", …]` 로 버전을 적는다.

**폐기 — 승률로, 자동으로.**

```
retire_when(skill) :=
       skill.calls_total >= 12                      # 충분히 불렸다
   and skill.done_rate  <  0.5                      # 절반도 done 이 아니다
```

`done_rate` 는 `tool_calls.jsonl` 의 그 스킬 행에서 `outcome_kind == "done"` 의 비율이다.
`retire` 는 `library.json` 에 `retired: <date>` 를 적고 노출에서 뺀다 — **파일은 안 지운다**
(`.attic` 규약, §2.6 의 memory 와 같다). 되살리는 것은 사람이다.

**12 와 0.5 의 근거**: 하루에 한 스킬이 5–15회 불린다(§0.2 의 `equip` 7, `loot` 13). 12 는
"이틀"이다. 0.5 는 임의이고 임의라고 적는다 — 첫 값이고, 실제 분포를 보고 Phase 4 에서
고친다.

---

## 6. 자동 커리큘럼

**커리큘럼이 정하는 것은 스킬이지 목표가 아니다.** 하루의 목표는 시나리오의 것이고
(`Scenario.goal`, `scenarios/base.py:118-147`), 사람이 픽스처와 함께 정한다. 커리큘럼은
"어떤 스킬을 만들면 좋겠는가"만 제안한다. 이 경계가 흐려지면 커리큘럼이 벤치마크를 고르게
되고, 그러면 벤치마크가 아니다.

`scripts/curriculum.py <run_dir>...` 가 세 가지를 읽어 후보를 낸다.

| 갈래 | 무엇을 읽나 | 무엇을 제안하나 |
|---|---|---|
| **(a) 압축** | 성공한 하루들의 `tool_calls.jsonl` n-gram (n=2..6) | 빈도 상위이고 **전부 `done` 으로 끝난** 블록. §0.2 의 표가 이 알고리즘의 출력 그 자체다 — `equip×7`, `attack loot`, `pick_up drop_into` |
| **(b) 수리** | 모든 하루의 `outcome_kind ∈ BAD_OUTCOMES`(`reflect.py:97`) + `classify.py` 의 체크 발화 | 같은 실패 모양이 **≥3일**에 나타나면 후보. B5-G 의 "열린 커서"가 여기 들어간다(§0.4) |
| **(c) 미완** | `set_goal` 의 `kind`(§1.1) 중 그 날 `goal_done` 에 도달 못 한 것 | 종류별로 세고, 반복해서 못 끝내는 종류를 후보로. **R-A 없이는 이 갈래가 존재할 수 없다** |

**점수와 선택.** 후보마다 `saving = 예상 절약 턴 수`(압축은 블록 길이 − 1 × 빈도, 수리는
실패 횟수, 미완은 미완 횟수)를 계산하고, `cost = 예상 저작 비용`(고정 $2)으로 나눈다.
상위 **3개**를 하루 저녁에 시도한다. 세 개인 이유: `MAX_ITER=4` × $2 × 3 = $6/밤이고,
라이브 하루 두 날치다.

**사람이 언제 끼는가.** `curriculum.py --list` 가 제안을 보여 주고, `--reject <name>` 이
그것을 영구히 뺀다(그리고 이유를 적게 한다). 승격이 사람 리뷰인 것과 같은 자리(§4.4)이고,
같은 이유다 — **Phase 3 에서 사람은 루프 안에 있다.**

**커리큘럼이 만들지 못하는 것도 적어 둔다.** (a)는 이미 하는 것만 압축한다 — **새 경제로
가는 길은 안 만든다**. B2-solo 의 채굴·제작이 정확히 그것이고, 그래서 그 과제는 커리큘럼이
아니라 **사람이 넣는다**(§7.3). v1 이 4/21 에서 정체했을 때 셀을 연 것이 사람의 프리미티브
였던 것과 같은 모양이고(`../anima/foundry/HANDOFF.md:18-27`), 이것이 PLAN §4 의 "평가기와
프리미티브가 먼저"의 Phase 3 판이다.

---

## 7. 벤치마크

**세 개**다. B7 이 합격선이고, B8 은 PLAN §9 의 첫 절 그대로이고, B2-solo 는 시도다.

### 7.1 무엇이 안 바뀌는가

| | 값 |
|---|---|
| 픽스처 | `warrior_day`, `stage_warrior`, 1200틱, 프레이 2마리 — B1·B4·B6 과 같다 |
| 모델 | `claude-opus-5`, `effort=medium` |
| 시스템 프롬프트 | `SYSTEM_PROMPT_DAY_MIND`(`scenarios/base.py:114`) **바이트 그대로**. 스킬 때문에 문장을 더하지 않는다 |
| 도구 표면 | `--tools v2` (25종) + 노출된 스킬 |
| 기억 | `--memory <persona>` |

**시스템 프롬프트에 스킬에 대한 문장을 안 더하는 것이 결정이다.** 스킬은 도구이고, 도구는
자기 설명으로 자기를 소개한다(§5.1). "스킬을 먼저 써 봐라"라는 문장은 B7 을 지시 따르기
시험으로 바꾼다 — B6 이 "recall 을 불러라"를 등록된 수리로 인정하지 않은 것과 **같은 거절**
이다(`RUNS.md` B6 §3.1).

### 7.2 B7 — 스킬 효과 (합격선)

**세 팔.** 이것이 이 벤치마크의 설계이고, Voyager 의 절제를 우리 문제에 맞게 옮긴 것이다.

| 팔 | 무엇 | 왜 |
|---|---|---|
| `none` | 스킬 없음. Phase 2 의 표면 그대로 | **베이스라인.** 14일치 이력이 있지만 `tools_sha` 가 달라지므로 **동시에도 돌린다** |
| `hand` | `gear_up`/`hunt_one`/`bank_all` 을 **우리가** DSL 로 쓴다 | **천장.** 스킬이 도움이 되는가 |
| `authored` | 같은 세 과제를 §3 의 루프가 쓴다 | **주장.** 저작 루프가 되는가 |

**`hand` 팔이 이 벤치마크에서 가장 중요한 부분이다.** `authored` 만 `none` 과 비교하면,
개선이 나와도 그것이 **스킬 덕인지 저작 루프 덕인지** 말할 수 없다. B4 가 `resume` 대조군을
둔 것과 같은 자리, 같은 논거다(PHASE2-IMPL §3.2: "두 팔의 차이가 곧 답이다").

**합격 조건.**

1. `turns(authored) ≤ 0.66 × mean turns(none)`, **3일 중 ≥2일**.
2. 두 날 모두 `deaths == 0`, `stop == "day_over"`.
3. `banked(authored)` 가 **B1 밴드 안**(1926 ± 20% = 1541–2311) 또는 그 위.
4. `class == ["model"]`.

**±20% 밴드가 아니라 −34% 를 문턱으로 잡은 근거.** B1 5일 + B4/B6 9일 = 14일의 턴 수는
32–65, 평균 48.4다. 최소가 −34%, 최대가 +34% — **이것이 이 픽스처의 측정된 잡음이다.**
B6 이 죽은 자리가 정확히 여기이고(`RUNS.md` B6 §2: "differences within ±20% of B1's
memory-free means are **not evidence**"), 그래서 B7 의 문턱은 잡음 **밖**에 놓는다:
−34% 는 잡음의 가장자리이고, 우리가 요구하는 것은 그보다 안쪽이 아니라 그 이상이다
(`≤ 0.66 ×` = −34%).

**등록된 예측 — 산술로.** §0.2 의 표에서:

| 스킬 | 흡수하는 호출 | 하루 평균 | 절약되는 **턴** |
|---|---|---|---|
| `gear_up` | `equip` × 7 → 1 | 7 | **−6** |
| `bank_all` | `pick_up`+`drop_into` × 4.6쌍 → 1 | 9.2 | **−8** |
| `hunt_one` | `attack`+`loot` → 1 (킬당) | 16.8+13.4 | **−13** |
| 합 | | | **−27** |

턴/툴콜 = 1.12 이므로 −27 툴콜 ≈ **−24 턴**, 평균 48.4턴 대비 **−50%**. 예측:
**`turns(authored)` 는 24–32 사이**이고 문턱 32.0(= 0.66 × 48.4)을 근소하게 통과한다.
**근소하다는 것을 지금 적어 둔다** — `hunt_one` 이 절약하는 13턴이 예측의 절반이고, 그것이
가장 불확실한 항목이다(아래).

**반증, 셋으로 나눠서.**

| 결과 | 읽는 법 |
|---|---|
| `authored ≈ hand ≈ none` | **저작 루프가 아니라 스킬이 안 되는 것이다.** PLAN §9 의 반증대로 저작 루프를 보류하고 고정 도구 확장으로 회귀한다 |
| `hand < none` (개선) 이고 `authored ≈ none` | **스킬은 되고 저작 루프가 안 된다.** §3 을 다시 본다. 이것이 §3.4 의 `retired` 목록이 답할 자리 |
| `authored ≈ hand < none` | **합격.** 그리고 두 팔이 같다는 것이 "모델이 쓴 코드가 우리가 쓴 코드만큼 좋다"는 뜻이다 |
| 차이가 ±34% 안 | **B6 과 같은 문장**: `underpowered — 세 날이 분산과 구별하지 못하는 일관된 방향`. 새 문장을 만들지 않는다 |

**`hunt_one` 이 가장 불확실한 이유, 그리고 그것이 B7 을 어떻게 바꾸나.** `attack` 하나가
평균 16.8초를 쓴다(`meta.per_tool`: 286,129 ms / 17회). `hunt_one` = attack + loot 는 캡
150틱(60초) 안에 들지만 **여유가 크지 않고**, 무엇보다 **어느 대상을 칠지는 결정**이다.
그래서 `hunt_one(serial)` 은 대상을 **인자로 받는다** — 스킬이 고르면 그것은 `decide_mode`
이고, PLAN §1 이 진단한 구조가 확장자만 바꿔 돌아온 것이다(§12 R1).

**그리고 이 벤치마크에는 함정이 하나 있다 — 미리 등록한다**(§13 C16). 턴이 48에서 24로
줄어도 **하루는 여전히 1200틱**이다. 남는 시간에 캐릭터는 더 사냥할 수도 있고 놀 수도 있다.
`banked` 는 그래서 **오를 수도 내릴 수도** 있고, PHASE2-IMPL §8.5 가 예측한 대로 천장은
프레이 리스폰 속도다. 그러므로:

- **합격은 턴에 대해서만** 판정한다. `banked` 는 밴드 안에 있기만 하면 된다(조건 3).
- `prey_spawned` / `prey_skipped_not_ready` / `prey_cycles` 를 읽어 **"죽일 게 없어서 논
  것"과 "그만둬서 논 것"을 가른다.** 전자면 `banked` 의 천장이 확인된 것이고 그것도 결과다.

### 7.3 B8 — 저작 루프 (PLAN §9 첫 절, 그대로)

**정의**: LLM 이 작성한 스킬이 §4 의 세 단계를 통과해 등록되고, **다음 날** L2 가 그것을
검색하거나 부른다.

**합격**: 저작된 스킬 **≥1개**가 승격되고, 다음 하루의 `tool_calls.jsonl` 에 그 이름의
행이 **≥1개** 있다.

**측정 항목**: 시도 수 · `MAX_ITER` 소진 수 · AST 거부 수와 규칙 이름 · 1/2/3단 각각의
통과율 · 승격까지의 벽시계와 비용 · 다음 날 그 스킬의 호출 수와 `done_rate`.

**등록된 예측**: **`gear_up` 은 통과하고 `hunt_one` 은 첫 시도에 실패한다.** 근거는 §0.2 —
`gear_up` 은 14일 전부 동일한 7단계이고 결정이 0이다. `hunt_one` 은 `attack` 의 결과가
`killed`/`blocked`/`interrupted` 로 갈리고, 각각에 대해 `loot` 을 부를지가 다르다. 세
스킬 중 **2개가 승격되면** B8 은 통과한다.

**반증**: 세 시도가 전부 1단(단위)에서 죽으면 **DSL 이 표현력을 못 준 것**이고, 그것은
모델 결과가 아니다(§3.4 의 `Failed(dsl)`). 그때 RUNS.md 에 적는 것은 어느 규칙에 걸렸는가다.

### 7.4 B2-solo — 시도, 게이트 아님

**정의**: 한 캐릭터가 Minoc 능선에서 캐고(`GmControl.setup_miner`,
`anima_agent/anima2/control.py:366-369` — `Mining 35`, 곡괭이 2개, `(2567, 493)` 이 이미
배선돼 있다), 제련하고, 대장간 검프로 만들고, 판다. 1800틱.

**필요한 것 셋** (§0.3): `gump_reply`(P3-B), `MockBody` 의 채광·제련·제작(P3-B), Minoc
스테이징(`stage_miner`, `setup_miner` 위에).

**경제**: anima2 가 측정한 것 그대로 — 잉곳 4g, tongs 7g, "every delivered ingot is worth
1.75x its raw value"(`../anima2/anima2/village.py:2550-2553`). 두 캐릭터가 아니라 하나이므로
배달 구간이 없고, 그래서 **anima2 의 1138/1448/1553 과 직접 비교하지 않는다.**

**기록만 한다**: 도달했는가(캔 광석 > 0, 만든 아이템 > 0, 판 골드 > 0), 각 단계에서 무엇이
막았는가. **합격 조건이 없다.** 이것이 §0.3 의 결정이고, 여기 다시 적는 이유는 결과를 본
뒤에 이 문단이 조용히 바뀌지 않게 하기 위해서다.

### 7.5 실행 계획과 상한

| | 실행 | 비용 | 합격 |
|---|---|---|---|
| **게이트 3종**(§8.1) | 라이브 3회, 각 300틱 | ≈ $3 | 각각 술어 하나 |
| **컴팩션 게이트**(§8.2) | 라이브 1일 | ≈ $3 | 컴팩션 ≥1회 |
| **R-B 쌍**(§1.2) | 라이브 4일 (2쌍) | ≈ $12 | §1.2 의 (1)(2) |
| **스킬 라이브 게이트**(§4.2) | 스킬당 300틱 × ~6 | ≈ $2 | 3/3 |
| **B7** | 3팔 × 3일 = **라이브 9일** | ≈ $27 | §7.2 |
| **B8** | B7 의 `authored` 팔에 포함 | — | §7.3 |
| **B2-solo** | 라이브 1일 (1800틱) | ≈ $5 | 없음 |
| **저작 비용** | 밤 3회 × 3과제 × ≤$2 | ≤ $18 | — |
| | **라이브 18일 상당** | **≈ $70** | |

**상한: 라이브 22일.** 그 이상은 멈추고 묻는다. B1 의 "최대 6일"(`RUNS.md:933-938`)과
Phase 2 의 "최대 10일"(`RUNS.md`, B4·B5·B6 사전 등록 §1)의 Phase 3 판이다.

**R-B 와 B7 을 같은 날에 섞지 않는다.** R-B 는 기억이 어디에 실리는가를 바꾸고 B7 은 도구
집합을 바꾼다. 한 날에 둘 다 바꾸면 차이의 원인이 둘이 되고, 그것이 PHASE2-IMPL §13 C13 이
스위치를 둘로 쪼갠 이유다. **순서: R-B 쌍 → (결과와 무관하게) B7.** B7 의 세 팔은 R-B 의
결정 이후 상태를 공유한다.

---

## 8. 남은 빚

### 8.1 리플렉스 3종 — 강제 상태 게이트

**측정된 사실.** 이 레포의 **모든 실행 96개**의 `meta.day.reflex_fired` 를 합치면:

```
{"stuck": 54, "survive": 16}
```

`recover_death`, `cure`, `reconnect` 는 **mock 을 포함해 한 번도 안 불렸다.** PHASE2-IMPL
§0.1 은 "라이브 0회"라고 적었는데, 실제로는 **어디서도 0회**다.

**해법의 형식은 anima2 가 이미 갖고 있다.** `live_frame_overdue_gate.py` 같은 게이트는
**상태를 강제해 놓고 한 코드 경로가 도는지 본다** — 벤치마크가 아니라 증명이다. 세 개를
만든다.

| 게이트 | 어떻게 강제하나 | 술어 |
|---|---|---|
| `scripts/gate_death.py` | 스테이징 후 GM `[Kill` 로 캐릭터를 죽인다 | `recover_death` 가 발화하고, 부활 검프에 답하고, `player.dead` 가 내려가고, 하루가 계속된다. `restart_check` 형식의 행 6개 |
| `scripts/gate_cure.py` | GM 이 독을 쓰는 생물을 스폰(`[Add GiantSpider`)하거나 `[Set Poison` | `cure` 가 발화하고 `poisoned` 가 내려간다 |
| `scripts/gate_reconnect.py` | **브릿지 프로세스만** `SIGKILL` (프로세스는 살려 둔다) | `ResilientIpcBody` 가 재접속하고 `reconnect` 가 발화하고 감각 상태가 무효화된다. **B4 가 못 한 것이 정확히 이것이다** — B4 는 우리 프로세스를 죽였고 그러면 리플렉스가 돌 프로세스가 없다 |

**이것들은 벤치마크가 아니다.** 자기 실행 디렉터리(`runs/gate-…`), `gm_commands.jsonl` 에
`phase: "gate"`, 어느 합격선에도 안 센다. **GM 이 하루 도중에 캐릭터를 만지는 것을 §3.5 의
신뢰 경계가 금지하기 때문**이고, 게이트를 벤치마크 날에 섞으면 그 경계가 무너진다(§12 R6).

**얻는 것과 못 얻는 것을 정확히 적는다.** 얻는 것: **세 경로가 실제로 돈다**는 최초의
증거와, 각각의 벽시계. 못 얻는 것: **자연 발생 근거**. 5일 동안 아무도 안 죽었고 아무것도
독을 안 썼다는 사실은 게이트가 바꾸지 못하고, 그것은 픽스처의 문제이며 픽스처를 바꾸는 것은
B1 을 다시 정의하는 일이다(PHASE2-IMPL §0 이 같은 이유로 거절했다). **빚의 절반만 갚는다.**

### 8.2 컴팩션 — 레버는 이미 배선돼 있다

PHASE2-IMPL §12 R5 는 "`extra_args` 로 CLI 플래그를 넘길 수 있는지는 **P2-C 의 조사 항목**"
이라고 남겼다. **답은 예이고 이미 구현돼 있다**: `llm/claude_sdk.py:312-313` 이
`extra_args={"autocompact": str(self.autocompact)}` 를 넘기고, `scripts/run_day.py:520` 에
`--autocompact auto|TOKENS` 가 있다.

**게이트 하루 하나**: `--autocompact 60000`. B1 의 최대치 148,591 의 40% 이므로 하루 중반에
반드시 걸린다. 확인하는 것 넷:

1. `PreCompact` 훅이 발화하고 `meta.day.compactions_hook ≥ 1`.
2. 휴리스틱(`_settle_compaction`)과 훅이 **일치**한다 (`compaction_disagreement == 0`).
3. 재주입이 돈다 — `day.jsonl` 에 `reinjected: ["goal","identity","lessons:3"]`.
4. `COMPACT_KEEP`(`claude_sdk.py:93-100`)의 `customInstructions` 가 **먹었는지**. 이것이
   미측정으로 남아 있던 것이다 — SDK 에 `HookSpecificOutput` 의 `PreCompact` 멤버가 없어서
   "forwarded verbatim, and not depended on" 이라고 적혀 있다. 압축 뒤 첫 리포트에 은행
   상자 시리얼과 목표가 살아 있으면 먹은 것이고, 없으면 안 먹은 것이다. **둘 중 무엇이든
   적는다.**

**벤치마크 날의 임계는 안 바꾼다.** 그것은 실험 변경이고, B7 의 세 팔은 전부 CLI 기본값으로
돈다.

---

## 9. 증류 데이터 — 저작 루프가 남기는 것

PHASE2-IMPL §9 가 `pairs.jsonl` 의 스키마(`"schema": "pairs/1"`)를 확정했고, §9.3 이
셀렉터 규칙 넷을 확정했고, Phase 2 는 1,200–1,800 쌍을 남겼다. **Phase 3 은 그 스키마를
깨지 않으면서 스킬을 담아야 하고, 그것이 이 절의 전부다.**

### 9.1 스킬은 `pairs.jsonl` 을 파괴한다 — 그리고 그것을 막는 법

**(c) 시뮬레이션이 잡은 것**(§13 C11). `pairs.jsonl` 은 `tool_calls.jsonl` 의 행에서 만들어
지고(`scripts/distill.py:229`), 스킬 호출은 **한 행**이다. `gear_up` + `bank_all` +
`hunt_one` 이 도는 하루는 48개의 (관측→툴콜) 쌍 중 **약 24개를 잃는다** — 그리고 §9 의 전체
목적이 그 쌍을 모으는 것이다. 즉 **성공한 스킬 라이브러리는 자기 증류 데이터를 지운다.**

**해법 — 새 파일 하나와 새 컬럼 둘.**

| | 무엇 |
|---|---|
| **`skill_steps.jsonl`** (새 파일) | 스킬 안의 프리미티브 하나가 한 행. **`tool_calls.jsonl` 과 같은 컬럼**을 갖고(`obs_before`/`report_before`/`tool_name`/`tool_input`/`result_text`/`outcome_kind`/`judge_value_after`/`duration_ms`), 여기에 `{skill, skill_version, skill_call_idx, step_idx}` 를 더한다 |
| `pairs.jsonl` 의 **`by`** | `"model"` 또는 `"skill:<name>@<v>"`. §9 의 넷째 항목("코드가 한 일과 모델이 한 일의 구분")의 확장이고, `reflex.jsonl` 이 존재하는 이유와 **같은 이유** |
| `pairs.jsonl` 의 **`skill_call_idx`** | 그 프리미티브가 어느 스킬 호출 안에 있었나. `null` 이면 모델이 직접 불렀다 |

`scripts/distill.py` 는 두 파일을 `tick` 과 `ts` 로 인터리브해 **하나의 시간순 행 목록**을
만든다. 스키마는 `pairs/2` 가 되고, `pairs/1` 행은 `by: "model"`, `skill_call_idx: null` 로
**읽을 수 있다** — Phase 2 의 1,200–1,800 쌍이 안 죽는다는 것이 이 결정의 값이다.

**셀렉터에 규칙 하나를 더한다**(§9.3 의 다섯 번째): **`by` 가 `skill:*` 인 행은 L2 학습
셋에 안 넣는다.** 학습 대상은 "관측을 보고 어느 도구를 부를까"를 정하는 L2 이고, 스킬 안의
프리미티브는 그 결정이 아니다. **대신 `by: "skill:*"` 인 행의 스킬 호출 자체**(부모 행)는
넣는다 — 그것이 모델의 결정이다.

### 9.2 저작 루프 자신이 남기는 것

| 파일 | 한 행 |
|---|---|
| `runs/authoring/<task>-<ts>/authoring.jsonl` | `{ts, task, iteration, model, session_id, effort, source_sha, check: {ok, rule, sentence}, unit: {passed, failed, stalled}, wall_s, cost_usd, error}` |
| 같은 디렉터리 | `attempt-<i>.py` (매 반복의 소스, 전부), `prompt-<i>.txt`, `report.json`(`output_format` 의 구조화 반환) |
| `runs/gate-<skill>-<ts>/` | 2단 게이트의 실행 디렉터리 — 벤치마크 하루와 같은 파일 구성 |

**저작 트랜스크립트는 L2 증류에 안 섞는다.** 그것은 코드 작성 궤적이고, PLAN §13.6 의 목표
모델은 **L2 결정자**(Qwen3.5-9B)다. 섞으면 학습 셋이 두 과제를 갖게 되고, IOA 증류가 보인
이득(τ-bench 44.8→59.0)은 한 과제에 대한 것이다. **코드 저작용 증류는 Phase 5 의 질문**이고
그때 쓸 수 있게 파일만 남긴다.

---

## 10. 테스트 계획

PoC 는 "모델이 한 번도 돌기 전에 하네스가 M 을 통과한다", Phase 1 은 "캔드 하루", Phase 2 는
"캔드 재시작과 캔드 탈출 12종"이었다. **Phase 3 은 "모델이 한 번도 돌기 전에 하네스가 캔드
스킬 하루를 통과하고, 금지된 코드 서른 가지를 전부 거부한다"** 이다.

| 테스트 | 내용 | 의존 |
|---|---|---|
| `test_skill_check.py` | **금지 노드·이름 각각 한 케이스** — `import`, `from x import`, `class`, `lambda`, `with`, `try`, `raise`, `assert`, `del`, `global`, `yield`, `await`, `walrus`, `Starred`, 그리고 `eval`/`exec`/`compile`/`__import__`/`open`/`getattr`/`setattr`/`globals`/`locals`/`vars`/`dir`/`type`/`super`/`__class__`/`__globals__`/`_.__dict__`. 각각 **거부 문장이 규칙 이름을 담는다** ; 허용 프로그램 다섯 개가 통과 ; 크기·문장수·깊이·정적 호출수 캡 각각 하나 ; `while` 조건 검사 | §2.3 |
| `test_skill_runtime.py` | 네 캡 각각이 `timeout` 으로 끝난다 ; `interrupted` 가 즉시 전파되고 **삼켜지지 않는다** ; `ToolRunner.close()` 뒤의 프리미티브가 안 나간다 ; `LoopDead` ; 반환 딕셔너리가 2 KB 를 넘으면 잘리고 그 사실이 `data` 에 적힌다 ; **`dispatch` 재진입이 없다**(D-1 회귀: 스킬이 `dispatch` 를 부르면 검사기가 잡는다) ; `kind` 규칙 넷 각각 | §2.4, §2.6 |
| `test_skill_namespace.py` | 네임스페이스에 정확히 19+11+18 개가 있다 ; `say`/`remember`/`recall`/`set_goal`/`goal_done`/`wiki_*` 가 **없다** ; `__builtins__` 가 비어 있다 ; 읽기 함수가 전부 딕셔너리/스칼라만 돌려준다(관측 객체 누출 없음) | §2.2 |
| **`test_canned_skill_day.py`** | **LLM 없이**: `gear_up` 을 등록하고 캔드 하루를 몰아 — 7개의 `equip` 이 `tool_calls.jsonl` 의 **한 행**이 되고, `skill_steps.jsonl` 에 **일곱 행**이 있고, `pairs.jsonl` 이 여덟 행(부모 1 + 자식 7)을 내고 `by` 가 맞다. **이것이 §9.1 의 배관 전체를 모델 없이 통과시키는 하나의 테스트** | §2, §9.1 |
| `test_gump_reply.py` | 열린 검프가 없으면 거절 ; mock 제작 검프에 버튼을 눌러 아이템이 생긴다 ; `no_change` (검프가 안 닫힘) ; `switches` 스키마 | §0.3 |
| `test_skill_gate.py` | 3단 사다리 — 각 단에서 죽는 캔드 스킬 하나씩 ; 1단의 `stalled` 가 합격 아님 ; 3단이 `noop` 대조와 비교한다 ; **커널이 더러우면 채점을 거부한다**(`assert_kernel_clean`) | §4 |
| `test_kernel_guard.py` | AST 임포트 가드 — `skills/`·`cognition/`·`memory/` 어디서도 `anima_agent.foundry` 를 임포트 안 한다 ; 일부러 임포트를 심으면 **실패한다** | §4.3 |
| `test_library.py` | 등록·검색·버전·폐기 ; `TOOL_TOTAL_MAX = 32` 초과가 **거절 문장** ; `SKILL_EXPOSED_MAX = 6` ; 폐기된 스킬이 노출에 안 들어가고 파일은 남는다 ; `skill.md` 본문이 `ToolSpec.description` 이 된다(사본 없음) | §5 |
| `test_curriculum.py` | 픽스처 `tool_calls.jsonl` 세 개에서 n-gram 이 **`equip×7` 을 1위로** 뽑는다 ; 수리 갈래가 3일 이상 반복된 실패만 뽑는다 ; 미완 갈래가 `kind` 를 읽는다 ; `--reject` 가 영구적이다 | §6 |
| `test_goal_kind.py` | §1.1 — 일곱 종류 왕복 ; 두 신호 기록과 `goal_kind_disagreement` ; b4-live-1..4 의 목표 텍스트 네 개 픽스처 ; 옛 `goals.md` 폴백 | §1.1 |
| `test_memory_in_report.py` | §1.2 — 조건 셋 각각 ; 같은 집합이 두 번 안 실린다 ; 하루 8회 상한 ; **`test_report_v2.py` 의 "리포트에 `[you wrote]` 없음" 스냅샷이 여전히 통과한다** | §1.2 |
| `test_deeds.py` | §1.3 — 다섯 `kind` ; 모델이 못 쓴다 ; 보존 규칙 ; `[restart]` 12개 절단 ; **b4-live-2 재현이 `redo_calls == 0`** | §1.3 |
| `test_authoring.py` | 저작 루프의 상태 기계를 **가짜 producer** 로 — `MAX_ITER` 소진, AST 3연속 같은 규칙이면 `Failed(dsl)`, 예산 초과, 3일 연속이면 `retired` ; 워크트리가 시도 뒤에 지워진다 ; `PreToolUse` 게이트가 경로 밖 쓰기를 거부한다(훅 함수의 단위 테스트) | §3 |
| `test_distill.py` (확장) | `pairs/2` ; `by`/`skill_call_idx` ; **`pairs/1` 행을 여전히 읽는다** ; 셀렉터 규칙 5 | §9.1 |
| `test_classify.py` (확장) | 새 체크 **(o)** — `meta.memory.reached_messages < 3` | §1.2 |
| `test_replay_phase3.py` | `tool_calls.jsonl` + `skill_steps.jsonl` + `reflex.jsonl` 을 mock 에 재적용해 같은 판정 | §9.1 |
| `test_skill_gate_live.py` (`-m live`) | 게이트 하나가 샤드에서 돈다 ; 새 `GmControl` 재확인 | §4.2 |
| `test_reflex_gates.py` (`-m live`) | §8.1 의 세 게이트 각각 | §8.1 |

**캔드 시퀀스가 하나인 이유**(`test_canned_skill_day.py`): Phase 3 의 벤치마크 셋 중 하나
(B7)만이 캔드로 배관을 통째로 지날 수 있다. B8 은 정의상 모델이 필요하고, B2-solo 는 샤드가
필요하다. **그러므로 캔드 하루가 지켜야 하는 것은 §9.1 의 배관**이고, 그것이 이 Phase 에서
조용히 깨질 수 있는 유일한 것이다.

---

## 11. 빌드 순서 — 6개 워커 태스크

```
P3-A 등록된 수리 3건 ──────┐
                            ├── P3-E 라이브러리 + 커리큘럼 ──┐
P3-B DSL + gump_reply ──┬───┤                                 ├── P3-F 사전 등록 + 실행
                        │   │                                 │
                        ├── P3-C 저작 에이전트 ───────────────┤
                        │                                     │
                        └── P3-D 3단 검증 + 커널(패치 13) ────┘
```

| # | 태스크 | 의존 | 산출물 | **완료 기준** |
|---|---|---|---|---|
| **P3-A** | §1 의 셋: `set_goal(kind)` + `Goal.kind`/`kinds_derived`(`memory/store.py`), `[you wrote]` 의 리포트 뒤 조건부 적재(`tools/v0.py::make_report_fn`), `deeds.jsonl`(`memory/deeds.py` + 다섯 도구의 훅 + `[restart]` 줄), `classify.py` 체크 (o) | — | 위 | `pytest tests/test_goal_kind.py tests/test_memory_in_report.py tests/test_deeds.py tests/test_classify.py` 통과 ; **`test_report_v2.py` 의 기존 스냅샷이 안 깨진다** ; b4-live-2 재현이 `redo_calls == 0` |
| **P3-B** | §2 전부: `skills/check.py`(AST), `skills/runtime.py`(네임스페이스·캡·반환), `skills/spec.py`(소스 → `ToolSpec`), `gump_reply`(`tools/v3.py`), `mock_ext` 의 제작 검프 + 채광/제련 최소 | — (A 와 병렬) | 위 | `pytest tests/test_skill_check.py tests/test_skill_runtime.py tests/test_skill_namespace.py tests/test_gump_reply.py tests/test_canned_skill_day.py` 통과 ; **금지 서른 가지가 전부 규칙 이름을 담은 문장으로 거부** ; **캔드 하루가 7 equip → 1 툴콜 + 7 skill_steps + 8 pairs 를 낸다** |
| **P3-C** | §3: `skills/author.py`(SDK 세션·워크트리·`PreToolUse` 경로 게이트·`output_format`), 반복 루프, `authoring.jsonl`, `scripts/author_skill.py` | B | 위 | `pytest tests/test_authoring.py` 통과(가짜 producer) ; `ANIMA_SMOKE=1` 로 **실제 SDK 세션 한 번**이 워크트리 안에만 쓰고 `authoring_finding.json` 을 남긴다 — `test_sdk_resume.py` 가 `resume_finding.json` 을 남긴 것과 같은 형식 |
| **P3-D** | §4: `skills/tasks.py`(`Task` + 세 손코드 과제의 술어), `skills/verify.py`(1단), `scripts/skill_gate.py`(2단), **패치 13** `anima_agent/foundry/`(3단), `scripts/skill_promote.py` | B | 위, `sync_anima2.py` 패치 13 | `pytest tests/test_skill_gate.py tests/test_kernel_guard.py` 통과 ; `sync_anima2.py --check` 초록 ; **`hand` 팔의 세 스킬(`gear_up`/`hunt_one`/`bank_all`)이 1단 3/3** |
| **P3-E** | §5·§6: `library.json` + `skills/library.py`(등록·검색·노출·버전·폐기), `scripts/curriculum.py`, `meta.json.skills` 블록, `pairs/2`(`scripts/distill.py`), **그리고 §13 C17 의 인용 수정**(`distill.py:13`, `PHASE2-IMPL:500,1185,152,435,674`) | A(수리1), D | 위 | `pytest tests/test_library.py tests/test_curriculum.py tests/test_distill.py tests/test_replay_phase3.py` 통과 ; 커리큘럼이 실제 `runs/` 14일에서 **`equip×7` 을 1위로** 뽑는다 ; 32종 초과가 거절 문장 |
| **P3-F** | 사전 등록(**단독 커밋**: §0.3 의 합격선 교체, §1.2 의 R-B, §7 의 B7·B8·B2-solo) ; **실행**: 리플렉스 게이트 3 → 컴팩션 게이트 1 → R-B 쌍 2 → 저작 밤 ≥1 → 스킬 라이브 게이트 → B7 3팔×3일 → B2-solo 시도 | 전부 | `RUNS.md`, `runs/`, `library.json` | 사전 등록이 **첫 실행 전에 단독 커밋** ; 세 벤치마크와 네 게이트의 결과·분류가 기록 ; 합격 또는 분류된 실패 ; 라이브 22일 상한 준수 |

**병렬화.** A 와 B 는 처음부터 동시에 간다 — 공유하는 것이 없다(A 는 `memory/`·`obs/`,
B 는 `skills/`·`tools/`). C 와 D 는 B 만 기다리고 서로 독립이다. E 는 D 의 `library` 형식과
A 의 `kind` 를 기다린다. **F 만 샤드가 필요하다** — Phase 2 의 P2-F 와 같은 모양이다.

**태스크 간 계약, 미리 못박는 것 넷** (Phase 2 가 `MemoryStore` 네 메서드로 했던 것):

1. **`skills/spec.py::compile_skill(source, meta) -> ToolSpec | CheckError`** — B 가 소유.
   C 는 `check()` 만, D 는 `compile_skill()` 만, E 는 `ToolSpec` 만 쓴다.
2. **`Task`(§4.1)의 필드와 `succeeded` 시그니처** — D 가 소유. `(rows, snaps) -> bool`,
   **모델 텍스트 금지**. `escaped()` 와 같은 규율(PHASE2-IMPL §11 계약 3).
3. **`skill_steps.jsonl` 의 컬럼 집합** — B 가 소유하고 `tool_calls.jsonl` 의 상위집합이다.
   E 의 `distill.py` 가 그것에만 의존한다.
4. **`anima_agent/foundry/` 는 D 가 벤더링하고 아무도 임포트하지 않는다.** 임포트하는 것은
   `scripts/skill_gate.py` 하나이고, `test_kernel_guard.py` 가 그것을 기계로 지킨다.

A–E 는 네트워크·LLM·샤드 없이 진행된다(C 의 `ANIMA_SMOKE=1` 한 번만 예외).

---

## 12. 리스크

| # | 리스크 | 신호 | 대응 |
|---|---|---|---|
| **R1** | **저작된 스킬이 규칙이 된다.** §12 R1(Phase 2)의 확장판이고, **더 나쁜 판이다.** 교훈은 다음 날 모델이 읽고 무시할 수 있지만 **스킬은 실행된다.** B6 이 그 경로를 끝까지 측정했다: 모델이 `what="all"` 로 확인하라는 절차를 쓰고, 다음 날 읽고, 따르고, **loot 4회 더·79골드 덜·은행에 537 덜**(`RUNS.md` B6 §3.2). 스킬은 그 절차를 코드로 굳힌다 | `hand` 와 `authored` 의 `banked` 가 갈린다 ; 폐기 규칙(§5.4)이 자주 발화한다 ; 스킬이 `if hp < N` 같은 문턱을 갖는다 | **막지 않고 측정한다** — Phase 2 와 같은 결정, 같은 이유(막는 규칙이 또 하나의 규칙이다). 넷: (a) **`hand` 팔**(§7.2)이 "스킬이 도움이 된다"와 "모델의 절차가 도움이 된다"를 분리한다 (b) `skill.md` 가 사람이 읽는 한 문단이고 **승격이 사람 리뷰다**(§4.4) (c) `skill_steps.jsonl` 이 절차를 프리미티브 단위로 읽게 한다 (d) 폐기가 승률로 자동이다. **그리고 결정 인자는 스킬이 못 고른다** — `hunt_one(serial)` 이 대상을 인자로 받는 것이 이 리스크에 대한 설계상의 답이다 |
| **R2** | **보상 해킹.** v1 이 정확히 이것을 했다: `../anima/foundry/kernel/trajectory.py:472-479` — "crediting every event let a pick-up/drop loop mint produce score from one ore pile (observed: GATHERING\|0 jumped **9→106→262** the moment produce_term came alive)". anima2 도 다른 모양으로 데였다: 곡괭이 없는 변종조차 `produce_term` 610–630 을 보였고 전부 시작 골드였다(`../anima2/anima2/foundry/trajectory.py:330-347`) | `looted_gold` 나 `banked_running_max` 가 `judge2` 와 어긋난다 ; 한 스킬의 `judge_value_after` 가 톱니 모양 | 셋. (a) **판정은 관측의 은행 상자**이고(`judge.py:132-155`) 바운스는 0을 준다 — v1 이 데인 자리가 우리 판정 경로에는 없다 (b) **`judge2` 는 GM `[Get`** 이고 에이전트가 못 만진다 (c) 벤더링하는 `trajectory.py` 의 **델타 규칙을 한 글자도 안 바꾼다** — 그 주석들이 이 리스크의 문서다 |
| **R3** | **`dispatch` 재진입 데드락.** `ToolRunner._lock` 은 `threading.Lock`(`runner.py:119`)이고 `_run_locked` 전체를 감싼다 | 스킬 호출이 안 돌아온다 | §2.5 의 결정: 런타임은 `ToolSpec.run` 을 직접 부른다. `RLock` 으로 안 바꾸는 이유는 조인 규칙(`llm/claude_sdk.py:907`)이 깨지기 때문. `test_skill_runtime.py` 가 재진입 시도를 검사기 단계에서 잡는다 |
| **R4** | **스킬이 증류 데이터를 지운다** | `pairs.jsonl` 의 행 수가 하루 48에서 24로 | §9.1 — `skill_steps.jsonl` + `by` + `skill_call_idx`, `pairs/2`. 그리고 셀렉터가 자식 행을 L2 학습에서 뺀다 |
| **R5** | **저작 비용이 하루 비용과 다른 종류다.** 하루는 턴당 $0.060 이고 캐시가 지배한다. 저작 세션은 `Read`/`Write`/`Bash` 로 파일을 읽고 `pytest` 를 돌린다 — 캐시 접두사가 없고 출력이 길다 | `authoring.jsonl` 의 `cost_usd` 합 | 시도당 `max_budget_usd = 2.00`(측정으로 조정), `MAX_ITER = 4`, 밤당 3과제. **하루 예산 사다리에 안 넣는다** — `Reflector` 는 넣었지만(§12 R8) 그것은 하루 **안**에서 돌기 때문이고, 저작은 하루 **사이**에서 돈다. 넣으면 `COST_CAP_USD` 가 두 가지를 뜻하게 된다 |
| **R6** | **게이트가 벤치마크를 오염시킨다.** §8.1 의 세 게이트는 GM 으로 캐릭터를 죽이고 독을 먹인다 — §3.5 의 신뢰 경계가 하루 도중에 금지한 바로 그것 | `gm_commands.jsonl` 에 벤치마크 날의 `[Kill` | 게이트는 자기 `runs/gate-…` 를 갖고 `phase: "gate"` 를 달고 **어느 합격선에도 안 센다.** `GuardedGm` 의 금지 목록에 `[Kill`/`[Set Poison` 을 더하고, 게이트만 별도 생성자로 연다 |
| **R7** | **도구 수와 프리픽스** | `tools.json` > 30 KB | `TOOL_TOTAL_MAX = 32`(§5.3). 32종이면 7.4k 토큰 ≈ 121k 하루의 6.1%. `mind`/`skill` 그룹 게이트는 **정의만** |
| **R8** | **하루가 짧아져서 캐릭터가 논다.** 턴이 48→24 여도 하루는 1200틱이다 | `banked` 가 밴드를 벗어난다 (위든 아래든) | §7.2 — 합격은 **턴에 대해서만**, `banked` 는 밴드 안이기만 하면 된다. `prey_spawned`/`prey_skipped_not_ready` 로 "죽일 게 없어서"와 "그만둬서"를 가른다 |
| **R9** | **스킬이 실패를 삼킨다.** PLAN §1 의 실패 클래스 (c) — "가짜 성공/실패" | `outcome_kind == "done"` 인 스킬 행 뒤에 `judge_value_after` 가 안 움직인다 ; `classify.py` (a) 가 스킬 행에서 발화 | §2.6 — 스킬은 `kind` 를 못 정한다. 런타임이 프리미티브 결과에서 계산한다. 그리고 **(a) 체크가 `skill_steps.jsonl` 안에서도 돈다** |
| **R10** | **DSL 이 표현력을 못 준다.** 세 시도가 전부 AST 나 1단에서 죽는다 | `Failed(dsl)` × 3 | §3.4 — 그것은 모델 결과가 아니라 **DSL 의 발견**이고, 걸린 규칙 이름을 RUNS.md 에 적는다. **벤치마크 도중에 DSL 을 넓히지 않는다** — B4 가 §8.3 의 표를 두 번째로 개정하지 않은 것과 같은 거절(`RUNS.md`: "Amending it after each failure until the runs pass is fitting the rule to the data") |
| **R11** | **B7 의 예측이 근소하다.** 예측 −50% 대 문턱 −34%, 그리고 예측의 절반(−13턴)이 `hunt_one` 하나에 걸려 있다 | `hunt_one` 이 승격 안 되거나 `done_rate` 가 낮다 | 미리 적어 둔다(§7.2). `hunt_one` 이 빠지면 예측은 −14턴 ≈ −29% 이고 **문턱 밑이다** — 그 경우 B7 은 실패하고, 실패의 이유가 "스킬이 안 통한다"가 아니라 "가장 큰 블록을 스킬로 못 만들었다"라는 것을 `authoring.jsonl` 이 말한다 |
| **R12** | **`meta.json` 의 스킬 블록이 지워진다.** D21 이 정확히 이 모양이었다 — 하루 끝의 쓰기가 `memory` 블록을 통째로 갈아 끼웠다 | `meta.skills.exposed` 가 `null` | `RunLogger.meta` 는 최상위만 병합한다(`runlog.py:73-86`). `skills` 블록도 `memory` 와 같이 **하루 시작과 끝에서 각각 하위 키로** 쓰고, `test_phase2_day_wiring.py` 에 케이스를 하나 더한다 |

---

## 13. 자기비평 반영 기록 — 2026-08-27

초안을 세 관점으로 다시 읽었다: **(a)** 인용한 수치·API·`file:line` 을 실제 소스에서 재확인,
**(b)** 우리 코드의 실제 계약과 어긋나는 이름·가정, **(c)** 저작·검증·스킬 실행을 **호출
단위로 시뮬레이션**했을 때 정의되지 않은 상태. **17건**을 고쳤고 전부 본문에 반영했다.

PHASE1-IMPL §13 의 (b)는 "없는 코드를 있다고 가정", PHASE2-IMPL §13 의 (b)는 "이미 측정된
것을 안 읽고 인용"이었다. 이번의 (b)는 또 다르다 — **우리 코드가 그 자리에서 무엇을 보장하고
있었는지를 안 읽은 경우**가 많았고, 그중 둘(C6, C9)은 설계를 바꿨다.

| # | 관점 | 발견 | 반영 |
|---|---|---|---|
| **C1** | (a) | **PLAN §9 의 Phase 3 합격 조건이 PLAN §9 의 Phase 4 범위를 요구한다.** anima2 의 `run_forge_pair`(`../anima2/anima2/village.py:2541-2566`)는 계정 둘·브릿지 둘·캐릭터 둘이고, PLAN §9 는 다중 캐릭터를 Phase 4 에, PLAN §8 은 "샤드 동시 ~3 에이전트 → 마을 실험은 Phase 4"라고 적었다 | §0.3 이 합격 조건을 **실행 전에** 교체하고, PHASE2-IMPL §7.1 이 "12종"에 대해 한 것과 같은 절차임을 명시. B2 는 `B2-solo` 로 축소되고 게이트가 아니다 |
| **C2** | (a) | **PHASE2-IMPL §7.2 의 "우리 도구 표면에는 `chop`/`mine`/`craft` 가 없다"는 절반만 맞다.** 채굴은 `Use` + `TargetGround`(`../anima2/anima2/skills/harvest.py:15`)이고 우리에겐 `use`(`tools/v0.py:418`)와 `target(x,y)`(`tools/v1.py:258-273`)가 **둘 다 있다.** 못 하는 것은 **제작 하나**이고, 필요한 것은 `GumpResponse` 도구 하나다 — 계약에도(`anima2/contract.py:728`) 브릿지에도(`../anima-client/…/lib.rs:1072`) 이미 있다 | §0.3 이 "B2 는 불가능"이 아니라 "**프리미티브 하나 + mock 확장**"이라고 정확히 적는다. `gump_reply` 가 P3-B 의 산출물이 되고 §2.2 의 표에 스키마·문구까지 들어간다 |
| **C3** | (a) | **PLAN §3.1-5/§4 의 "임베딩"은 이 레포에 없다.** `recall` 과 `wiki_search` 는 키워드 `_textindex` 를 공유하고, 그 공유가 의도적이라는 것을 `kb/tools.py:17-19` 가 적어 놓았다 | §5.2 가 키워드 인덱스를 쓴다고 **PLAN 으로부터의 이탈로** 선언하고 이유 셋을 적는다. 그리고 **언제 임베딩으로 갈지**(라이브러리 40개 초과 또는 검색 히트율 50% 미만)를 미리 등록 |
| **C4** | (a) | 태스크 브리핑의 "1172 테스트"는 측정값이 아니다 — `pytest --collect-only -q` 는 **1176 collected + 8 deselected (1184)** | 본문은 세지 않고, 대신 §10 이 더할 테스트를 나열한다. 숫자로 말할 자리에서는 명령을 적는다 |
| **C5** | (a) | PLAN §11 item 6 을 원문 확인: "스킬 저작 코드의 승격 정책: 자동 등록 vs 사람 리뷰 후(**제안: Phase 3에선 리뷰 후**)" | §4.4 가 그대로 구현하고, **자동으로 넘어갈 조건(연속 10개)까지 지금 적는다** — 나중에 "귀찮으니"가 결정이 아니라 관찰이 되게 |
| **C6** | (b) | **`ToolRunner._lock` 은 재진입 불가다**(`runner.py:119`, `threading.Lock`) 그리고 `_run_locked` 전체를 감싼다. 초안의 스킬 런타임은 프리미티브를 `dispatch` 로 부르려 했고 — **첫 프리미티브에서 데드락한다** | §2.5 — 런타임은 `ToolSpec.run(ctx, args)` 를 직접 부르고 자기 행을 쓴다. `RLock` 은 **안 쓴다**: 그러면 스킬 안의 프리미티브가 `tool_call_idx` 를 소비하고 조인 규칙(`llm/claude_sdk.py:907`)이 깨진다. §12 R3, `test_skill_runtime.py` |
| **C7** | (b) | 초안은 R-C 를 `remember` 의 네 번째 `where` 로 만들려 했다. `KINDS`(`memory/store.py:48`)는 `remember` 스키마의 enum 을 **직접 만들고**(`tools/v2.py:113`), 넓히면 `tools_sha` 가 바뀐다. 그리고 회계를 모델이 쓰면 "안 쓴 날"과 "안 한 날"이 구별되지 않는다 | §1.3 — `deeds.jsonl` 은 **하네스 전용 다섯 번째 선반**이고 도구를 하나도 안 더한다. 256 KB 상한에 안 세고 자체 보존 규칙을 갖는다 |
| **C8** | (b) | **`controller/b4.py:29-33` 이 "텍스트 시점 분류와 판정 시점 분류는 같은 함수"라고 명시적으로 논증해 놓았다.** b4-live-4 가 그것을 반증했으므로, 등록된 수리는 "분류기를 `set_goal` 로 옮기는 것"이 **아니다** — 옮겨도 같은 답이 나온다 | §1.1 — 수리는 **`kind` 를 인자로 받는 것**이다. 그리고 자기보고 시험이 되지 않도록 진전 술어는 여전히 하네스의 것(`b4.py:256`, `walk_to` 는 거리가 줄어야 진전)이고, 선언과 유도 **두 신호를 다 적고 어긋나면 센다** — §6.3 이 컴팩션에 대해 한 것과 같은 결정 |
| **C9** | (b) | **세션의 `allowed_tools` 는 `ClaudeSDKClient` 가 열릴 때 고정되고**(`llm/claude_sdk.py:296-313`) `_check_init`(`:862-882`)이 정확히 그 집합을 요구한다. 초안은 "저작이 끝나면 그 날 안에 노출한다"를 열어 두고 있었다 | §5.3 — **오늘 등록된 스킬은 내일부터 보인다**, 그리고 그것이 PLAN §9 의 "다음 날" 절이 **전송 계층에 의해 강제되는 것**임을 적는다. 우회하지 않는다 |
| **C10** | (b) | `Reflector.cost_fn` 은 L3 를 하루 사다리에 접는다(§12 R8, `meta.day.side_cost_usd` 실측 $0.16–0.20). 초안은 저작 비용도 같은 자리에 접으려 했다 — **저작은 하루 사이에서 돈다** | §12 R5 — 저작은 자체 예산(`max_budget_usd = 2.00`/시도)을 갖고 하루 사다리에 **안 들어간다**. 넣으면 `COST_CAP_USD` 가 두 가지를 뜻한다 |
| **C11** | (c) | **성공한 스킬 라이브러리는 자기 증류 데이터를 지운다.** `pairs.jsonl` 은 `tool_calls.jsonl` 에서 만들어지고(`scripts/distill.py:229`) 스킬 호출은 한 행이다. 세 스킬이 도는 하루는 48쌍 중 약 24쌍을 잃는다 — §9 의 전체 목적이 그 쌍이다 | §9.1 — `skill_steps.jsonl`(같은 컬럼 + 넷) + `pairs/2` 의 `by`/`skill_call_idx` + 셀렉터 규칙 5. **`pairs/1` 행은 계속 읽힌다** — Phase 2 의 1,200–1,800 쌍이 안 죽는다 |
| **C12** | (c) | **`[last actions]` 는 다섯 슬롯이고 `_recording` 이 도구당 한 줄을 넣는다**(`tools/v0.py:273-302`). 일곱 `equip` 을 한 스킬로 묶으면 일곱 행동이 한 줄이 되거나, 일곱 줄이 나머지 넷을 밀어낸다 — 둘 다 PLAN §3.1-3 의 행동 인식을 해친다 | §2.6 — **한 줄**을 넣고, 단계별 흔적은 **결과 텍스트**가 나른다. 링은 다섯 개의 *도구*에 대한 것이고, 방금 읽은 결과가 행동 인식을 서비스한다 |
| **C13** | (c) | **리플렉스가 스킬 중간에 몸을 가져가면**, 진행 중이던 *활동*은 `interrupted` 로 돌아오지만 *스킬*은 아직 여섯 문장이 남은 파이썬 프레임이다. 초안에는 그 상태가 정의돼 있지 않았다 | §2.4 — 매 프리미티브 **뒤**에 `interrupted` 를 검사하고 즉시 반환한다. **스킬은 리플렉스를 삼킬 수 없다**, 그리고 `test_skill_runtime.py` 가 그것을 잠근다 |
| **C14** | (c) | **`ToolRunner.close()`(`runner.py:137`)는 `dispatch` 의 입구에서 막는데, 스킬은 이미 그 안에 있다.** 하루가 끝나는 순간 스킬 안에 있던 프리미티브는 게이트를 이미 지났다 — run d-m2 가 200틱 하루의 203틱에 334골드를 은행에 넣은 그 모양 | §2.4 — 매 프리미티브 **앞**에서 `_closed_reason` 을 다시 본다. 네 검사 중 **첫 번째**다 |
| **C15** | (c) | **`SIGKILL` 이 스킬 안에서 떨어지면 `tool_calls.jsonl` 에 행이 없다** — 행은 `spec.run` 이 돌아온 뒤에 쓰인다(`runner.py:_run_locked`). B4 형식의 재시작은 그 스킬이 무엇을 했는지 못 읽는다 | §9.1 — `skill_steps.jsonl` 은 **프리미티브마다 즉시 append** 된다. 그리고 §1.3 의 `deeds.jsonl` 도 마찬가지이므로, 재시작의 `[restart]` 줄은 스킬이 반쯤 하다 만 일도 안다 |
| **C16** | (c) | **B7 의 턴 감소에는 함정이 있다.** 턴이 48→24 여도 하루는 1200틱이다. 남는 시간에 캐릭터는 더 사냥하거나 논다 — `banked` 는 양쪽으로 움직일 수 있고, 초안은 `banked` 개선을 합격 조건에 넣고 있었다 | §7.2 — 합격은 **턴에 대해서만**, `banked` 는 B1 밴드 안이기만 하면 된다. 그리고 `prey_spawned`/`prey_skipped_not_ready`/`prey_cycles` 로 "죽일 게 없어서 논 것"과 "그만둬서 논 것"을 가른다. §12 R8 |
| **C17** | (a) | **조인 규칙의 인용이 세 곳에서 어긋나 있다.** 규칙 자체는 살아 있고 (`llm/claude_sdk.py:907`, "the k-th mcp__uo__* tool use is tool_call_idx k") 옳지만, `scripts/distill.py:13` 은 `:864-865` 로, `docs/PHASE2-IMPL.md:500`·`:1185` 는 `:668` 로 가리킨다. 초기화 단언도 같다 — PHASE2-IMPL `:152`·`:435`·`:674` 가 `:627-647` 이라 적는데 `_check_init` 은 `:862-882` 다. §9.1 과 §5.3 이 **둘 다 그 두 곳 위에 서 있으므로** 이 명세는 실측한 줄을 쓴다 | 본문의 모든 인용이 `:907` / `:862-882` ; 그리고 **PHASE2-IMPL §13 C21 의 규율대로 조용히 안 고친다** — 다른 파일의 주석 수정은 **P3-E 의 작업 항목**으로 남긴다(C1 이 D4 의 인용에 대해 한 것과 같은 자리). §12 R5(Phase 2)가 "더 있을 수 있다"고 한 표본이 하나 더 늘었다 |

**반영하지 않은 비평 셋(기록)**

- **"AST 화이트리스트 대신 서브프로세스 샌드박스를 쓰면 되지 않나."** 안 된다, 그리고 이유가
  두 겹이다. (1) 몸은 `BodyLoop` 스레드가 소유하고(POC-IMPL §4) 서브프로세스는 관측 스트림
  전체를 IPC 로 넘겨야 한다 — 그것은 새 계약이고 새 실패 지점이다. (2) 더 중요하게,
  **런타임의 위협은 파일이나 네트워크가 아니라 세계에서의 무한한 행동**이고, OS 경계는 그것을
  전혀 안 막는다. OS 경계는 그것이 실제로 도움이 되는 자리 — **저작** — 에서 쓴다(§2.5).
- **"`hand` 팔은 우리가 정답을 쓰는 것 아닌가."** 그렇다, 의도적으로. B4-resume 이 상한선
  이었던 것과 같은 자리이고(PHASE2-IMPL §3.2), 목적은 이기는 것이 아니라 **"스킬이 도움이
  된다"와 "저작 루프가 된다"를 분리하는 것**이다. `authored ≈ hand` 가 합격이고
  `authored < hand` 는 §3 을 지목한다.
- **"등록된 수리 3건을 먼저 하면 Phase 3 이 늦어지지 않나."** §11 의 의존 그래프가 답이다 —
  A 와 B 는 병렬이고, 수리가 막는 것은 §5.3(노출)과 §6(커리큘럼)뿐이며 그 둘은 DSL·저작·검증이
  끝나야 의미가 있다. 그리고 §0.1 의 표가 말하듯 **수리는 늦추는 것이 아니라 그 부품들이다.**
