# impact HTML(payload · js)이 판정에 쓴 항복값(--yield-stress 덮어쓰기 포함)을 읽는지 — 재료 카드 표만 보던 것
"""--yield-stress 덮어쓰기는 analyze 인자로만 가서 sim_params(재료 카드 표)는 비어 있다. HTML 의 손상 지수 · 위치별 한계 · 「NO DESIGN LIMITS
PROVIDED」 배지는 재료 카드 표만 읽어, 소견 · report.json 은 덮어쓴 값으로 판정하는데 화면은 한계가 없다고 말했다(배지 문구는 「--yield-stress
로 제공 가능」 이라 적으면서). 판정값은 analyzer.yields_for_judgment 하나로 읽는다.
"""
from koo_impact_report.analyzer import analyze, yields_for_judgment
from koo_impact_report.models import ImpactPosition, ImpactReport, PairResult, PartInfo
from koo_impact_report.report.payload import _build_payload
from koo_impact_report.report.payload.insights import _build_damage_index


def _report(rows):
    pos = {k: ImpactPosition(k, "F5", float(i), 0.0) for i, k in enumerate(sorted({r[0] for r in rows}))}
    return ImpactReport(project_name="T", parts=[PartInfo(part_id=1, part_name="P1"), PartInfo(part_id=2, part_name="P2")],
                        positions_by_face={"F5": list(pos.values())},
                        results=[PairResult(face="F5", position=pos[k], part_id=pid, peak_g=g, peak_stress=s)
                                 for k, pid, g, s in rows])


def _overridden():
    rep = _report([("A", 1, 1000.0, 50.0), ("B", 1, 10.0, 300.0)])
    rep.sim_params = {"yield_stress_by_part": {}}                 # 재료 카드에는 항복이 없다
    analyze(rep, yield_stress_by_part={1: 200.0})                  # --yield-stress 200
    return rep


def test_judgment_yields_include_override():
    assert yields_for_judgment(_overridden()) == {1: 200.0}
    rep = _report([("A", 1, 1000.0, 50.0)])
    rep.sim_params = {"yield_stress_by_part": {"1": 150.0}}        # analyze 전(적재만) — 재료 카드 표로 물러난다
    assert yields_for_judgment(rep) == {1: 150.0}


def test_damage_index_and_meta_follow_override():
    rep = _overridden()
    p1 = next(p for p in _build_damage_index(rep)["per_part"] if p["part_id"] == 1)
    assert p1["di_source"] == "yield" and p1["yield_stress"] == 200.0
    assert _build_payload(rep)["meta"]["yield_stress_used"] == {"1": 200.0}


def test_meta_unchanged_without_yields():
    """판정값이 없으면 meta 에 키를 만들지 않는다 — 적재만 한 길(골든)의 payload 바이트가 그대로."""
    rep = _report([("A", 1, 1000.0, 50.0)])
    rep.sim_params = {"yield_stress_by_part": {}}
    analyze(rep)
    assert "yield_stress_used" not in _build_payload(rep)["meta"]
