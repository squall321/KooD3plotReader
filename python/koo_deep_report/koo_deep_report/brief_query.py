# deep 산출 폴더의 브리프 · 원장을 읽기만 하는 질의 창구(계획 P5) — 작은 JSON + 출처 sha256 + 품질 코드
"""AI(또는 MCP 도구)가 산출 폴더를 다 읽지 않고 묻게 한다. 값은 report.brief.json · analysis_result.json 그대로다.

쓰기: python3 -m koo_deep_report.brief_query <명령> ...
  show <폴더>                                       브리프 마크다운
  parts <폴더>                                      파트 표(응력 순)
  part <폴더> <파트>                                그 파트 전체 + 품질 코드
  series <폴더> <파트> [--quantity Q] [--points N]  원장 이력을 피크를 지켜 N 점 안팎으로
  events <폴더>                                     사건(시각 순)
  compare <A> <B>                                   같은 파트의 값 차이 · 품질 코드 차이
  worst <폴더…> --by 지표                           폴더마다 가장 나쁜 파트, 나쁜 순
응답 {"command", "answer", "source": [{file, sha256}], "quality"} — 실패는 {"command", "error"} 와 종료 코드 2.
없는 값은 None 이거나 오류다(0 으로 채우지 않는다).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .brief import SERIES_POINTS, _num, _sha256

#: series 물리량 → (원장 키, 상태마다 쓰는 쪽)
HISTORIES = {"von_mises": ("stress_history", "max"), "plastic_strain": ("strain_history", "max"),
             "max_principal": ("max_principal_history", "max"), "min_principal": ("min_principal_history", "min"),
             "vm_strain": ("vm_strain_history", "max"),
             "max_principal_strain": ("max_principal_strain_history", "max"),
             "min_principal_strain": ("min_principal_strain_history", "min"),
             "acceleration": ("acceleration_history", "max")}
#: worst · compare 지표 → (브리프 파트에서 꺼내기, 작을수록 나쁜가)
METRICS = {"von_mises": (lambda p: p["peak"]["von_mises"]["value"], False),
           "plastic_strain": (lambda p: p["peak"]["plastic_strain"]["value"], False),
           "displacement": (lambda p: p["peak"]["displacement"]["value"], False),
           "safety_factor": (lambda p: p["limits"]["safety_factor"], True)}


class QueryError(Exception):
    pass


def _unit(quantity: str, units: dict) -> str:
    """브리프가 검출한 단위계로 — 원장 라벨(deck_units 등)은 ledger_unit 으로 따로 싣는다"""
    if quantity == "acceleration":
        return f"{units['length']}/{units['time']}²" if units.get("length") not in (None, "덱 단위") else "덱 단위"
    return "-" if "strain" in quantity else units.get("stress", "덱 단위")


def _brief(folder) -> tuple[dict, dict]:
    p = Path(folder) / "report.brief.json"
    if not p.is_file():
        raise QueryError(f"브리프가 없다 — {p}")
    b = json.loads(p.read_text(encoding="utf-8"))
    if b.get("format") != "koo.brief":
        raise QueryError(f"런 브리프(koo.brief)가 아니다 — {b.get('format')!r}" + (" (캠페인 브리프는 <줄기>.campaign_brief.json)"
                                                                            if b.get("format") == "koo.campaign_brief" else ""))
    return b, {"file": str(p), "sha256": _sha256(p)}


def _part(b: dict, pid: int) -> dict:
    p = next((x for x in b["parts"] if x["part_id"] == pid), None)
    if p is None:
        raise QueryError(f"파트 {pid} 가 브리프에 없다")
    return p


def _quality(b: dict, pid: int | None) -> list[dict]:
    """런 전체 표지 + 그 파트 표지 — 여러 파트를 묶은 표지(part_ids)는 그 파트가 들어 있을 때만"""
    return [q for q in b["quality"]
            if q["part_id"] == pid or (q["part_id"] is None and (pid is None or pid in (q.get("part_ids") or [pid])))]


def show(folder) -> dict:
    b, src = _brief(folder)
    md = Path(folder) / "report.brief.md"
    return {"answer": {"markdown": md.read_text(encoding="utf-8") if md.is_file() else None},
            "source": [src], "quality": b["quality"]}


def parts(folder) -> dict:
    b, src = _brief(folder)
    rows = [{"part_id": p["part_id"], "name": p["name"], "von_mises": p["peak"]["von_mises"]["value"],
             "time": p["peak"]["von_mises"].get("time"), "safety_factor": p["limits"]["safety_factor"],
             "plastic_strain": p["peak"]["plastic_strain"]["value"], "displacement": p["peak"]["displacement"]["value"]}
            for p in b["parts"]]
    return {"answer": rows, "units": b["run"]["units"], "source": [src], "quality": b["quality"]}


def part(folder, pid: int) -> dict:
    b, src = _brief(folder)
    return {"answer": _part(b, pid), "units": b["run"]["units"], "source": [src], "quality": _quality(b, pid)}


def series(folder, pid: int, quantity: str = "von_mises", points: int = SERIES_POINTS) -> dict:
    import numpy as np
    from .figures.charts import _extreme_indices
    b, src = _brief(folder)
    key, side = HISTORIES[quantity]
    lp = Path(folder) / "analysis_result.json"
    if not lp.is_file():
        raise QueryError(f"원장이 없다 — {lp}")
    h = next((x for x in json.loads(lp.read_text(encoding="utf-8")).get(key) or [] if x.get("part_id") == pid), None)
    if h is None:
        raise QueryError(f"원장에 파트 {pid} 의 {quantity} 이력이 없다 — 값이 없다(0 이 아니다)")
    data = [d for d in h.get("data") or [] if isinstance(d, dict)]
    pts = [(d["time"], d[side]) for d in data if _num(d.get("time")) and _num(d.get(side))]
    if not pts:
        raise QueryError(f"파트 {pid} 의 {quantity} 이력에 값 있는 점이 없다")
    t, v = (np.array(c, dtype=float) for c in zip(*pts))
    idx = _extreme_indices(len(v), v, max(4, points))
    lsrc = {"file": str(lp), "sha256": _sha256(lp)}
    out = {"answer": {"part_id": pid, "quantity": quantity, "stat": side, "unit": _unit(quantity, b["run"]["units"]),
                      "ledger_unit": h.get("unit", ""),
                      "t": [float(t[i]) for i in idx], "v": [float(v[i]) for i in idx], "n_source": len(data),
                      "global": {"max": h.get("global_max"), "min": h.get("global_min"), "time_of_max": h.get("time_of_max")}},
           "source": [src, lsrc], "quality": _quality(b, pid)}
    if (b.get("source") or {}).get("analysis_result", {}).get("sha256") not in (None, lsrc["sha256"]):
        out["warning"] = "원장이 브리프 뒤에 바뀌었다 — 브리프 값과 원장 값이 다를 수 있다(브리프를 다시 만들 것)"
    return out


def events(folder) -> dict:
    b, src = _brief(folder)
    return {"answer": b["events"], "source": [src], "quality": _quality(b, None)}


def compare(a, b_) -> dict:
    ba, sa = _brief(a)
    bb, sb = _brief(b_)
    pb = {p["part_id"]: p for p in bb["parts"]}
    rows = []
    for p in ba["parts"]:
        q = pb.get(p["part_id"])
        if q is None:
            continue
        row = {"part_id": p["part_id"], "name": p["name"]}
        for k, (get, _) in METRICS.items():
            x, y = get(p), get(q)
            row[k] = {"a": x, "b": y, "diff": y - x if x is not None and y is not None else None}
        rows.append(row)
    ids_a = {p["part_id"] for p in ba["parts"]}
    run = {k: {"a": ba["run"].get(k), "b": bb["run"].get(k)} for k in ("t_end", "num_states", "termination", "analyzer_commit")}
    return {"answer": {"run": run, "parts": rows, "only_a": sorted(ids_a - set(pb)), "only_b": sorted(set(pb) - ids_a)},
            "units": {"a": ba["run"]["units"], "b": bb["run"]["units"]}, "source": [sa, sb],
            "quality": {"a": sorted({q["code"] for q in ba["quality"]}), "b": sorted({q["code"] for q in bb["quality"]})}}


def worst(folders, by: str) -> dict:
    get, low = METRICS[by]
    rows, srcs = [], []
    for f in folders:
        b, s = _brief(f)
        srcs.append(s)
        cands = [(get(p), p) for p in b["parts"] if get(p) is not None]
        if not cands:
            rows.append({"folder": str(f), "label": b["run"]["label"], "part_id": None, "value": None,
                         "reason": f"{by} 값이 있는 파트가 없다"})
            continue
        v, p = (min if low else max)(cands, key=lambda c: c[0])
        rows.append({"folder": str(f), "label": b["run"]["label"], "part_id": p["part_id"], "name": p["name"], "value": v,
                     "quality": sorted({q["code"] for q in _quality(b, p["part_id"])})})
    rows.sort(key=lambda r: (r["value"] is None, 0.0 if r["value"] is None else (r["value"] if low else -r["value"])))
    return {"answer": rows, "by": by, "source": srcs, "quality": []}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="koo_brief", description="deep 산출 폴더 질의(읽기 전용)")
    sub = ap.add_subparsers(dest="command", required=True)
    for name in ("show", "parts", "events"):
        sub.add_parser(name).add_argument("folder")
    sp = sub.add_parser("part")
    sp.add_argument("folder")
    sp.add_argument("part_id", type=int)
    sp = sub.add_parser("series")
    sp.add_argument("folder")
    sp.add_argument("part_id", type=int)
    sp.add_argument("--quantity", default="von_mises", choices=sorted(HISTORIES))
    sp.add_argument("--points", type=int, default=SERIES_POINTS)
    sp = sub.add_parser("compare")
    sp.add_argument("a")
    sp.add_argument("b")
    sp = sub.add_parser("worst")
    sp.add_argument("folders", nargs="+")
    sp.add_argument("--by", default="von_mises", choices=sorted(METRICS))
    a = ap.parse_args(argv)
    try:
        if a.command == "part":
            out = part(a.folder, a.part_id)
        elif a.command == "series":
            out = series(a.folder, a.part_id, a.quantity, a.points)
        elif a.command == "compare":
            out = compare(a.a, a.b)
        elif a.command == "worst":
            out = worst(a.folders, a.by)
        else:
            out = {"show": show, "parts": parts, "events": events}[a.command](a.folder)
        rc = 0
    except QueryError as e:
        out, rc = {"error": str(e)}, 2
    print(json.dumps({"command": a.command, **out}, ensure_ascii=False, indent=1, allow_nan=False))
    return rc


if __name__ == "__main__":
    sys.exit(main())
