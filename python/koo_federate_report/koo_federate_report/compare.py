# 리비전 비교 엔진 — Δ/winner/trend/spread + 파트추이 + behavior 전이 + findings diff
"""비교 엔진.

반환값은 순수 dict(FederatedComparison) 이며, 이것이 HTML 보고서가 소비하는
**payload 계약**이다. 계약 키는 아래 build_comparison() 마지막 return 참조.

정직성 규칙 (계획서 §2)
  - 절대 임계값을 발명하지 않는다. 개선/악화는 Δ 부호와 크기만 쓴다.
  - trust_gate: 한 리비전이라도 신뢰 불가면 그 셀의 Δ/trend/spread/winner 는 None
    이고 gate_reason 이 붙는다 (오염된 Δ 를 개선/악화로 오독하는 것을 차단).
  - 단위계/스키마 불일치는 조용히 넘기지 않는다 (error 또는 구조화된 warning).
"""
from __future__ import annotations

import hashlib
import math
import re
from statistics import median, pstdev

from .models import (METRIC_KEYS, METRIC_UNIT_AXIS, METRIC_LABELS,
                     METRIC_COMPRESSIVE, severity)
from .tiers import build_tier_plan


class CompareError(Exception):
    """비교 자체가 성립하지 않는 경우 (단위계/스키마 불일치 등)."""


#: 알려진 단위 → SI 환산 계수 (unit_policy: convert 에서만 사용)
_TO_SI = {
    "acc": {"m/s²": 1.0, "m/s^2": 1.0, "mm/s²": 1e-3, "mm/s^2": 1e-3,
            "g": 9.80665, "G": 9.80665, "MG": 9.80665e6},
    "stress": {"Pa": 1.0, "kPa": 1e3, "MPa": 1e6, "GPa": 1e9},
    "disp": {"m": 1.0, "mm": 1e-3, "cm": 1e-2},
    "vel": {"m/s": 1.0, "mm/s": 1e-3},
    "energy": {"J": 1.0, "mJ": 1e-3, "kJ": 1e3},
}


# --------------------------------------------------------------------------
# 수치 유틸
# --------------------------------------------------------------------------
def _slope(values: list):
    """리비전 순번(x=0,1,2,…)에 대한 최소제곱 기울기."""
    n = len(values)
    if n < 2:
        return None
    xm = (n - 1) / 2.0
    ym = sum(values) / n
    num = sum((i - xm) * (v - ym) for i, v in enumerate(values))
    den = sum((i - xm) ** 2 for i in range(n))
    return num / den if den else None


def _spread(values: list) -> dict:
    lo, hi = min(values), max(values)
    mean = sum(values) / len(values)
    sd = pstdev(values) if len(values) > 1 else 0.0
    return {
        "min": lo,
        "max": hi,
        "range": hi - lo,
        "cv": (sd / abs(mean)) if mean else None,
        "stdev": sd,
    }


def _pct(new, base):
    if base in (None, 0) or new is None:
        return None
    return (new - base) / abs(base) * 100.0


def _pct_m(new, base, metric):
    """지표의 방향을 아는 Δ%. 압축측은 '더 음수 = 악화' 라 부호를 뒤집어 계산한다.

    그냥 _pct 를 쓰면 σ3 -350 → -500(43% 더 심한 압축)이 -42.9%, 즉 화면에서
    '개선' 으로 읽힌다. 결론이 통째로 뒤집히는 자리다.
    """
    return _pct(severity(new, metric), severity(base, metric))


#: cell.category 가 비어 있는 셀의 표시 이름 (버리지 않고 정직하게 한 칸으로 모은다)
UNCATEGORIZED = "(미지정)"


def _geometry_archetypes() -> list:
    """직육면체 낙하의 26개 기준 방향 — 면 6 / 모서리 12 / 꼭짓점 8.

    성분이 0 이 아닌 개수가 곧 분류다 (1=면, 2=모서리, 3=꼭짓점).
    """
    out = []
    for sx in (-1, 0, 1):
        for sy in (-1, 0, 1):
            for sz in (-1, 0, 1):
                nz = sum(1 for s in (sx, sy, sz) if s)
                if nz == 0:
                    continue
                n = math.sqrt(float(nz))
                out.append(((sx / n, sy / n, sz / n),
                            {1: "면(face)", 2: "모서리(edge)", 3: "꼭짓점(corner)"}[nz]))
    return out


_ARCHETYPES = _geometry_archetypes()


def _geometry_category(roll, pitch) -> str:
    """낙하 방향을 면/모서리/꼭짓점으로 분류 — 최근접 기준방향(Voronoi).

    resample._unit_vec 과 같은 규약(lat=roll, lon=pitch)을 쓴다.
    """
    lat = math.radians(roll or 0.0)
    lon = math.radians(pitch or 0.0)
    v = (math.cos(lat) * math.cos(lon), math.cos(lat) * math.sin(lon), math.sin(lat))
    best, best_dot = None, -2.0
    for av, name in _ARCHETYPES:
        dot = v[0] * av[0] + v[1] * av[1] + v[2] * av[2]
        if dot > best_dot:
            best, best_dot = name, dot
    return best or UNCATEGORIZED


def _category_summary(cells, baseline_idx, n_rev, metric) -> dict:
    """카테고리별 소계 — sphere 의 face/edge/corner, impact 의 face code.

    "코너 낙하만 나빠졌다" 같은 구조적 회귀를 한 눈에 잡는 뷰다.
    카테고리마다 리비전별 {n, worst, median, mean} 과 baseline 대비 Δ% 를 낸다.

    규칙
      - **미판정(gated) 셀은 제외**한다. 리비전마다 다른 셀 집합으로 집계하면
        소계 Δ 가 오염되기 때문이다 (파트 추이와 같은 규칙).
      - 카테고리가 1종 이하이면 빈 dict — 비교할 것이 없는 막대를 그리지 않는다
        (예: DOE 전체가 fibonacci 한 종류인 경우).
      - 절대 임계값은 쓰지 않는다. Δ% 의 부호와 크기만 보고한다.
    """
    buckets: dict = {}
    n_excluded = 0
    live = []
    for c in cells:
        if c["gated"]:
            n_excluded += 1
            continue
        live.append(c)
        buckets.setdefault(c["category"] or UNCATEGORIZED, []).append(c)

    # 보고서가 준 카테고리가 1종뿐이면(구면 DOE 는 전부 "fibonacci" — 격자
    # 생성 방식이지 기하 분류가 아니다) 낙하 방향에서 face/edge/corner 를
    # 파생한다. 임계값은 발명하지 않는다 — 26개 기준 방향(면6·모서리12·
    # 꼭짓점8) 중 각거리 최근접으로 배정할 뿐이라 경계는 Voronoi 로 정해진다.
    category_source = "report"
    if len(buckets) <= 1 and any(
        c.get("roll") is not None and c.get("pitch") is not None for c in live
    ):
        derived: dict = {}
        for c in live:
            derived.setdefault(_geometry_category(c.get("roll"), c.get("pitch")), []).append(c)
        if len(derived) > 1:
            buckets = derived
            category_source = "derived_geometry"

    if len(buckets) <= 1:
        return {}

    cats = []
    for name, group in buckets.items():
        per_rev = []
        for i in range(n_rev):
            vals = [
                c["per_rev"][i]["value"]
                for c in group
                if c["per_rev"][i]["value"] is not None
            ]
            per_rev.append(
                {
                    "n": len(vals),
                    # 압축측은 최솟값이 최악이다
                    "worst": (max(vals, key=lambda v: severity(v, metric))
                              if vals else None),
                    "median": float(median(vals)) if vals else None,
                    "mean": (sum(vals) / len(vals)) if vals else None,
                }
            )
        base_row = per_rev[baseline_idx] if baseline_idx < len(per_rev) else {}
        for row in per_rev:
            for stat in ("worst", "median", "mean"):
                row[f"{stat}_delta_pct"] = _pct_m(row[stat], base_row.get(stat), metric)
        cats.append(
            {
                "name": name,
                "n_cells": len(group),
                "cells": [c["key"] for c in group],
                "per_rev": per_rev,
            }
        )

    # baseline worst 내림차순 (값 없으면 뒤로), 동점은 이름순 — 결정적 정렬
    cats.sort(
        key=lambda ct: (
            -(
                severity(ct["per_rev"][baseline_idx]["worst"], metric)
                if baseline_idx < len(ct["per_rev"])
                and ct["per_rev"][baseline_idx]["worst"] is not None
                else float("-inf")
            ),
            ct["name"],
        )
    )
    return {
        "metric": metric,
        "metric_label": METRIC_LABELS[metric],
        "baseline_idx": baseline_idx,
        "n_categories": len(cats),
        "n_excluded_gated": n_excluded,
        "category_source": category_source,
        "categories": cats,
    }


# --------------------------------------------------------------------------
# 가드
# --------------------------------------------------------------------------
def _guard_schema(bundles):
    versions = [b.schema_version for b in bundles]
    if len(set(map(str, versions))) > 1:
        raise CompareError(
            "sidecar schema_version 이 리비전마다 다릅니다 — "
            + ", ".join(f"{b.label}={b.schema_version}" for b in bundles)
            + " (조용한 오비교를 막기 위해 중단합니다)"
        )
    return versions[0] if versions else None


def _unit_factors(bundles, baseline_idx, policy, warnings) -> list:
    """리비전별 {metric: 곱할 계수}. 불일치가 없으면 전부 1.0."""
    base_labels = bundles[baseline_idx].unit_labels or {}
    factors = [{k: 1.0 for k in METRIC_KEYS} for _ in bundles]
    mismatches = []

    for i, b in enumerate(bundles):
        if i == baseline_idx:
            continue
        labels = b.unit_labels or {}
        for mk in METRIC_KEYS:
            axis = METRIC_UNIT_AXIS[mk]
            lb, li = base_labels.get(axis), labels.get(axis)
            if not lb or not li or lb == li:
                continue
            mismatches.append((i, axis, li, lb))
            table = _TO_SI.get(axis) or {}
            if li in table and lb in table:
                factors[i][mk] = table[li] / table[lb]
            else:
                factors[i][mk] = 1.0
                warnings.append(
                    {
                        "code": "unit_unknown",
                        "severity": "ERROR",
                        "message": (
                            f"'{b.label}' 의 {axis} 단위 '{li}' 를 baseline '{lb}' 로 환산할 "
                            "방법이 없습니다 — 환산 없이 비교하므로 수치를 신뢰하지 마십시오"
                        ),
                    }
                )

    if mismatches:
        detail = "; ".join(
            f"{bundles[i].label}.{axis}='{li}' vs baseline '{lb}'"
            for i, axis, li, lb in mismatches
        )
        if policy == "error":
            raise CompareError(
                f"리비전 간 단위계가 다릅니다 — {detail}\n"
                "options.unit_policy: convert 로 환산하거나 sidecar 를 통일하십시오"
            )
        warnings.append(
            {
                "code": "unit_converted",
                "severity": "WARN",
                "message": f"단위계 불일치를 baseline 기준으로 환산했습니다 — {detail}",
            }
        )
    return factors


# --------------------------------------------------------------------------
# 본체
# --------------------------------------------------------------------------
def _file_digest(path: str) -> str | None:
    """입력 파일 바이트의 sha256 — 파일이 없으면(합성 경로) None"""
    try:
        h = hashlib.sha256()
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return None


def _guard_input_sanity(bundles, warnings) -> set:
    """입력 실수 방어 — 조용히 무의미한 보고서를 내지 않는다.

    ① 같은 sidecar 를 두 번 넣으면 Δ 가 전부 0 인 보고서가 나오는데, 경고가
       없으면 사용자는 실수를 모른다(경로/입력 digest 기준).
    ② YAML 순서(=리비전 축)와 생성 시각 순서가 어긋나면 추이(trend) 해석이
       뒤집힌다. 순서를 강제하지는 않고 사실만 알린다.
    """
    # ① 중복 입력 — 같은 경로, 또는 경로는 달라도 파일 바이트가 같은 입력(하드 링크 ·
    #    심볼릭 링크 · 복사본). 값 digest 는 쓰지 않는다 — 값이 비슷한 리비전(원본을
    #    복사·변형한 것)을 거짓 양성으로 잡는다. 바이트는 고친 복사본이면 달라 걸리지 않는다.
    #    실측(12-11): Test_006 의 6deg_radioss/report.json 이 LS-DYNA 판의 하드 링크였는데
    #    경로 문자열만 봐서 놓쳤다(전 셀 Δ 0 이 경고 없이 나왔다).
    seen = {}
    dup_pairs = set()
    for i, b in enumerate(bundles):
        path = (getattr(b, "path", None) or "").strip()
        if not path:
            continue
        key = _file_digest(path) or path
        if key in seen:
            dup_pairs.add((seen[key], i))
            first = bundles[seen[key]]
            same_path = (getattr(first, "path", None) or "").strip() == path
            warnings.append({
                "code": "duplicate_input",
                "severity": "ERROR",
                "message": (f"{first.label} 과 {b.label} 이 같은 입력입니다"
                            + ("" if same_path else " (경로는 다르지만 파일 바이트가 같다 — 하드 링크 · 심볼릭 링크 · 복사본)")
                            + " — Δ 가 0 으로 나오는 것은 개선이 아니라 중복 입력 때문입니다."),
            })
        else:
            seen[key] = i

    # ② 생성 시각 역순
    times = []
    for b in bundles:
        gu = (getattr(b, "provenance", None) or {}).get("generated_utc")
        times.append(str(gu) if gu else None)
    known = [(i, t) for i, t in enumerate(times) if t]
    if len(known) >= 2:
        ordered = all(known[k][1] <= known[k + 1][1] for k in range(len(known) - 1))
        if not ordered:
            warnings.append({
                "code": "revision_order",
                "severity": "INFO",
                "message": ("YAML 의 리비전 순서가 생성 시각 순서와 다릅니다 — "
                            "추이(TREND)는 YAML 순서를 시간 축으로 간주하므로 "
                            "의도한 순서인지 확인하십시오."),
            })

    # ③ 음수 지표 — g/s/e/d 는 전부 peak 크기값이라 음수가 될 수 없다.
    #    음수가 오면 상류 부호 처리 버그이고, Δ% 부호가 뒤집혀 읽힌다
    #    (-10 → -5 는 크기가 절반인데 "+50% 악화" 로 표시된다).
    #    σ3/ε3 는 압축측이라 음수가 정상이다 — 여기서 걸러 ERROR 를 올리지 않는다.
    for b in bundles:
        bad = {mk for c in b.cells for mk, v in (c.metrics or {}).items()
               if mk not in METRIC_COMPRESSIVE
               and isinstance(v, (int, float)) and v < 0}
        if bad:
            warnings.append({
                "code": "negative_metric",
                "severity": "ERROR",
                "message": (f"{b.label}: {'/'.join(sorted(bad))} 에 음수 값이 있습니다 "
                            "— peak 지표는 크기값이라 음수가 될 수 없습니다. "
                            "Δ% 의 부호가 뒤집혀 읽히므로 상류 보고서를 확인하십시오."),
            })


    # ④ 옛 빌드 sphere 산출 — 어댑터가 ε_p 를 비웠다(그 빌드의 ε_p 는 잘못 읽은 값). 비운 사실과
    #    까닭을 말한다. 다른 지표로 비교해도 낸다 — 옛 빌드는 ε_p 밖에도 2026-09 무결성 수선의 결함이 있다.
    old = [b.label for b in bundles if (getattr(b, "meta", None) or {}).get("legacy_strain")]
    if old:
        warnings.append({
            "code": "legacy_strain",
            "severity": "WARN",
            "message": (f"{', '.join(old)}: 옛 빌드 sphere 산출이다(peak_plastic_strain 별칭 또는 분석기 빌드 기록 "
                        "tool_builds 가 없다 — 2026-09 무결성 수선 전 빌드이거나 그 재생성본). 그 빌드의 ε_p(peak strain)는 "
                        "잘못 읽은 값이라 싣지 않았다(Test_006 에서 독립 해석과 여섯 자릿수 어긋남). 다른 지표도 다시 "
                        "후처리한 report.json 으로 확인하십시오."),
        })
    return dup_pairs


def _identical_value_pairs(bundles, cells, dup_pairs, warnings) -> None:
    """파일은 달라도 셀 값이 지표 전부 비트까지 같은 리비전 쌍 — 같은 해석이다(WARN).

    바이트 sha256(①)은 「같은 파일 두 번」 만 잡는다. a9 지적(12-12): Test_006/6deg_radioss 는 런 산출까지 LS-DYNA 판의
    하드 링크라 그 폴더로 리포트를 새로 만들면 바이트는 달라도 숫자는 LS-DYNA 그대로다. impact 페이로드에는 런 폴더
    이름이 없어 이름 대신 값으로 본다. 후처리만 다른 같은 해석의 비교(도구 판 · 옵션)는 정당한 쓰임이라 ERROR 가 아니다.
    이미 duplicate_input 이 난 쌍은 겹쳐 말하지 않는다.
    """
    n = len(bundles)
    for i in range(n):
        for j in range(i + 1, n):
            if (i, j) in dup_pairs:
                continue
            both = [c for c in cells
                    if any(v is not None for v in c["per_rev"][i]["values"].values())
                    and any(v is not None for v in c["per_rev"][j]["values"].values())]
            if both and all(c["per_rev"][i]["values"] == c["per_rev"][j]["values"] for c in both):
                warnings.append({
                    "code": "identical_values",
                    "severity": "WARN",
                    "message": (f"{bundles[i].label} 과 {bundles[j].label} 의 셀 값이 지표 전부 같습니다(값이 있는 {len(both)}셀) "
                                "— 같은 해석을 다시 넣었거나(하드 링크 · 복사본 · 같은 런 산출로 다시 만든 리포트) 후처리만 다른 "
                                "같은 해석입니다. Δ 0 은 설계 개선 · 악화가 없다는 뜻이 아닙니다."),
                })


def build_comparison(bundles, baseline_idx, kind, match, aligned, options, metric="g") -> dict:
    if metric not in METRIC_KEYS:
        raise CompareError(f"metric 은 {list(METRIC_KEYS)} 중 하나여야 합니다 — 현재 {metric!r}")

    warnings = list(match.warnings) + list(aligned.warnings)
    dup_pairs = _guard_input_sanity(bundles, warnings)
    schema_version = _guard_schema(bundles)
    factors = _unit_factors(bundles, baseline_idx, options.unit_policy, warnings)
    # 라벨이 없으면 _unit_factors 는 조용히 넘어간다 — 불일치가 없어서가 아니라
    # 볼 수가 없어서다. 그 사실을 말한다 (변형률은 무차원이라 빈 라벨이 정상).
    _axis = METRIC_UNIT_AXIS[metric]
    if _axis != "strain":
        _nolabel = [b.label for b in bundles if not (b.unit_labels or {}).get(_axis)]
        if _nolabel:
            warnings.append({
                "code": "unit_unlabeled",
                "severity": "WARN",
                "message": (
                    f"{', '.join(_nolabel)} 의 {_axis} 단위 라벨이 없습니다 — 리비전 간 "
                    "단위가 같은지 확인할 수 없어 환산 없이 비교합니다. 상류 보고서가 "
                    "단위를 싣도록 다시 생성하면 불일치를 자동으로 잡습니다."
                ),
            })
    n_rev = len(bundles)

    def scaled(sample, mk, rev_idx):
        v = sample.metrics.get(mk)
        return None if v is None else v * factors[rev_idx][mk]

    # ---- cells --------------------------------------------------------
    cells = []
    n_comparable = 0
    n_gated = 0
    for node in aligned.nodes:
        per_rev = []
        values = []
        trust_bad = []
        for i, s in enumerate(node.per_rev):
            v = scaled(s, metric, i)
            values.append(v)
            per_rev.append(
                {
                    "value": v,
                    "values": {mk: scaled(s, mk, i) for mk in METRIC_KEYS},
                    "trust": s.trust.as_dict(),
                    "source": s.source,
                    "measured": bool(s.measured),
                    "offset": s.offset,
                    "behavior": s.behavior,
                    "energy": dict(s.energy),
                    "cell_key": s.cell_key,
                }
            )
            if not s.trust.ok:
                trust_bad.append(f"{bundles[i].label}: {s.trust.reason}")

        complete = all(v is not None for v in values)
        gated = (not complete) or (options.trust_gate and bool(trust_bad))
        reasons = []
        if not complete:
            missing = [bundles[i].label for i, v in enumerate(values) if v is None]
            reasons.append("값 없음: " + ", ".join(missing))
        if options.trust_gate and trust_bad:
            reasons.extend(trust_bad)

        base_v = values[baseline_idx]
        if gated:
            delta = [None] * n_rev
            delta_pct = [None] * n_rev
            winner = None
            trend = None
            trend_abs = None
            spread = None
            n_gated += 1
        else:
            # Δ 는 '나쁨의 크기' 로 잰다. 압축측(σ3/ε3)은 값이 음수라 원래 차이를
            # 그대로 쓰면 더 심한 압축(-350 → -500)이 음수 Δ, 즉 개선으로 읽힌다.
            _sev = [severity(v, metric) for v in values]
            _sev_base = _sev[baseline_idx]
            delta = [v - _sev_base for v in _sev]
            delta_pct = [_pct(v, _sev_base) for v in _sev]
            # 압축측은 "가장 나쁜" 것이 최솟값이다 — severity 로 뒤집어 고른다.
            winner = max(range(n_rev), key=lambda i: _sev[i])
            trend_abs = _slope(_sev)
            trend = (trend_abs / abs(_sev_base)) if (trend_abs is not None and _sev_base) else None
            spread = _spread(values)
            n_comparable += 1

        energy_keys = ("ke_retention", "diss_pct", "max_penetration_depth")
        energy_per_rev = [
            {k: (s.energy.get(k) if s.energy else None) for k in energy_keys}
            for s in node.per_rev
        ]
        energy_delta = []
        for row in energy_per_rev:
            base_row = energy_per_rev[baseline_idx]
            energy_delta.append(
                {
                    k: (None if (row[k] is None or base_row[k] is None) else row[k] - base_row[k])
                    for k in energy_keys
                }
            )

        cells.append(
            {
                "key": node.key,
                "label": node.label,
                "x": node.x,
                "y": node.y,
                "roll": node.roll,
                "pitch": node.pitch,
                "yaw": node.yaw,
                "category": node.category,
                "per_rev": per_rev,
                "delta": delta,
                "delta_pct": delta_pct,
                "winner": winner,
                "trend": trend,
                "trend_abs": trend_abs,
                "spread": spread,
                "gated": gated,
                # HTML 계약 별칭: 긍정형 trust_ok (gated 의 반대). 리포트 레이어가
                # 셀 강등(점선/빗금)을 판단하는 단일 키.
                "trust_ok": not gated,
                "gate_reason": "; ".join(reasons) if reasons else None,
                "energy": {"per_rev": energy_per_rev, "delta": energy_delta},
            }
        )

    _identical_value_pairs(bundles, cells, dup_pairs, warnings)

    if aligned.nodes and n_comparable == 0:
        warnings.append(
            {
                "code": "no_comparable_cells",
                "severity": "ERROR",
                "message": (
                    f"모든 리비전에서 유효한 셀이 0개입니다 ({len(cells)}개 전부 미판정) — "
                    "Δ/추이 지도는 의미가 없습니다. behavior 전이 매트릭스로 판단하십시오"
                ),
            }
        )

    # ---- tier (프로파일 표시 힌트) / 카테고리 소계 ----------------------
    # tier 는 cells[] 를 줄이지 않는다 — 프로파일이 무엇을 그릴지의 힌트만 준다.
    plan = build_tier_plan(cells, baseline_idx, n_rev, metric)
    category_summary = _category_summary(cells, baseline_idx, n_rev, metric)

    # ---- 파트 추이 / rank bump -----------------------------------------
    parts = []
    for canonical in match.canonicals:
        names = match.per_rev.get(canonical, [None] * n_rev)
        worst = []
        used = []
        worst_cell = []       # 그 worst 가 어느 셀에서 나왔는지 (드릴다운 진입점)
        for i in range(n_rev):
            name = names[i]
            if name is None:
                worst.append(None)
                used.append(0)
                worst_cell.append(None)
                continue
            best_v, n_used, best_cell = None, 0, None
            for node, cell in zip(aligned.nodes, cells):
                # 미판정 셀은 모든 리비전에서 똑같이 뺀다 — 리비전마다 다른 셀 집합으로
                # 집계하면 파트 Δ 가 오염된다.
                if cell["gated"]:
                    continue
                s = node.per_rev[i]
                if s.cell_key is None:
                    continue
                raw = bundles[i].part_metric(s.cell_key, name, metric)
                if raw is None:
                    continue
                n_used += 1
                v = raw * factors[i][metric]
                # 압축측은 최솟값이 최악이다 (severity 로 방향을 맞춘다)
                if best_v is None or severity(v, metric) > severity(best_v, metric):
                    best_v = v
                    best_cell = cell["key"]
            worst.append(best_v)
            used.append(n_used)
            worst_cell.append(best_cell)
        # 빈 칸의 이유를 구분한다. 셋 다 "—" 로 나가면 데이터 유실로 오독된다.
        #   absent    — 이 리비전 산출물에 파트가 없다
        #   gated     — 파트는 있으나 비교 가능한(미판정이 아닌) 셀이 하나도 없다
        #   no_metric — 판정 가능한 셀은 있는데 이 지표가 한 번도 기록되지 않았다
        # 실측: 구면 23개 중 6개가 no_metric, impact 25위치 전량 미판정 시 gated.
        data_status = [
            "absent" if names[i] is None
            else ("ok" if used[i] else ("gated" if n_comparable == 0 else "no_metric"))
            for i in range(n_rev)
        ]
        parts.append(
            {
                "canonical": canonical,
                "source": match.source.get(canonical, "auto"),
                "names": names,
                "present": [nm is not None for nm in names],
                "worst": worst,
                "n_cells_used": used,
                "data_status": data_status,
                # "Display 가 나빠졌다" 에서 "어느 위치에서" 까지 답하게 하는 키.
                # 리비전마다 worst 셀이 다르면 그 자체가 신호다(취약점 이동).
                "worst_cell": worst_cell,
            }
        )

    # 실측률 0% — 격자의 모든 셀이 보간이라 지도/Δ 가 전부 합성값이다.
    # resample: idw 를 쓰면 커버리지 100% 라는 숫자가 나오지만 그 100% 는
    # '실측' 이 아니다. 설정 실수가 조용히 넘어가지 않게 못을 박는다.
    _meas = [(row or {}).get("measured_pct")
             for row in ((aligned.coverage or {}).get("per_rev") or [])]
    _meas_known = [m for m in _meas if isinstance(m, (int, float))]
    if _meas_known and max(_meas_known) <= 0.0:
        warnings.append({
            "code": "no_measured_cells",
            "severity": "WARN",
            "message": (
                "격자 셀의 실측 비율이 0% 입니다 — 모든 값이 보간(IDW)이라 "
                "지도와 Δ 는 합성값입니다. 보간은 피크를 깎으므로 격자 worst 를 "
                "헤드라인으로 읽지 마십시오(참피크 행 참조). "
                "resample: nearest 로 바꾸면 실측값만 쓰고 짝 없는 셀은 "
                "미판정으로 남습니다."
            ),
        })

    _no_metric = [p["canonical"] for p in parts
                  if any(s == "no_metric" for s in p["data_status"])
                  and all(s != "ok" for s in p["data_status"])]
    if _no_metric:
        warnings.append({
            "code": "parts_without_metric",
            "severity": "INFO",
            "message": (
                f"파트 {len(_no_metric)}/{len(parts)} 개는 {METRIC_LABELS[metric]} 의 "
                "측정값이 어느 셀에도 없어 추이가 빈 칸입니다 — 데이터 유실이 아니라 "
                "해당 지표가 기록되지 않은 것입니다: "
                + ", ".join(_no_metric[:6]) + (" 외" if len(_no_metric) > 6 else "")
            ),
        })

    # rank (1 = 가장 나쁨) — 리비전별로 worst 내림차순
    for i in range(n_rev):
        ranked = sorted(
            (p for p in parts if p["worst"][i] is not None),
            key=lambda p: severity(p["worst"][i], metric),
            reverse=True,
        )
        for p in parts:
            p.setdefault("rank", [None] * n_rev)
        for r, p in enumerate(ranked, start=1):
            p["rank"][i] = r

    for p in parts:
        base_v = p["worst"][baseline_idx]
        # Δ 는 '나쁨의 크기' 기준 (압축측은 더 음수일수록 악화다)
        _sb = severity(base_v, metric)
        p["delta"] = [
            None if (v is None or base_v is None) else severity(v, metric) - _sb
            for v in p["worst"]
        ]
        p["delta_pct"] = [
            None if (v is None or base_v is None) else _pct_m(v, base_v, metric)
            for v in p["worst"]
        ]
        base_rank = p["rank"][baseline_idx]
        # rank_delta > 0 = worst 순위에서 내려감(덜 나빠짐), < 0 = 올라감(더 나빠짐)
        p["rank_delta"] = [
            None if (r is None or base_rank is None) else r - base_rank for r in p["rank"]
        ]
        vals = [v for v in p["worst"] if v is not None]
        p["trend"] = None
        if len(vals) == n_rev and base_v:
            sl = _slope([severity(v, metric) for v in p["worst"]])
            p["trend"] = sl / abs(base_v) if sl is not None else None

    # ---- (위치×파트) Δ 매트릭스 (impact 전용) --------------------------
    part_matrix = None
    if kind == "impact":
        cell_keys = [c["key"] for c in cells]
        gate_mask = [c["gated"] for c in cells]
        rows = []
        for p in parts:
            per_rev_vals = []
            for i in range(n_rev):
                name = p["names"][i]
                row = []
                for node in aligned.nodes:
                    s = node.per_rev[i]
                    raw = (
                        None
                        if (name is None or s.cell_key is None)
                        else bundles[i].part_metric(s.cell_key, name, metric)
                    )
                    row.append(None if raw is None else raw * factors[i][metric])
                per_rev_vals.append(row)
            base_row = per_rev_vals[baseline_idx]
            delta_pct = [
                [
                    None if (gate_mask[j] or v is None or base_row[j] is None)
                    else _pct_m(v, base_row[j], metric)
                    for j, v in enumerate(row)
                ]
                for row in per_rev_vals
            ]
            rows.append(
                {"canonical": p["canonical"], "per_rev": per_rev_vals, "delta_pct": delta_pct}
            )
        part_matrix = {
            "metric": metric,
            "cells": cell_keys,
            "gated": gate_mask,
            "rows": rows,
        }

    # ---- behavior 전이 매트릭스 (impact) --------------------------------
    behavior_transitions = None
    if kind == "impact":
        per_rev_tr = []
        changed_cells = set()
        for i in range(n_rev):
            buckets = {}
            for c in cells:
                a = c["per_rev"][baseline_idx]["behavior"]
                b = c["per_rev"][i]["behavior"]
                if a is None and b is None:
                    continue
                buckets.setdefault((a, b), []).append(c["key"])
                if a != b:
                    changed_cells.add(c["key"])
            entries = [
                {"from": a, "to": b, "count": len(keys), "cells": sorted(keys), "changed": a != b}
                for (a, b), keys in sorted(
                    buckets.items(), key=lambda kv: (-len(kv[1]), str(kv[0]))
                )
            ]
            per_rev_tr.append(
                {
                    "label": bundles[i].label,
                    "entries": entries,
                    "n_changed": sum(e["count"] for e in entries if e["changed"]),
                    "counts": dict(bundles[i].trust.get("behavior_counts") or {}),
                }
            )
        headline = any(r["n_changed"] > 0 for r in per_rev_tr)
        behavior_transitions = {
            "baseline_idx": baseline_idx,
            "per_rev": per_rev_tr,
            "n_changed_cells": len(changed_cells),
            "headline": headline,
        }
        if headline:
            warnings.append(
                {
                    "code": "behavior_transition",
                    "severity": "WARN",
                    "message": (
                        f"거동 분류(no-contact/bounce/rebound)가 바뀐 위치 {len(changed_cells)}개 "
                        "— 비교 기준 자체가 달라졌을 수 있습니다. Δ 지도보다 전이 매트릭스를 먼저 보십시오"
                    ),
                }
            )

    # ---- findings diff -------------------------------------------------
    def _fkey(f):
        """finding 동일성 키 — 수치를 지운 '이슈 정체' 로 비교한다.

        title 전문을 키로 쓰면 '접촉 미발생 런 16/25' → '14/25' 처럼 수치만
        변한 같은 이슈가 신규+해소로 이중 계상된다(실측: 4건이 신규4/해소4).
        숫자·소수점·백분율을 자리표시자로 치환해 정체만 남긴다.
        """
        s = str(f.get("title") or "").strip()
        # 측정값만 지우고 식별자는 남긴다. 숫자를 전부 지우면 위치가 다른
        # outlier 9건(F5_DOE_024 / F5_DOE_019 …)이 한 이슈로 과잉 병합된다.
        s = re.sub(r"\d+\s*/\s*\d+", "#/#", s)              # 16/25 → #/#
        s = re.sub(r"(\|z\|\s*=\s*)\d+(?:\.\d+)?", r"\1#", s)  # |z|=64.1 → |z|=#
        s = re.sub(r"(?<![A-Za-z_])\d+\.\d+", "#", s)        # 소수(측정값)만
        s = re.sub(r"\s+", " ", s)
        sev = str(f.get("severity") or "").strip()
        return f"{sev}|{s}"

    base_findings = {_fkey(f): f for f in bundles[baseline_idx].findings}
    findings_diff = []
    for i, b in enumerate(bundles):
        cur = {_fkey(f): f for f in b.findings}
        if len(cur) < len(b.findings):
            # 서로 다른 finding 이 같은 정체 키로 뭉쳐 조용히 사라지는 경우.
            # 침묵하면 '해소'로 오독되므로 개수를 드러낸다.
            warnings.append({
                "code": "findings_key_collision",
                "severity": "warning",
                "message": (
                    f"{b.label}: findings {len(b.findings)}건 중 "
                    f"{len(b.findings) - len(cur)}건이 동일 정체 키로 병합되어 "
                    "차분에서 1건으로 계상됩니다."
                ),
            })
        new = [cur[k] for k in cur if k not in base_findings]
        resolved = [base_findings[k] for k in base_findings if k not in cur]
        # 유지 항목 중 문구(수치)가 달라진 것은 '변동' 으로 표시해 정보를 잃지 않는다
        changed = [
            {"before": base_findings[k], "after": cur[k]}
            for k in cur
            if k in base_findings
            and str(cur[k].get("title") or "") != str(base_findings[k].get("title") or "")
        ]
        kept = [cur[k] for k in cur if k in base_findings]
        findings_diff.append(
            {
                "label": b.label,
                "is_baseline": i == baseline_idx,
                "new": new,
                "resolved": resolved,
                "kept": kept,
                "changed": changed,
                "n_total": len(b.findings),
            }
        )

    # ---- 참피크 (리샘플 이전 실측 원본) ---------------------------------
    # 공통 격자는 IDW 평균이라 이웃값의 가중평균을 넘지 못한다 → 격자 worst 는
    # 항상 실측 피크 이하다(실데이터 -40~-46%). 헤드라인이 '한 번도 계산된 적
    # 없는, 게다가 절반 가까이 낮은' 값이 되지 않도록 원본에서 따로 뽑는다.
    true_peaks = []
    for i, b in enumerate(bundles):
        best_v, best_k = None, None
        for c in b.cells:
            v = c.metrics.get(metric)
            if v is None:
                continue
            v = v * factors[i][metric]
            if best_v is None or severity(v, metric) > severity(best_v, metric):
                best_v, best_k = v, c.label or c.key
        true_peaks.append({"value": best_v, "cell": best_k})

    # ---- KPI -----------------------------------------------------------
    n_cells = len(cells)
    matched_parts = sum(1 for p in parts if sum(1 for x in p["present"] if x) >= 2)
    kpi = {
        "metric": metric,
        "metric_label": METRIC_LABELS[metric],
        "n_revisions": n_rev,
        "baseline_label": bundles[baseline_idx].label,
        "n_cells": n_cells,
        "n_comparable": n_comparable,
        "n_gated": n_gated,
        "comparable_pct": round(100.0 * n_comparable / n_cells, 1) if n_cells else 0.0,
        "trust_gate": bool(options.trust_gate),
        "n_parts_canonical": len(parts),
        "n_parts_matched": matched_parts,
        "n_parts_unmatched": [len(u) for u in match.unmatched],
        "n_parts_no_metric": sum(
            1 for p in parts if any(s == "no_metric" for s in p["data_status"])
            and all(s != "ok" for s in p["data_status"])
        ),
        # 격자 worst — 압축측은 최솟값이 최악이다 (severity 로 방향을 맞춘다)
        "worst_per_rev": [
            max((c["per_rev"][i]["value"] for c in cells if c["per_rev"][i]["value"] is not None),
                key=lambda v: severity(v, metric), default=None)
            for i in range(n_rev)
        ],
        # 격자(리샘플) worst 는 IDW 평균이라 피크가 깎인다. 실측 원본에서 뽑은
        # 참피크를 함께 싣는다 — 시계열의 '다운샘플 전 참피크' 규칙과 같은 원칙.
        "true_peak_per_rev": [tp["value"] for tp in true_peaks],
        "true_peak_cell": [tp["cell"] for tp in true_peaks],
        "true_peak_delta_pct": [
            _pct_m(tp["value"], true_peaks[baseline_idx]["value"], metric)
            for tp in true_peaks
        ],
        "peak_damping_pct": [
            None if (tp["value"] in (None, 0) or gw is None)
            else (severity(gw, metric) - severity(tp["value"], metric))
            / abs(severity(tp["value"], metric)) * 100.0
            for tp, gw in zip(
                true_peaks,
                [max((c["per_rev"][i]["value"] for c in cells
                      if c["per_rev"][i]["value"] is not None),
                     key=lambda v: severity(v, metric), default=None)
                 for i in range(n_rev)],
            )
        ],
        "measured_pct": [
            (row or {}).get("measured_pct")
            for row in ((aligned.coverage or {}).get("per_rev") or [])
        ],
        "sidecar_kpi": [dict(b.kpi) for b in bundles],
        "energy": {
            "diss_pct": [b.kpi.get("diss_pct") for b in bundles],
            "diss_pct_delta": [
                None
                if (b.kpi.get("diss_pct") is None
                    or bundles[baseline_idx].kpi.get("diss_pct") is None)
                else b.kpi["diss_pct"] - bundles[baseline_idx].kpi["diss_pct"]
                for b in bundles
            ],
        },
    }
    if kind == "impact" and behavior_transitions:
        kpi["n_behavior_changed"] = behavior_transitions["n_changed_cells"]

    revisions = [
        {
            "index": i,
            "label": b.label,
            "path": b.path,
            "kind": b.kind,
            "is_baseline": i == baseline_idx,
            "project": (b.meta or {}).get("project"),
            "schema_version": b.schema_version,
            "unit_labels": dict(b.unit_labels),
            "unit_factor": dict(factors[i]),
            "n_cells": len(b.cells),
            "n_parts": len(b.parts),
            "trust": dict(b.trust),
            "kpi": dict(b.kpi),
            "unmatched_parts": list(match.unmatched[i]),
        }
        for i, b in enumerate(bundles)
    ]

    provenance = [
        {
            "label": b.label,
            "path": b.path,
            "schema_version": b.schema_version,
            "project": (b.meta or {}).get("project"),
            "test_dir": (b.meta or {}).get("test_dir"),
            **{k: v for k, v in (b.provenance or {}).items()},
        }
        for b in bundles
    ]

    # acc 단위계 → G 환산 계수. 본 보고서(impact/sphere)와 동일 규칙으로,
    # 리포트가 1.49e9 mm/s² 같은 못 읽는 수를 151,762 G 로 보여줄 수 있게 한다.
    _acc = (bundles[baseline_idx].unit_labels or {}).get("acc", "")
    g_divisor = 9.81 if _acc in ("m/s²", "mm/ms²") else (9810.0 if _acc == "mm/s²" else None)
    # **가속도를 비교할 때만** G 환산이다. 예전에는 metric 과 무관하게 실려 나가
    # 화면이 응력 470 MPa 를 470/9810 = "0 G" 로 찍었다(Δ 도 0, Δ% 만 살아남았다).
    if metric != "g":
        g_divisor = None

    return {
        "g_divisor": g_divisor,
        "kind": kind,
        "baseline_idx": baseline_idx,
        "schema_version": schema_version,
        "metric": metric,
        "unit_labels": dict(bundles[baseline_idx].unit_labels),
        "revisions": revisions,
        "cells": cells,
        "tier": plan["tier"],
        "profile_cells": plan["profile_cells"],
        "profile_aggregate": plan["profile_aggregate"],
        "category_summary": category_summary,
        "parts": parts,
        "part_matrix": part_matrix,
        "behavior_transitions": behavior_transitions,
        "findings_diff": findings_diff,
        "kpi": kpi,
        "coverage": dict(aligned.coverage),
        "unmatched": (
            [] if options.unmatched == "hide"
            else [
                {"label": bundles[i].label, "parts": list(u)}
                for i, u in enumerate(match.unmatched)
            ]
        ),
        "warnings": warnings,
        "provenance": provenance,
    }
