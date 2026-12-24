"""Data loader for koo_impact_report.

Reads a multi-face DWI test directory:

    test_dir/
        scenario.json
        manifest.json
        F1_back/Run_xxx/analysis_result.json
        F2_front/Run_xxx/analysis_result.json
        ...

Reuses per-run analysis_result.json from koo_deep_report (same format).

NOTE on binout integration:
    ``load_binout_energy`` is currently a stub. When ready, integrate with
    ``koo_deep_report.core.binout_reader.parse_binout`` which already
    handles matsum / rcforc / sleout via lasso.dyna.
"""
from __future__ import annotations
import csv
import math
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path

from . import __version__
from .models import (
    EnergyFlow, FaceOrientation, ImpactPosition, ImpactReport, ImpactorSpec,
    ImpactorTrajectory, PairResult, PartInfo, PartMotion, TimeSeriesData,
)
from .solver_quality import audit_run


# Cuboid-26 face standard (§15.2). Used when scenario doesn't enumerate faces
# explicitly — discover by directory prefix.
FACE_STANDARD: dict[str, FaceOrientation] = {
    "F1": FaceOrientation("F1", "Back",   0.0,   0.0, 0.0),
    "F2": FaceOrientation("F2", "Front",  180.0, 0.0, 0.0),
    "F3": FaceOrientation("F3", "Right",  0.0, -90.0, 0.0),
    "F4": FaceOrientation("F4", "Left",   0.0,  90.0, 0.0),
    "F5": FaceOrientation("F5", "Top",    90.0, 0.0, 0.0),
    "F6": FaceOrientation("F6", "Bottom",-90.0, 0.0, 0.0),
}


def _face_code_from_velocity(v: tuple[float, float, float]) -> str | None:
    """Map an initial velocity vector to its impacted face code.

    The impactor travels along -v, so the face it hits is the one whose
    outward normal aligns most with -v. Returns None if v is zero.
    """
    vx, vy, vz = v
    mag = math.sqrt(vx * vx + vy * vy + vz * vz)
    if mag <= 0:
        return None
    # Direction of motion of the impactor (normalized)
    dx, dy, dz = vx / mag, vy / mag, vz / mag
    # Face outward normals in global frame (Top→+Z, Bottom→-Z, etc.)
    face_normals = {
        "F1": ( 0.0,  1.0,  0.0),   # Back  (+Y)
        "F2": ( 0.0, -1.0,  0.0),   # Front (-Y)
        "F3": ( 1.0,  0.0,  0.0),   # Right (+X)
        "F4": (-1.0,  0.0,  0.0),   # Left  (-X)
        "F5": ( 0.0,  0.0,  1.0),   # Top   (+Z)
        "F6": ( 0.0,  0.0, -1.0),   # Bottom(-Z)
    }
    # Impactor hits the face whose outward normal is most antiparallel to
    # its motion direction → max( dot(-motion, normal) )
    best, best_dot = None, -1.0
    for code, (nx, ny, nz) in face_normals.items():
        dot = -(dx * nx + dy * ny + dz * nz)
        if dot > best_dot:
            best_dot, best = dot, code
    return best


def load_scenario(scenario_path: Path) -> dict:
    """Read scenario.json — multi-face DWI scenario spec."""
    if not scenario_path.exists():
        return {}
    with open(scenario_path, encoding="utf-8") as f:
        return json.load(f)


def load_manifest(manifest_path: Path) -> dict:
    """Read manifest.json — flat list of every (face, position) run."""
    if not manifest_path.exists():
        return {}
    with open(manifest_path, encoding="utf-8") as f:
        return json.load(f)


def load_part_result(analysis_json: Path) -> dict:
    """Read a single run's analysis_result.json (koo_deep_report format)."""
    if not analysis_json.exists():
        return {}
    with open(analysis_json, encoding="utf-8") as f:
        return json.load(f)


def load_binout_energy(run_dir: Path) -> dict:
    """Real binout loader via ``koo_deep_report.core.binout_reader``.

    Returns ``{"glstat": ..., "matsum": ..., "rcforc": [...], "error": ...}``.
    Auto-detects ``binout0000`` (preferred) or any ``binout*`` in run_dir.

    ``error`` 는 실패 원인의 구조화 기록 (``None`` = 성공)::

        {"class": "binout-missing" | "lasso-missing" | <ExceptionClass>,
         "msg": str}

    2026-06 산출물에서 SIF 에 lasso 가 없어 25/25 런의 에너지가 **아무 메시지
    없이** 빈 값이 됐다 — 모든 실패 경로는 error 로 표면화한다 (무음 금지).
    """
    _empty = {"glstat": None, "matsum": None, "rcforc": None}

    binout_path = None
    for cand in ["binout0000", "binout", "binout00000"]:
        p = run_dir / cand
        if p.exists():
            binout_path = p
            break
    if binout_path is None:
        # try any binout-prefixed file
        bins = sorted(run_dir.glob("binout*"))
        binout_path = bins[0] if bins else None

    if binout_path is None or not binout_path.exists():
        return {**_empty,
                "error": {"class": "binout-missing",
                          "msg": f"no binout* file in {run_dir}"}}

    try:
        from koo_deep_report.core.binout_reader import parse_binout
    except ImportError as e:
        return {**_empty,
                "error": {"class": "ImportError",
                          "msg": f"koo_deep_report not importable: {e}"}}

    try:
        data = parse_binout(binout_path)
        if data is None:
            # binout_reader 는 lasso.dyna 부재/파싱실패를 None 으로 뭉갠다 —
            # 어느 쪽인지 여기서 판별해 기록 (SIF lasso 누락이 실제 사례).
            try:
                import lasso.dyna  # noqa: F401
                err = {"class": "binout-parse-empty",
                       "msg": f"parse_binout returned None for {binout_path.name}"}
            except ImportError as e:
                err = {"class": "lasso-missing", "msg": str(e)}
            return {**_empty, "error": err}
        return {
            "glstat": data.glstat,   # binout glstat 브랜치 (에너지 흐름 빌더용)
            "matsum": data.matsum,
            "rcforc": data.rcforc,
            "sleout": data.sleout,
            "error": None,
        }
    except Exception as e:
        print(f"[loader] binout parse failed for {binout_path}: {e}")
        return {**_empty,
                "error": {"class": type(e).__name__, "msg": str(e)}}


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _build_impactor(sim_params: dict) -> ImpactorSpec:
    """Build ImpactorSpec from scenario.json sim_params.

    No physical-constant fallbacks: missing fields stay 0.0 (meaning "unknown")
    so downstream code never silently uses a wrong material. Real values must
    come from the scenario, a keyword file (single-d3plot mode), or be set
    explicitly by the caller.

    Scenario fields are expected in LS-DYNA [ton, mm, s, MPa] units to match
    binout/d3plot data. If a scenario stores SI (kg/m³, Pa), supply a
    ``units`` field set to ``"SI"`` to trigger conversion.
    """
    imp = sim_params.get("impactor", {}) if sim_params else {}
    # type is unknown unless the scenario explicitly supplies it
    itype = imp.get("type", "")
    density = float(imp.get("density", 0.0) or 0.0)
    young = float(imp.get("youngs_modulus", 0.0) or 0.0)
    nu = float(imp.get("poisson_ratio", 0.0) or 0.0)
    # Convert SI → [ton, mm, s, MPa] only on explicit opt-in
    if (imp.get("units") or "").upper() == "SI":
        density *= 1.0e-12   # kg/m³ → ton/mm³
        young *= 1.0e-6      # Pa     → MPa
    spec = ImpactorSpec(
        type=itype,
        radius=float(imp.get("radius", 0.0) or imp.get("front_radius", 0.0) or 0.0),
        height=float(imp.get("height", sim_params.get("height", 0.0) if sim_params else 0.0) or 0.0),
        density=density,
        youngs_modulus=young,
        poisson_ratio=nu,
    )
    if itype == "Cylinder":
        spec.front_radius = imp.get("front_radius")
        spec.outer_radius = imp.get("outer_radius")
        spec.front_height = imp.get("front_height")
        spec.back_height = imp.get("back_height")
        spec.back_radius = imp.get("back_radius")
    return spec


def _build_faces(scenario: dict) -> list[FaceOrientation]:
    """Build FaceOrientation list from scenario.json.

    Falls back to FACE_STANDARD if scenario doesn't define faces.
    """
    sim = scenario.get("simulation_params", {})
    raw_faces = sim.get("faces", []) if sim else []
    if not raw_faces:
        return []
    out: list[FaceOrientation] = []
    for f in raw_faces:
        code = f.get("code", "")
        std = FACE_STANDARD.get(code)
        orient = f.get("orientation", {})
        out.append(FaceOrientation(
            code=code,
            name=f.get("name", std.name if std else code),
            roll=orient.get("roll", std.roll if std else 0.0),
            pitch=orient.get("pitch", std.pitch if std else 0.0),
            yaw=orient.get("yaw", std.yaw if std else 0.0),
        ))
    return out


def _discover_face_dirs(test_dir: Path) -> dict[str, Path]:
    """Find ``F1_back``, ``F2_front`` … subdirectories. Returns ``{code: path}``."""
    found: dict[str, Path] = {}
    if not test_dir.exists():
        return found
    for child in sorted(test_dir.iterdir()):
        if not child.is_dir():
            continue
        name = child.name
        if len(name) >= 2 and name[0] == "F" and name[1].isdigit():
            code = name.split("_")[0]    # "F1_back" → "F1"
            found[code] = child
    return found


def _parse_position_from_run(run_dir: Path, face_code: str) -> ImpactPosition | None:
    """Parse ``Run_001_pos_x010_y020`` style folder name → ImpactPosition.

    Fallback: try to read scenario/run metadata if name doesn't encode coords.
    """
    name = run_dir.name
    x = y = 0.0
    # try suffix tokens like "x010" "y020"
    for tok in name.split("_"):
        if tok.startswith("x") and tok[1:].replace("-", "").replace(".", "").isdigit():
            try:
                x = float(tok[1:])
            except ValueError:
                pass
        elif tok.startswith("y") and tok[1:].replace("-", "").replace(".", "").isdigit():
            try:
                y = float(tok[1:])
            except ValueError:
                pass

    # also check DropSet.json or step_config.txt for explicit coords
    ds_path = run_dir / "DropSet.json"
    if ds_path.exists():
        try:
            with open(ds_path, encoding="utf-8") as f:
                ds = json.load(f)
            loc = ds.get("location", {}) or ds.get("impact_location", {})
            if "x" in loc:
                x = float(loc["x"])
            if "y" in loc:
                y = float(loc["y"])
        except (json.JSONDecodeError, OSError):
            pass

    pos_id = f"{face_code}_{name}"
    return ImpactPosition(pos_id=pos_id, face=face_code, x=x, y=y, run_dir=run_dir)


def _build_part_info_from_result(analysis: dict, registry: dict[int, PartInfo]) -> None:
    """Extend ``registry`` with any new parts found in analysis_result.json."""
    parts = analysis.get("parts", {})
    if isinstance(parts, list):
        # legacy list shape
        for entry in parts:
            pid = entry.get("part_id")
            if pid is None or pid in registry:
                continue
            name = entry.get("part_name", f"Part {pid}")
            registry[pid] = PartInfo(
                part_id=pid, part_name=name, group=PartInfo.extract_group(name),
            )
    else:
        for pid_str, entry in parts.items():
            try:
                pid = int(pid_str)
            except ValueError:
                continue
            if pid in registry:
                continue
            name = entry.get("part_name", entry.get("name", f"Part {pid}"))
            registry[pid] = PartInfo(
                part_id=pid, part_name=name, group=PartInfo.extract_group(name),
            )


def _pair_results_from_run(analysis: dict, face: str, position: ImpactPosition) -> list[PairResult]:
    """Convert a single run's analysis_result.json → list of PairResult (one per part)."""
    out: list[PairResult] = []
    parts = analysis.get("parts", {})
    items = parts.items() if isinstance(parts, dict) else (
        (str(p.get("part_id")), p) for p in parts
    )
    for pid_str, entry in items:
        try:
            pid = int(pid_str)
        except (ValueError, TypeError):
            continue
        pr = PairResult(
            face=face,
            position=position,
            part_id=pid,
            peak_g=float(entry.get("peak_g", 0.0)),
            peak_stress=float(entry.get("peak_stress", 0.0)),
            peak_strain=float(entry.get("peak_strain", 0.0)),
            peak_disp=float(entry.get("peak_disp", 0.0)),
        )
        # Optional embedded stress series
        ts = entry.get("stress_ts") or {}
        if ts:
            pr.stress_ts = TimeSeriesData(
                times=list(ts.get("t", [])),
                max_values=list(ts.get("max", [])),
            )
        out.append(pr)
    return out


# ---------------------------------------------------------------------------
# Impactor trajectory loading
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class BehaviorThresholds:
    """Classification thresholds (ratios of the incident kinematics).

    These are exposed so consumers can override them per project/material.
    Defaults are conservative rules-of-thumb in the classification
    literature; they are unit-agnostic (relative to incident speed and
    initial KE).
    """
    bounce_min_retention: float = 0.40
    bounce_min_rel_z: float = 0.05
    embed_max_retention: float = 0.15
    embed_max_rel_z: float = 0.01
    slide_min_retention: float = 0.15


def classify_behavior(
    traj: ImpactorTrajectory,
    thresholds: BehaviorThresholds | None = None,
) -> str:
    """Classify the impactor's post-impact behavior.

    Thresholds are all unit-agnostic ratios (speed / incident_speed,
    retention) and live on a :class:`BehaviorThresholds` instance — pass
    a custom one to override the defaults.
    """
    if not traj.vel_z or traj.incident_speed <= 0:
        return "unknown"
    t = thresholds or BehaviorThresholds()
    r = traj.ke_retention
    inc = traj.incident_speed
    speed_z = abs(traj.vel_z[-1])
    speed_xy = math.hypot(traj.vel_x[-1], traj.vel_y[-1])
    rel_z = speed_z / inc
    # M8 fix: 접촉 자체가 없던 런(KE 보존 + 종단에서 여전히 입사 방향 진행)이
    # "bounce(탄성 반사)" 로 분류되어 초록/건강한 영역으로 그려지던 문제.
    # 입사 부호는 하드코딩(-1) 대신 초기 유효 vz 에서 유도 — 하부면(상향 입사)
    # DOE 에서 탄성 bounce 가 no-contact 로 오분류되던 잠재 버그 제거 (QA #8).
    _vz_last = traj.vel_z[-1]
    _vz0 = next((v for v in traj.vel_z if abs(v) > 1e-12), None)
    _vz_incident_sign = math.copysign(1.0, _vz0) if _vz0 is not None else -1.0
    _still_incident = _vz_last * _vz_incident_sign > 0
    if (traj.t_first_contact is None and r >= 0.995) or (
        r >= 0.995 and _still_incident and rel_z >= 0.9
    ):
        return "no-contact"
    if r >= t.bounce_min_retention and rel_z >= t.bounce_min_rel_z:
        return "bounce"
    if r < t.embed_max_retention and rel_z < t.embed_max_rel_z:
        return "embed"
    if speed_xy > speed_z and r >= t.slide_min_retention:
        return "slide"
    return "rebound"


def _compute_trajectory_summaries(traj: ImpactorTrajectory) -> None:
    """Populate derived scalar fields on ``traj`` in-place.

    LS-DYNA's first d3plot state is often the pre-step rest state with
    v = 0 even when a ``*INITIAL_VELOCITY_*`` card is active. Naively taking
    ``ke[0]`` and ``vel[0]`` would then yield zero, breaking ``ke_retention``
    and ``incident_speed``. We instead use the **max over the pre-contact
    window** for both — physically equivalent to "the impactor's energy just
    before it first touches the device".
    """
    if not traj.ke:
        return

    # Penetration & first-contact detection use the position field directly.
    z_ref = traj.pos_z[0] if traj.pos_z else 0.0
    for idx, eng in enumerate(traj.contact_engaged):
        if eng:
            z_ref = traj.pos_z[idx] if traj.pos_z else 0.0
            traj.t_first_contact = float(traj.times[idx])
            break
    if traj.pos_z:
        traj.max_penetration_depth = float(max(0.0, z_ref - min(traj.pos_z)))

    # Pre-contact cutoff: prefer t_first_contact if known; otherwise use the
    # full trajectory (caller may have skipped rcforc-based detection).
    cutoff = len(traj.times)
    if traj.t_first_contact is not None:
        for i, t in enumerate(traj.times):
            if t >= traj.t_first_contact:
                cutoff = i + 1
                break

    # Initial KE = peak KE in the pre-contact window (handles the t=0 v=0
    # artefact). Falls back to ke[0] when window has only one sample.
    pre_kes = [k for k in traj.ke[:cutoff] if k > 0]
    traj.initial_ke = float(max(pre_kes)) if pre_kes else float(traj.ke[0])
    traj.final_ke = float(traj.ke[-1])
    traj.ke_retention = (
        traj.final_ke / traj.initial_ke if traj.initial_ke > 0 else 0.0
    )

    traj.rebound_velocity_xy = (
        float(traj.vel_x[-1]), float(traj.vel_y[-1])
    )
    traj.rebound_speed = float(math.sqrt(
        traj.vel_x[-1] ** 2 + traj.vel_y[-1] ** 2 + traj.vel_z[-1] ** 2
    ))
    speeds = [math.sqrt(vx * vx + vy * vy + vz * vz)
              for vx, vy, vz in zip(traj.vel_x[:cutoff], traj.vel_y[:cutoff], traj.vel_z[:cutoff])]
    traj.incident_speed = float(max(speeds)) if speeds else 0.0
    traj.behavior_class = classify_behavior(traj)


def load_impactor_trajectory(run_dir: Path) -> ImpactorTrajectory | None:
    """Read trajectory for one run.

    Priority order:
    1. ``impactor_trajectory.csv`` (synthetic / fast path)
    2. Real ``d3plot`` in run_dir → unified_analyzer extraction (slower, real data)

    Returns None if neither source available.
    """
    csv_path = run_dir / "impactor_trajectory.csv"
    if not csv_path.exists():
        # Fall back to real d3plot if present
        d3plot_path = run_dir / "d3plot"
        if d3plot_path.exists():
            print(f"[loader] {run_dir.name}: synthetic CSV missing → real d3plot path")
            return load_impactor_trajectory_from_d3plot(d3plot_path)
        print(f"[loader] WARN  no trajectory data in {run_dir.name}")
        return None

    traj = ImpactorTrajectory()
    try:
        with csv_path.open() as fh:
            reader = csv.DictReader(fh)
            required = {"time", "x", "y", "z", "vx", "vy", "vz", "ke", "contact"}
            if not required.issubset(set(reader.fieldnames or [])):
                print(f"[loader] WARN  bad header in {csv_path}: "
                      f"{reader.fieldnames}")
                return None
            for row in reader:
                traj.times.append(float(row["time"]))
                traj.pos_x.append(float(row["x"]))
                traj.pos_y.append(float(row["y"]))
                traj.pos_z.append(float(row["z"]))
                traj.vel_x.append(float(row["vx"]))
                traj.vel_y.append(float(row["vy"]))
                traj.vel_z.append(float(row["vz"]))
                traj.ke.append(float(row["ke"]))
                # accept "1"/"0", "True"/"False", "true"/"false"
                tok = str(row["contact"]).strip().lower()
                traj.contact_engaged.append(tok in ("1", "true", "t", "yes"))
    except (OSError, ValueError, KeyError) as exc:
        print(f"[loader] WARN  failed to parse {csv_path}: {exc}")
        return None

    _compute_trajectory_summaries(traj)
    return traj


def _find_impactor_part_id(d3plot_path: Path, name_pattern: str | None = None) -> int | None:
    """Inspect a d3plot's keyword file to find the impactor part id by name.

    Looks for *.k near the d3plot and matches PART titles. When ``name_pattern``
    is supplied, it is checked first; otherwise (and as a fallback) the title
    is scanned for the heuristic tokens "ball", "impactor", "cylinder",
    "punch". Returns None if no match is found.
    """
    parent = d3plot_path.parent
    k_files = list(parent.glob("*.k")) + list(parent.glob("*.key")) + list(parent.glob("*.dyn"))
    pat_low = (name_pattern or "").lower()
    for kf in k_files:
        try:
            with open(kf, encoding="utf-8", errors="replace") as f:
                lines = f.readlines()
        except OSError:
            continue
        i = 0
        while i < len(lines):
            line = lines[i]
            if line.strip().upper().startswith("*PART"):
                # *PART_TITLE: title line is the NEXT non-comment line; pid is on the line after
                j = i + 1
                title = ""
                pid_line = None
                while j < len(lines) and lines[j].lstrip().startswith("$"):
                    j += 1
                if j < len(lines):
                    title = lines[j].strip()
                    j += 1
                while j < len(lines) and lines[j].lstrip().startswith("$"):
                    j += 1
                if j < len(lines):
                    pid_line = lines[j]
                tlow = title.lower()
                matched = bool(pat_low and pat_low in tlow) or any(
                    tok in tlow for tok in ["ball", "impactor", "cylinder", "punch"]
                )
                if pid_line and matched:
                    try:
                        pid = int(pid_line.split()[0])
                        return pid
                    except (ValueError, IndexError):
                        pass
            i += 1
    return None


def _find_keyword_file(d3plot_path: Path) -> Path | None:
    """Locate the .k/.key/.dyn keyword file near a d3plot.

    Searches:
      1. d3plot's own directory (e.g. ball-drop layout)
      2. its parent directory (LS-DYNA jobs that place d3plot in ``Output/``
         while keeping the input deck at the run-dir level — e.g. the
         KooDWITestSetRunner layout)
    Returns the first match by extension preference (.k → .key → .dyn).
    """
    for parent in (d3plot_path.parent, d3plot_path.parent.parent):
        if parent == parent.parent:
            break  # reached filesystem root
        for ext in ("*.k", "*.key", "*.dyn"):
            for p in parent.glob(ext):
                return p
    return None


# kfile 경로 → *INITIAL_VELOCITY_* 레코드 목록 캐시. 과거엔 콜사이트 3곳이
# 각각 ~7MB .k 전체를 readlines 스캔했다 (P2-1: run 당 3회 → 1회).
# 프로세스(=DOE 워커) 로컬 캐시라 메모리 부담은 run 당 수 엔트리 수준.
_VELOCITY_RECORDS_CACHE: dict[str, list[tuple[int, tuple[float, float, float]]]] = {}


def _scan_initial_velocities(kfile: Path) -> list[tuple[int, tuple[float, float, float]]]:
    """``*INITIAL_VELOCITY_*`` 카드 전체를 파일 순서대로 1회 스캔·수집.

    Supports two LS-DYNA card variants:
      • ``*INITIAL_VELOCITY_RIGID_BODY`` — fields: PID, VX, VY, VZ, VXR, VYR, VZR
      • ``*INITIAL_VELOCITY_GENERATION`` — fields: ID, STYP, OMEGA, VX, VY, VZ
        STYP = 2 means the ID is a PART ID (the case we care about).
        STYP = 1 means a PART SET ID — currently treated as an unresolved set
        (returns the SID as pid; caller must map to actual parts).

    Data lines are parsed with the same fixed-10-column splitter used by
    ``koo_deep_report.core.keyword_parser._read_fields`` — LS-DYNA decks
    routinely emit values like ``0.000e+00-4.905e+00`` with no whitespace
    between columns, which ``str.split()`` cannot resolve.
    """
    key = str(kfile)
    cached = _VELOCITY_RECORDS_CACHE.get(key)
    if cached is not None:
        return cached

    records: list[tuple[int, tuple[float, float, float]]] = []
    if not kfile.exists():
        _VELOCITY_RECORDS_CACHE[key] = records
        return records
    try:
        with open(kfile, encoding="utf-8", errors="replace") as f:
            lines = f.readlines()
    except OSError:
        _VELOCITY_RECORDS_CACHE[key] = records
        return records

    try:
        from koo_deep_report.core.keyword_parser import _read_fields, _to_float, _to_int
    except ImportError:
        # Fallback: simple whitespace split (will fail on fused columns).
        def _read_fields(line, n=8):
            parts = line.split()
            return [parts[i] if i < len(parts) else "" for i in range(n)]
        def _to_float(s, default=0.0):
            try: return float(s)
            except (ValueError, TypeError): return default
        def _to_int(s, default=0):
            try: return int(s)
            except (ValueError, TypeError): return default

    def _next_data_line(start: int) -> int:
        j = start
        while j < len(lines) and (lines[j].lstrip().startswith("$") or not lines[j].strip()):
            j += 1
        return j

    i = 0
    while i < len(lines):
        upper = lines[i].strip().upper()
        if upper.startswith("*INITIAL_VELOCITY_RIGID_BODY"):
            j = _next_data_line(i + 1)
            if j < len(lines):
                fields = _read_fields(lines[j], 8)
                rec_pid = _to_int(fields[0])
                if rec_pid > 0:
                    records.append((rec_pid,
                                    (_to_float(fields[1]), _to_float(fields[2]),
                                     _to_float(fields[3]))))
        elif upper.startswith("*INITIAL_VELOCITY_GENERATION"):
            j = _next_data_line(i + 1)
            if j < len(lines):
                fields = _read_fields(lines[j], 8)
                # Card 1 (LS-DYNA 971+ format):
                #   field 1: ID  (PART id when STYP=2, set id when STYP=1)
                #   field 2: STYP / field 3: OMEGA / field 4-6: VX, VY, VZ
                rec_id = _to_int(fields[0])
                styp = _to_int(fields[1], default=2)
                if rec_id > 0 and styp in (1, 2):
                    records.append((rec_id,
                                    (_to_float(fields[3]), _to_float(fields[4]),
                                     _to_float(fields[5]))))
        i += 1

    _VELOCITY_RECORDS_CACHE[key] = records
    return records


def _parse_initial_velocity_any(
    kfile: Path,
    pid: int | None = None,
) -> tuple[int | None, tuple[float, float, float]]:
    """(pid, (vx, vy, vz)) 반환 — 캐시된 1회 스캔 결과에서 조회.

    ``pid`` 지정 시 해당 레코드만, None 이면 파일 순서상 첫 레코드
    (deck 의 PART 제목이 비어있을 때 impactor pid 자동 발견 경로).
    기존 스캔-즉시-반환 의미와 동일 (파일 순서 첫 매치).
    """
    for rec_pid, v in _scan_initial_velocities(kfile):
        if pid is None or rec_pid == pid:
            return (rec_pid, v)
    return (None, (0.0, 0.0, 0.0))


def _parse_initial_velocity_rigid_body(kfile: Path, pid: int) -> tuple[float, float, float]:
    """Back-compat shim: query *INITIAL_VELOCITY_* for a specific PID."""
    _, v = _parse_initial_velocity_any(kfile, pid=pid)
    return v


def _motion_csv_is_absolute(first_row: dict) -> bool:
    """이 motion CSV 가 **옛 형식**(절대 좌표)인가.

    unified_analyzer 는 2026-08-11 부터 Avg_Disp_*/Max_Disp_Mag 를 초기 좌표
    기준 **변위** 로 쓴다. 그래서 t=0 행은 전부 정확히 0 이다. 그 전에는 같은
    자리에 파트 중심의 절대 좌표와 중심→최원단 절점 거리가 들어 있었다
    (실측 Test_Impact_A part 24: (20.016, -39.992, 16.950), Max 55.84).

    판별은 추측이 아니다 — 옛 형식에서 Max_Disp_Mag(t=0) 는 파트의 경계 반경
    이라 실제 파트면 반드시 > 0 이고, 새 형식에서는 정의상 정확히 0 이다.
    """
    try:
        return float(first_row.get("Max_Disp_Mag", 0) or 0) > 0.0
    except (TypeError, ValueError):
        return False


def _bbox_from_d3plot_part(d3plot_path: Path, pid: int, work_dir: Path) -> tuple[float, float] | None:
    """Return (max_radial_extent_mm, 0.0) from an **old-format** motion CSV.

    옛 형식에서만 ``Max_Disp_Mag`` 의 t=0 값이 파트 중심에서 최원단 절점까지의
    거리(= 경계 구 반경)다. 지금 작성기는 그 열에 변위를 쓰므로 t=0 이 0 이고
    경계 반경을 복원할 수 없다 — 그때는 None 이다. 종전 코드는 "첫 0 아닌 값"
    을 찾아 그냥 그 시각의 변위(예 1e-4 s 의 0.511 mm)를 반경으로 삼았고,
    ρ·V 질량이 (0.5/8)³ 배로 줄었다.

    Height/length cannot be inferred from a single scalar, so it is left as
    0.0 and downstream code must treat that as "unknown".

    Returns None if the CSV is missing or is the displacement (new) format.
    """
    csv_path = work_dir / "motion" / f"part_{pid}_motion.csv"
    if not csv_path.exists():
        return None
    try:
        with open(csv_path, encoding="utf-8") as f:
            rdr = csv.DictReader(f)
            first = next(rdr, None)
            if first is None or not _motion_csv_is_absolute(first):
                return None
            return (float(first["Max_Disp_Mag"]), 0.0)
    except (OSError, KeyError, ValueError):
        return None


def _geometry_from_step_config(
    step_config: dict | None,
) -> tuple[str, float] | None:
    """Extract authoritative (type, radius_mm) from a step_config.txt dict.

    KooDWITestSetRunner / DropWeightImpactWorkflow write the *exact* impactor
    geometry the mesh was built from::

        Type,Sphere
        Dimension,8           # ← this IS the radius (mm), not the diameter

    Confirmed against pyKooCAE: ``DropWeightImpactWorkflow.py`` emits
    ``ImpactorDimension,{imp_radius}`` and ``KooImpactSimulationGenerator``
    calls ``BRepPrimAPI_MakeSphere(..., impactBallRadius, ...)``.

    This is the ground truth and MUST be preferred over the motion-CSV
    ``Max_Disp_Mag`` heuristic, which measures the mesh bounding extent
    (off by ~radius-vs-bbox factors → e.g. 8 mm sphere read as 67 mm).

    Returns ``(type, radius)`` or ``None`` if the config lacks usable
    geometry. Cylinder uses ``Dimension``'s first field as front_radius.
    """
    if not step_config:
        return None
    raw_type = (step_config.get("Type") or "").strip()
    if not raw_type:
        return None
    # Dimension may be a single value (sphere) or comma-joined (cylinder).
    # _parse_step_config_kv splits on the FIRST comma, so a cylinder's
    # "Dimension,a,b,c,d,e" arrives as val="a,b,c,d,e". Take the leading
    # field as the primary radius either way.
    dim_raw = (step_config.get("Dimension") or "").strip()
    if not dim_raw:
        return None
    first = dim_raw.split(",")[0].strip()
    try:
        radius = float(first)
    except ValueError:
        return None
    if radius <= 0:
        return None
    # Normalize type capitalization to the ImpactorSpec vocabulary.
    t = raw_type.lower()
    if t == "sphere":
        return ("Sphere", radius)
    if t == "cylinder":
        return ("Cylinder", radius)
    # Unknown explicit type — pass it through so volume falls to mass_override.
    return (raw_type, radius)


def _build_impactor_from_keyword(
    d3plot_path: Path,
    impactor_part_name: str | None = None,
    impactor_part_id: int | None = None,
    work_dir: Path | None = None,
    step_config: dict | None = None,
    kw=None,
    kfile: Path | None = None,
) -> ImpactorSpec | None:
    """Build ImpactorSpec from the .k keyword file beside the d3plot.

    Extracts:
      * impactor PID + name (by name match)
      * material (density [tonne/mm³], E [MPa], ν) from *MAT_ card
      * initial velocity from *INITIAL_VELOCITY_RIGID_BODY
      * geometric extent (radius/height) from motion CSV bounding info if work_dir provided

    ``kw``/``kfile``: 호출자가 이미 파싱한 keyword 데이터 전달 (~7MB 재파싱
    방지, P2-1). 미전달 시 내부에서 탐색·파싱 (backward compat).

    Returns None if the keyword file can't be located or impactor not found.
    """
    if kfile is None:
        kfile = _find_keyword_file(d3plot_path)
    if kfile is None:
        return None

    if kw is None:
        try:
            from koo_deep_report.core.keyword_parser import parse_keyword_file
        except ImportError:
            print("[loader] keyword_parser not importable — falling back to hardcoded ImpactorSpec")
            return None
        try:
            kw = parse_keyword_file(kfile)
        except Exception as e:
            print(f"[loader] keyword_parser failed: {e}")
            return None
    if kw is None:
        return None

    # Find impactor PID in priority order:
    #   1. Caller-supplied explicit id
    #   2. Caller-supplied name substring match
    #   3. PART title heuristic ("impactor"/"ball"/"punch")
    #   4. Any PART carrying a non-zero *INITIAL_VELOCITY_*  (last resort,
    #      essential when the deck has empty PART titles — e.g. the
    #      KooDWITestSetRunner output of Test_Impact_A)
    pid = impactor_part_id
    if pid is None and impactor_part_name:
        pat = impactor_part_name.lower()
        for p_id, part in kw.parts.items():
            if pat in part.name.lower():
                pid = p_id
                break
    if pid is None:
        for p_id, part in kw.parts.items():
            if any(tok in part.name.lower() for tok in ["impactor", "ball", "punch"]):
                pid = p_id
                break
    if pid is None:
        vel_pid, vel_v0 = _parse_initial_velocity_any(kfile, pid=None)
        if vel_pid is not None and vel_pid in kw.parts:
            pid = vel_pid
            print(f"[loader] impactor PID auto-found from *INITIAL_VELOCITY_* card: PID={pid}")
    if pid is None or pid not in kw.parts:
        return None

    part = kw.parts[pid]
    mat = kw.materials.get(part.mid)
    density = mat.density if mat else 0.0
    young = mat.youngs_modulus if mat else 0.0
    nu = mat.poissons_ratio if mat else 0.0
    mat_type = mat.mat_type if mat else ""

    _, v0 = _parse_initial_velocity_any(kfile, pid=pid)

    # Geometry resolution — step_config.txt is the ground truth (the exact
    # radius the mesh was generated from). The motion-CSV Max_Disp_Mag
    # heuristic is a last-resort fallback only; it measures the mesh bounding
    # extent, which over-reads the true radius (e.g. an 8 mm sphere → 67 mm)
    # and inflates ρ·V mass by ~(67/8)³ ≈ 590×.
    geo = _geometry_from_step_config(step_config)
    if geo is not None:
        geo_type, radius = geo
        height = 0.0
        geo_src = "step_config"
    else:
        bbox = _bbox_from_d3plot_part(d3plot_path, pid, work_dir) if work_dir else None
        radius = bbox[0] if bbox else 0.0
        height = bbox[1] if bbox else 0.0
        # Without an authoritative type we leave it empty; volume() applies a
        # sphere fallback only when radius>0 (and a UNKNOWN badge fires if the
        # whole geometry is missing). Never silently assume a shape.
        geo_type = ""
        geo_src = "motion-bbox" if bbox else ""

    spec = ImpactorSpec(
        type=geo_type,
        radius=radius,
        height=height,
        density=density,
        youngs_modulus=young,
        poisson_ratio=nu,
        part_id=pid,
        part_name=part.name,
        mat_type=mat_type,
        initial_velocity=v0,
        geometry_source=geo_src,
    )
    print(f"[loader] impactor from .k: PID={pid} '{part.name}' MAT_{mat_type} "
          f"ρ={density:.3e} E={young:.3e} ν={nu:.3f} v₀={v0}")
    print(f"[loader] impactor geometry: type='{geo_type}' radius={radius:.4g} mm "
          f"(source: {geo_src or 'none'})")
    return spec


def _compute_contact_mask(
    rcforc_list,
    target_times: list[float],
    peak_ratio: float = 0.10,
    baseline_multiplier: float = 5.0,
    force_floor: float | None = None,
) -> list[bool]:
    """Build a per-timestep ``contact_engaged`` boolean mask from rcforc data.

    Detection criteria (both data-driven, unit-agnostic):
      1. Each interface's |F(t)| must exceed ``peak_ratio × peak |F|``
         (default 10 % — well above DampingSpring noise but still catches
         the impact pulse).
      2. AND the force must be at least ``baseline_multiplier × median |F|``
         above the pre-contact baseline (the median of the lowest 20 % of
         force samples). This rejects steady-state preload that would
         otherwise be picked up at low peak_ratio.
      3. AND the force must exceed ``force_floor`` — an **absolute** floor
         derived by the caller from the impactor's momentum scale
         (``_contact_force_floor``). Criteria 1-2 are both relative to the
         interface's own signal, so an interface carrying nothing but
         0.014 N of numerical noise still clears 10 % of its own peak and a
         free-flight run gets a bogus ``t_first_contact``. ``None`` means
         the caller could not derive the scale; the floor is then not
         applied and the run keeps the (weaker) relative-only judgement.

    Only ``side == -1`` (total) interfaces are considered when present, so
    each contact contributes once (not twice via master+slave).
    """
    if not rcforc_list or not target_times:
        return [False] * len(target_times)

    # Prefer total-side interfaces. Some binouts emit per-side rows only.
    totals = [rc for rc in rcforc_list if getattr(rc, "side", -1) == -1]
    candidates = totals if totals else list(rcforc_list)

    n = len(target_times)
    mask = [False] * n
    for rc in candidates:
        if not rc.t:
            continue
        fmag = [abs(rc.fx[k]) + abs(rc.fy[k]) + abs(rc.fz[k])
                for k in range(len(rc.t))]
        peak = max(fmag) if fmag else 0.0
        if peak <= 0:
            continue
        # Baseline = median of lowest 20 % (preload / DampingSpring noise).
        sorted_f = sorted(fmag)
        k_lo = max(1, len(sorted_f) // 5)
        baseline = sorted_f[k_lo // 2] if k_lo > 0 else 0.0
        thresh_peak = peak_ratio * peak
        thresh_base = baseline_multiplier * baseline
        thresh = max(thresh_peak, thresh_base)
        if force_floor is not None and force_floor > 0.0:
            thresh = max(thresh, float(force_floor))
        for ti, t in enumerate(target_times):
            if rc.t[0] <= t <= rc.t[-1]:
                lo, hi = 0, len(rc.t) - 1
                while lo < hi:
                    mid = (lo + hi) // 2
                    if rc.t[mid] < t:
                        lo = mid + 1
                    else:
                        hi = mid
                if fmag[lo] > thresh:
                    mask[ti] = True
    return mask


#: 접촉 힘 바닥 = 임팩터를 기록 시간 안에 세우는 데 드는 평균 힘의 1%.
#: 실측(Test_Impact_A, 8 mm 강구 1.68e-5 tonne · 4905 mm/s · 1 ms)에서
#: 평균 힘 82 N → 바닥 0.82 N. 자유비행 런의 최대 인터페이스 0.61 N 은
#: 걸러지고, 실제 접촉 런의 가장 약한 34 N 인터페이스는 살아남는다.
_CONTACT_FORCE_FLOOR_RATIO = 0.01


def _contact_force_floor(
    mass: float | None,
    incident_speed: float,
    t_record: float,
) -> float | None:
    """접촉 판정의 절대 바닥 힘. 규모를 못 구하면 None (0 이 아니다).

    ``mass × incident_speed / t_record`` 는 임팩터를 기록 구간 안에 정지시키는
    평균 힘이고, 단위계는 입력(질량·속도·시간)을 그대로 따른다. 그 1% 미만인
    인터페이스는 임팩트 물리에 기여하지 못하므로 접촉으로 세지 않는다.
    """
    try:
        m = float(mass) if mass is not None else 0.0
        v = float(incident_speed)
        t = float(t_record)
    except (TypeError, ValueError):
        return None
    if not (m > 0.0 and v > 0.0 and t > 0.0):
        return None
    if not (math.isfinite(m) and math.isfinite(v) and math.isfinite(t)):
        return None
    return _CONTACT_FORCE_FLOOR_RATIO * m * v / t


_UNIT_PRESETS = {
    "SI": {
        "id": "SI",
        "labels": {
            "acc": "m/s²", "vel": "m/s", "disp": "m",
            "stress": "Pa", "strain": "", "force": "N",
            "energy": "J", "time": "s", "mass": "kg",
        },
    },
    "ton-mm-s": {
        "id": "ton-mm-s",
        "labels": {
            "acc": "mm/s²", "vel": "mm/s", "disp": "mm",
            "stress": "MPa", "strain": "", "force": "N",
            "energy": "mJ", "time": "s", "mass": "tonne",
        },
    },
    "ton-mm-ms": {
        "id": "ton-mm-ms",
        "labels": {
            "acc": "mm/ms²", "vel": "mm/ms", "disp": "mm",
            "stress": "MPa", "strain": "", "force": "kN",
            "energy": "kJ", "time": "ms", "mass": "tonne",
        },
    },
    "g-mm-ms": {
        "id": "g-mm-ms",
        "labels": {
            "acc": "mm/ms²", "vel": "mm/ms", "disp": "mm",
            "stress": "MPa", "strain": "", "force": "N",
            "energy": "mJ", "time": "ms", "mass": "g",
        },
    },
}
_UNIT_UNKNOWN = {"id": "", "labels": {k: "" for k in _UNIT_PRESETS["SI"]["labels"]}}


def _detect_unit_system(
    density: float,
    length_sample: float | None = None,
    velocity_sample: float | None = None,
) -> dict:
    """Guess the LS-DYNA unit system from typical magnitudes.

    LS-DYNA decks are unitless — the user picks a consistent set. Density alone
    is ambiguous when the user wrote SI-style ρ (7800) into a ton-mm-s deck;
    we therefore consult ``length_sample`` (e.g. impactor radius) and
    ``velocity_sample`` (e.g. initial velocity magnitude) when available.

    ============   ============  =============  ============  ==========
    name           length        mass           time          stress
    ============   ============  =============  ============  ==========
    SI             m             kg             s             Pa
    ton-mm-s       mm            tonne (1000 kg) s            MPa
    ton-mm-ms      mm            tonne           ms            MPa
    g-mm-ms        mm            g               ms            MPa
    ============   ============  =============  ============  ==========

    Decision tree (length wins when it disagrees with density):
      length > 10           → solver length is mm  (rules out SI)
      length < 0.5  & density>=1  → SI
      density <= 1e-5       → ton-mm-s
      otherwise unknown
    """
    if density <= 0 and length_sample is None:
        return _UNIT_UNKNOWN

    # Length is the strongest single discriminator: a 57-unit "radius" cannot be 57 m.
    length_says_mm = length_sample is not None and length_sample > 10.0
    length_says_m = length_sample is not None and 0 < length_sample < 0.5

    if length_says_mm:
        return _UNIT_PRESETS["ton-mm-s"]
    if length_says_m and density >= 1.0:
        return _UNIT_PRESETS["SI"]
    if density <= 1.0e-5:
        return _UNIT_PRESETS["ton-mm-s"]
    if density >= 1.0:
        # Falls back to SI when no length disagrees, but flag is weak.
        return _UNIT_PRESETS["SI"]
    return _UNIT_UNKNOWN


def get_unit_preset(name: str) -> dict | None:
    """CLI helper — return a copy of the preset by id or None if unknown."""
    p = _UNIT_PRESETS.get(name)
    if p is None:
        return None
    return {"id": p["id"], "labels": dict(p["labels"])}


def _derive_mass_from_matsum(
    matsum,
    pid: int,
    initial_velocity_mag: float,
) -> float | None:
    """Recover impactor mass [tonne] from matsum kinetic_energy + known v₀.

    Uses the first timestep with KE > 0 and |v| > 0:
        KE = ½ m v² → m = 2·KE / v²

    Returns None if matsum lacks the part or v₀ is zero.
    """
    if matsum is None or not matsum.kinetic_energy or pid not in matsum.part_ids:
        return None
    if initial_velocity_mag <= 0:
        return None
    idx = matsum.part_ids.index(pid)
    for row in matsum.kinetic_energy:
        ke = row[idx]
        if ke > 0:
            return 2.0 * ke / (initial_velocity_mag ** 2)
    return None


def _reuse_staleness(d3plot_path: Path, work_dir: Path) -> str | None:
    """재사용하려는 deep 산출물이 입력보다 오래됐으면 사유, 아니면 None.

    d3plot 이 없으면(=지워짐) 비교 자체가 불가능하므로 None — 그때는 재사용이
    유일한 길이고, 호출부가 `_reuse` 직전에 부재를 따로 검사해
    deep-output-unverified load_issue 를 남긴다 (여기서는 판정하지 않는다).
    """
    try:
        if not d3plot_path.exists():
            return None
        d3_m = d3plot_path.stat().st_mtime_ns
        an_m = (work_dir / "analysis_result.json").stat().st_mtime_ns
    except OSError:
        return None
    if an_m < d3_m:
        return "analysis_result.json 이 d3plot 보다 오래됐다"
    motion_dir = work_dir / "motion"
    try:
        csvs = sorted(motion_dir.glob("part_*_motion.csv"))
        if csvs and min(c.stat().st_mtime_ns for c in csvs) < d3_m:
            return "motion CSV 가 d3plot 보다 오래됐다"
    except OSError:
        return None
    return None


def load_per_part_motions(
    d3plot_path: Path,
    part_ids: list[int] | None = None,
    work_dir: Path | None = None,
    threads: int = 2,
    issues: list[dict] | None = None,
) -> tuple[dict[int, PartMotion], object]:
    """Run unified_analyzer for the given parts → parse motion CSVs into PartMotion.

    Reads ALL columns (vel_x/y/z, acc_x/y/z, mag) into PartMotion. Computes
    peak_g and other derived scalars in-place.

    Returns a tuple ``(motions, d3plot_result)`` where ``d3plot_result`` is the
    raw ``koo_deep_report.core.d3plot_reader.D3plotResult`` (or None on
    failure). This exposes per-part stress/strain histories for downstream use.
    """
    try:
        from koo_deep_report.core.d3plot_reader import run_analysis, _parse_outputs
    except ImportError:
        print("[loader] koo_deep_report not importable — cannot extract per-part motion")
        return {}, None

    if work_dir is None:
        import tempfile
        work_dir = Path(tempfile.mkdtemp(prefix="koo_impact_motion_"))
    work_dir.mkdir(parents=True, exist_ok=True)

    # Reuse existing deep_report output when present: koo_deep_report already
    # ran unified_analyzer on this d3plot and dumped analysis_result.json +
    # motion/ CSVs here. Re-parsing them (a) avoids a second unified_analyzer
    # pass over the same d3plot, and (b) lets the impact report be rebuilt even
    # after the (large) d3plot has been deleted — only the deep outputs remain.
    _reuse = (
        (work_dir / "analysis_result.json").exists()
        and (work_dir / "motion").is_dir()
        and any((work_dir / "motion").glob("part_*_motion.csv"))
    )
    # 존재만 보면 안 된다 — 같은 자리에서 다시 푼 런(rerun.sh)은 d3plot 이
    # analysis_result.json 보다 새롭고, 그러면 한 위치에 옛 peak_g/응력/motion 과
    # 새 에너지흐름·solver_quality 가 섞인다. 오래됐으면 다시 돌린다.
    if _reuse:
        if not Path(d3plot_path).exists():
            # d3plot 이 없으면 신선도를 판정할 길 자체가 없다(_reuse_staleness
            # 도 None 을 돌려준다). 재사용이 유일한 길이지만 '검증하지 못했다'
            # 는 사실은 조용히 사라지면 안 된다.
            print(f"[loader] WARN  reusing UNVERIFIED deep_report output — "
                  f"d3plot 이 없어 신선도를 확인할 수 없다: {work_dir}")
            if issues is not None:
                issues.append({
                    "kind": "deep-output-unverified", "pos_name": None,
                    "exc_class": None,
                    "msg": f"{work_dir}: d3plot 이 없어 옛 deep 산출물이 지금 "
                           f"입력에서 나온 것인지 확인하지 못하고 그대로 썼다"})
        else:
            _stale_reason = _reuse_staleness(Path(d3plot_path), work_dir)
            if _stale_reason is not None:
                print(f"[loader] deep_report output is stale ({_stale_reason}) — "
                      f"rerunning unified_analyzer")
                _reuse = False
    d3plot_result = None
    if _reuse:
        try:
            # motion 은 아래에서 full-column(vel/acc 성분 포함)으로 자체 파싱
            # 하므로 skip — 이중 파싱 + 워커 내 nested ThreadPool 제거 (P2-2).
            # history 도 stress/strain 2종만 (7종 중 5종 미사용).
            d3plot_result = _parse_outputs(work_dir, parse_motion=False,
                                           series={"stress", "strain", "max_principal", "min_principal",
                                                   "max_principal_strain",
                                                   "min_principal_strain", "vm_strain"})
            print(f"[loader] reusing deep_report output (no unified_analyzer rerun): {work_dir}")
        except Exception as e:
            print(f"[loader] deep_report output reuse failed ({e}) — falling back to unified_analyzer")
            _reuse = False
    if not _reuse:
        if not Path(d3plot_path).exists():
            print(f"[loader] ERROR: d3plot missing and no reusable deep_report output in {work_dir}")
            return {}, None
        try:
            d3plot_result = run_analysis(
                d3plot_path=d3plot_path,
                output_dir=work_dir,
                part_ids=part_ids,
                threads=threads,
                verbose=False,
                # motion 은 아래 full-column 자체 파싱 사용 (P2-2 — reuse 경로와 동일)
                parse_motion=False,
                series={"stress", "strain", "max_principal", "min_principal",
                                                   "max_principal_strain",
                                                   "min_principal_strain", "vm_strain"},
            )
        except Exception as e:
            print(f"[loader] unified_analyzer failed: {e}")
            return {}, None

    motions: dict[int, PartMotion] = {}
    motion_dir = work_dir / "motion"
    if not motion_dir.exists():
        return {}, d3plot_result
    for csv_path in sorted(motion_dir.glob("part_*_motion.csv")):
        try:
            pid = int(csv_path.stem.split("_")[1])
        except (ValueError, IndexError):
            continue
        pm = PartMotion(part_id=pid)
        try:
            with open(csv_path, encoding="utf-8") as f:
                rdr = csv.DictReader(f)
                for _i, row in enumerate(rdr):
                    def fv(k):
                        try:
                            return float(row.get(k, 0) or 0)
                        except ValueError:
                            return 0.0
                    if _i == 0 and _motion_csv_is_absolute(row):
                        # 옛 형식 CSV 에서만 t=0 행이 파트 중심의 절대 좌표다.
                        # 지금 작성기는 변위를 쓰므로 여기서는 채워지지 않는다.
                        pm.centroid0 = (fv("Avg_Disp_X"), fv("Avg_Disp_Y"),
                                        fv("Avg_Disp_Z"))
                    pm.times.append(fv("Time"))
                    pm.disp_x.append(fv("Avg_Disp_X"))
                    pm.disp_y.append(fv("Avg_Disp_Y"))
                    pm.disp_z.append(fv("Avg_Disp_Z"))
                    pm.disp_mag.append(fv("Avg_Disp_Mag"))
                    pm.vel_x.append(fv("Avg_Vel_X"))
                    pm.vel_y.append(fv("Avg_Vel_Y"))
                    pm.vel_z.append(fv("Avg_Vel_Z"))
                    pm.vel_mag.append(fv("Avg_Vel_Mag"))
                    pm.acc_x.append(fv("Avg_Acc_X"))
                    pm.acc_y.append(fv("Avg_Acc_Y"))
                    pm.acc_z.append(fv("Avg_Acc_Z"))
                    pm.acc_mag.append(fv("Avg_Acc_Mag"))
        except OSError:
            continue
        # 시각 축 검사 — Time 은 소수 6자리 고정(1 µs)이라 출력 간격이 그보다
        # 촘촘하면 상태들이 같은 시각을 갖는다. 그대로 두면 FFT 가 0 간격을
        # 버리고 남은 것만 평균내 표본율을 간격비만큼 잘못 잡는다(20 kHz → 2 kHz).
        _n_dup = sum(1 for a, b in zip(pm.times, pm.times[1:]) if b <= a)
        if _n_dup > 0:
            pm.time_issue = (
                f"motion CSV 시각이 단조증가하지 않는다 — {_n_dup}/{len(pm.times) - 1} "
                f"구간이 중복(Time 이 소수 6자리 고정이라 1 µs 미만 간격은 뭉개진다). "
                f"주파수 분석(FFT/SRS)은 표본율을 알 수 없어 내보내지 않는다")
        # Derived scalar summaries — directly from real CSV (no synthetic differentiation)
        if pm.acc_mag:
            i_max = max(range(len(pm.acc_mag)), key=lambda i: pm.acc_mag[i])
            pm.peak_g = float(pm.acc_mag[i_max])
            pm.t_peak_g = float(pm.times[i_max])
            pm.peak_g_xyz = (
                float(pm.acc_x[i_max]) if pm.acc_x else 0.0,
                float(pm.acc_y[i_max]) if pm.acc_y else 0.0,
                float(pm.acc_z[i_max]) if pm.acc_z else 0.0,
            )
        # peak_disp = true displacement from initial position (NOT raw
        # disp_mag, which the unified_analyzer emits as the part centroid's
        # distance from the global origin).
        if pm.disp_x and pm.disp_y and pm.disp_z:
            x0, y0, z0 = pm.disp_x[0], pm.disp_y[0], pm.disp_z[0]
            pm.peak_disp = float(max(
                math.sqrt((x - x0) ** 2 + (y - y0) ** 2 + (z - z0) ** 2)
                for x, y, z in zip(pm.disp_x, pm.disp_y, pm.disp_z)
            ))
        elif pm.disp_mag:
            pm.peak_disp = float(max(pm.disp_mag) - pm.disp_mag[0])
        if pm.vel_mag:
            pm.peak_vel = float(max(pm.vel_mag))
        motions[pid] = pm
    # 빌드 기록이 없는(2026-09 이전) 분석기는 가속도를 속도의 차분으로 냈다. 솔버는 종료 때
    # 상태를 하나 더 쓰므로 마지막 간격만 짧고, 그 차분이 최대 가속도로 뽑힌다.
    if _reuse and issues is not None and not (getattr(d3plot_result, "metadata", None) or {}).get("tool_commit"):
        spikes = {}
        for pid, pm in motions.items():
            a, t = pm.acc_mag, pm.times
            if len(a) > 3 and t[-1] - t[-2] < 0.5 * (t[-2] - t[-3]) and a[-1] > max(a[:-1]) > 0:
                spikes[pid] = a[-1] / max(a[:-1])
        if spikes:
            issues.append({
                "kind": "motion-end-spike", "pos_name": None, "exc_class": None,
                "msg": f"part {', '.join(str(p) for p in sorted(spikes))} — 최대 가속도가 해석 종료 때의 짧은 "
                       f"마지막 간격에서 나왔다(그 점을 빼면 최대 {max(spikes.values()):.1f}배 작아진다). 빌드 기록이 없는 "
                       f"옛 분석기 산출물을 재사용한 탓이다 — {work_dir} 를 치우고 다시 만들면 바로잡힌다"})
    return motions, d3plot_result


def _read_full_history_csv(
    out_dir,
    sub: str,
    pid: int,
    quantity: str,
    column: str,
) -> tuple[list[float], list[float]] | None:
    """``<out_dir>/<sub>/part_<pid>_<quantity>.csv`` 를 (times, max) 로 읽는다.

    unified_analyzer 가 JSON 과 **같은 폴더**에 쓰는 전해상도 이력이다. 파일이
    없거나 한 줄도 못 읽으면 None — 빈 배열(=0 위장)을 돌려주지 않는다.
    """
    if out_dir is None:
        return None
    csv_path = Path(out_dir) / sub / f"part_{pid}_{quantity}.csv"
    if not csv_path.exists():
        return None
    times: list[float] = []
    vals: list[float] = []
    try:
        with open(csv_path, encoding="utf-8") as f:
            rdr = csv.DictReader(f)
            if not rdr.fieldnames or column not in rdr.fieldnames:
                return None
            for row in rdr:
                try:
                    t = float(row["Time"])
                    v = float(row[column])
                except (TypeError, ValueError, KeyError):
                    continue
                if not (math.isfinite(t) and math.isfinite(v)):
                    continue
                times.append(t)
                vals.append(v)
    except OSError:
        return None
    if not times:
        return None
    return times, vals


def _extract_part_stress_strain(d3plot_result) -> dict[int, dict]:
    """Per-part peak stress/strain + time-series from D3plotResult.

    Returns dict[part_id] = {
        "peak_stress": float (MPa),
        "peak_strain": float,
        "stress_times": list[float],
        "stress_values": list[float],   # max-of-elements per timestep
        "stress_max_series": list[float],
        "strain_times": list[float],
        "strain_values": list[float],
    }

    Uses ``D3plotResult.stress[*]`` and ``.strain[*]`` which are
    ``PartTimeSeries`` (one entry per part with ``global_max`` and
    ``data=[{t, max, min, avg}, ...]``).
    """
    out: dict[int, dict] = {}
    if d3plot_result is None:
        return out

    # 잘림 판정 기준 — 상태 수. 옛 unified_analyzer 는 analysis_result.json 의
    # 시계열을 앞 10 + 뒤 10 점으로 자르고 가운데를 "...(omitted N entries)..."
    # 문자열로 대체했는데, koo_deep_report 의 _parse_series 가 그 표식을 버려
    # 여기서는 20 점짜리 멀쩡한 배열로 보인다. num_states 와 대조해야 알 수 있다.
    try:
        n_states = int(getattr(d3plot_result, "num_states", 0) or 0)
    except (TypeError, ValueError):
        n_states = 0
    out_dir = getattr(d3plot_result, "output_dir", None)

    def _series_to_lists(ts):
        """Convert PartTimeSeries.data → (times, max_values).

        The unified_analyzer JSON uses the full word "time" for the
        timestamp key, NOT a single "t". Accept either to stay robust
        against legacy outputs.
        """
        times = []
        maxes = []
        for d in ts.data or []:
            if not isinstance(d, dict):
                continue
            t = d.get("time", d.get("t"))
            mx = d.get("max")
            if t is None:
                continue
            try:
                times.append(float(t))
                maxes.append(float(mx) if mx is not None else 0.0)
            except (ValueError, TypeError):
                continue
        return times, maxes

    for s in getattr(d3plot_result, "stress", []) or []:
        pid = getattr(s, "part_id", None)
        if pid is None:
            continue
        st_t, st_m = _series_to_lists(s)
        rec = out.setdefault(int(pid), {})
        gm = getattr(s, "global_max", None)
        rec["peak_stress"] = float(gm) if gm is not None else None   # 전 구간 미계측 — 값 없음(0 MPa 가 아니다)
        rec["stress_unit"] = getattr(s, "unit", "") or ""
        if n_states > 0 and len(st_t) < n_states:
            # 잘렸다 — 전해상도 CSV 로 되읽는다 (지금 작성기의 CSV 는
            # defaultfloat·유효숫자 10자리다, fce37bf).
            full = _read_full_history_csv(
                out_dir, "stress", int(pid), "von_mises", "Max_von_mises")
            if full is not None and len(full[0]) > len(st_t):
                rec["stress_times"], rec["stress_max_series"] = full
                rec["stress_ts_source"] = "csv"
            else:
                # 20 점짜리 곡선을 '진짜 이력' 으로 내보내지 않는다.
                rec["stress_times"] = None
                rec["stress_max_series"] = None
                rec["stress_ts_issue"] = (
                    f"analysis_result.json 응력 이력이 잘림 "
                    f"({len(st_t)}/{n_states}) — 전해상도 "
                    f"stress/part_{int(pid)}_von_mises.csv 도 없어 시계열을 뺐다")
        else:
            rec["stress_times"] = st_t
            rec["stress_max_series"] = st_m
            rec["stress_ts_source"] = "json"

    for s in getattr(d3plot_result, "strain", []) or []:
        pid = getattr(s, "part_id", None)
        if pid is None:
            continue
        sn_t, sn_m = _series_to_lists(s)
        rec = out.setdefault(int(pid), {})
        gm = getattr(s, "global_max", None)
        rec["peak_strain"] = float(gm) if gm is not None else None   # 전 구간 미계측 — 값 없음
        gmin = getattr(s, "global_min", None)
        rec["strain_min"] = float(gmin) if gmin is not None else None   # 음수면 그 칸은 ε_p 가 아니다(_plastic_strain_or_none)
        if n_states > 0 and len(sn_t) < n_states:
            # 잘렸다 — 응력과 같이 전해상도 CSV 로 되읽는다. '변형률 CSV 는
            # 소수 6자리 고정이라 대체 불가' 라던 옛 근거는 fce37bf 가
            # 없앴다 (작성기 CSV 가 defaultfloat·유효숫자 10자리다).
            full = _read_full_history_csv(
                out_dir, "strain", int(pid),
                "eff_plastic_strain", "Max_eff_plastic_strain")
            if full is not None and len(full[0]) > len(sn_t):
                rec["strain_times"], rec["strain_max_series"] = full
                rec["strain_ts_source"] = "csv"
            else:
                # 20 점짜리 곡선을 '진짜 이력' 으로 내보내지 않는다.
                rec["strain_times"] = None
                rec["strain_max_series"] = None
                rec["strain_ts_issue"] = (
                    f"analysis_result.json 변형률 이력이 잘림 "
                    f"({len(sn_t)}/{n_states}) — 전해상도 "
                    f"strain/part_{int(pid)}_eff_plastic_strain.csv 로도 "
                    f"복구하지 못해 시계열을 뺐다")
        else:
            rec["strain_times"] = sn_t
            rec["strain_max_series"] = sn_m
            rec["strain_ts_source"] = "json"

    # 주응력/주변형률/등가변형률 — 산출물에 있을 때만 채운다.
    # 없으면 키 자체를 넣지 않아 소비자가 '미기록' 과 '0' 을 구분할 수 있다.
    # σ3/ε3 는 압축측이라 global_min 이 최악값이다.
    for attr, key, use_min in (
        ("max_principal", "peak_principal_stress", False),
        ("min_principal", "min_principal_stress", True),
        ("max_principal_strain", "peak_principal_strain", False),
        ("min_principal_strain", "min_principal_strain", True),
        ("vm_strain", "peak_vm_strain", False),
    ):
        for s in getattr(d3plot_result, attr, []) or []:
            pid = getattr(s, "part_id", None)
            if pid is None:
                continue
            v = getattr(s, "global_min" if use_min else "global_max", None)
            if v is None:
                continue
            out.setdefault(int(pid), {})[key] = float(v)

    return out


def load_impactor_trajectory_from_d3plot(
    d3plot_path: Path,
    impactor_part_id: int | None = None,
    impactor_part_name: str | None = None,
    work_dir: Path | None = None,
    threads: int = 2,
    impactor_mass: float | None = None,
) -> ImpactorTrajectory | None:
    """Extract impactor trajectory directly from a d3plot via unified_analyzer.

    Calls ``koo_deep_report.core.d3plot_reader.run_analysis`` with the impactor
    part id and parses the resulting ``motion/part_<id>_motion.csv`` for full
    directional velocity (vx, vy, vz) data.

    Returns None if d3plot doesn't exist or extraction fails.
    """
    if not d3plot_path.exists():
        return None
    if impactor_part_id is None:
        impactor_part_id = _find_impactor_part_id(d3plot_path, impactor_part_name)
        if impactor_part_id is None:
            print(f"[loader] could not find impactor part in {d3plot_path}")
            return None

    try:
        from koo_deep_report.core.d3plot_reader import run_analysis
    except ImportError:
        print("[loader] koo_deep_report not importable — cannot run d3plot extraction")
        return None

    if work_dir is None:
        import tempfile
        work_dir = Path(tempfile.mkdtemp(prefix="koo_impact_traj_"))
    work_dir.mkdir(parents=True, exist_ok=True)

    try:
        run_analysis(
            d3plot_path=d3plot_path,
            output_dir=work_dir,
            part_ids=[impactor_part_id],
            threads=threads,
            verbose=False,
        )
    except Exception as e:
        print(f"[loader] unified_analyzer failed: {e}")
        return None

    motion_csv = work_dir / "motion" / f"part_{impactor_part_id}_motion.csv"
    if not motion_csv.exists():
        print(f"[loader] motion CSV not found: {motion_csv}")
        return None

    # Parse motion CSV → ImpactorTrajectory
    traj = ImpactorTrajectory()
    with open(motion_csv) as f:
        rdr = csv.DictReader(f)
        for row in rdr:
            try:
                traj.times.append(float(row["Time"]))
                traj.pos_x.append(float(row["Avg_Disp_X"]))
                traj.pos_y.append(float(row["Avg_Disp_Y"]))
                traj.pos_z.append(float(row["Avg_Disp_Z"]))
                vx = float(row.get("Avg_Vel_X", 0))
                vy = float(row.get("Avg_Vel_Y", 0))
                vz = float(row.get("Avg_Vel_Z", 0))
                traj.vel_x.append(vx)
                traj.vel_y.append(vy)
                traj.vel_z.append(vz)
                # KE per step. When ``impactor_mass`` is unknown, we store
                # the mass-normalised energy ½v² — units (mm/s)². The matsum
                # override block below replaces this with absolute KE from
                # binout (the authoritative source) when available.
                v_sq = vx * vx + vy * vy + vz * vz
                if impactor_mass is None:
                    traj.ke.append(0.5 * v_sq)
                else:
                    traj.ke.append(0.5 * impactor_mass * v_sq)
                traj.contact_engaged.append(False)  # will derive from rcforc separately
            except (KeyError, ValueError):
                continue

    if not traj.times:
        return None

    # Use binout matsum kinetic_energy if available for proper KE scaling
    parent = d3plot_path.parent
    try:
        from koo_deep_report.core.binout_reader import parse_binout
        binout = None
        for cand in ["binout0000", "binout"]:
            if (parent / cand).exists():
                binout = parse_binout(parent / cand)
                break
        if binout and binout.matsum and impactor_part_id in binout.matsum.part_ids:
            idx = binout.matsum.part_ids.index(impactor_part_id)
            ms_t = binout.matsum.t
            ke_series = [row[idx] for row in binout.matsum.kinetic_energy]
            # Interpolate matsum KE to trajectory times if mismatched
            if len(ms_t) >= 2 and abs(ms_t[-1] - traj.times[-1]) < 0.1 * abs(ms_t[-1] or 1):
                # Simple linear interp on traj.times grid
                interp_ke = []
                for t in traj.times:
                    j = 0
                    while j < len(ms_t) - 1 and ms_t[j + 1] < t:
                        j += 1
                    if j >= len(ms_t) - 1:
                        interp_ke.append(ke_series[-1])
                    else:
                        dt = ms_t[j + 1] - ms_t[j] or 1
                        f = (t - ms_t[j]) / dt
                        interp_ke.append(ke_series[j] + f * (ke_series[j + 1] - ke_series[j]))
                traj.ke = interp_ke
            else:
                # fallback: take last value as final, first as initial
                pass
    except Exception:
        pass

    # Derive contact_engaged from rcforc if available
    try:
        if 'binout' in locals() and binout and binout.rcforc:
            _v_inc = max(
                (math.sqrt(vx * vx + vy * vy + vz * vz)
                 for vx, vy, vz in zip(traj.vel_x, traj.vel_y, traj.vel_z)),
                default=0.0,
            )
            traj.contact_engaged = _compute_contact_mask(
                binout.rcforc, traj.times,
                force_floor=_contact_force_floor(
                    impactor_mass, _v_inc, traj.times[-1] - traj.times[0]),
            )
    except Exception:
        pass

    _compute_trajectory_summaries(traj)
    return traj


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

def load_impact_report(test_dir: Path) -> ImpactReport:
    """Walk a multi-face DWI test directory → ImpactReport."""
    test_dir = Path(test_dir)
    scenario = load_scenario(test_dir / "scenario.json")
    manifest = load_manifest(test_dir / "manifest.json")

    sim_params = scenario.get("simulation_params", {}) if scenario else {}
    impactor = _build_impactor(sim_params)

    faces = _build_faces(scenario)
    face_dirs = _discover_face_dirs(test_dir)

    # If scenario lacks faces, derive from on-disk folders using FACE_STANDARD
    if not faces:
        faces = [FACE_STANDARD[c] for c in face_dirs if c in FACE_STANDARD]

    positions_by_face: dict[str, list[ImpactPosition]] = {}
    results: list[PairResult] = []
    part_registry: dict[int, PartInfo] = {}
    impactor_trajectories: dict[str, ImpactorTrajectory] = {}

    face_codes = [f.code for f in faces] or list(face_dirs.keys())
    print(f"[loader] Discovered {len(face_codes)} face(s): {', '.join(face_codes)}")

    for face_code in face_codes:
        face_dir = face_dirs.get(face_code)
        if face_dir is None or not face_dir.exists():
            print(f"[loader] WARN  face {face_code}: directory not found, skipping")
            positions_by_face[face_code] = []
            continue

        run_dirs = sorted(d for d in face_dir.iterdir() if d.is_dir() and d.name.startswith("Run_"))
        print(f"[loader] face {face_code}: {len(run_dirs)} run(s)")

        face_positions: list[ImpactPosition] = []
        for run_dir in run_dirs:
            pos = _parse_position_from_run(run_dir, face_code)
            if pos is None:
                continue
            face_positions.append(pos)

            analysis_json = run_dir / "analysis_result.json"
            analysis = load_part_result(analysis_json)
            if not analysis:
                continue
            _build_part_info_from_result(analysis, part_registry)

            # Load shared trajectory once per run; attach the same instance to
            # every PairResult of this run (and store in the report-level dict).
            traj = load_impactor_trajectory(run_dir)
            if traj is not None:
                impactor_trajectories[pos.pos_id] = traj

            run_pairs = _pair_results_from_run(analysis, face_code, pos)
            if traj is not None:
                for pr in run_pairs:
                    pr.impactor_trajectory = traj
            results.extend(run_pairs)
        positions_by_face[face_code] = face_positions

    parts = [part_registry[pid] for pid in sorted(part_registry)]
    print(f"[loader] Total: {len(parts)} part(s), {len(results)} pair result(s)")

    return ImpactReport(
        project_name=scenario.get("project_name", test_dir.name),
        impactor=impactor,
        generation_mode=sim_params.get("generation_mode", ""),
        boundary_distance=float(sim_params.get("boundary_distance", 0.0)),
        offset_distance=float(sim_params.get("offset_distance", 0.0)),
        faces=faces,
        positions_by_face=positions_by_face,
        parts=parts,
        results=results,
        findings=[],
        sim_params=sim_params,
        doe_config=manifest if manifest else {},
        test_dir=str(test_dir.resolve()),
        impactor_trajectories=impactor_trajectories,
    )


# ---------------------------------------------------------------------------
# Single d3plot mode — for ball-drop / one-shot impact tests
# ---------------------------------------------------------------------------

def load_single_d3plot_report(
    d3plot_path: Path,
    project_name: str | None = None,
    impactor_part_name: str | None = None,
    face_code: str | None = None,
    work_dir: Path | None = None,
    threads: int = 2,
    step_config: dict | None = None,
) -> ImpactReport:
    """Wrap a single d3plot as a 1-position ImpactReport (testing/demo path).

    Useful for validating the d3plot integration without a full multi-face DOE.
    Inflates one d3plot into a single (face=F2, position at origin) report.

    Returns an ImpactReport ready for analyzer.analyze() + html generation.
    """
    d3plot_path = Path(d3plot_path).resolve()
    # d3plot may be absent IF a reusable deep_report output (analysis_result.json
    # + motion/) is available in work_dir — load_per_part_motions reuses it and
    # never touches the d3plot. Only hard-fail when neither source exists.
    _reusable_deep = bool(
        work_dir is not None
        and (Path(work_dir) / "analysis_result.json").exists()
        and (Path(work_dir) / "motion").is_dir()
    )
    if not d3plot_path.exists() and not _reusable_deep:
        raise FileNotFoundError(
            f"d3plot not found and no reusable deep_report output: {d3plot_path}"
        )

    parent = d3plot_path.parent
    if project_name is None:
        project_name = parent.name

    # 1) Parse keyword file ONCE (~7MB 구조 파싱 — 과거엔 impactor 빌드와
    #    kw_data 용으로 2회 파싱했음, P2-1). 결과를 impactor 빌더에 전달.
    kw_data = None
    kfile = _find_keyword_file(d3plot_path)
    try:
        from koo_deep_report.core.keyword_parser import parse_keyword_file
        if kfile is not None:
            kw_data = parse_keyword_file(kfile)
    except Exception as e:
        print(f"[loader] keyword_parser unavailable: {e}")

    impactor_spec = _build_impactor_from_keyword(
        d3plot_path, impactor_part_name=impactor_part_name,
        work_dir=work_dir, step_config=step_config,
        kw=kw_data, kfile=kfile,
    )
    impactor_pid: int | None = impactor_spec.part_id if impactor_spec else None
    if impactor_pid is None:
        # Fallback to the older name-only heuristic
        impactor_pid = _find_impactor_part_id(d3plot_path, impactor_part_name)
        if impactor_pid is None:
            print(f"[loader] WARN  impactor part not found in keyword file")

    # 2) Run unified_analyzer once for ALL parts → motion CSVs

    part_ids_to_extract: list[int] | None = None
    if kw_data and kw_data.parts:
        part_ids_to_extract = sorted(kw_data.parts.keys())

    if work_dir is None:
        import tempfile
        work_dir = Path(tempfile.mkdtemp(prefix="koo_impact_single_"))
    work_dir = Path(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)

    # load_per_part_motions reuses an existing deep_report output in work_dir
    # when present (logs "reusing deep_report output"); otherwise it runs
    # unified_analyzer. Either way it returns per-part motions + d3plot_result.
    print(f"[loader] extracting per-part motion for parts={part_ids_to_extract or 'auto'}")
    # 실패는 구조화 기록 → 리포트 load_issues 로 (stdout 소멸 금지, P1b)
    load_issues: list[dict] = []
    motions, d3plot_result = load_per_part_motions(
        d3plot_path=d3plot_path,
        part_ids=part_ids_to_extract,
        work_dir=work_dir,
        threads=threads,
        issues=load_issues,
    )
    stress_strain = _extract_part_stress_strain(d3plot_result)

    # Refresh impactor bbox from motion CSV now that work_dir is populated —
    # BUT only when step_config gave no authoritative geometry. step_config's
    # Dimension is the exact mesh-generation radius; the motion-CSV bbox
    # over-reads it (8 mm sphere → 67 mm → ρ·V mass ~590× too large) and must
    # never overwrite a known-good value.
    _has_step_geo = _geometry_from_step_config(step_config) is not None
    if (
        not _has_step_geo
        and impactor_spec is not None
        and impactor_pid is not None
        and impactor_pid in motions
    ):
        bbox = _bbox_from_d3plot_part(d3plot_path, impactor_pid, work_dir)
        if bbox is not None:
            impactor_spec.radius, impactor_spec.height = bbox
            impactor_spec.geometry_source = "motion-bbox"
            print(f"[loader] impactor radius from motion-CSV bbox = {bbox[0]:.4g} mm "
                  f"(no step_config geometry — value may be over-read)")

    # 3) Binout: matsum/rcforc + mass derivation
    bin_data = load_binout_energy(parent)
    matsum = bin_data.get("matsum")
    rcforc = bin_data.get("rcforc") or []
    _bin_err = bin_data.get("error")
    if _bin_err:
        load_issues.append({"kind": "binout", "pos_name": None,
                            "exc_class": _bin_err.get("class"),
                            "msg": _bin_err.get("msg", "")})

    # 잘린 analysis_result.json 때문에 시계열을 뺀 파트 — 파트 목록과 사유를
    # 한 건으로 묶어 남긴다 (25 파트면 Finding 25 건이 되지 않게).
    for _key, _label in (("stress_ts_issue", "stress"), ("strain_ts_issue", "strain")):
        _hit = sorted(p for p, rec in stress_strain.items() if rec.get(_key))
        if _hit:
            load_issues.append({
                "kind": "history-truncated", "pos_name": None,
                "exc_class": _label,
                "msg": f"part {', '.join(str(p) for p in _hit)} — "
                       + str(stress_strain[_hit[0]][_key])})

    impactor_mass: float | None = None
    v0_mag = 0.0
    if impactor_spec is not None and impactor_pid is not None:
        v0 = impactor_spec.initial_velocity
        v0_mag = math.sqrt(v0[0] ** 2 + v0[1] ** 2 + v0[2] ** 2)
        impactor_mass = _derive_mass_from_matsum(matsum, impactor_pid, v0_mag)
        if impactor_mass is None and impactor_spec.density > 0 and impactor_spec.volume > 0:
            impactor_mass = impactor_spec.density * impactor_spec.volume
        if impactor_mass is not None:
            impactor_spec.mass_override = impactor_mass
            print(f"[loader] impactor mass = {impactor_mass:.4e} tonne "
                  f"(from {'matsum KE/v²' if matsum else 'ρ·V'})")

    # 4) Build impactor trajectory using REAL mass (not placeholder 1.0)
    traj = ImpactorTrajectory()
    if impactor_pid is not None and impactor_pid in motions:
        pm = motions[impactor_pid]
        traj.times = list(pm.times)
        traj.pos_x = list(pm.disp_x)
        traj.pos_y = list(pm.disp_y)
        traj.pos_z = list(pm.disp_z)
        traj.vel_x = list(pm.vel_x)
        traj.vel_y = list(pm.vel_y)
        traj.vel_z = list(pm.vel_z)
        # KE in absolute units only if mass is known. Otherwise store the
        # mass-normalised ½v² (the matsum override below replaces both).
        if impactor_mass is not None:
            traj.ke = [0.5 * impactor_mass * (vx * vx + vy * vy + vz * vz)
                       for vx, vy, vz in zip(pm.vel_x, pm.vel_y, pm.vel_z)]
        else:
            traj.ke = [0.5 * (vx * vx + vy * vy + vz * vz)
                       for vx, vy, vz in zip(pm.vel_x, pm.vel_y, pm.vel_z)]
        traj.contact_engaged = [False] * len(traj.times)

        # Override KE with binout matsum if present (authoritative)
        if matsum and impactor_pid in matsum.part_ids:
            idx = matsum.part_ids.index(impactor_pid)
            ms_t = matsum.t
            ke_series = [row[idx] for row in matsum.kinetic_energy]
            if len(ms_t) >= 2 and len(traj.times) >= 1:
                interp = []
                for t in traj.times:
                    j = 0
                    while j < len(ms_t) - 1 and ms_t[j + 1] < t:
                        j += 1
                    if j >= len(ms_t) - 1:
                        interp.append(ke_series[-1])
                    else:
                        dt = ms_t[j + 1] - ms_t[j] or 1
                        f = (t - ms_t[j]) / dt
                        interp.append(ke_series[j] + f * (ke_series[j + 1] - ke_series[j]))
                traj.ke = interp

        # Derive contact_engaged from rcforc (data-driven, unit-agnostic).
        if rcforc:
            _floor = _contact_force_floor(
                impactor_mass, v0_mag,
                (traj.times[-1] - traj.times[0]) if traj.times else 0.0)
            if _floor is None:
                load_issues.append({
                    "kind": "contact-floor-unavailable", "pos_name": None,
                    "exc_class": None,
                    "msg": "임팩터 질량·초기속도를 못 구해 접촉 힘 절대 바닥을 "
                           "적용하지 못했다 — 노이즈 인터페이스가 접촉으로 "
                           "잡힐 수 있다"})
            traj.contact_engaged = _compute_contact_mask(
                rcforc, traj.times, force_floor=_floor)

        _compute_trajectory_summaries(traj)

    # 5) Build parts list from keyword file (authoritative) or matsum fallback
    parts: list[PartInfo] = []
    if kw_data and kw_data.parts:
        for pid in sorted(kw_data.parts.keys()):
            part = kw_data.parts[pid]
            mat = kw_data.materials.get(part.mid)
            mat_label = (mat.mat_type if mat else "") or ""
            parts.append(PartInfo(
                part_id=pid,
                part_name=part.name,
                group=mat_label or PartInfo.extract_group(part.name),
            ))
    elif matsum:
        for pid, pname in zip(matsum.part_ids, matsum.part_names):
            parts.append(PartInfo(part_id=int(pid), part_name=pname,
                                  group=PartInfo.extract_group(pname)))
    if not parts:
        parts = [PartInfo(part_id=1, part_name="Part_1", group="Default")]

    # 6) Single position. Face code is derived from the impactor's initial
    # velocity direction (the face whose outward normal opposes v₀). The
    # caller can still force a specific face via the ``face_code`` argument.
    if face_code is None and impactor_spec is not None:
        face_code = _face_code_from_velocity(impactor_spec.initial_velocity)
    if face_code is None or face_code not in FACE_STANDARD:
        # No initial velocity data and no caller override — emit an explicit
        # "Unknown" face rather than a hardcoded fallback. Direction-zero
        # orientation reflects the absence of derivable data.
        face_code = "FX"
        face = FaceOrientation(code="FX", name="Unknown", yaw=0.0, pitch=0.0, roll=0.0)
        print(f"[loader] WARN  face could not be derived from v₀ — labelled 'FX/Unknown'")
    else:
        face = FACE_STANDARD[face_code]
        print(f"[loader] face auto-detected from v₀: {face_code} ({face.name})")
    # 타격 좌표. 종전에는 임팩터 궤적의 pos_x[0]/pos_y[0] 를 썼는데, 그 값은
    # 이제 변위라 언제나 (0,0) 이다 — 모든 단일 d3plot 보고서가 원점 타격으로
    # 그려졌다. step_config 의 LocationX/Y 가 유일한 권위이며, 없으면 못 구한
    # 것이라 사유를 남긴다 (0.0 은 표시용 자리값이지 측정값이 아니다).
    _loc_x = _loc_y = None
    if step_config:
        for _k, _dst in (("LocationX", "x"), ("LocationY", "y")):
            try:
                _v = float(step_config.get(_k))
            except (TypeError, ValueError):
                _v = None
            if _dst == "x":
                _loc_x = _v
            else:
                _loc_y = _v
    if _loc_x is None or _loc_y is None:
        load_issues.append({
            "kind": "impact-xy-unknown", "pos_name": None, "exc_class": None,
            "msg": "타격 좌표(LocationX/Y)를 구할 수 없다 — step_config.txt 가 없고 "
                   "motion CSV 의 t=0 행은 변위라 좌표를 주지 못한다. "
                   "위치 지도의 (0,0) 은 자리값이지 측정값이 아니다"})
    pos = ImpactPosition(
        pos_id=f"{face_code}_P_0001",
        face=face_code,
        x=_loc_x if _loc_x is not None else 0.0,
        y=_loc_y if _loc_y is not None else 0.0,
        run_dir=parent,
        xy_source=("step_config" if (_loc_x is not None and _loc_y is not None) else ""),
    )

    results: list[PairResult] = []
    _no_motion: list[int] = []
    # 재료가 ε_p 를 정의하나 — deep keyword_parser 의 판정(has_plasticity) 하나를 쓴다. 아는 파트만(True · False), 모르면 키가 없다
    part_plasticity: dict[int, bool] = {}
    for _pid, _part in ((kw_data.parts if kw_data else {}) or {}).items():
        _mat = kw_data.materials.get(_part.mid)
        _hp = getattr(_mat, "has_plasticity", None) if _mat is not None else None
        if _hp is not None:
            part_plasticity[int(_pid)] = bool(_hp)
    strain_negative: list[list] = []
    for p in parts:
        pm = motions.get(p.part_id)
        ss = stress_strain.get(p.part_id, {})
        if pm is None:
            _no_motion.append(p.part_id)
        # 응력 이력이 없으면 None — 0 도, matsum 내부에너지(mJ)도 아니다.
        # 옛 코드는 IE 를 peak_stress 자리에 넣어 MPa 라벨 아래 전시했다
        # (실측 part 1 = 20.96 mJ 가 '20.96 MPa' 로 읽혔다). IE 는 단위가
        # 다르므로 peak_internal_energy 로 따로 싣는다.
        peak_stress = ss.get("peak_stress")
        peak_stress = float(peak_stress) if peak_stress is not None else None
        peak_strain = ss.get("peak_strain")
        peak_strain = float(peak_strain) if peak_strain is not None else None
        peak_strain, _why = _plastic_strain_or_none(peak_strain, ss.get("strain_min"), part_plasticity.get(p.part_id))
        if _why == "negative":
            strain_negative.append([pos.pos_id, p.part_id])
        peak_ie = None
        if matsum and p.part_id in matsum.part_ids:
            _idx = matsum.part_ids.index(p.part_id)
            _ies = [row[_idx] for row in matsum.internal_energy]
            peak_ie = float(max(_ies)) if _ies else None

        # Stress time series: real (times + max-per-step), else empty
        stress_ts = TimeSeriesData(
            times=list(ss.get("stress_times") or []),
            max_values=list(ss.get("stress_max_series") or []),
        )

        results.append(PairResult(
            face=face_code,
            position=pos,
            part_id=p.part_id,
            peak_g=float(pm.peak_g) if pm else None,
            peak_stress=peak_stress,
            peak_strain=peak_strain,
            peak_internal_energy=peak_ie,
            peak_principal_stress=ss.get("peak_principal_stress"),
            min_principal_stress=ss.get("min_principal_stress"),
            peak_principal_strain=ss.get("peak_principal_strain"),
            min_principal_strain=ss.get("min_principal_strain"),
            peak_vm_strain=ss.get("peak_vm_strain"),
            peak_disp=float(pm.peak_disp) if pm else None,
            peak_vel=float(pm.peak_vel) if pm else None,
            stress_ts=stress_ts,
            impactor_trajectory=traj,
            part_motion=pm,
        ))

    # 시각 축 결함 — 주파수 분석이 왜 비는지 화면에서 읽을 수 있게.
    _time_bad = sorted(pid for pid, m in motions.items() if m.time_issue)
    if _time_bad:
        load_issues.append({
            "kind": "motion-time-resolution", "pos_name": None, "exc_class": None,
            "msg": f"part {', '.join(str(p) for p in _time_bad)} — "
                   + str(motions[_time_bad[0]].time_issue)})

    # 측정 결측을 구조화 기록 — 화면에서 '0 G 로 통과' 로 읽히지 않게.
    if not motions:
        load_issues.append({
            "kind": "motion-extraction-failed", "pos_name": None,
            "exc_class": None,
            "msg": f"unified_analyzer 가 motion CSV 를 하나도 내놓지 못했다 "
                   f"({d3plot_path}) — 이 런의 peak_g/peak_disp/peak_vel 은 전부 미계측"})
    elif _no_motion:
        load_issues.append({
            "kind": "motion-missing", "pos_name": None, "exc_class": None,
            "msg": "motion CSV 없는 파트 "
                   + ", ".join(str(p) for p in _no_motion)
                   + " — peak_g/peak_disp/peak_vel 미계측(0 아님)"})

    # 7) Fallback ImpactorSpec when keyword parsing failed: leave geometry
    # type empty rather than assuming "Sphere"; all numeric fields stay 0.0.
    if impactor_spec is None:
        impactor_spec = ImpactorSpec(type="")
        print("[loader] WARN  ImpactorSpec empty (no keyword data); type left as ''")

    impactor_trajectories = {pos.pos_id: traj}
    part_motions_keyed = {(pos.pos_id, pid): pm for pid, pm in motions.items()}

    # solver_quality 감사를 여기(=DOE 워커 프로세스)서 수행 — 과거에는
    # _build_payload 가 25+ 개 glstat 을 직렬로 파싱했다 (SOTA P2-4).
    # glstat 은 d3plot 과 같은 디렉터리(parent)에 있다. audit_run 은 파일
    # 부재를 자체 처리(glstat-missing)하므로 except 는 진짜 파서 오류만 잡는다.
    try:
        solver_quality = {pos.pos_id: audit_run(parent / "glstat")}
    except Exception:
        solver_quality = {pos.pos_id: {
            "available": False, "pass_fail": "UNKNOWN", "flags": ["parser-error"],
        }}

    # 파트간 에너지 흐름 그래프 (matsum KE/IE + rcforc 컨택힘 → EnergyFlow).
    # 이미 파싱한 bin_data·kfile·impactor_pid 재사용 (추가 binout open 0). 실패는
    # 구조화 기록 — stdout 소멸 금지 (P1b 정신). SIF lasso 부재 시 bin_data 가
    # 이미 error 를 담고 있어 flow=None → H6 fallback 패널 유지.
    energy_flows: dict[str, EnergyFlow] = {}
    if bin_data.get("matsum") is not None:
        try:
            from .energy_flow import build_energy_flow_from_binout
            _pnames = {int(p.part_id): p.part_name for p in parts}
            _flow = build_energy_flow_from_binout(
                bin_data, _pnames, impactor_pid, kfile=kfile)
            if _flow is not None:
                energy_flows[pos.pos_id] = _flow
            else:
                load_issues.append({
                    "kind": "energy-flow", "pos_name": None, "exc_class": None,
                    "msg": "build_energy_flow returned None (no matsum nodes)"})
        except Exception as _e:  # noqa: BLE001
            load_issues.append({
                "kind": "energy-flow", "pos_name": None,
                "exc_class": type(_e).__name__, "msg": str(_e)})

    print(f"[loader] single d3plot: {len(parts)} part(s), "
          f"traj n_states={len(traj.times)}, "
          f"behavior={traj.behavior_class}, KE retention={traj.ke_retention:.3f}, "
          f"peak_g={'/'.join(f'{p.part_id}:' + (f'{motions[p.part_id].peak_g:.1e}' if p.part_id in motions else '미계측') for p in parts)}")

    return ImpactReport(
        project_name=project_name,
        impactor=impactor_spec,
        # Single-d3plot mode: no DOE generation_mode/boundary/offset apply.
        # These are DOE-only parameters; leave them empty/zero so HTML
        # consumers know they are not derived from this dataset.
        generation_mode="",
        boundary_distance=0.0,
        offset_distance=0.0,
        faces=[face],
        positions_by_face={face_code: [pos]},
        parts=parts,
        results=results,
        findings=[],
        sim_params={
            "t_final": float(traj.times[-1]) if traj.times else 0.0,
            "n_states": len(traj.times),
            "impactor_mass": impactor_mass or 0.0,
            "impactor_v0":   impactor_spec.initial_velocity,
            # Unit system is auto-detected from material density magnitude;
            # see ``_detect_unit_system``. Either "SI" or "ton-mm-s" (or ""
            # when undetectable). The HTML/terminal layers consume only the
            # labels, never the numeric magnitudes, so this is purely
            # presentational metadata.
            **(
                lambda _d: {"units": _d["id"], "unit_labels": _d["labels"]}
            )(_detect_unit_system(
                impactor_spec.density,
                length_sample=max(
                    impactor_spec.radius or 0.0,
                    getattr(impactor_spec, "front_radius", 0.0) or 0.0,
                    getattr(impactor_spec, "outer_radius", 0.0) or 0.0,
                ),
                velocity_sample=abs(
                    impactor_spec.initial_velocity[-1]
                    if impactor_spec.initial_velocity else 0.0
                ),
            )),
            # Per-part yield stress (MPa) sourced from the *MAT_ card. Empty
            # when keyword data is missing or the material exposes no yield.
            "yield_stress_by_part": (
                {
                    pid: float(kw_data.materials[part.mid].yield_stress)
                    for pid, part in kw_data.parts.items()
                    if part.mid in kw_data.materials
                       and kw_data.materials[part.mid].yield_stress > 0
                } if kw_data else {}
            ),
        },
        doe_config={"single_d3plot": True, "source": str(d3plot_path)},
        test_dir=str(parent),
        impactor_trajectories=impactor_trajectories,
        part_motions=part_motions_keyed,
        load_issues=load_issues,
        solver_quality=solver_quality,
        energy_flows=energy_flows,
        part_plasticity=part_plasticity,
        strain_negative=strain_negative,
    )


# ---------------------------------------------------------------------------
# Multi-position DOE adapter — KooDWITestSetRunner layout (e.g. Test_Impact_A)
# ---------------------------------------------------------------------------

def _parse_step_config_kv(path: Path) -> dict[str, str]:
    """Parse a ``step_config.txt`` produced by KooDWITestSetRunner.

    The file is a comma-prefixed-keyword format::
        *Description,DOE001 Step1 IMPACT P_001_001
        LocationX,-40.0
        LocationY,-40.0
        Height,0.5
        Type,Sphere
        Dimension,0.008
        Density,7800
        YoungsModulus,201000000000
        PoissonRatio,0.3
        tFinal,0.001
        dt,1e-06

    Returns a flat ``{key: value_str}`` dict. Lines starting with ``*`` and
    ``**`` are also captured (key includes the asterisk prefix), so callers
    can pick out ``*Description`` if needed.
    """
    out: dict[str, str] = {}
    if not path.exists():
        return out
    try:
        for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = raw.strip()
            if not line or "," not in line:
                continue
            key, _, val = line.partition(",")
            out[key.strip()] = val.strip()
    except OSError as exc:
        print(f"[doe] WARN  step_config unreadable: {path}: {exc}")
        return {}
    return out


# DropWeightImpactTestSet.json 의 description 위치 토큰 / stage DOE 인덱스 정규식.
# 예: description="DWI Case1/2 x=-30.00 y=-60.00", stage="Case0001".
_DWI_DESC_XY_RE = re.compile(
    r"x\s*=\s*(-?\d+(?:\.\d+)?)\s+y\s*=\s*(-?\d+(?:\.\d+)?)", re.IGNORECASE
)
_DWI_STAGE_RE = re.compile(r"Case\s*0*(\d+)", re.IGNORECASE)


def _parse_dwi_testset_json(
    json_path: Path,
) -> tuple[int | None, float | None, float | None]:
    """DropWeightImpactTestSet.json 에서 (doe_index, x, y) 파싱.

    KooChainRun DWI 출력은 step_config.txt 가 없다. 위치/DOE 는 각 Run 의
    ``DropWeightImpactTestSet.json`` 에 들어있다::

        "stage": "Case0001",
        "description": "DWI Case1/2 x=-30.00 y=-60.00",

    - description 의 ``x=<f> y=<f>`` → 위치. 없으면 (None, None).
    - stage ``Case<NNNN>`` → doe_index. 없으면 None (호출자가 dwi 폴더번호로 fallback).

    파싱/읽기 실패는 조용히 None 반환 — 호출자가 discovery-order fallback 처리.
    """
    try:
        d = json.loads(json_path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"[loader] WARN  DWI testset json unreadable: {json_path}: {exc}")
        return None, None, None
    desc = str(d.get("description", "") or "")
    x = y = None
    m = _DWI_DESC_XY_RE.search(desc)
    if m:
        try:
            x, y = float(m.group(1)), float(m.group(2))
        except ValueError:
            x = y = None
    doe_idx = None
    sm = _DWI_STAGE_RE.search(str(d.get("stage", "") or ""))
    if sm:
        try:
            doe_idx = int(sm.group(1))
        except ValueError:
            doe_idx = None
    return doe_idx, x, y


def _find_deep_output_dir(run_dir: Path, test_dir: Path) -> Path | None:
    """Locate a reusable koo_deep_report output dir for a flat-DOE run.

    deep_report writes analysis_result.json + motion/ CSVs. Two known layouts:
      1. chainrun deep_report.sh  → <run_dir>/Output/report/
      2. post_analyze deep batch  → <test_dir>/deep_reports/<run_dir.name>/

    Returns the first dir containing analysis_result.json + a non-empty motion/
    subdir, else None. Reusing it lets impact skip a second unified_analyzer
    pass and survive deletion of the (large) d3plot.
    """
    candidates = [
        run_dir / "Output" / "report",
        test_dir / "deep_reports" / run_dir.name,
    ]
    for c in candidates:
        if (
            (c / "analysis_result.json").exists()
            and (c / "motion").is_dir()
            and any((c / "motion").glob("part_*_motion.csv"))
        ):
            return c
    return None


def _discover_test_impact_runs(
    test_dir: Path,
    skipped: list[dict] | None = None,
) -> list[dict]:
    """List DOE runs with their step_config/json + d3plot path.

    ``skipped`` 를 주면 건너뛴 ``Run_*`` 디렉터리를 ``{"run": name, "reason": ...}``
    로 담아 돌려준다. 조용히 빼면 보고서의 n_positions 가 DOE 전체인 것처럼
    읽힌다 (대기·취소·Output 삭제된 런이 아예 없었던 것이 된다).

    Two layouts are scanned:

      1. flat DOE — ``output/Run_<ts>_<hash>/`` with ``step_config.txt``
         (KooDWITestSetRunner, e.g. Test_Impact_A).
      2. KooChainRun DWI — ``output/results/dwi_<NNNN>/Run_<ts>_<hash>/`` with
         **no** step_config.txt; location/DOE come from the Run's
         ``DropWeightImpactTestSet.json`` (description ``x=/y=``, stage ``Case<NNNN>``).

    Returns a list of dicts sorted by DOE index:

        [{"run_dir": Path(...), "d3plot": Path(...), "deep_dir": Path|None,
          "step_config": Path(...), "config": {...kv...}|None,
          "doe_index": int, "pos_name": str,
          "location_x": float, "location_y": float, "_sort_index": int}, ...]

    A run is included when it has (step_config.txt OR DropWeightImpactTestSet.json)
    AND (d3plot OR a reusable deep_report output). Runs whose d3plot was deleted
    but whose deep_report output survives are still processed.
    """
    output_dir = test_dir / "output"
    if not output_dir.exists():
        return []

    def _skip(run_path: Path, reason: str) -> None:
        if skipped is not None:
            skipped.append({"run": run_path.name, "path": str(run_path),
                            "reason": reason})

    items: list[dict] = []
    for run in sorted(output_dir.iterdir()):
        if not run.is_dir() or not run.name.startswith("Run_"):
            continue
        d3plot = run / "Output" / "d3plot"
        cfg_path = run / "step_config.txt"
        if not cfg_path.exists():
            _skip(run, "step_config.txt 없음")
            continue
        deep_dir = _find_deep_output_dir(run, test_dir)
        if not d3plot.exists() and deep_dir is None:
            _skip(run, "d3plot 도 재사용 가능한 deep_report 산출물도 없음")
            continue
        cfg = _parse_step_config_kv(cfg_path)
        # *Description = "DOE001 Step1 IMPACT P_001_001"
        desc = cfg.get("*Description", "")
        doe_idx = 0
        # KooDWITestSetRunner currently emits the SAME "P_001_001" token in
        # *Description for every DOE entry — only the leading "DOE###" is
        # unique. We therefore key positions by DOE index (and fall back to
        # the discovery order). The raw upstream token is kept for traceability.
        raw_pos_token = ""
        if desc:
            tokens = desc.split()
            for tok in tokens:
                if tok.upper().startswith("DOE"):
                    try:
                        doe_idx = int(tok[3:].lstrip("0") or "0")
                    except ValueError:
                        doe_idx = 0
                if tok.upper().startswith("P_"):
                    raw_pos_token = tok
        if doe_idx > 0:
            pos_name = f"DOE_{doe_idx:03d}"
            sort_index = doe_idx
        else:
            # *Description missing or unparseable: keep discovery order stable
            # by assigning a synthetic high doe_index (10000 + 1-based seq) so
            # these runs (a) get unique pos_name and (b) sort deterministically
            # AFTER any successfully-parsed DOE entries.
            seq = len(items) + 1
            pos_name = f"DOE_{seq:03d}"
            sort_index = 10000 + seq
            print(f"[loader] WARN  {run.name}: could not parse DOE index from "
                  f"*Description={desc!r} — using fallback pos_name={pos_name}")
        try:
            lx = float(cfg.get("LocationX", "0"))
        except ValueError:
            lx = 0.0
        try:
            ly = float(cfg.get("LocationY", "0"))
        except ValueError:
            ly = 0.0
        items.append({
            "run_dir":     run,
            "d3plot":      d3plot,
            "deep_dir":    deep_dir,
            "step_config": cfg_path,
            "config":      cfg,
            "doe_index":   doe_idx,
            "pos_name":    pos_name,
            "raw_pos":     raw_pos_token,
            "location_x":  lx,
            "location_y":  ly,
            "_sort_index": sort_index,
        })

    # --- KooChainRun DWI 레이아웃 (output/results/dwi_*/Run_*) ---------------
    # 실제 KooChainRun 출력은 step_config.txt 도 analysis_result.json 도 없다.
    # 위치/DOE 는 각 Run 의 DropWeightImpactTestSet.json 에서 파싱하고, d3plot 은
    # 워커가 unified_analyzer 로 직접 처리한다 (deep_dir=None → single-d3plot 경로).
    results_dir = output_dir / "results"
    if results_dir.is_dir():
        for dwi in sorted(results_dir.iterdir()):
            if not dwi.is_dir() or not dwi.name.startswith("dwi_"):
                continue
            # dwi_0001 → 1: json stage 가 없을 때의 doe_index fallback.
            try:
                folder_idx = int(dwi.name.split("_")[-1].lstrip("0") or "0")
            except ValueError:
                folder_idx = 0
            for run in sorted(dwi.iterdir()):
                if not run.is_dir() or not run.name.startswith("Run_"):
                    continue
                d3plot = run / "Output" / "d3plot"
                deep_dir = _find_deep_output_dir(run, test_dir)
                if not d3plot.exists() and deep_dir is None:
                    _skip(run, "d3plot 도 재사용 가능한 deep_report 산출물도 없음")
                    continue
                cfg_path = run / "step_config.txt"
                json_path = run / "DropWeightImpactTestSet.json"
                # step_config.txt 있으면 기존 kv 경로 우선(무회귀), 없으면 json.
                if cfg_path.exists():
                    cfg = _parse_step_config_kv(cfg_path)
                    doe_idx = 0
                    for tok in cfg.get("*Description", "").split():
                        if tok.upper().startswith("DOE"):
                            try:
                                doe_idx = int(tok[3:].lstrip("0") or "0")
                            except ValueError:
                                doe_idx = 0
                    if doe_idx <= 0:
                        doe_idx = folder_idx
                    try:
                        lx = float(cfg.get("LocationX", "0"))
                    except ValueError:
                        lx = 0.0
                    try:
                        ly = float(cfg.get("LocationY", "0"))
                    except ValueError:
                        ly = 0.0
                    config = cfg
                    src_path = cfg_path
                elif json_path.exists():
                    j_idx, jx, jy = _parse_dwi_testset_json(json_path)
                    doe_idx = j_idx if (j_idx and j_idx > 0) else folder_idx
                    lx = jx if jx is not None else 0.0
                    ly = jy if jy is not None else 0.0
                    config = None
                    src_path = json_path
                else:
                    _skip(run, "step_config.txt 도 DropWeightImpactTestSet.json 도 없음")
                    continue

                if doe_idx and doe_idx > 0:
                    pos_name = f"DOE_{doe_idx:03d}"
                    sort_index = doe_idx
                else:
                    # DOE 인덱스 미해결: 기존 flat 경로와 동일하게 discovery-order
                    # fallback (synthetic 10000+seq → 정상 DOE 뒤로 정렬).
                    seq = len(items) + 1
                    pos_name = f"DOE_{seq:03d}"
                    sort_index = 10000 + seq
                    print(f"[loader] WARN  {dwi.name}/{run.name}: could not resolve "
                          f"DOE index — using fallback pos_name={pos_name}")
                items.append({
                    "run_dir":     run,
                    "d3plot":      d3plot,
                    "deep_dir":    deep_dir,
                    "step_config": src_path,
                    "config":      config,
                    "doe_index":   doe_idx,
                    "pos_name":    pos_name,
                    "raw_pos":     dwi.name,
                    "location_x":  lx,
                    "location_y":  ly,
                    "_sort_index": sort_index,
                })

    items.sort(key=lambda x: x["_sort_index"])
    return items


def _shrink_subreport_series(sub: ImpactReport, motion_cap: int, traj_cap: int) -> None:
    """In-worker tiering (P4-3): 시계열을 청크 해상도로 선축소해 pickle-back 축소.

    300+ 위치에서 992-state 풀해상도 배열을 부모로 회수하면 RSS 가 수 GB 로
    치솟는다. peak 스칼라는 이미 풀해상도에서 계산돼 있으므로, 여기서는
    peak "샘플" 만 보존(splice)하고 스트라이드 축소한다. cap<=0 이면 no-op.
    """
    from .report.payload.common import _downsample_indices, _argmax

    def _take(lst, idx):
        return [lst[i] for i in idx if i < len(lst)]

    if motion_cap > 0:
        for pm in (sub.part_motions or {}).values():
            if pm is None or not pm.times or len(pm.times) <= motion_cap:
                continue
            n = len(pm.times)
            idx = _downsample_indices(n, motion_cap, peak_idx=_argmax(pm.acc_mag[:n]))
            for f in ("times", "disp_x", "disp_y", "disp_z", "disp_mag",
                      "vel_x", "vel_y", "vel_z", "vel_mag",
                      "acc_x", "acc_y", "acc_z", "acc_mag"):
                setattr(pm, f, _take(getattr(pm, f), idx))
    if traj_cap > 0:
        for traj in (sub.impactor_trajectories or {}).values():
            if traj is None or not traj.times or len(traj.times) <= traj_cap:
                continue
            n = len(traj.times)
            ke_min = _argmax([-v for v in (traj.ke or [])[:n]]) if traj.ke else None
            idx = _downsample_indices(n, traj_cap, peak_idx=ke_min)
            for f in ("times", "pos_x", "pos_y", "pos_z",
                      "vel_x", "vel_y", "vel_z", "ke", "contact_engaged"):
                setattr(traj, f, _take(getattr(traj, f), idx))


# --- per-run 증분 캐시 (P5-2) ------------------------------------------------
# <test_dir>/.impact_cache/v<N>/<pos_name>/ 에 sub-report pickle + fingerprint.
# 캐시는 best-effort: 읽기/쓰기 실패는 조용히 miss 로 강등 (읽기전용 NFS 대비).
_CACHE_SCHEMA = 7   # v7: 지문에 생산자(바이너리·패키지 버전)와 키워드 덱 추가


def _producer_identity() -> str:
    """산출물을 만든 쪽의 정체 — 코드가 바뀌면 캐시가 적중하면 안 된다.

    종전 지문은 입력 파일 stat 만 봤다. unified_analyzer 를 새로 빌드하거나
    로더를 고쳐도 같은 지문이 나와 '캐시 N/N 적중' 으로 옛 산출물이 그대로
    재사용됐다 (_CACHE_SCHEMA 를 손으로 올리기 전까지).
    """
    bits = [f"impact={__version__}"]

    def _mod_stat(tag: str, path_str: str) -> None:
        # 패키지에 버전 문자열이 없을 수 있다 — 모듈 파일 stat 이 코드 변경을
        # 가장 직접적으로 잡는다 (편집·재배포 모두 mtime 이 바뀐다).
        try:
            st = Path(path_str).stat()
            bits.append(f"{tag}={st.st_size}:{st.st_mtime_ns}")
        except OSError:
            bits.append(f"{tag}=?")

    _mod_stat("loader", __file__)
    try:
        from koo_deep_report.core import d3plot_reader as _dr
        _mod_stat("deep", _dr.__file__)
    except Exception:  # noqa: BLE001
        bits.append("deep=?")
    try:
        from koo_deep_report.core.d3plot_reader import find_unified_analyzer
        ua = find_unified_analyzer()
        if ua is not None:
            st = Path(ua).stat()
            bits.append(f"ua={ua}:{st.st_size}:{st.st_mtime_ns}")
        else:
            bits.append("ua=missing")
    except Exception:  # noqa: BLE001
        bits.append("ua=?")
    return "|".join(bits)


def _run_fingerprint(run: dict, motion_cap: int, traj_cap: int) -> str:
    """run 입력 + 생산자의 stat 기반 지문. 내용 해시가 아니라 size:mtime_ns — ~ms."""
    import hashlib
    parts: list[str] = [f"schema={_CACHE_SCHEMA}",
                        f"caps={motion_cap}:{traj_cap}",
                        f"producer={_producer_identity()}"]

    def _stat(p: Path, tag: str) -> None:
        try:
            st = p.stat()
            parts.append(f"{tag}={st.st_size}:{st.st_mtime_ns}")
        except OSError:
            parts.append(f"{tag}=missing")

    d3 = Path(run["d3plot"])
    _stat(d3, "d3plot")
    _stat(d3.parent / "glstat", "glstat")
    _stat(d3.parent / "binout0000", "binout")
    deep = run.get("deep_dir")
    if deep:
        deep = Path(deep)
        _stat(deep / "analysis_result.json", "analysis")
        motion_dir = deep / "motion"
        if motion_dir.is_dir():
            for csv_p in sorted(motion_dir.glob("*.csv")):
                _stat(csv_p, f"m:{csv_p.name}")
    # 키워드 덱 — 파트 이름·재료·항복값·초기속도가 전부 여기서 온다.
    kf = _find_keyword_file(d3)
    if kf is not None:
        _stat(kf, "kfile")
    else:
        parts.append("kfile=missing")
    cfg = run.get("config") or {}
    parts.append("cfg=" + json.dumps(cfg, sort_keys=True, ensure_ascii=False))
    return hashlib.sha256("\n".join(parts).encode()).hexdigest()


def _cache_paths(test_dir: Path, pos_name: str) -> tuple[Path, Path]:
    base = Path(test_dir) / ".impact_cache" / f"v{_CACHE_SCHEMA}" / pos_name
    return base / "fingerprint.txt", base / "sub.pkl"


def _cache_load(test_dir: Path, pos_name: str, fp: str) -> "ImpactReport | None":
    import pickle
    fp_path, pkl_path = _cache_paths(test_dir, pos_name)
    try:
        if fp_path.read_text(encoding="utf-8").strip() != fp:
            return None
        with open(pkl_path, "rb") as fh:
            return pickle.load(fh)
    except Exception:  # noqa: BLE001 — 캐시는 언제나 miss 로 강등 가능
        return None


def _cache_save(test_dir: Path, pos_name: str, fp: str, sub) -> None:
    import pickle
    import tempfile
    fp_path, pkl_path = _cache_paths(test_dir, pos_name)
    try:
        pkl_path.parent.mkdir(parents=True, exist_ok=True)
        # atomic: tmp 에 쓰고 rename — 동시 실행/중단에도 반파일 없음
        with tempfile.NamedTemporaryFile(dir=str(pkl_path.parent),
                                         delete=False, suffix=".tmp") as tf:
            pickle.dump(sub, tf, protocol=pickle.HIGHEST_PROTOCOL)
            tmp_name = tf.name
        os.replace(tmp_name, pkl_path)
        fp_path.write_text(fp + "\n", encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass


def _plastic_strain_or_none(peak_strain, strain_min, plastic):
    """ε_p 를 실을지 — (값, 사유). 사유는 "elastic" · "negative" · "".

    탄성 · 강체 재료(plastic False — deep keyword_parser MaterialInfo.has_plasticity)면 d3plot 의 ε_p 칸은 측정값이 아니다.
    재료를 몰라도(None) 관측 최소가 음수면 그 칸은 ε_p 가 아니다(유효 소성 변형률은 음수가 될 수 없다 — 실측 소성 파트 최소는 정확히 0).
    deep 의 파트 요약과 같은 규칙이다.
    """
    if peak_strain is None:
        return None, ""
    if plastic is False:
        return None, "elastic"
    if strain_min is not None and strain_min < 0:
        return None, "negative"
    return peak_strain, ""


def _load_one_run_subreport(args: tuple) -> ImpactReport | None:
    """Worker: load one Test_Impact_A run as a 1-position ImpactReport.

    Defined at module scope so it can be pickled for use with
    ``concurrent.futures.ProcessPoolExecutor``. The arg is a tuple to ease
    parameter passing through the executor.
    """
    (d3plot_path, project_name, impactor_part_name, threads, work_dir_str,
     step_config, motion_cap, traj_cap) = args
    work_dir = Path(work_dir_str) if work_dir_str else None
    sub = load_single_d3plot_report(
        d3plot_path=Path(d3plot_path),
        project_name=project_name,
        impactor_part_name=impactor_part_name,
        face_code=None,             # auto-detect from v₀
        work_dir=work_dir,
        threads=threads,
        step_config=step_config,
    )
    if sub is not None and (motion_cap > 0 or traj_cap > 0):
        _shrink_subreport_series(sub, motion_cap, traj_cap)
    return sub


def _motion_extraction_failed(sub) -> bool:
    """이 sub-report 의 motion 추출이 통째로 실패했는가 (load_issues 로 판정)."""
    return any((i or {}).get("kind") == "motion-extraction-failed"
               for i in (getattr(sub, "load_issues", None) or []))


def load_partial_impact_doe_report(
    test_dir: Path,
    impactor_part_name: str | None = None,
    threads_per_run: int = 2,
    parallel_runs: int = 4,
    use_cache: bool = True,
    refresh_cache: bool = False,
) -> ImpactReport:
    """Load a multi-position partial-impact DOE (KooDWITestSetRunner layout).

    The expected directory layout::

        test_dir/
            scenario.json
            jobs.json                 (optional — slurm submission manifest)
            output/
                Run_<ts>_<hash>/
                    DropWeightImpactTestSet.k
                    step_config.txt       # LocationX/Y, Height, etc.
                    Output/
                        d3plot, binout0000, glstat, ...
                Run_<ts>_<hash>/
                    ...

    Each ``Run_*`` becomes one ``ImpactPosition`` keyed by its (LocationX,
    LocationY). All runs share the same impactor and (typically) the same
    parts list, which is auto-detected from the first run's keyword file.

    Args:
        test_dir: project root containing ``scenario.json`` and ``output/``.
        impactor_part_name: optional name override; defaults to auto-detect
            via ``*INITIAL_VELOCITY_*`` card.
        threads_per_run: ``unified_analyzer`` thread count per run.
        parallel_runs: number of runs processed concurrently (process pool).
    """
    test_dir = Path(test_dir).resolve()
    scenario_path = test_dir / "scenario.json"
    scenario = load_scenario(scenario_path)
    project_name = scenario.get("project_name", test_dir.name) if scenario else test_dir.name

    skipped_runs: list[dict] = []
    runs = _discover_test_impact_runs(test_dir, skipped=skipped_runs)
    if not runs:
        raise FileNotFoundError(
            f"No usable runs found under {test_dir/'output'}/Run_* (need d3plot + step_config.txt)"
        )
    print(f"[doe] {project_name}: {len(runs)} runs discovered"
          + (f" ({len(skipped_runs)} skipped)" if skipped_runs else ""))
    for _sk in skipped_runs:
        print(f"[doe]   SKIP {_sk['run']}: {_sk['reason']}")

    # Process each run as its own single-d3plot report, in parallel.
    import tempfile
    work_root = Path(tempfile.mkdtemp(prefix="koo_impact_doe_"))
    # work_dir per run: reuse the deep_report output dir when present (skips a
    # second unified_analyzer pass and works even if the d3plot was deleted);
    # otherwise a fresh scratch dir under work_root (unified_analyzer runs there).
    # in-worker tiering (P4-3): tier C/D 에서 워커가 시계열을 청크 해상도로
    # 선축소 → 300+ 위치에서 부모 RSS 폭증 방지. A/B 는 풀해상도 유지.
    from .report.payload.tiers import tier_for, CHUNK_MOTION_PTS, CHUNK_TRAJ_PTS
    _tier = tier_for(len(runs))
    _motion_cap = CHUNK_MOTION_PTS if _tier.name in ("C", "D") else 0
    _traj_cap = CHUNK_TRAJ_PTS if _tier.name in ("C", "D") else 0
    if _motion_cap:
        print(f"[doe] tier {_tier.name} ({len(runs)} runs): in-worker series cap "
              f"motion={_motion_cap}pt traj={_traj_cap}pt")

    job_args = [
        (
            str(run["d3plot"]),
            f"{project_name}_{run['pos_name']}",
            impactor_part_name,
            threads_per_run,
            str(run["deep_dir"]) if run.get("deep_dir") else str(work_root / f"{run['pos_name']}"),
            run.get("config"),          # step_config.txt kv dict — authoritative geometry
            _motion_cap,
            _traj_cap,
        )
        for run in runs
    ]

    sub_reports: list[ImpactReport | None] = [None] * len(runs)
    # 구조화 로드 진단 (P1b): 워커 실패 + sub-report 별 binout 오류 등을
    # 집계해 리포트 load_issues 로 — stdout 소멸 금지.
    doe_load_issues: list[dict] = []
    # 발견 단계에서 뺀 Run_* 를 기록 — 조용히 빼면 n_positions 가 DOE 전체로
    # 읽히고 '실패한 런 없음' 이 된다.
    for _sk in skipped_runs:
        doe_load_issues.append({
            "kind": "run-skipped", "pos_name": _sk["run"],
            "exc_class": None, "msg": _sk["reason"]})

    # per-run 증분 캐시 (P5-2): fingerprint 일치 run 은 pickle 로드로 대체.
    fingerprints: list[str | None] = [None] * len(runs)
    todo: list[int] = []
    n_hit = 0
    for i, run in enumerate(runs):
        if not use_cache:
            todo.append(i)
            continue
        fp = _run_fingerprint(run, _motion_cap, _traj_cap)
        fingerprints[i] = fp
        if not refresh_cache:
            cached = _cache_load(test_dir, run["pos_name"], fp)
            if cached is not None:
                sub_reports[i] = cached
                n_hit += 1
                continue
        todo.append(i)
    if use_cache and n_hit:
        print(f"[doe] cache: {n_hit}/{len(runs)} hit "
              f"(.impact_cache/v{_CACHE_SCHEMA})")

    def _on_done(i: int, sub: "ImpactReport | None") -> None:
        sub_reports[i] = sub
        # 측정이 통째로 빠진 런을 캐시에 넣으면 다음 실행에서도 '적중' 으로
        # 조용히 재사용된다 — 실패는 캐시하지 않는다.
        if (use_cache and sub is not None and fingerprints[i]
                and not _motion_extraction_failed(sub)):
            _cache_save(test_dir, runs[i]["pos_name"], fingerprints[i], sub)
        print(f"[doe]   {runs[i]['pos_name']:>9s}  ({runs[i]['location_x']:+.1f}, {runs[i]['location_y']:+.1f}) ✓")

    if parallel_runs > 1 and len(todo) > 1:
        from concurrent.futures import ProcessPoolExecutor, as_completed
        with ProcessPoolExecutor(max_workers=parallel_runs) as ex:
            futs = {ex.submit(_load_one_run_subreport, job_args[i]): i for i in todo}
            for fut in as_completed(futs):
                idx = futs[fut]
                try:
                    _on_done(idx, fut.result())
                except Exception as e:
                    print(f"[doe]   {runs[idx]['pos_name']} FAILED: {type(e).__name__}: {e}")
                    doe_load_issues.append({
                        "kind": "run-load-failed",
                        "pos_name": runs[idx]["pos_name"],
                        "exc_class": type(e).__name__,
                        "msg": str(e),
                    })
    else:
        for i in todo:
            try:
                _on_done(i, _load_one_run_subreport(job_args[i]))
            except Exception as e:
                print(f"[doe]   {runs[i]['pos_name']} FAILED: {type(e).__name__}: {e}")
                doe_load_issues.append({
                    "kind": "run-load-failed",
                    "pos_name": runs[i]["pos_name"],
                    "exc_class": type(e).__name__,
                    "msg": str(e),
                })

    # Merge sub-reports into one multi-position ImpactReport. All runs share
    # the same face (auto-detected from v₀) and the same parts list.
    impactor_spec: ImpactorSpec | None = None
    face: FaceOrientation | None = None
    face_code: str = ""
    parts_by_id: dict[int, PartInfo] = {}
    positions: list[ImpactPosition] = []
    results: list[PairResult] = []
    impactor_trajectories: dict[str, ImpactorTrajectory] = {}
    part_motions: dict[tuple[str, int], PartMotion] = {}
    doe_solver_quality: dict[str, dict] = {}
    doe_energy_flows: dict[str, EnergyFlow] = {}
    doe_strain_negative: list[list] = []
    yield_stress_by_part: dict[int, float] = {}
    sample_sim_params: dict = {}
    seen_pos_ids: set[str] = set()

    # Two-pass face/spec selection: prefer the first sub-report whose face is
    # a real F1~F6 code (not "FX"/Unknown) so that an early v₀=0 run can't lock
    # the merged report to FX. Fall back to the first non-None sub-report if no
    # run has a real face.
    def _has_real_face(s: ImpactReport | None) -> bool:
        return s is not None and bool(s.results) and bool(s.faces) and s.faces[0].code != "FX"

    seed_sub: ImpactReport | None = next(
        (s for s in sub_reports if _has_real_face(s)),
        None,
    )
    if seed_sub is None:
        seed_sub = next(
            (s for s in sub_reports if s is not None and s.results),
            None,
        )
    if seed_sub is not None:
        impactor_spec = seed_sub.impactor
        face = seed_sub.faces[0] if seed_sub.faces else None
        face_code = face.code if face else "FX"
        sample_sim_params = dict(seed_sub.sim_params or {})
        yield_stress_by_part = dict((seed_sub.sim_params or {}).get("yield_stress_by_part", {}) or {})

    for run, sub in zip(runs, sub_reports):
        if sub is None or not sub.results:
            continue

        # Build the canonical pos_id from the project-level DOE name so it's
        # stable across the report (sub-reports used "F5_P_0001" generically).
        pos_id = f"{face_code}_{run['pos_name']}"
        if pos_id in seen_pos_ids:
            raise RuntimeError(
                f"Duplicate pos_id detected during DOE merge: {pos_id!r}. "
                f"Each run must have a unique 'pos_name' within the scenario."
            )
        seen_pos_ids.add(pos_id)
        pos = ImpactPosition(
            pos_id=pos_id,
            face=face_code,
            x=float(run["location_x"]),
            y=float(run["location_y"]),
            run_dir=run["run_dir"],
            # DOE 는 step_config.txt / DropWeightImpactTestSet.json 이 좌표의 권위다.
            xy_source="step_config",
        )
        positions.append(pos)

        # sub-report 의 구조화 로드 진단 흡수 (pos_name 부착, P1b)
        for _issue in (sub.load_issues or []):
            doe_load_issues.append({**_issue, "pos_name": run["pos_name"]})

        # DOE 인덱스 파싱 실패 fallback 기록 (_discover 가 sort_index>=10000
        # 로 마킹 — *Description 누락/비정상 run 표식, P1d)
        if run.get("_sort_index", 0) >= 10000:
            doe_load_issues.append({
                "kind": "doe-index-fallback",
                "pos_name": run["pos_name"],
                "exc_class": None,
                "msg": "DOE index not parseable from *Description — discovery-order name assigned",
            })

        # Trajectory keyed by the new pos_id (sub-report had a different key)
        if sub.impactor_trajectories:
            traj = next(iter(sub.impactor_trajectories.values()))
            impactor_trajectories[pos_id] = traj
        else:
            traj = ImpactorTrajectory()

        # solver_quality 도 동일하게 re-key (워커의 generic pos_id → 정식 pos_id)
        if sub.solver_quality:
            doe_solver_quality[pos_id] = next(iter(sub.solver_quality.values()))

        # 에너지 흐름도 동일하게 pos_id re-key (워커 generic → 정식 pos_id)
        if sub.energy_flows:
            doe_energy_flows[pos_id] = next(iter(sub.energy_flows.values()))

        # ε_p 를 관측 음수로 뺀 (위치 × 파트) — 정식 pos_id 로
        for _sub_pos, _pid in (getattr(sub, "strain_negative", None) or []):
            doe_strain_negative.append([pos_id, _pid])

        for p in sub.parts:
            parts_by_id.setdefault(p.part_id, p)

        for r in sub.results:
            pm = r.part_motion
            if pm is not None:
                part_motions[(pos_id, r.part_id)] = pm
            results.append(PairResult(
                face=face_code,
                position=pos,
                part_id=r.part_id,
                peak_g=r.peak_g,
                peak_stress=r.peak_stress,
                peak_strain=r.peak_strain,
                peak_principal_stress=r.peak_principal_stress,
                min_principal_stress=r.min_principal_stress,
                peak_principal_strain=r.peak_principal_strain,
                min_principal_strain=r.min_principal_strain,
                peak_vm_strain=r.peak_vm_strain,
                peak_disp=r.peak_disp,
                peak_vel=r.peak_vel,
                peak_internal_energy=r.peak_internal_energy,
                stress_ts=r.stress_ts,
                impactor_trajectory=traj,
                part_motion=pm,
            ))

    # motion 추출이 통째로 실패한 런은 결과 행만 있고 측정값이 없다 —
    # '성공' 으로 세면 n_failed 가 0 이 되어 실패가 화면에서 사라진다.
    n_failed = len(runs) - sum(
        1 for s in sub_reports
        if s is not None and s.results and not _motion_extraction_failed(s))
    if impactor_spec is None:
        raise RuntimeError("All runs failed to load — no usable sub-reports.")
    if n_failed > 0:
        print(f"[doe] WARN: {n_failed}/{len(runs)} runs failed to load — report covers only {len(runs) - n_failed} positions.")

    # Sanity check: warn if later sub-reports' impactor differs from the kept
    # spec by more than 1%. We do NOT swap specs — just surface the divergence
    # so a user can spot accidentally-mixed DOE runs.
    def _rel_diff(a: float, b: float) -> float:
        denom = max(abs(a), abs(b), 1e-30)
        return abs(a - b) / denom
    ref_density = float(impactor_spec.density or 0.0)
    ref_mass = impactor_spec.mass_override
    ref_v = tuple(float(c) for c in impactor_spec.initial_velocity)
    for run, sub in zip(runs, sub_reports):
        if sub is None or sub.impactor is impactor_spec:
            continue
        spec = sub.impactor
        mismatches: list[str] = []
        if _rel_diff(float(spec.density or 0.0), ref_density) > 0.01:
            mismatches.append(f"density {spec.density:.3e} vs {ref_density:.3e}")
        if (ref_mass is None) != (spec.mass_override is None):
            mismatches.append(f"mass_override {spec.mass_override} vs {ref_mass}")
        elif ref_mass is not None and spec.mass_override is not None \
                and _rel_diff(float(spec.mass_override), float(ref_mass)) > 0.01:
            mismatches.append(f"mass_override {spec.mass_override:.3e} vs {ref_mass:.3e}")
        sv = tuple(float(c) for c in spec.initial_velocity)
        v_ref_mag = (ref_v[0]**2 + ref_v[1]**2 + ref_v[2]**2) ** 0.5
        v_diff_mag = ((sv[0]-ref_v[0])**2 + (sv[1]-ref_v[1])**2 + (sv[2]-ref_v[2])**2) ** 0.5
        if v_diff_mag / max(v_ref_mag, 1e-30) > 0.01:
            mismatches.append(f"initial_velocity {sv} vs {ref_v}")
        if mismatches:
            print(f"[doe] WARN {run['pos_name']}: impactor mismatch — "
                  + "; ".join(mismatches))
            # 질량/밀도 상대차 10% 초과면 CRITICAL 승격 힌트 (analyzer 소비)
            _max_rel = max(
                _rel_diff(float(spec.density or 0.0), ref_density),
                (_rel_diff(float(spec.mass_override), float(ref_mass))
                 if (ref_mass is not None and spec.mass_override is not None)
                 else 0.0),
            )
            doe_load_issues.append({
                "kind": "impactor-mismatch",
                "pos_name": run["pos_name"],
                "exc_class": None,
                "msg": "; ".join(mismatches),
                "severity_hint": "critical" if _max_rel > 0.10 else "warning",
            })

    parts = [parts_by_id[k] for k in sorted(parts_by_id)]
    print(f"[doe] merged: {len(positions)} positions × {len(parts)} parts "
          f"= {len(results)} PairResult, face={face_code}")

    # Assemble final sim_params: keep unit metadata + yield map from any sub
    # (they should all match), plus DOE summary.
    sim_params = dict(sample_sim_params)
    # Override unit metadata at the DOE level — impactor.radius is the strongest
    # single discriminator (a 57-unit radius cannot be 57 m), and the sub-runs
    # were detected without that length context.
    if impactor_spec is not None and (impactor_spec.radius or 0.0) > 0:
        _u = _detect_unit_system(
            impactor_spec.density,
            length_sample=max(
                impactor_spec.radius or 0.0,
                getattr(impactor_spec, "front_radius", 0.0) or 0.0,
                getattr(impactor_spec, "outer_radius", 0.0) or 0.0,
            ),
            velocity_sample=abs(
                impactor_spec.initial_velocity[-1]
                if impactor_spec.initial_velocity else 0.0
            ),
        )
        if _u["id"]:
            sim_params["units"] = _u["id"]
            sim_params["unit_labels"] = _u["labels"]
    sim_params.update({
        "doe_kind":      "partial_impact_multi_position",
        "n_positions":   len(positions),
        "n_failed":      n_failed,
        # 발견 단계에서 뺀 런 — n_positions 가 DOE 전체가 아님을 읽을 수 있게.
        "n_skipped":     len(skipped_runs),
        "n_parts":       len(parts),
        "yield_stress_by_part": yield_stress_by_part,
    })
    # Scenario hint (grid bbox / nxm) if available
    if scenario and isinstance(scenario.get("scenarios"), list) and scenario["scenarios"]:
        src = scenario["scenarios"][0].get("position_source") or {}
        grid = src.get("grid_nxm") or {}
        if grid:
            sim_params["grid"] = {
                "nx": grid.get("nx"),
                "ny": grid.get("ny"),
                "bbox": grid.get("bbox"),
            }
            # 시나리오가 선언한 격자 칸 수와 실제 위치 수가 다르면 알린다.
            try:
                _expect = int(grid.get("nx") or 0) * int(grid.get("ny") or 0)
            except (TypeError, ValueError):
                _expect = 0
            if _expect > 0 and _expect != len(positions):
                doe_load_issues.append({
                    "kind": "doe-grid-mismatch", "pos_name": None,
                    "exc_class": None,
                    "msg": f"시나리오 격자 {grid.get('nx')}×{grid.get('ny')} "
                           f"= {_expect} 칸인데 보고서에 실린 위치는 "
                           f"{len(positions)} 개다 (발견 {len(runs)} · 건너뜀 "
                           f"{len(skipped_runs)} · 실패 {n_failed})"})

    return ImpactReport(
        project_name=project_name,
        impactor=impactor_spec,
        generation_mode="",
        boundary_distance=0.0,
        offset_distance=0.0,
        faces=[face] if face else [],
        positions_by_face={face_code: positions},
        parts=parts,
        results=results,
        findings=[],
        sim_params=sim_params,
        doe_config={
            "kind": "partial_impact_multi_position",
            "source": str(test_dir),
            # 발견된 런 + 발견 단계에서 뺀 런 = 디스크에 있던 Run_* 전체.
            "n_runs": len(runs) + len(skipped_runs),
            "n_discovered": len(runs),
            "n_skipped": len(skipped_runs),
        },
        test_dir=str(test_dir),
        impactor_trajectories=impactor_trajectories,
        part_motions=part_motions,
        load_issues=doe_load_issues,
        solver_quality=doe_solver_quality,
        energy_flows=doe_energy_flows,
        part_plasticity=dict(getattr(seed_sub, "part_plasticity", {}) or {}) if seed_sub is not None else {},
        strain_negative=doe_strain_negative,
    )
