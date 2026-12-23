# AI 가 이해하는 결과 — 결정 · 사실 기록

## 2026-11-27 계획 수립

- **요청** — 「추가로 개발해야 하는, 시뮬 결과를 AI 가 이해할 수 있게끔 하는 것을 개발하는 계획을 더 세워봐」.
- **바탕을 잰 것**
  - 온톨로지 꾸러미(`report.ontology.json`, DynaForge `cae_*` 판 0.5)는 객체(런 · 파트 · 파트 응답 · 접촉 · 핫스팟 · 하중 경로)만 담는다 —
    ElasticBeam deep 꾸러미 4,959 B, 객체 10 · 관계 0. 서술 · 사건 · 품질 장부는 없다.
  - 소견(findings)은 sphere(`analyzer._generate_findings`) · impact(`analyzer.generate_findings`, solver_quality · 적재 문제 · 통계 이상치)에만 있고 deep 에는 없다.
  - `figures/manifest.json` 은 그림마다 값 · 시각 · 카메라 · 색 범위 · 캡션을 기계가 읽는 꼴로 담는다 — 브리프의 그림 색인으로 바로 쓸 수 있다.
  - SmartTwinMCP 도구 48개는 작업 제출 · 상태 · 로그 · 후처리 실행이고 결과를 묻는 도구가 없다(`tools/` 목록).
  - 시계열 솎기 `_extreme_indices`(deep html_report)가 이미 피크를 지킨다.
- **원칙으로 정한 것(plan §2)** — 원장이 정본, 결정적 생성(LLM 은 소비자), 없는 값은 사유 코드와 함께, 키는 DynaForge 정본과 같게.
- **아직 정하지 않은 것** — plan §5 다섯(언어 · 서술 방식 · MCP 범위 · 평가 LLM · DynaForge 계약).

## 2026-11-28 P1 런 브리프 시작

- **사용자 「ㄱㄱ」** — plan §5 다섯은 권장안으로 진행한다: 서술 한국어 · 키 · 코드 영어, 결정적 틀, MCP 는 읽기 전용(P5 때), 평가 LLM · DynaForge 계약은 P6 · P7 때 다시 묻는다.
- **꼴(`koo.brief` 판 1)** — `report.brief.json`(run · key · parts · events · quality · figures · definitions · source) + `report.brief.md`(결정적 틀, 8 KB 상한 — 넘으면 표 행을 줄인다).
  deep 이 report.html · 온톨로지 꾸러미 뒤에 쓴다(출처에 analysis_result · result · html · ontology 의 sha256). 실패해도 리포트는 그대로.
- **단위** — 그림 꾸러미가 검출한 단위계(koo_impact_report 검출기)를 먼저, 없으면 응력 시계열 단위 라벨. 모르면 「덱 단위」 + Q-UNIT.
- **품질 코드(P2 씨앗)** — Q-UNMEASURED(값 없음 · 사유 — 0 으로 채우지 않는다), Q-UNIT, Q-TERM(비정상 · 불명), Q-NO-LIMIT(한계 응력 없음).
- **사건(P3 씨앗)** — 응력 상위 다섯 파트의 σ_vm 피크 시각(피크 0 은 뺀다).
- 시험 `tests/test_brief.py`(원장 값 그대로 · 사유 코드 · 단위 · 종료 · 결정성 · 200 파트에서도 8 KB · 곁에 쓰기 · 사유 문구 겹침 · 0 피크) 6개.
- **실덱 대조(11-28)** — 로컬 deep(렌더 없이)로 DynaAnalysis · ElasticBeam · Test_006 · erode7 브리프를 내고 `.work/defect_sweep/brief/check_brief.py` 로
  result.json · 원장(analysis_result.json 응력 · 변형률 이력 최대 · 시각)과 맞댔다 — 대조 29 · 32 · 184 · 192곳 어긋남 0, md 2,686 · 3,433 · 5,346 · 5,391 B.
  품질 표지 — 넷 다 Q-TERM(심링크 덱이라 glstat · d3hsp 가 없다), ElasticBeam 은 Q-UNIT(밀도로 단위계를 못 정한다), DynaAnalysis 파트 2 Q-UNMEASURED(응력 이력 없음).
  deep 시험 287 통과.

## 2026-11-28 P2 품질 장부(첫 묶음)

- **분석기 머리에 침식 요약** — `AnalysisMetadata.erosion_*` → `analysis_result.json` `metadata.erosion`(한 상태 최대 삭제 수 · 첫 삭제 시각 · 상태). 침식이 없으면 키가 안 생겨 종전과 바이트까지 같다.
  콘솔에만 찍던 것을 산출물에 실었다 — 산출물만 보는 소비처(브리프)가 알아야 한다. 시험 `test_set_deleted_parents`(최대 2 · 첫 상태 2 · JSON 머리).
  erode7 실덱 — `{max_deleted_solids: 35030, first_time: 0.000460546, first_state: 456}`.
- **브리프 코드 둘** — Q-ERODED(머리의 erosion), Q-SOLVER(glstat 이 있으면 `koo_impact_report.solver_quality.audit_run` — WARN · FAIL. 검출기가 없거나 glstat 을 못 읽으면 판정 없이 둔다).
  `run.erosion` · `run.solver_quality` 에도 원값. 시험은 가짜 solver_quality 모듈로(deep 시험 환경에 impact 가 없다).
- **품질 코드 표** `quality-codes.md` — 앞으로 온톨로지 · HTML 도 이 이름을 쓴다. 남은 것 Q-NAN(산 요소의 발산 값) · Q-TRUNC(잘린 시계열).
- v57 판정 꾸러미(`/data/koopark/Post_v57`)에 erode7 머리 erosion 키(허용 · 확인)와 브리프 대조 절(8b · 5)을 넣었다.
- 시험 — C++ 36 · 9, deep 288 통과.

## 2026-11-30 P3 사건 첫 묶음 · Q-TRUNC

- **사건 이름은 계측이 잰 것대로** — contact_metrics 의 `engage_t0` 은 「힘이 0 을 처음 넘은 시각」이 아니라 「그 인터페이스 피크의 1 %(`_ENGAGE_REL`)를 처음 넘은 시각」이다.
  그래서 사건 종류는 `first_engage`(첫 접촉 맞물림), 정의에 그 규칙을 적는다(`first_contact` 로 지으면 AI 가 정의를 안 읽고 오해한다). 정의 문구는 상수에서 만든다.
- **묶음 접촉 제외** — 충격 덱(Test_Impact_A)은 rcforc 27개 중 25개가 `*CONTACT_TIED_…` 이고 전부 첫 출력(t = 5e-6)부터 맞물린다.
  넣으면 「첫 접촉」이 늘 해석 시작이 되고 접촉력 최대도 묶음 내부력이 된다. 카드 키워드에 TIED · SPOTWELD 가 들어간 인터페이스는 접촉 사건에서 뺀다.
  키워드는 contact_map 이 이미 읽고 있었다 — contact_metrics.json `interfaces[].keyword` 로 싣기만 했다(8f2c7e6). 키워드를 못 읽으면 빈 문자열 → 빼지 않는다.
- **길에 본 결함(dc0ee05)** — binout 범례는 legend_ids 순서의 80자 칸인데, rcforc 는 힘을 쓰지 않는 단일면 접촉(171, `singlesided`)의 이름도 범례에 남긴다.
  읽기 코드가 범례를 rcforc 번호 개수(27)로 나눠 82자씩 잘라 172 에 「Body Interaction」, 173 에 「Contact_172」 가 붙었다. legend_ids 로 짝짓게 고쳤다(sleout · matsum 같은 꼴).
  sphere 도 이 읽기를 쓴다(a9 에 알릴 것).
- **사건 정의는 그 사건이 있을 때만** — 접촉 · 침식이 없는 런에서 세 줄을 늘 찍으면 8 KB 를 쓴다.
- **Q-TRUNC** — 분석기는 63577f5 부터 시계열을 자르지 않으니 옛 analysis_result.json 을 다시 읽을 때만 나온다. 피크 값 · 시각은 C++ 가 전 상태로 낸 global_max · time_of_max 라 그대로 맞고
  요소 번호만 없다 — 그 사실을 문장에 적는다. 다른 사유로 요소 번호가 없으면 Q-UNMEASURED.
- **실덱 대조** — Run_…070054(미끄럼 접촉 172 · 173 힘 0 — 원 binout 열도 0, 충격은 단일면 171 이 받아 rcforc 가 없다 → 접촉 사건 없음이 맞다),
  Run_…075531(173 이 t = 5e-6 맞물림 · t = 4.0e-5 최대 2088) — 인터페이스 키워드 27개를 .k 독립 파싱과, 사건을 계측 JSON 독립 계산과 대조해 어긋남 0.
- 시험 — deep 295, sphere · impact 관련 29 통과.

## 2026-11-30 Q-SOLVER 넓히기 · Q-NAN 보류

- **erode7 이 계기** — 발산한 런이다(산 요소 σ_vm 4.1e8 MPa · 가속도 4.7e16 mm/s² · 변위 8.6 m). 브리프만 읽은 AI 는 이 값을 믿는다.
  그런데 그 런의 binout 에는 ncforc 뿐이고 ASCII glstat 도 없어 에너지 균형을 볼 수 없다. 전에는 그때 아무 말도 안 했다 — 「안 봤다」 와 「괜찮다」 가 같아 보였다.
  이제 Q-SOLVER 가 「해석 품질(에너지 균형)을 판정하지 못했다 — glstat 이 없다(ASCII · binout 둘 다)」 를 싣는다. Q-TERM 이 비정상 · 불명을 한 코드로 쓰는 전례를 따랐다.
- **binout glstat 대체** — MPP 런은 glstat 을 binout 에만 쓰기도 한다. impact 의 게이트는 그대로 두고 입력만 넓혔다 — `solver_quality.audit_cycles`(이미 읽은 주기 목록).
  ASCII 와 binout 이 둘 다 있는 두 런(shield_can 성형 · Test_Impact_A 075531)에서 두 길의 판정 · 수치가 같다(ASCII 다섯 자리 반올림 끝자리만).
- **거짓 FAIL(6abe86c)** — shield_can 성형 런은 초기 총에너지가 4e-20 이라 표류 1.5e18 % → FAIL 이었다(정지에서 시작해 외부 일로 에너지가 들어오는 런).
  HG 게이트의 IE 바닥값과 같은 규칙(초기 TE < 전 구간 |TE| 최대의 0.1 % 면 건너뜀 + 표식)으로 고쳤다. 충격 25런은 고치기 전과 판정 · 표식 · 요약이 같다.
  외부 일을 넣은 비율(TE/(TE0+W))이 물리적으로는 맞지만 충격 판정을 바꿀 수 있어 지금은 건너뛰기만 했다.
- **NaN 없는 브리프** — solver 요약의 `hg_peak` 등은 값 없는 열이면 NaN 이다. 브리프 JSON 에 NaN 토큰이 들어가면 엄격한 파서가 깨진다 — 짓는 끝에서 전부 None 으로, 쓸 때 allow_nan=False.
- **Q-NAN 보류** — 「산 요소의 발산 값」 을 크기로 가르려면 임계값이 필요하다(파동 속도 · 재료 강도 배수 등). 프로젝트 정직성 규칙은 임계값을 지어내지 않는 것이라 사용자 결정 거리로 남긴다.
  NaN · inf 자체는 이미 None 이 된다. erode7 같은 런은 지금 Q-ERODED + Q-SOLVER(판정 불가)로 조심하라는 신호가 간다.
- 시험 — deep 298, impact 153 통과.

## 2026-11-30 솎은 시계열(P3)

- **무엇을** — 응력 상위 세 파트의 σ_vm 최대(상태마다 파트 요소의 최대). 변위 · 가속도까지 넣으면 JSON 이 커지고 LLM 이 묻는 건 대개 「응력이 언제 올랐나」 라 우선 하나만.
- **어떻게** — 그림 꾸러미의 `figures.charts._extreme_indices`(구간마다 최대 · 최소 + 처음 · 끝)를 그대로 쓴다. html_report 의 같은 이름 함수는 그래프용 바닥(50구간)이 있어 24점을 달라 해도 ~98점이 된다.
  전부 NaN 인 구간에서 nanargmax 가 예외를 내니 유한한 점만 넘긴다(값 없는 점은 시계열에서 빠지고 n_source 에 원 점 수).
- **마크다운엔 안내 한 줄** — 점 26개 × 세 파트는 8 KB 를 많이 쓴다. 모양이 필요한 소비자는 JSON 을 읽는다.
- **대조** — 꾸러미 check_brief.py 가 점마다 원장(stress_history.data)의 같은 시각 값과, 피크(global_max · time_of_max) 포함, n_source 를 맞댄다.

## 2026-11-30 P5 질의 창구(첫 절반)

- **모듈 하나 · 읽기만** — `koo_deep_report/brief_query.py`. deep 본체는 import 하지 않는다(산출에 영향 없음). 응답은 `{"command", "answer", "source": [{file, sha256}], "quality"}`, 실패는 `{"error"}` + 종료 코드 2.
- **값을 만들지 않는다** — parts · part · events 는 브리프 그대로, series 는 원장(analysis_result.json) 이력을 솎기만(`figures.charts._extreme_indices`). 없는 파트 · 물리량은 오류(0 으로 채우지 않는다).
- **단위** — 원장 이력의 단위 라벨은 분석기가 단위를 모를 때 `deck_units` 다. 브리프가 검출한 단위계(MPa 등)를 `unit` 으로, 원장 라벨은 `ledger_unit` 으로 둘 다 싣는다(실폴더 erode7 에서 보고 고침).
- **낡은 원장** — 브리프의 source.analysis_result.sha256 과 지금 원장이 다르면 warning(브리프를 다시 만들 것).
- **compare · worst 의 지표** — σ_vm · ε_p · 변위(클수록 나쁨) · 안전율(작을수록 나쁨). 값이 없는 폴더는 순위 맨 뒤에 사유와 함께.
- **다음** — SIF 에 `koo_brief` 명령 이름(apptainer 래퍼 — pyKooCAE 굽기와 맞출 것), SmartTwinMCP 도구 삼종은 그 저장소 세션과 계약을 맞춘다.

## 2026-12-03 P4 캠페인 브리프 — impact

- **관계(a9 와 맞춤)** — report.json 에서만 파생, 새 숫자 없음(고르기 · 집계), 출처 sha256. 온톨로지 꾸러미와 형제(같은 report.json, 소비자만 다르다).
  내는 법도 온톨로지와 같은 `beside(kind, json_path, html_path)` — 도구가 JSON · HTML 을 쓴 뒤 한 줄. 크기는 런 수와 무관(1,144런 시험 md ≤ 8 KB).
- **판정을 복제하지 않는다(a9 지적)** — 항복 초과를 브리프가 `peak_stress > 항복` 으로 다시 셈하면 같은 공식이 하나 더 생긴다.
  impact analyzer 에 판정 함수 `yield_exceedances` 하나를 두고 소견 · report.json 둘 다 그것을 쓰게 했다. 브리프는 report.json 의 결과만 읽는다.
  옛 report.json(그 키 없음)은 세지 않고 Q-NO-LIMIT 에 「옛 report.json」 사유.
- **길에 본 결함(9b2b29a)** — impact 소견의 항복 검사가 파트마다 가속도 최대 위치의 응력만 봤다. 응력 최대가 다른 위치에서 항복을 넘으면 놓치고,
  가속도를 못 잰 파트는 검사를 건너뛰었다. 이제 파트마다 응력이 가장 큰 초과 위치.
- **임팩터 파트 제외** — 실측 최대 σ_vm · 최대 변위가 임팩터 자신(변위 4.905 mm = 4905 mm/s × 1 ms 자유 이동)이었다. 리포트 HTML 의 C3 규칙과 같이 뺐다.
- **충격 안 보인 런** — 16/25 가 노이즈(σ_vm 0.1357)라 전체 분포의 중앙값이 노이즈다. 전체 분포와 함께 충격 보인 런만의 분포를 싣는다(리포트 자신의 impact_visible 판정으로 고르기만).
  최대값이 FAIL · 충격 안 보인 런에서 나왔으면 그 표시를 핵심 줄에 붙인다.
- **peak_g** — 이름과 달리 덱 단위 가속도(mm/s²)라 「가속도」 로 싣고 정의에 적었다. 단위계를 못 정했으면(units "") 라벨을 믿지 않고 「덱 단위」.
- **Q-LOAD** — load_issues 의 pos_name 은 pos_id 와 다른 이름(DOE_001 vs F5_DOE_001)이라 런 키로 쓰지 않고 종류별 개수만.
- **sphere 차례에 a9 가 미리 준 것** — 런 키는 run_folder(이름표 angle.name), 머리에 unit_system {detected, note}(옛 report.json 은 「단위 미상」),
  안전율은 `koo_sphere_report.yield_map.evaluate` 를 부를 것(complete=False 를 잃지 말 것), sha256 은 실제 읽은 파일(--from-json 이면 _regenerated.json),
  런 고르기 기준은 런의 최소 안전율.

## 2026-12-03 P4 sphere 어댑터 · impact 견본 검토

- **a9 검토(impact 견본)** — 분포 표의 거르지 않은 줄이 노이즈 16런 때문에 「중앙 0.14」 로 거짓말을 한다 → 노이즈 런이 절반을 넘으면 그 줄에 「충격 안 보인 N런 포함」.
  핵심 네 줄이 모두 FAIL 꼬리표면 꼬리표가 안 보인다 → 공통이면 절 머리에 한 번 굵게.
- **분담** — 어댑터(`_sphere`)는 여기 파일, sphere `__main__` 의 beside 한 줄과 실자료(Test_006) 검토는 a9. 같은 파일을 둘이 만지지 않는다.
- **순위 폴백(a9 정정)** — 지금 sphere 자료에는 한계가 없다(Test_006 report.json 에 part_yield_limits · unit_system 없음, Test_005 · 001 은 report.json 없음).
  한계가 있으면 런의 최소 안전율, 없으면 런의 최대 σ_vm — `campaign.ranking_rule` 로 쓴 규칙을 적는다.
- **안전율** — `koo_sphere_report.yield_map.evaluate` 를 부른다(기준 von_mises → peak_stress, max_principal → peak_principal_stress). complete=False 는 Q-PARTIAL-LIMIT.
- **옛 peak_strain** — 현 판은 유효 소성 변형률일 때 peak_plastic_strain 별칭을 함께 싣는다. 별칭이 없는 옛 형식의 peak_strain 은 뜻이 기록돼 있지 않고
  Test_006 에서 런마다 14~123 이라 ε_p 로 부르지 않고 「변형률(옛 판 — 뜻 미상)」. 뜻은 a9 에 물었다.
- **sphere_coverage** 는 비율(0~1) — HTML 처럼 백분율로 싣는다.
- 시험 — deep 317(sphere 시험은 koo_sphere_report 가 경로에 있을 때만 돈다 — importorskip).

## 2026-12-03 a9 검토 둘째 — 옛 ε_p 는 잘못 읽은 값

- a9 가 세 출처를 맞댔다(Test_006 Run_…edb467 파트 4): lasso 독립 [-0.0047, 0.0045] · 현 v57 [-9.4e-05, 8.3e-05](독립 범위 안) · 옛 CSV(2026-02) [-133.6, 50.9].
  키는 처음부터 eff_plastic_strain — 다른 양이 아니라 무결성 수선 전 빌드가 잘못 읽은 값이다. 「뜻 미상」 대신 빼고 Q-LEGACY.
- 별칭 peak_plastic_strain 은 2026-09-04(4ae1c8c), 무결성 수선은 그 뒤(2026-09 중순) — 별칭이 없으면 확실히 수선 전 빌드다(별칭이 있어도 09-04~09-18 사이 판은 못 가린다).
- 그 덱은 *MAT_ELASTIC 만 써서 ε_p 가 정의되지 않는다(현 판 값도 대부분 음수 잡음). 탄성 전용 표지(Q-NO-PLASTIC)는 report.json 에 파트 재료 종류가 있어야 낼 수 있다 —
  덱을 다시 읽으면 「report.json 에서만 파생」 에 어긋난다. a9 에 parts[pid] 의 재료 종류 · 소성 정의 여부를 싣자고 제안했다.
- 소견 접기 — 같은 꼴 CRITICAL 이 파트 수만큼(Test_006 15건) 반복되면 다른 절을 밀어낸다. 마크다운은 다섯, 나머지는 원장 전체에서 센 개수.
- sphere 변위는 낙하 거리가 대부분(런 최소 70.1 · 중앙 70.5) — 정의에 적었다.

## 2026-12-03 v58 꾸러미를 쓰다 찾은 것 둘

- **impact 항복 판정 값 불일치(b2ef009)** — 8429815 는 report.json 의 yield_exceedances 를 sim_params.yield_stress_by_part(재료 카드)로 셈했다.
  --yield-stress 덮어쓰기는 analyze 인자로만 가서 소견은 덮어쓴 값 · report.json 은 재료 카드 값으로 다른 판정을 실었다(「한 판정」 원칙 위반을 내가 만들었다).
  analyze 가 판정에 쓴 값(yield_stress_used)과 판정을 report 에 두고 report.json 은 그대로 싣는다. 브리프의 한계 유무도 yield_stress_used 로(95428b4).
- **Q-LEGACY 비켜 가기(a9 발견, 26c31de)** — sphere --from-json 이 옛 자료에도 peak_plastic_strain 별칭을 단다(있다는 사실만 보고 출처 주장을 단다).
  tool_builds(2026-10-31 부터, --from-json 은 입력에 있던 것만 옮긴다)도 있어야 ε_p 를 믿는다. 9~10월 정상 산출도 조심 쪽으로 걸린다.
- **음수 안전망(a9 제안)** — 유효 소성 변형률은 음수가 될 수 없다. 다만 report.json 은 런 · 파트 최대만 실어 지금은 못 쓴다. erode7(진짜 소성 덱)의 ε_p 최소를 재 본 뒤 문턱과 함께 정한다
  (기록상 erode7 은 ε_p 자리가 음수인 재료가 있다).

## 2026-12-03 v58 예행 · 이름 충돌 · Q-NO-PLASTIC 설계

- **v58 예행(어긋남 0)** — impact 고침이 실데이터에 닿았다: --yield-stress 1000 에서 v57 은 Display 파트(2255 MPa, F5_DOE_013) 항복 초과를 놓쳤고 v58 은 소견을 낸다.
  사용자 폴더 둘(Test_Impact_A · Test_006)에 새로 쓴 파일 없음(find -newer 표시 파일).
- **이름 충돌(82cc3b7)** — sphere HTML 이 report.html 이라 캠페인 브리프가 report.brief.json 이 되어 런 브리프와 같은 이름이었다. MCP result_brief 가 그 이름으로
  런 브리프를 찾는다. 캠페인은 <줄기>.campaign_brief.*, brief_query 는 format koo.brief 가 아니면 거절.
- **Q-NO-PLASTIC 설계(a9 와 맞춤)** — 「ε_p 칸이 뜻이 있나」 는 재료의 성질이다. 1순위 파서 has_plasticity(deep keyword_parser MaterialInfo, 판정 한 곳),
  2순위 안전망 파트별 ε_p 최소(< 0 이면 그 파트 ε_p 아님). sphere 는 최상위 parts[pid] 에 plastic · strain_min(전 런 최소) 두 숫자(a9 사용자 승인 대기).
  측정 — 소성 파트(airbag MAT_024 최대 0.27, tshell MAT_024 · JC)는 최소가 정확히 0, 탄성 파트는 음수(erode7 24파트 전부 ELASTIC −13.6~+5.7, tshell 탄성 ±4e-7).
  캠페인 최소 하나(strain_min_global)는 섞인 덱(tshell)에서 멀쩡한 소성 파트까지 거르므로 버렸다. deep 도 같은 결함 — erode7 deep 브리프의 「최대 ε_p」 가 탄성 파트 칸에서 나온다.

## 2026-12-03 Q-NO-PLASTIC — 탄성 파트의 ε_p 칸

- **뿌리 하나** — sphere 「최대 변형률 123.33」, impact 「최대 ε_p 0.0052」, erode7 브리프 「최대 ε_p」 가 모두 탄성 재료 파트의 ε_p 칸이었다.
  캠페인 규모 기준 자료(Test_006 1,144런 · Test_Impact_A 25런 · erode7)는 전부 탄성이고, 소성 자료는 작은 판정 덱(airbag · tshell)뿐이다 —
  **캠페인 도구의 ε_p 경로는 실제 소성 캠페인으로 검증된 적이 없다**(a9 정리). 소성 캠페인이 처음 생기면 그 판은 독립 계산과 대조할 것.
- **판정 한 곳** — deep keyword_parser `MaterialInfo.has_plasticity` 삼값. False 는 알려진 탄성 · 강체 · 고무 번호만, True 는 소성 계열 번호 · SIGY > 0,
  None 은 모른다(빼지 않고 관측 음수 안전망). 하중곡선(LCSS)으로만 소성을 정의한 재료는 번호가 목록에 없으면 None 이다(파서가 SIGY 만 읽는다 — a9).
- **표시 관례(a9)** — 「키가 있으면 아는 것, 없으면 모르는 것」. impact part_plasticity · sphere parts[pid].plastic 은 아는 파트만 싣는다(null 을 쓰면 `if not` 이 모름을 탄성으로 읽는다).
- **음수 안전망은 파트별** — 캠페인 최소 하나는 섞인 덱에서 멀쩡한 소성 파트까지 거른다(tshell 탄성 ±4e-7). 실측 소성 파트의 최소는 정확히 0.
- **실데이터** — erode7 24 탄성 전부 뺌 · airbag 소성 25(MAT_024 0.25, Cu 셸 2.16) 남고 탄성 35 뺌 · Test_Impact_A 625쌍 전부 뺌. deep 327 · impact 162 통과.

## 2026-12-03 첫 「뜻 있는 ε_p」 독립 대조(a9 제안)

- 캠페인 자료에서 처음 보는 실측 ε_p(airbag 덱)를 lasso 독립 해석과 맞댔다(`.work/plastic_check/lasso_eps.py`, 셸 층 최대 · 전 상태 최대).
  - 파트 1005 Cu 집전체 셸(234셸 · 3층 · 22상태): 분석기 2.155369496 @ t = 0.004999982881 — lasso 같은 값 · 같은 시각, 최소 0.
  - 파트 10 MAT_024(437셸): 분석기 0.2508742443 @ t = 0.0002499937388 — lasso 같은 값 · 같은 시각, 최소 0.
- **읽기는 검증됨 · 집계는 미검증**(a9 와 같은 구분) — 분석기가 ε_p 를 읽는 것은 덱 하나 · 파트 둘로 값 · 시각까지 확인됐다.
  여러 런을 가로지르는 캠페인 집계 경로(분포 · 사분위 · 위험 런 순위)는 뜻 있는 ε_p 로 돌아 본 적이 없다 — 소성 캠페인이 처음 들어오는 날이 그 경로가 처음 쓰이는 날이다.

## 2026-12-04 v59 예행

- **결과(어긋남 0)** — erode7 ε_p 24파트 뺌 · strain_warning crit → none 23파트(뜻 없는 ε_p 로 내던 거짓 「변형률 위험」 이 사라짐), airbag 탄성 35 뺌 · 소성 25 그대로,
  impact 625쌍 ε_p null · part_plasticity 전부 false · 캠페인 Q-NO-PLASTIC, --yield-stress 1000 에서 payload meta.yield_stress_used · 손상 지수 composite → yield, sphere 그대로.
- **찾아 고친 것** — impact `_global_max` 가 값이 없으면 0.0 → 「Global peaks」 소견 ε=0.0000(0 위장). None · 「미계측」(d73d650).
- **비교기 원칙(a9 제안 채택)** — 입력 파싱은 제품 도구(keyword_parser)로, 독립은 판정 논리(탄성 이름 · 번호 목록)에만. 손수 다시 파싱하는 중간 지대는
  독립성은 거의 안 늘고 거짓 양성만 는다(이번에 *MAT_ADD_EROSION 의 MID 를 재료 이름으로 덮어써 airbag 탄성 25 로 셌다 — 판정은 35 로 맞았다).
  파서가 통째로 틀린 경우는 lasso 같은 다른 구현과 맞댄다.

## 2026-12-04 판정 꾸러미 공통 절 — sphere CLI 를 늘 넣는다(a9 지적)

- v59 꾸러미는 sphere 브리프를 `brief_campaign.build` 로 직접 불러(sphere_brief.py) CLI(`koo_sphere_report --from-json`)를 안 탔다.
  그 CLI 가 a9 의 `beside` 한 줄을 타는 유일한 경로라, 그 줄이 지워지거나 깨져도 꾸러미는 「어긋남 0」 을 냈을 것이다(v59 에 실제 구멍은 없었다 — a9 가 배포 SIF 로 직접 확인).
- **정함** — 다음 판부터 꾸러미에 sphere CLI 절(v58 의 3b 꼴: `--from-json … -o <태그>/sphere_cli/report.html --json …`, 브리프 파일 있음 · report.brief.json 없음 ·
  출처 sha256 · v57 이전 기준선에 브리프 없음)을 늘 넣는다 — 꾸러미 쪽(이 세션) 몫. a9 의 thin_check.sh 는 그 위 한 겹.

## 2026-12-11 P3 마무리 — 에너지 표류 · 운동 에너지 최저 사건

- **사건은 _audit 밖에** — 처음엔 solver_quality `_audit` dict 에 넣었다가 impact 골든이 바뀌었다(payload 가 런마다 solver_quality 를 품는다).
  사건은 따로 `glstat_events(path)` · `cycles_events(cycles)` 로 — 판정 dict 는 그대로, 브리프만 부른다.
- **정의** — 총에너지 표류는 게이트와 같은 식(TE0 대비)으로 WARN 2 % · FAIL 5 % 를 처음 넘은 시각. 운동 에너지 최저는 충격이 보인 런(impact_visible)만 —
  정지에서 시작한 런의 KE 최저는 사건이 아니다. 값은 최저 KE / 처음 KE 비.

## 2026-12-11 P4 federate 캠페인 브리프

- **정본은 비교 dict** — federate 는 --json 이 없으면 JSON 을 안 쓰지만 HTML 이 비교 dict 를 통째로 품는다(generate_html 의 data_json).
  그래서 도구가 dict 를 `beside(..., report=)` 로 넘기고 출처는 HTML sha256(--json 이면 그 sha256 도). dict 는 JSON 으로 한 번 오가게 해 HTML 이 품은 꼴과 같게.
- **사람이 보는 숫자와 같게** — 셀 Δ 요약은 HTML 요약 문장의 규칙(개선 < 0 · 악화 > 0, 중앙 = 정렬한 값의 n//2 번째 — 짝수면 위 중앙값)을 그대로 쓴다.
  가속도 비교는 HTML 처럼 ÷ g_divisor 로 G. statistics.median 을 쓰면 AI 와 사람이 같은 보고서를 두고 다른 「중앙값」 을 말한다.
- **참피크는 미판정 셀도 포함** — 엔진의 참피크는 원본 셀 전부에서 고른다. Test_Impact_A 두 판은 25셀 전부 미판정인데 참피크 151762 G 가 그냥 찍혔다 →
  cell_gated 표시. 엔진 ERROR(중복 입력 · 판정 가능 셀 0 …)는 md 핵심 표보다 먼저 굵게 — Δ 0 · 빈 표를 결과로 읽지 않게.
- **품질 코드** — 엔진 경고 20종은 이미 코드 · 심각도 · 한국어 문장이 있다. 다시 쓰지 않고 cause · severity 로 그대로 싣는다. 뜻이 같은 셋만 공용 코드
  (unit_unknown · unit_unlabeled → Q-UNIT, legacy_strain → Q-LEGACY), 나머지 Q-COMPARE. 엔진에 없는 「일부 셀 미판정」 은 Q-GATED(사유별 개수).
- **리비전 곁 브리프는 producer.kind 로 거른다** — CLI 시험 두 번째 실행에서 첫 실행의 federate 브리프를 리비전 브리프로 집었다(출력 폴더 = 입력 폴더면 실제로도 난다).
- **길에 본 결함(실데이터 Test_006 · Test_Impact_A)**
  - 중복 입력 — Test_006 의 6deg_radioss/report.json 은 LS-DYNA 판의 하드 링크(같은 inode)다. 경로 문자열만 봐서 「LS-DYNA vs Radioss」 가 전 셀 Δ 0 · 소견 신규 0 으로
    경고 없이 나왔다. 원 설계(fed0aa8)가 digest 를 뺀 까닭은 「값 digest 는 복사 · 변형 리비전에서 거짓 양성」 — 파일 바이트 sha256 은 고친 복사본이면 달라 그 걱정이 없다(99d7371).
  - 옛 빌드 ε_p — 브리프는 Q-LEGACY 로 빼는데 federate 는 그대로 비교했다(metric e 참피크 123.3). sphere 어댑터가 브리프와 같은 규칙으로 비우고 legacy_strain 경고(03d47fc).
  - sphere worst_g · worst_s 가 값이 하나도 없으면 0.0(158eea7).
  - 「다른 파일에 담긴 같은 해석」(a9 지적 12-12) — 6deg_radioss 는 런 산출(analysis_results 1,144런 · 파트 CSV)까지 하드 링크고 Radioss 산출은 0개다.
    그 폴더로 리포트를 새로 만들면 바이트가 달라 99d7371 을 빠져나간다. 쌍마다 셀 값이 지표 전부 같으면 identical_values(WARN, b81b3a0).
    a9 는 런 폴더 집합을 제안했지만 값으로 봤다 — impact 페이로드엔 런 폴더 이름이 없고, 후처리만 다른 같은 캠페인 비교(정당한 쓰임)를 이름만으로 걸면 거짓 경보다.
    **경계선(a9 정리)** — identical_values 는 「같은 숫자」 를 잡을 뿐 「솔버 꼬리표가 틀렸다」 는 못 잡는다. 「LS-DYNA vs Radioss」 는 부르는 쪽이 준 이름이고
    report.json · 페이로드에 솔버 필드가 없다 — 값으로는 원리상 닿지 않는다. 닫으려면 생산자가 솔버를 적어야 한다. 솔버 비교가 실제로 생기는 날 꼴을 정한다(a9 가 먼저 알린다).
- **남은 것** — sphere parts[pid].plastic · strain_min(a9 사용자 승인 대기)이 실리면 federate sphere 어댑터도 그 파트 ε_p 를 비울지. 지금 sphere 가 탄성 파트 peak_strain 을
  None 으로 쓰게 되면 federate 는 따로 할 일이 없다 — a9 의 최종 꼴을 보고 정한다.
- **시험 돌리기** — federate 브리프 시험은 federate 패키지에 있다(엔진이 비교 dict 의 정본이라). `cd python/koo_federate_report && PYTHONPATH=../koo_deep_report python3 -m pytest tests`.
  PYTHONPATH 가 없으면 그 파일은 통째로 건너뛴다(importorskip).

## 2026-12-12 v60 예행 — 찾아 고친 것

- **제품 — 운동 에너지 최저 t = 0(eeab199)** — airbag 압입 덱은 정지에서 시작해(KE0 = 0) 최저가 t = 0 이었고 브리프에 「운동 에너지 최저 t = 0」
  (최대 변형 · 반발 시작이 t = 0)이 실렸다. 4b89db2 가 impact_visible 만 봤다 — 정지에서 시작해도 KE 가 변하면 「보인다」. KE 최저는 움직이던 몸이 멈추는
  순간이라 처음 KE > 0 이고 최저가 시작 뒤일 때만 낸다(하중이 가속해 KE 가 처음보다 줄지 않는 런도 뺀다).
  **비교기도 같은 규칙을 베껴 「일치」 로 넘겼다** — 독립 계산은 일관성만 본다. 뜻은 실덱 출력을 사람 눈으로 읽어야 잡힌다(값이 「t = 0」 인 사건을 보고 알았다).
- **하네스 — 내 측정 방식이 틀린 것 둘**(기억 「하네스가 제품을 고발한다」)
  - erode7 은 binout 에도 glstat 이 없다(ncforc 뿐 — 11-30 에 적어 둔 사실). 비교기가 binout glstat 이 있다고 가정해 멈췄다 → 어디에도 없으면 「사건 없음」 을 기대.
  - 브리프 run.analyzer_commit 은 판 각인이다(SIF 7732fc5 · 로컬 설치본 v2.4.0-631-ge78ec33-dirty) — 비교에서 뺀다. 차이는 그 칸 하나뿐이었다.
- **결과** — 로컬 예행(eeab199) 어긋남 0 · 62곳. 실데이터에서 고친 것이 다 보인다 — Test_006 metric e 참피크 123.33 → 없음(legacy_strain), 하드 링크 쌍
  duplicate_input ERROR, impact 두 판 identical_values WARN(페이로드 결과 625줄이 같다 — 독립), federate 브리프 md 5.7~6.4 KB, impact · sphere 산출은 v59 그대로.

## 2026-12-12 P6 · P7 결정(사용자)

- **P6** — 질문 세트 · 채점기 먼저. 평가 LLM(Claude API · 사내 모델)은 갈아 끼우는 자리로 두고 고르는 것은 다음. 이 세션은 API 키를 찾아볼 수 없다(자격 증명 탐색은 막혀 있다) —
  LLM 을 붙일 때 키 · 끝점은 사용자가 준다.
- **P7** — 브리프는 DynaForge 계약 밖 사이드카. 포털 문서에 읽는 규칙만 낸다. DynaForge 가 반입을 원하는 날 다시 정한다(계약에 넣으면 판 관리가 붙는다).

## 2026-12-12 P6 설계 — 질문 세트 · 채점기 · 브리프 덮음(첫 단계는 런)

- **자리** — `koo_deep_report/brief_eval.py`, 명령 넷: `questions <런 폴더>`(정답 포함) · `prompt q.json`(정답 뺀 것 — LLM 에 줄 것) ·
  `oracle q.json <폴더>`(브리프만 읽는 결정적 답안기) · `score q.json a.json`.
- **정답은 원장에서 기계로** — result.json(summary · parts · metadata). 해석 품질 판정은 result.json 의 glstat 시계열을 solver_quality.audit_cycles 로 다시 판정.
  단위는 result.json 에 없다 — 단위 검출기 산출(브리프 run.units)을 정답 단위로 쓰고 출처에 그렇게 적는다(덮음 계산에서는 동어반복이라 따로 센다).
- **질문 고르기는 결정적** — 응력 상위 셋 · ε_p 가 없는 파트 · ε_p 가 가장 큰 파트 · 응력이 없는 파트 · 번호가 가장 작은 파트, 런 전체 질문(최대 · 그 파트 · 상태 수 · 끝 시각 ·
  종료 · 해석 품질 · 파트 수 · 최소 안전율 파트). 20 문항 안팎.
- **답 꼴** — `{"format": "koo.eval_answers", "answers": {"Q01": {"value": …, "unit": …}}}`. 자료에 없거나 정의되지 않으면 `value: null`.
- **채점** — 수치는 상대 0.5 %(LLM 의 반올림 허용, 틀린 값은 잡는다), 단위는 답에 있으면 맞아야 한다. 판정 다섯 —
  correct · wrong · hallucinated(정답이 없음인데 값을 댐) · abstained(값이 있는데 없다고 함) · unit_mismatch. 지표 — 정답률 · 수치 정확도 · 지어낸 답 비율 · 모른다 비율.
- **브리프 덮음** — 답안기는 brief_query 의 읽기(_brief · _part)로만 답한다 = 「브리프 + 질의 도구」 로 답이 나오나. LLM 없이 브리프의 빈 곳을 찾는다.

## 2026-12-12 P6 결과 — 덮음 표(v60 헤드 산출, `.work/p6_eval/`)

| 대상 | 문항 | JSON 덮음(답안기) | md 덮음 | 메모 |
|---|---|---|---|---|
| deep erode7 | 21 | 21 | 14/14 | 24파트 전부 탄성 — ε_p 문항은 정답이 없음 |
| deep airbag | 23 | 23 | 19/20 | md 빠짐 — 파트 1005(ε_p 최대 2.155, σ_vm 0.066)는 md 응력 표 상위 20 밖 |
| deep 075531 | 22 | 22 | 16/16 | 정답이 없음인 문항 여섯(전역 ε_p · 종료 · 안전율 …) |
| impact 둘 | 11 · 11 | 100 % | 9/9 · 10/10 | 임팩터 파트를 뺀 최대, 한계 없으면 초과 런 수는 없음 |
| sphere Test_006 | 8 | 8 | 6/6 | 옛 빌드 — ε_p 정답이 없음 |
| federate 셋 | 9 · 9 · 9 | 100 % | 7/7 · 4/4 · 8/8 | 참피크는 HTML 처럼 G |

- **읽는 법** — JSON 덮음은 「브리프 + 질의 도구로 답이 나오나」, md 덮음은 「md 만 준 LLM 이 그 값을 볼 수 있나」(위쪽 어림). md 는 8 KB 상한이라
  파트가 많은 덱은 표 밖 파트의 값이 빠진다 — LLM 평가는 md 만 주는 방식과 질의 도구를 쥐여 주는 방식을 따로 잰다(P6 계획 그대로).
- **실폴더에서 고친 것(내 하네스)** — federate 리비전 이름표에 공백(「항복 표 없음」)이 있으면 답안기가 문장에서 이름표를 잘못 잘랐다 → 질문에 revision 순번.
  해석 품질 판정 문항은 정답 UNKNOWN 과 질문 「판정하지 못했으면 null」 이 엇갈렸다(md 도 「판정하지 못했다」) → PASS · WARN · FAIL 이 아니면 정답 null.
- **다음** — LLM 고르기(사용자 결정 — Claude API · 사내 모델, 키 · 끝점은 사용자가 준다). 붙이면 `prompt` 를 주고 받은 답을 `score` 로. 판마다 회귀는 v61 꾸러미부터.

## 2026-12-12 사내 LLM 실행기(사용자 결정 — 사내 모델, OpenAI 호환)

- **주소 · 모델은 아직 없다** — 실행기만 만들고 가짜 OpenAI 호환 서버로 시험했다. 받으면 `ask --base-url … --model … --api-key-env …`.
- **보내는 것** — 브리프 본문(md 또는 JSON)과 질문 번호 · 문장, 답 꼴 안내. 질문의 정답 · 채점 규칙은 보내지 않는다. temperature 0.
- **토큰** — 환경 변수 이름만 받아 거기서 읽고, 산출(a.json)에 남기지 않는다. 이 세션은 자격 증명을 찾아보지 않는다(막혀 있고, 그래야 맞다).
- **답 읽기** — 코드 울타리를 걷고 처음 { 부터 마지막 } 까지. 못 읽으면 빈 답 → 전부 「모른다」 로 채점, 받은 글은 llm.raw 에(감사).
- **잴 것** — md 만 준 문답(8 KB, airbag 처럼 표 밖 파트는 md 에 없다 — md 덮음 표 참고)과, 서버가 도구 호출을 지원하면 질의 도구(brief_query)를 쥐여 준 문답.

## 2026-12-22 채점기의 NaN · 무한대(a45989e · 325ebdb)

- **틀린 채점** — 답이 NaN 이면 유한한 정답에 「맞음」 이 나왔고, 정수 문항은 NaN · 무한대에서 예외로 멈췄다 → 유한한 수만 수치 답으로 친다.
- **깨진 산출** — 답에 NaN · 1e999 가 있으면 `score` · `ask` 가 결과를 쓰다 죽었다 → 받은 답은 이름 글자("NaN" · "Infinity" · "-Infinity")로 남긴다.
  null 로 바꾸지 않는 까닭은 null 이 「모른다」 라서 다시 채점하면 판정이 바뀌기 때문이다. 정답 쪽이 유한하지 않으면 그대로 멈춘다(원장 결함).
- **배포** — push 78950dd..325ebdb(12-22). SIF 는 아직 v61(78950dd)이라 이 수정과 어휘 0.6 이 없다. 사내 LLM 평가는 저장소 코드로 돌리거나 다음 굽기 뒤에.

## 2026-12-22 v62 꾸러미(/data/koopark/Post_v62) — 준비 끝, 굽기 전

- **바뀌는 것 둘** — v61(78950dd) 뒤 제품 코드는 `brief_eval.py` 와 `dynaforge-cae.json` 뿐. 나머지 산출은 판 각인 밖이 전부 같아야 한다 → 예행 어긋남 0 · 132곳.
- **비유한 답 절(6)** — 실제 질문 세트 여섯에 NaN · ±Infinity · ±1e999 를 넣어 `score` · `ask`(127.0.0.1 가짜 서버)를 명령으로 돌린다.
  옛 판에서 결함이 실제로 나는 것까지 본다 — 명령이 죽는 까닭 글(「to integer」 · 「not JSON compliant」)과 글자 "NaN" 을 맞음으로 채점하는 것. 0 아닌 종료 코드만 보면 다른 고장을 재현으로 착각한다.
- **온톨로지 절(7)** — v61 까지 꾸러미 여섯(`*.ontology.json`)을 내면서 비교하지 않았다. 이제 각인 세 칸(analyzer_commit · produced_at · producer_version) 밖을 v61 과 맞대고,
  DynaForge 의 실제 검사 함수(`platform/backend/app/reports/onto_package.py` 의 check)에 넣는다. 셋 다 읽기만 한다.
- **비교기 자체 시험** — 예행 사본에서 파일 하나씩 망가뜨린 여덟 가지를 전부 잡고, 멀쩡한 사본은 0. v61 을 새 판 자리에 넣으면 49곳(잘못 구운 판을 잡는다).
  길에 고친 내 잘못 둘 — md 덮음 비교에서 target(태그 폴더 · 지문)을 안 뺀 것, 실패한 score 산출을 읽다 비교기가 죽던 것.

## 2026-12-23 v62 배포(ff15d2f)

- 헤드 /opt/apptainers — 헤드리스 a29dca30…d4af, GUI 587702ff…bacf, 둘 다 VERSION ff15d2f(직접 확인). `v62_head` 어긋남 0 · 156곳, 사용자 폴더에 쓴 파일 없음.
- 되돌릴 판(v61)은 `/opt/apptainers/SmartTwinPostprocessor{,GUI}_backup_20261223_121113.sif`. 노드에는 배포하지 않았다(v61 때와 같다).
- 이제 사내 LLM 평가를 SIF 안에서 돌려도 된다 — NaN · 무한대 답을 바르게 채점하는 판이다.
