# deep 런 하나의 AI 브리프(report.brief.json · report.brief.md)가 원장 값 · 단위 · 품질 표지를 그대로 담는지 보는 시험
"""AI 가 결과 파일을 다 읽지 않고도 정확한 수치와 그 뜻 · 단위 · 믿을 수 있는 정도를 알게 하는 브리프(계획
docs/ai_readable_results_2026-11/plan.md P1). 규칙:
  - 값은 리포트(SingleResult)와 같다 — 브리프만 고쳐 값을 바꾸지 않는다.
  - 없는 값은 None + 품질 코드(Q-UNMEASURED)와 사유 — 0 으로 채우지 않는다.
  - 단위계를 모르면 Q-UNIT, 종료가 정상이 아니거나 모르면 Q-TERM.
  - 마크다운은 결정적 틀이고 8 KB 를 넘지 않는다(파트가 많으면 응력 순 상위만 표에).
"""
import json
from pathlib import Path

from koo_deep_report.__main__ import _aggregate
from koo_deep_report.brief import MD_LIMIT, SERIES_PARTS, SERIES_POINTS, build, render_md, write_for_result
from koo_deep_report.core.d3plot_reader import _parse_series
from koo_deep_report.report.models import D3plotResult, MotionData, SimInfo


def _series(pid, quantity, hi, unit="MPa", t_peak=1.0, elem=7):
    return _parse_series({
        "part_id": pid, "quantity": quantity, "unit": unit, "num_points": 2,
        "global_max": hi, "global_min": 0.0, "time_of_max": t_peak,
        "data": [{"time": 0.0, "max": 0.0, "min": 0.0, "avg": 0.0, "max_element_id": 1},
                 {"time": t_peak, "max": hi, "min": 0.0, "avg": hi / 2, "max_element_id": elem}],
    })


def _result(n_parts=3, unit="MPa", termination=True):
    stress = [_series(p, "von_mises", 100.0 * p, unit, t_peak=0.5 + p, elem=10 + p) for p in range(1, n_parts + 1) if p != 2]
    strain = [_series(p, "eff_plastic_strain", 0.01 * p, "") for p in range(1, n_parts + 1) if p != 2]
    motion = {p: MotionData(p, part_name=f"P{p}", t=[0.0, 1.0], max_disp_mag=[0.0, 0.1 * p], acc_mag=[0.0, 5.0 * p])
              for p in range(1, n_parts + 1)}
    dr = D3plotResult(metadata={"num_states": 2, "end_time": 1.0, "analyzed_parts": list(range(1, n_parts + 1)),
                                "tool_commit": "abc1234"},
                      stress=stress, strain=strain, acceleration=[], motion=motion, output_dir=Path("/tmp"))
    si = SimInfo(path=Path("/tmp/case"), d3plot=Path("/tmp/case/d3plot"), tier=1,
                 normal_termination=termination, termination_source="glstat" if termination is not None else "unknown")
    res = _aggregate(si, dr, None, 250.0, "case")
    res.figures = {"figures": [{"id": "overview_peak", "files": {"png": "overview_peak.png"}, "time": 1.5, "value": 300.0,
                                "caption": "전체 기기 — 가장 큰 von Mises 순간(파트 3, t = 1.5)."}]}
    return res


def test_values_equal_the_report():
    res = _result()
    b = build(res)
    assert b["format"] == "koo.brief" and b["format_version"] == 1
    parts = {p["part_id"]: p for p in b["parts"]}
    vm3 = parts[3]["peak"]["von_mises"]
    assert vm3["value"] == res.parts[3].peak_stress == 300.0 and vm3["unit"] == "MPa"
    assert vm3["time"] == res.parts[3].time_of_peak_stress and vm3["element_id"] == res.parts[3].peak_element_id
    assert parts[3]["peak"]["plastic_strain"]["value"] == res.parts[3].peak_strain
    assert parts[3]["peak"]["displacement"]["value"] == res.parts[3].peak_disp_mag
    assert parts[3]["limits"]["safety_factor"] == res.parts[3].safety_factor
    assert b["key"]["max_von_mises"]["part_id"] == 3 and b["key"]["min_safety_factor"]["part_id"] == 3
    assert b["run"]["analyzer_commit"] == "abc1234" and b["run"]["termination"] == "normal"


def test_absent_values_carry_reason_codes_not_zero():
    b = build(_result())
    p2 = next(p for p in b["parts"] if p["part_id"] == 2)
    assert p2["peak"]["von_mises"]["value"] is None and p2["peak"]["plastic_strain"]["value"] is None
    codes = [q for q in b["quality"] if q["part_id"] == 2]
    assert any(q["code"] == "Q-UNMEASURED" and "응력" in q["message"] for q in codes), codes


def test_unknown_units_and_termination_are_flagged():
    b = build(_result(unit="deck_units", termination=None))
    codes = {q["code"] for q in b["quality"]}
    assert "Q-UNIT" in codes and "Q-TERM" in codes
    assert b["run"]["units"]["stress"] == "덱 단위"
    md = render_md(b)
    assert "Q-UNIT" in md and "Q-TERM" in md


def test_markdown_is_deterministic_small_and_honest():
    b = build(_result())
    md = render_md(b)
    assert md == render_md(build(_result()))
    assert md.startswith("# 해석 브리프") and "최대 von Mises" in md and "300 MPa" in md
    assert "None" not in md and "nan" not in md.lower()
    big = render_md(build(_result(n_parts=200)))
    assert len(big.encode("utf-8")) <= MD_LIMIT, len(big.encode("utf-8"))
    assert "상위" in big                       # 표는 응력 순 상위만 — 나머지는 브리프 JSON 에 있다고 말한다


def test_written_beside_the_report(tmp_path):
    res = _result()
    (tmp_path / "report.html").write_text("<html></html>", encoding="utf-8")
    (tmp_path / "result.json").write_text("{}", encoding="utf-8")
    jp, mp = write_for_result(res, tmp_path)
    assert jp == tmp_path / "report.brief.json" and mp == tmp_path / "report.brief.md"
    b = json.loads(jp.read_text(encoding="utf-8"))
    assert b["source"]["html"]["file"] == "report.html" and len(b["source"]["html"]["sha256"]) == 64
    assert b["source"]["result"]["file"] == "result.json"
    assert mp.read_text(encoding="utf-8") == render_md(b)
    assert b["figures"][0]["file"] == "figures/overview_peak.png"


def test_reason_not_doubled_and_zero_peaks_are_not_events():
    res = _result()
    res.parts[2].peak_stress_reason = "응력 이력 없음 — 적분점 응력이 없는 빔"
    b = build(res)
    msgs = [q["message"] for q in b["quality"] if q["part_id"] == 2 and "응력" in q["message"]]
    assert msgs and all(m.count("응력 이력 없음") == 1 for m in msgs), msgs
    res.parts[1].peak_stress = 0.0
    assert all(e["part_id"] != 1 for e in build(res)["events"])     # 피크 0 은 사건이 아니다
    res.parts[3].part_name = ""
    assert "— 파트 3 (" in render_md(build(res)) or "— 파트 3\n" in render_md(build(res))


def test_erosion_and_solver_quality_codes(monkeypatch, tmp_path):
    """P2 — 분석기 머리의 침식 요약은 Q-ERODED, glstat 해석 품질(impact solver_quality 게이트)이 WARN · FAIL 이면 Q-SOLVER."""
    res = _result()
    res.d3plot_result.metadata["erosion"] = {"max_deleted_solids": 35030, "first_time": 0.000123, "first_state": 41}
    glstat = tmp_path / "glstat"
    glstat.write_text("", encoding="utf-8")
    res.sim_info.glstat = glstat
    import sys
    import types
    pkg, sq = types.ModuleType("koo_impact_report"), types.ModuleType("koo_impact_report.solver_quality")
    sq.audit_run = lambda p: {"available": True, "pass_fail": "FAIL", "n_cycles": 10,
                              "summary": {"hg_fraction_pct": 25.0}, "flags": ["HG_frac FAIL (25.0%)"]}
    pkg.solver_quality = sq
    monkeypatch.setitem(sys.modules, "koo_impact_report", pkg)
    monkeypatch.setitem(sys.modules, "koo_impact_report.solver_quality", sq)
    b = build(res)
    codes = {q["code"]: q["message"] for q in b["quality"]}
    assert "Q-ERODED" in codes and "35030" in codes["Q-ERODED"] and "상태 42" in codes["Q-ERODED"]
    assert "Q-SOLVER" in codes and "FAIL" in codes["Q-SOLVER"] and "HG_frac" in codes["Q-SOLVER"]
    assert b["run"]["solver_quality"]["pass_fail"] == "FAIL" and b["run"]["erosion"]["max_deleted_solids"] == 35030
    md = render_md(b)
    assert "Q-ERODED" in md and "Q-SOLVER" in md and "해석 품질 FAIL" in md


def test_events_contact_erosion_and_truncation():
    """P3 — 사건에 첫 맞물림(피크의 1% 를 처음 넘은 가장 이른 인터페이스) · 접촉력 최대 · 침식 시작, 품질에 잘린 시계열(Q-TRUNC)."""
    res = _result()
    dr = res.d3plot_result
    # 옛 analysis_result.json 처럼 시계열이 잘려 피크 시점의 점이 없다 — 값 · 시각은 전 상태 기준, 요소 번호만 없다
    dr.stress[0] = _parse_series({"part_id": 1, "quantity": "von_mises", "unit": "MPa", "num_points": 41,
                                  "global_max": 100.0, "global_min": 0.0, "time_of_max": 1.5,
                                  "data": [{"time": 0.0, "max": 0.0, "min": 0.0, "avg": 0.0, "max_element_id": 1}]})
    dr.metadata["erosion"] = {"max_deleted_solids": 12, "first_time": 0.4, "first_state": 3}
    res = _aggregate(res.sim_info, dr, None, 250.0, "case")
    res.contact_metrics = {"available": True, "interfaces": [
        {"cid": 1, "name": "A-B", "engage_t0": 0.10, "peak_force": 50.0, "peak_time": 0.30},
        {"cid": 2, "name": "B-C", "engage_t0": 0.05, "peak_force": 80.0, "peak_time": 0.20},
        {"cid": 3, "name": "never", "engage_t0": None, "peak_force": None, "peak_time": None}]}
    b = build(res)
    kinds = {(e["kind"], e["t"]) for e in b["events"]}
    assert ("first_engage", 0.05) in kinds and ("peak_contact_force", 0.20) in kinds and ("erosion_start", 0.4) in kinds
    ts = [e["t"] for e in b["events"]]
    assert ts == sorted(ts)
    peak_f = next(e for e in b["events"] if e["kind"] == "peak_contact_force")
    assert peak_f["value"] == 80.0 and peak_f["cid"] == 2
    trunc = [q for q in b["quality"] if q["code"] == "Q-TRUNC"]
    assert trunc and trunc[0]["part_id"] == 1 and "40점" in trunc[0]["message"]
    vm1 = next(p for p in b["parts"] if p["part_id"] == 1)["peak"]["von_mises"]
    assert vm1["value"] == 100.0 and vm1["time"] == 1.5 and vm1.get("element_id") is None
    assert "first_engage" in b["definitions"] and "erosion_start" in b["definitions"]
    md = render_md(b)
    assert "첫 접촉 맞물림" in md and "B-C" in md and "침식 시작" in md and "Q-TRUNC" in md


def test_event_definitions_only_when_events_exist():
    """접촉 · 침식 사건이 없으면 그 정의를 싣지 않는다 — 8 KB 마크다운을 아낀다."""
    b = build(_result())
    assert not any(e["kind"] in ("first_engage", "peak_contact_force", "erosion_start") for e in b["events"])
    assert "first_engage" not in b["definitions"] and "erosion_start" not in b["definitions"]


def test_bonded_contacts_are_not_contact_events():
    """묶음 접촉(TIED · SPOTWELD)은 첫 출력부터 힘이 걸려 「첫 접촉」 이 해석 시작이 된다 — 사건에서 뺀다(충격 덱 실측: 묶음 25개가 t = 5e-6)."""
    res = _result()
    res.contact_metrics = {"available": True, "interfaces": [
        {"cid": 92, "name": "Region", "keyword": "*CONTACT_TIED_SURFACE_TO_SURFACE_OFFSET_ID",
         "engage_t0": 5e-6, "peak_force": 0.5, "peak_time": 5e-6},
        {"cid": 7, "name": "weld", "keyword": "*CONTACT_SPOTWELD", "engage_t0": 5e-6, "peak_force": 9.0, "peak_time": 1e-5},
        {"cid": 172, "name": "impact", "keyword": "*CONTACT_AUTOMATIC_SURFACE_TO_SURFACE_ID",
         "engage_t0": 2e-4, "peak_force": 0.3, "peak_time": 3e-4}]}
    ev = {e["kind"]: e for e in build(res)["events"]}
    assert ev["first_engage"]["cid"] == 172 and ev["first_engage"]["t"] == 2e-4
    assert ev["peak_contact_force"]["cid"] == 172 and ev["peak_contact_force"]["value"] == 0.3
    res.contact_metrics["interfaces"] = res.contact_metrics["interfaces"][:2]
    assert not any(e["kind"] in ("first_engage", "peak_contact_force") for e in build(res)["events"])


def _fake_solver_quality(monkeypatch, **funcs):
    import sys
    import types
    pkg, sq = types.ModuleType("koo_impact_report"), types.ModuleType("koo_impact_report.solver_quality")
    for k, f in funcs.items():
        setattr(sq, k, f)
    pkg.solver_quality = sq
    monkeypatch.setitem(sys.modules, "koo_impact_report", pkg)
    monkeypatch.setitem(sys.modules, "koo_impact_report.solver_quality", sq)


def test_solver_quality_from_binout_glstat(monkeypatch):
    """ASCII glstat 이 없고 binout 에만 glstat 이 있는 런(MPP)도 같은 게이트로 — 주기 목록을 audit_cycles 에 넘긴다."""
    from koo_deep_report.core.binout_reader import BinoutData, GlstatBranchData
    res = _result()
    res.binout_data = BinoutData(glstat=GlstatBranchData(
        t=[0.0, 1.0], kinetic_energy=[10.0, 4.0], internal_energy=[0.0, 5.0], total_energy=[10.0, 9.0],
        hourglass_energy=[0.0, 0.5], sliding_interface_energy=[]))
    seen = {}

    def audit_cycles(cycles):
        seen["cycles"] = cycles
        return {"available": True, "pass_fail": "FAIL", "n_cycles": len(cycles), "summary": {"te_drift_pct": 10.0},
                "flags": ["TE_drift>=5.0%"]}
    _fake_solver_quality(monkeypatch, audit_cycles=audit_cycles)
    b = build(res)
    assert seen["cycles"] == [{"t": 0.0, "ke": 10.0, "ie": 0.0, "te": 10.0, "hg": 0.0},
                              {"t": 1.0, "ke": 4.0, "ie": 5.0, "te": 9.0, "hg": 0.5}]
    q = [x for x in b["quality"] if x["code"] == "Q-SOLVER"]
    assert q and "FAIL" in q[0]["message"] and "TE_drift" in q[0]["message"]
    assert b["run"]["solver_quality"]["source"] == "binout"


def test_unjudged_solver_quality_is_said():
    """glstat 이 어디에도 없으면 「해석 품질을 판정하지 못했다」 — 안 본 것과 괜찮은 것은 다르다(erode7: binout 에 ncforc 뿐)."""
    b = build(_result())
    q = [x for x in b["quality"] if x["code"] == "Q-SOLVER"]
    assert q and "판정하지 못했다" in q[0]["message"] and "glstat 이 없다" in q[0]["message"]
    assert b["run"]["solver_quality"] is None


def test_brief_json_is_strict_without_nan(monkeypatch, tmp_path):
    """요약에 NaN(값 없는 열)이 섞여도 브리프 JSON 은 엄격한 JSON — NaN 은 None 으로."""
    res = _result()
    glstat = tmp_path / "glstat"
    glstat.write_text("", encoding="utf-8")
    res.sim_info.glstat = glstat
    _fake_solver_quality(monkeypatch, audit_run=lambda p: {
        "available": True, "pass_fail": "PASS", "n_cycles": 3, "flags": [],
        "summary": {"hg_peak": float("nan"), "te_drift_pct": 0.5}})
    b = build(res)
    json.dumps(b, allow_nan=False)
    assert b["run"]["solver_quality"]["summary"] == {"hg_peak": None, "te_drift_pct": 0.5}
    assert not any(x["code"] == "Q-SOLVER" for x in b["quality"])


def test_series_keep_the_peak_in_a_few_dozen_points():
    """P3 — 응력 상위 파트의 σ_vm 최대 시계열을 피크를 지켜 수십 점으로(LLM 이 모양을 말할 수 있게). 원 점 수 · 방법을 싣는다."""
    res = _result()
    n = 500
    data = [{"time": i / 1000, "max": 10.0 + (900.0 if i == 333 else 0.0), "min": 0.0, "avg": 1.0, "max_element_id": 5}
            for i in range(n)]
    data[100]["max"] = None                                   # 값 없는 점은 건너뛴다
    dr = res.d3plot_result
    dr.stress[-1] = _parse_series({"part_id": 3, "quantity": "von_mises", "unit": "MPa", "num_points": n,
                                   "global_max": 910.0, "global_min": 0.0, "time_of_max": data[333]["time"], "data": data})
    res = _aggregate(res.sim_info, dr, None, 250.0, "case")
    b = build(res)
    s = next(x for x in b["series"] if x["part_id"] == 3)
    assert (s["quantity"], s["stat"], s["unit"], s["n_source"]) == ("von_mises", "max", "MPa", n)
    assert len(s["t"]) == len(s["v"]) <= SERIES_POINTS + 2
    assert 910.0 in s["v"] and s["t"][s["v"].index(910.0)] == data[333]["time"]
    assert s["t"][0] == 0.0 and s["t"][-1] == data[-1]["time"] and None not in s["v"]
    ranked = [p["part_id"] for p in b["parts"] if p["peak"]["von_mises"]["value"] is not None]
    assert [x["part_id"] for x in b["series"]] == ranked[:SERIES_PARTS]
    assert "series" in b["definitions"] and "report.brief.json 의 series" in render_md(b)


def test_glstat_events_in_brief(monkeypatch, tmp_path):
    """P3 — glstat 사건: 총에너지 표류가 WARN · FAIL 문턱을 처음 넘은 시각, 운동 에너지 최저(반발 시작) — solver_quality 가 낸 것을 그대로."""
    res = _result()
    glstat = tmp_path / "glstat"
    glstat.write_text("", encoding="utf-8")
    res.sim_info.glstat = glstat
    _fake_solver_quality(monkeypatch,
                         audit_run=lambda p: {"available": True, "pass_fail": "FAIL", "flags": ["TE_drift>=5.0%"], "summary": {}},
                         glstat_events=lambda p: {"te_drift_warn_t": 0.2, "te_drift_fail_t": 0.6, "ke_min_t": 0.3, "ke_min_ratio": 0.25})
    b = build(res)
    ev = {e["kind"]: e for e in b["events"]}
    assert ev["energy_drift_warn"]["t"] == 0.2 and ev["energy_drift_fail"]["t"] == 0.6
    assert ev["ke_minimum"]["t"] == 0.3 and ev["ke_minimum"]["value"] == 0.25
    assert [e["t"] for e in b["events"]] == sorted(e["t"] for e in b["events"])
    assert "ke_minimum" in b["definitions"] and "energy_drift_warn" in b["definitions"]
    md = render_md(b)
    assert "총에너지 표류" in md and "운동 에너지 최저" in md
