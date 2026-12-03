# impact 소견의 파트별 항복 검사가 그 파트의 응력 최대 위치를 보는지 — 가속도 최대 위치의 응력이 아니라
"""generate_findings 는 파트마다 가속도 최대 위치(by_part)를 골라 그 위치의 응력으로 항복을 보았다.
응력 최대가 다른 위치에서 항복을 넘으면 놓치고, 가속도를 못 잰 파트(peak_g None)는 항복 검사를 아예 건너뛰었다.
"""
from koo_impact_report.analyzer import generate_findings
from koo_impact_report.models import ImpactPosition, ImpactReport, PairResult, PartInfo


def _report(rows):
    pos = {k: ImpactPosition(k, "F5", float(i), 0.0) for i, k in enumerate(sorted({r[0] for r in rows}))}
    return ImpactReport(project_name="T", parts=[PartInfo(part_id=1, part_name="P1"), PartInfo(part_id=2, part_name="P2")],
                        positions_by_face={"F5": list(pos.values())},
                        results=[PairResult(face="F5", position=pos[k], part_id=pid, peak_g=g, peak_stress=s)
                                 for k, pid, g, s in rows])


def _yield_findings(findings):
    return [f for f in findings if "exceeds yield" in f.title]


def test_yield_check_uses_the_max_stress_position():
    rep = _report([("A", 1, 1000.0, 50.0), ("B", 1, 10.0, 300.0), ("A", 2, None, 500.0), ("B", 2, None, 20.0)])
    fs = _yield_findings(generate_findings(rep, yield_stress_by_part={1: 200.0, 2: 200.0}))
    by_name = {f.title.split(":")[0]: f for f in fs}
    assert set(by_name) == {"P1", "P2"}
    assert "at B" in by_name["P1"].detail and "0.67" in by_name["P1"].detail
    assert "at A" in by_name["P2"].detail and "0.40" in by_name["P2"].detail


def test_no_yield_finding_when_every_position_is_below_yield():
    rep = _report([("A", 1, 1000.0, 50.0), ("B", 1, 10.0, 150.0)])
    assert not _yield_findings(generate_findings(rep, yield_stress_by_part={1: 200.0}))


def test_report_json_carries_the_same_judgment(tmp_path):
    """report.json 의 yield_exceedances 는 소견과 같은 함수의 결과 — 캠페인 브리프는 이것을 읽고 다시 셈하지 않는다."""
    import json
    from koo_impact_report.report.json_report import save_json
    rep = _report([("A", 1, 1000.0, 50.0), ("B", 1, 10.0, 300.0), ("A", 2, None, 500.0), ("B", 2, None, 20.0)])
    rep.sim_params = {"yield_stress_by_part": {1: 200.0, 2: 200.0}}
    save_json(rep, str(tmp_path / "report.json"))
    ex = json.loads((tmp_path / "report.json").read_text(encoding="utf-8"))["yield_exceedances"]
    assert [(e["pos_id"], e["part_id"]) for e in ex] == [("B", 1), ("A", 2)]
    assert abs(ex[0]["safety_factor"] - 200.0 / 300.0) < 1e-12
