# 재료가 유효 소성 변형률(ε_p)을 정의하는지(has_plasticity) — 탄성 · 강체 파트의 ε_p 칸을 측정값으로 싣지 않는지 보는 시험
"""d3plot 의 ε_p 칸은 탄성 · 강체 재료에서 측정값이 아니다 — 실측(2026-12-03): erode7 은 24파트 전부 *MAT_ELASTIC 인데 그 칸이 −13.6 ~ +5.7,
DynaAnalysis 탄성 −0.046, tshell 탄성 ±4e-7. 소성 재료(MAT_024 · JOHNSON_COOK)는 최소가 정확히 0 이었다.
판정은 키워드 파서의 MaterialInfo.has_plasticity 한 곳(삼값):
  - False — 알려진 탄성 · 강체 · 고무 번호
  - True  — 소성 계열 번호이거나 항복 응력(SIGY)이 있다
  - None  — 모른다(하중곡선으로 정의한 소성 등). 빼지 않고 관측 음수 안전망에 맡긴다(유효 소성 변형률은 음수가 될 수 없다).
"""
from pathlib import Path

from koo_deep_report.__main__ import _aggregate
from koo_deep_report.core.d3plot_reader import _parse_series
from koo_deep_report.core.keyword_parser import MaterialInfo, parse_keyword_file
from koo_deep_report.report.models import D3plotResult, SimInfo

DECK = """\
*KEYWORD
*PART
Elastic
         1         1         1
*PART
Plastic
         2         2         2
*PART
Honeycomb
         3         3         3
*PART
Rigid
         4         4         4
*MAT_ELASTIC
         1   7.85e-9  210000.0       0.3
*MAT_PIECEWISE_LINEAR_PLASTICITY
         2   7.85e-9  210000.0       0.3     250.0       0.0       0.0       0.0
*MAT_HONEYCOMB
         3   1.0e-10    1000.0       0.3
*MAT_RIGID
         4   7.85e-9  210000.0       0.3
*END
"""


def test_material_has_plasticity_is_tristate():
    assert MaterialInfo(mid=1, mat_type="ELASTIC", mat_number=1).has_plasticity is False
    assert MaterialInfo(mid=1, mat_type="RIGID", mat_number=20).has_plasticity is False
    assert MaterialInfo(mid=1, mat_type="PIECEWISE_LINEAR_PLASTICITY", mat_number=24).has_plasticity is True
    assert MaterialInfo(mid=1, mat_type="SOMETHING", mat_number=0, yield_stress=100.0).has_plasticity is True
    assert MaterialInfo(mid=1, mat_type="HONEYCOMB", mat_number=26).has_plasticity is None


def test_design_criteria_carry_plasticity(tmp_path):
    k = tmp_path / "deck.k"
    k.write_text(DECK, encoding="utf-8")
    dc = parse_keyword_file(k).get_design_criteria()
    assert (dc[1].has_plasticity, dc[2].has_plasticity, dc[3].has_plasticity, dc[4].has_plasticity) == (False, True, None, False)


def _series(pid, quantity, hi, lo=0.0):
    return _parse_series({"part_id": pid, "quantity": quantity, "unit": "", "num_points": 2, "global_max": hi, "global_min": lo,
                          "time_of_max": 1.0, "data": [{"time": 0.0, "max": lo, "min": lo, "avg": 0.0},
                                                       {"time": 1.0, "max": hi, "min": lo, "avg": hi / 2}]})


def test_elastic_and_negative_strain_are_not_reported(tmp_path):
    case = tmp_path / "case"
    case.mkdir()
    (case / "deck.k").write_text(DECK, encoding="utf-8")
    (case / "d3plot").write_bytes(b"")
    strain = [_series(1, "eff_plastic_strain", 5.67, -13.6),     # 탄성 — 뜻 없는 칸
              _series(2, "eff_plastic_strain", 0.27, 0.0),       # 소성 — 그대로
              _series(3, "eff_plastic_strain", 0.4, -0.2),       # 모르는 재료 · 관측 음수 — ε_p 가 아니다
              _series(4, "eff_plastic_strain", 0.0, 0.0)]        # 강체
    stress = [_series(p, "von_mises", 100.0 * p) for p in (1, 2, 3, 4)]
    dr = D3plotResult(metadata={"num_states": 2, "end_time": 1.0, "analyzed_parts": [1, 2, 3, 4]},
                      stress=stress, strain=strain, acceleration=[], motion={}, output_dir=tmp_path)
    si = SimInfo(path=case, d3plot=case / "d3plot", tier=1, normal_termination=True, termination_source="glstat")
    res = _aggregate(si, dr, None, 0.0, "case")
    p = res.parts
    assert p[2].peak_strain == 0.27 and p[2].peak_strain_reason == ""
    assert p[1].peak_strain is None and "ELASTIC" in p[1].peak_strain_reason and "정의되지 않는다" in p[1].peak_strain_reason
    assert p[4].peak_strain is None and "RIGID" in p[4].peak_strain_reason
    assert p[3].peak_strain is None and "음수" in p[3].peak_strain_reason
    assert p[1].strain_ratio is None and res.peak_strain_global == 0.27
    parts = res.to_compare_dict()["parts"]
    assert parts["1"]["peak_strain"] is None and "ELASTIC" in parts["1"]["peak_strain_reason"]


def test_brief_groups_no_plastic_parts(tmp_path):
    """브리프 — 탄성 · 강체 파트와 관측 음수 파트를 Q-NO-PLASTIC 두 줄로 묶고(파트마다 늘어놓지 않는다) 최대 ε_p 는 소성 파트에서만."""
    from koo_deep_report.brief import build, render_md
    case = tmp_path / "case"
    case.mkdir()
    (case / "deck.k").write_text(DECK, encoding="utf-8")
    (case / "d3plot").write_bytes(b"")
    strain = [_series(1, "eff_plastic_strain", 5.67, -13.6), _series(2, "eff_plastic_strain", 0.27, 0.0),
              _series(3, "eff_plastic_strain", 0.4, -0.2), _series(4, "eff_plastic_strain", 0.0, 0.0)]
    stress = [_series(p, "von_mises", 100.0 * p) for p in (1, 2, 3, 4)]
    dr = D3plotResult(metadata={"num_states": 2, "end_time": 1.0, "analyzed_parts": [1, 2, 3, 4]},
                      stress=stress, strain=strain, acceleration=[], motion={}, output_dir=tmp_path)
    si = SimInfo(path=case, d3plot=case / "d3plot", tier=1, normal_termination=True, termination_source="glstat")
    b = build(_aggregate(si, dr, None, 0.0, "case"))
    q = [x for x in b["quality"] if x["code"] == "Q-NO-PLASTIC"]
    assert len(q) == 2 and sorted(q[0]["part_ids"] + q[1]["part_ids"]) == [1, 3, 4]
    assert any("탄성" in x["message"] for x in q) and any("음수" in x["message"] for x in q)
    assert b["key"]["max_plastic_strain"]["part_id"] == 2 and b["key"]["max_plastic_strain"]["value"] == 0.27
    assert not any(x["code"] == "Q-UNMEASURED" and "소성 변형률" in x["message"] and x["part_id"] in (1, 3, 4) for x in b["quality"])
    assert "Q-NO-PLASTIC" in render_md(b)
    # 값 칸에도 사유가 붙는다 — 응력 · 변위 칸처럼(MCP result_query part 가 값과 사유를 한자리에서 보게)
    pp = {x["part_id"]: x["peak"]["plastic_strain"] for x in b["parts"]}
    assert pp[2] == {"value": 0.27, "unit": "-"} and "정의되지 않는다" in pp[1]["reason"] and "음수" in pp[3]["reason"]
