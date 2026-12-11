# 캠페인 리포트 JSON(impact · sphere · federate 비교)에서 AI 브리프를 파생 — 리포트가 정본, 크기는 런 수와 무관
"""계획 docs/ai_readable_results_2026-11/plan.md 의 P4.

- report.json 이 정본이다. 브리프는 고르기 · 집계(사분위 · 상위 N · 개수)와 품질 코드 · 정의만 더하고 새 숫자를 만들지 않는다.
  머리 source 에 report.json(과 HTML)의 sha256 — 숫자가 고쳐지는 곳은 report.json 하나다.
- 온톨로지 꾸러미(`ontology.emit.beside`)와 같은 꼴로 리포트 도구가 JSON · HTML 을 다 쓴 뒤 `beside` 를 부른다 —
  HTML 곁에 <줄기>.campaign_brief.json · .md. 실패해도 도구는 죽지 않는다(리포트가 정본).
  이름에 campaign 을 넣는다 — sphere 의 HTML 은 report.html 이라 <줄기>.brief.json 이면 런(deep) 브리프 report.brief.json 과 겹친다.
- 크기는 런 수와 무관하다 — 분포, 위험 런 상위 TOP_N, 품질 코드별 런 수 + 런 키 TOP_N 개까지. 런 전체는 report.json 에 있고
  런 키(case_key)와 run_dir 로 내려간다(런의 deep 브리프가 있으면 그 경로).
- 없는 값은 건너뛰고 세지 않는다(0 으로 채우지 않는다). 품질 코드는 docs/ai_readable_results_2026-11/quality-codes.md.
- federate 는 리비전 비교 dict(koo_federate_report.compare.build_comparison)가 정본이다. HTML 이 그 dict 를 통째로 품으니
  JSON(--json)이 없으면 출처는 HTML 의 sha256 — 도구가 dict 를 `beside(..., report=)` 로 넘긴다.
"""
from __future__ import annotations

import json
import math
import statistics
import sys
from pathlib import Path

from .brief import MD_LIMIT, _finite, _fmt, _num, _sha256

FORMAT = "koo.campaign_brief"
FORMAT_VERSION = 1
TOP_N = 10

#: impact 결과 필드 → (브리프 이름, unit_labels 키)
IMPACT_METRICS = (("peak_stress", "von_mises", "stress"), ("peak_g", "acceleration", "acc"),
                  ("peak_strain", "plastic_strain", "strain"), ("peak_disp", "displacement", "disp"))
NAMES = {"von_mises": "σ_vm", "acceleration": "가속도", "plastic_strain": "ε_p", "displacement": "변위", "safety_factor": "안전율"}
FINDINGS_MD = 5   # 마크다운에 싣는 소견 수 — 같은 꼴 소견이 파트 수만큼 반복되면 다른 절을 밀어낸다(a9 검토)

#: sphere 결과 필드(results_summary[].parts[pid]) → (브리프 이름, unit_labels 키)
SPHERE_METRICS = IMPACT_METRICS
#: sphere 한계 기준(yield_map) → 런 파트 항목의 관측 피크 키(sphere report/json_report 가 쓰는 이름)
SPHERE_CRITERIA = {"von_mises": "peak_stress", "max_principal": "peak_principal_stress"}

DEFINITIONS_SPHERE = {
    "case": "런 하나 = 낙하 방향 하나(case_key = run_folder, 이름표 angle.name). 런 값은 그 런 파트들의 최대",
    "von_mises": "파트 von Mises 응력 피크(분석기 응력 이력 — 솔리드 적분점 최대 · 셸 층 최대)",
    "acceleration": "파트 가속도 크기의 피크를 G 로 — 덱 가속도 ÷ g_factor(unit_system). 단위계를 판정하지 못했으면 기본 환산으로 계산한 값이라 틀릴 수 있다",
    "plastic_strain": "유효 소성 변형률 ε_p 의 파트 최대(분석기 strain_history)",
    "displacement": "파트 절점 변위 크기의 최대 — 낙하 덱은 전 파트가 강체 이동(낙하 거리)을 공유하므로 변형이 아니라 낙하 거리가 대부분이다",
    "safety_factor": "런의 최소 안전율 — 파트마다 sphere yield_map.evaluate(한계 / 관측 피크, 한계 여럿이면 작은 쪽)를 하고 그 런 파트들의 최소. "
                     "한계 일부를 못 잰 런(complete false)은 실제보다 클 수 있다(구속하는 한계가 빠졌을 수 있다)",
    "distribution": "런 값들의 최소 · 사분위(포함 방식) · 최대 — 값 없는 런은 세지 않는다(n)",
    "ranking": "위험 런 순위 — 한계가 있으면 런의 최소 안전율(작은 순, min_safety_factor), 없으면 런의 최대 σ_vm(큰 순, max_von_mises)",
    "sphere_coverage": "구면 덮음 — report.json 의 비율(0~1)을 백분율로",
}


DEFINITIONS_IMPACT = {
    "case": "런 하나 = 임팩터 위치 하나(case_key = pos_id). 런 값은 그 런 파트들의 최대 — 임팩터 파트(campaign.impactor.part_id)는 기기 응답이 아니라 뺐다(리포트 HTML 과 같은 규칙)",
    "von_mises": "파트 von Mises 응력 피크(분석기 응력 이력 — 솔리드 적분점 최대 · 셸 층 최대)",
    "acceleration": "파트 가속도 크기 |a| 의 피크 — 원 필드 이름이 peak_g 지만 g 가 아니라 덱 단위 가속도다",
    "plastic_strain": "유효 소성 변형률 ε_p 의 파트 최대(분석기 strain_history)",
    "displacement": "파트 절점 변위 크기의 최대",
    "distribution": "런 값들의 최소 · 사분위(포함 방식) · 최대 — 값 없는 런은 세지 않는다(n)",
    "exceed": "파트 항복 응력(판정에 쓴 값 yield_stress_used — 재료 카드 또는 --yield-stress)을 넘은 파트가 있는 런 — report.json 의 yield_exceedances(리포트 소견과 같은 판정), 안전율 = 항복 / 피크 응력",
    "solver": "런마다 glstat 에너지 균형 판정(PASS · WARN · FAIL · UNKNOWN) — impact solver_quality",
    "impact_visible": "glstat 창 안에서 운동 에너지가 실제로 변했는가 — false 면 임팩터가 닿지 않았을 가능성",
}


DEFINITIONS_FEDERATE = {
    "revision": "리비전 하나 = 같은 시험 축을 다른 설계 · 해석으로 돌린 리포트 하나(revisions[].path). 기준(baseline) 대비로 잰다",
    "cell": "비교 축의 한 점 — impact 는 임팩터 위치, sphere 는 낙하 방향(roll · pitch · yaw). 리비전마다 공통 격자에 맞춘다. 셀 값은 그 셀 파트들의 최악",
    "true_peak": "리비전 원본(공통 격자로 맞추기 전) 셀 값의 최악 — 리포트 HTML 의 「참피크 (실측)」. 미판정 셀도 포함해 고른다 — "
                 "그 셀이 미판정이면 cell_gated true(충격 안 보임 · 해석 FAIL 셀의 값일 수 있다)",
    "grid_worst": "공통 격자 셀 값의 최악 — 보간 · 최근접 대체가 섞이면 참피크보다 낮을 수 있다",
    "delta_pct": "기준 대비 변화율(%) — 악화량 기준이라 + 가 나빠짐. 압축측 지표(σ3 · ε3)는 값이 음수라 더 음수가 될수록 +",
    "cells_delta": "셀마다 기준 대비 Δ% — 개선(< 0) · 악화(> 0) · 같음(= 0) 셀 수, 중앙(정렬한 값의 n//2 번째 — 리포트 HTML 요약과 같은 규칙) · "
                   "최대 개선 · 최대 악화. 미판정 셀은 세지 않는다",
    "gated": "미판정 셀 — 한 리비전이라도 값이 없거나 신뢰 게이트(충격 안 보임 · 해석 FAIL)를 못 넘은 셀. 그 셀의 Δ 는 내지 않고, "
             "파트 최악 집계에서도 모든 리비전에서 똑같이 뺀다",
    "part_worst": "파트의 리비전별 최악 — 미판정이 아닌 셀에서만. 순위 1 = 그 리비전에서 가장 나쁜 파트",
    "behavior": "impact 거동 분류(no-contact · bounce · rebound)가 기준과 달라진 셀 — 그 셀의 Δ 는 다른 물리 상태끼리의 비교다",
    "findings_diff": "리포트 소견을 기준과 맞대어 — 신규 · 해소 · 유지 · 수치 변동(같은 소견의 숫자만 바뀜)",
}
#: federate 엔진 경고 코드 → 뜻이 같은 공용 품질 코드. 나머지는 Q-COMPARE(원 코드는 cause)
FEDERATE_CODES = {"unit_unknown": "Q-UNIT", "unit_unlabeled": "Q-UNIT", "legacy_strain": "Q-LEGACY"}


def _quartiles(vals: list[float]) -> dict | None:
    if not vals:
        return None
    if len(vals) == 1:
        q1 = med = q3 = vals[0]
    else:
        q1, med, q3 = statistics.quantiles(vals, n=4, method="inclusive")
    return {"n": len(vals), "min": min(vals), "q1": q1, "median": med, "q3": q3, "max": max(vals)}


def _run_brief(run_dir) -> str | None:
    """런 폴더 아래(깊이 4 까지) deep 브리프 report.brief.json — 없으면 None"""
    if not run_dir or not Path(run_dir).is_dir():
        return None
    for pat in ("report.brief.json", "*/report.brief.json", "*/*/report.brief.json", "*/*/*/report.brief.json"):
        hit = sorted(Path(run_dir).glob(pat))
        if hit:
            return str(hit[0])
    return None


def _impact(report: dict) -> dict:
    sp = report.get("sim_params") or {}
    # 단위계를 못 정했으면(units "") 라벨을 믿지 않는다 — 덱 단위 그대로라고 싣는다
    labels = dict(sp.get("unit_labels") or {}) if sp.get("units") else {}
    if "strain" in labels and not labels["strain"]:
        labels["strain"] = "-"
    sq = report.get("solver_quality") or {}
    pos = {p["pos_id"]: p for ps in (report.get("positions_by_face") or {}).values() for p in ps}
    names = {p["part_id"]: p.get("part_name") or "" for p in report.get("parts") or []}

    # 임팩터 파트는 기기 응답이 아니다 — 리포트 HTML 의 C3 규칙(payload doe · analytics)과 같이 집계에서 뺀다
    imp = report.get("impactor") or {}
    imp_pid = int(imp["part_id"]) if imp.get("part_id") is not None else None
    rows = [r for r in report.get("results") or [] if imp_pid is None or int(r.get("part_id", -1)) != imp_pid]

    cases: dict[str, dict] = {}
    for r in rows:
        c = cases.setdefault(r["pos_id"], {"face": r.get("face"), "x": r.get("x"), "y": r.get("y")})
        for field, name, _ in IMPACT_METRICS:
            v = r.get(field)
            if _num(v) and (name not in c or v > c[name][0]):
                c[name] = (float(v), r["part_id"])
    order = sorted(cases)
    n_all = len(pos) or int((report.get("doe_config") or {}).get("n_runs") or len(cases))

    def verdict(k):
        e = sq.get(k) or {}
        return e.get("pass_fail") if e.get("available") else None

    def visible(k):
        e = sq.get(k) or {}
        return (e.get("summary") or {}).get("impact_visible") if e.get("available") else None

    seen = [k for k in order if visible(k) is True]
    some_hidden = any(visible(k) is False for k in order)
    key, dist, dist_vis = {}, {}, {}
    for _, name, ukey in IMPACT_METRICS:
        have = [k for k in order if name in cases[k]]
        dist[name] = _quartiles([cases[k][name][0] for k in have])
        dist_vis[name] = _quartiles([cases[k][name][0] for k in seen if name in cases[k]])
        if have:
            k = max(have, key=lambda x: cases[x][name][0])
            v, pid = cases[k][name]
            key[name] = {"value": v, "unit": labels.get(ukey, "덱 단위"),
                         "case_key": k, "part_id": pid, "part_name": names.get(pid, ""),
                         "face": cases[k]["face"], "x": cases[k]["x"], "y": cases[k]["y"],
                         "solver": verdict(k), "impact_visible": visible(k)}
        else:
            key[name] = None

    ranked = sorted((k for k in order if "von_mises" in cases[k]), key=lambda k: -cases[k]["von_mises"][0])
    worst = []
    for k in ranked[:TOP_N]:
        c, run_dir = cases[k], (pos.get(k) or {}).get("run_dir")
        worst.append({"case_key": k, "face": c["face"], "x": c["x"], "y": c["y"],
                      "von_mises": {"value": c["von_mises"][0], "part_id": c["von_mises"][1]},
                      "acceleration": c["acceleration"][0] if "acceleration" in c else None,
                      "solver": verdict(k), "impact_visible": visible(k),
                      "run_dir": run_dir, "run_brief": _run_brief(run_dir)})

    quality: list[dict] = []

    def flag(code, keys, message, **extra):
        quality.append({"code": code, "n_cases": len(keys), "case_keys": keys[:TOP_N], "message": message, **extra})

    no_hit = [k for k in order if visible(k) is False]
    if no_hit:
        flag("Q-NO-IMPACT", no_hit, f"충격이 glstat 창에 안 보인 런 {len(no_hit)}/{n_all} — 임팩터가 닿지 않았을 수 있고 그 런의 응답은 노이즈 수준일 수 있다")
    fails = [k for k in order if verdict(k) == "FAIL"]
    warns = [k for k in order if verdict(k) == "WARN"]
    unjudged = [k for k in order if verdict(k) in (None, "UNKNOWN")]
    if fails or warns or unjudged:
        flag("Q-SOLVER", fails or warns or unjudged,
             f"해석 품질 FAIL {len(fails)}/{n_all} · WARN {len(warns)}/{n_all} · 판정 불가 {len(unjudged)}/{n_all} — FAIL · WARN 런의 수치는 잠정치다",
             n_fail=len(fails), n_warn=len(warns), n_unjudged=len(unjudged))
    issues = [i for i in report.get("load_issues") or [] if isinstance(i, dict)]
    if issues:
        kinds: dict[str, int] = {}
        for i in issues:
            kinds[str(i.get("kind") or "?")] = kinds.get(str(i.get("kind") or "?"), 0) + 1
        flag("Q-LOAD", [], f"적재 진단 {len(issues)}건 — " + " · ".join(f"{k} {n}" for k, n in sorted(kinds.items()))
             + " (원문은 report.json load_issues — 해당 런 · 파트의 일부 값이 빠졌거나 제한이 있다)", n_issues=len(issues), kinds=kinds)
    no_vm = [k for k in sorted(set(pos) | set(cases)) if "von_mises" not in cases.get(k, {})]
    if no_vm:
        flag("Q-UNMEASURED", no_vm, f"응력 값이 없는 런 {len(no_vm)}/{n_all} — 분포 · 순위에서 빠졌다")
    if not sp.get("units"):
        flag("Q-UNIT", [], "단위계를 판정하지 못했다 — 값은 덱 단위 그대로다(MPa · mm 로 단정하지 말 것)")
    # ε_p 를 싣지 않은 까닭 — 적재기의 재료 판정(part_plasticity — 아는 파트만)과 관측 음수 쌍(strain_negative). 옛 report.json 은 키가 없어 말하지 않는다
    elastic = sorted(int(k) for k, v in (report.get("part_plasticity") or {}).items()
                     if v is False and (imp_pid is None or int(k) != imp_pid))
    neg = [x for x in report.get("strain_negative") or [] if imp_pid is None or int(x[1]) != imp_pid]
    if elastic or neg:
        msg = ([f"탄성 · 강체 재료 파트 {len(elastic)}개(파트 {', '.join(map(str, elastic[:10]))}{' …' if len(elastic) > 10 else ''})"
                " — 유효 소성 변형률이 정의되지 않아 ε_p 를 싣지 않았다"] if elastic else []) \
            + ([f"관측 ε_p 음수 {len(neg)}쌍(위치 × 파트) — 유효 소성 변형률은 음수가 될 수 없어 그 칸은 ε_p 가 아니다(싣지 않았다)"] if neg else [])
        flag("Q-NO-PLASTIC", sorted({str(x[0]) for x in neg}), "; ".join(msg), part_ids=elastic, n_negative=len(neg))

    # 항복 초과는 report.json 의 판정(impact analyzer.yield_exceedances)을 그대로 읽는다 — 다시 셈하지 않는다
    exceed = None
    # 한계 유무는 판정에 실제로 쓴 항복값(yield_stress_used — 재료 카드 또는 --yield-stress)으로 본다. 그 키 전 판은 재료 카드 표
    used = report.get("yield_stress_used")
    if used is None:
        used = sp.get("yield_stress_by_part")
    if not used:
        flag("Q-NO-LIMIT", [], "파트 항복 응력이 없어 한계를 넘은 런을 세지 않았다")
    elif "yield_exceedances" not in report:
        flag("Q-NO-LIMIT", [], "옛 report.json — 항복 초과 판정(yield_exceedances)이 없어 한계를 넘은 런을 세지 않았다(리포트를 다시 만들 것)")
    else:
        ex = [e for e in report["yield_exceedances"] or [] if imp_pid is None or int(e.get("part_id", -1)) != imp_pid]
        over = sorted({e["pos_id"] for e in ex})
        low = min(ex, key=lambda e: e["safety_factor"]) if ex else None
        exceed = {"limit_source": "yield_stress_used" if "yield_stress_used" in report else "yield_stress_by_part",
                  "n_cases": len(over), "case_keys": over[:TOP_N],
                  "min_safety_factor": {"value": low["safety_factor"], "case_key": low["pos_id"], "part_id": low["part_id"]}
                  if low else None}

    v0 = imp.get("initial_velocity") or sp.get("impactor_v0")
    faces = [f"{f.get('code', '')} {f.get('name', '')}".strip() for f in report.get("faces") or []]
    return {
        "campaign": {"kind": "impact", "project": report.get("project_name", ""),
                     "doe": (report.get("doe_config") or {}).get("kind") or sp.get("doe_kind", ""),
                     "n_cases": n_all, "n_cases_with_results": len(cases), "n_failed": sp.get("n_failed"),
                     "faces": faces, "t_final": sp.get("t_final"), "n_states": sp.get("n_states"),
                     "impactor": {"type": imp.get("type"), "part_id": imp_pid, "radius": imp.get("radius"),
                                  "mass": imp.get("mass_override") or sp.get("impactor_mass"), "velocity": v0,
                                  "speed": math.sqrt(sum(float(x) ** 2 for x in v0)) if v0 else None},
                     "units": {"system": sp.get("units") or "", **{k: labels.get(k, "덱 단위") for k in ("stress", "acc", "disp", "time", "mass")}}},
        "key": key, "distribution": dist,
        "distribution_impact_visible": dist_vis if seen and some_hidden else None, "exceed": exceed, "worst_cases": worst, "quality": quality,
        "findings": [{"severity": f.get("severity"), "title": f.get("title"), "detail": (f.get("detail") or "")[:300],
                      "recommendation": f.get("recommendation")} for f in (report.get("findings") or [])[:TOP_N]],
        "n_findings": len(report.get("findings") or []),
        "n_findings_non_info": sum(1 for f in report.get("findings") or [] if f.get("severity") != "INFO"),
        "definitions": DEFINITIONS_IMPACT,
    }


def _sphere(report: dict) -> dict:
    us = report.get("unit_system") if isinstance(report.get("unit_system"), dict) else None
    detected = bool(us and us.get("detected"))
    labels = dict(report.get("unit_labels") or {}) if detected else {}
    if "strain" in labels and not labels["strain"]:
        labels["strain"] = "-"
    note = (us or {}).get("note") or ("" if us else "이 report.json 에는 단위계 기록이 없다(그 기능보다 먼저 만든 산출물) — 단위 미상, "
                                                   "가속도(G)는 기본 환산으로 계산한 값일 수 있다")
    names = {int(k): (v or {}).get("part_name", "") for k, v in (report.get("parts") or {}).items()}
    limits = {}
    if report.get("part_yield_limits"):
        # 안전율은 sphere 의 판정 함수로 — 공식을 복제하지 않는다(a9). complete=False 를 잃지 않는다
        from koo_sphere_report.yield_map import YieldLimit, evaluate
        for pid_s, ls in report["part_yield_limits"].items():
            lim = [YieldLimit(float(x["value"]), str(x.get("criterion") or "von_mises"), str(x.get("source") or ""))
                   for x in ls or [] if isinstance(x, dict) and "value" in x]
            if lim:
                limits[int(pid_s)] = lim
    runs = report.get("results_summary") or report.get("results") or []
    # ε_p 를 믿을 출처 — peak_plastic_strain 별칭(2026-09-04)이 없으면 2026-09 무결성 수선 전 빌드(그 빌드의 ε_p 는 잘못 읽은 값 —
    # a9 확인 12-03: Test_006 옛 CSV [-133.6, 50.9] vs 독립 해석 [-0.0047, 0.0045]). 별칭은 sphere --from-json 이 옛 자료에도 달아 주니
    # 분석기 빌드 기록(tool_builds — 2026-10-31 부터, --from-json 은 입력에 있던 것만 옮긴다)도 있어야 출처를 확인한 것으로 본다
    pds = [pd for r in runs for pd in (r.get("parts") or {}).values() if isinstance(pd, dict)]
    has_strain = any("peak_strain" in pd for pd in pds)
    no_alias = has_strain and not any("peak_plastic_strain" in pd for pd in pds)
    no_builds = has_strain and not report.get("tool_builds")
    legacy = no_alias or no_builds
    metrics = tuple(m for m in SPHERE_METRICS if not (legacy and m[0] == "peak_strain"))
    # ε_p 가 뜻이 있나 — 최상위 parts[pid] 의 plastic(아는 것만 — 키가 없으면 모른다) · strain_min(전 런 최소, 음수면 ε_p 아님). a9 와 맞춘 꼴
    no_plastic: dict[int, str] = {}
    for k, v in (report.get("parts") or {}).items():
        v = v if isinstance(v, dict) else {}
        if v.get("plastic") is False:
            no_plastic[int(k)] = "elastic"
        elif _num(v.get("strain_min")) and v["strain_min"] < 0:
            no_plastic[int(k)] = "negative"
    cases: dict[str, dict] = {}
    for r in runs:
        ang = r.get("angle") or {}
        k = r.get("run_folder") or ang.get("name")
        if not k:
            continue
        c = {"label": ang.get("name") or "", "roll": ang.get("roll"), "pitch": ang.get("pitch"), "yaw": ang.get("yaw"),
             "category": ang.get("category")}
        for pid_s, pd in (r.get("parts") or {}).items():
            pid, pd = int(pid_s), pd or {}
            for field, name, _ in metrics:
                v = pd.get(field)
                if field == "peak_strain" and pid in no_plastic:
                    continue
                if _num(v) and (name not in c or v > c[name][0]):
                    c[name] = (float(v), pid)
            if pid in limits:
                v = evaluate(limits[pid], {crit: pd.get(fk) for crit, fk in SPHERE_CRITERIA.items()})
                if not v.complete:
                    c["incomplete"] = True
                if v.sf is not None and ("sf" not in c or v.sf < c["sf"][0]):
                    c["sf"] = (v.sf, pid)
        cases[k] = c
    order = sorted(cases)
    n_all = int(report.get("total_runs") or len(runs))
    where = lambda k: {"case_key": k, "label": cases[k]["label"], "roll": cases[k]["roll"],  # noqa: E731
                       "pitch": cases[k]["pitch"], "yaw": cases[k]["yaw"]}

    key, dist = {}, {}
    for _, name, ukey in metrics:
        have = [k for k in order if name in cases[k]]
        dist[name] = _quartiles([cases[k][name][0] for k in have])
        if have:
            k = max(have, key=lambda x: cases[x][name][0])
            v, pid = cases[k][name]
            key[name] = {"value": v, "unit": labels.get(ukey, "덱 단위") if ukey != "acc" else labels.get("acc", "G(환산 미상)"),
                         **where(k), "part_id": pid, "part_name": names.get(pid, "")}
        else:
            key[name] = None
    with_sf = [k for k in order if "sf" in cases[k]]
    dist["safety_factor"] = _quartiles([cases[k]["sf"][0] for k in with_sf])
    if with_sf:
        k = min(with_sf, key=lambda x: cases[x]["sf"][0])
        key["safety_factor"] = {"value": cases[k]["sf"][0], **where(k), "part_id": cases[k]["sf"][1],
                                "part_name": names.get(cases[k]["sf"][1], ""), "complete": not cases[k].get("incomplete")}
    else:
        key["safety_factor"] = None

    rule = "min_safety_factor" if with_sf else "max_von_mises"
    rest = sorted((k for k in order if k not in with_sf and "von_mises" in cases[k]), key=lambda k: -cases[k]["von_mises"][0])
    ranked = sorted(with_sf, key=lambda k: cases[k]["sf"][0]) + rest if with_sf else rest
    test_dir = Path(str(report.get("test_dir") or ""))
    worst = []
    for k in ranked[:TOP_N]:
        c = cases[k]
        run_dir = next((str(d) for d in (test_dir / "output" / k, test_dir / k) if str(test_dir) and d.is_dir()), None)
        worst.append({**where(k), "category": c["category"],
                      "von_mises": {"value": c["von_mises"][0], "part_id": c["von_mises"][1]} if "von_mises" in c else None,
                      "acceleration": c["acceleration"][0] if "acceleration" in c else None,
                      "safety_factor": {"value": c["sf"][0], "part_id": c["sf"][1], "complete": not c.get("incomplete")}
                      if "sf" in c else None,
                      "run_dir": run_dir, "run_brief": _run_brief(run_dir)})

    quality: list[dict] = []

    def flag(code, keys, message, **extra):
        quality.append({"code": code, "n_cases": len(keys), "case_keys": keys[:TOP_N], "message": message, **extra})

    if not detected:
        flag("Q-UNIT", [], f"단위계를 판정하지 못했다 — 값은 덱 단위 그대로다(MPa · mm 로 단정하지 말 것). {note}".strip())
    if not limits:
        flag("Q-NO-LIMIT", [], "파트 한계(part_yield_limits)가 없어 안전율을 내지 않았다 — 위험 런 순위는 런의 최대 σ_vm")
    part = [k for k in order if cases[k].get("incomplete")]
    if part:
        flag("Q-PARTIAL-LIMIT", part, f"한계 일부를 못 잰 런 {len(part)}/{n_all} — 그 런의 안전율은 실제보다 클 수 있다(구속하는 한계가 빠졌을 수 있다)")
    failed = report.get("failed_runs")
    n_failed = len(failed) if isinstance(failed, list) else int(failed or 0)
    drops = report.get("drop_reasons") or {}
    if n_failed or drops:
        flag("Q-LOAD", [], f"적재에서 빠진 런 {n_failed}" + (" — " + " · ".join(f"{k} {v}" for k, v in sorted(drops.items())) if drops else "")
             + " — 그 런은 통계에 없다", n_failed=n_failed, kinds=dict(drops))
    no_vm = [k for k in order if "von_mises" not in cases[k]]
    if no_vm:
        flag("Q-UNMEASURED", no_vm, f"응력 값이 없는 런 {len(no_vm)}/{n_all} — 분포 · 순위에서 빠졌다")
    el = sorted(p for p, w in no_plastic.items() if w == "elastic")
    ng = sorted(p for p, w in no_plastic.items() if w == "negative")
    if el or ng:
        flag("Q-NO-PLASTIC", [], "; ".join(
            ([f"탄성 · 강체 재료 파트 {len(el)}개(파트 {', '.join(map(str, el[:10]))}) — 유효 소성 변형률이 정의되지 않아 ε_p 를 싣지 않았다"] if el else [])
            + ([f"관측 ε_p 최소가 음수인 파트 {len(ng)}개(파트 {', '.join(map(str, ng[:10]))}) — 그 칸은 ε_p 가 아니라 싣지 않았다"] if ng else [])),
            part_ids=sorted(no_plastic))
    if no_alias:
        flag("Q-LEGACY", [], "옛 report.json(peak_plastic_strain 별칭 없음 — 2026-09 분석기 무결성 수선 전 빌드) — 그 빌드의 ε_p 는 잘못 읽은 값이라 "
             "측정으로 읽지 말 것(Test_006 에서 독립 해석과 여섯 자릿수 어긋남). 핵심 · 분포에서 뺐다. 다른 수치도 다시 후처리해 확인할 것")
    elif no_builds:
        flag("Q-LEGACY", [], "분석기 빌드 기록(tool_builds)이 없다 — 2026-10-31 전 산출이거나 그 재생성본(--from-json 은 옛 자료에도 별칭을 단다)이라 "
             "ε_p 의 출처(무결성 수선 뒤 빌드인지)를 확인할 수 없다. 핵심 · 분포에서 뺐다")

    sp = report.get("simulation_params") or {}
    return {
        "campaign": {"kind": "sphere", "project": report.get("project_name", ""), "doe": report.get("doe_strategy") or "",
                     "n_cases": n_all, "n_cases_with_results": len(cases), "n_failed": n_failed,
                     "angular_spacing_deg": report.get("angular_spacing_deg"),
                     "sphere_coverage": report["sphere_coverage"] * 100 if _num(report.get("sphere_coverage")) else None,
                     "drop_height": sp.get("drop_height"), "t_final": sp.get("t_final"), "ranking_rule": rule,
                     "tool_builds": dict(list((report.get("tool_builds") or {}).items())[:5]) or None,
                     "units": {"system": (us or {}).get("id") or "", "detected": detected, "note": note,
                               "g_factor": (us or {}).get("g_factor"),
                               **{x: labels.get(x, "덱 단위") for x in ("stress", "disp")},
                               "acc": labels.get("acc", "G(환산 미상)")}},
        "key": key, "distribution": dist, "distribution_impact_visible": None, "exceed": None,
        "worst_cases": worst, "quality": quality,
        "findings": [{"severity": f.get("severity"), "title": f.get("title"), "detail": (f.get("detail") or "")[:300],
                      "recommendation": f.get("recommendation")} for f in (report.get("findings") or [])[:TOP_N]],
        "n_findings": len(report.get("findings") or []),
        "n_findings_non_info": sum(1 for f in report.get("findings") or [] if f.get("severity") != "INFO"),
        "definitions": DEFINITIONS_SPHERE,
    }


def _at(xs, i):
    return xs[i] if isinstance(xs, list) and 0 <= i < len(xs) else None


def _campaign_brief_near(path, kind) -> str | None:
    """리비전 입력 곁의 그 종류(impact · sphere) 캠페인 브리프 — 없으면 None.
    producer.kind 로 거른다 — federate 출력 폴더가 입력 폴더와 같으면 federate 브리프 자신이 곁에 있다."""
    if not path:
        return None
    for hit in sorted(Path(str(path)).parent.glob("*.campaign_brief.json")):
        try:
            if (json.loads(hit.read_text(encoding="utf-8")).get("producer") or {}).get("kind") == kind:
                return str(hit)
        except (OSError, ValueError):
            continue
    return None


def _federate(report: dict) -> dict:
    """federate 비교 dict — 리비전별 최악(참피크) · 셀 Δ · 악화한 셀 · 파트 · 거동 전이 · 소견 변화 · 품질(미판정 셀 + 엔진 경고)"""
    from koo_federate_report.models import METRIC_COMPRESSIVE, METRIC_UNIT_AXIS
    kpi = report.get("kpi") or {}
    revs = report.get("revisions") or []
    n = len(revs)
    base = int(report.get("baseline_idx") or 0)
    others = [i for i in range(n) if i != base]
    metric = report.get("metric") or kpi.get("metric") or "g"
    labels = [str(r.get("label") or f"리비전 {i + 1}") for i, r in enumerate(revs)]
    # 가속도 비교는 리포트 HTML 처럼 G 로(값 ÷ g_divisor) — 사람이 보는 숫자와 같게. 다른 지표는 엔진 값 그대로
    gdiv = report.get("g_divisor") if metric == "g" and _num(report.get("g_divisor")) else None
    axis = METRIC_UNIT_AXIS.get(metric, "")
    unit = "G" if gdiv else ((report.get("unit_labels") or {}).get(axis) or ("-" if axis == "strain" else "단위 미상"))

    def show(v):
        return (v / gdiv if gdiv else float(v)) if _num(v) else None

    def worst_delta(ds):
        vals = [d for d in (_at(ds, i) for i in others) if _num(d)]
        return max(vals) if vals else None

    cov = (report.get("coverage") or {}).get("per_rev") or []
    prov = report.get("provenance") or []
    rev_rows = []
    for i, r in enumerate(revs):
        pv, cv = _at(prov, i) or {}, _at(cov, i) or {}
        path = r.get("path") or pv.get("path")
        rev_rows.append({"label": labels[i], "is_baseline": i == base, "project": r.get("project"), "path": path,
                         "n_cells": r.get("n_cells"), "n_parts": r.get("n_parts"), "n_unmatched_parts": len(r.get("unmatched_parts") or []),
                         "measured_pct": cv.get("measured_pct"), "coverage_pct": cv.get("coverage_pct"),
                         "tool": pv.get("tool"), "tool_version": pv.get("tool_version"),
                         "campaign_brief": _campaign_brief_near(path, report.get("kind"))})
    grid = report.get("coverage") or {}
    cells = report.get("cells") or []
    campaign = {"kind": "federate", "data_kind": report.get("kind"),
                "project": (revs[base].get("project") or labels[base]) if revs else "",
                "metric": metric, "metric_label": kpi.get("metric_label") or metric, "unit": unit, "g_divisor": gdiv,
                "compressive": metric in METRIC_COMPRESSIVE, "n_revisions": n, "baseline": labels[base] if revs else None,
                "revisions": rev_rows,
                "grid": {"n_cells": kpi.get("n_cells", len(cells)), "n_comparable": kpi.get("n_comparable"), "n_gated": kpi.get("n_gated"),
                         "comparable_pct": kpi.get("comparable_pct"), "trust_gate": kpi.get("trust_gate"),
                         "mode": grid.get("mode"), "mode_effective": grid.get("mode_effective"), "grid_source": grid.get("grid_source")}}

    tp, tpc, tpd, gw = (kpi.get(k) or [] for k in ("true_peak_per_rev", "true_peak_cell", "true_peak_delta_pct", "worst_per_rev"))
    # 참피크는 원본 셀 전부에서 고른다(미판정 셀 포함) — 그 셀이 미판정이면 표시한다. 공통 격자에 없는 셀이면 None(모른다)
    on_grid = {str(x): bool(c.get("gated")) for c in cells for x in (c.get("key"), c.get("label")) if x}
    per = [{"label": labels[i], "is_baseline": i == base,
            "true_peak": {"value": show(_at(tp, i)), "cell": _at(tpc, i), "delta_pct": _at(tpd, i),
                          "cell_gated": on_grid.get(str(_at(tpc, i)))} if _num(_at(tp, i)) else None,
            "grid_worst": show(_at(gw, i))} for i in range(n)]

    # 셀 Δ — 리포트 HTML 요약 문장과 같은 규칙(개선 < 0 · 악화 > 0, 중앙 = 정렬한 값의 n//2 번째)
    cells_delta = []
    for i in others:
        sv = sorted(d for d in (_at(c.get("delta_pct"), i) for c in cells) if _num(d))
        cells_delta.append({"label": labels[i], "n_judged": len(sv), "n_improved": sum(1 for v in sv if v < 0),
                            "n_worsened": sum(1 for v in sv if v > 0), "n_same": sum(1 for v in sv if v == 0),
                            "median_pct": sv[len(sv) // 2] if sv else None, "min_pct": sv[0] if sv else None, "max_pct": sv[-1] if sv else None})

    def cell_row(c):
        pr = c.get("per_rev") or []
        row = {"key": c.get("key"), "label": c.get("label"), "category": c.get("category"),
               **({"roll": c.get("roll"), "pitch": c.get("pitch"), "yaw": c.get("yaw")} if report.get("kind") == "sphere"
                  else {"x": c.get("x"), "y": c.get("y")}),
               "values": [show((_at(pr, i) or {}).get("value")) for i in range(n)],
               "delta_pct": [_at(c.get("delta_pct"), i) for i in range(n)]}
        beh = [(_at(pr, i) or {}).get("behavior") for i in range(n)]
        if any(beh):
            row["behavior"] = beh
        return row

    worse = sorted((c for c in cells if (worst_delta(c.get("delta_pct")) or 0) > 0),
                   key=lambda c: (-worst_delta(c.get("delta_pct")), str(c.get("key"))))
    parts = report.get("parts") or []

    def part_row(p):
        return {"canonical": p.get("canonical"), "names": p.get("names") or [], "worst": [show(v) for v in p.get("worst") or []],
                "delta_pct": p.get("delta_pct") or [], "rank": p.get("rank") or [], "worst_cell": p.get("worst_cell") or [],
                "status": p.get("data_status") or []}

    ranked = sorted(parts, key=lambda p: (_at(p.get("rank"), base) is None, _at(p.get("rank"), base) or 0, str(p.get("canonical"))))
    parts_worse = sorted((p for p in parts if (worst_delta(p.get("delta_pct")) or 0) > 0),
                         key=lambda p: (-worst_delta(p.get("delta_pct")), str(p.get("canonical"))))
    part_counts = []
    for i in others:
        ds = [_at(p.get("delta_pct"), i) for p in parts]
        part_counts.append({"label": labels[i], "n_worsened": sum(1 for d in ds if _num(d) and d > 0),
                            "n_improved": sum(1 for d in ds if _num(d) and d < 0), "n_same": sum(1 for d in ds if _num(d) and d == 0),
                            "n_unjudged": sum(1 for d in ds if not _num(d))})

    bt = report.get("behavior_transitions") or {}
    behavior = None
    if bt.get("per_rev"):
        behavior = {"n_changed_cells": bt.get("n_changed_cells", 0),
                    "per_rev": [{"label": r.get("label"), "n_changed": r.get("n_changed", 0),
                                 "transitions": [{"from": e.get("from"), "to": e.get("to"), "count": e.get("count"),
                                                  "cells": (e.get("cells") or [])[:TOP_N]}
                                                 for e in r.get("entries") or [] if e.get("changed")]}
                                for j, r in enumerate(bt["per_rev"]) if j != base]}

    def real(fs):
        return [{"severity": f.get("severity"), "title": f.get("title")} for f in fs or [] if f.get("severity") != "INFO"][:TOP_N]

    findings_diff = [{"label": x.get("label"), "n_new": len(x.get("new") or []), "n_resolved": len(x.get("resolved") or []),
                      "n_kept": len(x.get("kept") or []), "n_changed": len(x.get("changed") or []),
                      "new": real(x.get("new")), "resolved": real(x.get("resolved"))}
                     for x in report.get("findings_diff") or [] if not x.get("is_baseline")]

    quality: list[dict] = []
    gated = [c for c in cells if c.get("gated")]
    if gated:
        counts: dict[str, int] = {}
        for c in gated:
            r = str(c.get("gate_reason") or "사유 기록 없음")
            counts[r] = counts.get(r, 0) + 1
        top = sorted(counts.items(), key=lambda t: (-t[1], t[0]))[:5]
        quality.append({"code": "Q-GATED", "n_cases": len(gated), "case_keys": [str(c.get("key")) for c in gated][:TOP_N],
                        "reasons": [{"reason": r, "n_cases": k} for r, k in top],
                        "message": f"미판정 셀 {len(gated)}/{len(cells)} — 한 리비전이라도 값이 없거나 신뢰 게이트를 못 넘어 Δ 를 내지 않았다. "
                                   f"리비전 우열 · 파트 최악은 나머지 {len(cells) - len(gated)}셀로만 — 사유 "
                                   + "; ".join(f"{r} ×{k}" for r, k in top[:3])})
    for w in report.get("warnings") or []:
        cause = str(w.get("code") or "")
        quality.append({"code": FEDERATE_CODES.get(cause, "Q-COMPARE"), "cause": cause, "severity": w.get("severity"),
                        "n_cases": 0, "case_keys": [], "message": str(w.get("message") or "")})

    defs = dict(DEFINITIONS_FEDERATE)
    if gdiv:
        defs["G"] = f"가속도 비교의 값은 덱 가속도 ÷ g_divisor({_fmt(gdiv)}) — 리포트 HTML 과 같은 환산"
    return {"campaign": campaign, "key": {"metric": metric, "unit": unit, "per_revision": per},
            "cells_delta": cells_delta, "worsened_cells": [cell_row(c) for c in worse[:TOP_N]], "n_worsened_cells": len(worse),
            "parts": [part_row(p) for p in ranked[:TOP_N]], "n_parts": len(parts),
            "parts_worsened": [part_row(p) for p in parts_worse[:TOP_N]], "n_parts_worsened": len(parts_worse),
            "part_counts": part_counts, "behavior": behavior, "findings_diff": findings_diff,
            "quality": quality, "definitions": defs}


def build(kind: str, report: dict, report_path=None, html_path=None) -> dict:
    """리포트 JSON dict 로 캠페인 브리프를 짓는다. 경로를 주면 그 파일들의 sha256 을 출처로 싣는다."""
    adapters = {"impact": _impact, "sphere": _sphere, "federate": _federate}
    if kind not in adapters:
        raise ValueError(f"캠페인 브리프 어댑터가 없는 종류 {kind!r}")
    body = adapters[kind](report)
    source = {}
    for k, p in (("report", report_path), ("html", html_path)):
        if p is not None and Path(p).is_file():
            source[k] = {"file": Path(p).name, "sha256": _sha256(Path(p))}
    return _finite({"format": FORMAT, "format_version": FORMAT_VERSION,
                    "producer": {"tool": "koo_deep_report.brief_campaign", "kind": kind}, "source": source, **body})


def render_md(b: dict, rows: int = TOP_N) -> str:
    """결정적 틀의 마크다운 — MD_LIMIT 를 넘으면 위험 런 행을 줄인다"""
    while True:
        md = _render(b, rows)
        if len(md.encode("utf-8")) <= MD_LIMIT or rows <= 3:
            return md
        rows -= 2


def _where(x: dict, kind: str) -> str:
    """런 위치 표기 — impact 는 (x, y), sphere 는 방향 이름 · roll · pitch · yaw"""
    if kind == "sphere":
        return f"방향 {x.get('label') or '—'} roll {_fmt(x.get('roll'))} pitch {_fmt(x.get('pitch'))} yaw {_fmt(x.get('yaw'))}"
    return f"x {_fmt(x.get('x'))}, y {_fmt(x.get('y'))}"


def _render(b: dict, rows: int) -> str:
    if b["campaign"]["kind"] == "federate":
        return _render_federate(b, rows)
    c, u = b["campaign"], b["campaign"]["units"]
    kind = c["kind"]
    L = [f"# 캠페인 브리프 — {kind} {c['project']}", ""]
    if kind == "sphere":
        L += [f"- DOE {c['doe'] or '—'} · 런 {c['n_cases']}(결과 있는 런 {c['n_cases_with_results']}) · 각도 간격 {_fmt(c['angular_spacing_deg'])}° · "
              f"구면 덮음 {_fmt(c['sphere_coverage'])}% · 낙하 높이 {_fmt(c['drop_height'])}",
              f"- 단위계 {u['system'] or '미상'}({'판정됨' if u['detected'] else '판정 못 함'}) — 응력 {u['stress']} · 가속도 {u['acc']} · 변위 {u['disp']} · 끝 시각 {_fmt(c['t_final'])}"]
        if u["note"]:
            L.append(f"- 단위 메모 — {u['note']}")
        L.append("- 분석기 빌드 " + (" · ".join(f"{k} {v}런" for k, v in c["tool_builds"].items()) if c.get("tool_builds") else "기록 없음(2026-10-31 전 산출이거나 그 재생성본)"))
        L.append(f"- 위험 런 순위 규칙 {c['ranking_rule']} — "
                 + ("런의 최소 안전율(작은 순)" if c["ranking_rule"] == "min_safety_factor" else "한계가 없어 런의 최대 σ_vm(큰 순)"))
    else:
        imp = c["impactor"]
        L += [f"- DOE {c['doe'] or '—'} · 런 {c['n_cases']}(결과 있는 런 {c['n_cases_with_results']}) · 면 {', '.join(c['faces']) or '—'}",
              f"- 임팩터 {imp['type'] or '—'} 반지름 {_fmt(imp['radius'])} {u['disp']} · 질량 {_fmt(imp['mass'])} {u['mass']} · 속력 {_fmt(imp['speed'])} {u['disp']}/{u['time']}",
              f"- 단위계 {u['system'] or '미검출'} — 응력 {u.get('stress') or '—'} · 가속도 {u.get('acc') or '—'} · 변위 {u.get('disp') or '—'} · 끝 시각 {_fmt(c['t_final'])}"]
    L += ["", "## 핵심 — 런 전체의 최대"]
    # 런 품질 꼬리표 — 핵심 줄이 모두 같은 꼬리표면 절 머리에 한 번만 굵게(줄마다 붙이면 눈에 안 들어온다 — a9 검토)
    marks = {name: ((k.get("solver") if k.get("solver") in ("FAIL", "WARN") else None), k.get("impact_visible") is False)
             for name, k in b["key"].items() if k and name != "safety_factor"}
    shared = (len(set(marks.values())) == 1 and any(next(iter(marks.values())))
              and len(marks) == len([n for n in b["key"] if n != "safety_factor"]))
    if shared:
        solver, hidden = next(iter(marks.values()))
        parts = ([f"해석 품질 {solver} 런의 값 — 잠정치"] if solver else []) + (["충격이 안 보인 런의 값 — 노이즈일 수 있다"] if hidden else [])
        L.append(f"**핵심 {({1: '하나', 2: '둘', 3: '셋', 4: '넷'}).get(len(marks), len(marks))} 모두 {'; '.join(parts)}**")
    for name, k in b["key"].items():
        if name == "safety_factor":
            if k:
                L.append(f"- 최소 안전율 {_fmt(k['value'])} — 런 {k['case_key']} ({_where(k, kind)}) 파트 {k['part_id']}"
                         + (f" {k['part_name']}" if k["part_name"] else "")
                         + ("" if k["complete"] else " (한계 일부 미계측 — 실제보다 클 수 있다)"))
            continue
        if k:
            solver, hidden = marks[name]
            warn = "" if shared else "; ".join(([f"해석 품질 {solver} — 잠정치"] if solver else [])
                                               + (["충격이 안 보인 런 — 노이즈일 수 있다"] if hidden else []))
            unit = "" if k["unit"] == "-" else f" {k['unit']}"
            L.append(f"- 최대 {NAMES[name]} {_fmt(k['value'])}{unit} — 런 {k['case_key']} ({_where(k, kind)}) "
                     f"파트 {k['part_id']}" + (f" {k['part_name']}" if k["part_name"] else "") + (f" ({warn})" if warn else ""))
        else:
            L.append(f"- 최대 {NAMES[name]} — 값이 있는 런이 없다")
    ex = b["exceed"]
    if ex:
        low = ex["min_safety_factor"]
        L.append(f"- 항복 응력을 넘은 런 {ex['n_cases']}/{c['n_cases']}" + (f" — {', '.join(ex['case_keys'])}" if ex["case_keys"] else "")
                 + (f" · 최소 안전율 {_fmt(low['value'])}(런 {low['case_key']} 파트 {low['part_id']})" if low else ""))
    L += ["", "## 분포 — 런 값(파트 최대)의 최소 · 사분위 · 최대",
          "| 지표 | n | 최소 | Q1 | 중앙 | Q3 | 최대 |", "|---|---|---|---|---|---|---|"]
    # 충격 안 보인 런이 절반을 넘으면 거르지 않은 줄의 최소 · 사분위가 노이즈다 — 줄 안에 적는다(a9 검토)
    hidden = next((q["n_cases"] for q in b["quality"] if q["code"] == "Q-NO-IMPACT"), 0)
    whole = f" · 전체(충격 안 보인 {hidden}런 포함)" if hidden * 2 > c["n_cases"] else ""
    for tag, dd in ((whole, b["distribution"]), (" · 충격 보인 런", b["distribution_impact_visible"] or {})):
        for name, d in dd.items():
            if d:
                L.append(f"| {NAMES[name]}{tag} | {d['n']} | {_fmt(d['min'])} | {_fmt(d['q1'])} | {_fmt(d['median'])} | {_fmt(d['q3'])} | {_fmt(d['max'])} |")
    shown = b["worst_cases"][:rows]
    if kind == "sphere":
        by = "최소 안전율" if c["ranking_rule"] == "min_safety_factor" else "σ_vm"
        L += ["", f"## 위험 런 — {by} 순 상위 {len(shown)}",
              "| 런 | 방향 | roll | pitch | yaw | σ_vm | 파트 | 가속도 | 안전율 |", "|---|---|---|---|---|---|---|---|---|"]
        for w in shown:
            vm, sf = w["von_mises"] or {}, w["safety_factor"]
            sft = "—" if sf is None else _fmt(sf["value"]) + ("" if sf["complete"] else "*")
            L.append(f"| {w['case_key']} | {w['label'] or '—'} | {_fmt(w['roll'])} | {_fmt(w['pitch'])} | {_fmt(w['yaw'])} | "
                     f"{_fmt(vm.get('value'))} | {vm.get('part_id', '—')} | {_fmt(w['acceleration'])} | {sft} |")
        if any(w["safety_factor"] and not w["safety_factor"]["complete"] for w in shown):
            L.append("- \\* 한계 일부 미계측 — 실제보다 클 수 있다")
    else:
        L += ["", f"## 위험 런 — σ_vm 순 상위 {len(shown)}",
              "| 런 | 면 | x | y | σ_vm | 파트 | 가속도 | 해석 품질 | 충격 보임 |", "|---|---|---|---|---|---|---|---|---|"]
        for w in shown:
            vis = {True: "예", False: "아니오"}.get(w["impact_visible"], "—")
            L.append(f"| {w['case_key']} | {w['face']} | {_fmt(w['x'])} | {_fmt(w['y'])} | {_fmt(w['von_mises']['value'])} | "
                     f"{w['von_mises']['part_id']} | {_fmt(w['acceleration'])} | {w['solver'] or '—'} | {vis} |")
    L += ["", "## 품질 표지"]
    for q in b["quality"]:
        keys = f" (예: {', '.join(q['case_keys'])})" if q["case_keys"] else ""
        L.append(f"- `{q['code']}` — {q['message']}{keys}")
    if not b["quality"]:
        L.append("- 표지 없음")
    real = [f for f in b["findings"] if f["severity"] != "INFO"]
    if real:
        L += ["", "## 소견(리포트)"]
        for f in real[:FINDINGS_MD]:
            L.append(f"- [{f['severity']}] {f['title']}" + (f" — {f['recommendation']}" if f["recommendation"] else ""))
        more = b["n_findings_non_info"] - min(len(real), FINDINGS_MD)
        if more > 0:
            L.append(f"- 외 {more}건 — report.json findings(브리프 JSON 에는 앞 {TOP_N}건)")
    L += ["", "## 런으로 내려가기",
          ("- 런 키(case_key)는 report.json 의 run_folder(이름표 angle.name), 런 폴더는 test_dir/output/<run_folder>. "
           if kind == "sphere" else "- 런 키(case_key)는 report.json 의 pos_id, 런 폴더는 positions_by_face 의 run_dir. ")
          + "위험 런의 deep 브리프가 있으면 worst_cases[].run_brief — `koo_brief show <그 폴더>`"]
    L += ["", "## 정의"]
    for k, t in b["definitions"].items():
        L.append(f"- {NAMES.get(k, k)} — {t}")
    if b["source"]:
        L += ["", "## 출처"]
        for s in b["source"].values():
            L.append(f"- {s['file']} sha256 {s['sha256'][:16]}")
    return "\n".join(L) + "\n"


def _pct(v) -> str:
    return "—" if not _num(v) else f"{v:+.1f}%"


def _render_federate(b: dict, rows: int) -> str:
    c, k = b["campaign"], b["key"]
    labels = [r["label"] for r in c["revisions"]]
    base = next((i for i, r in enumerate(c["revisions"]) if r["is_baseline"]), 0)
    others = [i for i in range(len(labels)) if i != base]
    unit = "" if c["unit"] in ("-", "단위 미상") else f" {c['unit']}"
    g = c["grid"]
    L = [f"# 캠페인 브리프 — federate {c['data_kind'] or '—'} · 리비전 {c['n_revisions']}(기준 {c['baseline']})", ""]
    # 엔진 ERROR(중복 입력 · 판정 가능 셀 0 · 단위 환산 불가 …)는 핵심 표보다 먼저 — Δ 0 · 빈 표를 결과로 읽지 않게
    errs = [q for q in b["quality"] if q.get("severity") == "ERROR"]
    if errs:
        L += [f"**엔진 오류 경고 {len(errs)}건({', '.join(q['cause'] for q in errs)}) — 이 비교의 Δ 를 결과로 읽지 말 것. 품질 표지 참고**", ""]
    L += [f"- 비교 지표 {c['metric_label']}({c['metric']}) · "
          + ("단위 미상(라벨 없음 — 리포트 값 그대로)" if c["unit"] == "단위 미상" else f"단위 {c['unit']}")
          + (f" · G = 덱 가속도 ÷ {_fmt(c['g_divisor'])}" if c["g_divisor"] else "")
          + (" · 압축측 — 값은 음수 그대로, Δ% 는 악화량 기준(더 음수 = +)" if c["compressive"] else ""),
          f"- 공통 격자 {_fmt(g['n_cells'])}셀(모드 {g['mode'] or '—'} → {g['mode_effective'] or '—'}, 출처 {g['grid_source'] or '—'}) · "
          f"Δ 판정 가능 {_fmt(g['n_comparable'])}/{_fmt(g['n_cells'])}({_fmt(g['comparable_pct'])}%) · 미판정 {_fmt(g['n_gated'])}",
          "", "| # | 리비전 | 프로젝트 | 셀 | 파트 | 미매칭 파트 | 실측률 | 입력 |", "|---|---|---|---|---|---|---|---|"]
    for i, r in enumerate(c["revisions"]):
        L.append(f"| {i + 1}{' 기준' if r['is_baseline'] else ''} | {r['label']} | {r['project'] or '—'} | {_fmt(r['n_cells'])} | "
                 f"{_fmt(r['n_parts'])} | {r['n_unmatched_parts']} | {_fmt(r['measured_pct'])}% | {r['path'] or '—'} |")
    L += ["", "## 핵심 — 리비전별 최악(참피크)", "| 리비전 | 참피크 | 셀 | Δ% vs 기준 | 격자 최악 |", "|---|---|---|---|---|"]
    for p in k["per_revision"]:
        tp = p["true_peak"] or {}
        L.append(f"| {p['label']} | {_fmt(tp.get('value'))}{unit if tp else ''} | {tp.get('cell') or '—'}"
                 f"{' (미판정 셀)' if tp.get('cell_gated') else ''} | "
                 f"{'기준' if p['is_baseline'] else _pct(tp.get('delta_pct'))} | {_fmt(p['grid_worst'])} |")
    L += ["", "## 셀 Δ — 기준 대비(미판정 셀은 세지 않는다)"]
    for d in b["cells_delta"]:
        L.append(f"- {d['label']} — 개선 {d['n_improved']} · 악화 {d['n_worsened']} · 같음 {d['n_same']}(판정 {d['n_judged']}셀) · "
                 f"중앙 {_pct(d['median_pct'])} · 최대 개선 {_pct(d['min_pct'])} · 최대 악화 {_pct(d['max_pct'])}"
                 if d["n_judged"] else f"- {d['label']} — 판정한 셀이 없다")
    ws = b["worsened_cells"][:rows]
    if ws:
        L += ["", f"## 악화한 셀 — Δ% 큰 순 상위 {len(ws)}(전체 {b['n_worsened_cells']})",
              "| 셀 | 분류 | " + " | ".join(labels) + " | " + " | ".join(f"Δ% {labels[i]}" for i in others) + " |",
              "|" + "---|" * (2 + len(labels) + len(others))]
        for w in ws:
            L.append(f"| {w['label'] or w['key']} | {w['category'] or '—'} | " + " | ".join(_fmt(v) for v in w["values"]) + " | "
                     + " | ".join(_pct(_at(w["delta_pct"], i)) for i in others) + " |")
    else:
        L += ["", "## 악화한 셀", "- 없다 — 판정한 셀 중 기준보다 나빠진 셀이 없다"]
    ps = b["parts"][:rows]
    if ps:
        L += ["", f"## 파트 — 기준 순위(1 = 가장 나쁨) 상위 {len(ps)}(전체 {b['n_parts']}) · 값(Δ%)",
              "| 파트 | " + " | ".join(labels) + " | 순위 | 최악 셀(기준) |", "|" + "---|" * (3 + len(labels))]
        for p in ps:
            vals = []
            for i in range(len(labels)):
                v, st = _at(p["worst"], i), _at(p["status"], i)
                vals.append(f"— ({st})" if v is None and st and st != "ok" else _fmt(v) + ("" if i == base or v is None else f" ({_pct(_at(p['delta_pct'], i))})"))
            L.append(f"| {p['canonical']} | " + " | ".join(vals) + " | " + "→".join(_fmt(r) for r in p["rank"]) + f" | {_at(p['worst_cell'], base) or '—'} |")
    for x in b["part_counts"]:
        L.append(f"- {x['label']} 파트 — 악화 {x['n_worsened']} · 개선 {x['n_improved']} · 같음 {x['n_same']} · 판정 못 함 {x['n_unjudged']}")
    if b["parts_worsened"]:
        L.append(f"- 악화한 파트(Δ% 큰 순, 전체 {b['n_parts_worsened']}) — " + "; ".join(
            f"{p['canonical']} " + " · ".join(f"{labels[i]} {_pct(_at(p['delta_pct'], i))}" for i in others
                                              if _num(_at(p["delta_pct"], i)) and _at(p["delta_pct"], i) > 0)
            for p in b["parts_worsened"][:rows]))
    beh = b["behavior"]
    if beh:
        L += ["", f"## 거동 전이 — 기준과 분류가 달라진 셀 {beh['n_changed_cells']}"]
        for r in beh["per_rev"]:
            L.append(f"- {r['label']} — " + (", ".join(f"{t['from']}→{t['to']} ×{t['count']} ({', '.join(t['cells'])})" for t in r["transitions"])
                                             if r["transitions"] else "바뀐 셀 없음"))
    if b["findings_diff"]:
        L += ["", "## 소견 변화 — 기준 대비"]
        for x in b["findings_diff"]:
            L.append(f"- {x['label']} — 신규 {x['n_new']} · 해소 {x['n_resolved']} · 유지 {x['n_kept']} · 수치 변동 {x['n_changed']}")
            for tag, fs in (("신규", x["new"]), ("해소", x["resolved"])):
                for f in fs[:3]:
                    L.append(f"  - {tag} [{f['severity']}] {f['title']}")
    L += ["", "## 품질 표지"]
    for q in b["quality"]:
        cause = f" [{q['severity']} {q['cause']}]" if q.get("cause") else ""
        keys = f" (예: {', '.join(q['case_keys'])})" if q["case_keys"] else ""
        L.append(f"- `{q['code']}`{cause} — {q['message']}{keys}")
    if not b["quality"]:
        L.append("- 표지 없음")
    L += ["", "## 리비전으로 내려가기",
          "- 리비전 입력은 revisions[].path(impact_payload.json · sphere report.json). 그 곁에 캠페인 브리프가 있으면 revisions[].campaign_brief — "
          "거기서 런 키(case_key)로 런 브리프까지. 셀 · 파트의 리비전별 값은 리포트 HTML(PROBE · PARTS)과 비교 JSON 에 다 있다"]
    L += ["", "## 정의"]
    for key, t in b["definitions"].items():
        L.append(f"- {key} — {t}")
    if b["source"]:
        L += ["", "## 출처"]
        for s in b["source"].values():
            L.append(f"- {s['file']} sha256 {s['sha256'][:16]}")
    return "\n".join(L) + "\n"


def beside(kind: str, json_path, html_path=None, report: dict | None = None) -> Path | None:
    """이미 쓴 리포트 JSON 으로 캠페인 브리프를 지어 HTML 곁(없으면 JSON 곁)에 <줄기>.campaign_brief.json · .md 로 쓴다.
    report 를 주면 그 dict 로 짓는다 — JSON 없이 HTML 만 쓰는 도구용(federate — HTML 이 비교 dict 를 통째로 품는다).
    JSON 으로 한 번 오가게 해 HTML 이 품은 것과 같은 꼴(튜플 → 목록 등)로 짓는다."""
    try:
        jp = Path(json_path) if json_path else None
        hp = Path(html_path) if html_path else None
        if hp is not None and not hp.is_file():
            hp = None
        base = hp if hp is not None else jp
        if base is None:
            raise ValueError("리포트 JSON · HTML 경로가 없다")
        data = json.loads(json.dumps(report, ensure_ascii=False)) if report is not None else json.loads(jp.read_text(encoding="utf-8"))
        b = build(kind, data, report_path=jp, html_path=hp)
        out = base.with_name(base.stem + ".campaign_brief.json")
        out.write_text(json.dumps(b, ensure_ascii=False, indent=1, allow_nan=False), encoding="utf-8")
        base.with_name(base.stem + ".campaign_brief.md").write_text(render_md(b), encoding="utf-8")
        print(f"[brief] 캠페인 브리프 저장: {out}")
        return out
    except Exception as e:  # noqa: BLE001 — 리포트가 정본, 브리프 실패로 도구를 죽이지 않는다
        print(f"[brief] 캠페인 브리프를 만들지 못했다 — 리포트는 그대로 ({type(e).__name__}: {e})", file=sys.stderr)
        return None
