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
