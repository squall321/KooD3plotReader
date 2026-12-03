# 재료가 유효 소성 변형률(ε_p)을 정의하는지(has_plasticity) — 탄성 · 강체 파트의 ε_p 칸을 측정값으로 싣지 않는지 보는 시험
"""d3plot 의 ε_p 칸은 탄성 · 강체 재료에서 측정값이 아니다 — 실측(2026-12-03): erode7 은 24파트 전부 *MAT_ELASTIC 인데 그 칸이 −13.6 ~ +5.7,
DynaAnalysis 탄성 −0.046, tshell 탄성 ±4e-7. 소성 재료(MAT_024 · JOHNSON_COOK)는 최소가 정확히 0 이었다.
판정은 키워드 파서의 MaterialInfo.has_plasticity 한 곳(삼값):
  - False — 알려진 탄성 · 강체 · 고무 번호
  - True  — 소성 계열 번호이거나 항복 응력(SIGY)이 있다
  - None  — 모른다(하중곡선으로 정의한 소성 등). 빼지 않고 관측 음수 안전망에 맡긴다(유효 소성 변형률은 음수가 될 수 없다).
"""
from koo_deep_report.core.keyword_parser import MaterialInfo, parse_keyword_file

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

