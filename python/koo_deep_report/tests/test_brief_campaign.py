# 캠페인 리포트 JSON(impact)에서 파생한 AI 브리프가 값 · 품질 · 크기 규칙을 지키는지 보는 시험
"""계획 P4. 규칙:
  - report.json 이 정본이다 — 브리프는 고르기 · 집계(사분위 · 상위 N · 개수)만 하고 새 숫자를 만들지 않는다. 머리에 report.json sha256.
  - 크기는 런 수와 무관하다(1,144런에서도 md 8 KB 이하, 위험 런 상위 N 개).
  - 없는 값은 건너뛰고 세지 않는다(0 으로 채우지 않는다). 런 키(case_key)와 run_dir 로 런에 내려간다.
  - impact 의 peak_g 는 이름과 달리 g 가 아니라 덱 단위 가속도 크기다 — 브리프는 「가속도」 와 그 단위로 싣는다.
"""
import hashlib
import json
import statistics

from koo_deep_report.brief import MD_LIMIT
from koo_deep_report.brief_campaign import TOP_N, beside, build, render_md

LABELS = {"acc": "mm/s²", "vel": "mm/s", "disp": "mm", "stress": "MPa", "strain": "", "force": "N", "time": "s"}


def _impact(n_pos=3, yield_map=None, load_issues=None, units="ton-mm-s", run_root="/runs", exceed=None):
    pos = [{"pos_id": f"F5_DOE_{i:03d}", "face": "F5", "x": float(i), "y": -float(i), "run_dir": f"{run_root}/R{i}"}
           for i in range(1, n_pos + 1)]
    results = [{"face": "F5", "pos_id": p["pos_id"], "x": p["x"], "y": p["y"], "part_id": pid,
                "peak_g": 1000.0 * i * pid, "peak_stress": 10.0 * i + pid, "peak_strain": 0.001 * i, "peak_disp": 0.1 * i}
               for i, p in enumerate(pos, 1) for pid in (1, 2)]
    sq = {p["pos_id"]: {"available": True, "pass_fail": "PASS", "summary": {"impact_visible": True}, "flags": []} for p in pos}
    sq["F5_DOE_001"] = {"available": True, "pass_fail": "PASS", "summary": {"impact_visible": False},
                        "flags": ["no-impact-in-glstat-window"]}
    if n_pos >= 2:
        sq["F5_DOE_002"] = {"available": True, "pass_fail": "FAIL", "summary": {"impact_visible": True}, "flags": ["HG_frac>=20.0%"]}
    return {"schema_version": 1, "project_name": "T", "test_dir": "/t",
            "impactor": {"type": "Sphere", "radius": 8.0, "mass_override": 1.67e-05, "initial_velocity": [0.0, 0.0, -4905.0]},
            "faces": [{"code": "F5", "name": "Top"}], "positions_by_face": {"F5": pos},
            "parts": [{"part_id": 1, "part_name": "A"}, {"part_id": 2, "part_name": "B"}], "results": results,
            "findings": [{"severity": "CRITICAL", "title": "접촉 미발생 런 1/3", "detail": "…", "recommendation": "재해석"}],
            "sim_params": {"t_final": 0.001, "n_states": 100, "units": units, "unit_labels": LABELS,
                           "yield_stress_by_part": yield_map or {}, "n_positions": n_pos, "n_failed": 0},
            "doe_config": {"kind": "partial_impact_multi_position", "n_runs": n_pos},
            "solver_quality": sq, "load_issues": load_issues or [],
            **({"yield_exceedances": exceed} if exceed is not None else {})}


def test_key_distribution_and_worst_cases():
    b = build("impact", _impact())
    k = b["key"]["von_mises"]
    assert (k["value"], k["case_key"], k["part_id"], k["part_name"], k["x"], k["unit"]) == (32.0, "F5_DOE_003", 2, "B", 3.0, "MPa")
    d = b["distribution"]["von_mises"]
    q1, med, q3 = statistics.quantiles([12.0, 22.0, 32.0], n=4, method="inclusive")
    assert (d["n"], d["min"], d["q1"], d["median"], d["q3"], d["max"]) == (3, 12.0, q1, med, q3, 32.0)
    w = b["worst_cases"]
    assert [c["case_key"] for c in w] == ["F5_DOE_003", "F5_DOE_002", "F5_DOE_001"]
    assert w[1]["solver"] == "FAIL" and w[2]["impact_visible"] is False and w[0]["run_dir"] == "/runs/R3"
    acc = b["key"]["acceleration"]
    assert acc["unit"] == "mm/s²" and acc["value"] == 6000.0 and "g 가 아니" in b["definitions"]["acceleration"]
    assert b["campaign"]["n_cases"] == 3 and b["campaign"]["impactor"]["speed"] == 4905.0


def test_quality_codes_and_limits():
    b = build("impact", _impact(load_issues=[{"kind": "motion-missing", "pos_name": "DOE_009", "msg": "…"},
                                             {"kind": "motion-missing", "pos_name": "DOE_008", "msg": "…"}], units=""))
    q = {x["code"]: x for x in b["quality"]}
    assert q["Q-NO-IMPACT"]["case_keys"] == ["F5_DOE_001"] and "1/3" in q["Q-NO-IMPACT"]["message"]
    assert q["Q-SOLVER"]["case_keys"] == ["F5_DOE_002"] and "FAIL 1/3" in q["Q-SOLVER"]["message"]
    assert "Q-NO-LIMIT" in q and b["exceed"] is None
    assert "Q-LOAD" in q and "Q-UNIT" in q
    assert q["Q-LOAD"]["kinds"] == {"motion-missing": 2} and "motion-missing 2" in q["Q-LOAD"]["message"]
    assert b["campaign"]["units"]["stress"] == "덱 단위" and b["key"]["von_mises"]["unit"] == "덱 단위"
    # 항복 초과는 report.json 의 판정(analyzer.yield_exceedances)을 읽는다 — 다시 셈하지 않는다
    ex = [{"pos_id": "F5_DOE_003", "face": "F5", "part_id": 2, "peak_stress": 32.0, "yield_stress": 25.0, "safety_factor": 25.0 / 32.0}]
    b = build("impact", _impact(yield_map={"2": 25.0}, exceed=ex))
    assert b["exceed"]["n_cases"] == 1 and b["exceed"]["case_keys"] == ["F5_DOE_003"]
    assert b["exceed"]["min_safety_factor"] == {"value": 25.0 / 32.0, "case_key": "F5_DOE_003", "part_id": 2}
    assert "Q-NO-LIMIT" not in {x["code"] for x in b["quality"]}
    # 옛 report.json(판정 키 없음) — 항복 표가 있어도 세지 않고 그 사유를 말한다
    b = build("impact", _impact(yield_map={"2": 25.0}))
    q = {x["code"]: x for x in b["quality"]}
    assert b["exceed"] is None and "옛 report.json" in q["Q-NO-LIMIT"]["message"]


def test_size_does_not_grow_with_runs():
    b = build("impact", _impact(n_pos=1144))
    md = render_md(b)
    assert len(md.encode("utf-8")) <= MD_LIMIT and len(b["worst_cases"]) == TOP_N
    assert len(json.dumps(b, ensure_ascii=False).encode("utf-8")) < 64 * 1024
    assert len(b["quality"][0]["case_keys"]) <= TOP_N and b["quality"][0].get("n_cases") is not None


def test_deterministic_and_markdown_has_the_essentials():
    r = _impact()
    a, b = build("impact", r), build("impact", r)
    assert a == b and render_md(a) == render_md(b)
    md = render_md(a)
    for s in ("F5_DOE_003", "Q-NO-IMPACT", "Q-SOLVER", "접촉 미발생 런 1/3", "사분위", "가속도"):
        assert s in md, s


def test_run_brief_link(tmp_path):
    r = _impact(run_root=str(tmp_path))
    rb = tmp_path / "R3" / "Output" / "report"
    rb.mkdir(parents=True)
    (rb / "report.brief.json").write_text("{}", encoding="utf-8")
    w = build("impact", r)["worst_cases"]
    assert w[0]["run_brief"] == str(rb / "report.brief.json") and w[1]["run_brief"] is None


def test_beside_writes_next_to_html_and_never_raises(tmp_path, capsys):
    jp, hp = tmp_path / "report.json", tmp_path / "impact_report.html"
    jp.write_text(json.dumps(_impact()), encoding="utf-8")
    hp.write_text("<html></html>", encoding="utf-8")
    out = beside("impact", jp, hp)
    # 캠페인 브리프는 <줄기>.campaign_brief.* — sphere 의 report.html 곁에서도 런 브리프 report.brief.json 과 이름이 겹치지 않게
    assert out == tmp_path / "impact_report.campaign_brief.json" and (tmp_path / "impact_report.campaign_brief.md").is_file()
    hp2 = tmp_path / "report.html"
    hp2.write_text("<html></html>", encoding="utf-8")
    assert beside("impact", jp, hp2) == tmp_path / "report.campaign_brief.json" and not (tmp_path / "report.brief.json").exists()
    b = json.loads(out.read_text(encoding="utf-8"))
    assert b["source"]["report"]["sha256"] == hashlib.sha256(jp.read_bytes()).hexdigest()
    jp.write_text("{깨진", encoding="utf-8")
    assert beside("impact", jp, hp) is None and "브리프" in capsys.readouterr().err


def test_key_carries_run_quality_and_visible_distribution():
    """최대값이 FAIL · 충격 안 보인 런에서 나왔으면 그 표시를 같이 싣고, 충격이 보인 런만의 분포를 따로 싣는다(노이즈가 중앙값을 끌지 않게)."""
    b = build("impact", _impact())
    k = b["key"]["von_mises"]
    assert (k["solver"], k["impact_visible"]) == ("PASS", True)
    r = _impact()
    r["solver_quality"]["F5_DOE_003"]["pass_fail"] = "FAIL"
    b = build("impact", r)
    assert b["key"]["von_mises"]["solver"] == "FAIL" and "잠정치" in render_md(b)
    dv = b["distribution_impact_visible"]["von_mises"]
    assert dv["n"] == 2 and dv["min"] == 22.0 and dv["max"] == 32.0        # F5_DOE_001 은 충격이 안 보였다
    assert build("impact", _impact(n_pos=1))["distribution_impact_visible"] is None


def test_impactor_part_is_not_device_response():
    """임팩터 파트(impactor.part_id)는 기기 응답 집계에서 뺀다 — 리포트 HTML 의 C3 규칙과 같다
    (실측 Test_Impact_A: 최대 σ_vm 과 최대 변위가 임팩터 자신 — 변위 4.905 mm = 4905 mm/s × 1 ms 자유 이동)."""
    r = _impact()
    r["impactor"]["part_id"] = 9
    r["results"] += [{"face": "F5", "pos_id": p["pos_id"], "x": p["x"], "y": p["y"], "part_id": 9,
                      "peak_g": 1e12, "peak_stress": 1e6, "peak_strain": 1.0, "peak_disp": 99.0}
                     for p in r["positions_by_face"]["F5"]]
    r["yield_exceedances"] = [{"pos_id": "F5_DOE_001", "face": "F5", "part_id": 9, "peak_stress": 1e6, "yield_stress": 1.0,
                               "safety_factor": 1e-6}]
    r["sim_params"]["yield_stress_by_part"] = {"9": 1.0}
    b = build("impact", r)
    assert b["key"]["von_mises"]["value"] == 32.0 and b["key"]["displacement"]["value"] == 0.30000000000000004
    assert b["distribution"]["von_mises"]["max"] == 32.0 and all(w["von_mises"]["part_id"] != 9 for w in b["worst_cases"])
    assert b["campaign"]["impactor"]["part_id"] == 9 and b["exceed"]["n_cases"] == 0
    assert "임팩터" in b["definitions"]["case"]


def test_markdown_flags_noise_rows_and_shared_tags_once():
    """a9 검토 — 노이즈 런이 절반을 넘으면 거르지 않은 분포 줄에 그 사실을 적고, 핵심 줄이 모두 같은 꼬리표면 절 머리에 한 번만."""
    r = _impact()
    for k in ("F5_DOE_002", "F5_DOE_003"):
        r["solver_quality"][k] = {"available": True, "pass_fail": "FAIL", "summary": {"impact_visible": True}, "flags": []}
    md = render_md(build("impact", r))
    assert "**핵심 넷 모두 해석 품질 FAIL 런의 값 — 잠정치**" in md and md.count("FAIL — 잠정치") == 0
    assert "충격 안 보인 1런 포함" not in md                     # 1/3 은 절반이 안 된다
    r["solver_quality"]["F5_DOE_002"]["summary"]["impact_visible"] = False
    md = render_md(build("impact", r))
    assert "σ_vm · 전체(충격 안 보인 2런 포함)" in md


def test_findings_fold_after_five():
    """a9 검토 — 같은 꼴 소견이 파트 수만큼 반복되면 다른 절을 밀어낸다. 마크다운엔 다섯까지, 나머지는 개수."""
    r = _impact()
    r["findings"] = [{"severity": "CRITICAL", "title": f"Part {i}: peak", "detail": "", "recommendation": "확인"} for i in range(12)]
    b = build("impact", r)
    md = render_md(b)
    assert b["n_findings"] == 12 and md.count("[CRITICAL] Part") == 5 and "외 7건" in md


def test_limits_follow_the_yields_actually_used():
    """--yield-stress 덮어쓰기면 재료 카드 표(sim_params)는 비어 있다 — 한계 유무는 report.json 의 yield_stress_used(판정에 쓴 값)로 본다."""
    ex = [{"pos_id": "F5_DOE_003", "face": "F5", "part_id": 2, "peak_stress": 32.0, "yield_stress": 25.0, "safety_factor": 25.0 / 32.0}]
    r = _impact(exceed=ex)
    r["yield_stress_used"] = {"1": 25.0, "2": 25.0}
    b = build("impact", r)
    assert b["exceed"]["n_cases"] == 1 and "Q-NO-LIMIT" not in {x["code"] for x in b["quality"]}
    assert b["exceed"]["limit_source"] == "yield_stress_used"


def test_no_plastic_from_report_json():
    """impact report.json 의 part_plasticity(탄성 파트) · strain_negative 로 Q-NO-PLASTIC — 그 파트의 ε_p 는 이미 null 이다."""
    r = _impact()
    for x in r["results"]:
        if x["part_id"] == 1:
            x["peak_strain"] = None                                  # 적재기가 탄성 파트의 ε_p 를 뺐다
    r["part_plasticity"] = {"1": False, "2": True}
    r["strain_negative"] = [["F5_DOE_003", 2]]
    b = build("impact", r)
    q = {x["code"]: x for x in b["quality"]}
    assert "탄성" in q["Q-NO-PLASTIC"]["message"] and "1" in q["Q-NO-PLASTIC"]["message"] and "음수 1쌍" in q["Q-NO-PLASTIC"]["message"]
    old = _impact()                                                   # 옛 report.json — 키가 없으면 말하지 않는다
    assert "Q-NO-PLASTIC" not in {x["code"] for x in build("impact", old)["quality"]}
