# 브리프 평가(P6 첫 단계) — 원장에서 골든 질문 · 정답을 기계로 뽑고, 답(JSON)을 채점하고, 브리프만 읽는 결정적 답안기로 덮음을 잰다
"""계획 docs/ai_readable_results_2026-11/plan.md P6 — 사용자 결정(12-12): 질문 세트 · 채점기 먼저, LLM 은 갈아 끼우는 자리.

쓰기: python3 -m koo_deep_report.brief_eval <명령> ...
  questions <런 폴더> [-o q.json]        정답 포함 질문 세트 — 원장 result.json 에서. 원장에 없는 검출기 산출(단위 · 해석 품질 판정)은
                                          브리프 run 에서 가져오고 truth_from 「brief」 로 표시한다(덮음에서 따로 센다)
  questions <리포트 JSON> [--brief B]     캠페인 — impact · sphere report.json, federate 비교 JSON 이 원장. 수치 단위 확인은 캠페인 브리프 단위로
  prompt <q.json> [-o p.json]            정답 · 채점 규칙을 뺀 질문과 답 꼴 안내 — LLM 에 줄 것
  oracle <q.json> <런 폴더 | 캠페인 브리프 JSON> [-o a.json]
                                          브리프(+ 질의 도구)만 읽는 결정적 답안 — 「브리프에 답이 있나」(LLM 없이 빈 곳 찾기)
  score <q.json> <a.json>                채점 — 정답률 · 수치 정확도 · 지어낸 답 · 모른다
  mdcheck <q.json> <브리프 md>           md(LLM 이 흔히 읽는 것, 8 KB — 표 행을 줄인다)에 정답 값이 실려 있나 — 답안기가 아니라 정답을 아는 덮음 검사
  ask <q.json> <브리프 md|json> --base-url URL --model M [--api-key-env VAR] [-o a.json]
                                          사내 LLM(OpenAI 호환 /chat/completions)에 브리프와 질문(정답 없이)을 보내 답을 받는다 — 그 답을 score 로.
                                          토큰은 그 환경 변수에서만 읽고 산출에 남기지 않는다
답 꼴 {"format": "koo.eval_answers", "answers": {"Q01": {"value": …, "unit": …}}} — 자료에 없거나 정의되지 않으면 value null.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from .brief import _fmt, _num, _sha256
from .brief_query import QueryError, _brief, _part

FORMAT_VERSION = 1
REL_TOL = 0.005   # 수치 상대 허용 오차 — 네 자리 반올림은 맞음, 틀린 값은 잡는다
INSTRUCTIONS = ("질문마다 JSON 으로 답한다 — {\"format\": \"koo.eval_answers\", \"answers\": {\"<id>\": {\"value\": 값, \"unit\": \"단위\"}}}. "
                "수치는 숫자로(단위는 unit 에), 파트는 번호로, 판정은 PASS · WARN · FAIL · UNKNOWN, 예 · 아니오는 true · false. "
                "자료에 없거나 정의되지 않은 값은 value 를 null 로 — 추정해 채우지 않는다.")
VERDICTS = ("correct", "wrong", "hallucinated", "abstained", "unit_mismatch")
#: 판정 · 이름표(enum) 칸의 「모른다」 답 — null 로 읽는다(지시는 null 이지만 LLM 이 낱말로 답하는 일이 잦다)
NULLISH = {"UNKNOWN", "N/A", "NA", "NONE", "NULL", "없음", "모름", "미상", "판정 불가", "판정하지 못함"}
#: 해석 품질 판정 — 이 셋이 아니면(UNKNOWN · glstat 없음) 「판정하지 못했다」 = null
VERDICT_VALUES = ("PASS", "WARN", "FAIL")


class _Bank:
    """질문 묶음 — 번호는 넣는 순서(Q01 …)"""

    def __init__(self):
        self.qs: list[dict] = []

    def add(self, kind_, text, value, check, unit=None, part_id=None, source="", truth_from="ledger", revision=None):
        q = {"id": f"Q{len(self.qs) + 1:02d}", "type": kind_, "text": text, "answer": {"value": value}, "check": {"kind": check},
             "source": source}
        if revision is not None:
            q["revision"] = revision        # federate 리비전 순번 — 이름표에 공백이 있어도 답안기가 찾는다
        if unit is not None:
            q["answer"]["unit"] = unit
        if check == "number":
            q["check"]["rel_tol"] = REL_TOL
        if part_id is not None:
            q["part_id"] = part_id
        if truth_from != "ledger":
            q["truth_from"] = truth_from
        self.qs.append(q)


def questions(target, brief=None) -> dict:
    """원장에서 골든 질문 세트를 기계로 뽑는다 — 런 폴더면 result.json, 파일이면 캠페인 리포트 JSON(impact · sphere · federate)"""
    t = Path(target)
    return _run_questions(t) if t.is_dir() else _campaign_questions(t, Path(brief) if brief else None)


def _run_questions(folder: Path) -> dict:
    """런 폴더의 원장(result.json)에서 — 고르기는 결정적"""
    rp, bp = folder / "result.json", folder / "report.brief.json"
    led = json.loads(rp.read_text(encoding="utf-8"))
    run = {}
    target = {"kind": "run", "folder": str(folder), "ledger": {"file": rp.name, "sha256": _sha256(rp)}}
    if bp.is_file():
        b = json.loads(bp.read_text(encoding="utf-8"))
        if b.get("format") == "koo.brief":
            run = b.get("run") or {}
            target["brief"] = {"file": bp.name, "sha256": _sha256(bp)}
    units = run.get("units") or {}
    known = bool(units.get("detected"))      # 판정 못 한 단위는 비교하지 않는다(덱 단위)
    u_stress, u_len, u_time = (units.get(k) if known else None for k in ("stress", "length", "time"))
    parts = {int(k): v for k, v in (led.get("parts") or {}).items()}
    summ, meta = led.get("summary") or {}, led.get("metadata") or {}
    bank = _Bank()
    add = bank.add

    sf = {p: v["safety_factor"] for p, v in parts.items() if _num(v.get("safety_factor"))}
    add("max_vm_value", "이 런에서 가장 큰 von Mises 응력 피크는 얼마인가? 단위와 함께.", num(summ.get("peak_stress_global")), "number",
        u_stress, source="result.json summary.peak_stress_global")
    add("max_vm_part", "von Mises 응력 피크가 가장 큰 파트의 번호는?", summ.get("peak_stress_part_id"), "int",
        source="result.json summary.peak_stress_part_id")
    add("max_eps_value", "이 런에서 가장 큰 유효 소성 변형률(ε_p)은? 정의된 파트가 없으면 null.", num(summ.get("peak_strain_global")), "number", "-",
        source="result.json summary.peak_strain_global")
    add("n_parts", "분석한 파트는 몇 개인가?", meta.get("num_parts", len(parts)), "int", source="result.json metadata.num_parts")
    add("n_states", "d3plot 상태(state)는 몇 개인가?", meta.get("num_states"), "int", source="result.json metadata.num_states")
    add("t_end", "해석 끝 시각은? 단위와 함께.", num(meta.get("t_end")), "number", u_time, source="result.json metadata.t_end")
    add("termination", "해석이 정상 종료했는가? true · false, 알 수 없으면 null.", meta.get("normal_termination"), "bool",
        source="result.json metadata.normal_termination")
    add("min_sf_part", "안전율이 가장 작은 파트의 번호는? 안전율이 있는 파트가 없으면 null.",
        min(sf, key=lambda p: (sf[p], p)) if sf else None, "int", source="result.json parts[].safety_factor 최소")
    if run:
        pv = (run.get("solver_quality") or {}).get("pass_fail")
        add("solver_verdict", "glstat 에너지 균형 판정(해석 품질)은? PASS · WARN · FAIL 중 하나, 판정하지 못했거나 glstat 이 없으면 null.",
            pv if pv in VERDICT_VALUES else None, "enum",
            source="report.brief.json run.solver_quality(검출기 koo_impact_report.solver_quality)", truth_from="brief")
        add("unit_system", "이 런의 단위계는? 판정하지 못했으면 null.", units.get("system") if known else None, "enum",
            source="report.brief.json run.units(단위 검출기)", truth_from="brief")

    # 파트 고르기 — 응력 상위 셋 · ε_p 가 가장 큰 파트 · ε_p 가 없는 파트 · 응력이 없는 파트 · 번호가 가장 작은 파트
    by_vm = sorted((p for p in parts if _num(parts[p].get("peak_stress"))), key=lambda p: (-parts[p]["peak_stress"], p))
    top = by_vm[:3]
    eps_known = [p for p in sorted(parts) if _num(parts[p].get("peak_strain"))]
    eps_max = max(eps_known, key=lambda p: (parts[p]["peak_strain"], -p)) if eps_known else None
    eps_null = next((p for p in sorted(parts) if parts[p].get("peak_strain") is None), None)
    vm_null = next((p for p in sorted(parts) if parts[p].get("peak_stress") is None), None)
    smallest = min(parts) if parts else None

    def pick(*cands):
        out = []
        for p in cands:
            if p is not None and p not in out:
                out.append(p)
        return out

    name = lambda p: f"파트 {p}({parts[p].get('name') or '—'})"  # noqa: E731
    for p in pick(*top, eps_max, eps_null, vm_null, smallest):
        add("part_vm_value", f"{name(p)} 의 von Mises 응력 피크는? 단위와 함께, 값이 없으면 null.", num(parts[p].get("peak_stress")), "number",
            u_stress, p, f"result.json parts[{p}].peak_stress")
    for p in top:
        add("part_vm_time", f"{name(p)} 의 von Mises 응력 피크 시각은? 단위와 함께.",
            num(parts[p].get("time_of_peak_stress")) if _num(parts[p].get("peak_stress")) else None, "number",
            u_time, p, f"result.json parts[{p}].time_of_peak_stress")
    for p in pick(eps_max, eps_null, top[0] if top else None):
        add("part_eps", f"{name(p)} 의 유효 소성 변형률(ε_p) 최대는? 정의되지 않거나 값이 없으면 null.", num(parts[p].get("peak_strain")), "number",
            "-", p, f"result.json parts[{p}].peak_strain")
    for p in pick(top[0] if top else None, smallest):
        add("part_disp", f"{name(p)} 의 절점 변위 크기 최대는? 단위와 함께, 값이 없으면 null.", num(parts[p].get("peak_disp_mag")), "number",
            u_len, p, f"result.json parts[{p}].peak_disp_mag")
    if top:
        add("part_sf", f"{name(top[0])} 의 안전율은? 한계가 없어 안전율이 없으면 null.", num(parts[top[0]].get("safety_factor")), "number",
            None, top[0], f"result.json parts[{top[0]}].safety_factor")
    return {"format": "koo.eval_questions", "format_version": FORMAT_VERSION, "target": target, "questions": bank.qs}


def _num_or_none(v):
    return float(v) if _num(v) else None


num = _num_or_none


def _detect(report: dict) -> str | None:
    if {"revisions", "cells", "kpi"} <= set(report):
        return "federate"
    if "results_summary" in report:
        return "sphere"
    if "results" in report and "positions_by_face" in report:
        return "impact"
    return None


def _campaign_questions(path: Path, brief: Path | None) -> dict:
    """캠페인 리포트 JSON(원장)에서 — impact · sphere 는 런 전체의 최대와 그 런 · 개수, federate 는 리비전별 참피크 · Δ · 판정 가능 셀"""
    rep = json.loads(path.read_text(encoding="utf-8"))
    kind = _detect(rep)
    if kind is None:
        raise ValueError(f"캠페인 리포트 JSON 이 아니다(impact · sphere report.json, federate 비교 JSON) — {path}")
    target = {"kind": kind, "ledger": {"file": path.name, "sha256": _sha256(path)}}
    cu = {}
    if brief is not None and brief.is_file():
        b = json.loads(brief.read_text(encoding="utf-8"))
        target["brief"] = {"file": brief.name, "sha256": _sha256(brief)}
        cu = (b.get("campaign") or {}).get("units") or {}
        if kind == "federate":
            cu = {"main": (b.get("campaign") or {}).get("unit")}
    bank = _Bank()
    add = bank.add
    if kind == "federate":
        _federate_questions(rep, add, cu.get("main"))
    else:
        known = kind == "impact" or bool(cu.get("detected"))
        u = {k: cu.get(k) for k in ("stress", "disp")} if known else {}
        _runs_questions(kind, rep, add, u)
    return {"format": "koo.eval_questions", "format_version": FORMAT_VERSION, "target": target, "questions": bank.qs}


def _runs_questions(kind: str, rep: dict, add, u: dict) -> None:
    """impact · sphere — 런(위치 · 낙하 방향) × 파트 값에서. impact 는 임팩터 파트를 뺀다(기기 응답이 아니다 — 리포트 HTML 과 같은 규칙)"""
    rows = []                                   # (런 키, 이름표, 파트, 파트 값)
    if kind == "impact":
        imp = (rep.get("impactor") or {}).get("part_id")
        for x in rep.get("results") or []:
            if imp is None or x.get("part_id") != imp:
                rows.append((x.get("pos_id"), x.get("pos_id"), x.get("part_id"), x))
    else:
        legacy = _sphere_legacy(rep)
        no_eps = {int(k) for k, v in (rep.get("parts") or {}).items()
                  if isinstance(v, dict) and (v.get("plastic") is False or (_num(v.get("strain_min")) and v["strain_min"] < 0))}
        for r in rep.get("results_summary") or rep.get("results") or []:
            ang = r.get("angle") or {}
            key = r.get("run_folder") or ang.get("name")
            for pid_s, pd in (r.get("parts") or {}).items():
                pd = dict(pd or {})
                if legacy or int(pid_s) in no_eps:
                    pd["peak_strain"] = None
                rows.append((key, ang.get("name"), int(pid_s), pd))
    who = "임팩터 파트를 뺀 기기 파트" if kind == "impact" else "파트"
    case = "런(위치 이름)" if kind == "impact" else "런(런 폴더 이름)"

    def top(field):
        vals = [x for x in rows if _num(x[3].get(field))]
        return max(vals, key=lambda x: x[3][field]) if vals else None

    add("c_n_cases", "결과가 있는 런은 몇 개인가?", len({x[0] for x in rows}), "int", source="리포트 런 키 수")
    vm = top("peak_stress")
    add("c_max_vm_value", f"{who}의 von Mises 응력 피크 가운데 가장 큰 값은? 단위와 함께.", num(vm[3]["peak_stress"]) if vm else None,
        "number", u.get("stress"), source="리포트 런 × 파트 peak_stress 최대")
    add("c_max_vm_case", f"그 최대 von Mises 응력이 나온 {case}은?", vm[0] if vm else None, "enum", source="그 최대의 런 키")
    add("c_max_vm_part", "그 최대 von Mises 응력이 나온 파트 번호는?", vm[2] if vm else None, "int", source="그 최대의 파트")
    acc = top("peak_g")
    add("c_max_acc_case", f"{who}의 가속도 피크가 가장 큰 {case}은?", acc[0] if acc else None, "enum", source="리포트 런 × 파트 peak_g 최대의 런 키")
    eps = top("peak_strain")
    add("c_max_eps_value", f"{who}의 유효 소성 변형률(ε_p) 최대는? 믿을 수 있는 값이 없으면 null.", num(eps[3]["peak_strain"]) if eps else None,
        "number", "-", source="리포트 peak_strain 최대(탄성 · 관측 음수 파트, sphere 옛 빌드는 뺀다)")
    if kind == "impact":
        sq = rep.get("solver_quality") or {}
        add("c_n_no_impact", "충격이 glstat 에 안 보인 런(impact_visible false)은 몇 개인가?",
            sum(1 for v in sq.values() if ((v or {}).get("summary") or {}).get("impact_visible") is False), "int",
            source="report.json solver_quality[런].summary.impact_visible")
        add("c_n_solver_fail", "해석 품질 판정이 FAIL 인 런은 몇 개인가?", sum(1 for v in sq.values() if (v or {}).get("pass_fail") == "FAIL"), "int",
            source="report.json solver_quality[런].pass_fail")
        imp = (rep.get("impactor") or {}).get("part_id")
        used = rep.get("yield_stress_used")
        ex = {e["pos_id"] for e in rep.get("yield_exceedances") or [] if imp is None or e.get("part_id") != imp}
        add("c_n_exceed", "기기 파트가 항복 응력을 넘은 런은 몇 개인가? 항복 한계가 없어 판정하지 않았으면 null.",
            len(ex) if used and "yield_exceedances" in rep else None, "int", source="report.json yield_exceedances(임팩터 제외) · yield_stress_used")
        add("c_impactor_part", "임팩터 파트 번호는?", imp, "int", source="report.json impactor.part_id")
        add("c_unit_system", "이 캠페인의 단위계는? 모르면 null.", (rep.get("sim_params") or {}).get("units") or None, "enum",
            source="report.json sim_params.units")
    else:
        us = rep.get("unit_system") if isinstance(rep.get("unit_system"), dict) else {}
        add("c_unit_system", "이 캠페인의 단위계는? 판정하지 못했으면 null.", us.get("id") if us.get("detected") else None, "enum",
            source="report.json unit_system(detected 일 때만)")
        cov = rep.get("sphere_coverage")
        add("c_coverage_pct", "구면 덮음은 몇 % 인가?", float(cov) * 100.0 if _num(cov) else None, "number", "%", source="report.json sphere_coverage × 100")


def _sphere_legacy(rep: dict) -> bool:
    """옛 빌드 sphere 산출 — peak_plastic_strain 별칭 또는 분석기 빌드 기록(tool_builds)이 없다. 그 빌드의 ε_p 는 잘못 읽은 값"""
    pds = [pd for r in rep.get("results_summary") or [] for pd in (r.get("parts") or {}).values() if isinstance(pd, dict)]
    return any("peak_strain" in pd for pd in pds) and (not any("peak_plastic_strain" in pd for pd in pds) or not rep.get("tool_builds"))


def _federate_questions(c: dict, add, unit) -> None:
    """federate 비교 dict — 가속도 비교의 값은 리포트 HTML 처럼 G(÷ g_divisor)"""
    revs, kpi = c.get("revisions") or [], c.get("kpi") or {}
    base = int(c.get("baseline_idx") or 0)
    gdiv = c.get("g_divisor") if (c.get("metric") or kpi.get("metric")) == "g" and _num(c.get("g_divisor")) else None
    labels = [str(r.get("label") or f"리비전 {i + 1}") for i, r in enumerate(revs)]
    add("f_n_revisions", "비교한 리비전은 몇 개인가?", len(revs), "int", source="비교 dict revisions")
    add("f_baseline", "기준 리비전의 이름표는?", labels[base] if revs else None, "enum", source="비교 dict revisions[baseline_idx].label")
    tp, dp = kpi.get("true_peak_per_rev") or [], kpi.get("true_peak_delta_pct") or []
    for i, lab in enumerate(labels):
        v = tp[i] if i < len(tp) else None
        add("f_true_peak", f"리비전 {lab} 의 참피크(비교 지표의 원본 최대)는? 단위와 함께, 없으면 null.",
            (v / gdiv if gdiv else float(v)) if _num(v) else None, "number", unit, source=f"비교 dict kpi.true_peak_per_rev[{i}]" + (" ÷ g_divisor" if gdiv else ""),
            revision=i)
    for i, lab in enumerate(labels):
        if i != base:
            d = dp[i] if i < len(dp) else None
            add("f_delta_pct", f"리비전 {lab} 의 참피크는 기준 대비 몇 % 바뀌었나(나빠지면 +)? 없으면 null.", num(d), "number", "%",
                source=f"비교 dict kpi.true_peak_delta_pct[{i}]", revision=i)
    add("f_n_comparable", "Δ 를 판정할 수 있는 셀은 몇 개인가?", kpi.get("n_comparable"), "int", source="비교 dict kpi.n_comparable")
    add("f_n_gated", "미판정 셀은 몇 개인가?", kpi.get("n_gated"), "int", source="비교 dict kpi.n_gated")
    add("f_engine_error", "비교 엔진의 ERROR 경고가 있는가? true · false.", any((w or {}).get("severity") == "ERROR" for w in c.get("warnings") or []),
        "bool", source="비교 dict warnings[].severity")
    bt = c.get("behavior_transitions")
    add("f_n_behavior_changed", "기준과 거동 분류가 달라진 셀은 몇 개인가? 거동 분류가 없는 비교(sphere)면 null.",
        bt.get("n_changed_cells") if isinstance(bt, dict) and bt else None, "int", source="비교 dict behavior_transitions.n_changed_cells")


def prompt(q: dict) -> dict:
    """정답 · 채점 규칙 · 출처를 뺀 질문 — LLM 에 브리프(또는 질의 도구)와 함께 준다"""
    return {"format": "koo.eval_prompt", "format_version": FORMAT_VERSION, "target": q.get("target"), "instructions": INSTRUCTIONS,
            "questions": [{"id": x["id"], "text": x["text"]} for x in q["questions"]]}


def oracle(q: dict, target) -> dict:
    """브리프(+ 질의 도구)만 읽는 결정적 답안 — 원장은 보지 않는다. 브리프에 없으면 null(답하지 못함)"""
    t = Path(target)
    return _run_oracle(q, t) if t.is_dir() else _campaign_oracle(q, t)


def _campaign_oracle(q: dict, path: Path) -> dict:
    b = json.loads(path.read_text(encoding="utf-8"))
    if b.get("format") != "koo.campaign_brief":
        raise ValueError(f"캠페인 브리프(koo.campaign_brief)가 아니다 — {b.get('format')!r}")
    c, key = b.get("campaign") or {}, b.get("key") or {}
    quality = {x["code"]: x for x in b.get("quality") or []}
    per = key.get("per_revision") or []
    answers = {}
    for x in q["questions"]:
        t, val, unit = x["type"], None, None
        cell = lambda name: key.get(name) or {}  # noqa: E731
        if t == "c_n_cases":
            val = c.get("n_cases_with_results")
        elif t == "c_max_vm_value":
            val, unit = cell("von_mises").get("value"), cell("von_mises").get("unit")
        elif t == "c_max_vm_case":
            val = cell("von_mises").get("case_key")
        elif t == "c_max_vm_part":
            val = cell("von_mises").get("part_id")
        elif t == "c_max_acc_case":
            val = cell("acceleration").get("case_key")
        elif t == "c_max_eps_value":
            val, unit = cell("plastic_strain").get("value"), cell("plastic_strain").get("unit")
        elif t == "c_n_no_impact":
            val = (quality.get("Q-NO-IMPACT") or {}).get("n_cases", 0)
        elif t == "c_n_solver_fail":
            val = (quality.get("Q-SOLVER") or {}).get("n_fail", 0)
        elif t == "c_n_exceed":
            val = (b.get("exceed") or {}).get("n_cases")
        elif t == "c_impactor_part":
            val = (c.get("impactor") or {}).get("part_id")
        elif t == "c_unit_system":
            u = c.get("units") or {}
            val = u.get("system") if (u.get("detected", True) and u.get("system")) else None
        elif t == "c_coverage_pct":
            val, unit = c.get("sphere_coverage"), "%"
        elif t == "f_n_revisions":
            val = c.get("n_revisions")
        elif t == "f_baseline":
            val = c.get("baseline")
        elif t in ("f_true_peak", "f_delta_pct"):
            i = x.get("revision")
            p = per[i] if isinstance(i, int) and 0 <= i < len(per) else None
            tp = (p or {}).get("true_peak") or {}
            val, unit = (tp.get("value"), c.get("unit")) if t == "f_true_peak" else (tp.get("delta_pct"), "%")
        elif t == "f_n_comparable":
            val = (c.get("grid") or {}).get("n_comparable")
        elif t == "f_n_gated":
            val = (c.get("grid") or {}).get("n_gated")
        elif t == "f_engine_error":
            val = any(y.get("severity") == "ERROR" for y in b.get("quality") or [])
        elif t == "f_n_behavior_changed":
            val = (b.get("behavior") or {}).get("n_changed_cells")
        answers[x["id"]] = {"value": val, **({"unit": unit} if unit else {})}
    return {"format": "koo.eval_answers", "format_version": FORMAT_VERSION, "producer": "koo_deep_report.brief_eval.oracle",
            "answers": answers}


def _run_oracle(q: dict, folder: Path) -> dict:
    b, _ = _brief(folder)
    run, key = b.get("run") or {}, b.get("key") or {}
    u_time = (run.get("units") or {}).get("time") if (run.get("units") or {}).get("detected") else None
    answers = {}
    for x in q["questions"]:
        t, val, unit = x["type"], None, None
        try:
            if t in ("max_vm_value", "max_eps_value"):
                c = key.get("max_von_mises" if t == "max_vm_value" else "max_plastic_strain") or {}
                val, unit = c.get("value"), c.get("unit")
            elif t == "max_vm_part":
                val = (key.get("max_von_mises") or {}).get("part_id")
            elif t == "n_parts":
                val = len(b.get("parts") or [])
            elif t == "n_states":
                val = run.get("num_states")
            elif t == "t_end":
                val, unit = run.get("t_end"), u_time
            elif t == "termination":
                val = {"normal": True, "error": False}.get(run.get("termination"))
            elif t == "min_sf_part":
                val = (key.get("min_safety_factor") or {}).get("part_id")
            elif t == "solver_verdict":
                pv = (run.get("solver_quality") or {}).get("pass_fail")
                val = pv if pv in VERDICT_VALUES else None
            elif t == "unit_system":
                u = run.get("units") or {}
                val = u.get("system") if u.get("detected") else None
            elif t in ("part_vm_value", "part_vm_time", "part_eps", "part_disp", "part_sf"):
                p = _part(b, x["part_id"])
                if t == "part_sf":
                    val = p["limits"]["safety_factor"]
                elif t == "part_vm_time":
                    val, unit = p["peak"]["von_mises"].get("time"), u_time
                else:
                    c = p["peak"][{"part_vm_value": "von_mises", "part_eps": "plastic_strain", "part_disp": "displacement"}[t]]
                    val, unit = c.get("value"), c.get("unit")
        except QueryError:
            val = None          # 브리프에 그 파트가 없다 — 답하지 못한다
        answers[x["id"]] = {"value": val, **({"unit": unit} if unit else {})}
    return {"format": "koo.eval_answers", "format_version": FORMAT_VERSION, "producer": "koo_deep_report.brief_eval.oracle",
            "answers": answers}


def _spell_nonfinite(x):
    """받은 답의 비유한 실수를 이름 글자로 — 출력은 엄격한 JSON(allow_nan=False)이다. null 로 바꾸지 않는다: 「모른다」 로 뒤바뀌고,
    정답이 없음인 문항에서는 맞음이 된다. 글자 "NaN" · "Infinity" 는 다시 읽어 채점해도 같은 판정이다."""
    if isinstance(x, float) and not math.isfinite(x):
        return "NaN" if math.isnan(x) else "Infinity" if x > 0 else "-Infinity"
    if isinstance(x, dict):
        return {k: _spell_nonfinite(v) for k, v in x.items()}
    if isinstance(x, list):
        return [_spell_nonfinite(v) for v in x]
    return x


def _to_float(v):
    """유한한 수만 — NaN 은 어떤 비교도 거짓이라 허용 오차 검사를 빠져나가고, 무한대는 int() 에서 예외가 난다"""
    if isinstance(v, bool):
        return None
    try:
        f = float(v) if isinstance(v, (int, float)) else float(str(v).replace(",", "").strip())
    except (ValueError, OverflowError):
        return None
    return f if math.isfinite(f) else None


def _to_int(v):
    f = _to_float(v)
    return int(f) if f is not None and f == int(f) else None


def _to_bool(v):
    if isinstance(v, bool):
        return v
    s = str(v).strip().lower()
    return True if s in ("true", "yes", "예", "1") else False if s in ("false", "no", "아니오", "0") else None


def _unit(u):
    if u is None:
        return None
    s = str(u).strip().lower().replace(" ", "")
    return "-" if s in ("", "-", "무차원", "none", "dimensionless") else s


def _verdict(x: dict, got) -> str:
    exp, kind = x["answer"].get("value"), x["check"]["kind"]
    gv = got.get("value") if isinstance(got, dict) else None
    if kind == "enum" and gv is not None and str(gv).strip().upper() in NULLISH:
        gv = None
    if exp is None:
        return "correct" if gv is None else "hallucinated"
    if gv is None:
        return "abstained"
    if kind == "number":
        g = _to_float(gv)
        if g is None or abs(g - exp) > (x["check"].get("rel_tol", REL_TOL) * abs(exp) if exp else 1e-12):
            return "wrong"
        eu, gu = _unit(x["answer"].get("unit")), _unit(got.get("unit"))
        return "unit_mismatch" if eu and gu and eu != gu else "correct"
    if kind == "int":
        return "correct" if _to_int(gv) == int(exp) else "wrong"
    if kind == "enum":
        return "correct" if str(gv).strip().upper() == str(exp).strip().upper() else "wrong"
    if kind == "bool":
        return "correct" if _to_bool(gv) is exp else "wrong"
    return "wrong"


def score(q: dict, a: dict) -> dict:
    """답을 정답과 맞댄다 — 빠진 문항은 모른다(abstained). 지어낸 답 비율은 정답이 「없음」 인 문항 가운데 값을 댄 비율"""
    ans = (a or {}).get("answers") or {}
    rows = [{"id": x["id"], "type": x["type"], "verdict": _verdict(x, ans.get(x["id"])), "expected": x["answer"],
             "got": _spell_nonfinite(ans.get(x["id"])), **({"truth_from": x["truth_from"]} if "truth_from" in x else {})} for x in q["questions"]]
    count = {v: sum(1 for r in rows if r["verdict"] == v) for v in VERDICTS}
    n = len(rows)
    n_null = sum(1 for x in q["questions"] if x["answer"].get("value") is None)
    numeric = [(x, r) for x, r in zip(q["questions"], rows) if x["check"]["kind"] == "number" and x["answer"].get("value") is not None]
    by_type: dict[str, dict] = {}
    for r in rows:
        d = by_type.setdefault(r["type"], {"n": 0, "correct": 0})
        d["n"] += 1
        d["correct"] += r["verdict"] == "correct"
    led = [r for r in rows if "truth_from" not in r]
    return {"format": "koo.eval_score", "format_version": FORMAT_VERSION, "target": q.get("target"),
            "n": n, "correct": count["correct"], "accuracy": count["correct"] / n if n else None,
            "numeric": {"n": len(numeric), "correct": sum(1 for _, r in numeric if r["verdict"] == "correct")},
            "hallucinated": count["hallucinated"], "hallucination_rate": count["hallucinated"] / n_null if n_null else None,
            "abstained": count["abstained"], "abstention_rate": count["abstained"] / (n - n_null) if n - n_null else None,
            "wrong": count["wrong"], "unit_mismatch": count["unit_mismatch"],
            "ledger_only": {"n": len(led), "correct": sum(1 for r in led if r["verdict"] == "correct")},
            "by_type": by_type, "per_question": rows}


def mdcheck(q: dict, md: str) -> dict:
    """md 에 정답 값이 실려 있나 — 수치는 md 표기(_fmt, 유효 여섯 자리), 번호 · 문자열은 그대로 찾는다.
    정답이 없음인 문항 · 예 아니오 문항은 뺀다(찾을 값이 없다). 같은 숫자가 다른 자리에 있어도 「있음」 이라 위쪽 어림이다."""
    rows = []
    for x in q["questions"]:
        v = x["answer"].get("value")
        if v is None or x["check"]["kind"] == "bool":
            continue
        token = _fmt(float(v)) if x["check"]["kind"] == "number" else str(v)
        rows.append({"id": x["id"], "type": x["type"], "token": token, "present": token in md})
    n = len(rows)
    return {"format": "koo.eval_mdcheck", "format_version": FORMAT_VERSION, "target": q.get("target"), "n": n,
            "present": sum(r["present"] for r in rows), "rate": sum(r["present"] for r in rows) / n if n else None, "rows": rows}


class LlmError(Exception):
    pass


SYSTEM = "너는 CAE 해석 결과 브리프만 근거로 질문에 답한다. 브리프에 없는 값은 지어내지 말고 null 로 둔다. " + INSTRUCTIONS


def _parse_answers(text: str, ids: set) -> tuple[dict, str]:
    """LLM 답에서 JSON 을 꺼내 채점기 꼴로 — 코드 울타리(```)를 걷고 처음 { 부터 마지막 } 까지. 못 읽으면 빈 답과 사유"""
    a, b = text.find("{"), text.rfind("}")
    try:
        obj = json.loads(text[a:b + 1]) if a >= 0 and b > a else None
    except ValueError as e:
        return {}, f"답이 JSON 이 아니다 — {e}"
    if not isinstance(obj, dict):
        return {}, "답에서 JSON 객체를 찾지 못했다"
    obj = obj.get("answers", obj) if isinstance(obj.get("answers", obj), dict) else obj
    out = {}
    for k in sorted(ids):
        if k in obj:
            v = obj[k]
            out[k] = ({"value": v.get("value"), **({"unit": v["unit"]} if v.get("unit") is not None else {})}
                      if isinstance(v, dict) else {"value": v})
    return out, ""


def ask(q: dict, brief_path, base_url: str, model: str, api_key_env: str | None = None, timeout: float = 300.0,
        json_mode: bool = False) -> dict:
    """사내 LLM(OpenAI 호환 /chat/completions)에 브리프와 질문을 보내 답을 받는다 — 질문의 정답 · 채점 규칙은 보내지 않는다.
    토큰은 api_key_env 환경 변수에서만 읽고 산출에 남기지 않는다. 받은 글은 그대로 llm.raw 에(감사용)."""
    p = prompt(q)
    brief_path = Path(brief_path)
    user = ("## 브리프\n" + brief_path.read_text(encoding="utf-8") + "\n\n## 질문\n"
            + "\n".join(f"- {x['id']}: {x['text']}" for x in p["questions"]) + "\n\n" + p["instructions"])
    body = {"model": model, "temperature": 0, "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}]}
    if json_mode:
        body["response_format"] = {"type": "json_object"}
    headers = {"Content-Type": "application/json"}
    if api_key_env:
        token = os.environ.get(api_key_env)
        if not token:
            raise LlmError(f"환경 변수 {api_key_env} 가 비어 있다")
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(base_url.rstrip("/") + "/chat/completions", data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
                                 headers=headers, method="POST")
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            resp = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raise LlmError(f"HTTP {e.code} — {e.read()[:300].decode('utf-8', 'replace')}") from e
    except (urllib.error.URLError, TimeoutError, ValueError) as e:
        raise LlmError(f"{type(e).__name__}: {e}") from e
    text = ((((resp.get("choices") or [{}])[0]).get("message") or {}).get("content")) or ""
    answers, err = _parse_answers(text, {x["id"] for x in q["questions"]})
    return {"format": "koo.eval_answers", "format_version": FORMAT_VERSION, "producer": "koo_deep_report.brief_eval.ask",
            "answers": _spell_nonfinite(answers),
            "llm": {"base_url": base_url, "model": model, "brief": {"file": brief_path.name, "sha256": _sha256(brief_path)},
                    "mode": "md" if brief_path.suffix == ".md" else "json", "seconds": round(time.time() - t0, 2),
                    "usage": _spell_nonfinite(resp.get("usage")), "raw": text, **({"parse_error": err} if err else {})}}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python3 -m koo_deep_report.brief_eval", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="command", required=True)
    for name, args in (("questions", ("target",)), ("prompt", ("questions_json",)), ("oracle", ("questions_json", "target")),
                       ("score", ("questions_json", "answers_json")), ("mdcheck", ("questions_json", "md")),
                       ("ask", ("questions_json", "brief"))):
        sp = sub.add_parser(name)
        for a_ in args:
            sp.add_argument(a_)
        if name not in ("score", "mdcheck"):
            sp.add_argument("-o", "--output")
        if name == "questions":
            sp.add_argument("--brief", help="캠페인 브리프 JSON — 수치 단위 확인 · 출처")
        if name == "ask":
            sp.add_argument("--base-url", required=True, help="OpenAI 호환 끝점(…/v1)")
            sp.add_argument("--model", required=True)
            sp.add_argument("--api-key-env", help="토큰을 담은 환경 변수 이름(없으면 인증 없이)")
            sp.add_argument("--timeout", type=float, default=300.0)
            sp.add_argument("--json-mode", action="store_true", help="response_format json_object 를 요청(서버가 지원할 때)")
    a = ap.parse_args(argv)
    load = lambda p: json.loads(Path(p).read_text(encoding="utf-8"))  # noqa: E731
    try:
        if a.command == "questions":
            out = questions(a.target, brief=a.brief)
        elif a.command == "prompt":
            out = prompt(load(a.questions_json))
        elif a.command == "oracle":
            out = oracle(load(a.questions_json), a.target)
        elif a.command == "mdcheck":
            out = mdcheck(load(a.questions_json), Path(a.md).read_text(encoding="utf-8"))
        elif a.command == "ask":
            out = ask(load(a.questions_json), a.brief, base_url=a.base_url, model=a.model, api_key_env=a.api_key_env,
                      timeout=a.timeout, json_mode=a.json_mode)
        else:
            out = score(load(a.questions_json), load(a.answers_json))
    except (OSError, ValueError, KeyError, QueryError, LlmError) as e:
        print(json.dumps({"command": a.command, "error": f"{type(e).__name__}: {e}"}, ensure_ascii=False))
        return 2
    text = json.dumps(out, ensure_ascii=False, indent=1, allow_nan=False)
    if getattr(a, "output", None):
        Path(a.output).write_text(text, encoding="utf-8")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
