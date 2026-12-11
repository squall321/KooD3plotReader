# federate 캠페인 브리프 — 엔진 비교 dict 에서 리비전별 최악 · 셀 Δ · 파트 · 거동 · 소견 변화 · 품질 코드를 고르는지 보는 시험
"""계획 docs/ai_readable_results_2026-11/plan.md P4 의 federate 어댑터(koo_deep_report.brief_campaign._federate).

- 비교 dict(compare.build_comparison)가 정본 — 브리프는 고르기 · 개수만 더한다. 셀 Δ 요약은 리포트 HTML 요약과 같은 규칙.
- HTML 이 비교 dict 를 통째로 품는다 — JSON(--json)이 없으면 출처는 HTML 의 sha256.
- 쓰기: cd python/koo_federate_report && PYTHONPATH=../koo_deep_report python3 -m pytest tests/test_brief_federate.py
"""
from __future__ import annotations

import json

import pytest

pytest.importorskip("koo_deep_report.brief_campaign")

from koo_deep_report.brief import MD_LIMIT  # noqa: E402
from koo_deep_report.brief_campaign import TOP_N, beside, build, render_md  # noqa: E402

from koo_federate_report.adapters.sphere import to_bundle as sphere_bundle  # noqa: E402
from koo_federate_report.compare import build_comparison  # noqa: E402
from koo_federate_report.config import Options  # noqa: E402
from koo_federate_report.matching import build_matching  # noqa: E402
from koo_federate_report.resample import align  # noqa: E402

from .helpers import make_impact_bundle, minimal_sphere_sidecar  # noqa: E402

PARTS = {1: "Display", 2: "PCB"}
#: 셀별 리비전 배율 — P1 개선, P2 RevB 악화, P3 같음, P4 는 RevB 에서 미판정, P5 는 RevC 에서 거동이 바뀐다
SCALE = {"P1": (1.0, 0.8, 0.6), "P2": (1.0, 1.1, 1.3), "P3": (1.0, 1.0, 1.0), "P4": (1.0, 0.9, 0.9), "P5": (1.0, 1.0, 0.95)}


def _bundles():
    out = []
    for i, label in enumerate(("RevA", "RevB", "RevC")):
        specs, pv = [], {}
        for j, (key, sc) in enumerate(SCALE.items()):
            g = 1000.0 * (1 + 0.1 * j) * sc[i]
            ok = not (key == "P4" and i == 1)
            beh = "rebound" if (key == "P5" and i == 2) else "bounce"
            specs.append((key, 10.0 * j, 0.0, "F5", g, ok, beh))
            pv[(key, "Display")] = {"g": g, "s": g / 10.0, "e": None, "d": None}
            pv[(key, "PCB")] = {"g": g * (0.5 if key != "P2" else 0.9), "s": g / 12.0, "e": None, "d": None}
        findings = [{"severity": "CRITICAL", "title": "Display 파트 소성변형 한계 초과"}]
        if i:
            findings.append({"severity": "WARNING", "title": f"P2: statistical outlier ({label})"})
        out.append(make_impact_bundle(label, specs, PARTS, part_values=pv, findings=findings))
    return out


def _compare(bundles, kind="impact", metric="g"):
    o = Options()
    m = build_matching(bundles, {}, o)
    a = align(bundles, 0, kind, o.resample)
    return build_comparison(bundles, 0, kind, m, a, o, metric=metric)


def test_head_and_per_revision_true_peak():
    c = _compare(_bundles())
    b = build("federate", c)
    h = b["campaign"]
    assert b["format"] == "koo.campaign_brief" and b["producer"]["kind"] == "federate" and h["kind"] == "federate"
    assert h["data_kind"] == "impact" and h["baseline"] == "RevA" and h["n_revisions"] == 3 and h["metric"] == "g"
    # 가속도 비교는 리포트 HTML 처럼 G 로(÷ g_divisor) — mm/s² 덱이면 9810
    assert h["unit"] == "G" and h["g_divisor"] == 9810.0
    assert [r["label"] for r in h["revisions"]] == ["RevA", "RevB", "RevC"] and h["revisions"][0]["is_baseline"]
    assert h["grid"]["n_cells"] == 5 and h["grid"]["n_gated"] == c["kpi"]["n_gated"] == 1
    kpi = c["kpi"]
    for i, p in enumerate(b["key"]["per_revision"]):
        assert p["true_peak"]["value"] == pytest.approx(kpi["true_peak_per_rev"][i] / 9810.0)
        assert p["true_peak"]["cell"] == kpi["true_peak_cell"][i]
        assert p["true_peak"]["delta_pct"] == kpi["true_peak_delta_pct"][i]


def test_true_peak_on_gated_cell_is_marked():
    """참피크가 미판정 셀(충격 안 보임 · 해석 FAIL)에서 나왔으면 표시한다.
    실측(12-11): Test_Impact_A 두 판 비교는 25셀 전부 미판정인데 참피크 151762 G 가 아무 표시 없이 핵심 표에 찍혔다."""
    bundles = [make_impact_bundle(lab, [("Q1", 0.0, 0.0, "F5", 100.0 * sc, True, "bounce"),
                                        ("Q2", 10.0, 0.0, "F5", 500.0 * sc, ok, "bounce")], PARTS)
               for lab, sc, ok in (("A", 1.0, True), ("B", 0.9, False))]
    b = build("federate", _compare(bundles))
    per = b["key"]["per_revision"]
    assert [p["true_peak"]["cell"] for p in per] == ["Q2", "Q2"] and [p["true_peak"]["cell_gated"] for p in per] == [True, True]
    assert "Q2 (미판정 셀)" in render_md(b)
    assert all(p["true_peak"]["cell_gated"] is False for p in build("federate", _compare(_bundles()))["key"]["per_revision"])


def test_cells_delta_follows_report_summary_rule():
    """개선(< 0) · 악화(> 0) · 같음 셀 수, 중앙 = 정렬한 값의 n//2 번째 — 리포트 HTML 요약 문장과 같은 숫자."""
    c = _compare(_bundles())
    b = build("federate", c)
    for d, i in zip(b["cells_delta"], (1, 2)):
        vals = sorted(x["delta_pct"][i] for x in c["cells"] if isinstance(x["delta_pct"][i], (int, float)))
        assert d["label"] == c["revisions"][i]["label"] and d["n_judged"] == len(vals) == 4      # P4 는 미판정
        assert (d["n_improved"], d["n_worsened"], d["n_same"]) == (sum(v < 0 for v in vals), sum(v > 0 for v in vals), sum(v == 0 for v in vals))
        assert d["median_pct"] == vals[len(vals) // 2] and d["min_pct"] == vals[0] and d["max_pct"] == vals[-1]


def test_worsened_cells_and_parts():
    c = _compare(_bundles())
    b = build("federate", c)
    w = b["worsened_cells"]
    assert [x["key"] for x in w] == ["P2"] and b["n_worsened_cells"] == 1                    # 기준보다 나빠진 셀만
    assert w[0]["delta_pct"] == c["cells"][1]["delta_pct"] and w[0]["values"][2] == pytest.approx(c["cells"][1]["per_rev"][2]["value"] / 9810.0)
    # 파트는 기준 순위(1 = 가장 나쁨) 순, 값 · Δ% 는 엔진 그대로(값만 G)
    ranks = {p["canonical"]: p["rank"][0] for p in c["parts"]}
    assert [p["canonical"] for p in b["parts"]] == sorted(ranks, key=ranks.get)
    eng = {p["canonical"]: p for p in c["parts"]}
    for p in b["parts"]:
        assert p["delta_pct"] == eng[p["canonical"]]["delta_pct"] and p["worst_cell"] == eng[p["canonical"]]["worst_cell"]
    worse = [p["canonical"] for p in c["parts"] if any((d or 0) > 0 for d in p["delta_pct"][1:])]
    assert sorted(p["canonical"] for p in b["parts_worsened"]) == sorted(worse) and b["n_parts_worsened"] == len(worse)
    pc = {x["label"]: x for x in b["part_counts"]}
    assert set(pc) == {"RevB", "RevC"}
    for x, i in ((pc["RevB"], 1), (pc["RevC"], 2)):
        ds = [p["delta_pct"][i] for p in c["parts"]]
        assert x["n_worsened"] == sum(1 for d in ds if d is not None and d > 0)
        assert x["n_unjudged"] == sum(1 for d in ds if d is None)


def test_behavior_findings_and_quality():
    c = _compare(_bundles())
    b = build("federate", c)
    beh = b["behavior"]
    assert beh["n_changed_cells"] == 1 and [r["label"] for r in beh["per_rev"]] == ["RevB", "RevC"]
    assert beh["per_rev"][1]["transitions"] == [{"from": "bounce", "to": "rebound", "count": 1, "cells": ["P5"]}]
    fd = {x["label"]: x for x in b["findings_diff"]}
    assert set(fd) == {"RevB", "RevC"} and fd["RevB"]["n_new"] == 1 and fd["RevB"]["new"][0]["severity"] == "WARNING"
    q = {x["code"]: x for x in b["quality"]}
    # 미판정 셀 — 개수 · 셀 키 · 사유(엔진 gate_reason)
    assert q["Q-GATED"]["n_cases"] == 1 and q["Q-GATED"]["case_keys"] == ["P4"] and "gated by fixture" in q["Q-GATED"]["message"]
    # 엔진 경고는 하나도 잃지 않는다 — 원 코드는 cause, 문장은 엔진 문장 그대로
    causes = [x["cause"] for x in b["quality"] if "cause" in x]
    assert causes == [w["code"] for w in c["warnings"]] and "behavior_transition" in causes
    bt = next(x for x in b["quality"] if x.get("cause") == "behavior_transition")
    assert bt["code"] == "Q-COMPARE" and bt["severity"] == "WARN"


def test_legacy_and_unit_warnings_map_to_shared_codes():
    """엔진 경고 중 뜻이 같은 것은 공용 코드로 — legacy_strain → Q-LEGACY, unit_unlabeled → Q-UNIT."""
    old = minimal_sphere_sidecar()
    del old["tool_builds"], old["unit_labels"]
    bundles = [sphere_bundle(old, path="/x/a.json", label="Old"), sphere_bundle(minimal_sphere_sidecar(), path="/x/b.json", label="New")]
    b = build("federate", _compare(bundles, kind="sphere", metric="s"))
    by = {x.get("cause"): x["code"] for x in b["quality"]}
    assert by["legacy_strain"] == "Q-LEGACY" and by["unit_unlabeled"] == "Q-UNIT"
    # 기준(Old)에 단위 라벨이 없다 — 단위를 지어내지 않는다(그래서 unit_unlabeled 도 났다)
    assert b["campaign"]["data_kind"] == "sphere" and b["campaign"]["unit"] == "단위 미상" and b["campaign"]["g_divisor"] is None
    assert "roll" in b["definitions"]["cell"] or "방향" in b["definitions"]["cell"]
    md = render_md(b)
    assert "단위 미상(라벨 없음" in md and "단위 단위" not in md


def test_engine_errors_lead_the_markdown(tmp_path):
    """엔진 ERROR(여기서는 같은 파일 두 번 — 전 셀 Δ 0)는 핵심 표보다 먼저 굵게 — Δ 0 을 결과로 읽지 않게."""
    side = tmp_path / "a.json"
    side.write_text(json.dumps(minimal_sphere_sidecar()), encoding="utf-8")
    bundles = [sphere_bundle(minimal_sphere_sidecar(), path=str(side), label="A"),
               sphere_bundle(minimal_sphere_sidecar(), path=str(side), label="B")]
    md = render_md(build("federate", _compare(bundles, kind="sphere")))
    assert md.index("엔진 오류 경고 1건(duplicate_input)") < md.index("## 핵심")
    assert "엔진 오류 경고" not in render_md(build("federate", _compare(_bundles())))


def test_markdown_size_does_not_grow_with_cells():
    """1,144 셀 × 3 리비전 × 파트 40 — md 는 MD_LIMIT 안, 표는 TOP_N 까지."""
    bundles = []
    parts = {k: f"PART_{k}" for k in range(1, 41)}
    for i, label in enumerate(("A", "B", "C")):
        specs, pv = [], {}
        for j in range(1144):
            g = 1000.0 + j + (37 * j % 101) * (i - 1)
            specs.append((f"P{j:04d}", float(j % 40), float(j // 40), "F5", g, True, "bounce"))
            for k, name in parts.items():
                pv[(f"P{j:04d}", name)] = {"g": g * k / 40.0, "s": None, "e": None, "d": None}
        bundles.append(make_impact_bundle(label, specs, parts, part_values=pv))
    b = build("federate", _compare(bundles))
    md = render_md(b)
    assert len(md.encode("utf-8")) <= MD_LIMIT
    assert len(b["worsened_cells"]) == TOP_N and len(b["parts"]) == TOP_N
    for s in ("federate", "기준", "참피크", "셀 Δ", "악화한 셀", "파트", "품질 표지", "정의"):
        assert s in md, s


def test_beside_without_json_needs_report(tmp_path):
    """beside 에 JSON 경로가 없고 dict 도 없으면 실패를 말하고 None — 도구는 죽지 않는다."""
    html = tmp_path / "x.html"
    html.write_text("<html></html>", encoding="utf-8")
    assert beside("federate", None, html) is None
