"""Data loader: reads simulation configs, analysis results, and DropSet files."""
import csv
import json
import math
from pathlib import Path

from .models import (
    AngleCondition, MotionData, PartInfo, PartResult,
    SimulationParams, SimulationResult, TimeSeriesData,
)


#: DOE 각도 매칭 허용오차(도). runner_config 와 DropSet 은 같은 각도를 다른
#: 경로로 적어 마지막 자리가 어긋날 수 있다(45.04 vs 45.06 → 0.1° 반올림에서
#: '45.0' 과 '45.1' 로 갈린다). 실캠페인 DOE 간격은 2~6° 라 0.05° 는 안전하다.
_ANGLE_MATCH_TOL_DEG = 0.05


def _deg_text(v: float) -> str:
    """각도 → 0.1° 표기. 0 으로 반올림되면 부호를 떼어 낸다.

    `v + 0.0` 은 IEEE 음의 0(-0.0)만 접는다. -0.04 처럼 크기가 0.05 미만인
    **진짜 음수**는 `f"{v:.1f}"` 단계에서 '-0.0' 이 되어 부호가 그대로 남는다.
    그러면 같은 0.0 자리가 '0.0' 과 '-0.0' 두 키로 갈리고, 대체 이름도
    'P0' 과 'P-0' 으로 갈려 0.08° 차이가 부호 차이처럼 보인다.
    """
    s = f"{v + 0.0:.1f}"
    return s[1:] if s == "-0.0" else s


def _angle_key(roll: float, pitch: float, yaw: float) -> str:
    """각도 → DOE 조회 키. 부호 없는 0 으로 정규화한다.

    `f"{-0.0:.1f}"` 는 '-0.0', `f"{0.0:.1f}"` 는 '0.0' 이라 **같은 각도가 다른
    키**가 된다. 실캠페인 Test_006 의 P0001 은 runner_config 에서 pitch=-0.0 이라
    DropSet 이 부호 없는 0 을 적는 순간 그 런은 이름과 분류를 통째로 잃는다.
    """
    return "_".join(_deg_text(v) for v in (roll, pitch, yaw))


def _angle_text(v: float) -> str:
    """대체 이름에 쓰는 각도 표기. 0.1° 까지 남기고 -0 을 없앤다."""
    s = _deg_text(v)
    return s[:-2] if s.endswith(".0") else s


def _classify_angle(name: str) -> str:
    if name.startswith("F"):
        return "face"
    if name.startswith("E"):
        return "edge"
    if name.startswith("C"):
        return "corner"
    if name.startswith("P"):
        return "fibonacci"
    return "unknown"


def load_runner_config(test_dir: Path) -> tuple[str, str, SimulationParams, dict[str, AngleCondition]]:
    """Load runner_config.json and return project info + DOE angles.

    Returns: (project_name, doe_strategy, sim_params, {angle_key: AngleCondition})
    """
    rc_path = test_dir / "runner_config.json"
    if not rc_path.exists():
        return "", "unknown", SimulationParams(), {}

    with open(rc_path, encoding="utf-8") as f:
        rc = json.load(f)

    project_name = rc.get("project_name", rc.get("project", {}).get("name", ""))

    # DOE strategy from scenario
    scenarios = rc.get("scenarios", [])
    doe_strategy = "unknown"
    if scenarios:
        sid = scenarios[0].get("scenario_name", scenarios[0].get("scenario_id", ""))
        if "fibonacci" in sid.lower():
            doe_strategy = "fibonacci"
        elif "cuboid" in sid.lower() or "26" in sid:
            doe_strategy = "cuboid_26"
        elif "6faces" in sid.lower():
            doe_strategy = "6faces"
        else:
            doe_strategy = sid

    # Simulation params
    sp = rc.get("simulation_params", {})
    sim_params = SimulationParams(
        t_final=sp.get("tFinal", 0.001),
        dt=sp.get("dt", 1e-6),
        drop_height=sp.get("height", 1500.0),
        density=sp.get("density", 7850.0),
        youngs_modulus=sp.get("youngs_modulus", 2e11),
        poisson_ratio=sp.get("poisson_ratio", 0.3),
    )

    # DOE angles
    doe_angles: dict[str, AngleCondition] = {}
    scenario = rc.get("scenario", {})
    raw_angles = scenario.get("doe_angles", {})
    for doe_idx, steps in raw_angles.items():
        for step_key, angle_def in steps.items():
            name = angle_def.get("angle_name", f"DOE{doe_idx}")
            ac = AngleCondition(
                angle_name=name,
                roll=angle_def.get("roll", 0.0),
                pitch=angle_def.get("pitch", 0.0),
                yaw=angle_def.get("yaw", 0.0),
                category=_classify_angle(name),
            )
            doe_angles[_angle_key(ac.roll, ac.pitch, ac.yaw)] = ac

    return project_name, doe_strategy, sim_params, doe_angles


#: 단위계별 G 환산 계수 (가속도 1G 를 그 단위계로 표현한 값).
#: 9.80665 m/s² = 9806.65 mm/s² = 9.80665e-3 mm/ms².
_G_FACTOR_BY_UNIT = {
    "SI": 9.80665,
    "ton-mm-s": 9806.65,
    "ton-mm-ms": 9.80665e-3,
    "g-mm-ms": 9.80665e-3,
}


def _deck_file(output_dir: Path) -> Path | None:
    """덱 키워드 파일 하나. test_dir 루트나 첫 run 폴더에 있다 (_find_kfile 은 run 전용)."""
    for cand in [output_dir.parent, output_dir]:
        if not cand or not cand.exists():
            continue
        ks = sorted(cand.glob("*.k")) + sorted(cand.glob("*.key"))
        if ks:
            return ks[0]
    if output_dir.exists():
        for run in sorted(output_dir.iterdir())[:3]:
            if run.is_dir():
                kf = _find_kfile(run)
                if kf is not None:
                    return kf
    return None


def _deck_end_time(output_dir: Path) -> float | None:
    """*CONTROL_TERMINATION 의 ENDTIM. 못 읽으면 None.

    밀도는 초와 밀리초를 구분하지 못한다 — ton-mm-s 와 ton-mm-ms 는 강철이 둘 다
    7.85e-9 이다. 낙하·충격 덱의 해석 창은 보통 1~5 ms 라, 초 단위면
    ENDTIM≈0.001~0.005, ms 단위면 1~5 로 1000배 차이가 난다. 이 차이를 밀도 판정과
    대조하는 데만 쓴다 — 모순이면 단정하지 않고 미검출로 남긴다.
    """
    kf = _deck_file(output_dir)
    if kf is None:
        return None
    try:
        lines = kf.read_text(encoding="utf-8", errors="ignore").splitlines()
    except OSError:
        return None
    want = False
    for ln in lines:
        s = ln.strip()
        if s.startswith("*"):
            want = s.upper().startswith("*CONTROL_TERMINATION")
            continue
        if not want or not s or s.startswith("$"):
            continue
        f = s.replace(",", " ").split()
        if not f:
            continue
        try:
            v = float(f[0])
        except ValueError:
            return None
        return v if v > 0 else None
    return None


def _import_card_fields():
    """deep 의 고정폭 카드 분해기를 소프트 임포트. 없으면 None.

    **구현을 공유한다** — 같은 덱을 두 도구가 다르게 읽으면 안 된다.
    2026-11-27 에 `core/keyword_fields.card_fields` 로 공용화되기 전에는 여기
    `_mat_fields` 라는 사본이 있었고, 사본을 두는 동안은 규칙이 갈라질 여지가
    남아 있었다. 못 들여오면 **밀도를 못 읽은 것으로 둔다** — 몰래 다른 규칙으로
    읽는 것보다 판정을 못 했다고 말하는 쪽이 낫다(호출측이 사유를 남긴다).

    `card_fields` 는 **패딩을 하지 않는다**(`['Steel']` 처럼 길이가 1 일 수 있고
    빈 줄은 `[]`). 색인을 그냥 읽으면 한 단어짜리 재료 제목에서 IndexError 다.
    """
    try:
        from koo_deep_report.core.keyword_fields import card_fields
        return card_fields
    except Exception:
        pass
    try:
        import sys
        # loader.py → koo_sphere_report → python/ → koo_deep_report
        sibling = Path(__file__).resolve().parents[2] / "koo_deep_report"
        if sibling.exists() and str(sibling) not in sys.path:
            sys.path.insert(0, str(sibling))
        from koo_deep_report.core.keyword_fields import card_fields
        return card_fields
    except Exception:
        return None


def _deck_density(output_dir: Path) -> float | None:
    """덱의 *MAT 카드에서 밀도 대푯값(중앙값). 못 읽으면 None.

    **runner_config.simulation_params.density 는 쓰면 안 된다.** 그것은 시나리오
    템플릿 값이라 덱과 어긋난다 — Test_006 은 config 7850(SI 풍) / 덱 2.33e-9
    (ton-mm-s) 였다. 그 값으로 판정하면 정상 보고서를 SI 로 뒤집어 peak-G 가
    1000배 커진다(실측으로 확인).
    """
    kf = _deck_file(output_dir)
    if kf is None:
        return None
    card_fields = _import_card_fields()
    if card_fields is None:
        return None
    dens: list[float] = []
    try:
        lines = kf.read_text(encoding="utf-8", errors="ignore").splitlines()
    except OSError:
        return None
    want = False
    for ln in lines:
        s = ln.strip()
        if s.startswith("*"):
            want = s.upper().startswith("*MAT_")
            continue
        if not want or not s or s.startswith("$"):
            continue
        # *MAT 첫 데이터 줄: MID RO ... (제목 줄은 숫자가 아니라 걸러진다)
        f = card_fields(ln)
        if len(f) >= 2 and f[1]:
            try:
                ro = float(f[1])
            except ValueError:
                continue        # _TITLE 의 제목 줄 → 다음 줄이 데이터
            if ro > 0:
                dens.append(ro)
            want = False
    if not dens:
        return None
    dens.sort()
    return dens[len(dens) // 2]


def _apply_unit_system(sim_params, output_dir: Path) -> None:
    """덱 단위계를 추정해 MotionData 에 주입.

    impact 쪽 검출기(koo_impact_report.loader._detect_unit_system)를 재사용한다.
    없으면(패키지 부재) 조용히 기본값을 유지한다 — 세 패키지가 항상 함께
    설치되는 것은 아니므로 import 실패로 보고서를 죽이지 않는다.

    판정 근거는 **덱의 *MAT 밀도**이되, *CONTROL_TERMINATION 의 종료시각과 대조한다.
    밀도만으로는 초와 밀리초를 가를 수 없어서다(ton-mm-s 와 ton-mm-ms 는 강철이 둘 다
    7.85e-9). 두 신호가 어긋나면 **단정하지 않고 미검출로 남기고 사유를 적는다**
    — 틀린 단위로 자신 있게 환산하는 것보다 낫다. 미검출이어도 G 환산은 직전 값을
    유지한다(화면이 통째로 비면 그것대로 못 쓴다). 사유는 payload·findings 로 나간다.
    """
    density = _deck_density(output_dir)
    if density is None:
        note = ("덱 *MAT 밀도를 읽지 못해 단위계를 판정하지 못했습니다 — peak-G 는 "
                f"기본 환산 {MotionData.G_FACTOR:g} 로 계산한 값입니다.")
        print(f"[sphere] {note}")
        MotionData.set_unit_system("", note=note)
        return
    try:
        from koo_impact_report.loader import _detect_unit_system
    except Exception:
        note = ("단위계 검출기(koo_impact_report)가 없어 판정하지 못했습니다 — "
                f"peak-G 는 기본 환산 {MotionData.G_FACTOR:g} 로 계산한 값입니다.")
        print(f"[sphere] {note}")
        MotionData.set_unit_system("", note=note)
        return

    preset = _detect_unit_system(density)
    uid = str((preset or {}).get("id") or "")
    gf = _G_FACTOR_BY_UNIT.get(uid)
    if not uid or gf is None:
        note = (f"덱 밀도 {density:g} 로는 단위계를 판정할 수 없습니다 (g-mm-ms 등) — "
                f"peak-G 는 기본 환산 {MotionData.G_FACTOR:g} 로 계산한 값입니다.")
        print(f"[sphere] {note}")
        MotionData.set_unit_system("", note=note)
        return

    # 시간 단위 교차 확인. 낙하 덱의 해석 창은 1~5 ms 라 초 단위면 ENDTIM 이
    # 0.001~0.005 이다. 0.5 를 넘으면 그 덱의 시간 단위는 초가 아닐 가능성이 크고,
    # 그러면 가속도도 mm/s² 가 아니다 (peak-G 가 1e6 배 어긋난다).
    #
    # 다만 미검출로 **내리는** 것은 ton-mm-s 에서만 한다. 밀도가 s 와 ms 를 못
    # 가르는 것은 mm-tonne 계열뿐이고(강철이 둘 다 7.85e-9), SI(ρ≥1)에는 짝이 되는
    # ms 프리셋이 없다. SI 를 내리면 G 환산이 직전 값 9810(=ton-mm-s)으로 남아
    # m/s² 가속도를 mm/s² 계수로 나눈다 — 참 100 G 가 0.1 G 로 찍힌다. 그 값은
    # 덱이 SI 든 kg-m-ms 든 어느 가설로도 맞지 않으므로, 내리는 것이 개선이 아니다.
    # 대신 단서는 사유로 남겨 보고서에 싣는다.
    endtim = _deck_end_time(output_dir)
    caveat = ""
    if endtim is not None and endtim >= 0.5:
        if uid == "ton-mm-s":
            note = (f"덱 밀도({density:g})는 {uid} 를 가리키지만 *CONTROL_TERMINATION "
                    f"종료시각이 {endtim:g} 입니다 — 초 단위라면 비정상적으로 긴 해석 창이라 "
                    f"시간 단위가 ms 일 수 있습니다(그러면 peak-G 가 1e6 배 어긋납니다). "
                    f"단정하지 않고 미검출로 둡니다. peak-G 는 환산 "
                    f"{MotionData.G_FACTOR:g} 로 계산한 값입니다.")
            print(f"[sphere] {note}")
            MotionData.set_unit_system("", note=note)
            return
        caveat = (f"덱 밀도({density:g})로 {uid} 로 판정했지만 *CONTROL_TERMINATION "
                  f"종료시각이 {endtim:g} 입니다 — 초 단위 낙하 해석 창(1~5 ms)보다 "
                  f"훨씬 깁니다. 밀도만 SI 로 적은 mm-tonne 덱일 수 있으니 peak-G 를 "
                  f"읽기 전에 덱의 시간·길이 단위를 확인하십시오. peak-G 는 환산 "
                  f"{_G_FACTOR_BY_UNIT[uid]:g} 로 계산한 값입니다.")
        print(f"[sphere] {caveat}")

    if uid != MotionData.UNIT_SYSTEM:
        print(f"[sphere] 단위계 검출: {uid} (덱 밀도={density:g}) — "
              f"G 환산 {MotionData.G_FACTOR:g} → {gf:g}")
    else:
        print(f"[sphere] 단위계 확인: {uid} (덱 밀도={density:g})")
    # 표기 라벨도 함께 남긴다 — 사이드카가 이것을 실어야 federate 가 리비전 간
    # 단위 불일치를 본다. acc 만은 덱 단위가 아니라 "G" 다(peak_g 를 G 로 저장).
    _pl = dict((preset or {}).get("labels") or {})
    labels = {"acc": "G"}
    for _k in ("stress", "strain", "disp", "vel"):
        if _pl.get(_k) is not None:
            labels[_k] = _pl[_k]
    MotionData.set_unit_system(uid, gf, note=caveat, labels=labels)


#: 런이 적재에서 빠지는 사유. 사람에게 보일 문구이자 집계 키다.
DROP_NO_DROPSET = "output/<run>/DropSet.json 없음"
DROP_BAD_DROPSET = "DropSet.json 을 읽지 못함(깨짐/권한)"
DROP_NO_RESULT = "analysis_results/<run>/analysis_result.json 없음"


def load_dropset(run_dir: Path, reason: list | None = None) -> AngleCondition | None:
    """Load DropSet.json from a run folder.

    못 읽으면 None 이고, `reason` 을 주면 **왜** 못 읽었는지 한 줄 담는다.
    예전에는 `json.load` 가 맨몸이라 **깨진 파일 하나가 캠페인 적재를 통째로
    죽였다** — 979런짜리에서 그 대가가 크다. 깨짐도 사유로 세고 나머지는 계속
    읽는다. 조용히 넘기는 것이 아니라 세어서 말하는 것이다.
    """
    ds_path = run_dir / "DropSet.json"
    if not ds_path.exists():
        if reason is not None:
            reason.append(DROP_NO_DROPSET)
        return None

    try:
        with open(ds_path, encoding="utf-8") as f:
            ds = json.load(f)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as e:
        print(f"[sphere] {ds_path} 를 읽지 못했습니다 ({type(e).__name__}: {e})")
        if reason is not None:
            reason.append(DROP_BAD_DROPSET)
        return None

    orient = ds.get("initial_conditions", {}).get("orientation_euler_deg", {})
    return AngleCondition(
        angle_name="",  # will be resolved from doe_angles
        roll=orient.get("roll", 0.0),
        pitch=orient.get("pitch", 0.0),
        yaw=orient.get("yaw", 0.0),
    )


def load_part_names(output_dir: Path) -> dict[int, PartInfo]:
    """Load part names from the first available DropSet.json.

    "available" 은 **읽히는** 것이다. 예전에는 `json.load` 가 맨몸이라 첫
    DropSet.json 하나가 깨져 있으면 캠페인 적재가 통째로 죽었다 — 파트 이름
    때문에 979런이 날아가는 건 값이 너무 크다. 깨진 것은 사유를 남기고 다음
    런으로 넘어간다(조용히 넘기는 게 아니라 말하고 넘어간다).
    """
    parts: dict[int, PartInfo] = {}
    for run_dir in sorted(output_dir.iterdir()):
        ds_path = run_dir / "DropSet.json"
        if not ds_path.exists():
            continue
        try:
            with open(ds_path, encoding="utf-8") as f:
                ds = json.load(f)
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as e:
            print(f"[sphere] 파트 이름: {ds_path} 를 건너뜁니다 "
                  f"({type(e).__name__}: {e})")
            continue
        raw_parts = ds.get("model", {}).get("parts", {})
        for pid_str, pname in raw_parts.items():
            pid = int(pid_str)
            group = PartInfo.extract_group(pname)
            parts[pid] = PartInfo(part_id=pid, part_name=pname, group=group)
        break  # same model for all runs
    return parts


def round_keep_sig(v, decimals: int, sig: int = 4):
    """소수 `decimals` 자리로 반올림하되 **유효숫자 `sig` 자리는 지킨다**.

    캠페인 크기로 자릿수를 정하면 값의 크기를 보지 못한다 — 1144런 tier 의
    '변형률 소수 4자리' 규칙이 유효소성변형률 4.2e-5 를 0.0 으로 만들었고,
    화면 안내문은 그 0 을 "완전 탄성" 으로 읽어 준다. σ3 -0.0042 는 -0.0 이 되어
    federate 가 그것을 실측으로 읽었다. 큰 값의 자릿수는 늘리지 않으므로
    payload 크기는 그대로다. 비유한값은 0 이 아니라 None 이다.
    """
    if v is None:
        return None
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(v):
        return None
    if v == 0.0:
        return 0.0
    nd = max(decimals, sig - 1 - math.floor(math.log10(abs(v))))
    return round(v, nd)


def extreme_indices(n: int, arrays: list, target: int | None) -> list[int]:
    """구간마다 각 배열의 최대·최소 위치를 남기는 인덱스 (처음·끝 포함, 오름차순).

    '매 N번째 행'(`vals[::step]`)으로 줄이면 한두 샘플짜리 충격 피크가 통째로
    사라진다. 실캠페인 Test_006(992상태→42행→11점)에서 g 시계열 피크가 참피크의
    12%, 응력이 27% 까지 내려갔고, 화면 KPI(Peak G·펄스·CAI·핫스팟 요소)는 전부
    그 솎인 배열에서 다시 계산되었다.

    전역 피크가 든 구간은 그 위치를 그대로 내보내므로 값·시각·요소 ID 가 함께
    남는다. 구간 수는 `(target-2) // (2×배열수)` 라 결과 점수가 target 을
    넘지 않는다 — payload 예산은 그대로 두고 어느 점을 남길지만 바꾼다.
    """
    if n <= 0:
        return []
    if target is None or target <= 0 or n <= target:
        return list(range(n))
    srcs = [a for a in arrays if a is not None and len(a) == n] or [list(range(n))]
    buckets = max(1, (target - 2) // (2 * len(srcs)))
    buckets = min(buckets, n)
    keep = {0, n - 1}
    for vals in srcs:
        for b in range(buckets):
            lo, hi = b * n // buckets, (b + 1) * n // buckets
            imax = imin = None
            for i in range(lo, hi):
                v = vals[i]
                if not isinstance(v, (int, float)) or not math.isfinite(v):
                    continue
                if imax is None or v > vals[imax]:
                    imax = i
                if imin is None or v < vals[imin]:
                    imin = i
            if imax is not None:
                keep.add(imax)
                keep.add(imin)
    return sorted(keep)


def pulse_metrics(times: list, g_values: list) -> dict | None:
    """10% 문턱 위 구간의 펄스폭·피크·충격량·half-sine 등가. 못 재면 None.

    정의는 화면의 computePulseMetrics 와 **같다**. 화면은 이 지표를 줄인 배열로
    다시 계산하는데, 구간 극값만 남은 배열은 피크와 골 사이의 형상이 사라져
    사다리꼴 적분이 크게 빗나간다(합성 링다운에서 충격량 -22.7%). 피크 값은
    보존되므로 화면만 봐서는 그 오차가 드러나지 않는다 — 줄이기 전에 재 둔다.
    (peak_g·peak_vel 을 다운샘플 전에 챙기는 것과 같은 규칙이다.)
    """
    n = len(g_values)
    if n < 2 or len(times) != n:
        return None
    abs_g = [abs(v) for v in g_values if math.isfinite(v)]
    if len(abs_g) != n:
        return None
    peak = max(abs_g)
    if peak <= 0:
        return None
    thr = peak * 0.1
    hits = [i for i, v in enumerate(abs_g) if v >= thr]
    if not hits:
        return None
    s, e = hits[0], hits[-1]
    impulse = 0.0
    for i in range(s, e):
        dt = (times[i + 1] - times[i]) * 1000.0
        impulse += (abs_g[i] + abs_g[i + 1]) / 2.0 / 1e6 * dt
    peak_mg = peak / 1e6
    return {
        "pulse_width_ms": (times[e] - times[s]) * 1000.0,
        "peak_mg": peak_mg,
        "impulse": impulse,
        "hs_duration_ms": math.pi * impulse / (2.0 * peak_mg) if peak_mg > 0 else 0.0,
    }


def _load_stress_strain_csv(csv_path: Path, target_points: int | None = None) -> TimeSeriesData:
    """Load stress or strain CSV file.

    When target_points is set, the returned lists are downsampled but
    true_peak / true_peak_time retain the exact pre-downsample values.
    """
    ts = TimeSeriesData()
    # Single-pass read: keep all rows, then downsample after computing true peak.
    # (CSV files are small individually; memory bloat comes from retaining
    #  1144 of them simultaneously.)
    all_t: list[float] = []
    all_max: list[float] = []
    all_min: list[float] = []
    all_avg: list[float] = []
    all_eid: list[int] = []
    with open(csv_path, encoding="utf-8") as f:
        reader = csv.DictReader(f)
        max_col = min_col = avg_col = None
        has_eid = False
        for row in reader:
            if max_col is None:
                max_col = next(c for c in row if c.startswith("Max_") and c != "Max_Element_ID")
                min_col = next(c for c in row if c.startswith("Min_") and c != "Min_Element_ID")
                avg_col = next(c for c in row if c.startswith("Avg_"))
                has_eid = "Max_Element_ID" in row
            all_t.append(float(row["Time"]))
            all_max.append(float(row[max_col]))
            all_min.append(float(row[min_col]))
            all_avg.append(float(row[avg_col]))
            if has_eid:
                all_eid.append(int(row["Max_Element_ID"]))

    # Capture true peak before downsampling
    if all_max:
        peak_idx = max(range(len(all_max)), key=all_max.__getitem__)
        ts.true_peak = all_max[peak_idx]
        ts.true_peak_time = all_t[peak_idx]
    # 참최소도 같이 챙긴다. σ3/ε3 는 압축측이라 최솟값이 피크인데, 줄인 배열에서
    # min() 을 뽑으면 한 점짜리 압축 스파이크가 사라진다 (992상태 -412 → -30 MPa).
    if all_min:
        min_idx = min(range(len(all_min)), key=all_min.__getitem__)
        ts.true_min = all_min[min_idx]
        ts.true_min_time = all_t[min_idx]

    # 줄이더라도 구간별 최대·최소는 남긴다 — 피크가 든 행을 통째로 내보내므로
    # 값·시각·요소 ID 가 함께 보존된다 (매 N번째 행 방식은 이를 잃었다).
    idx = extreme_indices(len(all_t), [all_max, all_min], target_points)
    ts.times = [all_t[i] for i in idx]
    ts.max_values = [all_max[i] for i in idx]
    ts.min_values = [all_min[i] for i in idx]
    ts.avg_values = [all_avg[i] for i in idx]
    if all_eid:
        ts.max_element_ids = [all_eid[i] for i in idx]
    return ts


def _load_motion_csv(csv_path: Path, target_points: int | None = None) -> MotionData:
    """Load motion CSV file. Downsamples to target_points if given."""
    md = MotionData()
    cols = {
        "avg_disp_x": "Avg_Disp_X", "avg_disp_y": "Avg_Disp_Y", "avg_disp_z": "Avg_Disp_Z",
        "avg_disp_mag": "Avg_Disp_Mag",
        "avg_vel_x": "Avg_Vel_X", "avg_vel_y": "Avg_Vel_Y", "avg_vel_z": "Avg_Vel_Z",
        "avg_vel_mag": "Avg_Vel_Mag",
        "avg_acc_x": "Avg_Acc_X", "avg_acc_y": "Avg_Acc_Y", "avg_acc_z": "Avg_Acc_Z",
        "avg_acc_mag": "Avg_Acc_Mag",
        "max_disp_mag": "Max_Disp_Mag",
    }
    buf: dict[str, list[float]] = {k: [] for k in cols}
    all_t: list[float] = []
    with open(csv_path, encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            all_t.append(float(row["Time"]))
            for k, col in cols.items():
                buf[k].append(float(row[col]))

    # True peaks captured before downsampling
    if buf["avg_acc_mag"]:
        abs_acc = [abs(v) for v in buf["avg_acc_mag"]]
        idx = max(range(len(abs_acc)), key=abs_acc.__getitem__)
        md.true_peak_g = abs_acc[idx] / MotionData.G_FACTOR
        md.true_peak_g_time = all_t[idx]
    if buf["max_disp_mag"]:
        # Eroded elements leave free nodes whose displacement diverges to
        # inf/nan; a single such sample would make true_peak_disp inf and
        # poison the all-angle sphere ranking. Peak over finite samples only.
        finite_disp = [v for v in buf["max_disp_mag"] if math.isfinite(v)]
        n_dropped = len(buf["max_disp_mag"]) - len(finite_disp)
        if n_dropped:
            print(f"[sphere] WARN  {csv_path.name}: dropped {n_dropped} non-finite "
                  f"max_disp sample(s) (eroded free node?) from peak_disp")
        if finite_disp:
            md.true_peak_disp = max(finite_disp)
    if buf["avg_acc_mag"]:
        # 펄스 형상 지표(충격량·펄스폭·half-sine)도 줄이기 전에 잰다 —
        # 화면이 줄인 배열로 다시 재면 형상 적분이 20% 넘게 빗나간다.
        md.true_pulse = pulse_metrics(
            all_t, [v / MotionData.G_FACTOR for v in buf["avg_acc_mag"]])
    if buf["avg_vel_mag"]:
        # 최대 속도도 줄이기 전에 챙긴다 — 화면의 '최악 속도' 가 줄인 배열에서
        # 나오면 실캠페인(992상태→42행)에서 25% 까지 낮게 찍혔다.
        finite_vel = [abs(v) for v in buf["avg_vel_mag"] if math.isfinite(v)]
        if finite_vel:
            md.true_peak_vel = max(finite_vel)

    # 가속도·속도·변위의 극값을 모두 남기는 인덱스로 한 번에 줄인다
    # (배열마다 따로 줄이면 같은 인덱스라는 보장이 길이 우연에 기댄다).
    idx = extreme_indices(
        len(all_t),
        [buf["avg_acc_mag"], buf["avg_vel_mag"], buf["max_disp_mag"], buf["avg_disp_mag"]],
        target_points,
    )
    md.times = [all_t[i] for i in idx]
    for k in cols:
        setattr(md, k, [buf[k][i] for i in idx])
    return md


def _resolve_angle(
    dropset_angle: AngleCondition,
    doe_angles: dict[str, AngleCondition],
) -> AngleCondition:
    """Match DropSet angle to named DOE angle.

    키 한 번으로 못 찾으면 허용오차 안에서 가장 가까운 DOE 를 찾는다 — 두 파일이
    같은 각도를 0.1° 반올림 경계 양쪽에 적어 둔 경우를 살린다. 허용오차 밖이면
    붙이지 않는다(가까운 이름을 빌려 오면 그 런이 남의 각도로 보고된다).
    """
    matched = doe_angles.get(
        _angle_key(dropset_angle.roll, dropset_angle.pitch, dropset_angle.yaw)
    )
    if matched is None:
        matched = _nearest_doe_angle(dropset_angle, doe_angles)
    if matched is not None:
        return AngleCondition(
            angle_name=matched.angle_name,
            roll=dropset_angle.roll,
            pitch=dropset_angle.pitch,
            yaw=dropset_angle.yaw,
            category=matched.category,
        )
    # No match - generate name from angles.
    # yaw 를 빼면 (35.26,45,0) 과 (35.26,45,90) 이 같은 'R35_P45' 가 되어 서로
    # 다른 런이 한 이름으로 겹친다 — 연합 어댑터는 이 이름을 셀 키로 쓰고(하나가
    # 조용히 대체된다), sphere 화면은 이름으로 런을 찾는다. 세 축을 0.1° 까지 쓴다.
    return AngleCondition(
        angle_name=(f"R{_angle_text(dropset_angle.roll)}"
                    f"_P{_angle_text(dropset_angle.pitch)}"
                    f"_Y{_angle_text(dropset_angle.yaw)}"),
        roll=dropset_angle.roll,
        pitch=dropset_angle.pitch,
        yaw=dropset_angle.yaw,
        category="unknown",
    )


def _nearest_doe_angle(
    dropset_angle: AngleCondition,
    doe_angles: dict[str, AngleCondition],
) -> AngleCondition | None:
    """세 축 모두 허용오차 안인 DOE 중 가장 가까운 것. 없으면 None."""
    best, best_err = None, None
    for ac in doe_angles.values():
        err = max(
            abs(ac.roll - dropset_angle.roll),
            abs(ac.pitch - dropset_angle.pitch),
            abs(ac.yaw - dropset_angle.yaw),
        )
        if err > _ANGLE_MATCH_TOL_DEG:
            continue
        if best_err is None or err < best_err:
            best, best_err = ac, err
    return best


def _collect_hotspot_clusters(ar: dict, part_ids: set[int] | None) -> list[dict]:
    """analysis_result.json 의 hotspot_clusters 를 (선택적으로) 파트로 걸러 반환.

    항목은 파트 × 기준량 × 요소종류다. 군집 배열이 비어 있는 항목은 버린다 —
    남겨 두면 리포트가 "군집 있음" 으로 판단해 빈 그림을 그린다.
    구버전 산출물이나 --hotspot-clusters 없이 돌린 런에는 키 자체가 없다.
    """
    raw = ar.get("hotspot_clusters")
    if not isinstance(raw, list):
        return []
    out = []
    for item in raw:
        if not isinstance(item, dict) or not item.get("clusters"):
            continue
        if part_ids is not None:
            try:
                pid = int(item.get("part_id"))
            except (TypeError, ValueError):
                continue
            if pid not in part_ids:
                continue
        out.append(item)
    return out


def load_simulation_result(
    analysis_dir: Path,
    output_dir: Path,
    run_name: str,
    doe_angles: dict[str, AngleCondition],
    part_info: dict[int, PartInfo],
    target_points: int | None = None,
    hotspot_part_ids: set[int] | None = None,
    reason: list | None = None,
) -> SimulationResult | None:
    """Load complete analysis result for one run.

    `reason` 을 주면 None 을 돌려줄 때 **그 사유**를 한 줄 담는다. 호출부가
    `sr is None` 만 보고 조용히 버리면 "Loaded 0 results" 의 까닭을 아무도
    모른다(M3_P2 샤드에서 실제로 그랬다). 사유를 호출부가 **다시 판정하지
    않는** 이유는 같은 조건이 두 곳에 생기면 한쪽만 바뀌어 조용히 틀리기
    때문이다 — `__main__.py` 903줄이 경고하는 복제 함정과 같은 부류다.
    """
    result_dir = analysis_dir / run_name
    run_output_dir = output_dir / run_name

    # Load angle from DropSet.json
    ds_angle = load_dropset(run_output_dir, reason=reason)
    if ds_angle is None:
        return None
    angle = _resolve_angle(ds_angle, doe_angles)

    # Load analysis_result.json for metadata
    json_path = result_dir / "analysis_result.json"
    if not json_path.exists():
        if reason is not None:
            reason.append(DROP_NO_RESULT)
        return None

    with open(json_path, encoding="utf-8") as f:
        ar = json.load(f)

    meta = ar.get("metadata", {})
    sim_result = SimulationResult(
        run_folder=run_name,
        angle=angle,
        num_states=meta.get("num_states", 0),
        start_time=meta.get("start_time", 0.0),
        end_time=meta.get("end_time", 0.0),
    )

    sim_result.hotspot_clusters = _collect_hotspot_clusters(ar, hotspot_part_ids)
    # 어느 빌드로 분석한 런인지. 없으면 담지 않는다 (2026-09-13 이전 산출물).
    tc = meta.get("tool_commit")
    if isinstance(tc, str) and tc:
        sim_result.tool_commit = tc

    analyzed_parts = set(meta.get("analyzed_parts", []))

    # Load CSV data for each part
    for pid in analyzed_parts:
        pi = part_info.get(pid, PartInfo(part_id=pid, part_name=f"Part_{pid}", group="Unknown"))
        pr = PartResult(part=pi)

        # Stress CSV
        stress_csv = result_dir / "stress" / f"part_{pid}_von_mises.csv"
        if stress_csv.exists():
            pr.stress = _load_stress_strain_csv(stress_csv, target_points)

        # 주응력 CSV (있을 때만 — 구버전 산출물엔 없다). σ1/σ3 각각 독립적으로
        # 없을 수 있으므로 따로 확인한다.
        principal_csv = result_dir / "stress" / f"part_{pid}_max_principal_stress.csv"
        if principal_csv.exists():
            pr.principal = _load_stress_strain_csv(principal_csv, target_points)
        principal_min_csv = result_dir / "stress" / f"part_{pid}_min_principal_stress.csv"
        if principal_min_csv.exists():
            pr.principal_min = _load_stress_strain_csv(principal_min_csv, target_points)

        # 주변형률 ε1/ε3 — 변형률 텐서가 실린 덱에서만 나온다. 없으면 건너뛴다.
        for _attr, _fn in (("principal_strain", "max_principal_strain"),
                           ("principal_strain_min", "min_principal_strain"),
                           ("vm_strain", "von_mises_strain")):
            _csv = result_dir / "strain" / f"part_{pid}_{_fn}.csv"
            if _csv.exists():
                setattr(pr, _attr, _load_stress_strain_csv(_csv, target_points))

        # Strain CSV
        strain_csv = result_dir / "strain" / f"part_{pid}_eff_plastic_strain.csv"
        if strain_csv.exists():
            pr.strain = _load_stress_strain_csv(strain_csv, target_points)

        # Motion CSV
        motion_csv = result_dir / "motion" / f"part_{pid}_motion.csv"
        if motion_csv.exists():
            pr.motion = _load_motion_csv(motion_csv, target_points)

        sim_result.parts[pid] = pr

    return sim_result


def compute_angular_spacing(angles: list[AngleCondition]) -> float:
    """Compute mean nearest-neighbor angular distance in degrees."""
    if len(angles) < 2:
        return 0.0

    # Convert to unit vectors on sphere
    vectors = []
    for a in angles:
        lon, lat = a.to_spherical()
        x = math.cos(lat) * math.cos(lon)
        y = math.cos(lat) * math.sin(lon)
        z = math.sin(lat)
        vectors.append((x, y, z))

    min_dists = []
    for i, v1 in enumerate(vectors):
        nearest = float("inf")
        for j, v2 in enumerate(vectors):
            if i == j:
                continue
            dot = max(-1.0, min(1.0, v1[0]*v2[0] + v1[1]*v2[1] + v1[2]*v2[2]))
            angle_rad = math.acos(dot)
            nearest = min(nearest, angle_rad)
        if nearest < float("inf"):
            min_dists.append(nearest)

    return math.degrees(sum(min_dists) / len(min_dists)) if min_dists else 0.0


def _import_energy_flow_deps():
    """koo_deep_report 의 flow 빌더/컨택맵/바이나웃 리더를 소프트 임포트.

    설치 안 됐거나 sys.path 에 없으면 sibling 패키지 경로(python/koo_deep_report)
    를 한 번 추가해 재시도. 그래도 실패하면 (None, None, None) — 호출측이 조용히
    에너지 흐름을 건너뛴다(무음 실패 금지 위해 호출측이 로그를 남김).
    """
    try:
        from koo_deep_report.core.binout_reader import parse_binout
        from koo_deep_report.core.contact_map import parse_contact_map
        from koo_deep_report.core.energy_flow_builder import build_flow_graph
        return parse_binout, parse_contact_map, build_flow_graph
    except Exception:
        pass
    try:
        import sys
        # loader.py → koo_sphere_report → python/ → koo_deep_report
        sibling = Path(__file__).resolve().parents[2] / "koo_deep_report"
        if sibling.exists() and str(sibling) not in sys.path:
            sys.path.insert(0, str(sibling))
        from koo_deep_report.core.binout_reader import parse_binout
        from koo_deep_report.core.contact_map import parse_contact_map
        from koo_deep_report.core.energy_flow_builder import build_flow_graph
        return parse_binout, parse_contact_map, build_flow_graph
    except Exception:
        return None, None, None


def _find_binout(run_output_dir: Path) -> Path | None:
    """run 폴더에서 binout 파일 탐색. Output/ 하위 우선."""
    for base in (run_output_dir / "Output", run_output_dir):
        for cand in ("binout0000", "binout", "binout00000"):
            p = base / cand
            if p.exists():
                return p
        bins = sorted(base.glob("binout*")) if base.exists() else []
        if bins:
            return bins[0]
    return None


def _find_kfile(run_output_dir: Path) -> Path | None:
    """run 폴더에서 keyword(.k) 파일 탐색. DropSet.k 우선."""
    for base in (run_output_dir, run_output_dir / "Output"):
        p = base / "DropSet.k"
        if p.exists():
            return p
    for base in (run_output_dir, run_output_dir / "Output"):
        ks = sorted(base.glob("*.k")) if base.exists() else []
        if ks:
            return ks[0]
    return None


#: 시계열까지 담을 run_folder 수의 상한. **단일 출처** — html_report 가 이 값을
#: 가져다 쓴다. 두 곳에 두면 한쪽만 바뀌어, 로더가 60개만 남겼는데 리포트는
#: 80개를 담으려 하는 식으로 조용히 어긋난다.
FLOW_DETAIL_LIMIT = 60


def _resolve_parallel_runs(n: int) -> int:
    """`--parallel-runs` 값 → 실제 워커 수.

    0 = auto. SLURM 잡 안에서는 **배정받은 CPU** 를 따른다 — 노드 전체 코어를
    쓰면 다른 잡을 밀어낸다. 밖에서는 cpu_count.
    """
    import os
    if n is None or n < 0:
        return 1
    if n > 0:
        return n
    env = os.environ.get("SLURM_CPUS_PER_TASK")
    if env and env.isdigit() and int(env) > 0:
        return int(env)
    return os.cpu_count() or 1


def _slim_flow(g: dict) -> dict:
    """흐름 dict → **전 각도에 필요한 스칼라만**. 시계열은 버린다.

    흐름을 쓰는 데가 넷인데 시계열이 필요한 건 하나(`_compact_energy_flows`,
    상위 `FLOW_DETAIL_LIMIT` 개)뿐이다. 나머지 셋 —
    `_contact_profile`(파트쌍 pf/ti/tw) · `_contact_trust`(contact_metrics) ·
    `_attach_part_energy`(파트별 IE/KE 스칼라 6개) — 은 전 각도를 보지만
    **스칼라만** 읽는다.

    그래서 여기서 줄인 모양이 그 셋의 **구조적 부분집합**이 되게 맞춘다.
    리포트 쪽은 고칠 것이 없다 — `nodes` 가 없으니 시계열 소비처는 알아서
    건너뛰고, `edges`·`contact_metrics` 는 그대로 읽힌다.

    실측(mini26): 전체 0.60 MB/run → 스칼라 0.0005 MB/run, **1266배**.
    M3_P2(87 MB/run × 979)의 85 GB 누적이 이것 때문에 생긴다.
    """
    edges = []
    pf_max = 0.0
    for e in (g.get("edges") or []):
        pf = float(e.get("peak_force") or 0.0)
        pf_max = max(pf_max, pf)
        edges.append({
            "src": e.get("src"), "dst": e.get("dst"),
            "contact_id": e.get("contact_id", -1), "name": e.get("name", ""),
            "peak_force": pf,
            "total_impulse": float(e.get("total_impulse") or 0.0),
            "total_work": e.get("total_work"),      # None = 셈하지 못함(한쪽이 파트가 아님)
        })
    # 파트별 에너지 — _attach_part_energy 가 쓰는 스칼라 6개뿐이다.
    pe = {}
    for node in (g.get("nodes") or []):
        nid = str(node.get("node_id") or "")
        if not nid.isdigit():
            continue
        vals = {k: node.get(k) for k in
                ("peak_ie", "peak_ie_time", "peak_ke", "peak_ke_time",
                 "final_ie", "final_ke")}
        if any(v is not None for v in vals.values()):
            pe[nid] = vals
    # 🔴 **줄였다는 사실을 산출물에 적는다.** report.json 은 energy_flows 를
    #    그대로 싣고 온톨로지·DynaForge 가 그걸 읽는다. 표식이 없으면
    #    `first_engage_t` 가 없는 것이 "안 쟀다" 인지 "메모리 때문에 뺐다" 인지
    #    읽는 쪽이 구분할 수 없다.
    out = {"edges": edges, "scalars_only": True,
           "dropped": ["first_engage_t", "first_engage_idx", "confidence",
                       "depth_map", "force_mag_ts", "impulse_cum_ts", "nodes"],
           "_part_energy": pe, "_pf_max": pf_max}
    cm = g.get("contact_metrics")
    if cm:
        out["contact_metrics"] = cm
    return out


def _attach_slim_energy(sr, slim: dict) -> None:
    """`_slim_flow` 가 남긴 파트별 스칼라를 SimulationResult 에 붙인다.

    값이 없는 파트는 건드리지 않는다 — None 유지. 0 으로 채우면
    '계측 안 됨' 이 '0 이었음' 으로 둔갑한다.
    """
    from .models import PartEnergy
    for nid, vals in (slim.get("_part_energy") or {}).items():
        pr = sr.parts.get(int(nid))
        if pr is not None:
            pr.energy = PartEnergy(**vals)


def _flow_pass1(job):
    """1패스 워커 — 흐름을 만들어 **캐시에 쓰고 스칼라만** 돌려준다.

    큰 것을 돌려주면 부모가 전부 받아 들게 되어 봉우리가 그대로다. 그래서
    워커는 `_slim_flow` 결과만 보낸다(run 당 수백 바이트).
    프로세스 풀이 집을 수 있게 **모듈 수준 함수**로 둔다.
    """
    test_dir, run_dir, run_folder, part_names = job
    test_dir, run_dir = Path(test_dir), Path(run_dir)
    fp = _flow_fingerprint(run_dir)
    g = _flow_cache_load(test_dir, run_folder, fp)
    hit = g is not None
    if not hit:
        g = load_energy_flow(run_dir, part_names)
        if g:
            _flow_cache_save(test_dir, run_folder, fp, g)
    if not g:
        return run_folder, None, hit
    return run_folder, _slim_flow(g), hit


def _attach_part_energy(sr, flow: dict) -> None:
    """흐름 그래프의 파트 노드 → SimulationResult.parts[pid].energy.

    흐름 탭(최상위 energy_flows)에만 있던 파트별 IE/KE 를 파트 단위로도
    쓸 수 있게 승격한다. 노드가 없거나 값이 없는 파트는 건드리지 않는다
    (None 유지 — 0 으로 채우면 '계측 안 됨' 이 '0 이었음' 으로 둔갑한다).
    """
    from .models import PartEnergy

    for node in (flow.get("nodes") or []):
        nid = str(node.get("node_id") or "")
        if not nid.isdigit():          # iface:/set: 유령 노드는 파트가 아니다
            continue
        pr = sr.parts.get(int(nid))
        if pr is None:
            continue
        vals = {k: node.get(k) for k in
                ("peak_ie", "peak_ie_time", "peak_ke", "peak_ke_time",
                 "final_ie", "final_ke")}
        if all(v is None for v in vals.values()):
            continue
        pr.energy = PartEnergy(**vals)


def load_energy_flow(
    run_output_dir: Path,
    part_names: dict[int, str],
    deps=None,
) -> dict:
    """한 run 의 binout + keyword → 중립 에너지 흐름 dict.

    자유낙하(임팩터 파트 없음)라 impactor_pid=None — 빌더가 최조기 접촉
    엔드포인트를 root 로 승격한다. 조립 불가(파일 부재/lasso 부재/파싱 실패)면
    빈 dict 를 돌려주고 사유를 stdout 에 남긴다(무음 실패 금지).
    """
    if deps is None:
        deps = _import_energy_flow_deps()
    parse_binout, parse_contact_map, build_flow_graph = deps
    if parse_binout is None:
        return {}

    binout_path = _find_binout(run_output_dir)
    if binout_path is None:
        print(f"[sphere] energy-flow skip {run_output_dir.name}: no binout* file")
        return {}
    try:
        binout = parse_binout(binout_path)
    except Exception as e:
        print(f"[sphere] energy-flow skip {run_output_dir.name}: binout parse failed ({e})")
        return {}
    if binout is None or binout.matsum is None:
        print(f"[sphere] energy-flow skip {run_output_dir.name}: "
              f"no matsum (lasso missing or empty binout)")
        return {}

    # contact_map 은 소프트 — .k 부재/파싱실패면 None(빌더가 pseudo 강등)
    contact_map = None
    kfile = _find_kfile(run_output_dir)
    if kfile is not None:
        try:
            contact_map = parse_contact_map(kfile, part_names=part_names)
        except Exception as e:
            print(f"[sphere] energy-flow {run_output_dir.name}: contact_map failed ({e}), "
                  f"demoting to pseudo nodes")
            contact_map = None

    try:
        g = build_flow_graph(binout, contact_map, part_names,
                             impactor_pid=None, max_pts=120)
    except Exception as e:
        print(f"[sphere] energy-flow skip {run_output_dir.name}: build failed ({e})")
        return {}
    if not g or not g.get("nodes"):
        print(f"[sphere] energy-flow skip {run_output_dir.name}: builder returned empty")
        return {}

    # 접촉력 계측·검증 — binout/contact_map 을 이미 만들었으니 여기서 함께 낸다.
    # 흐름 dict 안에 넣어 두면 per-run 캐시가 그대로 살린다.
    try:
        from koo_deep_report.core.contact_metrics import build_contact_metrics
        g["contact_metrics"] = build_contact_metrics(binout, contact_map, part_names)
    except Exception as e:      # noqa: BLE001
        print(f"[sphere] contact-metrics skip {run_output_dir.name}: {e}")
    return g


# --- per-run 흐름 캐시 --------------------------------------------------------
# <test_dir>/.sphere_flow_cache/v<N>/<run_folder>.json — 흐름이 순수 dict 라
# JSON 왕복이 무손실. best-effort: 읽기/쓰기 실패는 조용히 miss/skip
# (읽기전용 NFS 안전). 지문은 내용 해시가 아닌 stat(size:mtime_ns) — ~ms.
# 🔴 **빌더(energy_flow_builder)의 출력 꼴이 바뀌면 반드시 올린다.**
# 지문은 binout·k 파일의 stat 과 이 번호뿐이라, 빌더 코드가 바뀌어도 파일이
# 그대로면 옛 캐시가 계속 "맞다" 고 판정된다.
# v4: 63bad07(2026-09-17)이 total_impulse·peak_force 를 _r4(4자리 반올림)에서
#     원값으로 바꾸고 first_engage_t 를 더했는데 번호를 7-21 이후 3 으로 두어,
#     그 전에 만든 캐시가 계속 쓰였다. 실측(Test_Postprocess_v14 CID 92):
#     캐시 total_impulse 0.4151 · first_engage_t 없음 / 새로 셈하면 0.415073 ·
#     first_engage_t 1.9998e-05. 작은 접촉의 충격량이 0.0 으로 사라지고
#     't=0 부터 접촉' 이 되살아나는 바로 그 결함이다(22엣지 전부).
_FLOW_CACHE_SCHEMA = 4


def _flow_fingerprint(run_output_dir: Path) -> str:
    """binout + 사용 .k 의 size:mtime_ns 지문. 파일 부재도 지문에 반영."""
    parts = [f"schema={_FLOW_CACHE_SCHEMA}"]
    for tag, p in (("binout", _find_binout(run_output_dir)),
                   ("kfile", _find_kfile(run_output_dir))):
        if p is None:
            parts.append(f"{tag}=none")
            continue
        try:
            st = p.stat()
            parts.append(f"{tag}={st.st_size}:{st.st_mtime_ns}")
        except OSError:
            parts.append(f"{tag}=missing")
    return "|".join(parts)


def _flow_cache_path(test_dir: Path, run_folder: str) -> Path:
    return test_dir / ".sphere_flow_cache" / f"v{_FLOW_CACHE_SCHEMA}" / f"{run_folder}.json"


def _flow_cache_load(test_dir: Path, run_folder: str, fp: str) -> dict | None:
    """지문 일치 시 캐시된 흐름 dict, 아니면 None(=miss)."""
    try:
        with open(_flow_cache_path(test_dir, run_folder), encoding="utf-8") as f:
            obj = json.load(f)
        if obj.get("fp") != fp:
            return None
        flow = obj.get("flow")
        return flow if isinstance(flow, dict) and flow.get("nodes") else None
    except Exception:  # noqa: BLE001 — 캐시는 언제나 miss 로 강등
        return None


def _flow_cache_save(test_dir: Path, run_folder: str, fp: str, flow: dict) -> None:
    """tmp 에 쓰고 rename(atomic) — 동시 실행/중단에도 반파일 없음. 실패는 skip."""
    import tempfile
    path = _flow_cache_path(test_dir, run_folder)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile("w", dir=str(path.parent), delete=False,
                                         suffix=".tmp", encoding="utf-8") as tf:
            json.dump({"fp": fp, "flow": flow}, tf, ensure_ascii=False)
            tmp_name = tf.name
        Path(tmp_name).replace(path)
    except Exception:  # noqa: BLE001
        pass


def load_all(test_dir: Path, hotspot_part_ids: set[int] | None = None,
             parallel_runs: int = 1) -> tuple[
    str, str, SimulationParams, dict[int, PartInfo],
    list[SimulationResult], dict[str, AngleCondition], dict, dict,
]:
    """Load all data for a test directory.

    Returns: (project_name, doe_strategy, sim_params, part_info, results,
              doe_angles, energy_flows, tool_builds)

    tool_builds: {unified_analyzer 빌드 커밋: 런 수}. 여러 개면 캠페인이 서로 다른
    판으로 분석된 것이다.

    drop_reasons: {사유: 건수} — 적재에서 빠진 런. 빈 dict 면 전부 읽혔다.
    energy_flows: {run_folder: neutral flow dict} — 파트간 접촉 에너지 전달.
    """
    test_dir = Path(test_dir)
    output_dir = test_dir / "output"
    analysis_dir = test_dir / "analysis_results"

    # Load config
    project_name, doe_strategy, sim_params, doe_angles = load_runner_config(test_dir)

    # 단위계 검출 — 실패해도 계속 진행한다(기본 ton-mm-s 유지 + 사유 출력).
    # 여기서 예외가 새면 보고서 전체가 죽으므로 절대 올리지 않는다.
    try:
        _apply_unit_system(sim_params, output_dir)
    except Exception as _e:      # noqa: BLE001
        _note = (f"단위계 검출이 {type(_e).__name__} 으로 중단됐습니다 ({_e}) — "
                 f"peak-G 는 기본 환산 {MotionData.G_FACTOR:g} 로 계산한 값입니다.")
        print(f"[sphere] {_note}")
        MotionData.set_unit_system("", note=_note)

    # Load part names
    part_info = load_part_names(output_dir)

    # Load each analysis result with downsampling to cap RAM use.
    # Target points chosen to give 4x safety margin over the final report's
    # downsample step (html_report/json_report use these same thresholds).
    results: list[SimulationResult] = []
    #: 적재에서 빠진 런의 사유별 건수. 0건이어도 키를 만들지 않는다.
    drop_reasons: dict[str, int] = {}
    if analysis_dir.exists():
        run_dirs = [
            d for d in sorted(analysis_dir.iterdir())
            if d.is_dir() and d.name.startswith("Run_")
        ]
        n_runs = len(run_dirs)
        # Same tier formula as html_report.py, but 4x to preserve resolution
        # for possible re-aggregation / alt report configs.
        if n_runs <= 50:
            report_pts = 100
        elif n_runs <= 200:
            report_pts = 30
        elif n_runs <= 500:
            report_pts = 15
        else:
            report_pts = 10
        load_target = report_pts * 4
        for result_folder in run_dirs:
            _why: list = []
            sr = load_simulation_result(
                analysis_dir, output_dir, result_folder.name, doe_angles, part_info,
                target_points=load_target,
                hotspot_part_ids=hotspot_part_ids,
                reason=_why,
            )
            if sr is not None:
                results.append(sr)
            else:
                # 조용히 버리지 않는다 — 사유별로 세어 두고 __main__ 이 말한다.
                r = _why[0] if _why else "사유 미상"
                drop_reasons[r] = drop_reasons.get(r, 0) + 1

    # 분석에 쓰인 빌드 집계. 여러 개면 캠페인이 섞인 판으로 분석된 것이라
    # 리포트에서 그 사실이 보여야 한다 (docs/postproc_gap_2026-09/plan.md §P0-3).
    tool_builds: dict = {}
    n_unknown = 0
    for sr in results:
        c = getattr(sr, "tool_commit", "")
        if c:
            tool_builds[c] = tool_builds.get(c, 0) + 1
        else:
            n_unknown += 1
    if results:
        parts = [f"{k}({v}런)" for k, v in sorted(tool_builds.items())]
        # 기록이 없는 런도 세어 말한다. "1개 빌드" 로만 보고하면 나머지가 같은
        # 판인 것처럼 읽힌다 — 실제로는 어느 판인지 모르는 것이다.
        if n_unknown:
            parts.append(f"기록 없음({n_unknown}런, 2026-09-13 이전 산출물)")
        if len(tool_builds) > 1 or (tool_builds and n_unknown):
            print("[sphere] ⚠ 런마다 분석 빌드가 다릅니다 — " + ", ".join(parts))
        elif tool_builds:
            print("[sphere] 분석 빌드: " + parts[0])
        else:
            print(f"[sphere] 분석 빌드: 기록 없음 ({n_unknown}런) — "
                  "2026-09-13 이전 unified_analyzer 로 분석된 산출물입니다")

    # 핫스팟 군집 수집 결과를 사실대로 알린다. 0 이면 탭이 안 나오므로,
    # 왜 안 나오는지(군집 미산출 vs 파트 필터에 안 걸림)를 여기서만 말할 수 있다.
    if results:
        n_hs = sum(1 for sr in results if sr.hotspot_clusters)
        if n_hs:
            n_items = sum(len(sr.hotspot_clusters) for sr in results)
            print(f"[sphere] 핫스팟 군집: {n_hs}/{len(results)} run, {n_items}항목")
        elif hotspot_part_ids is not None:
            print(f"[sphere] 핫스팟 군집: 파트 {sorted(hotspot_part_ids)} 에 해당하는 "
                  f"군집이 없습니다 — 핫스팟 탭을 내보내지 않습니다")
        else:
            print("[sphere] 핫스팟 군집: 산출물에 없습니다 "
                  "(unified_analyzer 를 --hotspot-clusters 로 다시 돌리면 생깁니다) — "
                  "핫스팟 탭을 내보내지 않습니다")

    # Auto-detect pitch/roll convention swap.
    # Standard: roll ∈ [-90, 90] (latitude), pitch ∈ [-180, 180] (longitude).
    # Some DOE generators swap them: pitch ∈ [-90, 90], roll ∈ [-180, 180].
    all_angles = [sr.angle for sr in results]
    if all_angles:
        max_abs_roll = max(abs(a.roll) for a in all_angles)
        max_abs_pitch = max(abs(a.pitch) for a in all_angles)
        need_swap = max_abs_roll > 91 and max_abs_pitch <= 91
        if need_swap:
            for sr in results:
                sr.angle.swap_axes = True
            for ac in doe_angles.values():
                ac.swap_axes = True

    # --- 파트간 에너지 흐름: run 별 binout + keyword → 흐름 dict --------------
    # 결과가 있는 run 만 대상(보고서 탭이 소비). 의존성 부재/파일 부재는
    # load_energy_flow 가 로그 남기고 빈 dict → 여기서 스킵(무회귀).
    # per-run JSON 캐시: 지문(hit) 이면 파싱 생략, 빈 흐름은 캐시하지 않음.
    # ── 2패스 ────────────────────────────────────────────────────────
    # 예전에는 전 run 의 흐름을 **전부 메모리에 들고** 그대로 반환했다.
    # 0.087 GB/run × 979 = 85 GB — M3_P2 의 MaxRSS 84.7 GB 가 그것이다.
    # 봉우리는 캐시 생성 비용이 아니라 **최종 누적분**이라, 앞단만 병렬화해도
    # 안 내려간다.
    #
    # 1패스: 흐름을 만들어 캐시에 쓰고 **스칼라만** 남긴다(전체는 버린다).
    # 2패스: 그 스칼라로 순위를 매겨 **상위 FLOW_DETAIL_LIMIT 개만** 캐시에서
    #        되읽는다. 캐시 히트라 binout 재파싱이 없어 거의 공짜다.
    # 봉우리 ≈ 상위 60개 + 전 run 스칼라 ≈ 5 GB (85 GB → 16배↓).
    energy_flows: dict = {}
    part_names = {pid: pi.part_name for pid, pi in part_info.items()}
    deps = _import_energy_flow_deps()
    if deps[0] is not None and results:
        jobs = [(str(test_dir), str(output_dir / sr.run_folder), sr.run_folder,
                 part_names) for sr in results]
        by_folder = {sr.run_folder: sr for sr in results}
        n_hit = 0
        slim_all: dict[str, dict] = {}

        workers = _resolve_parallel_runs(parallel_runs)
        if workers > 1 and len(jobs) > 1:
            import concurrent.futures as _cf
            print(f"[sphere] flow 1패스: 워커 {workers}개로 {len(jobs)}런")
            with _cf.ProcessPoolExecutor(max_workers=workers) as ex:
                for folder, slim, hit in ex.map(_flow_pass1, jobs):
                    n_hit += 1 if hit else 0
                    if slim:
                        slim_all[folder] = slim
        else:
            for job in jobs:
                folder, slim, hit = _flow_pass1(job)
                n_hit += 1 if hit else 0
                if slim:
                    slim_all[folder] = slim

        for folder, slim in slim_all.items():
            _attach_slim_energy(by_folder[folder], slim)
            energy_flows[folder] = slim

        # 2패스 — 시계열이 필요한 상위 몇 개만 되읽는다.
        if len(slim_all) > FLOW_DETAIL_LIMIT:
            top = sorted(slim_all, key=lambda f: -slim_all[f].get("_pf_max", 0.0))
            top = top[:FLOW_DETAIL_LIMIT]
        else:
            top = list(slim_all)
        n_full = 0
        for folder in top:
            run_dir = output_dir / folder
            g = _flow_cache_load(test_dir, folder, _flow_fingerprint(run_dir))
            if g:
                energy_flows[folder] = g      # 시계열까지 있는 판으로 교체
                n_full += 1
        # 내부용 키는 산출물로 내보내지 않는다 (적재 중에만 쓴다).
        for g in energy_flows.values():
            g.pop("_part_energy", None)
            g.pop("_pf_max", None)
        print(f"[sphere] flow cache: {n_hit}/{len(results)} hit · "
              f"시계열 보유 {n_full}/{len(slim_all)} (나머지는 스칼라만)")
        n_e = sum(1 for sr in results for pr in sr.parts.values() if pr.energy)
        if n_e:
            print(f"[sphere] 파트별 에너지(IE/KE) 부착: {n_e}건")
    elif deps[0] is None and results:
        print("[sphere] energy-flow: koo_deep_report not importable — "
              "flow tab will be empty (install koo_deep_report + lasso to enable)")

    return (project_name, doe_strategy, sim_params, part_info, results,
            doe_angles, energy_flows, tool_builds, drop_reasons)
