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
