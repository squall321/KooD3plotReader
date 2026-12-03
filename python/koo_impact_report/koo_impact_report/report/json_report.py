"""JSON serialization of ImpactReport."""
from __future__ import annotations
import dataclasses
import json
from enum import Enum
from pathlib import Path

from ..models import ImpactReport


class ImpactReportEncoder(json.JSONEncoder):
    """Encoder that handles dataclasses, Enums, and Paths."""

    def default(self, obj):  # noqa: D401 - inherited
        if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
            return dataclasses.asdict(obj)
        if isinstance(obj, Enum):
            return obj.value
        if isinstance(obj, Path):
            return str(obj)
        if isinstance(obj, tuple):
            return list(obj)
        return super().default(obj)


def save_json(report: ImpactReport, path: str) -> None:
    """Serialize ``report`` to ``path`` as JSON.

    Includes scalar peaks for every PairResult plus high-level metadata.
    """
    summary = {
        # report.json 스키마 버전 — 구조 변경 시 범프 (P5-3).
        "schema_version": 1,
        "project_name": report.project_name,
        "test_dir": report.test_dir,
        "impactor": dataclasses.asdict(report.impactor),
        "generation_mode": report.generation_mode,
        "boundary_distance": report.boundary_distance,
        "offset_distance": report.offset_distance,
        "faces": [dataclasses.asdict(f) for f in report.faces],
        "positions_by_face": {
            face: [
                {
                    "pos_id": p.pos_id, "face": p.face,
                    "x": p.x, "y": p.y, "run_dir": str(p.run_dir),
                }
                for p in positions
            ]
            for face, positions in report.positions_by_face.items()
        },
        "parts": [dataclasses.asdict(p) for p in report.parts],
        "results": [
            {
                "face": r.face,
                "pos_id": r.position.pos_id,
                "x": r.position.x, "y": r.position.y,
                "part_id": r.part_id,
                # Full precision — no unit-coupled rounding. JSON consumers
                # can format for display; the data layer must be lossless.
                "peak_g": r.peak_g,
                "peak_stress": r.peak_stress,
                "peak_strain": r.peak_strain,
                "peak_disp": r.peak_disp,
            }
            for r in report.results
        ],
        "findings": [
            {
                "severity": f.severity.value,
                "title": f.title,
                "detail": f.detail,
                "recommendation": f.recommendation,
            }
            for f in report.findings
        ],
        "sim_params": report.sim_params,
        # 항복 초과 판정 — 소견과 같은 값(analyze 의 yield_stress_used — 재료 카드 또는 --yield-stress)으로 낸 같은 판정.
        # 캠페인 브리프는 이것을 읽고 다시 셈하지 않는다.
        "yield_stress_used": {str(k): v for k, v in sorted((report.yield_stress_used or {}).items())},
        "yield_exceedances": list(report.yield_exceedances or []),
        # ε_p 를 싣지 않은 까닭 — 재료 판정(아는 파트만, 키가 없으면 모른다) · 관측 음수 쌍
        "part_plasticity": {str(k): v for k, v in sorted((report.part_plasticity or {}).items())},
        "strain_negative": list(report.strain_negative or []),
        "doe_config": report.doe_config,
        # 신뢰 신호 (P5-3): glstat 기반 per-position 감사 + 구조화 로드 진단.
        # 파이프라인 소비자(대시보드/CI)가 HTML 파싱 없이 PASS/FAIL 를 읽는다.
        "solver_quality": dict(getattr(report, "solver_quality", {}) or {}),
        "load_issues": list(getattr(report, "load_issues", []) or []),
    }
    # 출처 메타 — CLI 가 채운 경우에만 (P2-5).
    prov = getattr(report, "provenance", None)
    if prov:
        summary["provenance"] = prov

    with open(path, "w", encoding="utf-8") as f:
        json.dump(summary, f, cls=ImpactReportEncoder, ensure_ascii=False, indent=2)
