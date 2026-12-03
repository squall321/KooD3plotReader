# SmartTwinMCP 결과 질의 도구 셋 — 제안(KooD3plotReader → smarttwin_mcp 정본)

읽는 이: `KooSlurmInstallAutomationRefactory/dashboard/smarttwin_mcp` 도구를 관리하는 세션.
목적: AI 가 deep 산출 폴더를 다 읽지 않고 결과를 묻게 한다(계획 `plan.md` P5). 도구는 **읽기 전용**이다(사용자 결정 11-28).

## 1. 후처리 쪽 계약 — `brief_query`

- 부르기
  - v57 부터: `apptainer exec --no-home --bind /data /opt/apptainers/SmartTwinPostprocessor.sif python3 -m koo_deep_report.brief_query <명령> …`
  - v58 부터는 같은 인자로 `… SmartTwinPostprocessor.sif koo_brief <명령> …` 도 된다.
- 입력은 deep 산출 폴더다. 그 폴더에 `report.brief.json` 이 있어야 하는데, v57 이상으로 후처리한 런에만 있다. 옛 런은 `job_postprocess mode=deep` 으로 다시 만들어야 한다.
- 출력은 stdout 에 JSON 하나다. 종료 코드는 셋이다.
  - 0 — `{"command", "answer", "source": [{file, sha256}], "quality": [...]}`.
  - 2 — `{"command", "error"}`. 브리프 · 파트 · 물리량이 없을 때다. 0 으로 채우지 않는다.
  - 인자 오류 — argparse 가 stderr 에 사용법을 찍고 2 로 끝난다. JSON 이 아니므로 스키마 enum 으로 막는다.

| 명령 | 인자 | answer |
|---|---|---|
| `show <폴더>` | — | `{"markdown"}` — 브리프 마크다운(8 KB 이하) |
| `parts <폴더>` | — | 파트 행 목록(응력 순) — part_id · name · von_mises · time · safety_factor · plastic_strain · displacement |
| `part <폴더> <id>` | — | 그 파트 전체(peak · limits) + 품질 코드(런 + 파트) |
| `series <폴더> <id>` | `--quantity` von_mises · plastic_strain · max_principal · min_principal · vm_strain · max_principal_strain · min_principal_strain · acceleration, `--points N`(기본 24) | 원장 이력을 피크를 지켜 솎은 t · v, unit(검출 단위계) · ledger_unit · n_source · global. 원장이 브리프 뒤에 바뀌었으면 warning |
| `events <폴더>` | — | 사건(시각 순) — peak_von_mises · first_engage · peak_contact_force · erosion_start |
| `compare <A> <B>` | — | 같은 파트의 σ_vm · ε_p · 변위 · 안전율 {a, b, diff}, only_a · only_b, 런 머리, 품질 코드 a · b |
| `worst <폴더…>` | `--by` von_mises · plastic_strain · displacement · safety_factor | 폴더마다 가장 나쁜 파트를 나쁜 순으로(안전율은 작을수록 나쁨). 값 없는 폴더는 맨 뒤에 사유와 함께 |

품질 코드 표는 `docs/ai_readable_results_2026-11/quality-codes.md` 에 있다(Q-UNMEASURED · Q-UNIT · Q-TERM · Q-NO-LIMIT · Q-ERODED · Q-SOLVER · Q-TRUNC).

## 2. 제안 도구 셋

표지는 셋 다 readOnly true · destructive false · idempotent true 다.

1. **`result_brief`** — 인자는 `{registry_id | work_dir | report_dir, run?}`.
   - `report_dir` 를 주면 `show` 와 `parts` 를 돌려준다.
   - 잡을 주면 `resolve_job` → output_dir 아래에서 `report.brief.json` 을 찾는다. 깊이는 5 정도로 제한한다. 잡마다 deep 산출 위치가 다르다 — `Run_*/Output/report/` · `comparison_reports/Run_*/…` 등.
   - 찾은 뒤에는 세 가지를 돌려준다. 브리프 있는 런 수와 없는 런 수, `worst --by von_mises` 와 `worst --by safety_factor` 상위 N, 그리고 브리프 없는 런은 `job_postprocess mode=deep` 이 필요하다는 안내.
   - `run` 을 주면 그 런의 `show` 를 돌려준다.
2. **`result_query`** — 인자는 `{report_dir, command: parts|part|series|events, part_id?, quantity?, points?(4~200)}`. `brief_query` 를 그대로 부른다.
3. **`result_compare`** — 인자는 `{report_dir_a, report_dir_b}`. `brief_query compare` 를 부른다.

## 3. 검증

- 후처리 쪽은 시험 `python/koo_deep_report/tests/test_brief_query.py` 여섯 개로 본다(값 · 출처 · 품질 · 피크 · 오류 · 낡은 원장 · 비교 · 순위). 실폴더 넷에서도 돌렸다.
- v57 굽기가 끝나면 KooD3plotReader 쪽이 SIF 안에서 `python3 -m koo_deep_report.brief_query` 를 돌려 보고 알린다. v58 에서는 `koo_brief` 래퍼가 추가된다.
