# solver_quality significance-floor 회귀 테스트 — 25/25 거짓 FAIL 재발 방지 (V2)
"""Fixture-driven gates for the energy-balance audit.

Three synthetic glstat cases pin the behavior introduced with
``IE_SIGNIFICANCE_FLOOR_FRAC`` / ``KE_FLAT_TOL_FRAC`` (P1(a),
docs/impact-sota-checklist.md):

* tiny-IE  — rigid/elastic impactor: IE is numeric noise, HG/IE is a 0/0
  ratio. Must NOT fail the HG gate; must surface the skip as a flag.
  (June-2026 artifact: 25/25 false FAIL from exactly this.)
* flat-KE  — impact not inside the glstat window: KE flat. Must flag
  ``no-impact-in-glstat-window`` and report ``diss_pct=None`` — never a
  fabricated 0.0.
* genuinely hourglassing — significant IE with high HG must STILL fail.
"""
from __future__ import annotations

import math
from pathlib import Path

from koo_impact_report.solver_quality import audit_cycles, audit_run, cycles_events, glstat_events, parse_glstat


def _glstat_text(cycles: list[dict[str, float]]) -> str:
    """Render cycle dicts in the glstat text format parse_glstat expects."""
    name_map = {
        "t": "time",
        "ke": "kinetic energy",
        "ie": "internal energy",
        "hg": "hourglass energy",
        "sl": "sliding interface energy",
        "te": "total energy",
    }
    blocks: list[str] = []
    for i, cyc in enumerate(cycles):
        lines = []
        if i > 0:
            lines.append(f" dt of cycle {i * 100} is controlled by solid element")
        for key, val in cyc.items():
            full = name_map[key]
            lines.append(f" {full}{'.' * (34 - len(full))}   {val:.5E}")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks) + "\n"


def _write(tmp_path: Path, cycles: list[dict[str, float]]) -> Path:
    p = tmp_path / "glstat"
    p.write_text(_glstat_text(cycles), encoding="utf-8")
    return p


def _cycle(t, ke, ie, hg, sl, te):
    return {"t": t, "ke": ke, "ie": ie, "hg": hg, "sl": sl, "te": te}


# ---------------------------------------------------------------------------
# Case A — tiny-IE rigid impactor (the June false-FAIL shape)
# ---------------------------------------------------------------------------

def test_tiny_ie_skips_hg_gate(tmp_path: Path) -> None:
    ke0 = 1.19331e5
    cycles = [
        _cycle(0.0,    ke0,       1.0e-6, 5.0e-7, 0.0,   ke0),
        _cycle(5.0e-4, ke0 * 0.7, 1.6e-5, 8.7e-6, 1.0e1, ke0 * 0.999),
        _cycle(1.0e-3, ke0 * 0.5, 1.2e-5, 6.0e-6, 2.0e1, ke0 * 0.998),
    ]
    result = audit_run(_write(tmp_path, cycles))

    s = result["summary"]
    # hg/ie ratio is huge (54%-ish) but IE is noise → gate must be skipped
    assert s["ie_significant"] is False
    assert result["pass_fail"] != "FAIL", (
        "tiny-IE run must not FAIL on the HG/IE noise ratio"
    )
    assert any(f.startswith("HG_gate_skipped") for f in result["flags"]), (
        "the skip must be surfaced as an informational flag, never silent"
    )
    # KE dropped 50% → impact clearly visible, dissipation honest
    assert s["impact_visible"] is True
    assert s["diss_pct"] is not None and s["diss_pct"] > 0


# ---------------------------------------------------------------------------
# Case B — flat KE: impact not in the glstat window
# ---------------------------------------------------------------------------

def test_flat_ke_flags_no_impact_and_none_diss(tmp_path: Path) -> None:
    ke = 2.01486e2  # June artifact: identical first/last cycle KE
    cycles = [
        _cycle(0.0,    ke, 1.0e-6, 5.0e-7, 0.0, ke),
        _cycle(5.0e-4, ke, 1.2e-6, 6.0e-7, 0.0, ke),
        _cycle(1.0e-3, ke, 1.1e-6, 5.5e-7, 0.0, ke),
    ]
    result = audit_run(_write(tmp_path, cycles))

    s = result["summary"]
    assert s["impact_visible"] is False
    assert "no-impact-in-glstat-window" in result["flags"]
    assert s["diss_pct"] is None, (
        "flat-KE window must report diss_pct=None, not a fabricated 0.0"
    )
    # TE stable + SL zero → the applicable gates pass; flat KE alone is not FAIL
    assert result["pass_fail"] != "FAIL"


# ---------------------------------------------------------------------------
# Case C — genuinely hourglassing run must still FAIL
# ---------------------------------------------------------------------------

def test_genuine_hourglassing_still_fails(tmp_path: Path) -> None:
    ke0 = 1.0e5
    cycles = [
        _cycle(0.0,    ke0,       1.0e3,  1.0e2, 0.0,   ke0),
        _cycle(5.0e-4, ke0 * 0.6, 4.0e4,  1.0e4, 5.0e2, ke0 * 0.99),
        _cycle(1.0e-3, ke0 * 0.4, 3.5e4,  9.0e3, 8.0e2, ke0 * 0.985),
    ]
    result = audit_run(_write(tmp_path, cycles))

    s = result["summary"]
    assert s["ie_significant"] is True  # ie_peak=4e4 >> 0.1% of 1e5
    assert s["impact_visible"] is True
    # hg_frac = 1e4/4e4 = 25% ≥ FAIL(20%) → the real defect still fails
    assert result["pass_fail"] == "FAIL"
    assert any(f.startswith("HG_frac") for f in result["flags"])


# ---------------------------------------------------------------------------
# Parser sanity for the fixture format itself
# ---------------------------------------------------------------------------

def test_fixture_format_parses(tmp_path: Path) -> None:
    cycles = [_cycle(0.0, 1.0, 0.1, 0.01, 0.0, 1.0),
              _cycle(1e-4, 0.9, 0.2, 0.02, 0.0, 1.0)]
    ts = parse_glstat(_write(tmp_path, cycles))
    assert ts.n_cycles == 2
    assert math.isclose(ts.cycles[1]["ke"], 0.9, rel_tol=1e-6)


def test_audit_cycles_matches_audit_run(tmp_path: Path) -> None:
    """이미 읽은 주기 목록(binout 의 glstat 등)도 같은 게이트로 — ASCII 를 거친 audit_run 과 같은 판정 · 요약."""
    ke0 = 1.0e5
    cycles = [
        _cycle(0.0,    ke0,       1.0e3,  1.0e2, 0.0,   ke0),
        _cycle(5.0e-4, ke0 * 0.6, 4.0e4,  1.0e4, 5.0e2, ke0 * 0.99),
        _cycle(1.0e-3, ke0 * 0.4, 3.5e4,  9.0e3, 8.0e2, ke0 * 0.985),
    ]
    a, b = audit_run(_write(tmp_path, cycles)), audit_cycles(cycles)
    assert (b["available"], b["pass_fail"], b["flags"], b["summary"], b["n_cycles"]) == \
        (a["available"], a["pass_fail"], a["flags"], a["summary"], a["n_cycles"])
    assert b["t_start"] == 0.0 and b["t_end"] == 1.0e-3
    assert audit_cycles([])["available"] is False


def test_run_from_rest_skips_te_drift_gate() -> None:
    """정지에서 시작한 런(성형 · 준정적 — 초기 총에너지 ≈ 0)의 총에너지 표류 비율은 0 나누기다 — 게이트를 건너뛰고 표식을 남긴다.
    shield_can 성형 런 실측: 초기 총에너지 4e-20 으로 나눠 표류 1.5e18 % → 거짓 FAIL."""
    cycles = [
        _cycle(0.0, 0.0,  4.0e-20, 0.0, 0.0, 4.0e-20),
        _cycle(0.5, 1e-3, 1.0,     0.0, 0.0, 1.0),
        _cycle(1.0, 0.0,  2.0,     0.0, 0.0, 2.0),
    ]
    r = audit_cycles(cycles)
    assert r["summary"]["te_drift_pct"] is None and r["summary"]["te_significant"] is False
    assert any(f.startswith("TE_gate_skipped") for f in r["flags"])
    assert r["pass_fail"] == "UNKNOWN"


def test_impact_run_keeps_te_drift_gate() -> None:
    """충격 런은 초기 총에너지 = 초기 운동 에너지라 그대로 잰다."""
    ke0 = 1.0e5
    cycles = [_cycle(0.0, ke0, 0.0, 0.0, 0.0, ke0), _cycle(1.0e-3, ke0 * 0.5, ke0 * 0.4, 0.0, 0.0, ke0 * 0.9)]
    r = audit_cycles(cycles)
    assert r["summary"]["te_significant"] is True and r["summary"]["te_drift_pct"] == 10.0
    assert r["pass_fail"] == "FAIL" and not any(f.startswith("TE_gate_skipped") for f in r["flags"])


def test_events_drift_crossings_and_ke_minimum() -> None:
    """glstat 사건 — 총에너지 표류가 WARN(2 %) · FAIL(5 %) 문턱을 처음 넘은 시각, 운동 에너지 최저 시각과 그때 남은 비율(반발 시작)."""
    ke0 = 1.0e5
    cycles = [
        _cycle(0.0,    ke0,       0.0,    0.0, 0.0, ke0),
        _cycle(1.0e-4, ke0 * 0.5, 4.0e4,  0.0, 0.0, ke0 * 0.99),    # 표류 1 %
        _cycle(2.0e-4, ke0 * 0.2, 7.0e4,  0.0, 0.0, ke0 * 0.97),    # 3 % — WARN 문턱
        _cycle(3.0e-4, ke0 * 0.4, 5.0e4,  0.0, 0.0, ke0 * 0.94),    # 6 % — FAIL 문턱
    ]
    ev = cycles_events(cycles)
    assert (ev["te_drift_warn_t"], ev["te_drift_fail_t"]) == (2.0e-4, 3.0e-4)
    assert ev["ke_min_t"] == 2.0e-4 and abs(ev["ke_min_ratio"] - 0.2) < 1e-12


def test_events_skip_when_gate_does_not_apply() -> None:
    """정지에서 시작한 런(TE 게이트 건너뜀)은 표류 시각을 내지 않고, 충격이 안 보인 런(KE 평탄)은 KE 최저를 내지 않는다."""
    flat = [_cycle(0.0, 1.0, 0.0, 0.0, 0.0, 1.0), _cycle(1.0, 1.0, 0.0, 0.0, 0.0, 1.0)]
    ev = cycles_events(flat)
    assert ev["ke_min_t"] is None and ev["te_drift_warn_t"] is None
    rest = [_cycle(0.0, 0.0, 4.0e-20, 0.0, 0.0, 4.0e-20), _cycle(1.0, 1e-3, 2.0, 0.0, 0.0, 2.0)]
    assert cycles_events(rest)["te_drift_warn_t"] is None
    assert "events" not in audit_cycles(rest)              # 판정 dict 는 그대로 — impact report.json · payload 가 런마다 싣는다


def test_ke_minimum_needs_moving_start_and_a_drop() -> None:
    """운동 에너지 최저는 「움직이던 몸이 멈췄다가 튀는」 순간이다 — 최저가 시작 시각이면 그 사건이 아니다.

    실측(12-12, v60 꾸러미): airbag 압입 덱은 정지에서 시작해(KE0 = 0) 최저가 t = 0 이었고, 브리프에 「운동 에너지 최저 t = 0」
    (최대 변형 · 반발 시작이 t = 0)이 실렸다. 정지 시작(KE0 = 0)이나 KE 가 처음보다 줄지 않는 런(하중이 가속)은 내지 않는다.
    """
    rest = [_cycle(0.0, 0.0, 0.0, 0.0, 0.0, 0.0), _cycle(1.0e-3, 5.0, 1.0, 0.0, 0.0, 6.0), _cycle(2.0e-3, 2.0, 4.0, 0.0, 0.0, 6.0)]
    ev = cycles_events(rest)
    assert ev["ke_min_t"] is None and ev["ke_min_ratio"] is None
    grow = [_cycle(0.0, 1.0, 0.0, 0.0, 0.0, 1.0), _cycle(1.0e-3, 5.0, 1.0, 0.0, 0.0, 6.0), _cycle(2.0e-3, 9.0, 2.0, 0.0, 0.0, 11.0)]
    assert audit_cycles(grow)["summary"]["impact_visible"] is True and cycles_events(grow)["ke_min_t"] is None


def test_glstat_events_reads_the_same_as_cycles(tmp_path: Path) -> None:
    """ASCII glstat 길과 주기 목록 길이 같은 사건을 낸다."""
    ke0 = 1.0e5
    cycles = [_cycle(0.0, ke0, 0.0, 0.0, 0.0, ke0), _cycle(1.0e-4, ke0 * 0.3, 6.0e4, 0.0, 0.0, ke0 * 0.96),
              _cycle(2.0e-4, ke0 * 0.5, 4.0e4, 0.0, 0.0, ke0 * 0.96)]
    assert glstat_events(_write(tmp_path, cycles)) == cycles_events(cycles)
