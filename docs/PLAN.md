# anima-agent — LLM-first UO 에이전트 계획

작성일 2026-08-25. anima2(규칙 기반 Brain)의 방향을 바꿔 **LLM이 실제 플레이어인** 새 에이전트를 만들기 위한 검토와 계획.
근거는 `../anima2`(코드·문서·git·라이브 로그), `../anima-client`(Body), `../anima`(v1), 2025–2026 문헌 조사에서 가져왔다.
이 문서 하나로 재개할 수 있게 쓴다.

---

## 0. 결론 한 장

- **진단.** anima2는 45k 라인 중 약 77%가 직업 규칙·오케스트레이션·라이브 게이트이고, LLM 경로는 15%다. 7/29 감사 이후 LLM 경로를 건드린 커밋은 0건이다. LLM은 5줄짜리 상황 요약만 보고, "코드가 계산한 후보 중 하나 고르기" 이상은 못 한다(`client=None`이면 `ready[0]`). 자연 실행에서 LLM 상담은 **0회**였고, `_LifeClient`는 `decide_mode`의 결정을 가짜 LLM JSON으로 되돌려 보낸다. 감사 스스로 "AI-native 쇼케이스가 손으로 짠 FSM 마을"이라고 적었다. 결정적으로 **Anthropic 키는 한 번도 프로비저닝된 적이 없다.** 즉 이 프로젝트에서 LLM은 v1(코드 변이자)에서도 anima2(규칙 위의 장식)에서도 **플레이어로 시도된 적이 없다.**
- **실패의 절반은 "사람이 10초면 알아볼" 것**(벽에 머리 박기, 호수에 서 있기, 갑옷 들고 맨몸 붕대, 스텝 없이 Attack 547회)이었고 `docs/OBSERVATIONS.md`가 그 "관찰자"의 부재 때문에 생겼다. 나머지 절반은 하네스/바디 버그(틱 구조, 스키마 드리프트, 가짜 성공 회계, GM 스포너)이며 LLM이 고쳐주지 않는다.
- **방향.** 새 레포 `anima-agent`. Body(`anima-agent` 브릿지, schema 31)와 anima2의 검증된 인프라(~10k 라인: contract/IPC/mock, 생존 리플렉스, 마켓 FSM의 give-up 사다리, GM 제어면, fitness 커널, 모니터링 어휘, "예측 먼저 쓰기" 방법론)는 **도구와 픽스처로 가져오고**, 규칙/게이트 쌍과 Lives는 버린다. 아키텍처는 PIANO(동시 모듈 + 병목 결정자) × Voyager(실행 검증된 코드 스킬 라이브러리) × Generative Agents(메모리 스트림 + 반성)의 조합이며, LLM은 **초 단위 이벤트 구동**으로 결정하고 코드는 **ms 단위**로 행동한다.
- **첫 마일스톤(Phase 0, 1주).** "직업 규칙 하나 없이, LLM이 캐릭터를 은행까지 걸어가 금을 맡긴다" — MockBody와 샤드 양쪽에서. 이 프로젝트 역사상 첫 "LLM이 플레이한 날"이다.
- **벤치마크는 이미 있다.** anima2의 전사 하루(1200틱, `banked=2446, deaths=0, landed=16/17`)와 자율성 로드맵의 capstone("GM 없이 수 시간, 경제 목표 완료, 재시작 후 의도 재개")을 그대로 잣대로 쓴다.

---

## 1. 왜 바꾸는가 — anima2 진단(증거)

| 항목 | 수치/사실 | 출처 |
|---|---|---|
| 코드 구성 | 직업 FSM·capabilities·village·Lives 19.9k(44%), `live_*.py` 게이트 34개 12.7k(28%), 학습/LLM/진화 6.6k(15%), 바디/계약/목 2.6k(6%) | `wc -l` |
| 문서 | 1.3MB, 감사 문서 하나가 494KB/7,990줄/67절(4주) ; 7/29 이후 161커밋 중 42건 문서만 | `docs/`, git |
| 커밋 주제 | warrior 41, miner/forge 24, wedge/stall/hold 24, woodsman 20 vs LLM/cognition 21(거의 전부 7/22 이전), evolve 6 | git log |
| 라이브 성과 | 전사 16일 연속 `banked=0` 사망 → 이후 10일 만에 2446 ; 포지 페어 6일 동일 설정 0/473/503/573/818/0 "귀속 불가" | CLAUDE.md, AUDIT |
| LLM 위상 | `complete(system,user)->str` 단발, max_tokens 512, 정규식 JSON 파싱, 툴/구조화출력/멀티턴 없음 ; 관측 5줄(위치, 근처 5명, 저널 4줄, 에피소드 5개) ; 아이템·HP·스킬·검프 안 보여줌 | `llm.py`, `cognition.py:257-290` |
| LLM 권한 | 한 줄 대사, ≤12타일 산책, 코드가 계산한 id 목록 중 하나 ; 나머지 전부 규칙 | `capability_cognition.py`, `capabilities.py`(2,564줄, ~45 바인딩) |
| 지배적 결함 클래스 | "하나의 월드 사실이 두 곳(decide 규칙 vs capability 게이트)에 정의되고 메모리로만 동기화" — 라이브 실패 6건 + 잠복 1건, "현재 프로세스로는 수렴하지 않음" | AUDIT 리스크 1-2 |
| 진화 | Genome 4축(profession/sociability/deliver_threshold/cognition_tier)은 코드가 아닌 설정 ; Phase 5 "정직한 무승부", Phase 6 "랜덤 탐색이 결정적으로 승리" ; 재실행은 무기한 보류 | PHASE7, AUTONOMY-ROADMAP §E |
| Voyager식 LLM 스킬 | DESIGN §6 item 3의 명시적 야망이나 Phase 4·5·6·7 모두 "진화가 랜덤을 이기면"에 게이트 → 영원히 보류 | DESIGN §11, IMPLEMENTATION §4 |

**반복된 실패 클래스** (새 설계가 각각을 어떻게 흡수하는지는 §3·§8):
- (a) **규칙이 몰랐던 월드 사실**: ServUO LOS `Z+14`, StepHeight `+2`(내려가기는 무제한), tiledata Wet(호수), 채굴 cliloc 503040 vs 벌목 500493, MaxRange=2, 광석 리스폰 10–20분, `Armorer.InitSBInfo`의 `Random(4)`(절반은 플레이트 미입고). 전부 **라이브 캠페인 며칠**로 발견되어 **두 곳에** 인코딩됐다.
- (b) **FSM 웨지**: `decide_mode`가 goal stack을 못 봄, 16개 readiness 게이트가 "idle UI" 절 하나를 공유, 멈춘 시계 안에서 세는 타이머, 한 번 쓰면 죽는 stall 예산, `Survive`가 `EquipArmor` 위(부활 후 맨몸 붕대 8회 사망).
- (c) **가짜 성공/실패**: 정확한 홈 타일 요구 → 904g 날이 `landed=0/6`, 회계만 고쳤더니 수입 2배 ; "무선" 노브 ; `MockBody.bounds` 기본값이 모든 실제 좌표 거부.
- (d) **모니터링 맹점**: t=765 생산 중단을 아무도 못 봄 ; 스키마 18→26 여덟 버전 침묵 드리프트.
- (e) **GM/스포너**: `CantWalk` 되읽기 없음, 핀된 몹 = 영구 벽, GM이 `[Go` 안 하면 스폰 못 봄, 단일 스레드 샤드 동시 ~3 에이전트 상한, `[` 명령 0.8초 간격.

---

## 2. 설계 공간 — 축별 선택지와 결정

| 축 | 선택지 | 결정 | 이유 |
|---|---|---|---|
| **LLM의 위치** | ① 고정 스킬 중 선택(anima2 B4) ② LLM이 스킬 코드 작성(Voyager) ③ 매 틱 LLM ④ 동시 모듈 + 병목 결정자(PIANO) | **④ 위에 ①→② 순서로** | ③은 지연/비용상 불가(Haiku도 300토큰 결정에 3–4초). ①은 즉시 시작 가능하고 B4가 이미 증명. ②는 문헌상 가장 큰 이득(Voyager: 스킬 라이브러리 제거 시 정체, 자기검증 제거 시 −73%)이나 샌드박스·평가기가 먼저 필요 |
| **관측 형식** | 구조화 텍스트 vs 픽셀/스크린샷 | **구조화 텍스트 + 지형 ASCII 창** | Body가 이미 45개 관측 키(지형 walk/z/doors 창 포함)를 줌. Pokémon 하네스 교훈: RAM 진실을 주입하되 과하면 지각을 포기함 |
| **행동 형식** | 원시 액션 직접 vs 복합 도구(tool) | **복합 도구(차단형, 데드라인, 구조화 결과)** | Inner Monologue/Code-as-Policies. anima2의 마켓 FSM·`WalkTo` 스톨 감지가 그대로 도구 본체가 됨 |
| **하네스** | Messages API 수동 루프 / Tool Runner / Managed Agents / Claude Agent SDK | **런타임: Messages API + Tool Runner(Python).** 스킬 저작·하네스 진화: Claude Agent SDK(또는 headless `claude -p`) | 게임 도구는 파일/bash가 아니고, 틱 케이던스와 스레드를 우리가 쥐어야 함. Managed Agents는 로컬 IPC와 한 홉 멀어지고 세션 과금($0.08/h)이 붙어 런타임엔 부적합, 오프라인 반성/저작에는 후보 |
| **언어** | Python(anima2 인프라 재사용) / Rust in-process / TS | **Python 3.12+, `anthropic` 1.x, uv** | 병목은 LLM 지연이지 언어가 아님. anima2의 `anthropic>=0.40`(0.x)은 버리고 1.x로 시작 |
| **anima2와의 관계** | 포크 후 삭제 / 라이브러리 의존 / 필요한 파일 복사 | **복사(≈3.7k 라인 as-is) + 개작(≈5k)** ; anima2는 유지보수 동결 | 스키마 잠금된 안정 파일. 경로 의존은 anima2의 미래 변경에 끌려감 |
| **자가개선** | 게임 내 반성 / LLM 스킬 저작 / 하네스 자기수정 | **셋 다, 순서대로**(§4) | 각각 평가기와 안전 경계가 다름 |
| **모델** | 로컬 오픈 모델 / 무료 티어 / 저가 클라우드 / Claude 구독·API | **계층별 분리(§13): L2 결정자 = 로컬(M5) + 저가 클라우드 폴백 ; L3 반성·스킬 저작 = Claude Max 구독(`claude -p`/Agent SDK) ; API 키는 초과분만** | 비용 0에 가깝게. 소형 모델은 장기 계획 티어를 못 넘는다는 증거가 있어 L3만 프론티어로 |

---

## 3. 권장 아키텍처

### 3.1 원칙 (문헌 합의 + anima2 교훈)
1. LLM은 초 단위로 **결정**, 코드는 ms 단위로 **행동**(Code-as-Policies, PIANO ; UO는 Cradle처럼 게임을 멈출 수 없다).
2. 하나의 **병목 결정자**가 말과 행동을 함께 조건 짓는다(PIANO Cognitive Controller — 채팅 모듈은 "곡괭이 줄게" 하고 행동 모듈은 딴짓하던 문제).
3. **행동 인식(action awareness)**: 마지막 N개 행동과 그 결과를 항상 보여준다 ; 환각된 진행을 막는다(PIANO 절제, Mt. Moon 78시간).
4. **진실은 주입, 기억은 파일**: RAM 수준 사실(HP, 골드, 위치, 커서 상태)은 매 턴 주입 ; 기억은 트랜스크립트가 아니라 큐레이션된 구조화 파일(Opus 4 "Navigation Guide", memory tool).
5. **스킬 = 실행 코드 + 자연어 문서 + 임베딩 검색**, 실행 성공 + 비평 통과 후에만 저장, 주기적 정리(Voyager, SkillOps).
6. **월드 사실은 한 번만 읽는다**: `../servuo` 소스에서 추출해 uowiki에 넣고 MCP로 검색. anima2가 "직업마다 라이브로 재발견"하던 것을 끝낸다.
7. **하나의 사실은 한 곳에**: 규칙/게이트 쌍 금지. 도구가 자기 성공 조건을 관측으로 판정하고 결과를 돌려준다 — LLM 쪽엔 사본이 없다.
8. **평가기는 에이전트가 못 건드린다**: GM `[Get`으로 읽는 fitness 커널, held-out 재평가, 실행 전 예측 기록(anima2 방법론 유지 ; DGM은 지시에도 불구하고 탐지 마커를 지웠다).
9. **컨텍스트 위생**: ~100k 토큰 근처에서 컴팩션/리셋, 목표 재주입, 안정 접두사 캐시(Gemini 100턴 리셋 교훈).
10. **하네스는 모델이 좋아질수록 줄인다**("What can I stop doing?"). Fable 5 가이드: 과잉 처방된 프롬프트가 품질을 **떨어뜨린다** — 목표와 제약을 말하고 절차는 열거하지 않는다.

### 3.2 계층

```
                      ┌──────────────────────────────────────────────┐
   분 단위 (LLM)      │ L3 Reflector / Curriculum / Skill Author      │  opus-5 high · 이벤트·중요도 임계 트리거
                      │   memory 파일 CRUD · 다음 과제 제안 · 스킬 코드 작성/수리 │
                      └───────────────▲──────────────────────────────┘
                                      │ insights, new skills, next task
                      ┌───────────────┴──────────────────────────────┐
   초 단위 (LLM)      │ L2 Cognitive Controller (캐릭터당 1 대화)       │  opus-5 low/med · 이벤트 구동 (평균 20–60s)
                      │   Situation Report 읽음 → 도구 1개 호출(차단형) → 결과 │  말(say)도 여기서만
                      └───────────────▲──────────────────────────────┘
                                      │ tool call ↓ / structured outcome ↑ / interrupted
                      ┌───────────────┴──────────────────────────────┐
   ms 단위 (코드)     │ L1 Skills-as-Tools (bounded FSM, 데드라인, 관측 판정) │  walk_to · vendor_buy · bank · attack · loot …
                      │ L0 Reflexes (Survive, RecoverDeath, reconnect, stuck)  │  anima2에서 그대로
                      │ Watchers (progress / loop / budget / schema)          │  모니터링 어휘 → LLM 입력
                      └───────────────▲──────────────────────────────┘
                                      │ pump/observe 200ms · act
                      ┌───────────────┴──────────────────────────────┐
                      │ Body: anima-agent 브릿지 (schema 31, NDJSON)    │  변경 없음
                      └──────────────────────────────────────────────┘
```

- **Fast loop(코드, 200ms)**: `pump → observe → reflex 검사 → 현재 활동(FSM) step → act`. L0는 어떤 활동이든 선점하고, 선점되면 진행 중인 도구 호출은 `interrupted(reason)`로 반환된다.
- **L2는 스레드 하나, 대화 하나**. 도구를 호출하면 활동이 fast loop에 게시되고, 활동이 끝나거나(achieved/failed/gave_up/deadline) 선점될 때 도구 결과가 돌아온다. 그 사이 LLM은 대기 — 이 "대기"가 anima2의 exit-edge hold 문제를 구조적으로 없앤다(거래 중 모드 전환이 불가능).
- **깨우는 이벤트**: 도구 완료, 위협 등장/피해, 저널에 자기 이름·거래·시스템 메시지, 사망/부활, 재접속, watcher 알람, 최대 idle 타이머(예: 60s). 타이머가 아니라 이벤트가 케이던스를 정한다 — 비용의 최대 레버.

### 3.3 LLM이 보는 것 — Situation Report(매 턴, 1–3k 토큰)
anima2의 `docs/MONITORING.md` 어휘와 `--narrate`가 **운영자용**이었다면 여기서는 **모델의 입력**이다.
- 자신: HP/마나/스탬 (max 대비), 골드, 무게, 독/사망/전투모드, 위치 + 이름 붙은 장소(uomap POI/uowiki 지역), 지도 index.
- 지형: 반경 6–8 ASCII 창(`.`/`#`/`D`문), z 단차 표기 — (a)클래스 실패 예방.
- 근처 mobile: 이름, notoriety, 거리, HP%, 최근 피해 유무(`recent_damage` seq) ; 아이템: 그룹화된 가방 요약, 착용 장비, 손 닿는 바닥 아이템, 시체 링크.
- UI 상태: 열린 검프 요약(버튼 라벨), 대상 커서 대기 여부, 상점/은행 창.
- 저널 델타(cliloc 해석 완료), 최근 N개 행동과 결과(**action awareness**), 활성 목표와 진행, watcher 알람(`NO PROGRESS`, `WEDGED WALK`, 예산).
- 기억에서 검색된 상위 k(장소·교훈·인물).
전부 델타 우선, 안정 접두사(시스템+도구 정의+스킬 인덱스)는 캐시.

### 3.4 LLM이 할 수 있는 것 — Tool surface v0
게이트·감사·병렬성 필요 → bash가 아니라 **전용 도구**(claude-api 스킬 `agent-design`). 모두 `strict: true`.

| 도구 | 본체(재사용) | 결과 |
|---|---|---|
| `walk_to(x,y \| place)` | `skills/movement.py::GoTo` (+ Body A*, 스톨 감지) | `arrived \| blocked(at, reason) \| interrupted(threat)` |
| `use(serial)`, `open_container(serial)`, `click` | 원시 + 관측 확인 | 검프/컨테이너 내용 요약 |
| `target(serial \| ground)` | 커서 대기 시에만 | 저널 응답 |
| `attack(serial)`, `war_mode(on)` | `skills/combat.py` 접근 로직 | `killed \| fled \| lost \| interrupted` |
| `loot(corpse, filter)` | recovery/hunt 조각 | 획득 목록 |
| `vendor_buy(vendor, items)`, `vendor_sell` | `skills/market.py` FSM(give-up 사다리 라이브 증명) | 골드 델타로 판정 |
| `bank_deposit/withdraw` | market 은행 경로 | 은행 잔고 관측 |
| `craft(tool, recipe, n)` | craft/tinkering/carpentry FSM | 생산 수량 |
| `say(text, mode)` | — | (병목: 말은 L2만) |
| `wait(seconds \| until)` | fast loop 관찰 | 변화 요약 |
| `remember(path, text)`, `recall(query)` | memory 디렉터리(memory tool 프로토콜) | — |
| `wiki_search/read` | uowiki MCP | 페이지 |
| `set_goal / done` | 목표 스택(`goals.py`) | — |

원칙: 도구는 자기 성공을 **관측으로** 판정하고(골드 델타, 아이템 수, 위치), 데드라인을 갖고, 실패 이유를 문장으로 돌려준다(DEPS: 실패 설명이 최대 이득). **LLM 쪽에 준비조건 사본은 없다** — 도구가 못 하면 왜 못 하는지 말한다.

### 3.5 메모리와 월드 지식
- **캐릭터 메모리 디렉터리**(`memory/<persona>/`): `identity.md`, `goals.md`(재시작 후 재개용), `places.md`(검증 좌표 — "은행 3719,2220 ; 남쪽 절벽에서 불가"), `lessons.md`(한 파일 한 교훈 — Fable 가이드), `people.md`, `journal/YYYY-MM-DD.md`. Anthropic memory tool(`memory_20250818`) 프로토콜을 쓰거나 동일 형태 자체 구현.
- **반성(L3)**: Generative Agents 방식 — 중요도 합이 임계를 넘거나 사망/큰 거래 시 발화, 최근 100개 기록에서 질문 3개 → 검색 → 근거 있는 통찰 → `lessons.md`. anima2 `ReflectingCognition`의 케이던스 코드 재사용, 프롬프트는 폐기.
- **월드 KB(한 번만)**: `../servuo`에서 LOS/StepHeight/tiledata 플래그/cliloc/SB 재고표(및 `Random(4)`)/리스폰/스킬·주문 id/상인·힐러·은행 좌표(uomap 295 상인)를 추출해 uowiki에 **generated, source-verified** 페이지로 넣고 MCP `wiki_search/read`로 노출. anima2의 (a)클래스 실패 목록이 첫 페이지 목록이다.

### 3.6 대화 관리
- 접두사 순서 `tools → system → messages`, `cache_control` 자동 ; 시스템 프롬프트에 시각·난수 금지(캐시 무효화 감사). Opus 5 캐시 최소 512토큰.
- 오래된 tool_result는 context editing(`clear_tool_uses`)으로 제거, ~100k에서 서버 컴팩션(`compact-2026-01-12`) 또는 자체 요약 + memory 파일 ; 컴팩션 시 `goals.md`·`lessons.md` 재주입.
- 매 프롬프트/응답을 id와 함께 JSONL로 기록 → **리플레이 하네스**(MockBody + 기록된 응답)로 결정적 테스트. 비결정성 때문에 귀속이 무너지는 것(§8)을 막는 핵심.
- 예산 회로차단기: 캐릭터당 일일 토큰/달러 상한, 초과 시 L2 케이던스 늘리고 L3 중지, 알람.
- Fable 5/Opus 5용: `stop_reason == "refusal"` 처리 + `fallbacks: "default"`(`server-side-fallback-2026-07-01`), 어댑티브 사고, effort 스윕(low/medium이 이 세대에선 충분한 경우가 많음).

---

## 4. 자가개선 루프 세 개 (원래 프로젝트의 목적)

| 루프 | 주기 | 무엇을 바꾸나 | 평가기(에이전트 쓰기 범위 밖) | 안전 경계 |
|---|---|---|---|---|
| **1. 게임 내 반성** | 분 | memory 파일(lessons/places/goals) | 다음 날의 `banked/deaths/landed` | 코드 변경 없음 |
| **2. 스킬 저작(Voyager)** | 시간 | `skills/generated/*.py` — 도구 프리미티브만 호출하는 제한 파이썬(네트워크·파일·eval 금지, 틱 캡, AST 화이트리스트) | MockBody 단위 검증 → 라이브 게이트(anima2 `live_*` 형식) → fitness 커널 ; 성공 + 비평 통과 시 라이브러리 등록(문서+임베딩) | 샌드박스 워크트리, 프리미티브 화이트리스트, 사람 리뷰 후 승격 |
| **3. 하네스 진화(DGM/Continual Harness)** | 일 | 시스템 프롬프트·도구 정의·watcher·서브에이전트 | 벤치마크 스위트(§6) held-out 재평가, `mean − λ·pstdev` 신뢰도(anima2 archive 재사용) | v1 `mutate.py` 패턴(격리 워크트리, 한 가설 한 변경, kernel 불가침, 계보 기록), 사람 승인 머지 |

v1의 실패(4/21 셀에서 정체, 손으로 쓴 프리미티브가 구출)와 anima2의 실패(설정 공간 진화가 랜덤에 패배)의 공통 교훈: **평가기와 프리미티브가 먼저, 탐색은 나중.** 루프 3은 Phase 5 이전에 켜지 않는다.

---

## 5. 재사용 맵 (anima2 → anima-agent)

| 그대로 복사 (~3.7k) | 개작 (~5k) | 버림 (~34k, 77%) |
|---|---|---|
| `contract.py`(784) `body.py` `ipc_body.py`(779) `mock_body.py`(511) `persona.py` `memory.py` `circuit_breaker.py` `_textindex.py` `wiki.py`(440) `chronicle.py` `forum.py` `geometry.py` | `llm.py`(단발→툴러너/멀티턴, 사용량 로깅 유지) `cognition.py`(CAS·반성 케이던스만) `agent.py`(두 속도 루프·사망 부기 ; capability 리스 40% 제거) `goals.py` `skills/base.py` `skill_library.py` `foundry/*`(커널) `control.py`(GM 스테이징) `obsview.py` `uomap.py`(`walkable_run/land_walkable`) `skills/movement·survival·recovery·social·combat·market·craft`(FSM 본체를 도구로 래핑, 규칙측 predicate 제거) | `capabilities.py`(2,564) `capability_cognition.py` `profession.py` `curriculum.py` `narrate.py` 5개 `*_life.py`+`life_runner.py`(2,251) `village.py`(4,626 ; 스테이징 함수만 발췌) `fleet.py` `worldbuilder.py` `knobs.py` `live_*.py` 34개(12.7k ; 게이트 **형식**은 계승) |

`contract.py`는 브릿지의 45개 관측 키 중 일부만 노출한다 — 새 어댑터는 `terrain`, `buffs`, `recent_damage`, `chat`, `quest_arrow`, `spellbooks`를 추가로 올리고, 89개 액션 중 미매핑 30개(`BandageTarget`, `TargetedSpell/Skill`, `UseSkill`, `OpenDoor`, party, books)를 필요 시 열어 준다. `MockBody`는 전투·타겟팅·제작 검프·사망을 흉내내지 못하므로 오프라인 커버리지는 이동/상점/은행뿐이다(Phase 1에서 전투 목 최소 추가).

---

## 6. 평가·벤치마크·귀속

| 벤치마크 | 정의 | 비교 대상 |
|---|---|---|
| **B1 전사 하루** | anima2 `run_warrior_village` 스테이징 그대로, 브레인만 교체, 1200틱 | 2446g/0사망/16-17프레임 (anima2 최고) |
| **B2 포지 페어** | 광부→땜장이 1800틱 | 1138/1448/1553g |
| **B3 콜드 스타트** | 스테이징 없는 새 캐릭터, 2시간, 은행 골드 | anima2는 미달성(로드맵 C) |
| **B4 연속성** | 목표 도중 프로세스 kill → 재시작 → 같은 의도 재개 | 로드맵 capstone, 미달성 |
| **B5 관찰자 테스트** | OBSERVATIONS.md의 "10초면 보이는" 실패 12종을 재현 픽스처로 → LLM이 N턴 안에 벗어나는가 | anima2: 각각 며칠 |
| 부가 지표 | LLM 호출 수, 토큰, $/day, 중재 횟수, 환각 진행(주장 vs 관측 불일치) 횟수 | — |

귀속 규칙(anima2 방법론 유지): 라이브 하루 전에 예측과 **반증 분기**를 적는다 ; 동일 설정 ≥3회 ; 모든 LLM 응답 기록 → 리플레이 ; 커널은 GM 읽기 ; 스키마 잠금 검사는 핸드셰이크에서.

---

## 7. 비용 모델 (캐릭터 1, 24/7 ; 접두사 12k 캐시, 신규 입력 3k, 출력 300/호출)

> **2026-08-25 갱신**: 아래는 Anthropic 모델만의 표다. 로컬·무료·저가 클라우드까지 포함한 실제 비용 전략은 **§13**에 있고, 결론은 "월 $0–30"이다.

| 케이던스 | Haiku 4.5 ($1/$5) | Sonnet 5 ($3/$15 ; 8/31까지 $2/$10) | Opus 5 ($5/$25) | Fable 5 ($10/$50) |
|---|---|---|---|---|
| 10s 타이머 (8,640/일) | ~$49/일 | ~$147/일 | ~$246/일 | ~$490/일 |
| 이벤트 구동 평균 30s (2,880/일) | ~$16/일 | ~$49/일 | ~$82/일 | ~$164/일 |
| 이벤트 구동 평균 60s (1,440/일) | ~$8/일 | ~$25/일 | ~$41/일 | ~$82/일 |
| + L3 반성 Opus 5 5분마다(288/일, 30k in/1k out) | +~$50/일 | | | |

(캐시 읽기 0.1×, 캐시 없으면 Haiku만으로 ~$143/일.) 지연: Haiku TTFT ~0.7s, Opus 비추론 ~2.5s, 추론 시 수 초–수 분 → **근접전 반응은 코드(L0)여야 한다**는 정량 근거. 마을 5인이면 ×5. 예산은 §11에서 사용자가 정한다.

---

## 8. 리스크와 대응

| 리스크 | 대응 |
|---|---|
| 전투 중 LLM 지연 | L0 리플렉스가 선점 ; `attack`은 차단형 도구로 코드가 싸움 ; LLM은 "싸울지/도망칠지"만 |
| 비결정성으로 귀속 붕괴(포지 6일 0–818g) | 전 응답 기록·리플레이, 예측 선기록, 동일 설정 반복, watcher 알람을 LLM 입력에도 넣어 자기설명 요구 |
| 환각된 진행/루프(Mt. Moon) | action awareness, 진행 watcher가 "주장 vs 관측" 불일치를 알람 + 반성 트리거, 100k 컴팩션 |
| 비용 폭주 | 이벤트 구동, 캐시, 일일 회로차단기, 케이던스 자동 완화 |
| LLM 작성 코드 안전 | AST 화이트리스트 프리미티브, 네트워크/파일 금지, 틱 캡, 워크트리 샌드박스, MockBody→게이트→커널 3단 검증 |
| 하네스 버그(실패의 절반) | anima2의 라이브 게이트 형식·스키마 잠금·모니터링 어휘를 그대로 계승 ; MockBody에 전투/사망 최소 추가 |
| 샤드 동시 ~3 에이전트 | 마을 실험은 Phase 4 ; 그전까지 1–2 캐릭터 |
| 모델 거부(Fable/Opus 5 `refusal`) | `fallbacks: "default"` 기본 ; 전투 문구는 게임 컨텍스트 명시 |
| 하네스 과잉 처방 | 절차 열거 대신 목표·제약 ; 주기적으로 "무엇을 빼도 되나" 실험(Continual Harness) |
| 키 미프로비저닝(anima2 전례) | Phase 0 첫 항목 |

---

## 9. 로드맵

각 Phase는 anima2 방식대로 **실행 전 예측**과 **합격/반증 조건**을 가진다.

### Phase 0 — 첫 LLM 플레이 (1주)
- 레포 스캐폴드(uv, `anthropic` 1.x + OpenAI 호환 클라이언트, ruff, pytest) ; LLM 프로바이더 추상화(§13.4) ; 로컬 서빙 스택 설치 + 모델 bake-off(§13.5) ; `contract/ipc/mock` 복사 ; 전체 관측 어댑터(terrain 포함) ; Situation Report v0 ; 도구 6개(`walk_to, use, open_container, bank_deposit, say, wait`) ; L2 툴러너 루프 1개 ; 프롬프트/응답 JSONL 기록.
- **합격**: MockBody에서 LLM이 은행까지 걸어가 입금 ; 샤드에서 동일(스테이징은 GmControl로). 직업 규칙 0줄. **강한 모델(Claude 구독)과 로컬 후보 양쪽으로 실행** — 전자는 하네스 검증, 후자는 능력 격차 측정.
- **반증**: 20턴/$5 안에 못 하면 관측 설계 재검토(먼저 지형/장소 이름 부족을 의심).
- **상태 2026-08-25 — 합격.** M(mock) 3/3, S(샤드) 2/2, 전부 6턴·$0.05–0.11 로 입금 PASS ;
  사망 0, 브릿지 재시작 0, `permission_denials` 0, 다섯 에피소드 전부 "model" 분류. 반증선
  (20턴/$5)에 크게 못 미쳤으므로 관측 설계 재검토는 불필요. 도구는 6개가 아니라 11개로
  확정됐고(`tools/v0.py`), 규칙은 0줄이다. 남은 빈 구멍 하나: 모델이 매번 `say` 지름길을
  택해 팝업 경로에 모델 커버리지가 없다 — Phase 1 에서 측정하려면 `say` 를 빼고 돌려야
  한다. 상세는 `docs/RUNS.md`.

### Phase 1 — 살아남고 벌기 (2–3주)
- L0 리플렉스 이식(Survive/RecoverDeath/reconnect/stuck) ; 도구 확장(`attack, loot, vendor_buy/sell, target, equip`) ; watcher(progress/loop/budget) ; MockBody 전투/사망 최소 목 ; **B1 전사 하루** 실행.
- **합격**: 1200틱 `deaths=0`, `banked>0` 3일 연속 ; 호출 수·$ 기록. **목표치**: anima2 첫 성공일(325g)을 넘기고 3주 내 1000g.
- **반증**: 사망이 리플렉스 이후에도 반복되면 L0 예산/우선순위 문제(anima2 §64.6 유형), LLM 문제 아님 — 그쪽을 먼저 고친다.
- **상태 2026-08-26 — 합격.** B1 라이브 5일, **5일 전부 `deaths=0`·`banked>0`** ; 사전 등록한
  분류에서 `model` 로 판정된 d2/d3/d5 가 **3연속**(d1·d4 는 하네스 결함 `[a,e,k]`/`[a]` 로
  기록·재실행, 연속을 끊지 않음). banked 1561 / 1940 / **2309** / 1602 / 2218(그중 496 은
  전날 시체에서 물려받은 것 — D7). **첫날부터 anima2 첫 성공일 325 를 4.8배 넘겼고, 3일차
  2309 는 anima2 가 15일 튜닝해 얻은 최고 기록 2446 의 94%다.** 3주 내 1000g 목표는 첫날
  달성. 비용 하루 $2.45–4.02(총 $14.88), 웨이크는 5일 모두 2회, 컨텍스트 최대 15%·컴팩션 0.
  라이브 리플렉스는 `stuck` 10회(전부 정당, 511틱·334틱 wedge 해소)와 **`survive` 1회**
  (hp 59/150, 적 2, 33틱 점유 → 그날도 `deaths=0`) ; `recover_death`/`cure`/`reconnect` 는
  5일 동안 한 번도 불리지 않았다 — **네 중 셋은 아직 라이브 근거가 없다**. 상세와 하네스 결함
  5건(D4–D8)은 `docs/RUNS.md`.

### Phase 2 — 기억·반성·연속성 (2–3주)
- memory 디렉터리 + memory tool 프로토콜 ; L3 반성 ; 컴팩션 ; `goals.md` 재개 ; **월드 KB 1차**(LOS, StepHeight, tiledata, SB 재고, 리스폰, 상인/은행/힐러 좌표) → uowiki + MCP ; **B4 연속성**, **B5 관찰자 테스트**.
- **합격**: kill→재시작 후 같은 목표 재개 ; B5 12종 중 ≥9종을 3턴 내 탈출 ; 이틀째가 첫날보다 호출 수 적고 수입 같거나 높음(기억 효과).
- **반증**: 이틀째가 나아지지 않으면 반성 출력이 lessons에 도달하는지(anima2 감사 항목 8 — 통찰이 휴리스틱 폴백이 쓴 것) 확인.
- **상태 2026-08-27 — 셋 중 하나 합격(B5), 둘 불합격(B4·B6).** 상세는 `docs/RUNS.md`,
  사전 등록은 실행 전 단독 커밋(`daecf44`).
  - **B5 합격.** `full` 10/12 (3 스윕 × 12 픽스처 × 2 조건, mock, $4.20). 다만 **`bare` 9/12
    로 사실상 동률** — 12 중 11 이 동일하거나 1런 차이고, 기억·KB 가 "10초면 보이는 함정"
    탈출을 도왔다는 증거는 없다. 스윕 1 은 8/12(FAIL), 2·3 은 10/12 — **합격선이 분산 위에
    놓여 있었다**(2/24 런이 뒤집혔고 그 둘이 선을 넘겼다). §7.5 가 "기억 때문에 더 나빠질
    유일한 픽스처"로 지목한 B5-J 는 양쪽 3/3 으로 **예측 반증**.
  - **B4 불합격**(files 5회 중 1회만 3절 전부 통과 ; §8.4 는 2회 요구). **그러나 §3.2 의
    핵심 주장은 5회 전부 입증됐다**: `restart_check` 8/8 이 5회 전부 통과했고, `set_goal` 로
    쓴 문장이 `SIGKILL` 을 건너 새 프로세스·새 세션에서 **바이트 동일**로 돌아왔다. 재시작한
    5일 중 4일이 `day_over`·`deaths=0` 로 1817–2120 을 벌었다 — **재시작이 하루를 망치지
    않는다.** 실패 원인 셋 중 둘은 §8.3 의 의도 분류표가 모델이 쓰는 어휘를 못 읽는 것이고
    (복합 목표, 그리고 "earn gold" 에 `fight` 단어가 없는 것), 하나는 **진짜 모델 결과**다 —
    재시작이 이미 비운 시체를 다시 `loot` 했다. `memory/` 가 "내가 비운 시체"를 안 들고
    있기 때문이고, 이것이 §12 R10 이 물은 차집합의 첫 항목이다. 대조군(`resume`, 트랜스크립트)
    은 같은 자리에서 되돌이를 하지 않았다(각 n=1).
  - **B6 불합격**(2쌍 0/2). D2 가 두 쌍 모두 **호출이 늘고 수입이 줄었다** — 4개 측정 전부
    같은 방향. 넷 중 셋은 사전 등록한 ±20% 노이즈 밴드 안이고 하나(쌍2 수입 −27.9%)만 밖이라,
    사전에 정해 둔 문장 그대로 **`구별 불가(underpowered)`** 로 결론짓는다. "기억이 모델을
    나쁘게 만들었다"고는 **적지 않는다** — 2쌍으로는 B1 의 46–62 호출·1561–2309 골드 폭과
    구별되지 않는다. 적는 것은 **기억이 도움이 됐다는 증거가 여기 없다**는 것이다.
  - **반증 분기는 실행했고 답은 "도달했다"이다.** 반성은 4일간 **폴백 0회**로 2–3회씩 발화해
    lessons 를 5–9개씩 썼고, 전부 `evidence` 를 달았으며 파일마다 `author` 가 박혀 있다 —
    anima2 감사 항목 8 은 구조적으로 닫혔다. 즉 이틀째가 나아지지 않은 이유는 **반성이
    lessons 에 도달하지 못해서가 아니다.**
  - **그러면 왜인가 — 측정된 답 둘.** (1) 모델이 `recall` 을 D2 에서 **0회·1회** 불렀다.
    §8.5 가 "가장 유력한 실패"로 등록한 그것이고, 기억이 프롬프트에 닿은 것은 하루 **2개
    메시지**(오프닝 + 시체 웨이크 1회)뿐이다 — 툴콜 53·64회에 대해. 등록된 수리는 "recall 을
    불러라"라는 프롬프트 문장이 **아니라** §5.2 의 top-k 적재 위치 재검토이고, 그것은 실험
    변경이므로 자체 사전 등록을 갖는다. (2) 기억이 **행동을 바꾼 사례는 딱 하나 있고 그것은
    손해였다**: 쌍2 D1 이 `loot(what="valuables")` 로 3번 헛손질하고 "다음엔 `what="all"` 로
    확인하라"는 교훈을 evidence 와 함께 썼다 → D2 가 15번 중 8번 `what="all"` 을 썼다.
    Phase 2 의 다른 어느 날도 그 인자를 한 번도 쓰지 않았다. **하루 사이를 건너 교훈이 행동에
    닿았다** — 그리고 loot 4회 더, `no_change` 1회 더, 시체에서 79골드 덜, 은행에 537 덜.
    §12 R1 이 예고한 "모델이 자기 절차를 써서 다음 날 읽는다"가 실제로 일어났고, 등록된 대응
    그대로 **막지 않고 측정했다.**

### Phase 3 — 스킬 저작 루프 (3–4주)
- 제한 파이썬 스킬 DSL(프리미티브 화이트리스트, AST 검사, 틱 캡) ; 저작 에이전트(Claude Agent SDK, 워크트리 샌드박스) ; 검증 3단 ; 라이브러리(코드+문서+임베딩) ; 자동 커리큘럼(완료/실패 목록 → 다음 과제).
- **합격**: LLM이 작성한 스킬이 라이브 게이트를 통과해 등록되고 다음 날 L2가 검색·사용 ; ~~B2 포지 페어를
  손 코드 없이 재현(1000g+)~~ → **B7 — 스킬 효과**로 교체(실행 전 단독 커밋, `docs/RUNS.md`
  "B7 · B8 · B2-solo · R-B — pre-registration, 2026-08-27" §0). 근거 셋은 전부 `file:line` 이고
  결과가 아니다: B2 는 두 캐릭터 벤치마크이며 PLAN 자신이 다중 캐릭터를 Phase 4 에 놓았고, 빠진
  프리미티브는 `GumpResponse` 하나이며, `MockBody` 가 채광·제작을 흉내내지 못해 3단 검증의 1단이
  설 땅이 없다(PHASE3-IMPL §0.3). **B2 는 `B2-solo` — 합격선 없는 시도**로 남는다.
- **반증**: Voyager 절제처럼 라이브러리 없는 대조군 대비 향상이 없으면 저작 루프 보류, 고정 도구 확장으로 회귀.
- **상태 2026-08-27 — 미완(합격 판정 보류), 그리고 보류의 이유가 결과다.** 사전 등록은
  실행 전 단독 커밋(`55bc8aa`), 상세는 `docs/RUNS.md` "Phase 3 — the runs".
  - **합격 1(저작→게이트→등록→다음 날 사용)**: 앞의 세 단계는 됐다. LLM 이 쓴 스킬
    **3/3** 이 AST 와 1단 3/3 을 **각 1회 반복**으로 통과했다(총 \$1.17). 마지막 단계인
    "**다음 날** 검색·사용"은 **오늘 측정할 수 없다** — §5.3 이 오늘 승격한 스킬을 오늘
    노출하지 않고, 그것을 우회하면 B8 이 정의상 미측정이 되기 때문이다. 우회하지 않기로
    했고 B7 9일은 다음 날로 넘긴다.
  - **합격 2(B7 — B2 포지 페어를 대체)**: 미실행. 위와 같은 이유이며, §7.2 가 `none` 팔을
    **동시 실행**으로 등록했으므로 세 팔을 쪼개 먼저 돌리지도 않았다.
  - **갚은 빚**: `recover_death`/`cure`/`reconnect` 가 96개 런 만에 처음으로 **전부 실제로
    발화했다**(강제 상태 게이트 3/3). 그리고 **컴팩션이 처음으로 일어났고**, 미측정으로
    남아 있던 `COMPACT_KEEP` 이 먹는다는 것이 확인됐다.
  - **남은 빚**: R-B 는 **배관 결함**으로 판정 불가(`REPORT_MAX_CHARS = 200` 이 교훈 한 줄
    207–241자보다 작아 전부 버려진다). `recover_death` 의 핵심 분기(시체 회수)와 자연 발생
    근거는 여전히 없다.

### Phase 4 — 스테이징 없는 삶과 마을 (4주+)
- **B3 콜드 스타트** ; 다중 캐릭터(PIANO 공유 상태, 샤드 상한 내 2–3) ; uotavern 포럼/채팅 연결 ; 사회 도구.
- **합격**: 새 캐릭터가 GM 없이 2시간 내 은행 입금 ; 두 캐릭터가 바닥 아이템으로만 협업(포지 페어 형태) 재현.

### Phase 5 — 하네스 진화 (이후)
- 루프 3(§4) ; 벤치마크 스위트 자동화 ; 계보 아카이브 ; 사람 승인 머지.
- **전제**: Phase 1–3 벤치마크가 안정적(CV 낮음)일 것 — 아니면 진화는 anima2 Phase 6처럼 랜덤에 진다.

---

## 10. 첫 2주 작업 목록

1. `ant auth login` 또는 `ANTHROPIC_API_KEY` ; `ant` CLI 설치 ; 조직 30일 보존 확인(Fable 5 쓸 경우).
2. `anima-agent/` 스캐폴드: `pyproject.toml`(python≥3.12, anthropic≥1, pyyaml), `anima_agent/{body,obs,tools,controller,memory,watchers}/`, `tests/`, `docs/`.
3. `body/`: anima2 `contract.py, body.py, ipc_body.py, mock_body.py` 복사 → 관측 어댑터에 `terrain/buffs/recent_damage/chat` 추가 ; 스키마 31 잠금 테스트.
4. `obs/report.py`: Situation Report v0(§3.3) + 스냅샷 픽스처 테스트.
5. `tools/`: `walk_to`(movement.GoTo 래핑), `use/open_container`, `bank_deposit`(market 은행 경로 래핑), `say`, `wait` — 각 도구 `strict` 스키마 + 구조화 결과.
6. `controller/`: 툴러너 루프(`client.beta.messages.tool_runner`), 캐시 접두사, JSONL 기록, 예산 차단기, 이벤트 큐(도구 완료/위협/저널/idle 타이머).
7. Fast loop + L0 스텁(Survive 이식은 Phase 1) ; 활동 게시/선점 프로토콜.
8. MockBody 은행 시나리오 → 통과 ; 샤드 스테이징(GmControl 발췌) → Phase 0 합격 실행, 예측 먼저 `docs/RUNS.md`에 기록.
9. `docs/DESIGN.md`(이 문서를 승격), `docs/RUNS.md`(예측/결과), `CLAUDE.md`.

---

## 11. 사용자가 정해야 할 것

1. **월 예산 상한** — §13 기준 제안: L2 로컬 + 저가 클라우드 폴백 ≤ $30/월, L3는 Claude Max 구독 안에서. (현재 Claude 구독 플랜이 무엇인지 확인 필요.)
2. **L2 모델 선정은 bake-off 결과로**(§13.5) ; 이 M5를 전용 추론 머신으로 쓸지(IDE 닫고 30B-A3B) 공유 머신으로 쓸지(8–9B).
3. **anima2 처리**: 동결(제안) / 병행 유지 / 아카이브.
4. **문서 언어**: 새 레포는 영어(형제 레포와 일치)로 갈지, 한국어로 갈지.
5. **샤드**: 현재 T2A 로컬 서버 그대로인지, 다른 시대/공개 샤드 계획이 있는지(월드 KB 추출 범위가 달라짐).
6. **스킬 저작 코드의 승격 정책**: 자동 등록 vs 사람 리뷰 후(제안: Phase 3에선 리뷰 후).

---

## 12. 검토했으나 채택하지 않은 대안

- **anima2 안에서 LLM을 더 깊이 배선**: `Agent.__init__`이 capability 리스 없이는 거부하고, 규칙/게이트 쌍과 Lives 오케스트레이터가 바로 감사가 "수렴 안 함"이라 한 구조. 가장 싼 실험은 새 레포에서 하는 편이 오히려 빠르다.
- **Rust in-process 브레인**: 병목은 LLM 지연. Python SDK/툴러너/메모리툴 생태계가 우선.
- **RL/파인튜닝(SIMA 2, Odyssey)**: 보상 기울기 없음(DESIGN A4), 인프라 규모가 다름. 훨씬 나중.
- **픽셀/비전 에이전트**: 구조화 관측이 이미 있고, 문헌상 비전은 더 느리고 부정확.
- **Managed Agents를 런타임으로**: 로컬 IPC와 한 홉 멀고 세션 과금 ; 오프라인 반성/저작 세션에는 재검토 가능.
- **매 틱 LLM**: 비용·지연 모두 불가(§7).

---

## 13. LLM 비용 전략 — 로컬 · 무료 · 하이브리드 (2026-08-25 추가)

§7의 Opus 5 기준 $82/일은 "프론티어 모델을 매 결정에 쓰면"의 숫자다. 사용자의 제약은 **비용 ≈ 0**이므로 계층별로 다른 공급원을 쓴다. 근거는 2026-08 로컬 모델·무료 티어 조사(부록 링크).

### 13.1 비용의 실제 지형 (2,880 호출/일, 8k 캐시 + 3k 신규 + 300 출력)

| 경로 | 월 비용 | 비고 |
|---|---|---|
| 로컬, 이 M5(24GB) | **~$1–3 전기료** | 하드웨어는 이미 있음. 능력은 §13.2 |
| Qwen3.7-Flash (Alibaba, 캐시) | **~$15** | $0.03/$0.006/$0.13 per M ; 가장 싼 유료 |
| GPT-5-nano | ~$27 | $0.05/$0.005/$0.40 ; 툴콜 문서화 우수 ; 데이터 공유 켜면 하루 10M 토큰 무료 |
| Gemini 2.5 Flash-Lite | ~$43 | 무료 티어는 ~1,000–1,500 호출/일 |
| Claude Haiku 4.5 | ~$460 | 참고 |
| Claude Opus 5 | ~$2,460 | §7의 원래 가정 |
| **Claude Max 구독 + `claude -p` / Agent SDK** | **추가 비용 0** | 공식 도움말: 구독 한도(5시간 창 + 주간 상한)에서 차감, 별도 크레딧 풀 도입은 보류됨. 절대 토큰 한도는 미공개 → 24/7 L2에는 부적합, 드문 L3에는 적합. v1 Foundry가 이미 이 방식 |
| 새 Mac Studio / 4090 박스 구매 | ~$100–160 (3년 상각) | **저가 클라우드보다 비싸다.** 구매 근거는 비용이 아니라 프라이버시·무제한 호출·다중 캐릭터 |

**무료 티어의 실태**: Groq(8K TPM — 호출 하나도 못 넣음), Cerebras(30일 트라이얼로 전환), SambaNova(20 RPD), Cloudflare(~47 호출/일), GitHub Models(2026-07-30 종료), NVIDIA NIM(평가 전용, 프로덕션 금지)은 탈락. 남는 것은 **Mistral Experiment**(월 10억 토큰 — 이 워크로드 9.75억, 여유 2.5%), **Gemini Flash-Lite 무료**(~1,000–1,500/일, 태평양 자정 리셋), **OpenAI 무료 토큰**(데이터 공유 시 10M/일 ≈ 880 호출), **OpenRouter `:free`**($10 한 번 충전 후 1,000/일), **Z.ai GLM-4.7-Flash**(동시성 1, 일일 상한 미공개). 전부 프롬프트를 학습에 쓰고(Groq 제외), 2026년 한 해에만 4개 티어가 축소·종료됐다. → **주 공급원이 아니라 LiteLLM 폴백 풀**로 쓴다.

### 13.2 소형 모델의 능력 하한 (이게 설계를 정한다)

- AgentFloor(2026-05, 0.27–32B 16종): Gemma 4 26B가 집계로는 GPT-5와 동률(15× 저렴)이나 **조건 분기·다중 소스·장기 과제 티어는 어떤 오픈 모델도 60%를 못 넘었다.** 실패의 41%는 스텝 예산 소진, 36%는 존재하지 않는 툴 이름.
- Continual Harness(2026-05, 포켓몬): Qwen3.5-27B/35B는 "파싱 가능한 툴콜은 내지만 시작 지역을 못 벗어남" ; 오픈 모델 중 Gemma-4-31B만 온라인 학습이 가능했고, 능력 하한 아래에서는 **하네스를 아무리 붙여도 미니멀 베이스라인보다 못함**.
- Orak(2025): ≤8B는 포켓몬/마인크래프트 0점, 프론티어 궤적 11k로 SFT하면 일부 게임 회복(공간 추론은 안 됨). PIANO: GPT-4o급에서만 진전.
- 반대 증거: MineMA-8B(LoRA)가 GPT-4o-mini Voyager를 탐색에서 이김 ; PokéChamp는 8B를 미니맥스 탐색 안에 넣어 GPT-4o 봇에 64% 승리 ; Mindcraft Andy-4(8B, 3090 한 장 3주 학습)가 커뮤니티 표준.

**해석**: 8–35B는 "지금 이 상황에서 어떤 도구를 부를까"(L2)는 하네스가 받쳐 주면 되고, "며칠에 걸친 목표 설정·반성·스킬 코드 작성"(L3)은 안 된다. 그리고 소형 모델의 약점(툴 이름 환각, 루프, 장문맥 열화)은 **코드 안의 강한 하네스**로 상쇄되는 종류다 — Fable 5용 "하네스를 줄여라" 조언은 여기서 **정반대로** 적용된다.

### 13.3 결정: 계층별 하이브리드

| 계층 | 공급원 | 비용 | 폴백/에스컬레이션 |
|---|---|---|---|
| L0/L1 코드 | — | 0 | — |
| **L2 결정자**(초, 수천/일) | **로컬 모델(이 M5)** — bake-off로 선정 | 전기료 | 로컬 다운/과부하 → 저가 클라우드(Qwen3.7-Flash 또는 GPT-5-nano, ~$0.5–1/일) ; **에스컬레이션 트리거**(동일 툴콜 N회, 스키마 오류 1회 재시도 후, 사망/HP 급락, 목표 무진행 K턴)에 걸리면 그 턴만 프론티어로 |
| **L3 반성·커리큘럼·스킬 저작**(분–시간, 수십/일) | **Claude Max 구독**(`claude -p` 또는 Agent SDK, 주간 한도 안) | 0 추가 | 한도 소진 시 API 키(Opus 5) 또는 다음 창까지 대기 |
| 하네스 진화(Phase 5) | Claude Code(구독) | 0 추가 | — |
| 증류 데이터 생성(§13.6) | 에스컬레이션 턴의 기록 + 필요 시 프론티어 배치 | 배치 −50% | — |

예상 총액: **월 $0–30**(로컬이 안정되면 $0–5). Phase 0–1 동안 하네스 검증용으로 강한 모델을 쓸 때만 일시적으로 더 든다(구독 안에서 처리 가능).

### 13.4 프로바이더 추상화

`anima_agent/llm/` 은 백엔드 세 개를 같은 인터페이스로 감싼다: **OpenAI 호환 chat+tools**(로컬 서버·Qwen·GPT-5-nano·Gemini·무료 티어 전부 이 API), **Anthropic SDK 1.x**(API 키 경로), **`claude -p` 러너**(구독 경로, v1 `mutate.py` 패턴). 공통 요구: 툴 정의를 **JSON 스키마 유니온으로 강제**(로컬은 llama.cpp `--json-schema`/LM Studio 문법 강제, vLLM `tool_choice=required` ; 클라우드는 strict tools), 접두사 캐시 확인(로컬 슬롯 히트 / `cache_read_input_tokens`), 매 호출 JSONL 기록(라우팅 결과 포함 — "어느 모델이 이 결정을 했나"가 귀속의 일부), 라우팅은 LiteLLM 또는 자체 200줄.

**소형 모델용 하네스 규칙**(§3.1 10번의 반전): 한 턴에 노출하는 툴 ≤ 8(단계별 게이트: 전투 중엔 전투 툴만) ; 접두사 ≤ 6k ; ≤14B는 thinking 끔 ; few-shot 예시 3–5개를 캐시 접두사에 ; 응답은 문법 강제 ; 스키마 오류 1회 재시도 후 에스컬레이션 ; 출력 유사도 기반 루프 감지 ; 양자화 하한 Q4_K_M(Q3 이하는 툴콜부터 깨진다) ; 툴 호출 95% 신뢰도가 8스텝이면 66%로 복리 붕괴하므로 **툴은 멱등·검증형**으로.

### 13.5 이 M5(24GB, GPU 10코어)에서의 후보와 bake-off

| 모델 | 구조 | Q4 메모리 | 근거 | 이 머신 |
|---|---|---|---|---|
| Qwen3.6-35B-A3B (2026-04) | MoE 3B 활성 | ~20GB | Terminal-Bench 51.5, Claw-Eval 68.7 ; Apache-2.0 | 전용 머신일 때만 |
| Gemma 4 26B-A4B (7월 리프레시) | MoE 3.8B 활성 | ~16GB | AgentFloor GPT-5 동률(집계), BFCL v4 89%(커뮤니티) | 전용 권장, 공유 시 빠듯 |
| GLM-4.7-Flash 30B-A3B | MoE | ~18GB | τ²-bench 79.5(급내 최고) ; MIT | 전용 |
| Nemotron 3.5 Lightning 30B-A3B (2026-08-11) | Mamba+MoE | ~18GB | "always-on 에이전트의 실행 계층" 표방 ; 벤치 미공개 | 전용, 검증 필요 |
| **Qwen3.5-9B** (2026-03) | 밀집 | ~5.5GB | BFCL-V4 66.1, TAU2 79.1 | **공유 머신 기본값, LoRA 베이스** |
| Ministral-3-8B / Granite 4.1 8B | 밀집 | ~5GB | Granite BFCL v3 68.3 | 대안 |

속도 추정(M5 Max 실측의 절반 가정 — 실측 필요): MoE 30B-A3B 디코드 ~25–30 tok/s, 3k 신규 토큰 프리필 5–10초 → 30–60초 케이던스에는 충분, 근접전엔 부족(L0가 맡는다는 §3 결정 재확인). 밀집 8–9B는 더 빠르다.

서빙 스택: **llama.cpp server** 또는 **LM Studio 0.4**(둘 다 문법 강제 JSON, 프롬프트 캐시 슬롯, OpenAI 호환, 동시 요청). **Ollama는 피한다**(기본 동시성 1, 5분 후 모델 언로드, Mindcraft 관리자 "현재 모델을 깨뜨린다").

**Bake-off(Phase 0에 편입, 2–3일)**: (1) 기록된 UO 관측 500개로 스키마 유효 툴콜 비율 — 문법 강제 on/off, Q4/Q8, thinking on/off ; (2) 200턴을 프론티어 모델 선택과 비교한 일치율 + "위험 행동"(저HP에 공격) 비율 ; (3) 10k 캐시 접두사 + 3k 신규의 TTFT, 동시 1 vs 3 캐릭터 ; (4) 모순 상태 주입 100턴 롤아웃에서 반복 호출·존재하지 않는 대상 참조·툴 오류 후 회복 ; (5) 접두사 6k vs 12k, 툴 5 vs 15에서 (1)–(2) 재측정 → 정확도가 유지되는 최소 구성 선택.

### 13.6 로컬에 맞는 자가개선: 증류 루프(루프 2b)

로컬 노선의 진짜 장점은 **모델 자체를 우리 데이터로 개선할 수 있다**는 것이다. L2가 에스컬레이션하거나 Phase 0–1에서 강한 모델이 플레이한 모든 턴은 이미 JSONL로 기록된다(§3.6). 2–5k 쌍(관측→툴콜, Agent-FLAN식 부정·회복 예시 포함)이 모이면 Qwen3.5-9B에 LoRA(r=16–64, 2–3 epoch)를 건다 — Mac MLX로 8B ≈ 14GB(이 머신에서 가능, 2–4× 느림) 또는 4090 대여 5시간 ≈ $2–4. 증거: IOA 증류가 Qwen2.5-7B의 τ-bench를 44.8→59.0, BFCL 42.6→56.5로 ; Agent Memory Distillation은 4–8B 학생이 BFCL v3 +11pp ; MineMA-8B ; Andy-4. 한계도 명확하다: **형식과 정책 사전분포는 고쳐지고, 계획 깊이는 안 고쳐진다**(Orak의 공간 추론 천장). 평가는 §6 벤치마크 그대로 ; 학습 데이터는 커널이 읽은 결과가 좋았던 날의 턴만.

### 13.7 계획 변경 요약
- §2 모델 행, §7, §11 갱신. Phase 0에 "프로바이더 추상화 + 로컬 스택 설치 + bake-off" 추가, 합격 실행은 강한 모델과 로컬 후보 **양쪽**으로.
- §3.1 10번("하네스를 줄여라")은 L3(프론티어)에만 적용 ; L2(소형)는 §13.4의 강한 하네스 규칙.
- 자가개선 루프에 **2b 증류** 추가(Phase 2 말부터 데이터 수집, Phase 3에서 첫 LoRA).
- 새 하드웨어 구매는 비용 근거로는 정당화되지 않는다(저가 클라우드 월 $15). 로컬 노선이 벤치마크에서 검증된 뒤, 다중 캐릭터·무제한 호출이 필요해질 때 재검토.

## 부록 — 참고

anima2: `docs/DESIGN.md`, `AUTONOMY-ROADMAP.md`, `AUDIT-2026-07-29.md`(§34 광부 동결, §41 LOS, §58 절벽, §63 가짜 실패, §64 로스터), `OBSERVATIONS.md`, `MONITORING.md`. v1: `anima/docs/FOUNDRY.md`, `foundry/HANDOFF.md`, `foundry/mutate.py`. Body: `anima-client/crates/anima-net/src/bin/agent.rs`, `anima-contract-json/src/lib.rs`(SCHEMA_VERSION 31).
문헌: Voyager 2305.16291 · DEPS 2302.01560 · JARVIS-1 2311.05997 · Optimus-1 2408.03615 · Mindcraft 2504.17950 · Cradle 2403.03186 · SIMA 2 2512.04797 · Generative Agents 2304.03442 · PIANO/Project Sid 2411.00114 · Code as Policies 2209.07753 · Inner Monologue 2207.05608 · Continual Harness 2605.09998 · DGM 2505.22954 · SICA 2504.15228 · Gemini Plays Pokémon(blog.jcz.dev) · Anthropic "Harnessing Claude's intelligence"(claude.com/blog) · Claude Agent SDK(code.claude.com/docs/en/agent-sdk) · memory tool `memory_20250818` · compaction `compact-2026-01-12`.
§13 근거: AgentFloor 2605.00334 · Continual Harness 2605.09998 · Orak 2506.03610 · IOA 증류 2602.12172 · Agent Memory Distillation 2608.07169 · Cluster-Route-Escalate 2606.27457 · Qwen3.6/Gemma 4/GLM-4.7-Flash/Nemotron 3.5 HF 모델 카드 · llama.cpp server README · LM Studio structured-output 문서 · Anthropic 도움말 "Use the Claude Agent SDK with your Claude plan" · OpenAI/Google/Alibaba/Mistral/OpenRouter 가격·한도 페이지(2026-08-25 확인).
