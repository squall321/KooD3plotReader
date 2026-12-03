# deep 산출 폴더를 읽기만 하는 질의 창구(brief_query)가 브리프 · 원장 값을 그대로, 출처 · 품질 코드와 함께 돌려주는지 보는 시험
"""계획 P5 — AI 가 산출 폴더를 다 읽지 않고 묻게 하는 읽기 전용 CLI. 규칙:
  - 값은 report.brief.json · analysis_result.json 그대로다(질의가 값을 만들지 않는다).
  - 응답마다 출처(파일 · sha256)와 관련 품질 코드를 싣는다.
  - 원장이 브리프 뒤에 바뀌었으면 알린다.
"""
import json

from koo_deep_report.brief import write_for_result
from koo_deep_report.brief_query import main

from test_brief import _result


def _ledger(n=500, spike=333):
    data = [{"time": i / 1000, "max": 10.0 + (900.0 if i == spike else 0.0), "min": -1.0, "avg": 1.0} for i in range(n)]
    return {"metadata": {}, "stress_history": [
        {"part_id": 3, "quantity": "von_mises", "unit": "deck_units", "num_points": n, "global_max": 910.0,
         "global_min": -1.0, "time_of_max": data[spike]["time"], "data": data}],
        "strain_history": [], "min_principal_history": [
        {"part_id": 3, "quantity": "min_principal", "unit": "MPa", "num_points": 3, "global_max": 0.0,
         "global_min": -50.0, "time_of_max": 0.0,
         "data": [{"time": 0.0, "max": 0.0, "min": 0.0}, {"time": 1.0, "max": 0.0, "min": -50.0}, {"time": 2.0, "max": 0.0, "min": -5.0}]}]}


def _folder(tmp_path, name="A", scale=1.0):
    d = tmp_path / name
    d.mkdir()
    (d / "analysis_result.json").write_text(json.dumps(_ledger()), encoding="utf-8")
    res = _result()
    for p in res.parts.values():
        if p.peak_stress is not None:
            p.peak_stress *= scale
            p.safety_factor = p.safety_factor / scale if p.safety_factor is not None else None
    write_for_result(res, d)
    return d


def _ask(capsys, *argv):
    rc = main([str(a) for a in argv])
    out = json.loads(capsys.readouterr().out)
    return rc, out


def test_parts_and_part_carry_values_source_and_quality(tmp_path, capsys):
    d = _folder(tmp_path)
    brief = json.loads((d / "report.brief.json").read_text(encoding="utf-8"))
    rc, out = _ask(capsys, "parts", d)
    assert rc == 0 and [r["part_id"] for r in out["answer"]] == [p["part_id"] for p in brief["parts"]]
    assert out["answer"][0]["von_mises"] == brief["parts"][0]["peak"]["von_mises"]["value"]
    assert out["source"][0]["file"].endswith("report.brief.json") and len(out["source"][0]["sha256"]) == 64
    rc, out = _ask(capsys, "part", d, 2)
    assert rc == 0 and out["answer"]["part_id"] == 2 and out["answer"]["peak"]["von_mises"]["value"] is None
    assert any(q["code"] == "Q-UNMEASURED" and q["part_id"] == 2 for q in out["quality"])
    assert all(q["part_id"] in (2, None) for q in out["quality"])


def test_series_from_ledger_keeps_peak(tmp_path, capsys):
    d = _folder(tmp_path)
    rc, out = _ask(capsys, "series", d, 3, "--points", 24)
    a = out["answer"]
    assert rc == 0 and a["quantity"] == "von_mises" and a["stat"] == "max" and a["n_source"] == 500
    assert len(a["t"]) <= 26 and 910.0 in a["v"] and a["t"][a["v"].index(910.0)] == 0.333
    assert a["unit"] == "MPa" and a["ledger_unit"] == "deck_units"      # 단위는 브리프가 검출한 것, 원장 라벨은 따로
    assert any(s["file"].endswith("analysis_result.json") for s in out["source"]) and "warning" not in out
    rc, out = _ask(capsys, "series", d, 3, "--quantity", "min_principal")
    assert rc == 0 and out["answer"]["stat"] == "min" and min(out["answer"]["v"]) == -50.0


def test_unknown_part_or_quantity_is_an_error_not_a_zero(tmp_path, capsys):
    d = _folder(tmp_path)
    rc, out = _ask(capsys, "series", d, 3, "--quantity", "plastic_strain")
    assert rc == 2 and "error" in out and "answer" not in out
    rc, out = _ask(capsys, "part", d, 99)
    assert rc == 2 and "error" in out


def test_stale_ledger_is_warned(tmp_path, capsys):
    d = _folder(tmp_path)
    led = json.loads((d / "analysis_result.json").read_text(encoding="utf-8"))
    led["stress_history"][0]["global_max"] = 1.0
    (d / "analysis_result.json").write_text(json.dumps(led), encoding="utf-8")
    rc, out = _ask(capsys, "series", d, 3)
    assert rc == 0 and "브리프 뒤에 바뀌었다" in out["warning"]


def test_events_compare_and_worst(tmp_path, capsys):
    a, b = _folder(tmp_path, "A"), _folder(tmp_path, "B", scale=2.0)
    brief = json.loads((a / "report.brief.json").read_text(encoding="utf-8"))
    rc, out = _ask(capsys, "events", a)
    assert rc == 0 and out["answer"] == brief["events"]
    rc, out = _ask(capsys, "compare", a, b)
    row = next(r for r in out["answer"]["parts"] if r["part_id"] == 3)
    assert rc == 0 and row["von_mises"] == {"a": 300.0, "b": 600.0, "diff": 300.0}
    assert len(out["source"]) == 2
    rc, out = _ask(capsys, "worst", a, b, "--by", "von_mises")
    assert rc == 0 and out["answer"][0]["folder"].endswith("B") and out["answer"][0]["value"] == 600.0
    rc, out = _ask(capsys, "worst", a, b, "--by", "safety_factor")
    assert out["answer"][0]["folder"].endswith("B") and out["answer"][0]["value"] < out["answer"][1]["value"]


def test_show_returns_the_markdown(tmp_path, capsys):
    d = _folder(tmp_path)
    rc, out = _ask(capsys, "show", d)
    assert rc == 0 and out["answer"]["markdown"] == (d / "report.brief.md").read_text(encoding="utf-8")


def test_campaign_brief_is_refused(tmp_path, capsys):
    """런 브리프(koo.brief)가 아니면 거절 — 캠페인 브리프를 런 브리프로 읽지 않는다."""
    d = tmp_path / "C"
    d.mkdir()
    (d / "report.brief.json").write_text(json.dumps({"format": "koo.campaign_brief", "format_version": 1}), encoding="utf-8")
    rc, out = _ask(capsys, "parts", d)
    assert rc == 2 and "캠페인" in out["error"]
