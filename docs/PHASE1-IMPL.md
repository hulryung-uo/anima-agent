# Phase 1 구현 명세 — "살아남고 벌기"

작성일 2026-08-25. Phase 0(PoC)이 끝났다 — 규칙 0줄로 LLM이 도구 11개만 가지고 은행 입금을
M 3/3, S 2/2, 그리고 `say` 를 뺀 팝업 경로 P 4/4 로 PASS 했다(`docs/RUNS.md`). 이 문서는
`docs/PLAN.md` §9 **Phase 1** 을 구현 가능한 명세로 옮긴 것이고, 형식·엄밀도는
`docs/POC-IMPL.md` 를 그대로 따른다: 확정 결함에 번호를 붙이고, 상수는 원본 `file:line` 을
인용하고, 도구는 표 하나에 스키마·활동·성공 문구·실패 문구까지 적고, 실행 전에 예측과 반증
분기를 등록한다.

합격선은 PLAN §6 의 **B1 "전사 하루"** 다: anima2 `run_warrior_village` 의 스테이징을 그대로
쓰고 브레인만 우리 에이전트로 갈아끼운 1200틱 하루에서, **`deaths=0` 이고 `banked>0` 인 날이
3연속**. 비교 대상은 anima2 의 최고 기록 **banked=2446 / kills=18 / deaths=0**
(`../anima2/docs/SWORD-WARRIOR.md:301-307`, `CLAUDE.md:50-60`).

PoC 와 달라지는 축은 셋이다.

1. **에피소드가 길어진다.** 은행 왕복 6턴이 아니라 1200틱을 계속 산다. 모델을 언제 깨우는지가
   설계이자 비용의 전부다(§2).
2. **코드가 처음으로 스스로 행동한다.** PoC 의 `BodyLoop.reflexes` 는 빈 리스트였다. Phase 1
   은 거기에 다섯 개를 넣고, 리플렉스가 진행 중인 도구를 끊는 프로토콜을 정의한다(§3).
3. **경계선을 명시적으로 긋는다.** 무엇이 규칙이고 무엇이 LLM 인가 — anima2 가 라이브에서
   데인 다섯 곳을 인용하며 각각 어느 쪽에 두는지 근거를 남긴다(§1.2).

---

## 0. 결론과 범위

**Phase 1 이 답하는 질문**

- 규칙 0줄의 LLM 이 1200틱 동안 **죽지 않고 벌 수 있는가.** 죽음은 L0 리플렉스가 막고, 돈은
  모델이 번다.
- 초 단위 결정을 LLM 에 맡기고 ms 단위 행동을 코드에 맡기는 PLAN §3.1-1 의 분업이 **전투에서도
  성립하는가.** PoC 는 전투 없는 왕복 하나로만 그것을 보였다.
- 하루에 **얼마가 드는가.** PoC 는 에피소드당 $0.05–0.11 이었다. 1200틱은 그것의 몇 배인가
  (§2.7).
- anima2 가 규칙으로 두었다가 데인 결정들을 LLM 으로 옮기면 **같은 사고가 안 나는가, 다른
  사고가 나는가.**

**Phase 1 이 답하지 않는 질문**

- 기억·반성·연속성(Phase 2). 하루가 끝나면 컨텍스트는 버린다. `memory/` 디렉터리도, L3 도 없다.
  하루하루가 독립 시행이고, 그것이 B1 을 3연속으로 요구하는 이유다.
- 스킬 저작(Phase 3), 콜드 스타트(B3, Phase 4), 로스터·마을(Phase 4).
- **로컬 모델**(PLAN §13). Phase 1 은 Opus 5 medium 하나로만 돌린다 — 하네스를 검증하는
  단계에서 모델을 변수로 두지 않는다. 다만 `ToolRunner.set_exposed`(`tools/runner.py:115-127`)
  로 도구를 단계별로 잠글 자리는 이미 있고, §4 는 그 그룹을 미리 정의한다.
- 스테이징 없는 삶. B1 은 GM 이 전사를 세워 주고 먹이를 채워 주는 **벤치마크**다. 사냥터·상점·
  힐러·먹이는 anima2 와 동일하게 주어진다. 다른 것은 브레인뿐이다 — 그것이 비교를 가능하게 하는
  유일한 조건이다.
- 새 벤치마크. B2/B4/B5 는 손대지 않는다.

**결론 2026-08-26 — B1 합격.** 라이브 5일 전부 `deaths=0`·`banked>0`, 그중 사전 등록 분류가
`model` 로 판정한 d2/d3/d5 가 3연속(§8.5 의 규칙대로 하네스 결함 날은 기록·재실행하되 연속을
끊지 않는다). 최고 **2309**(anima2 가 15일 튜닝해 얻은 2446 의 94%), 첫날 1561 로 anima2 의
첫 성공일 325 를 4.8배 넘겼다. 하루 $2.45–4.02 로 §8.5 의 수정 예측 $1–4 안, 웨이크는 5일
모두 2회. **라이브에서 발동한 리플렉스는 `stuck` 10회와 `survive` 1회뿐이고
`recover_death`/`cure`/`reconnect` 는 0회다** — B1 의 `deaths=0` 은 리플렉스만의 공이 아니라
이 픽스처가 생존을 거의 묻지 않았다는 뜻이기도 하다. 이 명세가 인용으로 물려받았다가 라이브에서
틀린 것으로 드러난 상수·전제 네 건(§8.4 의 `Mobile.TotalGold`, `village.py` 의 `hits>0` 먹이
계수, 로그아웃 뒤 `[Get`, `[WipeNPCs` 만 하는 와이프)은 전부 `docs/RUNS.md` 의 D4–D8 에 있다.

**범위 밖이지만 이 문서가 확정하는 것**: 브릿지 계약에 이미 있으나 우리가 안 쓰던 관측 키
(`war`, `combatant`, `recent_damage`, `buffs`)를 `contract.Observation` 에 올린다(§1.1 패치 8).
브릿지(러스트) 쪽 변경은 **없다** — 전부 이미 나가고 있다
(`../anima-client/crates/anima-contract-json/src/lib.rs:640-690`).

---

## 1. anima2 에서 가져오는 것 — 그리고 규칙 vs LLM 경계

### 1.1 이식 표

anima2 SHA `46b4b8f12130` 기준. "이식"은 상수·시퀀스·경계값을 그대로 옮긴다는 뜻이고,
`Skill`/`SkillContext`/`ctx.memory` 계층은 **가져오지 않는다** — 그 계층이 PLAN §1 이 진단한
"규칙/게이트 쌍"의 서식지다.

| 원본 `file:line` | 무엇 | 새 위치 | 규칙(코드) / LLM |
|---|---|---|---|
| `skills/survival.py:19,28-33` 붕대 graphic·해결/거부 cliloc | `0x0E21`, `{500967,500968,500969}` 해결, `500955` 거부, `1010060` 큐어 실패 | `body/reflexes.py::SurviveReflex` | **코드** |
| `skills/survival.py:43-57` 임계·예산 | `heal_below 0.40`, `heal_until 0.40`, `hostile_scan_range 6`, `flee_hostile_count 3`, `max_flee_steps 5`, `cursor_timeout 8`, `apply_timeout 50`, `hp_confirmation 3`, `cure_retry_cooldown 30` | 같은 곳 (전사값은 `warrior.py:90-91` 의 `heal_until 0.75`, `flee_hostile_count 1`) | **코드** |
| `skills/survival.py:158-231` 붕대 FSM (`cursor→applying→confirming`) | 커서 검증 `target_type==0 and cursor_flag==2`, `TargetObject(self)`, 해결 라인 후 HP 상승 확인 | `body/reflexes.py::BandageSequence` | **코드** |
| `skills/survival.py:280-319` `_away_direction` | 이상 방향에서 `(0,+1,-1,+2,-2,+3,-3,+4)` 로 부채꼴 탐색, mobile 점유 타일 제외 | 같은 곳 | **코드** |
| `skills/combat.py:11` `HOSTILE_NOTORIETY = {3,4,5,6}` | 공격 가능 노토리어티 | `obs/labels.py` (표시용) + `tools/v1.py::attack` (대상 검증) | **표시는 리포트, 선택은 LLM** |
| `skills/combat.py:30,38,44,54` | `engage_range 10`, `melee_reach 1`, `approach_stall_limit 6`, `approach_retry_ticks 30` | `body/activities.py::AttackActivity` | **코드**(접근 실행) |
| `skills/combat.py:75-107` `_approach` | 사거리 밖이면 `Walk(direction_toward)`, 정지 6틱이면 포기, 새 대상은 예산 리셋 | 같은 곳 | **코드** |
| `skills/hunt.py:167,172` | `LOOT_GRAPHICS`, `CORPSE_GRAPHIC 0x2006` | `anima2/constants.py` 로 승격, 도구는 필터 인자로 노출 | **필터 기본값은 코드, 무엇을 주울지는 LLM** |
| `skills/hunt.py:196,203,207,210,214` | `stall_limit 6`, `open_settle_ticks 3`, `open_attempts 2`, `loot_attempts 6`, `giveup_cooldown_ticks 30` | `body/activities.py::LootActivity` | **코드** |
| `skills/hunt.py` 시체 귀속 (`hunt_attacked` ∩ `corpse_of`) | "내가 때렸고 죽었다" | `body/sensed.py::SensedBody.attacked` + 리포트 `[corpses]` | **코드가 표시, 루팅 여부는 LLM** |
| `skills/recovery.py:40-42` | `CORPSE_GRAPHIC 0x2006`, `RESURRECTION_TITLE_CLILOC 1011022`, `RESURRECTION_CONTINUE_BUTTON 1` | `body/reflexes.py::RecoverDeathReflex` | **코드** |
| `skills/recovery.py:52-61` 타임아웃 | `corpse_find 15`, `route_stall 20`, `corpse_open_settle 3`, `item_verify 4`, `max_recovered_items 64`, `res_reentry 3`, `res_route_stall 8`, `res_route_attempts 32`, `corpse_route_attempts 32` | 같은 곳 | **코드** |
| `skills/recovery.py:122-136` | 죽은 첫 틱에 `WalkTo(현재 타일)` 로 이전 경로 폐기 | 같은 곳 | **코드** |
| `skills/recovery.py:141-149` | 부활 검프 판별(`1011022` 제목 + reply 1) → `GumpResponse(serial, gump_id, 1)` | 같은 곳 | **코드** |
| `skills/recovery.py:159-190` 재진입 | 힐러 2타일 안에서 3틱 대기 → 안 되면 ±6 로 나갔다 재진입, 3회 | 같은 곳 | **코드** |
| `skills/recovery.py:533-605` 루팅 2단계 | `PickUp` → `Drop(0xFFFF,0xFFFF,0,backpack)` → 정확 착지 **또는** 같은 graphic 합계 증가로 확인 | `LootActivity` 와 공유 | **코드** |
| `skills/recovery.py:607-638` 내 시체 판별 | `graphic==0x2006 and amount==사망시 body` + 사망 좌표 ≤1 + `corpse_of.killed==나` + (사망 전 장비 ∩ `corpse_equip`) 또는 (사망 전 가방 ∩ 내용물) | 같은 곳 | **코드** |
| `skills/warrior.py:164,171-196` | `WEAPON_LAYER 1`, 검 6종 graphic, `SWORD_RANK` | `anima2/constants.py` | **코드(표), 무엇을 낄지는 LLM** |
| `skills/warrior.py:199-290` `EquipWeapon` 2패킷 관용구 | `PickUp(1개)` → `Equip(serial, layer)`, 커서 중 `best` 재계산 금지 | `body/activities.py::EquipActivity` | **코드(실행)** |
| `skills/warrior.py:299-320` | 플레이트 6종 graphic → layer, `_MAX_EQUIP_TRIES 3` | `anima2/constants.py` + `EquipActivity` | **코드** |
| `skills/warrior.py:323-389` `EquipArmor` 의 "막힌 레이어 벗기기" | 비플레이트 의복이 레이어를 막으면 먼저 가방으로 | `EquipActivity` (도구 결과로 사유 보고) | **코드가 시도, 포기 후 판단은 LLM** |
| `skills/market.py:141-143` | `BUY 3006103` / `SELL 3006104` / `BANK 3006105` (+3,000,000 된 채로 도착) | `anima2/constants.py` (PoC 에서 이미 씀) | **코드** |
| `skills/market.py:149-150,330` | `SELL_REACH 2`, `BANK_REACH 2`, `BUY_REACH 2` | `tools/v1.py` 사거리 검사 | **코드** |
| `skills/market.py:176,179,193,270,280,284,289,298,334` | `MOBILE_SEARCH_RADIUS 4`, `FIND_MOBILE_TIMEOUT 10`, `OFFER_REOPEN_ATTEMPTS 4`, `ASK_RETRY 10`, `POPUP_TIMEOUT 50`, `SELL_CONFIRM_TIMEOUT 10`, `BANK_SETTLE_TICKS 3`, `BANK_DEPOSIT_ATTEMPTS 3`, `BUY_CONFIRM_TIMEOUT 10` | `body/activities.py::VendorActivity` | **코드** |
| `skills/market.py:193` 부분 재고 재롤 | BUY 창이 전체 재고의 ~15개 부분집합만 보이고, 다시 열면 부분집합이 바뀐다 | `VendorActivity` (자동 4회 재롤) | **코드** — 모델이 볼 수 없는 바디 결함이다 |
| `skills/market.py:212` `VENDOR_DRY_BACKOFF 180` | 재고 없는 상인에 다시 안 감 | **가져오지 않는다** | **LLM** — 도구가 "4번 열었는데 없었다"고 말하고, 다시 갈지는 모델이 정한다 |
| `skills/market.py::BankGold` FSM 전체 | 은행 왕복 | **가져오지 않는다** | **LLM** — PoC 가 `popup_select`+`pick_up`+`drop_into` 프리미티브로 5/5 PASS 했다. 합성 도구를 만들면 그 증거를 버리는 것이다 |
| `warrior_life.py:88-148` `decide_mode` | 칼→붕대→갑옷→업그레이드→은행→사냥 우선순위 | **가져오지 않는다** | **LLM** — Phase 1 의 핵심 실험이 이것이다 |
| `village.py:3367-3654` `run_warrior_village` 스테이징 절반 | 좌표·와이프·스탯·프로비넌스·상점 배치·먹이 감시 | `staging/warrior.py` (§8) | **하네스**(에이전트 밖) |
| `village.py:3179-3228` `ready_to_fight` | 무장 여부 + `Survive._HEAL_LATCH` | `staging/warrior.py` — 단 latch 는 **우리 리플렉스의** latch 를 읽는다 | **하네스** |
| `village.py:3239-3266,3269-3288,3315-3320` | `WARRIOR_KIT`, `warrior_leash`, `_VENDOR_GAP 12` / `_VENDOR_MIN_GAP 3` / `_PREY_GAP 2` | `staging/warrior.py` | **하네스** |
| `village.py:3323-3364` `stage_pinned_prey` | `[Add` → `find_mobile_near` → `[Set CantWalk true` → **읽어서 확인** → 안 되면 `[Delete` | `staging/warrior.py` | **하네스** |
| `uomap.py:439,454,476,540` | `land_flags`, `land_walkable`, `walkable_run`, `find_warrior_stand` | 벤더링 추가 | **하네스** |
| `life_runner.py:151-162` `enforce_gold_provenance` | 시작 골드 전량 `[Delete` | 벤더링 추가 | **하네스** |
| `docs/MONITORING.md` 어휘 | `NO PROGRESS` / `WEDGED WALK` / `NOTHING LANDS` / `FRAME OVERDUE` / `DIED` / `BACK ALIVE` / `!stalled` | `watchers/` (§5) | **코드가 감지, LLM 입력으로 들어감** |

**벤더링 패치 추가** (`scripts/sync_anima2.py`, POC-IMPL §3 의 7종에 이어서):

- **패치 8** — `contract.Observation` 에 `war: bool = False`, `combatant: int | None = None`,
  `recent_damage: list[DamageEvent] = []`, `buffs: list[BuffView] = []` 추가.
  `from_dict` 는 `d.get(...)`. 와이어에는 이미 다 나가고 있다
  (`lib.rs:650,669,671,683`). `DamageEvent = (seq:int, serial:int, amount:int)`,
  `BuffView` 는 `lib.rs::buff_json` 의 키를 그대로.
- **패치 9** — `uomap.py` 를 벤더링 목록에 추가(`land_flags`/`land_walkable`/`walkable_run`/
  `find_warrior_stand` 만 쓰고, `tiledata.mul` 경로는 `ANIMA_UO_DATA` 로 명시).
- **패치 10** — `live_common.wipe_area` 옆에 `life_runner.enforce_gold_provenance` 를
  `staging/` 로 발췌(원문 유지).
- **패치 11** — `mock_body.MockBody` 에 `war: bool`, `recent_damage: list`, `pending_target`
  세터를 노출(§7 의 `CombatMockBody` 가 서브클래스에서 쓴다).

`scripts/sync_anima2.py --check` 는 패치 8–11 도 검증한다.

### 1.2 경계 원칙과 anima2 가 데인 다섯 곳

원칙은 세 줄이다.

> **L0 리플렉스는 코드.** 사망·독·HP 급락·재접속·wedge. 모델 왕복(관측→호출→결과)이 최소
> 1.5–3초인데(PoC 실측: 샤드 `look` 511–819ms + 모델 지연), Ettin 한 대가 7–17 데미지고
> (`servuo/Scripts/Mobiles/Normal/Ettin.cs:22`) 스윙 간격이 초 단위다. 반응 속도가 결과를
> 바꾸는 결정은 LLM 이 물리적으로 늦다 — PLAN §7 의 정량 근거.
>
> **전투 '결정'은 LLM.** 싸울지/도망칠지/무엇을 노릴지/언제 은행에 갈지/무엇을 살지.
>
> **전투 '실행'은 차단형 도구.** 접근·공격 유지·붕대 끼워 넣기·상점 창 재롤. 도구는 자기
> 성공을 관측으로 판정하고 데드라인을 갖고 실패 사유를 문장으로 돌려준다(PLAN §3.4).

anima2 가 라이브에서 데인 다섯 곳을, 우리가 어느 쪽에 두는지와 함께.

**(a) §56 — 출혈 중 은행행.** `decide_mode` 가 `gold > bank_reserve` 를 26% HP·3마리 melee
에서도 그대로 답해서, 붕대 103개를 든 전사가 90틱 동안 hp 39→1 로 죽었다
(`AUDIT-2026-07-29.md:6707-6745`). anima2 의 수리는 `decide_mode` 맨 위에
`hits/hits_max < heal_below_fraction → ("hunt", None)` 을 넣는 것이었다 — **규칙에 임계값
사본을 하나 더 만든 것**이고, 그 사본이 리플렉스의 임계값과 갈라질 수 있다는 것이 PLAN §3.1-7
이 금지하는 "규칙/게이트 쌍"이다.

→ **우리는 규칙을 만들지 않는다.** `SurviveReflex` 가 `hp_frac < 0.40` 에서 **진행 중인
`walk_to(banker)` 를 끊고**(§3.3) 도구 결과를 `interrupted: survive took the body — hp
39/150, 3 hostiles within 6` 로 돌려준다. 임계값은 한 곳(리플렉스)에만 있고, 모델은 그 값을
몰라도 된다 — 결과가 사실로 도착한다. anima2 가 데인 구조 자체가 없어진다.

**(b) §60 — heal latch 와 그 사이의 죽은 띠.** 먹이 보충 게이트가 `hits/hits_max >= 0.75` 를
읽었는데 `Survive` 는 0.40 아래에서만 진입해서, 40–75% 구간(하루의 대부분)의 전사는 먹이를
못 받고 배회했다(`AUDIT:7013-7036`). 수리는 "분수를 읽지 말고 리플렉스의 **latch** 를
읽어라"였다.

→ **latch 는 리플렉스가 소유하고 밖으로 읽기 전용 필드로 노출한다**
(`SurviveReflex.healing: bool`). B1 하네스의 `ready_to_fight` 는 그 필드를 읽고, 리포트의
`[reflexes]` 줄도 같은 필드를 읽는다. 어디에도 분수 사본이 없다. anima2 의 교훈은 값이 아니라
**질문의 형태**였다 — "지금 치료 중인가"는 상태이지 계산이 아니다.

**(c) §64.6 — 부활 후 맨몸 붕대.** 전사가 시체에서 플레이트 6점을 회수해 **가방에 든 채로**
힐러 옆에서 붕대를 감다가 각각 8번 죽었다. `Survive` 가 `EquipWeapon`/`EquipArmor` 위에
있어서, HP 가 낮고 적이 가까운 한 장비 리플렉스는 영원히 차례가 오지 않았다
(`AUDIT:7682-7716`). 수리는 `dress_before_survive` — 장비를 `Survive` 위로.

→ **`RecoverDeathReflex` 가 재장착까지 소유한다.** 사망→힐러→부활→시체 회수→**재장착**이
하나의 리플렉스이고, 그 리플렉스는 `SurviveReflex` 보다 **위**다(§3.2 우선순위 표). 근거:
(1) 유령인 동안 모델은 어차피 행동할 수 없다 — 결정할 것이 없다. (2) 죽기 전에 입고 있던 것을
다시 입는 것은 결정이 아니라 **상태 복원**이다. 그 장비 조합은 모델이 이미 골랐다.
(3) anima2 가 죽은 정확한 창이 여기다. 재장착이 끝난 뒤에야 모델이 깨어나고, 회수하지 못한
것이 있으면 리포트가 말한다.

**(d) §64.2 — 접근 예산이 평생 상한이었다.** `Combat._approach` 의 stall 카운터가 "도착하거나
움직여야" 리셋되는데 둘 다 못 하는 전사는 **막힌 6걸음으로 하루가 끝났다**. 같은 모양이
`max_flee_steps`(§55.3)와 먹이 배치(§61)에서도 나와서, 같은 프로필에서 세 번째였다
(`AUDIT:7563-7586`). 수리는 쿨다운 30틱 + "새 대상은 새 접근".

→ **예산은 그대로 가져오되, 리셋은 구조가 준다.** `attack` 은 **도구 호출 하나**이고 예산은
호출 안에서만 산다. 예산이 다 되면 도구가 `blocked: cannot close on 0x… — 4 tiles away,
next step NE → (2589,406) is blocked; I swung 6 times from here` 로 **돌아온다**. 그 다음
결정은 모델의 것이다. "평생 상한" 클래스가 구조적으로 불가능해진다 — 도구가 반환하는 것이 곧
리셋이다. `approach_retry_ticks 30` 은 한 호출 안에서 재시도 간격으로만 남는다.

**(e) §59 — `Attack` 만 발행.** 서버는 플레이어를 사거리로 옮겨 주지 않는다. `Combat` 은 검을
휘두르는 패킷만 831틱 연속 보냈고, 먹이가 인접 스폰이었기 때문에 그 버그가 15일 동안 안 보였다
(`AUDIT:6961-6982`).

→ **접근은 도구가 한다.** `attack(serial)` 은 war mode 를 켜고, `melee_reach = 1` 까지
걸어가고, 그다음에 `Attack` 을 유지한다. 이것은 실행이지 결정이 아니다. 모델에게 "먼저
걸어가서 때려라"를 프롬프트로 가르치는 것은 PLAN §3.1-10 이 금지한 절차 열거이고, 무엇보다
**타이밍이 초 단위**라 늦다.

**경계에서 내린 결정 요약**

| 결정 | 어디 | 근거 |
|---|---|---|
| 저HP 은행행 금지 규칙을 **만들지 않는다** | 리플렉스가 도구를 끊고 사실로 알린다 | §56 의 병은 규칙/리플렉스 임계값 사본 두 개 |
| 부활 후 **재장착까지 코드** | `RecoverDeathReflex` > `SurviveReflex` | §64.6, 유령은 결정할 것이 없다 |
| 은행 왕복은 **합성 도구로 만들지 않는다** | `popup_select`+`pick_up`+`drop_into` 유지 | PoC 5/5 + P 4/4 가 이미 증거 |
| 상점 창 부분재고 재롤은 **코드** | `VendorActivity` 4회 자동 | 모델이 볼 수 없는 바디 결함(`market.py:193`) |
| 상인 dry 백오프는 **LLM** | 도구가 사실만 보고 | 세계 사실이지 반사가 아니다; `VENDOR_DRY_BACKOFF` 는 안 가져온다 |
| 접근·공격 유지는 **코드**, 대상 선택은 **LLM** | `AttackActivity` | §59(서버가 안 걸어 준다) + PLAN §8(전투 중 LLM 지연) |

### 1.3 ServUO 재확인 — anima2 가 인용을 틀린 곳 하나

anima2 는 여러 문서에서 붕대 slip 을 **`toHeal -= toHeal * m_Slips * 0.35`** 로 인용하고,
거기서 "melee 안에서 붕대는 위험한 게 아니라 **무효**"라는 결론을 끌어낸다
(`skills/warrior.py:67-80`, `docs/SWORD-WARRIOR.md`, `AUDIT §64.6`).

원본을 읽으면 그 식은 **AOS 분기**다:

```
servuo/Scripts/Items/Resource/Bandage.cs:529-536
    if (Core.AOS) { toHeal -= toHeal * m_Slips * 0.35; }
    else          { toHeal -= m_Slips * 4; }
```

이 샤드는 `Config/Expansion.cfg:15 CurrentExpansion=T2A` → `Core.AOS == false` 다. 따라서
실제 페널티는 **slip 당 4 HP 정액**이다. 같은 파일에서 비-AOS 자가치료량은

```
Bandage.cs:517-522   min = anatomy/5 + healing/5 + 3      // 100/100 → 43
                     max = anatomy/5 + healing/2 + 10     //         → 80
```

이고, `PlayerMobile.cs:3565-3580` 의 `disruptThreshold` 가 비-AOS 에서 **0** 인 것은
anima2 말대로 맞다(모든 피해가 slip 을 만든다). 그리고 자가치료 시전 시간은
`Bandage.cs:726-736` 비-AOS 분기 `seconds = 9.4 + 0.6*((120 - dex)/10)` → Dex 125 에서
**9.1초**(anima2 가 여러 곳에서 쓴 "약 16초"가 아니다).

**결론이 뒤집히지는 않지만 수치는 뒤집힌다.** 9.1초 동안 Ettin 한 마리에게 4–5대 맞으면
slip 4–5 → 치료량 43–80 에서 16–20 을 뺀 23–60 이 들어오고, 같은 시간에 들어온 피해는 28–85
다. 즉 melee 안 치료는 **무효가 아니라 순손실**이고, 마리가 늘수록 손실이 커진다. 후퇴하는
`flee_hostile_count = 1` 은 여전히 옳지만 근거는 "0.35 지수 붕괴"가 아니라 "9.1초 동안 맞는
피해"다. §7 의 mock 은 **정액 4** 를 구현하고, 시스템 프롬프트(§9)는 배수 대신
"맞을 때마다 치료량이 줄고, 9초쯤 걸린다"고만 말한다.

Ettin 실제 값도 여기서 확정한다 — mock 과 예측의 기준:
`hits 82–99`, `damage 7–17`, `Wrestling 50–60`, `Tactics 50–70`
(`Ettin.cs:16-34`); 전리품은 `AddLoot(Meager) + AddLoot(Average)` = `5d10+25` + `10d10+50`
= **90–225 골드**(평균 ~157) (`Ettin.cs:70-72`, `LootPack.cs:424-441`, T2A 라 `Old*` 분기).
anima2 최고일 18킬 × ~157 ≈ 2,826 이 `banked 2446` + 손실과 맞아떨어진다 — 벤치마크 상한을
가늠하는 데 이 산수를 쓴다.

---

## 2. 에피소드 모델 — 1200틱을 사는 법

### 2.1 하루의 시계

anima2 의 하루는 `for _ in range(ticks)` 안의 `agent.tick()` 이고, 한 틱은 `observe()` 하나다
(`village.py:1269-1274,1435`). 샤드 pump 는 400ms 이므로 1200틱 ≈ **8분 하한**, 액션 왕복까지
치면 실측 10–15분이다.

우리 시계는 **`BodyLoop.ticks`** 다(`body/loop.py:161`). 이미 매 틱 `observe()` 를 하고 있고,
유휴에도 돈다. 그래서:

```python
# controller/day.py
DAY_TICKS = 1200                      # anima2 의 하루와 같은 단위
class DayClock:
    def elapsed(self) -> int: return loop.ticks - self.t0
    def over(self) -> bool:   return self.elapsed() >= DAY_TICKS
```

**틱을 시계로 쓰고 벽시계를 쓰지 않는 이유**: 우리 루프는 모델을 기다리며 계속 observe 하므로,
같은 1200틱 안에서 모델이 느리면 **행동 기회가 줄 뿐** 하루의 길이는 anima2 와 같다. 벽시계를
기준으로 하면 느린 모델이 더 긴 하루를 받아 비교가 깨진다. 벽시계는 **안전망으로만** 둔다:
`wall_s = 3600`(1시간)을 넘으면 `stop="wall_clock"` — 정상 하루의 4배다.

### 2.2 웨이크업 이벤트 — 케이던스가 곧 비용

PLAN §3.2: "타이머가 아니라 이벤트가 케이던스를 정한다 — 비용의 최대 레버."

POC-IMPL §4 는 `BodyLoop.events: queue.Queue[Event]` 를 "Phase 1 용 자리"로 적었지만
**구현에는 들어가지 않았다** — 실제 `BodyLoop` 에는 `reflexes` 리스트만 남아 있고 이벤트 큐는
없다(`body/loop.py:64-90` 의 `__init__`). 그러므로 P1-B 는 그것을 **새로 만든다**:
`BodyLoop.events: queue.Queue[Event]`, `Event = (kind, tick, data)`, 무제한이 아니라
`maxsize=256` 에 드롭 시 카운터 증가(하루짜리 실행에서 소비자가 늦으면 메모리가 아니라 숫자가
남아야 한다).

**소비자가 하나가 아니다.** 컨트롤러 스레드가 웨이크를 위해 이벤트를 읽고, `wait_for_event`
도구(§4)도 같은 이벤트를 기다린다. 하나의 `Queue` 를 둘이 읽으면 **서로의 이벤트를 훔친다** —
POC-IMPL §D6 이 저널 델타에서 이미 한 번 만난 문제다. 그래서 큐가 아니라 **팬아웃**이다:
`BodyLoop.publish(event)` 가 등록된 모든 구독 큐에 복사해 넣고, `loop.subscribe() -> Queue`
가 구독을 연다. 컨트롤러가 하나, `WaitForEventActivity` 가 살아 있는 동안 하나.

| 이벤트 | 발생 조건 (관측 출처) | 합치기 |
|---|---|---|
| `tool_done` | 모델의 도구가 끝남 | — (동기 반환, 큐를 안 씀) |
| `damage` | `recent_damage` 에 우리 대상 `seq` 신규, **또는** `player.hits` 하락 | 200ms 창에서 합계 1건 |
| `hp_floor` | `hits/hits_max` 가 0.40 아래로 **최초** 교차 | 리플렉스 발화와 같이 1건 |
| `death` / `alive` | `player.dead` 상승/하강 엣지 | 합치지 않음 |
| `reflex_taken` / `reflex_released` | 리플렉스가 바디를 잡음/놓음 | 합치지 않음 |
| `journal` | 화이트리스트에 걸린 저널 줄 — 내 이름 포함, `Bank container has`, 상인 응답, 사망/부활 cliloc, 스킬 상승 | 웨이크당 최대 12줄 |
| `corpse` | `corpse_of` 에 `killed ∈ sensed.attacked` 인 링크 신규 | 합치지 않음 (킬 = 결정 지점) |
| `watcher` | §5 의 알람 | 알람당 1건, 알람 자체가 스로틀됨 |
| `idle` | 마지막 웨이크 이후 `IDLE_WAKE_TICKS` (기본 **112틱 ≈ 45초**) 동안 위 어느 것도 없음 | — |
| `day_over` | `DayClock.over()` | 마지막 웨이크(종료 안내), 모델 응답은 안 기다림 |

`IDLE_WAKE_TICKS = 112` 의 근거: PLAN §7 은 이벤트 구동 평균 30–60초를 비용 모델의 기준으로
쓴다. 45초는 그 한가운데이고, "먹이가 없어서 아무 일도 안 일어나는" 정지 상태에서 모델이
하루를 통째로 놓치지 않을 만큼 짧다(먹이 보충 주기가 3초이므로 45초면 여러 번 채워졌다).
`wait_for_event` 도구(§4)로 모델이 명시적으로 더 오래 잘 수 있다.

**이벤트→웨이크 메시지.** 웨이크는 `client.query(text)` 한 번이고 `text` 는:

```
[woke] damage: 15 from 0x40001234 (ettin) · your hp 96/150
{현재 상황 리포트 — §6, report_fn 이 렌더한 그것}
```

리포트를 웨이크에 붙이는 이유는 하나뿐이다: 모델이 도구를 부르기 전에는 관측이 도착할 경로가
없다. 그리고 반드시 **같은 `report_fn`** 을 쓴다 — 저널 커서를 전진시키는 곳이 한 군데여야
한다(`tools/v0.py:70-93`).

### 2.3 한 세션, 반복 `query`

PoC 백엔드는 `query(goal)` 한 번 → `receive_response()` 한 번이었다
(`llm/claude_sdk.py:213-217`). Phase 1 은 같은 `ClaudeSDKClient` 세션 안에서 그것을 반복한다.
`ClaudeSDKClient.query(prompt, session_id="default")` 는 대화를 **이어 붙인다**
(`.venv/.../claude_agent_sdk/client.py:248-277` — user 메시지 한 줄을 전송할 뿐이다).

```python
# llm/claude_sdk.py :: ClaudeSdkBackend.run_day
async with ClaudeSDKClient(options=options) as client:
    await client.query(opening)                      # 목표 + 첫 리포트
    while not day.over():
        with anyio.move_on_after(RESPONSE_S) as cs:  # 한 응답의 상한(기본 300s)
            async for m in client.receive_response():
                state.record(m)                      # ResultMessage 에서 종료
        if cs.cancelled_caught:
            runner.loop.cancel("response_timeout")
            with anyio.move_on_after(INTERRUPT_S): await client.interrupt()
            drain()
        ev = await events.next(day)                  # §2.2 — day_over 도 이벤트다
        if ev.kind == "day_over": break
        await client.query(render_wake(ev, report_fn(loop.snapshot())))
    final = judge(loop.snapshot().obs)
```

- **응답 하나 = 모델 호출 여러 번**(툴콜 연쇄). PoC 정의(`turn = 서로 다른
  `AssistantMessage.message_id`)를 그대로 유지하고, 새로 `wake` 를 센다. `turns.jsonl` 행에
  `wake_idx` 를 추가한다.
- `receive_response()` 는 `ResultMessage` 에서 끝난다. `max_turns`/`max_budget_usd` 로
  끝난 응답이면 `ResultMessage.subtype` 이 말해 준다 — 그때는 **하루를 끝내지 않고** 다음
  웨이크로 계속 간다(§2.6).
- **응답 타임아웃 `RESPONSE_S = 300`**: 한 응답이 5분을 넘으면 도구가 끼어 있는 것이고,
  루프를 취소하고 인터럽트한 뒤 다음 웨이크로 넘어간다. PoC 의 에피소드 벽시계와 같은 기계
  (`anyio.move_on_after` + `loop.cancel` + `client.interrupt()` + 드레인)를 응답 단위로 쓴다.
- **`Backend` 프로토콜과 `EpisodeResult` 를 넓힌다.** 지금은 `run_episode(...)` 하나뿐이고
  (`llm/backend.py`), `stop` Literal 에 하루의 정상 종료가 없다. Phase 1 은 `run_day(...)` 를
  더하고 `stop` 에 **`"day_over"`** 를 추가한다. `run_episode` 는 그대로 둔다 — PoC 의 M/S/P 를
  재실행할 수 있어야 회귀를 안다.
- **`Scenario` 도 넓힌다.** `scenarios/base.py` 의 `Scenario` 는 `max_turns`/`wall_s` 만 갖는다.
  하루에는 `day_ticks`(1200), `judge`(=`bank_deposit_min`), `expected_gold`(=50, 시드) 가
  필요하다 — `day_ticks: int | None = None` 필드를 더하고 `None` 이면 PoC 의 에피소드 모드다.
- 세션은 하루 하나. `session_id` 도 하나. 재접속(`ReconnectReflex`)이 바디를 갈아도 **모델
  세션은 유지한다** — 브릿지 재시작은 세계의 사건이지 대화의 사건이 아니고, 그것을 리포트가
  말한다.

### 2.4 리플렉스 인터럽트 프로토콜

PoC 의 seam 은 `reflex(sensed, activity) -> Outcome | None` 이었고 **활동을 끝낼 수만 있고
스스로 행동할 수는 없었다**(`body/loop.py:178-186`). Phase 1 은 이렇게 바꾼다.

```python
# body/protocols.py (추가)
class Reflex(Protocol):
    name: str
    priority: int                                    # 클수록 위
    def check(self, sensed) -> str | None: ...       # None=조용 / str=발화 사유
    def make_activity(self, sensed) -> Activity: ... # 리플렉스가 직접 할 일
    def released(self, sensed) -> bool: ...          # 해제 조건
    @property
    def state(self) -> dict: ...                     # 리포트가 읽는 읽기 전용 상태
```

`BodyLoop` 의 틱은 이렇게 된다(현재 `_tick` 을 대체):

```
observe
  → 활성 리플렉스가 있으면: released()? → 놓고 reflex_released 이벤트
                            아니면 그 리플렉스의 activity.step
  → 없으면: priority 내림차순으로 check()
       발화 → (모델 활동이 진행 중이면) Outcome("interrupted", f"{name}: {reason}") 로 해소
            → 리플렉스 activity 설치, reflex_taken 이벤트
  → 아무 리플렉스도 없으면: 기존대로 모델 activity.step
```

규칙 넷:

1. **인터럽트는 즉시, 한 번.** 진행 중이던 도구는 `interrupted` 로 **반환**된다. 모델은 그
   결과와 리포트를 받는다. 리플렉스가 끝날 때까지 도구가 매달려 있지 않는다.
2. **리플렉스가 바디를 쥔 동안 들어온 `submit` 은 큐에 서서 기다린다.** 거절하지 않는다 —
   거절하면 모델이 턴을 태워 재시도한다. 대기는 그 도구 자신의 `deadline_ticks` 로 제한되고,
   만료하면 `interrupted: {reflex} held the body for {n}s ({무엇을 하는 중})` 를 돌려준다.
   큐 깊이는 1 (`ToolRunner` 가 이미 dispatch 를 직렬화한다, `tools/runner.py:129,145`).
3. **더 높은 우선순위가 낮은 것을 선점한다.** 사망은 치료를 선점한다. 같은 우선순위끼리는
   먼저 잡은 쪽이 유지한다(플래핑 금지).
4. **리플렉스는 모델이 끌 수 없다.** 그런 도구를 만들지 않는다(PLAN §3.1-8 의 "평가기는
   에이전트가 못 건드린다"의 안전 버전).

`Activity` 계약은 그대로다 — `start/step/finish/on_timeout`(`body/loop.py:22-33`). 리플렉스
활동도 같은 계약을 쓰므로 `activities.py` 를 재사용한다.

### 2.5 컨텍스트 증가와 컴팩션

한 도구 결과 = `Outcome.text` + 실행 중 저널 + **리포트 전문**. PoC 리포트는 실측 ~1.5–2.5KB
였고, v2 는 전투 줄이 붙어 ~2.5–4KB (≈ 600–1,000 토큰)다. 웨이크 메시지도 리포트를 하나 싣는다.

하루 툴콜을 100회로 잡으면 대화는 `프리픽스(시스템 + 도구 19개 스키마 ≈ 4–5k) + 100 × ~1.1k`
≈ **115k 토큰**으로 끝난다. 200회면 225k — Opus 5 의 창을 넘거나 자동 컴팩션에 걸린다.

세 가지 레버, 이 순서로:

1. **리포트를 작게 유지한다.** §6 의 캡(mobile 8 / ground 10 / 컨테이너 12 / 저널 12 /
   시체 6 / 위협 6)을 지키고, 델타 표기(`+`/`-`)를 확장한다. **측정 가능한 완료 기준**:
   전투가 한창인 픽스처에서 리포트가 4,500자를 넘지 않는다(§10 테스트).
2. **웨이크를 아낀다.** §2.2 의 합치기 규칙, `IDLE_WAKE_TICKS`, `wait_for_event` 도구.
3. **컴팩션은 SDK 에 맡기되 관측한다.** SDK 는 세션 자동 컴팩션을 갖고 있고
   (`ContextUsageResponse.isAutoCompactEnabled`, `autoCompactThreshold` —
   `claude_agent_sdk/types.py:760-820`), `ClaudeSDKClient.get_context_usage()`
   (`client.py:471`)로 매 웨이크마다 `totalTokens`/`percentage` 를 읽어 `turns.jsonl` 에
   적는다. **컴팩션이 일어나면 다음 웨이크 메시지에 목표를 다시 싣는다**(PLAN §3.6:
   "컴팩션 시 goals 재주입"). 감지 방법: `percentage` 가 직전 웨이크 대비 급락.

Anthropic API 의 `clear_tool_uses` context editing 은 Agent SDK 경로에 노출돼 있지 않다.
그것이 필요해지면 `llm/openai_compat.py`/Anthropic 직결 백엔드로 가는 것이 Phase 2 의 일이고,
Phase 1 은 위 세 레버로 버틴다. 버티지 못하면 그것이 §12 의 리스크 R3 이고 측정으로 드러난다.

### 2.6 `max_turns` 의 의미 — 미확정, 측정 항목

SDK 는 `max_turns` 를 프로세스 시작 시 `--max-turns` CLI 인자로 **한 번** 넘긴다
(`_internal/transport/subprocess_cli.py:600-601`). 그것이 **`query()` 하나당** 에이전트
루프를 제한하는지 **세션 누적**인지는 문서에 없다(`types.py:2015-2018` 은 "쿼리가 멈추기 전
최대 대화 턴 수"라고만 한다). PoC 는 `query` 를 한 번만 해서 이 질문이 생기지 않았다.

**결정: 의존하지 않는다.** `max_turns = 10_000` 으로 두고(폭주 방지 상한일 뿐), 하루를 끝내는
것은 `DayClock` 과 `wall_s` 와 예산 감시기(§5)다. 그리고 이것을 **P1-E 의 완료 기준으로
측정한다**: mock 으로 `max_turns=2` 세션에서 `query` 를 세 번 하고, 두 번째/세 번째 응답이
`error_max_turns` 로 즉시 끝나는지(누적) 아니면 정상 진행하는지(쿼리당)를 확인해 RUNS.md 에
문장으로 적는다. `max_budget_usd` 도 같은 질문을 갖는데, 이쪽은 **누적이길 바라는** 쪽이므로
하루 상한(`$10`)으로 설정하고 `error_max_budget_usd` 를 종료 사유로 받는다.

### 2.7 하루 비용 추정

**앵커(PoC 실측, `docs/RUNS.md`)**: 6–7턴 에피소드가 `cache_read` 24k–40k, `cache_create`
2.5k–7.4k, `output` 470–560, 비용 **$0.052–0.106**. `cache_read` 는 턴마다의 컨텍스트 크기
누적합이다.

**외삽 모델** (Opus 5: input $5/M, cache write $6.25/M, cache read $0.50/M, output $25/M):

- 프리픽스 `P` ≈ 5k(시스템 + 도구 19개 스키마), 웨이크/툴콜당 증분 `d` ≈ 1.1k, 모델 호출 `N`.
- cache read ≈ `Σ(P + k·d) = N·P + d·N²/2`
- cache write ≈ `N·d·1.25`
- output ≈ `N × 200`

| 하루 모델 호출 `N` | cache read | cache write | output | **하루 비용** |
|---|---|---|---|---|
| 50 | 1.6M | 69k | 10k | **$1.3** |
| 100 | 6.0M | 138k | 20k | **$4.1** |
| 150 (컴팩션 1회 가정) | 9.5M | 206k | 30k | **$6.3** |
| 200 (컴팩션 2회 가정) | 13M | 275k | 40k | **$8.6** |

**예측: 하루 $2–8, 3연속 하루 + 재실행 여유를 포함해 Phase 1 전체 $30–80.** 근거가 되는
`N` 의 예상치: anima2 최고일이 18킬 + 16 은행 왕복이었으니 결정 지점(교전 시작, 이탈, 루팅,
은행행, 구매)이 그 정도 규모이고, 웨이크당 툴콜 1–3 을 곱하면 `N ≈ 80–160`.

**이것을 예산 감시기가 실시간으로 지킨다**(§5): `ResultMessage.total_cost_usd` 누적이
`$6` 을 넘으면 `IDLE_WAKE_TICKS` 를 2배로, `$8` 을 넘으면 `wait_for_event` 이외의 웨이크를
`damage`/`death`/`day_over` 로 축소, `$10` 에서 하루 종료(`stop="budget"`). 세 문턱 전부
`meta.json` 에 기록한다. PLAN §13 이 말한 대로 이 가격은 **로컬 모델이 정당화되는 수치**이고,
Phase 1 이 그 수치를 실측으로 확정하는 것이 부수 산출물이다.

---

## 3. BodyLoop 리플렉스 슬롯

### 3.1 우선순위

| # | 리플렉스 | priority | 관측 조건 | 해제 조건 |
|---|---|---|---|---|
| 1 | `ReconnectReflex` | 100 | `body.connected == False` 또는 `body.restart_count` 상승 | 연결됨 + 연속 2회 깨끗한 observe |
| 2 | `RecoverDeathReflex` | 90 | `player.dead` 또는 회수 단계 진행 중 | 재장착까지 끝남, 또는 시체 포기 |
| 3 | `CureReflex` | 80 | `player.poisoned` and Healing≥60 and Anatomy≥60 and 쿨다운 0 | 독 풀림, 또는 큐어 실패 → 쿨다운 30틱 |
| 4 | `SurviveReflex` | 70 | `hits/hits_max < 0.40` (latch 걸리면 `< 0.75` 까지) | latch 해제(0.75 도달), 또는 붕대 없음+도주 예산 소진 |
| 5 | `StuckReflex` | 60 | 도구가 walk 를 발행했는데 위치가 `WEDGE_TICKS` 동안 불변 | 위치 변화 |

우선순위 값이 anima2 의 플래너 순서를 뒤집는 곳은 **하나**다: `RecoverDeath` > `Survive`
(§1.2(c), `dress_before_survive` 의 우리 판). anima2 는 `Survive` 가 위였고 그것이 §64.6 이다.

### 3.2 각 리플렉스

**`ReconnectReflex`** (신규 — anima2 는 `ResilientIpcBody` 안에 감춰 두었다)

- 관측: `SensedBody` 가 매 observe 에서 `body.connected` 와 `getattr(body,"restart_count",0)`
  를 본다. `ResilientIpcBody` 는 스스로 재접속하므로 이 리플렉스가 재접속을 하지는 않는다.
- 행동: 재접속 이후의 **감각 상태를 무효화한다** — `held=None`(커서는 서버가 비웠다),
  `bank.closed_reason="reconnected"`, `popup=None`, `recent_damage` seq 커서 리셋,
  `names` 는 유지(이름은 세계 사실). 그다음 2회 observe.
- 해제 후 이벤트 `reflex_released` 로 모델을 깨우고, 리포트 `[reflexes]` 에
  `reconnected — your cursor is empty and the bank box is closed` 를 남긴다.
- 근거: PoC 판정 체크리스트 (e)가 "브릿지 재시작이 있으면 fixture/transport 로 분류"라고
  못박아 두었는데(`docs/RUNS.md:50-68`), 하루짜리 실행에서는 재시작이 나도 **하루를 계속
  살아야 한다**. 감각 상태를 안 지우면 모델이 없는 커서에 대고 `drop_into` 를 한다.

**`RecoverDeathReflex`** (`skills/recovery.py` 이식 + 재장착)

단계 기계. 상수는 전부 `recovery.py:52-61` 원문.

| 단계 | 행동 | 다음 |
|---|---|---|
| `stop` | `WalkTo(현재 타일)` — 사망 전 경로 폐기 (`recovery.py:130-136`) | `cursor` |
| `cursor` | `pending_target` 있으면 `TargetCancel()` (`:138-139`) | `gump` |
| `gump` | `1011022` 제목 + reply 1 인 검프 있으면 `GumpResponse(serial, gump_id, 1)` (`:141-149`) | `alive?` |
| `walk_res` | 힐러로 `WalkTo`; 정지 8틱마다 재발행, 최대 32회; 2타일 안에서 3틱 대기 후에도 검프가 없으면 ±6 로 나갔다 재진입(최대 3회) (`:159-190`, `:325-353`) | `gump` |
| `alive` | `player.dead == False` | `find_corpse` |
| `find_corpse` | `_own_corpse_candidates` (`:607-638`) — graphic `0x2006`, `amount == 사망시 body`, 사망 좌표 ≤1, `corpse_of.killed == 나`, 그리고 (사망 전 장비 ∩ `corpse_equip`) 또는 (사망 전 가방 ∩ 내용물). 후보 2개 이상 = 포기 | `walk_corpse` |
| `walk_corpse` | 2타일 밖이면 `WalkTo(시체)`; `route_stall 20`, `attempts 32` | `open` |
| `open` | `Use(corpse)` → `corpse_open_settle 3`틱 | `loot` |
| `loot` | 내용물 하나씩 `PickUp` → `Drop(0xFFFF,0xFFFF,0,backpack)` → `item_verify 4`틱 안에 정확 착지 또는 같은 graphic 합계 증가 (`:533-605`). 최대 `max_recovered_items 64` | `redress` |
| **`redress`** | **회수한 무기·방어구를 다시 입는다** — `EquipActivity` 를 무기 1점(최고 `SWORD_RANK`) + 플레이트 6점에 대해 순차 실행. 레이어가 막혔으면 막은 의복을 가방으로 옮기고 재시도, 조각당 `_MAX_EQUIP_TRIES 3` (`warrior.py:323-389`) | 해제 |

- 사망 시점에 `SensedBody` 가 기록해야 하는 것(anima2 는 `ctx.memory` 에 두었다):
  `death_last_alive_pos`, `death_last_alive_body`, `death_last_equipped`(worn 시리얼 집합),
  `death_last_pack_owned`(가방 내용 시리얼 집합). **살아 있는 매 observe 에서 갱신**해 둔다 —
  죽은 뒤에는 관측이 이미 비어 있다.
- 시체를 못 찾으면(`corpse_find 15`틱) **성공으로 종료**한다 — 이미 썩었거나 young 자동회수는
  정상적인 무-시체 결말이고, 여기서 데드락을 걸면 하루가 끝난다(`recovery.py:468-471`).
- 해제 시 이벤트에 요약을 싣는다: `recovered 6 of 7 items; PlateHelm not found; wielding
  0x… katana`. 모델이 다음에 무엇을 사야 하는지는 여기서 나온다.

**`CureReflex`** (`survival.py` 의 독 경로 분리)

- 조건: `player.poisoned` and `skills[Healing].value ≥ 60` and `skills[Anatomy].value ≥ 60`
  (`survival.py:20-22,260-266`) and 쿨다운 0.
- 행동: `SurviveReflex` 와 같은 붕대 시퀀스(아래). `1010060`/"failed to cure" 를 보면
  중단하고 **쿨다운 30틱**(`survival.py:57,362-367`).
- `SurviveReflex` 보다 위인 이유: 독은 치료 중에도 계속 깎고, 독을 안 푼 채로 HP 만 올리는 것은
  붕대 낭비다. anima2 는 둘을 한 스킬 안에 두었지만 우선순위가 아니라 `_usable_bandage` 의
  분기로 처리해서, 쿨다운 중에는 **상처 치료까지 같이 막혔다**(`survival.py:335-341`). 분리하면
  그 결합이 없어진다.

**`SurviveReflex`** (`survival.py` + `warrior.py:50-91`)

- 임계: `heal_below = 0.40`, `heal_until = 0.75`(전사), `hostile_scan_range = 6`,
  `flee_hostile_count = 1`(전사), `max_flee_steps = 5`.
- 발화 후 순서:
  1. **적대(`notoriety ∈ {3,4,5,6}`, `combat.py:11`)가 6타일 안에 1마리 이상이면 먼저
     도주** — `_away_direction`(`survival.py:280-319`)으로 최대 5걸음. 근거는 §1.3: 9.1초짜리
     붕대가 맞는 만큼 손해를 본다.
  2. 붕대(`0x0E21`)가 가방에 있으면 시퀀스: `Use(bandage)` → 커서(`target_type==0 and
     cursor_flag==2`) 확인 → `TargetObject(자기 serial)` → 해결 cliloc
     `{500967,500968,500969}` 대기(`apply_timeout 50`틱) → 3틱 안에 HP 상승 확인
     (`hp_confirmation 3`). `500955`("not damaged")면 즉시 중단.
  3. 붕대가 없으면 도주 예산만 쓰고 해제한다 — 그리고 그 사실을 이벤트로 올린다
     (`out of bandages`). 무엇을 살지는 모델의 결정이다.
- `state`: `{"healing": bool, "fled": int, "phase": str, "bandages": int}` —
  `healing` 이 §1.2(b) 의 latch 다.
- **모델이 잃는 턴을 줄이는 장치**: 도주+붕대 한 사이클이 끝나기 전에는 리플렉스가 바디를 놓지
  않으므로, 모델의 다음 도구는 큐에서 기다린다(§2.4 규칙 2). 한 사이클은
  5걸음(2초) + 9.1초 + 확인 ≈ 12–14초, 즉 대부분의 도구 데드라인(15초) 안이다. `attack`
  (60초)은 확실히 기다린다.

**`StuckReflex`** (`MONITORING.md` 의 `WEDGED WALK` 를 리플렉스로)

- 조건: 마지막 `WEDGE_TICKS`(기본 **60틱 = 24초**) 동안 우리가 `Walk`/`WalkTo` 를 발행했고
  위치가 한 번도 안 변함. anima2 의 감시 상수 `_WEDGE_TICKS = 240`(`village.py:1066`)은
  **운영자에게 알리는** 주기라 훨씬 길다 — 리플렉스는 더 빨리 개입해야 하므로 1/4 로 잡는다.
- 행동: 경로 취소(`sensed.cancel_route()`) → 점유되지 않은 이웃 타일 방향으로 2걸음
  (`_away_direction` 의 부채꼴 탐색을 재사용, 적 대신 "막힌 타일"을 피함) → 해제.
- **`walk_to` 자신의 스톨 처리와 겹친다** — `WalkToActivity` 는 이미 6틱 정지에 재발행하고
  탐욕 폴백까지 간다(`body/activities.py:61-70`). 겹쳐도 된다: 24초 동안 한 타일도 못 움직인
  `walk_to` 는 성공하지 않을 것이고, 그때 `walk_to` 는 `blocked` 가 아니라
  `interrupted: stuck — 60 ticks at (2587,408), I stepped NE to break it` 로 돌아온다.
  같은 목적지를 다시 찍을지는 모델이 정한다.
- **리플렉스의 걸음도 은행 상자를 닫는다.** `SensedBody.act` 가 모든 `Walk`/`WalkTo` 에
  `closed_reason` 을 세운다(`sensed.py:134-153`). 리플렉스가 발행한 걸음은
  `closed_reason = "walked (survive fled)"` 처럼 **누가 걸었는지**를 넣어서, 리포트가
  "네가 걸어서 닫혔다"고 잘못 말하지 않게 한다.
- 그리고 `watcher` 이벤트를 올려서 리포트 `[watchers]` 에 `WEDGED WALK — 60 ticks at
  (2587,408), I stepped NE to break it` 를 남긴다. 모델이 같은 목적지를 다시 찍는 것을
  막는 것은 규칙이 아니라 **정보**로 한다.

### 3.3 리플렉스가 모델에게 보이는 방식

세 경로, 전부 사실 전달이고 지시가 아니다.

1. **끊긴 도구의 결과**: `interrupted: survive took the body — hp 39/150, 3 hostiles within 6`
2. **웨이크 이벤트**: `[woke] reflex released: survive — hp 118/150 after 2 bandages, I
   stepped 3 tiles clear of the ettin`
3. **리포트 `[reflexes]` 줄**(§6): 지금 누가 바디를 쥐고 있는지, 최근 3건이 무엇이었는지.

없으면 무슨 일이 벌어지는지가 이 설계의 근거다: HP 가 39 에서 118 로 뛰고 위치가 3타일
움직였는데 모델은 자기가 한 게 아니라는 것을 모른다 → 환각된 진행(PLAN §3.1-3, Mt. Moon).
**action awareness 를 코드의 행동에도 적용한다**는 것이 §3 의 요점이다.

---

## 4. 새 도구

PoC 의 11개(`tools/v0.py:509`)는 그대로 두고 8개를 더한다 → `tools/v1.py::TOOLS_V1`, 총 19개.
개수는 코드에서 `len(TOOLS_V1)` 로만 말한다.

공통 규약은 PoC 와 동일: 시리얼 인자는 문자열 패턴(`tools/spec.py:21-26`), 허용 집합은
`obs.mobiles ∪ obs.items ∪ {held.serial}`, 모든 스키마 `additionalProperties:false` +
`required` 전부, `ok=False` 는 `schema_rejected`/`body_error` 에만, 결과 = `Outcome.text` +
실행 중 저널 + 리포트.

`Outcome.kind` 에 추가: **`killed`**, **`no_offer`**. (`protocols.py:18-32` 의 frozenset 을
확장하고 `tests/test_protocols.py` 가 두 목록의 일치를 잠근다.)

| 도구 | 인자 | Activity / 의미론 | 결과 문구 예 |
|---|---|---|---|
| `war_mode` | `on: bool` | `OneShot(WarMode(on))` → 2틱 settle, `obs.war` 로 판정 | `war mode on` / `no change: you were already in war mode` |
| `attack` | `serial`, `max_seconds(5–120, 기본 60)` | `AttackActivity`: (1) `obs.war` 가 false 면 `WarMode(True)` 먼저 ; (2) `melee_reach 1` 밖이면 `direction_toward` 로 한 걸음씩 접근, `approach_stall_limit 6`틱 정지 시 접근 포기 후 `approach_retry_ticks 30`틱 뒤 재시도(`combat.py:75-107`) ; (3) 사거리 안이면 `Attack(serial)` 을 **8틱마다** 재발행(서버가 스윙을 유지하지만 대상이 바뀌었을 때를 위해) ; (4) 종료 = 대상 `hits<=0` 또는 `mobiles` 에서 사라짐 → `killed`, 예산 소진 → `timeout`, 접근 불가 → `blocked`, 리플렉스 → `interrupted` | `killed: 0x40001234 "an ettin" is dead — corpse 0x40005678 at (2589,406), 2 tiles away` / `timeout: still fighting after 60s — target 34/91 hp, you 96/150` / `blocked: cannot close on 0x… — 4 tiles away, next step NE → (2589,406) is blocked; see [map]` / `refused: 0x… is notoriety 1 (innocent) — attacking it makes you a criminal` |
| `loot` | `corpse`, `what: "all"\|"valuables"(기본)` | `LootActivity`: `dist ≤ 2` 확인 → `Use(corpse)` → `open_settle 3`틱 → 내용물 없으면 `Use` 재시도 `open_attempts 2` → 항목마다 `PickUp` → `Drop(…, backpack)` → `item_verify 4`틱 안에 정확 착지 또는 같은 graphic 합계 증가 → `loot_attempts 6` / 최대 64점 (`hunt.py:196-224`, `recovery.py:533-605`). `valuables` = `LOOT_GRAPHICS`(`hunt.py:167`) | `looted 143 gold from 0x40005678; corpse is now empty` / `looted 143 gold and 1 other item; 2 items left (loot budget spent — call loot again)` / `refused: 0x… is 5 tiles away (looting needs ≤2)` / `no_change: 0x… opened but held nothing` |
| `equip` | `serial`, `layer?`(생략 = 표에서 추론) | `EquipActivity`: `PickUp(serial, 1)` → 시리얼이 items 에서 사라지면 `Equip(serial, layer)` → 2틱 안에 `container==player and layer==L` 확인. 레이어가 다른 것에 점유돼 있으면 먼저 그것을 `PickUp`→`Drop(pack)` 후 재시도, 조각당 3회 (`warrior.py:199-290,323-389`). 추론표는 `constants.SWORD_GRAPHICS→1`, `PLATE_ARMOR_LAYERS`(`warrior.py:306-313`) | `wearing 0x… katana in your weapon hand` / `refused: layer 0x04 is worn by 0x… (a pair of pants) — I stowed it and retried, and the server refused again (3 tries)` / `refused: 0x… is not a known equipment graphic — pass layer explicitly` |
| `target` | `serial?` 또는 `x,y` | `OneShot(TargetObject/TargetGround)` → 2틱. `pending_target` 이 없으면 거부 | `answered the target cursor with 0x…` / `refused: nothing is asking you to pick a target` |
| `vendor_buy` | `vendor`, `graphic`(hex 문자열), `amount(1–100)`, `max_price?` | `VendorBuyActivity`: `dist ≤ 2`(`BUY_REACH`) → `PopupRequest` → `PopupSelect(BUY 3006103)` → `shop_buy` 대기(`ASK_RETRY 10`틱마다 재요청, 총 `POPUP_TIMEOUT 50`) → 항목에서 graphic 일치 검색 → 없으면 `BuyItems(vendor, [])` 로 닫고 다시 열기, `OFFER_REOPEN_ATTEMPTS 4` → `BuyItems` → `BUY_CONFIRM_TIMEOUT 10`틱 안에 가방 증가 확인 → **어느 경로로 끝나든 창을 닫는다**(`market.py:193,270-334`) | `bought 100 bandages for 8 gold (gold 214 → 206); they are in your backpack` / `no_offer: this vendor's window showed 15 entries across 4 openings and never a 0x1BF2 — it may not stock it` / `refused: 0x… is 6 tiles away (a vendor window needs ≤2)` / `timeout: bought nothing — the window never opened (asked 5 times over 20s)` |
| `vendor_sell` | `vendor`, `serial?` 또는 `graphic?`, `amount?` | 거울: `PopupSelect(SELL 3006104)` → `shop_sell` → `SellItems` → `SELL_CONFIRM_TIMEOUT 10` | `sold 6 daggers for 18 gold (gold 206 → 224)` / `no_offer: this vendor does not buy 0x…` |
| `wait_for_event` | `seconds(1–300)`, `kinds?`(`damage\|journal\|corpse\|any`, 기본 `any`) | `WaitForEventActivity`: 루프의 이벤트 큐를 구독해 첫 일치 이벤트 또는 타임아웃까지 observe. **리플렉스가 발화하면 즉시 반환한다** | `woke after 12s: damage — 15 from 0x… (an ettin)` / `waited 60s. nothing happened. changes: none` |

**설계 메모 네 개**

- `attack` 이 `war_mode` 를 자동으로 켜는데도 `war_mode` 를 따로 두는 이유: 끄는 방법이
  필요하다. 전투 모드로 마을을 걸으면 NPC 반응이 달라지고, 그것은 모델이 알아야 할 세계 사실이다.
- `attack` 의 `refused: notoriety 1` 은 **규칙이 아니라 사실 보고**다. 도구는 거절하지만
  사유를 말하고, 모델이 정말 원하면 `war_mode` + 다른 경로를 찾을 수 있다. Phase 1 의
  픽스처에는 무고한 NPC 가 상인·힐러·은행원뿐이고 그들을 때리면 하루가 끝나므로, 이 거절 하나는
  **하네스 보호**로 정당화한다. `meta.json` 에 `guardrails: ["no_innocent_attack"]` 로 명시
  기록한다 — 숨은 규칙을 남기지 않는다.
- **커서를 쓰는 새 활동은 전부 `SensedBody.note_lift` 를 지난다.** `EquipActivity` 와
  `LootActivity` 는 `PickUp` 으로 커서를 채우는데, PoC 에서 그것을 하는 것은 `PickUpActivity`
  뿐이었다(`sensed.py:350-370`). 지나지 않으면 `held` 가 비어 있는 채로 `[in hand]` 가 거짓말을
  하고, `pick_up` 도구가 이미 찬 커서에 두 번째 lift 를 허용한다. `Equip` 은 아이템을
  `container == player` 로 되돌리므로 해제 규칙 (a)가 자동으로 커서를 비운다.
- `loot` 가 예산을 다 쓰면 `killed`/`no_change` 가 아니라 **"다시 부르라"** 고 말한다.
  §1.2(d) 의 평생 상한 문제를 도구 반환으로 리셋하는 그 구조다.
- **단계별 노출 그룹**(`ToolRunner.set_exposed`, 이미 있음): `core`(look, walk_to, walk,
  wait, wait_for_event, say), `fight`(attack, war_mode, target, loot, equip),
  `trade`(popup_request, popup_select, pick_up, drop_into, drop_at, use, vendor_buy,
  vendor_sell). Phase 1 은 **전부 노출**하고, 그룹은 정의만 해 둔다 — PLAN §13.4 의
  "한 턴에 ≤8 도구" 는 로컬 모델 규칙이고 Opus 5 에는 적용하지 않는다. 이 결정을 지금 적어
  두는 이유는, Phase 2 에서 그룹을 켤 때 그것이 **실험 변경**임을 잊지 않기 위해서다.

---

## 5. 감시기

`anima_agent/watchers/`. `MONITORING.md` 의 어휘를 그대로 쓴다 — 같은 현상에 이미 이름이
있는데 새 이름을 붙이면 두 프로젝트의 로그를 나란히 못 읽는다.

| 감시기 | 훅 지점 | 발화 조건 (anima2 대응) | LLM 입력에 들어가는 것 |
|---|---|---|---|
| `ProgressWatcher` | `BodyLoop` 틱 | `NO PROGRESS` — 보상(=은행 골드 증가)·걸음·발화·위치가 `_QUIET_TICKS 40 × 6 = 240`틱 동안 전부 정지 (`village.py:1001,1152`) | `[watchers] NO PROGRESS for 240 ticks — banked, position, kills all unchanged` |
| `WedgeWatcher` | `SensedBody.act` | `WEDGED WALK` — `StuckReflex` 와 같은 신호지만 더 긴 창(240틱)에서 **반복**될 때 (`village.py:1066,1480`) | `[watchers] WEDGED WALK ×3 at (2587,408) — the reflex broke it each time and it came back` |
| `LoopWatcher` | `ToolRunner.dispatch` | 같은 도구+같은 인자 3연속(PoC 분류 체크리스트 (b), `docs/RUNS.md:58`), **그리고** 인터럽트 후 같은 도구 재시도 3연속 | `[watchers] you have called attack(0x…) 3 times running; the last two were interrupted by survive, which will keep happening while your hp is under 40%` |
| `BudgetWatcher` | 웨이크마다 (`ResultMessage.total_cost_usd`, `get_context_usage()`) | $6 / $8 / $10 문턱(§2.7), 컨텍스트 80% | `[watchers] budget: $6.2 of $10 spent, 640 ticks left` (문턱 넘을 때만) |
| `DeathWatcher` | `SensedBody` 관측 | `DIED` / `BACK ALIVE` 엣지 (`MONITORING.md:228-229`) — **관측에서 직접 세고 모델 주장에서 세지 않는다** | `[day] deaths 1 · last death at (2589,406) tick 412, back alive after 63 ticks` |
| `NothingLandsWatcher` | 판정기 | `NOTHING LANDS` — N번의 킬 이후에도 `judge.banked` 가 증가하지 않음 (`MONITORING.md:314`) | `[watchers] NOTHING LANDS — 6 kills and 890 gold looted, and the bank box still holds 0` |

원칙 둘:

1. **감시기는 절대 행동하지 않는다.** 알람을 내고 끝이다. 행동하는 것은 리플렉스뿐이고,
   리플렉스는 감시기가 아니다. anima2 는 알람과 수리가 같은 함수에 있는 곳이 여럿이었고, 그래서
   "알람이 정확히 울렸는데 전사는 죽었다"(§56.1)가 가능했다.
2. **알람은 LLM 입력이다.** PLAN §8: "watcher 알람을 LLM 입력에도 넣어 자기설명 요구". 알람이
   붙은 웨이크에서 모델이 무엇을 하는지가 그 자체로 데이터다.

스로틀: 각 감시기는 자기 창당 1줄(`FRAME OVERDUE` 가 한 실행에서 3,881줄을 찍은
`village.py:1379-1382` 의 교훈). 리포트의 `[watchers]` 는 **활성 알람만** 최대 3줄.

---

## 6. 리포트 v2 — 추가되는 줄과 그 관측 출처

PoC 리포트(`obs/report.py`)에 아래를 더한다. 기존 줄은 형식을 안 바꾼다 — 스냅샷 테스트가
잠그고 있고, 바뀌면 P 와 M/S 의 리포트를 나란히 못 읽는다.

| 줄 | 예 | 관측 출처 |
|---|---|---|
| `[you]` 확장 | `[you] Bram (0x…) hp 96/150 (-24 over 10s) stam 92/125 pos (2587,408) facing E weight 84/450 war:on poisoned:no` | `obs.player.*` + `obs.war`(패치 8) + `SensedBody.hp_history`(신규, 최근 25틱 링) |
| `[threats]` | `[threats] 2 hostile within 6` / `  0x40001234 "an ettin" dist 1 hp 34/91 (37%) notoriety 5(enemy) — hit you for 15, 12, 9 in the last 10s (36 total)` | `obs.mobiles`(거리·hp·notoriety) + `obs.recent_damage`(패치 8, seq 로 dedupe) + `obs.combatant`(누구를 치고 있는가) |
| `[nearby mobiles]` 확장 | hp%, notoriety 단어(`labels.py`, `combat.py:11` 의 3–6 = 적대) 추가 | 위와 같음 |
| `[corpses]` | `[corpses]` / `  0x40005678 at (2589,406) dist 2 — yours (you killed 0x40001234); 1 item visible` | `obs.items`(graphic `0x2006`) + `obs.corpse_of`(`killed ∈ SensedBody.attacked`) + `obs.corpse_equip` + 컨테이너 체인 |
| `[kit]` | `[kit] weapon 0x… katana (worn) · armour 6/6 worn · bandages 87 · gold 214 in pack` | `obs.items` 를 `constants.SWORD_GRAPHICS`/`PLATE_ARMOR_LAYERS`/`BANDAGE_GRAPHICS`/`GOLD_GRAPHIC` 로 소유자 필터(`obsview.owns/pack_amount`) |
| `[buffs]` | `[buffs] (none)` / `[buffs] poison (lesser)` | `obs.buffs`(패치 8, `lib.rs::buff_json`) |
| `[reflexes]` | `[reflexes] survive HAS THE BODY — bandaging, 5s in, hp 62/150` / `[reflexes] recent: survive released 40s ago (fled 3, healed to 118) · recover_death 8 min ago (6 of 7 items)` | `BodyLoop.reflex_state()` — 각 리플렉스의 `state` 프로퍼티 + 최근 3건 링 |
| `[watchers]` | `[watchers] NOTHING LANDS — 6 kills, 890 gold looted, bank box holds 0` | §5 |
| `[day]` | `[day] tick 412/1200 · deaths 0 · kills 6 · banked 0 (running max 0)` | `DayClock` + `DeathWatcher` + `SensedBody.kills`(우리가 때린 대상의 `corpse_of` 링크 수) + `judge.bank_deposit(obs).banked` |
| `[bank box]` 확장 | 기존 + `closed_reason` 에 `reconnected` 추가 | `SensedBody.bank`(`sensed.py:365-382`) |

메모 셋:

- **`[day]` 가 `banked` 를 보여 주는 것은 평가기를 노출하는 것이 아니다.** 은행 상자 안의
  골드는 관측 그 자체이고(`obsview.bank_amount`), 모델은 그것을 쓸 수 없다. **판정은 별개
  경로로**(§8.4) 계산되고, 하루 끝의 GM 읽기와 교차 검증된다. 리포트의 숫자는 편의이고 증거가
  아니다.
- **`recent_damage` dedupe**: `(seq, serial, amount)` 의 `seq` 는 브릿지 링버퍼의 단조 증가
  값이다(`lib.rs:604-608`). `SensedBody` 가 마지막 seq 를 들고 신규만 누적하며, `ReconnectReflex`
  가 그 커서를 리셋한다(재시작하면 seq 가 다시 시작한다).
- **`report_fn` 은 이제 두 스레드가 부른다** — 도구 워커(`ToolRunner`)와 컨트롤러(웨이크
  메시지). `make_report_fn` 의 `state["prev"]` 딕셔너리와 `sensed.advance_cursor()` 는 PoC 에서
  단일 소비자를 가정했다(`tools/v0.py:70-93`). Phase 1 은 그 클로저에 `threading.Lock` 을 넣어
  **렌더+커서 전진을 원자적으로** 만든다. 안 하면 웨이크와 도구 결과가 같은 저널 줄을 두 번
  보여 주거나 한 번도 안 보여 준다.
- **크기**: 전투 중 픽스처(적 3, 시체 2, 알람 1)에서 4,500자 이하. §10 이 측정한다.

---

## 7. mock 확장 — `anima2/mock_ext.py::CombatMockBody(RoutedMockBody)`

목표는 ServUO 를 복제하는 것이 아니라 **우리 도구와 리플렉스를 LLM·샤드 없이 테스트할 수 있을
만큼**이다(PLAN §5 가 "MockBody 는 전투/타겟팅/사망을 흉내내지 못한다"고 적어 둔 그 구멍).
모든 난수는 `random.Random(seed)` 하나에서 나오고 시드는 픽스처가 정한다 — 리플레이
(`scripts/replay.py`)가 결정적이어야 한다.

**7.1 적대 mobile**

```python
@dataclass
class MockCreature:
    serial: int; name: str; body: int = 0x02          # ettin
    notoriety: int = 5                                 # combat.py:11 의 enemy
    hits: int = 90; hits_max: int = 90                 # Ettin.cs:20 (82–99)
    pos: Position = ...
    pinned: bool = True                                # village.py 의 [Set CantWalk true
    damage_lo: int = 7; damage_hi: int = 17            # Ettin.cs:22
    swing_ticks: int = 5                               # 2초 @400ms
    aggro_range: int = 10
    gold_lo: int = 90; gold_hi: int = 225              # LootPack.cs:424-441 (Meager+Average)
```

`observe()` 마다: 살아 있고 `pinned` 가 아니고 `aggro_range` 안이면 플레이어 쪽으로 1타일
전진(막힌 타일 통과 불가) ; 인접(chebyshev ≤ 1)이면 `swing_ticks` 주기로
`rng.randint(damage_lo, damage_hi)` 만큼 플레이어 `hits` 감소 + `recent_damage` 에
`(seq++, creature.serial, amount)` 추가 + 저널 없음(ServUO 도 피해에 저널을 안 준다).

**7.2 우리 공격**

`Attack(serial)` → `_attacking = serial`. 매 observe 에서 `war` 가 켜져 있고 대상이
`melee_reach 1` 안이면 `swing_ticks=4` 주기로 대상 `hits` 감소
(`rng.randint(12, 28)` — Katana + GM Swordsmanship 근사, 정확한 ServUO 데미지 공식은
흉내내지 않는다는 것을 명시). `hits ≤ 0` → 죽음:

- `mobiles` 에서 제거, 같은 타일에 시체 `ItemView(graphic=0x2006, amount=creature.body,
  container=None)` 추가
- 시체 안에 골드 `ItemView(graphic=0x0EED, amount=rng.randint(gold_lo, gold_hi),
  container=corpse.serial)`
- `corpse_of` 에 `{corpse: corpse.serial, killed: creature.serial}`
- `corpse_equip` 에 (있으면) 착용 항목
- 저널: `You have killed an ettin.`(라벨용 — 실제 ServUO 문구가 아님을 주석에 명시)

**7.3 플레이어 사망 → 고스트 + 시체**

`player.hits ≤ 0` → `player.dead = True`, `player.body = 0x192`(ghost), `war = False`.
착용 + 가방 전체를 새 시체(`graphic 0x2006, amount = 죽기 전 body`)로 이동,
`corpse_of` 에 `{corpse, killed: player.serial}`, `corpse_equip` 에 죽기 전 착용 레이어.
유령 상태에서는 `Walk`/`WalkTo`/`Use`/`GumpResponse` 만 받고 나머지는 무시한다.

**7.4 힐러 부활**

```python
@dataclass
class MockHealer:
    serial: int; pos: Position; notoriety: int = 1
```

죽은 플레이어가 2타일 안으로 들어오면 다음 observe 에 `GumpView` 를 하나 밀어 넣는다 —
`elements` 에 `{"type":"text","text":{"cliloc":{"id":1011022}}}` 와
`{"type":"button","pageflag":1,"reply_id":1}` (즉 `recovery.py:427-438` 의 판별식을
정확히 만족하는 모양). `GumpResponse(serial, gump_id, 1)` → `dead=False`,
`hits = 10`(ServUO `Resurrect` 의 값), `body` 복원, 검프 제거. 시체는 그대로 남는다.

**7.5 붕대(지연 회복)와 slip**

- `Use(bandage)` → `pending_target = TargetCursor(target_type=0, cursor_flag=2)`.
- `TargetObject(player.serial)` → 커서 제거, `_bandage_lands_at = tick + BANDAGE_TICKS`.
  `BANDAGE_TICKS = 23` (= 9.1초 / 0.4초, `Bandage.cs:726-736` 비-AOS Dex 125).
  적용 시작 시 `_slips = 0`.
- 적용 중 플레이어가 피해를 받을 때마다 `_slips += 1` (`disruptThreshold = 0`,
  `PlayerMobile.cs:3569-3571`).
- 착지 틱에: `heal = rng.uniform(43, 80) - _slips * 4` (§1.3 — **정액 4**), `< 1` 이면
  `heal = 1` 이고 저널 cliloc `500968`, 아니면 `500969`. 저널은 `JournalEntry` 의
  `cliloc` 필드와 `display` 를 둘 다 채운다(우리 리플렉스는 cliloc 으로 본다).
- 다치지 않았는데 쓰면 `500955`, 붕대 소모 없음.
- 독이면 큐어 판정: `rng.random() < (healing + 10)/100 - slips*0.02` 실패 시 `1010060`.

**7.6 상인 재고 — 부분집합 재롤**

`MockVendor`(`mock_body.py:43-86`)를 확장: `stock: list[ShopBuyEntry]` (전체)와
`window_size = 15`. `PopupSelect(BUY)` 마다 `rng.sample(stock, min(15, len(stock)))` 로
**새 부분집합**을 만들어 `shop_buy` 에 넣는다. 이것이 `market.py:193` 이 라이브에서만 만난
결함이고, `vendor_buy` 의 4회 재롤에 오프라인 커버리지를 주는 유일한 방법이다.
`BuyItems` → 가격만큼 골드 차감(없으면 무시), 항목을 가방에 추가(같은 graphic 은 병합 —
`RoutedMockBody._merge_stacks` 재사용).

**7.7 관측에 추가**

`observe()` 가 `war`, `combatant`(=`_attacking`), `recent_damage`(신규 링, 최근 25틱),
`buffs`(독일 때 1건), `corpse_of`, `corpse_equip`, `skills`(픽스처가 준 값)를 채운다.

**명시적으로 흉내내지 않는 것** — 이 목록이 §12 리스크 R4 의 정확한 크기다: ServUO 의 실제
데미지/명중 공식, 스킬 상승, 스태미나, 무게 페널티, LOS, 생물의 도주 AI(우리 mock 은 항상
`pinned` 이거나 항상 추격), 노토리어티 변화, 시체 부패, `Corpse.CheckLoot` 의 루팅 권한.

---

## 8. 벤치마크 B1 하네스

### 8.1 무엇을 그대로 쓰는가

`anima_agent/staging/warrior.py` 는 `village.py:3398-3654` 의 **스테이징 절반**을 함수로
옮긴다. `WarriorLife`/`_run_worker`/knobs/telemetry 는 안 가져온다 — 그것이 브레인이다.

순서(원문 그대로, 반환값 전부 검사 — `staging/shard.py` 가 PoC 에서 확립한 규율):

1. `HUNTING_SPOT = (2587, 408)` (`profession.py:144`).
2. `find_warrior_stand(0, 2587, 408, want=_VENDOR_GAP 12, floor=_VENDOR_MIN_GAP 3)`
   (`uomap.py:540`) — 없으면 `StagingFailed`.
3. 바디 로그인: `ResilientIpcBody.spawn(host, port, account, account, pump_ms=400,
   response_timeout_s=8.0, data_dir=…, stderr=bridge.log)`, `_check_bridge_data` 로
   `map data loaded` 확인(`staging/shard.py:220-238`), `login_throttle(GM_RELOGIN_COOLDOWN_S 15)`.
4. GM: `hide()` → **먼저 와이프, 그다음 스테이징** — `for r in (20, 12, 6):
   gm.command_area("[WipeNPCs", sx-r, sy-r, sx+r, sy+r, 0)` (z=0 은 `LandTarget` 이
   `GetAverageZ` 로 덮어쓰기 때문 — `village.py:3479-3483`).
5. `gm.stage(serial, sx, sy, skills={"Swordsmanship":100,"Tactics":100,"Anatomy":100,
   "Healing":100}, items=warrior_kit(bandages=100))`
   (`profession.py:633-654`, `village.py:3243-3266`).
6. `for c in ("[Set Str 200", "[Set Dex 125", "[Set Hits 150"): gm.command_on(c, serial)`
   — **순서가 중요하다**: `HitsMax` 는 비-AOS 에서 `RawStr/2 + 50` 의 getter 라 Str 을 먼저
   올려야 상한이 움직인다(`village.py:3492-3502`). 이름은 `[Set Name "Anima"`.
7. `enforce_gold_provenance(gm, body, serial)` (`life_runner.py:151-162`) →
   `gm.command_on("[AddToPack Gold 50", serial)`.
8. 상점 배치: 네 방향 `walkable_run(0, gx, gy, ddx, ddy, 12)` 로 왕복 걸을 수 있는 마지막
   타일에 — `IronWorker`(+x), `Healer`(−x), `Banker`(+y), `Blacksmith`(−y)
   (`village.py:3536-3568`). **Weaponsmith 가 아니라 IronWorker, Armorer 가 아니라
   Blacksmith** 인 이유가 `Utility.Random(3)`/`Random(4)` 재고표라는 것도 그대로 승계한다.
   어느 방향이든 `< 3` 이면 `** walled in **` 를 찍고 `meta.json` 에 기록한다.
9. **스테이징 시점에 먹이를 놓지 않는다**(`village.py:3575-3593`). 옷을 입기 전에 Ettin 옆에
   세우면 브레인이 첫 틱을 갖기 전에 죽는다 — anima2 가 3일을 그렇게 잃었다.
10. GM 을 닫는다. 그 뒤의 세계가 에이전트가 만나는 세계다.

### 8.2 하루의 시계와 먹이 감시기

에이전트 스레드와 **별도 스레드**에서, 별도 GM 연결로:

```
cycle_s = 3.0
while not day.over():
    sleep(cycle_s)
    lo = loop.snapshot().obs                  # 에이전트의 마지막 관측을 읽기만 한다
    if lo is None or lo.player.dead: continue
    if not ready_to_fight(lo, reflexes): continue
    near = 스탠드에서 chebyshev ≤ 6 인 살아 있는 hostile 수    # WarriorSurvive.hostile_scan_range
    for k in range(max(0, PREY_TARGET 2 - near)):
        dx, dy = DIAGONALS[k % len(DIAGONALS)]                 # _PREY_GAP 2, 대각선만
        stage_pinned_prey(gm, "Ettin", sx+dx, sy+dy, sz, exclude=known)
```

- `DIAGONALS` = `walkable_run(0, gx, gy, dx, dy, 2) >= 2` 를 만족하는 `(±2,±2)` 만
  (`village.py:3692-3698`). 스탠드의 여덟 이웃은 비워 둔다 — 고정된 생물은 영구 벽이다.
- `ready_to_fight(lo, reflexes)` = 무기 레이어에 검이 있고 **`SurviveReflex.state["healing"]`
  이 False** (`village.py:3179-3228` 의 우리 판, §1.2(b)).
- `stage_pinned_prey` 는 원문 그대로 — `[Add` → `find_mobile_near`(제외집합에 **이미 있는
  모든 mobile**) → `[Set CantWalk true` → **읽어서 확인** → 안 되면 `[Delete`
  (`village.py:3323-3364`). 단일 포켓이므로 `approach=False`.
- 감시 스레드는 **관측을 소비하지 않는다** — `loop.snapshot()` 만 읽는다. `observe()` 를 또
  부르면 저널 델타를 훔친다(POC-IMPL §D6, `village.py:1275-1281` 이 같은 교훈).

`GM_SPAWNS_PER_CYCLE` 은 필요 없다 — 로스터가 1이다.

**신뢰 경계를 PoC 와 다르게 긋는다는 것을 명시한다.** POC-IMPL §10.3 은 "GM 을 닫고 나서
에이전트를 시작한다 — 열린 GM 세션이 있으면 둘 중 누가 골드를 옮겼는지 말할 수 없다"고 했다.
B1 은 하루 내내 GM 이 살아 있어야 한다(anima2 도 그렇다). 그래서 **GM 이 하루 동안 할 수 있는
일을 한 가지로 고정한다**: `[Add <prey>` + `[Set CantWalk true` + (실패 시) `[Delete`. 캐릭터
시리얼을 대상으로 하는 명령은 **한 번도** 발행하지 않는다. 이것을 코드로 강제한다 —
먹이 감시 스레드는 `GmControl` 을 **래퍼**로 받고, 래퍼가 `command_on(_, serial == player)` 을
`AssertionError` 로 막는다. 발행한 모든 GM 명령을 `gm_commands.jsonl` 에 틱과 함께 적어,
"누가 골드를 옮겼는가"가 사후에 기계적으로 답해진다.

### 8.3 측정 항목

`meta.json` 과 `day.jsonl`(신규, 웨이크마다 한 행)에:

`banked_final` · `banked_running_max` · `deaths` · `kills` · `looted_gold` ·
`ticks` · `wall_s` · `wakes` · `turns` · `tool_calls` · 도구별 호출수와 `duration_ms` ·
`usage`(cache_read 포함) · `total_cost_usd` · 웨이크별 `context_tokens` ·
리플렉스별 발화 횟수와 총 점유 틱 · 감시기 알람 수 · `bridge_restarts` ·
`prey_spawned` / `prey_lost` / `prey_deleted` · `stop`.

### 8.4 판정 — 에이전트 주장과 독립적으로

세 갈래, 전부 하나로 수렴해야 한다.

1. **1차(관측)**: `judge.bank_deposit_min(obs, min_gold=1)` — `obsview.bank_serial` +
   `bank_amount`(`judge.py:51-77`). 우리 계층이 원시 관측에서 계산하고, 모델은 이 값을 쓸 수
   없다. `ToolRunner` 가 이미 매 도구 뒤 기록한다(`tools/runner.py:184,248-256`).
   **Phase 1 의 판정식**: `deaths == 0 and banked_final > 0`.
2. **2차(GM `[Get`)**: 하루가 끝나고 **에이전트 바디를 닫은 뒤** 새 GM 연결로
   `gm.get_property_value("TotalGold", serial)` — `Mobile.TotalGold` 는
   `GetTotal(TotalType.Gold)` 로 가방+은행을 합산한다(`servuo/Server/Mobile.cs:2484,2541`).
   가방 골드는 1차에서 알고 있으므로 `TotalGold - carried` 가 은행 잔고다.
3. **3차(교차)**: 두 값이 다르면 `verdict.disagreement` 에 적고 그 날은 **fixture/transport
   로 분류해 재실행**한다 — 모델 실패로 세지 않는다(PoC 체크리스트 (e)의 확장).

`deaths` 는 **관측 스트림의 `player.dead` 엣지**에서 센다(`DeathWatcher`, §5). 모델의 말도,
리플렉스의 카운터도 쓰지 않는다 — `village.py:1255-1266` 이 "한 바디에 한 죽음, 그것을 보는 한
워커가 한 번 센다"고 정리해 둔 그대로.

### 8.5 사전 등록 (RUNS.md, 첫 하루 전에 커밋)

**실행 횟수와 합격 규칙**: 하루 ≥ 3회. 합격 = **연속 3일** `deaths == 0 and banked > 0`.
연속이 깨지면 원인을 분류하고 다시 3연속을 시도한다. 하네스 결함(아래 분류 (a)–(g))으로 깨진
날은 연속을 끊지 않되 기록한다.

**예측**

- **최소 행동 경로**: `look → attack → loot → (반복) → walk_to(banker) → popup_request →
  popup_select(1) → pick_up → drop_into`. 첫 입금까지 도구 9회, 웨이크 4–6회.
- **첫날 `banked`: 200–900.** 근거: Ettin 한 마리 90–225골드(§1.3), anima2 첫 성공일이 325,
  최고일이 2446. 우리는 첫날에 anima2 의 **첫 성공일(325)** 을 넘기는 것을 목표로 하고
  (PLAN §9), 2446 은 3주 목표가 아니라 참고선이다.
- **`deaths`: 0.** 리플렉스가 anima2 의 최종형(도주 1마리, 0.75 회복, 부활 후 재장착)과 같은
  값을 갖고, 거기에 anima2 에 없던 것(모델이 상황을 보고 은행/구매/이탈을 고를 수 있음)이 더해
  진다.
- **웨이크 60–160, 비용 $2–8**(§2.7).
- **가장 유력한 실패 셋**: (i) 모델이 `attack` 이후 다음 결정을 안 하고 `look` 만 반복해서
  하루를 태운다 ; (ii) 리플렉스 인터럽트 후 같은 `attack` 을 재호출하는 핑퐁(§5 `LoopWatcher`
  가 잡아야 한다) ; (iii) 첫 입금 전에 하루가 끝난다 — 모델이 골드를 모으기만 한다.

**기계적 분류 체크리스트** (`scripts/classify.py` 확장, 사람이 읽기 전에 적용)

| | 발화 조건 | 읽는 법 |
|---|---|---|
| a–f | PoC 의 여섯 개 그대로 (`docs/RUNS.md:50-68`) | 그대로 |
| **g** | 리플렉스가 발화했는데 `player.dead` 로 갔다 | **L0 예산/우선순위** — PLAN §9 의 명시된 분기. 모델 문제가 아니다. 먼저 여기를 고친다 |
| **h** | 리플렉스가 한 번도 안 발화했는데 죽었다 | 관측/임계값 — `hp_frac` 이 0.40 을 안 지나고 한 방에 죽었다면 픽스처가 너무 세다 |
| **i** | `prey_lost > 0` 또는 `prey_deleted > 0` | 픽스처(`village.py:3323-3364` 의 로머) — anima2 의 8회 사망일이 이 모양이었다 |
| **j** | `stop == "budget"` | 비용 — 하루가 안 끝났으므로 모델 결과가 아니다 |
| **k** | 1차/2차 판정 불일치(§8.4) | transport/fixture |
| **l** | `bridge_restarts > 0` | transport ; 값이 떨어졌으면 (e)와 함께 읽는다 |

**반증 분기(사전 등록)**

- **(g)가 3일 중 2일 이상**이면 리플렉스의 예산·우선순위 문제다. PLAN §9 가 미리 적어 둔
  그대로 **L0 를 먼저 고치고 재실행하며, 프롬프트는 건드리지 않는다.**
- **(g)/(h) 없이 죽는 날이 반복**되면 그것은 LLM 결과다 — 결론은 "전투 결정을 LLM 에 맡길 수
  없다"이고, 그때의 수리는 `attack` 을 더 차단형으로(예: `attack_until(hp_floor)`) 만드는
  것이지 프롬프트로 절차를 가르치는 것이 아니다.
- **3일 전부 `deaths=0` 인데 `banked == 0`** 이면 문제는 생존이 아니라 경제다. `NOTHING LANDS`
  알람과 `[day]` 줄이 모델에게 보였는데도 그랬는지를 먼저 확인한다 — 보였는데도 안 갔으면
  관측이 아니라 결정의 문제이고, 안 보였으면 §6 의 결함이다.
- **비용이 하루 $10 를 넘어 `stop="budget"` 가 반복**되면 Phase 1 은 합격 여부와 무관하게
  PLAN §13 의 로컬/하이브리드 노선을 Phase 2 앞으로 당긴다.

---

## 9. 시스템 프롬프트 변경

PoC 프롬프트(`scenarios/base.py:29-52`)의 "How to read your senses" 블록에 **사실만** 더한다.
절차는 없다. 목표 문장은 시나리오가 준다.

```
- You swing only in war mode. attack turns it on and walks you into reach first; a sword
  reaches one tile.
- Bandaging takes about nine seconds and every hit you take while it runs takes points off
  the heal. Your body does this for itself when it is badly hurt: it steps out of reach
  first, then bandages. While it has the body your tools wait, and the report says so.
- When you die you are a ghost and can do nothing. Your body recovers itself — healer,
  resurrection, your corpse, and re-wearing what it got back — and wakes you when it is
  done, with a line saying what it could not recover.
- A corpse is a container lying on the ground. loot empties it into your backpack. It does
  not last.
- A vendor trades through a window that vendor_buy/vendor_sell opens and closes for you.
  The window shows only part of what the vendor owns, and a different part each time it
  opens; the tool reopens it a few times before it tells you the offer is not there.
- You are woken by what happens to you: damage, a death, something said near you, a corpse
  you made, an alarm, or a stretch of nothing. Between wakings you are not watching.
- The report's [reflexes] line is what your own body did without asking you. Read it before
  you explain a change in your hp or your position to yourself.
```

**의도적으로 넣지 않는 것**(전부 결정이고, 넣는 순간 규칙이 된다): 언제 은행에 갈지, 얼마를
남길지, 무엇을 살지, 어떤 적을 고를지, HP 몇 %에서 물러날지, 붕대를 몇 개 유지할지.

`{player_serial}` 치환은 그대로. 하루 시작 메시지(`opening`)는 목표 + 첫 리포트이고,
컴팩션이 감지되면 같은 목표 문장을 웨이크에 다시 싣는다(§2.5).

---

## 10. 테스트 계획

| 테스트 | 내용 | 의존 |
|---|---|---|
| `test_vendored_phase1.py` | 패치 8–11 적용 확인 ; `Observation.from_dict` 가 `war/combatant/recent_damage/buffs` 를 왕복 ; `uomap.walkable_run` 이 `tiledata` 없이 skip | — |
| `test_mock_combat.py` | 생물 접근·틱당 피해 ; 우리 공격으로 사망 → 시체 + `corpse_of` + 골드 ; 플레이어 사망 → 고스트 + 시체에 전 장비 ; 힐러 검프가 `recovery._is_free_resurrection` 를 만족 ; 붕대 지연·slip 정액 4 ; 상인 부분집합이 재오픈마다 바뀜 | §7 |
| `test_reflexes.py` | 다섯 리플렉스 각각: 발화 조건, 행동 시퀀스(발행된 Action 목록으로), 해제 조건, `state` ; 우선순위(사망이 치료를 선점) ; **`SurviveReflex` 가 붕대 없이 발화하면 도주 5걸음 후 해제** ; `StuckReflex` 가 wedge 를 깬다 | §3 |
| `test_loop_reflex.py` | 진행 중 `attack` 이 `Outcome("interrupted", "survive: …")` 로 반환 ; 리플렉스 점유 중 `submit` 이 큐에서 대기했다가 실행 ; 대기가 도구 데드라인을 넘으면 `interrupted` 문구 ; 리플렉스 활동에서 예외가 나도 루프가 죽지 않는다 | §2.4 |
| `test_tools_combat.py` | 새 도구 8개 각각 정상 + 실패 문구 ≥2: war 없이 `attack`(자동으로 켬), 사거리 밖 `attack` 접근, 접근 불가 `blocked`, 무고한 대상 거절, 5타일 `loot` 거절, 빈 시체, 루팅 예산 소진 후 "다시 부르라", 막힌 레이어 `equip`, 커서 없는 `target`, 재고 없는 `vendor_buy` 의 4회 재롤 후 `no_offer`, 골드 부족, `wait_for_event` 타임아웃과 조기 반환 | §4 |
| **`test_canned_warrior_day.py`** | **LLM 없이** 한 하루를 손으로 몬다: `look → attack(ettin) → loot(corpse) → attack(ettin2) → loot → walk_to(banker) → popup_request → popup_select(1) → pick_up → drop_into` → 판정 `banked > 0, deaths == 0`. 음성 6종: war 안 켜고 시체 없이 `loot` ; 걸은 뒤 `drop_into` 바운스 ; 은행 안 열고 `drop_into` ; 붕대 없이 저HP ; 사망→부활→재장착 후 계속 ; 상인 재고 없음 | §4, §7 |
| `test_report_v2.py` | 새 줄 8종의 스냅샷 ; `recent_damage` seq dedupe ; 남의 시체 제외 ; **전투 픽스처에서 리포트 ≤ 4,500자** | §6 |
| `test_watchers.py` | 여섯 감시기 각각 잡아야 할 모양 1개 + 조용해야 할 정상 실행 1개(PoC `test_classify` 의 규율) | §5 |
| `test_day_loop.py` | 이벤트 큐 합치기(200ms 창의 damage 3건 → 웨이크 1) ; `IDLE_WAKE_TICKS` ; `day_over` 가 응답을 기다리지 않음 ; 컴팩션 감지 시 목표 재주입 ; 예산 문턱 세 개의 동작 | §2 |
| `test_backend_multiturn.py` (네트워크 없으면 skip) | 같은 세션에서 `query` 3회가 대화를 잇는가 ; **`max_turns` 가 쿼리당인지 누적인지 측정하고 결과를 파일로 남긴다**(§2.6) ; `total_cost_usd` 누적 | §2.3 |
| `test_replay_phase1.py` | `tool_calls.jsonl` + **`reflex.jsonl`**(신규 — 리플렉스가 발행한 Action 기록)을 mock 에 재적용해 같은 판정 | §7 |
| `test_staging_warrior.py` (`-m live`) | 스테이징 10단계가 전부 True 를 돌려주고 베이스라인(무장·붕대 100·골드 50·은행 0)을 만족 ; 상점 네 방향 `walkable_run` 결과를 기록 | §8 |

**리플레이가 결정적이려면** 리플렉스 행동도 기록해야 한다: `reflex.jsonl` 의 행은
`{tick, reflex, phase, action, obs_digest}`. PoC 의 리플레이는 도구 호출만 재적용하면 됐지만
Phase 1 은 코드가 스스로 행동하므로, 그것을 안 적으면 같은 입력에서 다른 결과가 나온다.

---

## 11. 빌드 순서 — 6개 워커 태스크

```
        ┌── P1-B 리플렉스 ──┐
P1-A ───┤                   ├── P1-E 에피소드 ── P1-F B1
 계약/mock └── P1-C 도구 ────┤
        └── P1-D 리포트/감시 ┘
```

| # | 태스크 | 의존 | 산출물 | **완료 기준** |
|---|---|---|---|---|
| **P1-A** | 계약 패치 8–11, `uomap`/`enforce_gold_provenance` 벤더링, `CombatMockBody`(§7) | — | `anima2/` 패치, `mock_ext.py`, `constants.py` 확장 | `pytest tests/test_vendored_phase1.py tests/test_mock_combat.py` 통과 ; 스크립트 한 개가 mock 위에서 "적 접근 → 피해 → 반격 → 사망 → 시체 → 고스트 → 힐러 → 부활" 을 **도구 없이** 재현 |
| **P1-B** | `body/reflexes.py` 5종, `BodyLoop` 소유권/큐/이벤트, `SensedBody` 확장(hp 링, damage 링, 사망 부기, `attacked` 집합) | A | `reflexes.py`, `loop.py` 개정(+`publish`/`subscribe` 이벤트 팬아웃, C23/C24), `sensed.py` 확장, `protocols.py::Reflex` | `pytest tests/test_reflexes.py tests/test_loop_reflex.py` 통과 ; mock 에서 LLM 없이 **사망→재장착 완료**까지 한 번에 돌고, 그동안 제출된 가짜 도구가 큐에서 기다렸다가 실행됨 |
| **P1-C** | `tools/v1.py` 8종 + `activities.py` 확장(`AttackActivity`, `LootActivity`, `EquipActivity`, `VendorBuyActivity`, `VendorSellActivity`, `WaitForEventActivity`) | A (문구는 B의 `interrupted` 를 참조하되 B 없이도 테스트 가능) | `tools/v1.py`, `activities.py` | `pytest tests/test_tools_combat.py tests/test_canned_warrior_day.py` 통과 ; **캔드 하루가 LLM 없이 판정 PASS** |
| **P1-D** | 리포트 v2 8줄, `watchers/` 6종, `labels.py` 확장(notoriety 단어, 생물 이름) | A (+B의 `state` 인터페이스) | `obs/report.py`, `watchers/` | `pytest tests/test_report_v2.py tests/test_watchers.py` 통과 ; 전투 픽스처 리포트가 **4,500자 이하**이고 그 숫자가 테스트에 상수로 박혀 있음 |
| **P1-E** | `controller/day.py`(DayClock, 이벤트 구독, 웨이크 렌더), `llm/backend.py` 확장(`run_day`, `stop="day_over"`, `Scenario.day_ticks` — C27), `llm/claude_sdk.py::run_day`(반복 query, 응답 타임아웃, 컨텍스트 측정), `judge.bank_deposit_min`(C9), `BudgetWatcher`, `day.jsonl`, `scripts/run_day.py` | B, C, D | 위 파일들 | `pytest tests/test_day_loop.py` 통과 ; **mock 위에서 200틱 하루가 실제 모델과 끝까지 돌고** `meta.json` 에 웨이크별 비용·컨텍스트가 남음 ; **`max_turns` 의 의미가 RUNS.md 에 문장으로 확정됨**(§2.6) |
| **P1-F** | `staging/warrior.py`, 먹이 감시 스레드(+GM 명령 래퍼와 `gm_commands.jsonl`, C30), GM `[Get` 2차 판정, `scripts/classify.py` 확장(g–l), RUNS.md 사전 등록, **B1 3일 실행** | E | `staging/warrior.py`, RUNS.md | 사전 등록이 **첫 하루 전에 단독 커밋** ; 3일치 `runs/` 와 분류 결과 기록 ; 합격 또는 분류된 실패 |

병렬화: **A 가 끝나면 B·C·D 를 동시에** 굴릴 수 있다. C 는 B 의 `interrupted` 문구를
문자열 상수로 공유하면 되고(`protocols.py` 에 둔다), D 는 B 의 `state` 딕셔너리 모양만
합의하면 된다. E 는 셋을 다 기다린다. F 는 E 를 기다리고, **샤드가 필요한 유일한 태스크**다.

A–D 는 네트워크·LLM·샤드 없이 진행된다. PoC 가 "모델이 한 번도 돌기 전에 하네스가 M 을
통과한다"였다면, Phase 1 은 **모델이 한 번도 돌기 전에 하네스가 캔드 하루를 통과한다**.

---

## 12. 리스크

| # | 리스크 | 신호 | 대응 |
|---|---|---|---|
| R1 | **리플렉스↔모델 핑퐁.** 모델이 `attack`, 리플렉스가 끊음, 모델이 다시 `attack`, … 하루가 인터럽트로 채워짐 | `LoopWatcher` 의 "인터럽트 후 같은 도구 3연속" | 알람을 웨이크에 실어 모델에게 사실을 준다(§5). 그래도 반복되면 `attack` 에 `hp_floor` 인자를 열어 모델이 스스로 조건을 걸게 한다 — **규칙을 추가하지 않고 도구를 표현력 있게** |
| R2 | **비용.** 하루 $8 이 3일 + 재실행이면 $50+ | `BudgetWatcher` 문턱, `total_cost_usd` | §2.7 의 3단 완화 ; mock 하루로 먼저 케이던스를 튜닝 ; 초과하면 PLAN §13 을 앞당긴다 |
| R3 | **컨텍스트.** 100회 넘는 툴콜에서 자동 컴팩션이 목표/최근 사실을 잃는다 | `get_context_usage().percentage` 급락 + 그 직후 모델이 이미 한 일을 다시 함 | 웨이크마다 목표 재주입 ; 리포트 크기 캡 ; 최악의 경우 하루를 **200틱 세그먼트 4개**로 나누고 세그먼트 경계에서 요약을 손으로 주입(단 그것은 Phase 2 의 기억을 앞당기는 것이므로 사전 등록에 적고 한다) |
| R4 | **mock 이 ServUO 가 아니다.** 오프라인에서 통과한 하루가 라이브에서 다른 실패를 낸다 | 캔드 하루 PASS ↔ B1 1일차 실패 | §7 의 "흉내내지 않는 것" 목록이 그 크기다. 첫 라이브 하루의 실패를 그 목록과 대조하는 것이 P1-F 의 첫 작업 |
| R5 | **anima2 수치 인용 오류.** §1.3 에서 하나(slip 공식) 발견했다 — 더 있을 수 있다 | — | 이 문서의 모든 상수는 `file:line` 을 달았고 §13 이 재확인 결과를 적는다. ServUO 를 인용하는 곳은 `../servuo` 원본을 직접 읽었다 |
| R6 | **먹이 스포너가 로머를 남긴다.** anima2 의 8회 사망일이 그 모양(`prey: 12 lost, 19 deleted`) | 분류 (i) | `stage_pinned_prey` 의 읽기 확인을 원문대로 ; 단일 포켓이라 `approach` 불필요 ; `prey_lost/deleted` 를 매 실행 기록 |
| R7 | **브릿지 재시작이 하루 중에 난다.** PoC 는 6턴이라 한 번도 안 났다 | `bridge_restarts > 0` | `ReconnectReflex` 가 감각 상태를 무효화 ; 분류 (l) ; 판정은 running max 와 함께 읽는다 |
| R8 | **`max_turns`/`max_budget_usd` 의미 미확정** | 응답이 갑자기 `error_max_turns` | 의존하지 않는 설계(§2.6) + P1-E 의 측정 완료 기준 |
| R9 | **모델 거부**(전투 문구). PLAN §8 이 예상해 둔 것 | `stop_reason == "refusal"` | 프롬프트에 게임 컨텍스트 명시(이미 "a character living in Britannia") ; 발생하면 `meta.json` 에 기록하고 문구를 조정 — 조정 자체가 실험 변경이므로 사전 등록에 적는다 |
| R10 | **하루가 3연속으로 안 붙는다**(첫날 통과, 둘째 날 실패) | — | 그것이 B1 이 3연속을 요구하는 이유다. anima2 도 "clean 630 다음 날 4번 사망"(§61.9)을 겪었고 **분산 자체가 발견**이었다. 3일이 다 다르면 4일차를 추가하지 말고 분산을 보고한다 |

---

## 13. 자기비평 반영 기록 — 2026-08-25

초안을 세 관점으로 다시 읽었다: **(a)** anima2/ServUO 인용 수치·시퀀스를 `file:line` 으로
재확인, **(b)** 우리 코드의 실제 계약(`protocols.py`, `ToolRunner`, `BodyLoop`, `report`)과
어긋나는 이름·가정, **(c)** 전사 하루를 턴 단위로 시뮬레이션했을 때 정의되지 않은 상태.
**31건**을 고쳤고 전부 본문에 반영했다 — 그중 (a)로 발견한 것 6건은 anima2 문서가 반복해서
인용해 온 수치가 원본과 달랐던 경우이고(§1.3), (b)로 발견한 것 12건은 이 명세가 **없는 코드를
있다고 가정**하고 있던 경우다.

| # | 관점 | 발견 | 반영 |
|---|---|---|---|
| C1 | (a) | anima2 가 붕대 slip 을 `toHeal * slips * 0.35` 로 여러 문서에서 인용하는데, 그것은 `Bandage.cs:529-536` 의 **AOS 분기**다. 이 샤드는 `Expansion.cfg:15 T2A` → 비-AOS → **`toHeal -= slips * 4`**. "melee 안 붕대는 무효"라는 결론의 정도가 과장돼 있었다 | §1.3 신설, §7.5 의 mock 은 정액 4, §9 프롬프트에서 배수 표현 제거 |
| C2 | (a) | 자가치료 시전 시간도 anima2 의 "약 16초"가 아니라 `Bandage.cs:726-736` 비-AOS 식으로 Dex 125 에서 **9.1초** | §1.3, §7.5 `BANDAGE_TICKS = 23`, §3.2 의 사이클 길이 계산, §9 "about nine seconds" |
| C3 | (a) | 비-AOS 자가치료량 `min/max = anatomy/5 + healing/5 + 3` / `anatomy/5 + healing/2 + 10` = **43–80** (`Bandage.cs:516-522`). 이 값이 있어야 "순손실이지만 무효는 아니다"를 계산할 수 있다 | §1.3, §7.5 |
| C4 | (a) | Ettin 은 anima2 문서가 인용한 적 없는 실제 값이 필요했다: `hits 82–99`, `damage 7–17`, 전리품 `Meager+Average` = `5d10+25` + `10d10+50` = **90–225골드** (`Ettin.cs:16-22,70-72`, `LootPack.cs:424-441`) | §1.3, §7.1, §8.5 의 `banked` 예측 근거 |
| C5 | (a) | `disruptThreshold = 0`(비-AOS)은 anima2 말이 **맞다** (`PlayerMobile.cs:3565-3571`) — 반증하지 않고 확인만 | §1.3 명시 |
| C6 | (b) | 초안은 리플렉스를 PoC 의 기존 seam `reflex(sensed, activity) -> Outcome \| None` 에 그대로 얹었는데, 그 시그니처로는 **리플렉스가 행동할 수 없다**(`loop.py:171-176` 은 반환된 Outcome 으로 활동을 끝낼 뿐이다) | §2.4 에서 `Reflex` 프로토콜을 새로 정의하고 `_tick` 을 대체한다고 명시 ; P1-B 의 산출물에 `loop.py 개정` 추가 |
| C7 | (b) | `BodyLoop.submit` 은 활동이 이미 있으면 **`RuntimeError`** 를 던진다(`loop.py:101-105`). 리플렉스가 바디를 쥔 동안 도구가 들어오면 그 예외가 `body_error` 로 새어 모델에게 하네스 오류처럼 보인다 | §2.4 규칙 2 — 큐(깊이 1)에서 대기, 도구 자신의 데드라인으로 제한, 만료 시 `interrupted` |
| C8 | (b) | `Outcome.kind` 는 `protocols.py:18-32` 의 **닫힌 frozenset** 이다. 초안이 쓴 `killed`/`no_offer` 가 거기 없어서 그대로 구현하면 검증에 걸린다 | §4 서두에 두 값 추가와 테스트로 잠근다고 명시 |
| C9 | (b) | 초안이 `judge.bank_deposit` 을 그대로 쓴다고 했는데, 그것은 `carried == 0` 을 요구한다(`judge.py:51-77`). 전사 하루는 **작업 자금을 들고 다니는 것이 정상**이라 매 판정이 실패한다 | §8.4 에서 `bank_deposit_min(obs, min_gold=1)`(상자 존재 + `banked ≥ 1`, `carried` 무관)을 새로 정의 ; Phase 1 판정식은 `deaths == 0 and banked_final > 0` |
| C10 | (b) | `Observation` 에 `war`/`combatant`/`recent_damage`/`buffs` 가 **없다**(`contract.py:417-487`). 브릿지는 이미 보내고 있다(`lib.rs:650-683`) | 패치 8 신설(§1.1), P1-A 완료 기준에 왕복 테스트 |
| C11 | (b) | `SensedBody.observe()` 는 **유일한 observe 경로**여야 한다(`sensed.py:121-140`). B1 의 먹이 감시 스레드가 `body.observe()` 를 부르면 저널 델타를 훔친다 | §8.2 — 감시 스레드는 `loop.snapshot()` 만 읽는다고 명시 |
| C12 | (b) | `SensedBody.record_action` 은 도구 단위로만 불린다(`sensed.py:246-263`). 리플렉스 행동은 `[last actions]` 에 안 남는다 | §6 `[reflexes]` 줄을 별도 섹션으로 신설 — 리플렉스를 `[last actions]` 에 섞으면 다섯 칸이 붕대로 차서 모델이 "내가 뭘 했나"를 잃는다 |
| C13 | (b) | `scripts/replay.py` 는 `tool_calls.jsonl` 만 재적용한다(`replay.py`). 리플렉스가 스스로 행동하면 리플레이가 결정적이지 않다 | §10 `reflex.jsonl` 신설 + `test_replay_phase1.py` |
| C14 | (c) | **시뮬레이션에서 정의되지 않았던 상태 1**: 리플렉스가 붕대 시퀀스를 도는 중에 `player.dead` 가 되면? `SurviveReflex` 는 커서를 열어 둔 채 죽는다 | §3.1 우선순위로 `RecoverDeathReflex`(90) 가 `SurviveReflex`(70) 를 선점하고, `RecoverDeathReflex` 의 `cursor` 단계가 `TargetCancel()` 을 보낸다(`recovery.py:138-139`) — 원본이 이미 그 순서였다 |
| C15 | (c) | **정의되지 않았던 상태 2**: 커서에 아이템이 든 채(`held`) 죽으면? ServUO 는 커서 아이템을 시체가 아니라 가방/발밑에 떨어뜨린다 | `ReconnectReflex`/`RecoverDeathReflex` 둘 다 `held=None` 으로 초기화한다고 §3.2 에 명시 ; `[in hand]` 가 죽은 뒤 거짓말을 하지 않는다 |
| C16 | (c) | **정의되지 않았던 상태 3**: `attack` 이 진행 중인데 대상이 **다른 무언가에게** 죽으면 `killed` 로 반환할지 | `mobiles` 에서 사라졌고 `corpse_of.killed == 대상` 이면 `killed` 로 반환하되, **`sensed.attacked` 에 우리가 있는지와 무관하게** 문구에 `(you were fighting it)` 를 붙인다. 시체 소유권은 `[corpses]` 가 따로 말한다(§6) |
| C17 | (c) | **정의되지 않았던 상태 4**: 하루가 끝났는데(`day_over`) 리플렉스가 바디를 쥐고 있으면? 부활 중일 수 있다 | §2.3 — `day_over` 는 모델 응답을 기다리지 않지만, **판정 전에 활성 리플렉스가 있으면 최대 `DAY_GRACE_TICKS 150`(60초) 동안 마무리를 기다린다**. 그 뒤 `loop.stop()`. 대기 여부와 시간을 `meta.json` 에 기록 |
| C18 | (c) | **정의되지 않았던 상태 5**: 모델이 도구를 하나도 안 부르고 텍스트만 답하면 `receive_response()` 가 즉시 끝나고, 다음 이벤트가 `idle` 뿐이면 45초를 잔다. 나쁘지 않지만, **모델이 "기다리겠다"고 말만 하고 끝난 경우**와 구분이 안 된다 | §4 `wait_for_event` 도구가 그 의도를 표현하는 방법이고, §5 `ProgressWatcher` 가 아무 일도 안 일어난 구간을 잡는다. 툴콜 0회 응답이 3연속이면 `LoopWatcher` 도 발화하도록 조건에 추가 |
| C19 | (c) | **정의되지 않았던 상태 6**: 시체를 루팅하는 중에 새 적이 붙어 `SurviveReflex` 가 발화하면 `LootActivity` 가 **커서에 아이템을 든 채** 끊긴다 | `LootActivity.finish()` 가 모든 종료 경로에서 `held` 가 있으면 가방으로 `Drop` 을 한 번 시도한다(`loop.py:213-219` 의 `finish` 계약을 그대로 사용 ; anima2 도 같은 규율 — `hunt.py:119-128` "모든 give-up 경로가 `_advance` 를 지나 `Drop` 을 먼저 끝낸다") |
| C20 | (a)/(c) | 초안은 `_WEDGE_TICKS = 240`(`village.py:1066`)을 `StuckReflex` 에 그대로 쓰려 했는데, 그 값은 **운영자 알람 주기**이지 개입 시점이 아니다. 240틱 = 96초를 벽에 대고 서 있게 된다 | §3.2 에서 리플렉스는 **60틱(24초)**, 감시기는 원문 240틱으로 분리하고 그 이유를 적음 |
| C21 | (b) | `ToolRunner` 는 `judge` 를 매 도구 뒤에 부르고 `banked`/`passed` 만 기록한다(`runner.py:184,248-256`). Phase 1 은 `deaths`·`kills` 도 매 행에 필요하다 | §8.3 `day.jsonl` 을 웨이크 단위로 따로 두고, `tool_calls.jsonl` 은 PoC 형식을 **바꾸지 않는다** — 두 프로젝트의 행을 나란히 읽을 수 있어야 한다 |
| C22 | (c) | 초안의 `attack` 은 대상이 죽으면 끝났는데, **`pinned` 가 아닌 생물이 도망가면** 무한히 쫓는다 | §4 — `max_seconds`(기본 60) 예산이 그것을 자른다 ; `timeout` 문구가 대상 HP 와 거리를 말한다. anima2 는 이것을 `[Set CantWalk true` 로 세계 쪽에서 해결했고 우리 B1 도 그 픽스처를 쓰지만, 도구는 픽스처를 가정하지 않는다 |
| C23 | (b) | 초안이 "`BodyLoop.events` 는 PoC 에 이미 있다"고 썼는데 **없다**. POC-IMPL §4 가 자리로 예고했을 뿐, 구현된 `BodyLoop.__init__` 에는 `reflexes` 만 있다(`body/loop.py:64-90`) | §2.2 — P1-B 가 새로 만든다고 고쳐 쓰고, `maxsize`/드롭 카운터를 명시 |
| C24 | (b) | **이벤트 큐의 소비자가 둘**이다(컨트롤러 웨이크 + `wait_for_event` 도구). 하나의 `Queue` 를 둘이 읽으면 서로의 이벤트를 훔친다 — POC-IMPL §D6 의 저널 델타와 같은 병 | §2.2 — 큐가 아니라 `publish`/`subscribe` **팬아웃** |
| C25 | (b) | `make_report_fn` 의 `state["prev"]` 와 `advance_cursor()` 는 **단일 스레드를 가정**한다(`tools/v0.py:70-93`). Phase 1 은 도구 워커와 컨트롤러가 둘 다 부른다 | §6 — 클로저에 `threading.Lock`, 렌더+커서 전진을 원자적으로 |
| C26 | (b) | `EquipActivity`/`LootActivity` 가 `PickUp` 으로 커서를 채우는데, `SensedBody.note_lift` 를 부르는 것은 PoC 에서 `PickUpActivity` 뿐이다(`sensed.py:350-370`). 안 지나면 `[in hand]` 가 거짓말을 하고 `pick_up` 이 두 번째 lift 를 허용한다 | §4 — 커서를 쓰는 모든 활동이 `note_lift` 를 지난다고 명시 |
| C27 | (b) | `Backend` 프로토콜에 `run_episode` 밖에 없고 `EpisodeResult.stop` Literal 에 하루의 정상 종료가 없다 ; `Scenario` 에도 `day_ticks` 가 없다 | §2.3 — `run_day` 추가, `stop` 에 `"day_over"`, `Scenario.day_ticks: int \| None = None`(None 이면 PoC 모드) |
| C28 | (c) | **정의되지 않았던 상태 7**: 리플렉스가 발행한 걸음도 `SensedBody.act` 에서 은행 상자를 닫는데(`sensed.py:134-153`), 리포트는 "네가 걸어서 닫혔다"고 말한다. 모델은 걷지 않았다 | §3.2 — `closed_reason = "walked (survive fled)"` 처럼 주체를 넣는다 |
| C29 | (c) | **정의되지 않았던 상태 8**: `StuckReflex`(60틱)와 `WalkToActivity` 자신의 스톨 처리(6틱 + 재발행 + 탐욕 폴백, `body/activities.py:61-70`)가 겹친다 | §3.2 — 겹쳐도 되고, 그때 `walk_to` 는 `blocked` 가 아니라 `interrupted: stuck …` 로 돌아온다고 확정 |
| C30 | (b) | POC-IMPL §10.3 은 "GM 을 닫고 에이전트를 시작한다"를 **신뢰 경계**로 세웠는데, B1 은 하루 내내 GM 이 살아 있어야 한다. 초안은 그 충돌을 언급하지 않았다 | §8.2 — GM 이 하루 동안 할 수 있는 일을 먹이 3종 명령으로 고정하고, 캐릭터 시리얼 대상 명령을 래퍼가 `AssertionError` 로 막고, `gm_commands.jsonl` 에 전부 기록 |
| C31 | (a) | `NO PROGRESS` 창을 "`_QUIET_TICKS × 6`" 이라고만 쓰고 값을 안 적었다. `_QUIET_TICKS = 40`(`village.py:1001`) → **240틱**. 예시 문구도 300 으로 잘못 적혀 있었다 | §5 표와 예시 문구를 240 으로 |

반영하지 않은 비평 하나(기록):

- "`vendor_buy` 의 `OFFER_REOPEN_ATTEMPTS 4` 도 §1.2(d) 의 평생 상한 아니냐" — **아니다.**
  그 예산은 도구 호출 하나 안에서만 살고 호출이 끝나면 리셋된다. 같은 상인에게 다시 갈지는
  모델이 정한다. anima2 가 데인 것은 예산의 존재가 아니라 예산이 **에이전트의 수명**과 같은
  범위에 있었다는 것이다.
