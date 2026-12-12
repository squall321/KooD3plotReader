# 브리프 읽는 규칙 — 런 브리프(koo.brief) · 캠페인 브리프(koo.campaign_brief)

시뮬 결과를 AI(와 사람)가 바로 읽게 리포트 도구가 함께 쓰는 요약 파일이다. 이 문서는 그 파일을 읽는 쪽(포털 · MCP 도구 · 에이전트)의 규칙이다.
v60(7b5e6ff, 2026-12-12) 기준. **DynaForge 계약 밖의 사이드카다**(2026-12-12 사용자 결정) — 계약 산출물은 온톨로지 꾸러미(`report.ontology.json`)이고,
브리프는 판이 바뀔 수 있으니 읽는 쪽이 `format` · `format_version` 을 확인한다.

## 1. 어디에 있나

| 종류 | 파일 | 쓰는 도구 |
|---|---|---|
| 런 브리프 | deep 산출 폴더의 `report.brief.json` · `report.brief.md` | `koo_deep_report`(report.html · 온톨로지 꾸러미 다음에 쓴다) |
| 캠페인 브리프 — impact | 리포트 HTML 곁 `impact_report.campaign_brief.json` · `.md` | `koo_impact_report` |
| 캠페인 브리프 — sphere | 리포트 HTML 곁 `report.campaign_brief.json` · `.md` | `koo_sphere_report`(`--from-json` 재생성 포함) |
| 캠페인 브리프 — federate | 출력 HTML 곁 `<HTML 줄기>.campaign_brief.json` · `.md` | `koo_federate_report` |

- 이름이 겹치지 않는다 — 런은 `report.brief.*`, 캠페인은 `*.campaign_brief.*`. 런 브리프를 찾을 때 캠페인 것을 집지 않는다.
- 브리프를 못 쓰면 도구는 한 줄 알리고 리포트는 그대로 낸다(브리프가 없다고 리포트가 실패한 것이 아니다).

## 2. 정본과 출처

- **브리프는 파생이다.** 숫자를 새로 만들지 않고 원장에서 고르고 센다. 원장은 런이면 `analysis_result.json` · `result.json`, 캠페인이면 `report.json`(federate 는 비교 dict — `--json` 이 없으면 HTML 이 그 dict 를 품는다).
- `source` 에 원장 파일 이름과 sha256 이 있다. 원장의 sha256 이 다르면 브리프가 낡은 것이다 — 리포트를 다시 만든다.
- 수치의 정본은 JSON 이다. `.md` 는 같은 내용을 결정적 틀로 줄인 것(8 KB 상한 — 넘으면 표 행을 줄인다)이라 행이 덜 실릴 수 있다.

## 3. 판

| format | format_version | 구분 |
|---|---|---|
| `koo.brief` | 1 | 런 하나(deep) |
| `koo.campaign_brief` | 1 | `producer.kind` 로 `impact` · `sphere` · `federate` — 종류마다 본문 꼴이 다르다 |

모르는 format · 판이면 JSON 본문을 해석하지 말고 `.md` 를 그대로 보여 준다.

## 4. 본문

- **런 브리프** — `run`(덱 · 상태 수 · 끝 시각 · 종료 · 단위 · 해석 품질 · 침식 · 분석기 판) · `key`(핵심 최대값) · `parts`(파트별 피크 · 시각 · 요소 · 한계 · 안전율) ·
  `events`(첫 맞물림 · 접촉력 최대 · 침식 시작 · 총에너지 표류 WARN/FAIL 첫 시각 · 운동 에너지 최저 · 파트 피크) · `series`(응력 상위 세 파트의 솎은 σ_vm 이력, 피크 보존) ·
  `quality` · `figures` · `definitions`.
- **캠페인 브리프(impact · sphere)** — `campaign`(DOE · 런 수 · 단위 · 순위 규칙) · `key`(런 전체의 최대) · `distribution`(런 값의 최소 · 사분위 · 최대) ·
  `worst_cases`(위험 런 상위 10 — 런 키와 런 브리프 경로) · `exceed`(항복 초과 런) · `quality` · `findings` · `definitions`.
- **캠페인 브리프(federate)** — `campaign`(리비전 · 기준 · 비교 지표 · 공통 격자) · `key.per_revision`(리비전별 참피크 · 기준 대비 Δ%) · `cells_delta`(셀 Δ 요약 —
  리포트 HTML 요약 문장과 같은 규칙) · `worsened_cells` · `parts`(기준 순위) · `parts_worsened` · `behavior`(거동 전이) · `findings_diff` · `quality` · `definitions`.
- 낱말의 뜻은 브리프 안 `definitions` 가 정본이다(그 브리프에 나온 것만 싣는다).

## 5. 없는 값

- **없는 값은 `null` 이다 — 0 이 아니다.** 0 은 잰 0 이다. 값 칸이 `null` 이면 같은 칸에 `reason` 이 붙고(예: `{"value": null, "unit": "-", "reason": "ELASTIC 재료 — 유효 소성 변형률이 정의되지 않는다"}`),
  `quality` 에 코드가 붙는다. 읽는 쪽은 `null` 을 숫자로 바꾸거나 정렬에 넣지 않는다.
- **키가 있으면 아는 것, 없으면 모르는 것.** 예: impact `part_plasticity` 는 판정한 파트만 싣는다 — 빠진 파트를 `false` 로 읽지 않는다.
- 사건이 없으면 목록에 없다. 「운동 에너지 최저」 는 움직이며 시작해 KE 가 줄어든 런에만, 총에너지 표류 시각은 표류 게이트가 뜻이 있는 런에만 있다.

## 6. 품질 코드

수치마다 믿을 정도를 붙이는 표준 코드다. 정의 · 내는 곳은 `quality-codes.md` 가 정본이다.
`Q-UNMEASURED`(값 없음) · `Q-UNIT`(단위 미상) · `Q-TERM`(비정상 종료) · `Q-NO-LIMIT`(한계 없음 — 안전율 없음) · `Q-ERODED`(침식) · `Q-SOLVER`(에너지 균형 경고 · 판정 못 함) ·
`Q-NO-IMPACT`(충격이 안 보인 런) · `Q-LOAD`(적재 진단) · `Q-PARTIAL-LIMIT`(한계 일부 미계측) · `Q-LEGACY`(옛 빌드 — 측정으로 읽지 말 것) · `Q-NO-PLASTIC`(ε_p 를 싣지 않은 파트) ·
`Q-TRUNC`(잘린 시계열) · `Q-GATED`(federate 미판정 셀) · `Q-COMPARE`(federate 비교 조건 경고 — 원 코드는 `cause`, 심각도는 `severity`).
federate 엔진의 ERROR(`severity: "ERROR"` — 중복 입력 · 판정 가능 셀 0 …)가 있으면 그 비교의 Δ 를 결과로 말하지 않는다. `.md` 는 그 경우 핵심 표보다 먼저 굵게 적는다.

## 7. 단위

- 런: `run.units`(`detected` false 면 「덱 단위」 — MPa · mm 로 단정하지 않는다, `Q-UNIT`). 캠페인: `campaign.units` · `campaign.unit`.
- impact 의 `peak_g` 는 이름과 달리 g 가 아니라 덱 단위 가속도다(정의에 적혀 있다). federate 의 가속도 비교는 리포트 HTML 처럼 G(÷ `g_divisor`)다.

## 8. 찾아 내려가기 · 질의

- 캠페인 → 런: `worst_cases[].case_key`(impact 는 위치 이름, sphere 는 런 폴더)와 `run_brief`(그 런의 런 브리프 경로, 있으면). federate → 리비전: `revisions[].path` · `campaign_brief`.
- SIF 명령 `koo_brief <show|parts|part|series|events|compare|worst> <폴더> …` — 런 브리프만 읽는다(캠페인 브리프를 주면 rc 2). 응답은 작은 JSON 에 출처와 품질 코드를 함께 싣는다.
- MCP — `result_brief` · `result_query` · `result_compare`(smarttwinmcp, 읽기 전용).
