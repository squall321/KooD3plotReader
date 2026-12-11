# 품질 코드 표 — AI 브리프 · (앞으로) 온톨로지 · HTML 이 같은 이름을 쓴다

수치마다 「믿을 수 있는 정도」 를 붙이는 표준 코드다(계획 P2). 브리프(`report.brief.json` 의 `quality`)가 먼저 쓰고,
온톨로지 꾸러미 · HTML 은 이 표의 이름을 따른다. 코드는 영어, 문장은 한국어. 새 코드는 이 표에 먼저 올린다.

| 코드 | 뜻 | 붙는 곳(part_id) | 내는 곳 · 근거 |
|---|---|---|---|
| `Q-UNMEASURED` | 그 값이 없다 — 0 이 아니다. 사유를 함께 싣는다 | 파트 | deep `PartSummary` 의 None(응력 이력 없음 · 소성 변형률 이력 없음 · 절점 최대 변위 없음)과 `peak_stress_reason` · `peak_disp_reason` |
| `Q-UNIT` | 단위계를 판정하지 못했다 — 값은 덱 단위 그대로 | 런 · 캠페인 | 그림 꾸러미의 단위 검출(koo_impact_report 밀도 · 끝 시각) 실패, 응력 단위 라벨이 `deck_units`. federate 는 엔진 경고 unit_unknown(환산 불가) · unit_unlabeled(라벨 없음 — 리비전 간 단위를 확인 못 함) |
| `Q-TERM` | 해석이 비정상 종료했거나 종료 상태를 모른다 | 런 | `SimInfo.normal_termination`(glstat · d3hsp) False · None |
| `Q-NO-LIMIT` | 한계 응력이 없어 안전율을 내지 않았다 | 런 | 모든 파트의 `safety_factor` 가 None(재료 카드 항복 없음 · `--yield-stress` 없음) |
| `Q-ERODED` | 침식 — 지운 요소는 응력 · 변형률 통계에서, 떨어져 나간 절점은 운동 지표에서 뺐다 | 런 | 분석기 `analysis_result.json` 머리 `metadata.erosion`(한 상태 최대 삭제 수 · 첫 삭제 시각 · 상태) |
| `Q-SOLVER` | 해석 품질 경고 · 실패 — 에너지 균형이 산업 기준을 넘었다. 또는 판정하지 못했다(문장이 「판정하지 못했다 — 사유」) | 런 | glstat(ASCII, 없으면 binout 의 glstat) → `koo_impact_report.solver_quality`(총에너지 표류 2 · 5 %, 모래시계 10 · 20 %, 미끄럼 에너지 5 · 10 %) WARN · FAIL. 판정 불가 — glstat 없음 · 주기 0 · UNKNOWN(정지에서 시작한 런 등) · 검출기 없음 |
| `Q-NO-IMPACT` | 충격이 glstat 창에 안 보인 런 — 임팩터가 닿지 않았을 수 있고 응답은 노이즈 수준일 수 있다 | 캠페인(런 수 · 런 키) | impact report.json `solver_quality[런].summary.impact_visible` false |
| `Q-LOAD` | 적재 진단 — 일부 런 · 파트 값이 빠졌거나 제한이 있다(종류별 개수) | 캠페인 | impact report.json `load_issues`(kind · pos_name · msg) |
| `Q-PARTIAL-LIMIT` | 한계 일부를 못 잰 런 — 그 런의 안전율은 실제보다 클 수 있다(구속하는 한계가 빠졌을 수 있다) | 캠페인(런 수 · 런 키) | sphere `yield_map.evaluate` 의 complete=False |
| `Q-LEGACY` | 옛 빌드 산출 — 측정으로 읽지 말 것(다시 후처리해 확인) | 캠페인 | sphere report.json 에 peak_plastic_strain 별칭(2026-09-04)이 없거나 분석기 빌드 기록 tool_builds 가 없다 = 2026-09 무결성 수선 전 빌드이거나 그 재생성본. 그 빌드의 ε_p 는 잘못 읽은 값(a9 확인) — 브리프는 ε_p 를 뺀다. federate 는 sphere 어댑터가 같은 규칙으로 ε_p 를 비우고 엔진 경고 legacy_strain 을 낸다 |
| `Q-NO-PLASTIC` | ε_p 를 싣지 않은 파트 — 탄성 · 강체 재료라 정의가 없거나(재료 판정), 관측 최소가 음수라 그 칸이 ε_p 가 아니다 | 런(파트 묶음 part_ids) · 캠페인 | deep keyword_parser MaterialInfo.has_plasticity(False) · 관측 최소 < 0. impact report.json part_plasticity · strain_negative, sphere parts[pid].plastic · strain_min |
| `Q-GATED` | 미판정 셀 — 한 리비전이라도 값이 없거나 신뢰 게이트(충격 안 보임 · 해석 FAIL)를 못 넘어 그 셀의 Δ 를 내지 않았다. 리비전 우열 · 파트 최악은 나머지 셀로만 | 캠페인(federate — 셀 수 · 셀 키 · 사유별 개수) | federate 비교 cells[].gated · gate_reason(compare.build_comparison, trust_gate) |
| `Q-COMPARE` | 리비전 비교 조건 경고 — federate 엔진이 낸 경고 가운데 공용 코드(Q-UNIT · Q-LEGACY)로 옮기지 않은 것. 원 코드는 cause, 문장은 엔진 문장 그대로, 엔진 심각도(ERROR · WARN · INFO)는 severity | 캠페인(federate) | federate 비교 warnings[] — duplicate_input · no_comparable_cells · behavior_transition · unmatched_parts · grid_mismatch … 엔진 ERROR 는 브리프 마크다운 핵심 표보다 먼저 굵게 |
| `Q-TRUNC` | 시계열이 잘려 피크 요소 번호가 없다 — 피크 값 · 시각은 전 상태 기준 그대로 | 파트 | deep `PartSummary.peak_element_reason` 이 「시계열 잘림」(옛 analysis_result.json — 분석기는 63577f5 부터 자르지 않는다). 다른 사유로 요소 번호가 없으면 Q-UNMEASURED |

**앞으로 넣을 것(P2 남은 일)** — `Q-NAN`(비정상 값 — 해석이 산 요소에서 발산한 값, 예: erode7 산 요소 절점 속도 7.6e11 mm/s),
단위 검출 근거(밀도 · 끝 시각)를 Q-UNIT 문장에.
