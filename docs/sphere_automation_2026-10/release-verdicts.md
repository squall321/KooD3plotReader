# 판 올릴 때 sphere 회귀가 필요한가 — 판정 원장

상류(pykoocae 세션)가 판을 굽기 전에 "sphere 회귀 필요한가" 를 묻는다.
이 파일은 **그 판정을 어떻게 재는지** 와 판별 기록을 남긴다.
v41~v51 판정은 메시지로만 보내 근거가 남지 않았다 — v52 부터 여기에 적는다.

## 재는 법 — 통로 넷을 다 본다

상류가 알려주는 범위는 **Python 모듈 기준**이다. 그것만으로는 모자라다.
sphere 로 들어오는 통로는 넷이고, 넷을 다 막아야 "불요" 다.

1. **`python/koo_sphere_report` 자체** — `git diff --stat <범위> -- python/koo_sphere_report`
2. **의존 여섯** — `koo_deep_report` 의
   `core/{binout_reader,contact_map,contact_metrics,energy_flow_builder}.py` · `ontology/emit.py`
   · **`core/keyword_fields.py`**(2026-11-27 추가, 아래 「공용 분해기」)
3. **전이 의존** — `emit` 은 `package.py` 를 import 하고, 런타임에 `sphere.py`·`impact.py` 를
   부른다. **`ontology/` 디렉터리 전체**를 봐야 한다. `emit.py` 하나만 보면 놓친다.
4. **분석기 산출 폴더 전체** — `analysis_result.json` 의 키뿐 아니라 **파트별 CSV 가
   새로 생기는지까지** 본다. sphere 는 JSON 만 읽지 않는다. 모듈도 JSON 키도 안
   바뀌었는데 **sphere 가 읽는 값이 생길 수 있다.**
   `loader.py` `load_simulation_result()` 는 `metadata.analyzed_parts` 의 **파트
   번호마다** `stress/part_{pid}_von_mises.csv`(726행) ·
   `…_max_principal_stress.csv`(732) · `…_min_principal_stress.csv`(735) ·
   `strain/part_{pid}_eff_plastic_strain.csv`(748) 를 **있으면 읽는다**(`exists()`).
   파일이 생기는 순간 값이 실린다 — 아무 코드도 안 바뀌어도.

### 통로 4 에서 헷갈리기 쉬운 자리

- sphere 는 **`stress_history` 키를 안 읽는다**(`koo_sphere_report/` 참조 0건).
  **그런데 거기서 "통로가 없다" 로 가면 틀린다** — 같은 값이 **파트별 CSV** 로 들어온다.
  나는 v52 판정에서 바로 이걸 틀렸다(아래 정정). `grep <키>` 가 0건인 것은
  "그 키를 안 읽는다" 까지만 말해 준다. **파일 시스템 경로도 세어야 한다.**
- CSV 에는 **요소 종류 열이 없다.** sphere 는 그 파트가 빔인 줄 모른다.
  deep 은 `stress_history[].element_type` 으로 「빔 · 적분점 최대」 표식을 달지만,
  sphere 의 CSV 경로에는 그 정보가 오지 않는다.
- sphere 가 읽는 `element_type` 은 **`hotspot_clusters[]` 항목의 것 하나**다
  (`report/html_report.py:481` → `meta["et"]`). `PartTimeSeriesStats.element_type`
  (= `stress_history` 쪽)과 **다른 필드**다. 이름이 같아서 섞기 쉽다.
- 같은 파일이 바뀌었다고 겹친 게 아니다. `UnifiedConfigParser.cpp` 는
  render job 분기(~924행)와 `hotspot_clusters` 분기(~985행)가 한 파일에 있다.
  **분기까지 내려가 봐야** 한다.

### 왜 상류 발표를 그대로 믿지 않는가

**v47 에서 발표 범위가 틀렸다** — `f218f49` 가 내 `report/html_report.py` 를
51줄 바꿨는데 범위에 없었다. 그 뒤로 매 판 내 경로로 직접 잰다.
상류를 의심하는 게 아니라, 남의 작업이 내 파일을 스치는 걸 남이 알기 어렵다.

## 기록

### 누가 무엇을 보는가 (2026-12-04 합의)

v59 에서 **상류 꾸러미가 sphere CLI 절을 잃은 적이 있다.** v58 에는 `sphere_cli/`
가 있어 `koo_sphere_report --from-json` 을 돌렸는데, v59 는 `brief_campaign` 을
직접 import 하는 꼴로 바뀌어 **내 `__main__` 의 `beside` 한 줄을 타지 않았다.**
그 줄이 지워져도 꾸러미는 「어긋남 0」 을 냈을 것이다. 실제 구멍은 없었지만
(내가 배포 SIF 로 직접 확인했다), **둘 다 상대가 본다고 여길 수 있는 상태**였다.

| 보는 것 | 주체 |
|---|---|
| sphere CLI 경로(`--from-json` → 브리프 파일 · `report.brief.json` 없음 · 출처 sha256 · 「브리프 0개」 기준선) | **상류 판정 꾸러미** — 다음 판부터 늘 넣는다 |
| 그 위 한 겹(각인 · SIF 안 임포트 · 이름 · 상류 산출 대조) | **나** — `.work/sphere_release_check/thin_check.sh <판> <앞판>` |
| 네 지점 × 두 SIF 해시 | **나** |

겹치는 것은 괜찮다. **빈칸이 없는 것**이 중요하다 — 검사는 「있다」 보다
「누가 본다」 가 정해져야 산다.


### v52 — `226eca7..d2f0d6b` · **회귀 불요** (2026-11-21)

빔 파트 응력 이력 + `--view-fit target`. 발표 범위가 **정확했고**, 통로 넷 모두 막혀 있었다.

| 통로 | 결과 |
|---|---|
| 1 `koo_sphere_report` | 0건 |
| 2 의존 다섯 | 0건 |
| 3 `ontology/` 전체 | 0건 (`package`·`sphere`·`vocabulary` 포함) |
| 4 `stress_history` **키** | sphere 참조 0건 — 이 키로는 안 들어온다 |
| 4 **파트별 CSV** | ⚠️ **통로가 있다** — 아래 정정 참조. 결론은 그대로 |
| 4 `hotspot_clusters[].element_type` | 생산 코드(`UnifiedAnalyzer.cpp`) 0건. `UnifiedConfigParser.cpp` +27 은 render job 분기. `AnalysisResult.hpp` 2줄은 주석뿐 |
| 솔리드 전용 덱 | `element_type` 을 비었을 때 안 쓰는 설계 → 기준 캠페인 출력 종전과 같음 |

**앞으로 걸릴 자리.** 빔은 지금 스냅샷에서 빠져 있어 안 겹쳤다. 나중에
**핫스팟 군집이 빔을 품으면** sphere 는 `"beam"` 을 `meta["et"]` 로 그대로 싣고
솔리드와 같은 자로 세운다 — 적분점 극값을 요소 표면값처럼 읽는 꼴이다.
그때는 sphere 쪽 표식을 같이 고쳐야 한다. 상류에 통보를 요청해 두었다.

**배포 확인(11-21 11:4x UTC).** 상류 주장(헤드리스 `75b03b9d` · GUI `992a0a64`,
네 곳 같음)을 직접 세어 **여덟 모두 일치**했다 — `/opt/apptainers`,
`/data/SmartTwinPostprocessor`, `KooSlurmInstallAutomationRefactory/apptainer/compute-node-images`,
빌드 원본 `apptainer/`. SIF 안(`--no-home` · `PYTHONNOUSERSITE=1`) 에서 각인 `d2f0d6b`,
sphere 임포트 6/6, 흐름 캐시 schema 4, `--parallel-runs`·`--yield-map`·`--viewer`·`--hotspot-part`
노출 확인. **노드 로컬 `/opt/apptainers`(node001·002·viz)는 여전히 옛 판** — VM 셋 다
응답 없음. 네 지점은 전부 이 머신이라, 노드는 뜨는 대로 따로 바꿔야 한다.


#### 정정 (11-21, bf 지적) — 「통로 자체가 없다」 가 틀렸다

위 판정에서 `stress_history` 키의 sphere 참조가 0건인 것을 보고 **「빔 값이
sphere 로 올 길이 없다」 로 결론**했다. 키는 맞지만 결론이 틀렸다.
**sphere 는 파트 응력을 JSON 이 아니라 파트별 CSV 로 읽는다.**

기전 (`/data/koopark/Post_v52/{v51,v52b}/ua_eb` 산출물로 확인).

- `analyzed_parts` 는 **두 판 모두 `[1,2,3,4]`** — 빔 파트 4 가 v51 에도 있었다.
  `UnifiedAnalyzer.cpp`(v52 변경 0건)가 이 목록을 `stress ∪ strain ∪ motion`
  합집합으로 세우고, **운동 작업이 이미 빔을 넣고 있었다.**
- v51 산출에는 `part_4_*.csv` 가 **없다** → sphere 의 `exists()` 가 거짓 → `None`.
- v52 산출에는 **넷이 생긴다**(`von_mises` · `max_principal_stress` ·
  `min_principal_stress` · `eff_plastic_strain`) → `exists()` 가 참 → **값이 실린다.**
  bf 실측: 파트 4 응력 피크 `999.5647325`, 파트 1~3 은 두 판이 같음.
- 까닭은 v52 가 빔 이력을 `result.stress_history` · `max_principal_history` 에
  합치고(`mergeBeamResults`), CSV 내보내기 루프
  (`examples/unified_analyzer.cpp:300`)가 그 이력을 **요소 종류를 가리지 않고**
  순회하기 때문이다.

**「회귀 불요」 는 그대로 선다** — 통로가 있다는 것과 이번 판에 걸렸다는 것은 다르다.

- 적분점 응력이 없는 덱의 산출 폴더는 v51 과 **바이트까지 같다**(각인 셋 제외).
  bf 가 판정 꾸러미 다섯 덱(Test_006 170 · DynaAnalysis 28 · case_shell 6 ·
  두꺼운 셸 283 · airbag 487 파일)을 CSV 까지 맞대 **어긋난 것 0**.
- `/data` 2,476 폴더 중 BEAMIP > 0 인 덱은 **ElasticBeam 하나**뿐이고 sphere
  캠페인이 아니다. 기준 캠페인(솔리드 전용)에는 해당이 없다.

**아직 아무도 안 돌려 본 자리.** 적분 빔(BEAMIP > 0)이 든 덱으로 캠페인을 돌리면
v52 부터 그 빔 파트의 σ_vm · σ1 · σ3 · ε_p 가 sphere 에 실린다
(`models.py:268` peak_stress → `json_report.py:162` · `html_report.py:232`).
**CSV 에 요소 종류 열이 없어 sphere 는 그게 빔인 줄 모른다** — 적분점 극값을
솔리드 표면값과 같은 자로 세우고, 항복 한계가 있으면 **안전율까지 그 자로 낸다.**
`stress_ts.elem` 의 번호는 빔 요소 번호다. 그런 캠페인이 생기면 sphere 쪽 표식과
안전율 적용을 먼저 고쳐야 한다.

**빔 값 자체의 근거 한계**(bf). 유일한 실덱 ElasticBeam 의 전단 · 소성 워드가
전부 0 이라, 값으로 확인된 것은 **축응력 · 축변형률 자리뿐**이다. 전단 · 소성
자리는 lasso-python 2.0.3 배치를 따른 것이고 실덱 검증이 없다.


### v53 — `873a153..c19be5e` (21커밋) · **회귀 불요** (2026-11-22, 배포 전 판정)

묵은 결함 정리. **이번 판은 성격이 다르다** — v52 까지는 sphere 가 읽는 값이 안
바뀌었지만, v53 은 **일부 덱에서 실제로 바뀐다.** 그래도 내 캠페인은 비켜간다.
훑기 결과를 받아 적지 않고 **덱 머리말을 직접 읽어** 판정했다.

| 상류 항목 | sphere 에 걸리나 |
|---|---|
| ① 솔리드 적분점 **여덟 자리** 덱의 파트 이력 → 적분점 극값 | **걸릴 수 있는 유일한 항목.** 내 캠페인은 전부 **한 자리** → 해당 없음 |
| ② 겉면 응력·변형률 = 값 실린 적분점 평균 텐서 | sphere 는 `surface/` 를 **안 읽는다** (`loader.py` 참조 0건) |
| ③ 겉면 변형률 침식 면 제외 · 전멸 시 NaN | 같음 — 안 읽는다 |
| ④ `parts` · `deep --parts` 가 이제 실제로 먹는다 | sphere 는 `parts` 를 **분석기에 안 넘긴다**(읽기만 한다). `post_analyze.sh --parts` 는 **직접 넘길 때만** 걸리고 기준 캠페인 YAML 에 `parts:` 가 없다 |
| ⑤ deep 의 `global_unmeasured` → None | deep 쪽 · 현 자료에 없는 잠복 꼴 |
| ⑥ 단면 렌더(SW · LS-PrePost) | sphere 에 **렌더 경로가 없다** |

**①을 구조로 못박은 근거.** sphere 캠페인 셋의 d3plot 머리말을 직접 읽었다 —
`Test_005_Fibonacci_100` · `Test_001_Full26_1Step` · `Test_006_Fibonacci_6deg`
모두 **`NV3D=13` = `7 + NEIPH(6)` → 적분점 한 자리**, `nel8=45,457` ·
**`nel2=0`(빔 없음)** · **`nel4=0`(셸 없음)**. 여덟 자리(`8 × (7+NEIPH)` = 104)가
아니므로 ①은 **훑기 결과와 무관하게** 걸릴 수가 없다. 도구 `.work/v53_check/nv3d.py`.

**다음 판부터 ①을 매번 다시 재야 한다.** 「전에 안 걸렸으니 이번에도」 가 안 통한다 —
캠페인 덱이 바뀌면(적분점 여덟 자리 솔리드, 또는 빔이 든 덱) 그 순간 걸린다.
덱 머리말 한 줄로 끝나는 확인이니 거르지 않는다.

**④는 남에게 걸릴 수 있다.** 그동안 `--parts` 를 넘기고도 **말없이 무시돼** 전 파트를
받던 캠페인이 있었다면, v53 부터는 실제로 줄어든다. 내 캠페인은 아니지만, 다른
캠페인을 돌리는 쪽은 자기 설정을 봐야 한다.

**정정 받음.** 위 「빔 값의 근거 한계」 에 적었던 `lasso 2.2.6` 은 틀렸다 —
설치된 판은 **`lasso-python 2.0.3`** 이다(SIF 안에서 확인). bf 지적.


### v54 — `9b3c081..da81ad3` · **회귀 불요** (판정은 **배포 뒤**, 2026-11-23)

**이 판은 배포 요청이 제 쪽을 거치지 않았다.** 배포·확인이 끝난 뒤 알림으로 알았고,
그래서 아래 판정은 소급이다. 통로가 깨끗해서 결과적으로 문제는 없었지만,
원장에 사실대로 적는다 — 관례는 **굽기 전** 판정이다.

| 통로 | 결과 |
|---|---|
| 1 `koo_sphere_report` | 0건 |
| 2 의존 다섯 | 0건 |
| 3 `ontology/` 전체 | 0건 |
| 4 분석기 산출(파트 CSV · `analysis_result.json`) | **0건** — 바뀐 C++ 일곱은 전부 렌더·단면렌더다 |

바뀐 C++: `UnifiedAnalyzerRender.cpp` · `LSPrePostRenderer.cpp` ·
`TargetFringeRange.{h,cpp}` · `NodalAverager.{hpp,cpp}` ·
`ShellLayerLayout.hpp`(신규). 마지막 것은 셸 층 배치라 파트 CSV 에 닿을 수 있어
포함 관계를 확인했다 — **`render/` · `section_render/` 에서만 쓰이고**
`SinglePassAnalyzer` · `unified_analyzer.cpp` · `UnifiedAnalyzer.cpp` 어디에도
들어가지 않는다. 더해 내 캠페인 셋은 `nel4=0`(셸 없음)이다.

### 대기 중인 로컬 커밋 `6d4e947` (deep `_aggregate` 0.0 → None) · **통로 없음**

파트에 없는 시계열을 0.0 대신 None 으로 두고 `result.json` 의 `peak_strain` ·
`peak_acc_mag` 를 null 로 내는 변경. **sphere 에 통로가 없다.**

- `_aggregate` 는 `koo_deep_report/__main__.py` 에 있다 — **sphere 가 import 하는
  다섯에 없다**(`core/{binout_reader,contact_map,contact_metrics,energy_flow_builder}` ·
  `ontology/emit`).
- **sphere 는 deep 의 `result.json` 을 읽지 않는다.** 읽는 것은
  `analysis_results/<run>/analysis_result.json`(`loader.py:694`)과 파트별 CSV 다.
- sphere 에도 `peak_strain` 이 있지만 **출처가 다르다** —
  `part_<pid>_eff_plastic_strain.csv`(`json_report.py:166` 주석에 명시).
  이름이 같아서 섞기 쉬운 자리다.
- sphere 쪽은 이미 None 을 제대로 다룬다(`analyzer.py:134` ·
  `terminal.py:80` 의 `is not None` 검사, `json_report.py:172` 의 "실제로 실린
  값에만 별칭을 건다").


### v55 — `0bf9ae9..a42043b` (3커밋) · **회귀 불요** (2026-11-23, 굽기 전 판정)

**처음으로 통로가 비어 있지 않았던 판이다.** 상류가 후보를 스스로 짚어 왔고
(`a42043b` 가 세트 리포트 피크를 바꿀 수 있다 · 내 `html_report.py:344` 가 그걸
읽는다), 실제로 **`set_reports` 산출물이 있었다** — `Test_006_Fibonacci_6deg` 의
1,144런 중 **12런**(`Test_005` · `Test_001` 은 0). "세트가 없다" 로 끝낼 수 없었다.

**다만 그 12개는 캠페인 설정이 아니라 내 시험 잔재다**(아래 「산출물 위생」).

**갈림은 `set_type` 이 아니라 `metric_source` 다.** 바뀐 두 분기가 거기 걸려 있다.

- 세그먼트: `sr.metric_source == "segments" && !sr.parent_elem_idx.empty() && nv3d >= 7`
  (`UnifiedAnalyzer.cpp:1601`)
- 절점: `sr.metric_source == "nodes" && !sr.resolved_node_idx.empty()`

내 세트 12개는 **`set_type = part` · `metric_source` 없음 ·
`resolved_parts = [2,3,15]`** 이다. 둘 다 아니라 **바뀐 루프가 돌지 않는다.**
그래서 「피크가 지운 부모의 0 이나 −1 이던 세트라면 바뀐다」 는 조건은
**따질 필요조차 없다** — 파트 세트는 그 경로를 타지 않는다.

더해 세그먼트 CSV 의 상태별 행이 바뀌는 것도 안 닿는다 —
`_set_report_payload`(`html_report.py:803`)는 **`metrics.json` 만 스캔**하고
세그먼트 CSV 를 읽지 않는다.

나머지 둘: `fb89eb6`(part_section_renders) → sphere 에 렌더 경로 없음.
`ac69f81`(D3plotWriter, `MAXINT < -10000` 삭제 표) → 작성기는 시험 전용.

**다음에 다시 재야 하는 조건.** 세그먼트 세트나 절점 세트를 쓰는 sphere 캠페인이
생기면 이 판정은 무효다. 지금은 파트 세트뿐이라 비켜갔을 뿐이다.

**덱 성질 기록.** 캠페인 셋 모두 `MAXINT = -10003` → **삭제 표가 있는 덱**이다
(`nel8=45,457` · `nel2=0` · `nel4=0` · `NV3D=13`). 침식이 실제로 일어나는 덱이라,
지운 요소를 다루는 변경은 앞으로도 통로 후보로 본다.


#### 산출물 위생 — Test_006 의 set_reports 12개는 시험 잔재다

v55 판정 중에 찾았다. 저 12개의 `_custom_report_ua.yaml` 이 세트 파일로
**덱의 `DropSet.k` 가 아니라 `/tmp/claude-1000/…/scratchpad/cr_test/sets.k`** 를
가리킨다 — 커스텀 리포트 개발 때 내가 쓴 **던지기 파일이고, 지금은 없다.**

- 그래서 `resolved_parts = [2,3,15]` · `missing_parts = [999]` 다. 덱의 실제
  `*SET_PART_LIST_TITLE`(SID 1)은 **파트 1~22** 로 숫자가 전혀 다르다.
  `999` 는 「메시에 없는 파트」 경로를 태우려고 내가 넣은 값이다.
- **1,144런 중 12런에만** 붙어 있다. 지금 `report.json` 은 `set_report: None`
  (그 기능보다 먼저 만든 리포트)이지만, **Test_006 으로 sphere 를 다시 돌리면
  `_set_report_payload` 가 이 12개를 긁어 「PKG core」 를 결과처럼 싣는다.**
  12/1144 이라 세트 탭이 듬성듬성하고, 없는 파트 999 가 섞인 시험값이다.

**판정에는 영향이 없다** — 갈림은 `metric_source` 이고 출처와 무관하다.
다만 기준 캠페인 안에 결과처럼 보이는 시험 흔적이 남아 있는 것은 따로 치울
일이다. `/data` 쓰기라 **사용자 승인 뒤에** 손댄다.


### v56 — `9e9b667` 침식 절점 제외 · **회귀 불요** (2026-11-27, 굽기 전 판정)

상류 예고: 침식 덱에서 떨어져 나간 절점(지운 요소에만 속한 절점)을 운동 지표에서
뺀다. `MotionAnalyzer`(파트 운동 CSV)와 세트 리포트 절점 세트가 대상이고, 파트가
통째로 지워진 상태는 0 이 아니라 NaN 이 된다.

**이 판은 통로가 열려 있다.** sphere 는 `motion/part_{pid}_motion.csv` 를 읽는다
(`loader.py:784`). 그래서 「통로가 없다」 로 끝낼 수 없고, **입력이 비었는지**를
재야 한다. 앞선 판정들과 성격이 다르다 — 구조가 아니라 **실측**이 근거다.

**덱 설정으로는 걸린다.** `*CONTROL_TIMESTEP` 의 **`ERODE = 1`** · `DTMIN = 1e-10`.
(`*MAT_ADD_EROSION` · `FAIL` · `DAMAGE` 는 0 이고, 덱의 `EROD` 4건은 전부 주석
필드 이름표였다.) 상류가 "침식 덱에서만 바뀐다" 고 할 때, **내 덱은 침식이 허용된
덱**이다. 설정만 보고 넘기면 안 되는 자리였다.

**실측으로는 안 걸린다 — 죽은 요소가 0개다.** d3plot 의 요소 생존 표
(`element_solid_is_alive`)를 직접 읽었다. 도구 `.work/v53_check/alive.py`.

| 캠페인 | 런 | 생존 표 | 한 번이라도 죽은 요소 |
|---|---|---|---|
| Test_006_Fibonacci_6deg | 최악 각도 5 + 1 | 992 × 45,457 | **0개** (6런 모두) |
| Test_005_Fibonacci_100 | 1 | 992 × 45,457 | **0개** |
| Test_001_Full26_1Step | 1 | 992 × 45,457 | **0개** |

최악 각도는 캠페인 `report.json` 에서 peak-G 상위 3(최대 1,453,971 G)과 응력 상위
3(최대 σ 5,748)을 골랐다 — 침식이 날 곳이라면 거기다. 전부 0 이었고, 해석은 정상
종료에 `Problem time = ENDTIM(1e-3)` 이다.

→ **지운 요소가 없으니 떨어져 나간 절점도 없다.** 운동 지표 변경은 내 캠페인에서
값을 바꿀 수가 없다.

**커밋(`9e9b667`)을 보고 낸 최종 판정.** 통로 1·2·3 은 0건. 통로 4 에서 바뀐 것은
`MotionAnalyzer.{hpp,cpp}`(내 운동 CSV 생산자) · `UnifiedAnalyzer.cpp` +6 ·
`LiveNodes.hpp`(신규) · `TargetFringeRange.{h,cpp}`(렌더, 내 것 아님)이다.

**실측 부재보다 강한 근거가 있다 — 전부 생존 경로가 손대지 않은 코드다.**
`MotionAnalyzer` 의 모든 사용처가 `if (alive && !(*alive)[node_idx]) continue;`
꼴이고, NaN 분기도 `else if (alive)` 안에 있다. 그래서 `alive == nullptr` 이면
루프 본문이 **종전과 똑같다**(누적 순서도 안 바뀌어 부동소수 끝자리도 그대로다).
그리고 `LiveNodes::forState()` 는 **삭제 목록 다섯이 모두 비면 `nullptr`**
(`LiveNodes.hpp:36`)이다.

내 덱에서 그 다섯이 비어 있음은 이렇게 확정된다.

| 목록 | 근거 |
|---|---|
| `deleted_solids` | **실측 0** — 992상태 × 45,457요소, 8런 |
| `deleted_nodes` | `MAXINT = -10003` → **MDLOPT 2 = 요소 삭제 표**, 절점 삭제 자료가 파일에 없다 |
| `deleted_beams` | `nel2 = 0` — 요소가 없다 |
| `deleted_shells` | `nel4 = 0` — 요소가 없다 |
| `deleted_thick_shells` | `nelt = 0` — 요소가 없다 |

→ `forState` 가 **모든 상태에서 `nullptr`** 이므로 운동 CSV 는 비트 단위로 같다.

`UnifiedAnalyzer.cpp` +6 은 `computeDirectSetMetrics` 의 **절점 세트 분기**다
(v55 에서 내 세트가 `metric_source=part` 라 그 경로를 안 탄다고 확인했다).
역시 `alive &&` 보호가 걸려 있다.

**다음 판부터 다시 재야 하는 것.** 이 판정은 **덱에 매여 있다.** 침식이 실제로 나는
덱으로 캠페인을 돌리면 v56 부터 파트 운동 CSV 가 달라지고 내 `peak_g` ·
`avg_acc_mag` · `max_disp_mag` 가 함께 움직인다. 생존 표 한 번 읽으면 끝나는
확인이니 거르지 않는다.


#### 공용 분해기로 갈아탔다 — 의존이 다섯에서 여섯으로 (2026-11-27)

`_deck_density` 의 고정폭 카드 분해를 내 사본(`_mat_fields`)에서 상류 공용 함수
`koo_deep_report.core.keyword_fields.card_fields`(`f64f1b4`)로 바꿨다.

**사본을 둔 까닭과 걷은 까닭.** 처음에는 `_read_fields` 가 사사로운 함수여서
가져다 쓰지 않았고, 의존을 늘리면 **이 원장의 통로 2·3 범위가 넓어진다**는 것도
이유였다. 공용화되면서 첫 이유가 사라졌고, 남은 비용은 받아들였다 —
**같은 덱을 두 도구가 다르게 읽는 위험이 더 나쁘다.** 사본은 언젠가 갈라진다.

**그대로 꽂으면 안 되는 교체였다.** `card_fields` 는 **패딩을 하지 않는다**
(`['Steel']` 처럼 길이 1, 빈 줄은 `[]`, 끝의 빈 칸은 떼어낸다). 내 사본은 8칸으로
채우고 있었으므로 `f[1]` 을 그냥 읽어도 됐지만, 갈아탄 뒤로는 **한 단어짜리 재료
제목(`Steel` · `PCB` · `Cu`)에서 IndexError** 다. `len(f) >= 2` 를 더하고 그
경우를 시험으로 박았다(시험 7개, sphere 전체 194개 통과).

**못 들여오면 사본으로 돌아가지 않는다.** 소프트 임포트가 실패하면 밀도를 **못
읽은 것으로 둔다** — 호출측이 「단위계를 판정하지 못했습니다」 사유를 남긴다.
몰래 다른 규칙으로 읽는 것보다 판정을 못 했다고 말하는 쪽이 낫다.

**배포 짝맞춤.** 내 전환 커밋은 `keyword_fields.py` 가 든 판과 **함께** 나가야
한다. 지금은 보장된다 — `f64f1b4` 가 v56 굽기 커밋 `7a210a5` 에 들어 있다(확인).
옛 바탕에 내 커밋만 얹으면 밀도가 미검출로 떨어진다(조용히는 아니고 사유와 함께).

**앞으로.** `core/keyword_fields.py` 가 바뀌면 내 밀도 판독이 바뀐다 — 통로 2 에
넣었고, 상류에도 변경 시 알려 달라고 요청했다. 실덱 셋은 전환 전후 모두
`2.77e-09` 로 같다.


### v57 — `f44f44b` binout 범례 이름 · **값이 바뀐다. 이름만, 고쳐지는 쪽으로** (2026-11-30 판정 · 12-03 배포 확인)

**처음으로 내 캠페인 산출이 실제로 바뀌는 판이다.** `binout_reader` 는 통로 2 의
의존 여섯 중 하나이고, 상류가 rcforc · sleout · matsum 범례 이름 짝짓기를 고쳤다.
상류 말은 「sphere 쪽 손댈 것은 없습니다」 였는데 **코드는 맞고 값은 바뀐다.**

**내 덱이 최악 조건이었다.** 접촉 카드 27개 중 **첫 카드가
`*CONTACT_AUTOMATIC_SINGLE_SURFACE_ID`**(65행)다. 단일면 접촉은 범례에 이름이
있으나 rcforc 에 힘을 쓰지 않으므로, 범례를 번호 개수로 잘라 쓰면 **첫 칸부터
어긋나 뒤 26개가 전부 밀린다.**

**실측 — 한 칸 밀림이 아니라 문자열 중간에서 잘렸다.** 같은 binout 으로 `dc0ee05`
전후 `parse_binout` 을 나란히 돌렸다(도구 `.work/legend_shift/probe4.py`).

| 섹션 | 결과 |
|---|---|
| `rcforc` | 52항목 중 **16항목의 `name` 이 달라진다**. `fmag` · `fx` · `fy` · `fz` · `interface_id` · `peak_fmag` · `side` · `t` 는 **전부 동일** |
| `glstat` · `matsum` | **동일** (아래 NaN 함정 참조) |
| `sleout` | 내 덱은 항목 0 |

옛 이름이 어떻게 망가져 있었는지 — 점점 더 어긋난다.

```
[34] old 'Contact Region 18                      C'   new 'Contact Region 18'
[36] old 'ontact Region 19                    Cont'   new 'Contact Region 19'   ← C 가 잘렸다
[38] old 'act Region 20                    Contact'   new 'Contact Region 20'
```

→ **내 기존 리포트의 접촉 인터페이스 이름 16개가 망가져 있었다.** 이 판은 그것을
고친다. 회귀 비교를 돌리면 차이가 나오는데, **그 차이 전부가 이름 복구여야 한다** —
숫자가 하나라도 움직이면 그건 다른 문제다.

`contact_metrics.json` 의 `interfaces[]` 에 `keyword` 키가 덧붙는다(추가만) —
sphere 는 `.get()` 으로 읽으니 영향 없다.

#### 산출물을 맞댈 때 NaN 함정

이 측정에서 `glstat` · `matsum` 이 처음에 「다르다」 로 나왔다. **dataclass `==` 는
NaN 때문에 거짓이 된다**(`nan != nan`). 자료는 같았다. NaN 을 같게 보는 비교로
다시 재서 동일을 확인했고, 그러지 않았으면 상류에 **헛 경고**를 보냈을 것이다.
산출물 동일성을 `==` 로 재는 모든 자리에 해당한다 — 미계측을 None · NaN 으로
두기로 한 뒤라 NaN 이 늘었으므로 더 그렇다.


#### v57 배포 확인 — 배포판이 로컬 측정을 재현했다 (2026-12-03)

**로컬에서 잰 값과 배포판이 내는 값은 다른 물건이다.** 이 저장소에서 둘이 갈린 적이
여러 번 있어, 16/52 를 **새 SIF 로 다시 쟀다**(`.work/legend_shift/sif_verify.py`,
SIF 설치본 `binout_reader` ↔ `dc0ee05^` 파일).

| 확인 | 결과 |
|---|---|
| 네 지점 × 두 SIF 해시 | **여덟 모두 일치** — 헤드리스 `b1f67cea` · GUI `460d0937` |
| 각인 | `f44f44b` (Built 2026-12-03T19:40:07Z) |
| 접촉 이름 | 52항목 중 **`name` 만 16건** · 숫자 0건 — **로컬 측정과 같다** |
| 복구된 이름 | 전부 깨끗 — `'ontact Region 19'` → `'Contact Region 19'` |
| 내 `card_fields` 전환 | 배포판에서 `_mat_fields` 걷힘 · 소프트 임포트 **성공** · 실덱 밀도 `2.77e-09`(로컬과 같음) |

**꼽아 둔 위험이 안 터졌다.** `keyword_fields` 가 없는 판에 내 전환만 실리면 밀도가
미검출로 떨어진다고 적어 뒀는데, 배포판에 그 모듈이 있고 임포트도 된다.

상류 확인은 Test_Impact_A 두 런(cid 172 · 173)만 보므로, **sphere 캠페인 쪽은 이
측정이 유일한 근거다.** 상류도 그렇게 말했고, 그래서 내가 직접 쟀다.

### v58 — `80e6464` 캠페인 브리프 배선 · **내 커밋이 실린 판** (2026-12-03 배포 확인)

회귀 판정을 따로 내지 않았다 — 이 판의 sphere 관련 내용이 **대화 내내 설계 단계부터
함께 본 것**이고(캠페인 브리프 · ε_p 판정), 내 커밋 둘이 그 안에 있다.
`keyword_parser` 의 `has_plasticity` 는 **아직 내 의존이 아니다**(내가 import 하는
커밋에서 통로 2 를 여섯 → 일곱으로 바꾼다).

**실린 내 커밋.** `7631df6`(브리프 `beside` 배선) · `80e6464`(이름 주석과 까닭).

**배포 확인.**

| 확인 | 결과 |
|---|---|
| 네 지점 × 두 SIF | **여덟 모두 일치** — 헤드리스 `7ee70d82` · GUI `743ce62d` |
| 각인 | `80e6464` |
| **SIF 안 `brief_campaign` 임포트** | **성공** — `card_fields` 때와 같은 통로를 걱정했는데 열려 있다 |
| 배포 SIF `--from-json` | `…campaign_brief.json` · `.md` 생성 · **`report.brief.json` 없음**(런 브리프와 겹침 방지가 실제로 먹는다) |
| 기준선 | **v57 산출에는 브리프 0개** — 내 한 줄이 그 차이를 만든 것이 확인된다 |
| 상류 3b 산출 대조 | `Q-LEGACY` 붙음 · **ε_p 값은 핵심·분포 어디에도 없음**(남은 2건은 Q-LEGACY 설명과 정의 절) · 내 산출과 **같은 줄에 같은 문장** |

도구 `.work/v58_check/thin_check.sh`. 상류 꾸러미가 같은 것을 보지만, **내가 쓴 한
줄은 내 눈으로 봤다** — 이 세션에서 내 시험 하네스가 멀쩡한 것을 ✗ 로, 고장난 것을
✓ 로 보인 적이 있다. 어긋난 곳은 없었다.
