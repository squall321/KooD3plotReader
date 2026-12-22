# 채점기가 NaN · 무한대 답을 유한한 정답의 수치 답으로 받지 않는지 보는 단위 회귀(C22-D3)
"""실제 결함(12-22): NaN 은 어떤 비교도 거짓이라 「허용 오차를 넘었나」 가 거짓이 되어 맞음으로 채점됐고,
정수 문항은 int(inf) · int(nan) 에서 예외로 채점이 통째로 멈췄다. LLM 답은 문자열 · JSON 수(파이썬 json 은 NaN · Infinity 도 읽는다) 둘 다로 온다."""
import json

import pytest

from koo_deep_report import brief_eval

NONFINITE = ["NaN", "nan", "-nan", "Infinity", "-Infinity", "inf", "1e999", float("nan"), float("inf"), float("-inf"),
             json.loads("NaN"), json.loads("-Infinity"), 10 ** 400]


def _one(kind, expected, got):
    check = {"kind": kind, **({"rel_tol": brief_eval.REL_TOL} if kind == "number" else {})}
    q = {"questions": [{"id": "Q01", "type": "t", "answer": {"value": expected}, "check": check}]}
    return brief_eval.score(q, {"answers": {"Q01": {"value": got}}})


@pytest.mark.parametrize("got", NONFINITE, ids=lambda v: str(v)[:12])
@pytest.mark.parametrize("kind, expected", [("number", 400.0), ("number", 0.0), ("int", 24), ("int", 0)])
def test_nonfinite_answer_to_a_finite_truth_is_wrong(kind, expected, got):
    s = _one(kind, expected, got)
    assert s["per_question"][0]["verdict"] == "wrong" and s["correct"] == 0


@pytest.mark.parametrize("kind, expected, got, verdict", [
    ("number", 400.0, 401.5, "correct"), ("number", 400.0, "401.5", "correct"), ("number", 1641.88, "1,641.88", "correct"),
    ("number", 400.0, 420.0, "wrong"), ("number", 0.0, 0, "correct"), ("number", 3.2e-05, "3.2e-05", "correct"),
    ("number", 400.0, True, "wrong"), ("number", 400.0, "모르겠다", "wrong"), ("number", 400.0, None, "abstained"),
    ("int", 24, 24, "correct"), ("int", 24, "24", "correct"), ("int", 24, 24.0, "correct"), ("int", 24, 24.5, "wrong"),
    ("int", 24, None, "abstained")])
def test_ordinary_answers_keep_their_verdict(kind, expected, got, verdict):
    assert _one(kind, expected, got)["per_question"][0]["verdict"] == verdict


@pytest.mark.parametrize("got", ["NaN", float("inf")], ids=str)
def test_missing_policy_is_unchanged(got):
    """정답이 없음인 문항에 null 아닌 답을 대면 지어낸 답 — NaN · 무한대도 지금까지와 같다(결측 정책은 그대로)"""
    assert _one("number", None, got)["per_question"][0]["verdict"] == "hallucinated"
    assert _one("number", None, None)["per_question"][0]["verdict"] == "correct"
