# impact 가 탄성 · 강체 파트의 ε_p 칸을 측정값으로 싣지 않는지 — deep 과 같은 판정(keyword_parser has_plasticity)
"""Test_Impact_A 는 전 파트 ELASTIC 이라 캠페인 브리프의 「최대 ε_p 0.0052」 는 뜻 없는 칸이었다(2026-12-03).
탄성 · 강체 재료면 ε_p 를 None, 재료를 모르면 관측 음수(유효 소성 변형률은 음수가 될 수 없다)일 때만 None.
report.json 에 part_plasticity(아는 파트만 — 키가 없으면 모른다)와 strain_negative([pos_id, part_id])를 싣는다.
"""
import json

from koo_impact_report.loader import _plastic_strain_or_none
from koo_impact_report.models import ImpactPosition, ImpactReport, PairResult, PartInfo
from koo_impact_report.report.json_report import save_json


def test_strain_decision_follows_material_then_negative():
    assert _plastic_strain_or_none(0.27, 0.0, True) == (0.27, "")
    assert _plastic_strain_or_none(0.0052, -1.2, False) == (None, "elastic")
    assert _plastic_strain_or_none(0.4, -0.2, None) == (None, "negative")
    assert _plastic_strain_or_none(0.4, 0.0, None) == (0.4, "")
    assert _plastic_strain_or_none(None, -1.0, False) == (None, "")


def test_report_json_carries_plasticity_and_negatives(tmp_path):
    pos = ImpactPosition("F5_DOE_001", "F5", 0.0, 0.0)
    rep = ImpactReport(project_name="T", parts=[PartInfo(part_id=1, part_name="A"), PartInfo(part_id=2, part_name="B")],
                       positions_by_face={"F5": [pos]},
                       results=[PairResult(face="F5", position=pos, part_id=1, peak_stress=10.0, peak_strain=None)])
    rep.part_plasticity = {1: False}                     # 파트 2 는 모른다 — 키가 없다
    rep.strain_negative = [["F5_DOE_001", 2]]
    save_json(rep, str(tmp_path / "report.json"))
    d = json.loads((tmp_path / "report.json").read_text(encoding="utf-8"))
    assert d["part_plasticity"] == {"1": False} and d["strain_negative"] == [["F5_DOE_001", 2]]


def test_global_peaks_says_unmeasured_not_zero():
    """ε_p 가 모두 빠지면(탄성 덱) 「Global peaks」 소견이 ε=0.0000 이 아니라 미계측이라고 쓴다 — 없는 값을 0 으로 꾸미지 않는다."""
    from koo_impact_report.analyzer import generate_findings
    pos = ImpactPosition("F5_DOE_001", "F5", 0.0, 0.0)
    rep = ImpactReport(project_name="T", parts=[PartInfo(part_id=1, part_name="A")], positions_by_face={"F5": [pos]},
                       results=[PairResult(face="F5", position=pos, part_id=1, peak_g=10.0, peak_stress=5.0, peak_strain=None, peak_disp=0.1)])
    g = next(f for f in generate_findings(rep) if f.title == "Global peaks")
    assert "ε=미계측" in g.detail and "σ=5.000e+00" in g.detail
