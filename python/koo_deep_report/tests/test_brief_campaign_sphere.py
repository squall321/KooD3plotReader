# 캠페인 브리프 sphere 어댑터 — 런 키 · 단위 판정 상태 · 안전율(yield_map.evaluate) · 순위 폴백을 보는 시험
"""a9 와 맞춘 조건(12-03):
  - 런 키는 run_folder, 이름표는 angle.name.
  - 머리에 unit_system 의 detected · note. 옛 report.json(키 없음)은 「단위 미상」 — MPa 로 가정하지 않는다.
  - 안전율은 koo_sphere_report.yield_map.evaluate 로(공식을 복제하지 않는다), complete=False 를 잃지 않는다.
  - 위험 런 순위는 한계가 있으면 런의 최소 안전율, 없으면 런의 최대 σ_vm — 쓴 규칙을 적는다.
"""
import pytest

pytest.importorskip("koo_sphere_report.yield_map")

from koo_deep_report.brief import MD_LIMIT  # noqa: E402
from koo_deep_report.brief_campaign import TOP_N, build, render_md  # noqa: E402


def _sphere(n=4, limits=None, unit=True):
    runs = [{"run_folder": f"Run_{i:03d}", "num_states": 100,
             "angle": {"name": f"P{i:04d}", "roll": 10.0 * i, "pitch": 0.0, "yaw": 0.0, "category": "fibonacci"},
             "parts": {"1": {"peak_stress": 10.0 * i, "peak_strain": 0.001 * i, "peak_g": 100.0 * i, "peak_disp": 0.1 * i,
                             "peak_principal_stress": 12.0 * i},
                       "2": {"peak_stress": 50.0 - i, "peak_g": 10.0, "peak_disp": 0.01}}}
            for i in range(1, n + 1)]
    d = {"project_name": "S", "test_dir": "/t", "doe_strategy": "fibonacci", "angular_spacing_deg": 5.7,
         "total_runs": n, "successful_runs": n, "failed_runs": 0, "sphere_coverage": 1.0,
         "parts": {"1": {"part_name": "A", "group": "G"}, "2": {"part_name": "B", "group": "G"}},
         "results_summary": runs, "simulation_params": {"t_final": 0.001, "drop_height": 1500},
         "findings": [{"severity": "CRITICAL", "title": "Part 1 (A): peak 400 G", "detail": "…", "recommendation": "확인"}]}
    if unit:                                    # 새 형식 — 유효 소성 변형률이면 peak_plastic_strain 별칭이 함께 실린다
        for r in runs:
            r["parts"]["1"]["peak_plastic_strain"] = r["parts"]["1"]["peak_strain"]
        d["tool_builds"] = {"f44f44b": n}   # 2026-10-31 부터 — 런마다 분석기 빌드
        d["unit_system"] = {"id": "ton-mm-s", "g_factor": 9810.0, "detected": True, "note": ""}
        d["unit_labels"] = {"acc": "G", "stress": "MPa", "strain": "", "disp": "mm"}
    if limits is not None:
        d["part_yield_limits"] = limits
    return d


def test_old_report_without_units_or_limits():
    """Test_006 꼴 — unit_system · part_yield_limits 가 없다. 단위 미상 · 순위는 최대 σ_vm."""
    b = build("sphere", _sphere(unit=False))
    c = b["campaign"]
    assert c["units"]["detected"] is False and c["units"]["stress"] == "덱 단위" and "단위계 기록이 없다" in c["units"]["note"]
    assert c["ranking_rule"] == "max_von_mises"
    q = {x["code"]: x for x in b["quality"]}
    assert "Q-UNIT" in q and "Q-NO-LIMIT" in q and b["key"]["safety_factor"] is None
    assert [w["case_key"] for w in b["worst_cases"]][:2] == ["Run_001", "Run_002"]      # 파트 2 가 49 · 48 로 가장 크다
    assert b["worst_cases"][0]["label"] == "P0001" and b["key"]["von_mises"]["value"] == 49.0
    # 옛 형식(별칭 없음 = 2026-09 무결성 수선 전 빌드)의 peak_strain 은 잘못 읽은 값이었다(a9 확인: 독립 해석과 여섯 자릿수) — 싣지 않는다
    assert not {"plastic_strain", "strain_legacy"} & set(b["key"]) and not {"plastic_strain", "strain_legacy"} & set(b["distribution"])
    q = {x["code"]: x for x in b["quality"]}
    assert "측정으로 읽지 말 것" in q["Q-LEGACY"]["message"] and "123" not in render_md(b)
    assert "낙하" in b["definitions"]["displacement"]
    assert b["campaign"]["sphere_coverage"] == 100 and "구면 덮음 100%" in render_md(b)


def test_limits_rank_by_min_safety_factor_and_keep_incomplete():
    lim = {"1": [{"value": 100.0, "criterion": "von_mises", "source": "MAT"},
                 {"value": 90.0, "criterion": "max_principal", "source": "MAT"}],
           "2": [{"value": 60.0, "criterion": "von_mises", "source": "MAT"},
                 {"value": 70.0, "criterion": "max_principal", "source": "MAT"}]}        # 파트 2 는 σ1 이 없다 → complete False
    b = build("sphere", _sphere(limits=lim))
    assert b["campaign"]["ranking_rule"] == "min_safety_factor" and b["key"]["plastic_strain"]["value"] == 0.004
    w = b["worst_cases"]
    # 파트 1: min(100/(10i), 90/(12i)) = 7.5/i, 파트 2: 60/(50-i)(σ1 없음 → von Mises 만) — 런 1 이 min(7.5, 1.2245) = 60/49 로 가장 작다
    assert [x["case_key"] for x in w] == ["Run_001", "Run_002", "Run_003", "Run_004"] and w[0]["safety_factor"]["part_id"] == 2
    assert abs(w[0]["safety_factor"]["value"] - 60.0 / 49.0) < 1e-12 and w[0]["safety_factor"]["complete"] is False
    q = {x["code"]: x for x in b["quality"]}
    assert q["Q-PARTIAL-LIMIT"]["n_cases"] == 4 and "Q-NO-LIMIT" not in q
    assert b["key"]["safety_factor"]["case_key"] == "Run_001" and b["distribution"]["safety_factor"]["n"] == 4
    assert "실제보다 클 수" in b["definitions"]["safety_factor"]


def test_sphere_scale_and_markdown():
    b = build("sphere", _sphere(n=1144))
    md = render_md(b)
    assert len(md.encode("utf-8")) <= MD_LIMIT and len(b["worst_cases"]) == TOP_N
    assert b["worst_cases"][0]["case_key"] == "Run_1144"                      # 파트 1 응력 10i 가 가장 크다
    for s in ("sphere", "P1144", "Run_1144", "순위 규칙", "max_von_mises", "G"):
        assert s in md, s


def test_regenerated_old_report_is_still_legacy():
    """a9 발견 — sphere --from-json 은 옛 자료에도 peak_plastic_strain 별칭을 단다. 별칭만 보면 옛 빌드 값이 새것처럼 보인다.
    분석기 빌드 기록(tool_builds — --from-json 은 입력에 있던 것만 옮긴다)이 없으면 ε_p 의 출처를 확인할 수 없다 — 싣지 않는다."""
    d = _sphere(unit=False)
    for r in d["results_summary"]:
        r["parts"]["1"]["peak_plastic_strain"] = r["parts"]["1"]["peak_strain"]            # 재생성이 단 별칭
    d["unit_system"] = {"id": "", "g_factor": 9810.0, "detected": False, "note": "이 사이드카에는 단위계 기록이 없어"}
    b = build("sphere", d)
    q = {x["code"]: x for x in b["quality"]}
    assert "plastic_strain" not in b["key"] and "tool_builds" in q["Q-LEGACY"]["message"]
    d["tool_builds"] = {"f44f44b": 4}
    assert "plastic_strain" in build("sphere", d)["key"]


def test_sphere_plastic_keys_when_present():
    """sphere report.json 의 parts[pid].plastic(아는 것만 — 키가 없으면 모른다) · strain_min(전 런 최소) — a9 와 맞춘 꼴."""
    d = _sphere()
    d["parts"]["1"]["plastic"] = False                               # 파트 1 은 탄성 — ε_p 를 뺀다
    d["parts"]["2"]["strain_min"] = -0.5                             # 파트 2 는 관측 음수 — 뺀다
    b = build("sphere", d)
    assert b["key"].get("plastic_strain") is None and b["distribution"].get("plastic_strain") is None   # 파트 1 · 2 의 ε_p 가 모두 빠져 남는 값이 없다
    q = {x["code"]: x for x in b["quality"]}
    assert "탄성" in q["Q-NO-PLASTIC"]["message"] and "음수" in q["Q-NO-PLASTIC"]["message"]
    d2 = _sphere()                                                   # 키가 없으면 지금과 같다
    assert "plastic_strain" in build("sphere", d2)["key"] and "Q-NO-PLASTIC" not in {x["code"] for x in build("sphere", d2)["quality"]}
