# ask · score 가 비유한 답(NaN · 무한대 · 1e999)을 엄격한 JSON 으로 쓰고, 다시 읽어도 누락 · 정답으로 바뀌지 않는지 보는 회귀(C22-D3b)
"""실제 결함(12-22): 파이썬 json 은 따옴표 없는 NaN · Infinity · 1e999 를 비유한 실수로 읽는데 출력은 allow_nan=False 라 명령이 죽었다.
null 로 바꾸면 「모른다」(정답이 없음인 문항에서는 맞음)로 뒤바뀌므로, 비유한 수는 이름 글자("NaN" · "Infinity" · "-Infinity")로 남긴다."""
import io
import json

import pytest

from koo_deep_report import brief_eval

TOKENS = {"NaN": "NaN", "Infinity": "Infinity", "-Infinity": "-Infinity", "1e999": "Infinity", "-1e999": "-Infinity"}


def _strict(text):
    """엄격한 JSON 으로 읽는다 — 파이썬이 더 받아 주는 NaN · Infinity 가 나오면 오류"""
    def no(tok):
        raise AssertionError(f"엄격한 JSON 이 아니다 — {tok}")
    return json.loads(text, parse_constant=no)


QUESTIONS = {"format": "koo.eval_questions", "questions": [
    {"id": "Q01", "type": "t", "text": "실수", "answer": {"value": 400.0, "unit": "MPa"}, "check": {"kind": "number", "rel_tol": 0.005}},
    {"id": "Q02", "type": "t", "text": "정수", "answer": {"value": 24}, "check": {"kind": "int"}},
    {"id": "Q03", "type": "t", "text": "없음", "answer": {"value": None}, "check": {"kind": "number", "rel_tol": 0.005}},
    {"id": "Q04", "type": "t", "text": "정상", "answer": {"value": 0.5}, "check": {"kind": "number", "rel_tol": 0.005}}]}
WANT = {"Q01": "wrong", "Q02": "wrong", "Q03": "hallucinated", "Q04": "correct"}


def _reply(tok):
    return '{"answers": {"Q01": {"value": %s, "unit": "MPa"}, "Q02": {"value": %s}, "Q03": {"value": %s}, "Q04": {"value": 0.5}}}' % (tok, tok, tok)


def _score_cli(q, a, capsys):
    assert brief_eval.main(["score", str(q), str(a)]) == 0
    return _strict(capsys.readouterr().out)


@pytest.fixture
def qfile(tmp_path):
    p = tmp_path / "q.json"
    p.write_text(json.dumps(QUESTIONS, ensure_ascii=False), encoding="utf-8")
    return p


@pytest.mark.parametrize("tok, name", TOKENS.items())
def test_score_writes_strict_json_and_survives_a_second_read(tmp_path, capsys, qfile, tok, name):
    a = tmp_path / "a.json"
    a.write_text(_reply(tok), encoding="utf-8")
    s = _score_cli(qfile, a, capsys)
    assert {r["id"]: r["verdict"] for r in s["per_question"]} == WANT
    assert (s["correct"], s["wrong"], s["hallucinated"], s["abstained"]) == (1, 2, 1, 0)
    got = {r["id"]: r["got"] for r in s["per_question"]}
    assert got["Q01"] == {"value": name, "unit": "MPa"} and got["Q04"] == {"value": 0.5}      # 정상값은 수 그대로
    again = tmp_path / "again.json"                                                            # 채점 결과에 남은 답으로 다시 채점
    again.write_text(json.dumps({"answers": got}, allow_nan=False), encoding="utf-8")
    assert {r["id"]: r["verdict"] for r in _score_cli(qfile, again, capsys)["per_question"]} == WANT


@pytest.mark.parametrize("tok, name", TOKENS.items())
def test_ask_writes_strict_json_and_score_reads_it(tmp_path, capsys, monkeypatch, qfile, tok, name):
    raw = "답입니다.\n```json\n" + _reply(tok) + "\n```"
    body = json.dumps({"choices": [{"message": {"content": raw}}], "usage": {"prompt_tokens": 7}})[:-2] + ', "x": %s}}' % tok
    monkeypatch.setattr(brief_eval.urllib.request, "urlopen", lambda req, timeout=None: io.BytesIO(body.encode("utf-8")))
    (tmp_path / "b.md").write_text("# 브리프\n", encoding="utf-8")
    a = tmp_path / "a.json"
    assert brief_eval.main(["ask", str(qfile), str(tmp_path / "b.md"), "--base-url", "http://unused/v1", "--model", "m", "-o", str(a)]) == 0
    doc = _strict(a.read_text(encoding="utf-8"))
    assert doc["answers"]["Q01"] == {"value": name, "unit": "MPa"} and doc["answers"]["Q04"] == {"value": 0.5}
    assert doc["llm"]["raw"] == raw and doc["llm"]["usage"] == {"prompt_tokens": 7, "x": name}  # 받은 글은 원문 그대로
    assert {r["id"]: r["verdict"] for r in _score_cli(qfile, a, capsys)["per_question"]} == WANT


def test_nonfinite_truth_still_stops_the_output(tmp_path):
    """정답(질문 세트) 쪽 비유한 값은 원장 결함이다 — 글자로 덮지 않고 allow_nan=False 가 지금처럼 막는다"""
    q = tmp_path / "q.json"
    q.write_text('{"questions": [{"id": "Q01", "type": "t", "answer": {"value": NaN}, "check": {"kind": "number"}}]}', encoding="utf-8")
    (tmp_path / "a.json").write_text('{"answers": {"Q01": {"value": 1.0}}}', encoding="utf-8")
    with pytest.raises(ValueError):
        brief_eval.main(["score", str(q), str(tmp_path / "a.json")])
