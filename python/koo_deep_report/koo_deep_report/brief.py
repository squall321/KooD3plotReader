# deep 런 하나의 AI 브리프(report.brief.json · report.brief.md) — 원장 값 · 단위 · 정의 · 품질 표지를 몇 KB 로
"""AI 가 결과 파일을 다 읽지 않고도 이해하게 하는 브리프 — 계획 docs/ai_readable_results_2026-11/plan.md 의 P1.

원칙
  - 원장이 정본이다. 값은 리포트(SingleResult · result.json)와 같고, 브리프만 고쳐 값을 바꾸지 않는다.
  - 결정적으로 만든다 — 규칙과 틀로. LLM 이 요약을 쓰지 않는다(브리프의 소비자다).
  - 없는 값은 None 과 품질 코드 · 사유로 비운다. 0 으로 채우지 않는다.
  - 키 · 코드는 영어, 서술은 한국어. 마크다운은 MD_LIMIT 바이트를 넘지 않는다(파트가 많으면 응력 순 상위만 표에).
품질 코드 — Q-UNMEASURED(값이 없다 · 사유), Q-UNIT(단위계 미검출), Q-TERM(종료가 정상이 아니거나 모른다),
Q-NO-LIMIT(한계 응력이 없어 안전율을 내지 않았다), Q-ERODED(침식 — 분석기 머리의 erosion),
Q-SOLVER(glstat 해석 품질 WARN · FAIL, 또는 판정하지 못했다 — glstat 이 없다 등),
Q-TRUNC(시계열이 잘려 피크 요소 번호가 없다 — 옛 analysis_result.json),
Q-NO-PLASTIC(ε_p 를 싣지 않은 파트 — 탄성 · 강체 재료라 정의가 없거나, 관측 음수라 그 칸이 ε_p 가 아니다).
표는 docs/ai_readable_results_2026-11/quality-codes.md.
"""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path

from .core.contact_metrics import _ENGAGE_REL

FORMAT = "koo.brief"
FORMAT_VERSION = 1
MD_LIMIT = 8192
TABLE_ROWS = 20
LIST_ROWS = 15
SERIES_PARTS = 3      # 솎은 σ_vm 시계열을 싣는 응력 상위 파트 수
SERIES_POINTS = 24    # 구간 수 = SERIES_POINTS // 2 — 구간마다 최대 · 최소 + 처음 · 끝

#: 단위계 id → 길이 · 시간 단위(단위 검출기 koo_impact_report 의 id)
_SYSTEM_UNITS = {"SI": ("m", "s"), "ton-mm-s": ("mm", "s"), "g-mm-ms": ("mm", "ms"), "kg-mm-ms": ("mm", "ms"),
                 "ton-mm-ms": ("mm", "ms")}

DEFINITIONS = {
    "von_mises": "요소 von Mises 응력 — 솔리드는 값이 실린 적분점의 최대, 셸 · 두꺼운 셸은 층의 최대(LS-PrePost 「max IP. value」 와 같다). "
                 "파트 피크 = 전 상태 · 파트 요소의 최대",
    "plastic_strain": "유효 소성 변형률(ε_p) — 같은 적분점 · 층 최대",
    "max_principal": "최대 주응력 σ1 의 파트 · 전 상태 최대",
    "min_principal": "최소 주응력 σ3 의 파트 · 전 상태 최소(압축 최대)",
    "displacement": "절점 변위 크기 |u| 의 최대 — 침식 덱에서는 지운 요소에만 속해 떨어져 나간 절점을 뺀다",
    "acceleration": "파트 평균 가속도 크기의 최대",
    "safety_factor": "한계 응력 / 피크 von Mises — 한계 출처는 재료 카드(mat_card) · 수동(manual) · 없음(none)",
}

#: 사건 정의 — 그 사건이 있을 때만 definitions 에 싣는다
EVENT_DEFINITIONS = {
    "first_engage": f"접촉 맞물림 시작 — rcforc 인터페이스 힘이 그 인터페이스 피크의 {_ENGAGE_REL:.0%} 를 처음 넘은 시각, "
                    "가장 이른 인터페이스(힘이 0 을 처음 넘은 시각이 아니다). 묶음 접촉(TIED · SPOTWELD)은 뺀다",
    "peak_contact_force": "접촉력 최대 — rcforc 인터페이스 힘 크기의 최대(덱 단위 그대로). 묶음 접촉은 뺀다",
    "erosion_start": "침식 시작 — 솔리드가 처음 지워진 상태의 시각(분석기 metadata.erosion)",
    "energy_drift_warn": "총에너지 표류가 해석 품질 WARN 문턱(2 %)을 처음 넘은 시각 — glstat(impact solver_quality 와 같은 문턱)",
    "energy_drift_fail": "총에너지 표류가 해석 품질 FAIL 문턱(5 %)을 처음 넘은 시각 — 그 뒤 수치는 잠정치",
    "ke_minimum": "운동 에너지가 가장 작아진 시각 — 낙하 · 충격의 최대 변형(반발이 시작되는 때). value 는 그때 남은 운동 에너지 비율(초기 대비). "
                  "움직이며 시작해 KE 가 줄어든 런에만 있다(정지에서 시작한 압입 · 성형이나 하중이 가속하는 런은 없다)",
}
SERIES_DEFINITION = (f"솎은 시계열 — 응력 상위 {SERIES_PARTS}개 파트의 σ_vm 최대(상태마다 파트 요소의 최대)를 "
                     f"{SERIES_POINTS // 2}구간마다 최대 · 최소를 남겨(처음 · 끝 포함) 줄였다. 피크는 남는다. 원 점 수는 n_source")


def _sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _units(result) -> dict:
    """단위 — 그림 꾸러미가 검출한 단위계를 먼저, 없으면 응력 시계열의 단위 라벨"""
    m = (getattr(result, "figures", None) or {}).get("units") or {}
    system = str(m.get("system") or "")
    stress = str(m.get("stress") or "")
    dr = result.d3plot_result
    if not stress:
        stress = next((s.unit for s in (dr.stress if dr else []) if getattr(s, "unit", "")), "")
    if not stress or stress == "deck_units":
        stress = "덱 단위"
    length, time = _SYSTEM_UNITS.get(system, ("덱 단위", "덱 단위"))
    if m.get("time") and m.get("time") != "덱 단위":
        time = str(m["time"])
    return {"system": system, "stress": stress, "time": time, "length": length,
            "detected": bool(system) or stress != "덱 단위"}


def _binout_cycles(g) -> list[dict]:
    """binout glstat → solver_quality 주기 목록(t · ke · ie · te · hg · sl — 없는 열은 뺀다)"""
    cols = {"t": g.t, "ke": g.kinetic_energy, "ie": g.internal_energy, "te": g.total_energy,
            "hg": g.hourglass_energy, "sl": g.sliding_interface_energy}
    return [{k: float(v[i]) for k, v in cols.items() if i < len(v)} for i in range(len(g.t))]


def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _series(result, parts: list, unit: str) -> list[dict]:
    """응력 상위 파트의 σ_vm 최대 시계열을 피크를 지켜 수십 점으로 — 값 없는 점은 건너뛴다"""
    import numpy as np
    from .figures.charts import _extreme_indices
    by_pid = {s.part_id: s for s in (result.d3plot_result.stress if result.d3plot_result else [])}
    out = []
    for q in parts:
        s = by_pid.get(q["part_id"])
        if len(out) >= SERIES_PARTS or q["peak"]["von_mises"]["value"] is None or s is None:
            continue
        pts = [(d["time"], d["max"]) for d in s.data if _num(d.get("time")) and _num(d.get("max"))]
        if not pts:
            continue
        t, v = (np.array(c, dtype=float) for c in zip(*pts))
        idx = _extreme_indices(len(v), v, SERIES_POINTS)
        out.append({"part_id": q["part_id"], "quantity": "von_mises", "stat": "max", "unit": unit,
                    "t": [float(t[i]) for i in idx], "v": [float(v[i]) for i in idx], "n_source": len(s.data)})
    return out


def _finite(x):
    """NaN · inf 를 None 으로 — 브리프 JSON 은 엄격한 JSON 이다(값 없음은 None)"""
    if isinstance(x, float) and not math.isfinite(x):
        return None
    if isinstance(x, dict):
        return {k: _finite(v) for k, v in x.items()}
    if isinstance(x, list):
        return [_finite(v) for v in x]
    return x


def _val(v, unit, **extra):
    d = {"value": v, "unit": unit}
    d.update({k: x for k, x in extra.items() if x is not None and x != ""})
    return d


def build(result, output_dir: Path | None = None) -> dict:
    """SingleResult 로 브리프 dict 를 짓는다. output_dir 를 주면 그 폴더의 원장 · 리포트 파일 sha256 을 싣는다."""
    sim, dr = result.sim_info, result.d3plot_result
    meta = (dr.metadata if dr else {}) or {}
    units = _units(result)
    acc_unit = f"{units['length']}/{units['time']}²" if units["length"] != "덱 단위" else "덱 단위"
    term = {True: "normal", False: "error"}.get(getattr(sim, "normal_termination", None), "unknown")

    quality: list[dict] = []
    if not units["detected"]:
        quality.append({"code": "Q-UNIT", "part_id": None,
                        "message": "단위계를 판정하지 못했다 — 값은 덱 단위 그대로다(MPa · mm 로 단정하지 말 것)"})
    if term != "normal":
        quality.append({"code": "Q-TERM", "part_id": None,
                        "message": "해석이 비정상 종료했다" if term == "error" else "종료 상태를 판단하지 못했다(glstat · d3hsp 없음)"})
    ero = meta.get("erosion") or {}
    if ero.get("max_deleted_solids"):
        quality.append({"code": "Q-ERODED", "part_id": None,
                        "message": f"침식 — 솔리드가 상태 {int(ero.get('first_state', -1)) + 1} (t = {_fmt(ero.get('first_time'))})부터 지워졌다"
                                   f"(한 상태 최대 {ero['max_deleted_solids']}개). 지운 요소는 응력 · 변형률 통계에서, 떨어져 나간 절점은 운동 지표에서 뺐다"})
    # 해석 품질 — glstat 에너지 균형(impact solver_quality 게이트: 총에너지 표류 · 모래시계 · 미끄럼 에너지).
    # ASCII glstat 이 없으면 binout 의 glstat 으로. 판정하지 못하면 그 사유를 싣는다 — 안 본 것과 괜찮은 것은 다르다
    solver, unjudged, gl_events = None, "", {}
    bg = getattr(getattr(result, "binout_data", None), "glstat", None)
    if getattr(sim, "glstat", None) or (bg is not None and bg.t):
        try:
            from koo_impact_report import solver_quality as sq
            solver = (sq.audit_run(sim.glstat) if getattr(sim, "glstat", None)
                      else dict(sq.audit_cycles(_binout_cycles(bg)), source="binout"))
            # glstat 사건(표류 문턱 · 운동 에너지 최저) — 검출기 판인데 이 함수가 없으면(옛 판) 사건만 뺀다
            ev_fn = getattr(sq, "glstat_events", None) if getattr(sim, "glstat", None) else getattr(sq, "cycles_events", None)
            if ev_fn is not None:
                gl_events = ev_fn(sim.glstat) if getattr(sim, "glstat", None) else ev_fn(_binout_cycles(bg))
        except Exception as e:  # noqa: BLE001 — 검출기가 없거나 glstat 을 못 읽으면 판정 없이 둔다
            unjudged = f"검출기(koo_impact_report.solver_quality)를 쓰지 못했다 — {type(e).__name__}"
        if solver is not None and not solver.get("available"):
            unjudged = "glstat 을 읽지 못했다(주기 0)"
        elif solver is not None and solver.get("pass_fail") == "UNKNOWN":
            unjudged = "게이트에 쓸 값이 없다(초기 운동 에너지 · 총에너지가 0 등)"
    else:
        unjudged = "glstat 이 없다(ASCII · binout 둘 다)"
    if solver and solver.get("available") and solver.get("pass_fail") in ("WARN", "FAIL"):
        quality.append({"code": "Q-SOLVER", "part_id": None,
                        "message": f"해석 품질 {solver['pass_fail']} — " + ", ".join(solver.get("flags") or [])})
    elif unjudged:
        quality.append({"code": "Q-SOLVER", "part_id": None,
                        "message": f"해석 품질(에너지 균형)을 판정하지 못했다 — {unjudged}"})

    parts = []
    no_plastic: dict[str, list[int]] = {"elastic": [], "negative": []}
    ordered = sorted(result.parts.values(),
                     key=lambda p: (p.peak_stress is None, -(p.peak_stress or 0.0), p.part_id))
    for p in ordered:
        peak = {"von_mises": _val(p.peak_stress, units["stress"], time=p.time_of_peak_stress, element_id=p.peak_element_id,
                                  reason=p.peak_stress_reason or None),
                "plastic_strain": _val(p.peak_strain, "-", reason=p.peak_strain_reason or None),
                "displacement": _val(p.peak_disp_mag, units["length"], node_id=p.peak_disp_node, reason=p.peak_disp_reason or None),
                "acceleration": _val(p.peak_acc_mag, acc_unit)}
        if p.peak_max_principal is not None:
            peak["max_principal"] = _val(p.peak_max_principal, units["stress"])
        if p.peak_min_principal is not None:
            peak["min_principal"] = _val(p.peak_min_principal, units["stress"])
        if p.peak_stress is None:
            why = p.peak_stress_reason or ""
            quality.append({"code": "Q-UNMEASURED", "part_id": p.part_id,
                            "message": why if why.startswith("응력") else "응력 이력 없음" + (f" — {why}" if why else "")})
        elif p.peak_element_id is None and p.peak_element_reason:
            quality.append({"code": "Q-TRUNC" if p.peak_element_reason.startswith("시계열 잘림") else "Q-UNMEASURED",
                            "part_id": p.part_id,
                            "message": f"피크 요소 번호 없음 — {p.peak_element_reason}(피크 값 · 시각은 전 상태 기준 그대로다)"})
        if p.peak_strain is None and p.peak_strain_reason:
            no_plastic["negative" if "음수" in p.peak_strain_reason else "elastic"].append(p.part_id)
        elif p.peak_strain is None:
            quality.append({"code": "Q-UNMEASURED", "part_id": p.part_id, "message": "소성 변형률 이력 없음"})
        if p.peak_disp_mag is None:
            quality.append({"code": "Q-UNMEASURED", "part_id": p.part_id,
                            "message": "절점 최대 변위 없음" + (f" — {p.peak_disp_reason}" if p.peak_disp_reason else "")})
        parts.append({"part_id": p.part_id, "name": p.part_name or "", "material": p.mat_type or "",
                      "peak": peak,
                      "limits": {"stress_limit": p.stress_limit or None, "stress_source": p.stress_source,
                                 "safety_factor": p.safety_factor, "stress_ratio": p.stress_ratio,
                                 "strain_limit": p.strain_limit or None, "strain_source": p.strain_source,
                                 "strain_ratio": p.strain_ratio, "warning": p.worst_warning}})
    # ε_p 를 싣지 않은 파트는 사유 종류별로 한 줄 — 파트마다 늘어놓으면 탄성 덱(파트 수십)이 다른 표지를 밀어낸다
    for kind, ids in no_plastic.items():
        if ids:
            quality.append({"code": "Q-NO-PLASTIC", "part_id": None, "part_ids": sorted(ids),
                            "message": (f"탄성 · 강체 재료 파트 {len(ids)}개 — 유효 소성 변형률이 정의되지 않아 ε_p 를 싣지 않았다"
                                        if kind == "elastic" else
                                        f"관측 ε_p 가 음수인 파트 {len(ids)}개 — 유효 소성 변형률은 음수가 될 수 없어 그 칸은 ε_p 가 아니다(싣지 않았다)")
                                       + f" (파트 {', '.join(map(str, sorted(ids)[:10]))}{' …' if len(ids) > 10 else ''})"})
    if parts and all(q["limits"]["safety_factor"] is None for q in parts):
        quality.append({"code": "Q-NO-LIMIT", "part_id": None,
                        "message": "한계 응력(재료 카드 · --yield-stress)이 없어 안전율을 내지 않았다"})

    def best(key, pick, lower=False):
        cands = [(pick(q), q) for q in parts if pick(q) is not None]
        if not cands:
            return None
        v, q = (min if lower else max)(cands, key=lambda t: t[0])
        return {"part_id": q["part_id"], "name": q["name"], "value": v}

    key = {"max_von_mises": best("vm", lambda q: q["peak"]["von_mises"]["value"]),
           "min_safety_factor": best("sf", lambda q: q["limits"]["safety_factor"], lower=True),
           "max_plastic_strain": best("ep", lambda q: q["peak"]["plastic_strain"]["value"]),
           "max_displacement": best("d", lambda q: q["peak"]["displacement"]["value"])}
    if key["max_von_mises"]:
        top = next(q for q in parts if q["part_id"] == key["max_von_mises"]["part_id"])
        key["max_von_mises"].update(unit=units["stress"], time=top["peak"]["von_mises"].get("time"),
                                    element_id=top["peak"]["von_mises"].get("element_id"))
    if key["min_safety_factor"]:
        q = next(x for x in parts if x["part_id"] == key["min_safety_factor"]["part_id"])
        key["min_safety_factor"].update(stress_limit=q["limits"]["stress_limit"], source=q["limits"]["stress_source"])

    events = [{"t": q["peak"]["von_mises"]["time"], "kind": "peak_von_mises", "part_id": q["part_id"],
               "value": q["peak"]["von_mises"]["value"]}
              for q in parts[:5] if (q["peak"]["von_mises"]["value"] or 0.0) > 0.0
              and q["peak"]["von_mises"].get("time") is not None]
    cm = getattr(result, "contact_metrics", None) or {}
    # 묶음 접촉은 첫 출력부터 힘이 걸린다 — 넣으면 「첫 접촉」 이 해석 시작이 된다
    faces = [f for f in ((cm.get("interfaces") or []) if cm.get("available") else [])
             if not any(w in (f.get("keyword") or "").upper() for w in ("TIED", "SPOTWELD"))]
    eng = [f for f in faces if f.get("engage_t0") is not None]
    if eng:
        f = min(eng, key=lambda x: x["engage_t0"])
        events.append({"t": f["engage_t0"], "kind": "first_engage", "cid": f.get("cid"), "name": f.get("name") or ""})
    hit = [f for f in faces if (f.get("peak_force") or 0.0) > 0.0 and f.get("peak_time") is not None]
    if hit:
        f = max(hit, key=lambda x: x["peak_force"])
        events.append({"t": f["peak_time"], "kind": "peak_contact_force", "cid": f.get("cid"), "name": f.get("name") or "",
                       "value": f["peak_force"], "unit": "덱 단위"})
    if ero.get("max_deleted_solids") and ero.get("first_time") is not None:
        events.append({"t": ero["first_time"], "kind": "erosion_start", "state_index": ero.get("first_state")})
    for ek, kind in (("te_drift_warn_t", "energy_drift_warn"), ("te_drift_fail_t", "energy_drift_fail")):
        if gl_events.get(ek) is not None:
            events.append({"t": gl_events[ek], "kind": kind})
    if gl_events.get("ke_min_t") is not None:
        events.append({"t": gl_events["ke_min_t"], "kind": "ke_minimum", "value": gl_events.get("ke_min_ratio")})
    events.sort(key=lambda e: (e["t"], e["kind"], e.get("part_id") or 0))
    series = _series(result, parts, units["stress"])
    definitions = dict(DEFINITIONS)
    definitions.update({k: v for k, v in EVENT_DEFINITIONS.items() if any(e["kind"] == k for e in events)})
    if series:
        definitions["series"] = SERIES_DEFINITION

    figures = []
    for f in (getattr(result, "figures", None) or {}).get("figures") or []:
        png = (f.get("files") or {}).get("png")
        if png:
            figures.append({"id": f.get("id"), "file": f"figures/{png}", "caption": f.get("caption", ""),
                            "time": f.get("time"), "value": f.get("value")})

    source = {}
    if output_dir is not None:
        out = Path(output_dir)
        for k, name in (("analysis_result", "analysis_result.json"), ("result", "result.json"),
                        ("html", "report.html"), ("ontology", "report.ontology.json")):
            if (out / name).is_file():
                source[k] = {"file": name, "sha256": _sha256(out / name)}

    return _finite({
        "format": FORMAT, "format_version": FORMAT_VERSION,
        "producer": {"tool": "koo_deep_report.brief"},
        "source": source,
        "run": {"label": result.label, "d3plot": str(sim.d3plot) if sim and sim.d3plot else "",
                "scenario": "single_run", "num_states": meta.get("num_states", dr.num_states if dr else None),
                "t_end": meta.get("end_time", dr.t_end if dr else None),
                "termination": term, "termination_source": getattr(sim, "termination_source", "unknown"),
                "analyzer_commit": meta.get("tool_commit", ""), "units": units,
                "erosion": ero or None,
                "solver_quality": (dict({k: solver.get(k) for k in ("pass_fail", "flags", "summary")},
                                        source=solver.get("source", "glstat"))
                                   if solver and solver.get("available") else None)},
        "key": key,
        "parts": parts,
        "events": events,
        "series": series,
        "quality": quality,
        "figures": figures,
        "definitions": definitions,
    })


def _who(m: dict) -> str:
    """「파트 3 이름」 — 이름이 없으면 번호만"""
    return f"파트 {m['part_id']}" + (f" {m['name']}" if m.get("name") else "")


def _fmt(v) -> str:
    if v is None:
        return "—"
    if isinstance(v, float):
        return f"{v:.6g}"
    return str(v)


def render_md(b: dict, table_rows: int = TABLE_ROWS) -> str:
    """브리프 dict 를 결정적 틀의 마크다운으로 — MD_LIMIT 를 넘으면 표 행을 줄인다"""
    while True:
        md = _render(b, table_rows)
        if len(md.encode("utf-8")) <= MD_LIMIT or table_rows <= 5:
            return md
        table_rows -= 5


def _render(b: dict, table_rows: int) -> str:
    r, u, k = b["run"], b["run"]["units"], b["key"]
    term = {"normal": "정상", "error": "비정상", "unknown": "불명"}[r["termination"]]
    L = [f"# 해석 브리프 — {r['label']}", "",
         f"- 덱 `{r['d3plot']}` · 상태 {_fmt(r['num_states'])}개 · 끝 시각 {_fmt(r['t_end'])} {u['time']} · 종료 {term}({r['termination_source']})",
         f"- 단위 — 응력 {u['stress']} · 길이 {u['length']} · 시간 {u['time']} · 단위계 {u['system'] or '미검출'}",
         f"- 분석기 {r['analyzer_commit'] or '—'}", "", "## 핵심"]
    if k["max_von_mises"]:
        m = k["max_von_mises"]
        L.append(f"- 최대 von Mises {_fmt(m['value'])} {m['unit']} — {_who(m)}"
                 f" (t = {_fmt(m.get('time'))}, 요소 {_fmt(m.get('element_id'))})")
    else:
        L.append("- 최대 von Mises — 응력 이력이 있는 파트가 없다")
    if k["min_safety_factor"]:
        m = k["min_safety_factor"]
        L.append(f"- 최소 안전율 {_fmt(m['value'])} — {_who(m)}"
                 f" (한계 {_fmt(m.get('stress_limit'))} {u['stress']}, 출처 {m.get('source')})")
    if k["max_plastic_strain"]:
        m = k["max_plastic_strain"]
        L.append(f"- 최대 소성 변형률 {_fmt(m['value'])} — {_who(m)}")
    if k["max_displacement"]:
        m = k["max_displacement"]
        L.append(f"- 최대 변위 {_fmt(m['value'])} {u['length']} — {_who(m)}")

    parts = b["parts"]
    shown = parts[:table_rows]
    head = f"상위 {len(shown)} / 전체 {len(parts)}" if len(parts) > len(shown) else f"전체 {len(parts)}"
    L += ["", f"## 파트 — 응력 순 {head}",
          "| 파트 | 이름 | σ_vm 최대 | t | 안전율 | ε_p 최대 | 변위 최대 |", "|---|---|---|---|---|---|---|"]
    for p in shown:
        vm = p["peak"]["von_mises"]
        L.append(f"| {p['part_id']} | {p['name'] or '—'} | {_fmt(vm['value'])} | {_fmt(vm.get('time'))} | "
                 f"{_fmt(p['limits']['safety_factor'])} | {_fmt(p['peak']['plastic_strain']['value'])} | "
                 f"{_fmt(p['peak']['displacement']['value'])} |")
    if len(parts) > len(shown):
        L.append(f"- 나머지 {len(parts) - len(shown)}개 파트는 report.brief.json 의 parts 에 있다")

    L += ["", "## 품질 표지"]
    q = b["quality"]
    for x in q[:LIST_ROWS]:
        who = f" 파트 {x['part_id']}" if x["part_id"] is not None else ""
        L.append(f"- `{x['code']}`{who} — {x['message']}")
    if len(q) > LIST_ROWS:
        L.append(f"- 외 {len(q) - LIST_ROWS}개는 report.brief.json 의 quality 에 있다")
    if not q:
        L.append("- 표지 없음")

    if b["events"]:
        L += ["", "## 사건 — 시각 순"]
        for e in b["events"]:
            face = f"인터페이스 {e.get('cid')}" + (f" {e['name']}" if e.get("name") else "")
            if e["kind"] == "peak_von_mises":
                what = f"파트 {e['part_id']} σ_vm 피크 {_fmt(e['value'])} {u['stress']}"
            elif e["kind"] == "first_engage":
                what = f"첫 접촉 맞물림 — {face}"
            elif e["kind"] == "peak_contact_force":
                what = f"접촉력 최대 {_fmt(e['value'])} {e['unit']} — {face}"
            elif e["kind"] == "erosion_start":
                what = "침식 시작 — 솔리드가 지워지기 시작했다"
            elif e["kind"] == "energy_drift_warn":
                what = "총에너지 표류가 2 %(WARN 문턱)를 처음 넘었다"
            elif e["kind"] == "energy_drift_fail":
                what = "총에너지 표류가 5 %(FAIL 문턱)를 처음 넘었다 — 그 뒤 수치는 잠정치"
            elif e["kind"] == "ke_minimum":
                what = f"운동 에너지 최저 — 남은 비율 {_fmt(e.get('value'))} (최대 변형 · 반발 시작)"
            else:
                what = e["kind"]
            L.append(f"- t = {_fmt(e['t'])} — {what}")
    if b["series"]:
        L += ["", "## 시계열", f"- 솎은 σ_vm 최대 시계열(파트 {len(b['series'])}개 · 각 {SERIES_POINTS + 2}점 이하)은 report.brief.json 의 series 에 있다"]
    if b["figures"]:
        L += ["", "## 그림"]
        for f in b["figures"][:LIST_ROWS]:
            L.append(f"- `{f['file']}` — {f['caption']}")
    L += ["", "## 정의"]
    names = {"von_mises": "σ_vm", "plastic_strain": "ε_p", "max_principal": "σ1", "min_principal": "σ3",
             "displacement": "변위", "acceleration": "가속도", "safety_factor": "안전율",
             "first_engage": "첫 접촉 맞물림", "peak_contact_force": "접촉력 최대", "erosion_start": "침식 시작",
             "energy_drift_warn": "총에너지 표류 WARN", "energy_drift_fail": "총에너지 표류 FAIL", "ke_minimum": "운동 에너지 최저",
             "series": "솎은 시계열"}
    for key_, text in b["definitions"].items():
        L.append(f"- {names.get(key_, key_)} — {text}")
    if b["source"]:
        L += ["", "## 출처"]
        for s in b["source"].values():
            L.append(f"- {s['file']} sha256 {s['sha256'][:16]}")
    return "\n".join(L) + "\n"


def write_for_result(result, output_dir: Path) -> tuple[Path, Path]:
    """deep 산출 폴더에 report.brief.json · report.brief.md 를 쓴다 — report.html · 온톨로지 꾸러미를 쓴 **뒤에** 부른다(출처 sha256)."""
    out = Path(output_dir)
    b = build(result, out)
    jp, mp = out / "report.brief.json", out / "report.brief.md"
    jp.write_text(json.dumps(b, ensure_ascii=False, indent=1, allow_nan=False), encoding="utf-8")
    mp.write_text(render_md(b), encoding="utf-8")
    return jp, mp
