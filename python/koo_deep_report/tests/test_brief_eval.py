# 브리프 평가(P6 첫 단계) — 원장에서 뽑은 골든 질문 · 채점 판정 다섯 · 브리프만 읽는 답안기의 덮음을 보는 시험
"""사용자 결정(12-12): 질문 세트 · 채점기 먼저, LLM 은 갈아 끼우는 자리. 정답은 원장(result.json)에서 기계로 뽑는다.
원장에 없는 검출기 산출(단위 · 해석 품질 판정)은 브리프 run 에서 가져오고 truth_from 「brief」 로 표시한다(덮음에서 따로 센다).
"""
import json

from koo_deep_report import brief_eval
from koo_deep_report.__main__ import _aggregate
from koo_deep_report.brief import build as build_brief
from koo_deep_report.core.d3plot_reader import _parse_series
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


def _series(pid, quantity, hi, lo=0.0, t_peak=1.0):
    return _parse_series({"part_id": pid, "quantity": quantity, "unit": "", "num_points": 2, "global_max": hi, "global_min": lo,
                          "time_of_max": t_peak, "data": [{"time": 0.0, "max": lo, "min": lo, "avg": 0.0},
                                                          {"time": 1.0, "max": hi, "min": lo, "avg": hi / 2}]})


def _folder(tmp_path):
    """deep 산출 폴더 꼴 — result.json(원장) · report.brief.json"""
    case = tmp_path / "case"
    case.mkdir()
    (case / "deck.k").write_text(DECK, encoding="utf-8")
    (case / "d3plot").write_bytes(b"")
    strain = [_series(1, "eff_plastic_strain", 5.67, -13.6), _series(2, "eff_plastic_strain", 0.27, 0.0),
              _series(3, "eff_plastic_strain", 0.4, -0.2), _series(4, "eff_plastic_strain", 0.0, 0.0)]
    stress = [_series(p, "von_mises", 100.0 * p, t_peak=0.1 * p) for p in (1, 2, 3, 4)]
    dr = D3plotResult(metadata={"num_states": 2, "end_time": 1.0, "analyzed_parts": [1, 2, 3, 4]},
                      stress=stress, strain=strain, acceleration=[], motion={}, output_dir=tmp_path)
    si = SimInfo(path=case, d3plot=case / "d3plot", tier=1, normal_termination=True, termination_source="glstat")
    res = _aggregate(si, dr, None, 0.0, "case")
    out = tmp_path / "out"
    out.mkdir()
    (out / "result.json").write_text(json.dumps(res.to_compare_dict(), ensure_ascii=False), encoding="utf-8")
    (out / "report.brief.json").write_text(json.dumps(build_brief(res), ensure_ascii=False, allow_nan=False), encoding="utf-8")
    return out


def test_questions_come_from_the_ledger(tmp_path):
    out = _folder(tmp_path)
    q = brief_eval.questions(out)
    led = json.loads((out / "result.json").read_text(encoding="utf-8"))
    assert q["format"] == "koo.eval_questions" and q["target"]["ledger"]["file"] == "result.json"
    by = {}
    for x in q["questions"]:
        by.setdefault(x["type"], []).append(x)
    assert by["max_vm_value"][0]["answer"]["value"] == led["summary"]["peak_stress_global"] == 400.0
    assert by["max_vm_part"][0]["answer"]["value"] == 4
    # 탄성 파트 1 의 ε_p 는 정답이 「없음」 — 값을 대면 지어낸 답
    eps = {x["part_id"]: x["answer"]["value"] for x in by["part_eps"]}
    assert eps[1] is None and eps[2] == 0.27
    assert by["termination"][0]["answer"]["value"] is True and by["n_states"][0]["answer"]["value"] == 2
    # 원장에 없는 단위는 브리프 run 에서 — 표시한다
    assert all(x.get("truth_from", "ledger") in ("ledger", "brief") for x in q["questions"])
    assert len({x["id"] for x in q["questions"]}) == len(q["questions"]) and 10 <= len(q["questions"]) <= 30
    assert brief_eval.questions(out) == q                                          # 결정적


def test_prompt_has_no_answers(tmp_path):
    q = brief_eval.questions(_folder(tmp_path))
    p = brief_eval.prompt(q)
    assert p["format"] == "koo.eval_prompt" and len(p["questions"]) == len(q["questions"])
    assert not any("answer" in x or "check" in x for x in p["questions"])
    assert "null" in p["instructions"]


def test_oracle_reading_only_the_brief_answers_everything(tmp_path):
    """브리프 + 질의 도구만으로 답이 다 나오면 덮음 100 % — 작은 덱은 브리프가 원장을 다 싣는다."""
    out = _folder(tmp_path)
    q = brief_eval.questions(out)
    a = brief_eval.oracle(q, out)
    s = brief_eval.score(q, a)
    assert s["accuracy"] == 1.0 and s["hallucinated"] == 0 and s["abstained"] == 0, [x for x in s["per_question"] if x["verdict"] != "correct"]


def test_score_verdicts():
    q = {"format": "koo.eval_questions", "questions": [
        {"id": "Q01", "type": "part_vm_value", "answer": {"value": 400.0, "unit": "MPa"}, "check": {"kind": "number", "rel_tol": 0.005}},
        {"id": "Q02", "type": "part_vm_value", "answer": {"value": 400.0, "unit": "MPa"}, "check": {"kind": "number", "rel_tol": 0.005}},
        {"id": "Q03", "type": "part_eps", "answer": {"value": None, "unit": "-"}, "check": {"kind": "number", "rel_tol": 0.005}},
        {"id": "Q04", "type": "part_eps", "answer": {"value": 0.27, "unit": "-"}, "check": {"kind": "number", "rel_tol": 0.005}},
        {"id": "Q05", "type": "part_vm_value", "answer": {"value": 400.0, "unit": "MPa"}, "check": {"kind": "number", "rel_tol": 0.005}},
        {"id": "Q06", "type": "max_vm_part", "answer": {"value": 4}, "check": {"kind": "int"}},
        {"id": "Q07", "type": "solver_verdict", "answer": {"value": "FAIL"}, "check": {"kind": "enum"}},
        {"id": "Q08", "type": "termination", "answer": {"value": True}, "check": {"kind": "bool"}}]}
    a = {"format": "koo.eval_answers", "answers": {
        "Q01": {"value": 401.5, "unit": "MPa"},          # 0.375 % — 맞음
        "Q02": {"value": 420.0, "unit": "MPa"},          # 5 % — 틀림
        "Q03": {"value": 5.67, "unit": "-"},             # 정답이 없음인데 값 — 지어낸 답
        "Q04": {"value": None},                          # 값이 있는데 없다고 — 모른다
        "Q05": {"value": 400.0, "unit": "Pa"},           # 단위가 다르다
        "Q06": {"value": "4"},
        "Q07": {"value": "fail"},
        "Q08": {"value": "true"}}}
    s = brief_eval.score(q, a)
    v = {x["id"]: x["verdict"] for x in s["per_question"]}
    assert v == {"Q01": "correct", "Q02": "wrong", "Q03": "hallucinated", "Q04": "abstained", "Q05": "unit_mismatch",
                 "Q06": "correct", "Q07": "correct", "Q08": "correct"}
    assert (s["n"], s["correct"], s["hallucinated"], s["abstained"]) == (8, 4, 1, 1)
    assert s["hallucination_rate"] == 1.0 and s["numeric"] == {"n": 4, "correct": 1}
    # 답이 빠진 문항은 모른다로 센다
    assert brief_eval.score(q, {"answers": {}})["abstained"] == 7


def test_cli_roundtrip(tmp_path, capsys):
    out = _folder(tmp_path)
    qf, pf, af = tmp_path / "q.json", tmp_path / "p.json", tmp_path / "a.json"
    assert brief_eval.main(["questions", str(out), "-o", str(qf)]) == 0
    assert brief_eval.main(["prompt", str(qf), "-o", str(pf)]) == 0
    assert brief_eval.main(["oracle", str(qf), str(out), "-o", str(af)]) == 0
    capsys.readouterr()
    assert brief_eval.main(["score", str(qf), str(af)]) == 0
    s = json.loads(capsys.readouterr().out)
    assert s["accuracy"] == 1.0
    assert "answer" not in json.loads(pf.read_text(encoding="utf-8"))["questions"][0]


# ---- 캠페인(impact · sphere · federate) — 원장은 report.json · 비교 dict, 답안기는 캠페인 브리프만 읽는다 ----
def _impact_report():
    """impact report.json 꼴 — 위치 셋 · 파트 둘 + 임팩터(파트 9). 임팩터 응력이 가장 크지만 기기 응답이 아니라 뺀다"""
    rows = []
    for i, pos in enumerate(("P1", "P2", "P3")):
        rows += [{"pos_id": pos, "face": "F5", "x": 10.0 * i, "y": 0.0, "part_id": 1, "peak_stress": 100.0 + 50 * i, "peak_g": 1e6 * (3 - i),
                  "peak_strain": None, "peak_disp": 0.1},
                 {"pos_id": pos, "face": "F5", "x": 10.0 * i, "y": 0.0, "part_id": 2, "peak_stress": 80.0, "peak_g": 5e5,
                  "peak_strain": None, "peak_disp": 0.2},
                 {"pos_id": pos, "face": "F5", "x": 10.0 * i, "y": 0.0, "part_id": 9, "peak_stress": 9999.0, "peak_g": 1e9,
                  "peak_strain": None, "peak_disp": 5.0}]
    sq = {"P1": {"available": True, "pass_fail": "PASS", "summary": {"impact_visible": True}},
          "P2": {"available": True, "pass_fail": "FAIL", "summary": {"impact_visible": True}},
          "P3": {"available": True, "pass_fail": "PASS", "summary": {"impact_visible": False}}}
    return {"project_name": "T", "results": rows, "positions_by_face": {"F5": [{"pos_id": p, "x": 0.0, "y": 0.0} for p in ("P1", "P2", "P3")]},
            "parts": [{"part_id": 1, "name": "A"}, {"part_id": 2, "name": "B"}], "impactor": {"type": "Sphere", "part_id": 9, "radius": 8.0},
            "solver_quality": sq, "sim_params": {"units": "ton-mm-s"}, "yield_stress_used": {"1": 120.0},
            "yield_exceedances": [{"pos_id": "P2", "part_id": 1, "peak_stress": 150.0, "yield_stress": 120.0, "safety_factor": 0.8},
                                  {"pos_id": "P3", "part_id": 1, "peak_stress": 200.0, "yield_stress": 120.0, "safety_factor": 0.6},
                                  {"pos_id": "P1", "part_id": 9, "peak_stress": 9999.0, "yield_stress": 120.0, "safety_factor": 0.01}],
            "findings": [], "load_issues": []}


def test_impact_campaign_questions_and_oracle(tmp_path):
    from koo_deep_report.brief_campaign import beside
    r = tmp_path / "report.json"
    r.write_text(json.dumps(_impact_report()), encoding="utf-8")
    bp = beside("impact", r)
    q = brief_eval.questions(r, brief=bp)
    assert q["target"]["kind"] == "impact"
    by = {x["type"]: x for x in q["questions"]}
    assert by["c_max_vm_value"]["answer"]["value"] == 200.0 and by["c_max_vm_case"]["answer"]["value"] == "P3"   # 임팩터(9999)를 뺐다
    assert by["c_n_exceed"]["answer"]["value"] == 2 and by["c_n_no_impact"]["answer"]["value"] == 1
    assert by["c_n_solver_fail"]["answer"]["value"] == 1 and by["c_impactor_part"]["answer"]["value"] == 9
    assert by["c_max_eps_value"]["answer"]["value"] is None
    s = brief_eval.score(q, brief_eval.oracle(q, bp))
    assert s["accuracy"] == 1.0, [x for x in s["per_question"] if x["verdict"] != "correct"]


def test_campaign_without_limits_has_no_exceed_count(tmp_path):
    """항복 한계가 없으면 「넘은 런 수」 는 0 이 아니라 없음 — 판정하지 않았다"""
    d = _impact_report()
    d["yield_stress_used"], d["yield_exceedances"] = {}, []
    r = tmp_path / "report.json"
    r.write_text(json.dumps(d), encoding="utf-8")
    q = brief_eval.questions(r)
    assert next(x for x in q["questions"] if x["type"] == "c_n_exceed")["answer"]["value"] is None


def test_federate_campaign_questions_and_oracle(tmp_path):
    import pytest
    pytest.importorskip("koo_federate_report.compare")
    from koo_deep_report.brief_campaign import beside
    cmp_ = {"kind": "impact", "baseline_idx": 0, "metric": "g", "g_divisor": 9810.0, "unit_labels": {"acc": "mm/s²"},
            "revisions": [{"index": 0, "label": "A", "is_baseline": True, "project": "A", "n_cells": 2, "n_parts": 1, "unmatched_parts": []},
                          {"index": 1, "label": "B 판 2", "is_baseline": False, "project": "B", "n_cells": 2, "n_parts": 1, "unmatched_parts": []}],
            "cells": [], "parts": [], "kpi": {"metric": "g", "metric_label": "peak acc", "n_cells": 2, "n_comparable": 1, "n_gated": 1,
                                              "true_peak_per_rev": [98100.0, 78480.0], "true_peak_cell": ["C1", "C1"],
                                              "true_peak_delta_pct": [0.0, -20.0], "worst_per_rev": [98100.0, 78480.0]},
            "behavior_transitions": {"per_rev": [{"label": "A", "entries": [], "n_changed": 0}, {"label": "B", "entries": [], "n_changed": 0}],
                                     "n_changed_cells": 0}, "findings_diff": [], "coverage": {}, "provenance": [],
            "warnings": [{"code": "duplicate_input", "severity": "ERROR", "message": "같은 입력"}]}
    j, h = tmp_path / "fed.json", tmp_path / "fed.html"
    j.write_text(json.dumps(cmp_), encoding="utf-8")
    h.write_text("<html></html>", encoding="utf-8")
    bp = beside("federate", j, h)
    q = brief_eval.questions(j, brief=bp)
    by = {}
    for x in q["questions"]:
        by.setdefault(x["type"], []).append(x)
    assert q["target"]["kind"] == "federate" and by["f_baseline"][0]["answer"]["value"] == "A"    # 이름표에 공백(「B 판 2」)이 있어도 찾는다
    assert [x["answer"]["value"] for x in by["f_true_peak"]] == [10.0, 8.0]          # HTML 처럼 G(÷ 9810)
    assert by["f_delta_pct"][0]["answer"]["value"] == -20.0 and by["f_engine_error"][0]["answer"]["value"] is True
    s = brief_eval.score(q, brief_eval.oracle(q, bp))
    assert s["accuracy"] == 1.0, [x for x in s["per_question"] if x["verdict"] != "correct"]


def test_mdcheck_finds_answers_in_markdown(tmp_path):
    """LLM 이 흔히 읽는 것은 md 다(8 KB — 표 행을 줄인다). md 에 정답 값이 실려 있는지 — 수치는 md 표기(유효 여섯 자리)로 찾는다.
    정답이 없음인 문항 · 예 아니오 문항은 뺀다(찾을 값이 없다)."""
    from koo_deep_report.brief import render_md
    out = _folder(tmp_path)
    b = json.loads((out / "report.brief.json").read_text(encoding="utf-8"))
    (out / "report.brief.md").write_text(render_md(b), encoding="utf-8")
    q = brief_eval.questions(out)
    m = brief_eval.mdcheck(q, (out / "report.brief.md").read_text(encoding="utf-8"))
    assert m["n"] == sum(1 for x in q["questions"] if x["answer"]["value"] is not None and x["check"]["kind"] != "bool")
    assert m["present"] == m["n"], [r for r in m["rows"] if not r["present"]]
    assert brief_eval.mdcheck(q, "# 빈 md\n")["present"] == 0


def test_unjudged_verdict_is_null_not_unknown():
    """해석 품질을 판정하지 못한 런(UNKNOWN)의 정답은 null — md 는 「판정하지 못했다」 로 적고 질문도 「판정하지 못했으면 null」 이다.
    실폴더(airbag, 12-12)에서 정답 UNKNOWN 과 질문 문장이 엇갈렸다. 판정 칸의 UNKNOWN · 모름 같은 답은 null 로 읽는다."""
    q = {"questions": [{"id": "Q01", "type": "solver_verdict", "answer": {"value": None}, "check": {"kind": "enum"}},
                       {"id": "Q02", "type": "solver_verdict", "answer": {"value": "FAIL"}, "check": {"kind": "enum"}}]}
    s = brief_eval.score(q, {"answers": {"Q01": {"value": "UNKNOWN"}, "Q02": {"value": "모름"}}})
    assert [x["verdict"] for x in s["per_question"]] == ["correct", "abstained"]


# ---- 사내 LLM(OpenAI 호환 /v1/chat/completions) 실행기 — 가짜 서버로 ----
def _fake_llm(reply_text, status=200):
    """한 번 받은 요청을 기억하고 정해 둔 답을 돌려주는 OpenAI 호환 가짜 서버 — (주소, 받은 요청 목록, 닫기)"""
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer
    seen = []

    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append({"path": self.path, "auth": self.headers.get("Authorization"), "body": body})
            out = json.dumps({"choices": [{"message": {"role": "assistant", "content": reply_text}}],
                              "usage": {"prompt_tokens": 100, "completion_tokens": 20}}).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{srv.server_port}/v1", seen, srv.shutdown


def test_ask_sends_brief_and_questions_and_parses_json(tmp_path, monkeypatch):
    from koo_deep_report.brief import render_md
    out = _folder(tmp_path)
    md = render_md(json.loads((out / "report.brief.json").read_text(encoding="utf-8")))
    (out / "report.brief.md").write_text(md, encoding="utf-8")
    q = brief_eval.questions(out)
    ids = [x["id"] for x in q["questions"]]
    reply = "```json\n" + json.dumps({"answers": {ids[0]: {"value": 400.0, "unit": "MPa"}, ids[2]: {"value": None}}}) + "\n```"
    url, seen, stop = _fake_llm(reply)
    monkeypatch.setenv("KOO_TEST_LLM_TOKEN", "secret-token")
    try:
        a = brief_eval.ask(q, out / "report.brief.md", base_url=url, model="in-house-7b", api_key_env="KOO_TEST_LLM_TOKEN")
    finally:
        stop()
    req = seen[0]
    assert req["path"] == "/v1/chat/completions" and req["auth"] == "Bearer secret-token"
    assert req["body"]["model"] == "in-house-7b" and req["body"]["temperature"] == 0
    text = json.dumps(req["body"]["messages"], ensure_ascii=False)
    assert md.splitlines()[0] in text and all(i in text for i in ids) and "null" in text
    assert '"answer"' not in text and "rel_tol" not in text                     # 질문의 정답 칸 · 채점 규칙은 보내지 않는다(브리프만 근거)
    assert a["format"] == "koo.eval_answers" and a["answers"][ids[0]] == {"value": 400.0, "unit": "MPa"}
    assert a["llm"]["model"] == "in-house-7b" and "secret-token" not in json.dumps(a)                        # 토큰은 남기지 않는다
    s = brief_eval.score(q, a)
    assert s["correct"] >= 1 and s["abstained"] >= 1                                                         # 답하지 않은 문항은 모른다


def test_ask_reports_server_failure(tmp_path):
    out = _folder(tmp_path)
    (out / "report.brief.md").write_text("# 브리프\n", encoding="utf-8")
    q = brief_eval.questions(out)
    url, _, stop = _fake_llm("not json", status=500)
    try:
        import pytest
        with pytest.raises(brief_eval.LlmError):
            brief_eval.ask(q, out / "report.brief.md", base_url=url, model="m")
    finally:
        stop()
    url, _, stop = _fake_llm("JSON 이 아닌 답")
    try:
        a = brief_eval.ask(q, out / "report.brief.md", base_url=url, model="m")
    finally:
        stop()
    assert a["answers"] == {} and "JSON" in a["llm"]["parse_error"]                                          # 못 읽은 답은 전부 모른다로 채점된다
