"""koo_deep_report CLI entry point."""
from __future__ import annotations
import argparse
import functools
import io
import json
import math
import os
import re
import subprocess
import sys
from pathlib import Path

# Force UTF-8 stdout/stderr on Windows (prevents cp949 UnicodeEncodeError)
if sys.platform == "win32":
    for _stream_name in ("stdout", "stderr"):
        _stream = getattr(sys, _stream_name)
        if _stream and hasattr(_stream, "buffer"):
            setattr(sys, _stream_name,
                    io.TextIOWrapper(_stream.buffer, encoding="utf-8",
                                     errors="replace", line_buffering=True))

from .core.sim_detector import find_files
from .core.glstat_reader import parse_glstat
from .core.d3plot_reader import run_analysis, find_unified_analyzer
from .core.binout_reader import parse_binout
from .render.job_builder import RenderConfig, SectionViewRenderConfig
from .report.models import SingleResult, PartSummary
from .report.html_report import generate_html


_SUBCOMMANDS = {"batch", "compare", "gui", "figures"}


def main() -> None:
    # Detect subcommand manually to avoid argparse positional conflict
    argv = sys.argv[1:]
    command = argv[0] if argv and argv[0] in _SUBCOMMANDS else "single"

    # No arguments at all → launch GUI
    if not argv or command == "gui":
        try:
            from .gui.app import launch
            launch()
        except ImportError:
            print("ERROR: GUI를 사용할 수 없습니다 (tkinter 미설치).", file=sys.stderr)
            print("사용법: koo_deep_report <path> [options]", file=sys.stderr)
            print("도움말: koo_deep_report --help", file=sys.stderr)
            sys.exit(1)
        return

    if command == "figures":
        # 리포트 그림(pack · snap · campaign) — 새 래퍼 없이 호스트 · SIF 에서 검증된 이 래퍼로 닿는다
        from .figures.__main__ import main as figures_main
        sys.exit(figures_main(argv[1:], prog="koo_deep_report figures"))

    if command == "batch":
        parser = argparse.ArgumentParser(
            prog="koo_deep_report batch",
            description="디렉토리 내 모든 시뮬 배치 분석",
        )
        parser.add_argument("path", help="배치 분석할 루트 디렉토리")
        _add_single_args(parser, add_path=False)
        parser.add_argument("--skip-existing", action="store_true",
                            help="result.json이 이미 있으면 스킵")
        parser.add_argument("--threads", type=int, default=1,
                            help="병렬 처리 스레드 수 (기본 1)")
        args = parser.parse_args(argv[1:])
        args.command = "batch"
        run_batch(args)
    else:
        parser = argparse.ArgumentParser(
            prog="koo_deep_report",
            description="LS-DYNA 단일 시뮬레이션 깊은 분석 + HTML 리포트",
        )
        _add_single_args(parser)
        args = parser.parse_args(argv)
        args.command = "single"
        run_single(args)


def _view_margin(s: str) -> float:
    """--view-margin · 설정 파일 view_margin 값 — zin 약속(음수 = 넓게). 0.5 이상이면 맞춤 사각형이 뒤집힌다."""
    try:
        v = float(s)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{s!r} 는 수가 아니다") from None
    if not math.isfinite(v) or v >= 0.5:
        raise argparse.ArgumentTypeError(f"{s!r} — 유한한 수이고 0.5 보다 작아야 한다(0.5 부터는 맞춤 사각형이 뒤집힌다)")
    return v


def _add_single_args(p: argparse.ArgumentParser, add_path: bool = True) -> None:
    if add_path:
        p.add_argument("path", nargs="?", help="시뮬 디렉토리 또는 d3plot 파일 경로")
    p.add_argument("--config", "-c", default="", metavar="YAML",
                   help="YAML 설정 파일 (GUI에서 생성). CLI 인수가 우선 — 설정 파일은 CLI 가 주지 않은 값만 채운다")
    p.add_argument("--output", "-o", default="./single_report",
                   help="출력 디렉토리 (기본: ./single_report)")
    p.add_argument("--label", default="",
                   help="리포트 제목 레이블")
    p.add_argument("--yield-stress", type=float, default=0.0, metavar="MPa",
                   help="글로벌 항복 응력 (MPa). keyword 없을 때 fallback")
    p.add_argument("--strain-limit", type=float, default=0.0, metavar="EPS",
                   help="글로벌 변형률 한계 (0 = keyword 자동 또는 기본 0.2%%)")
    p.add_argument("--parts", nargs="+", type=int, default=None, metavar="ID",
                   help="분석할 부품 ID 목록 (기본: 전체)")
    p.add_argument("--part-pattern", default="", metavar="PATTERN",
                   help="렌더 부품 필터 패턴 (예: PKG*)")
    p.add_argument("--no-render", action="store_true",
                   help="렌더링 비활성화")
    p.add_argument("--per-part-render", action="store_true",
                   help="부품별 개별 렌더링 활성화")
    p.add_argument("--ua-threads", type=int, default=0,
                   help="unified_analyzer 스레드 수 (0=자동)")
    p.add_argument("--render-threads", type=int, default=1,
                   help="병렬 렌더링 LSPrePost 인스턴스 수 (기본 1)")
    p.add_argument("--element-quality", action="store_true",
                   help="요소 품질 분석 활성화 (aspect ratio, Jacobian 등)")
    p.add_argument("--design-overrides", default="", metavar="JSON",
                   help="per-part 설계 기준 JSON 파일 (GUI에서 자동 생성)")
    p.add_argument("--material-overrides", default="", metavar="JSON",
                   help="per-material 설계 기준 JSON 파일 (MID 또는 MAT 타입 키)")
    p.add_argument("--install-dir", default="", metavar="DIR",
                   help="설치 디렉토리 (unified_analyzer, lsprepost 자동 탐색 기준)")
    p.add_argument("--verbose", "-v", action="store_true",
                   help="unified_analyzer 출력 표시")
    # Section view rendering
    p.add_argument("--section-view", action="store_true",
                   help="단면뷰 렌더링 활성화 (기본: LSPrePost 백엔드)")
    p.add_argument("--section-view-backend", default="lsprepost",
                   choices=["lsprepost", "software"],
                   help="단면뷰 백엔드: lsprepost=LSPrePost drawcut (기본, 고품질), software=내장 래스터라이저")
    p.add_argument("--section-view-center", default="aabb",
                   choices=["aabb", "peak"],
                   help="단면 자를 자리 (software 백엔드만): aabb=형상 가운데(기본), "
                        "peak=응력 피크가 지나는 자리. 형상 가운데가 피크라는 보장은 "
                        "없어서, 모서리·체결부에서 터지는 덱이면 aabb 단면이 피크를 "
                        "통째로 비켜 간다")
    p.add_argument("--section-view-state-step", type=int, default=1, metavar="N",
                   help="LS-PrePost 단면 영상 프레임 보폭: 상태 0, N, 2N … 만 그린다 "
                        "(기본 1 = 전 상태). 상태가 수천 개인 덱의 영상 길이·렌더 시간을 줄인다")
    p.add_argument("--section-view-mode", default="section",
                   choices=["section", "section_3d", "iso_surface"],
                   help="단면뷰 모드: section=2D, section_3d=3D 반절단, iso_surface=cut 없는 iso 외곽 (기본: section)")
    p.add_argument("--section-view-background-alpha", type=float, default=0.3, metavar="A",
                   help="(iso_surface) 비대상 파트 alpha 0..1 (default 0.3 ≈ 70%% 투명)")
    p.add_argument("--section-view-per-part", dest="section_view_per_part",
                   action="store_true",
                   help="파트별 단면뷰를 모든 파트에 강제 ON (느리다). 기본은 이름에 --section-view-part-keywords(기본 BGA)가 "
                        "든 파트만, --section-view-target-ids 를 주면 그 파트들만, --section-view-target-patterns 만 주면 끔")
    p.add_argument("--no-section-view-per-part", dest="section_view_per_part",
                   action="store_false",
                   help="파트별 단면뷰 렌더링 강제 OFF")
    p.set_defaults(section_view_per_part=None)
    p.add_argument("--section-view-axes", nargs="+", default=["x", "y", "z"],
                   choices=["x", "y", "z"], metavar="AXIS",
                   help="단면 축 목록 (기본: x y z). 예: --section-view-axes x y z")
    p.add_argument("--section-view-fields", nargs="+", default=None,
                   choices=["von_mises", "eps", "strain", "displacement", "pressure", "max_shear"],
                   metavar="FIELD",
                   help="단면뷰 스칼라 필드 (기본: von_mises strain). strain=소프트웨어 렌더는 변위기반 총변형률, "
                        "LS-PrePost 백엔드(기본)는 유효 소성변형률. eps=소성변형률")
    p.add_argument("--section-view-target-ids", nargs="+", type=int, default=None, metavar="ID",
                   help="단면뷰 타겟 파트 ID 목록 (미지정=전체). 주면 개관에서 강조하고 그 파트들의 파트별 단면도 만든다 "
                        "— 분석 대상은 좁히지 않는다(--parts 와 다르다)")
    p.add_argument("--section-view-target-patterns", nargs="+", default=None, metavar="PAT",
                   help="단면뷰 타겟 파트 패턴 (예: \"*PKG*\")")
    p.add_argument("--section-view-part-keywords", nargs="+", default=None, metavar="KW",
                   help="파트별 단면 영상을 찍을 파트 이름 키워드(대소문자 무시 · 부분 일치, 쉼표로도 여럿). 기본 BGA — "
                        "단면 대상 ID 를 주지 않으면 이 이름이 든 파트만 파트별 영상을 만든다(모든 파트를 찍으면 서버에서 "
                        "너무 느리다, 2026-11-08 표준). 모든 파트는 --section-view-per-part")
    p.add_argument("--section-view-fade", type=float, default=0.0, metavar="DIST",
                   help="비타겟 파트 페이드 거리 (0=단색, >0=거리별 반투명)")
    p.add_argument("--sv-threads", type=int, default=2, metavar="N",
                   help="병렬 단면뷰 렌더러 수 (default 2)")

    # ── 핫스팟 군집 ──
    # 활성화는 store_true(2-상태). 3-상태 dest 를 쓰면 명시적 OFF 를 설정파일이
    # 덮어쓰는 기존 결함 패턴(section_view_per_part)을 그대로 물려받는다.
    p.add_argument("--hotspot-clusters", dest="hotspot_clusters", action="store_true",
                   help="파트 내 상위 백분위 요소를 공간 군집화해 덩어리별로 보고")
    p.add_argument("--hotspot-top-percent", type=float, default=5.0, metavar="P",
                   help="파트별 상위 백분위 %% (default 5.0). 실제 응력 집중 범위에 맞춰 잡을 것 — "
                        "N 이 핫한 요소 수보다 크면 배경 요소가 딸려와 평균이 희석된다")
    p.add_argument("--hotspot-distance-factor", type=float, default=1.5, metavar="F",
                   help="군집 거리 임계 = F x 파트 대표 요소 크기 (default 1.5)")
    p.add_argument("--hotspot-min-elements", type=int, default=5, metavar="N",
                   help="이 개수 미만 덩어리는 노이즈로 버림 (default 5)")
    p.add_argument("--hotspot-max-clusters", type=int, default=20, metavar="N",
                   help="파트당 보고 최대 덩어리 수, 0=무제한 (default 20)")
    p.add_argument("--hotspot-criterion", dest="hotspot_criterion", default=None, metavar="C[,C]",
                   help="군집 선별 기준량, 쉼표로 여러 개 (default von_mises,plastic_strain — 엔진이 모르는 "
                        "기준은 빼고 쓴다). "
                        "von_mises | max_principal | min_principal | max_shear | "
                        "x_tension | y_tension | z_tension | plastic_strain | plastic_work. "
                        "별칭: vm, sigma1/s1/p1, sigma3/s3/p3, tau_max/tresca, sigma_xx/sxx (y·z 도 같은 꼴), "
                        "eps_p, w_p. "
                        "여러 개면 파트x기준 항목이 각각 나온다. "
                        "min_principal 은 '가장 압축인' 요소를 뽑는다 — stress_max 가 최솟값이 된다. "
                        "max_shear = (σ1−σ3)/2. x/y/z_tension = 전역 좌표 수직응력 σxx/σyy/σzz 의 최댓값. "
                        "plastic_strain = 유효소성변형률 이력 최댓값, plastic_work = 누적 소성일 밀도 — 응력 상위 밖의 "
                        "소성 영역용이고 소성이 없는(ε_p ≤ 1e-6) 요소는 뽑지 않는다(이때 stress_max 는 그 값이다). "
                        "허용 목록은 실행할 unified_analyzer --capabilities 를 따른다")
    p.add_argument("--hotspot-time-aggregate", dest="hotspot_time_aggregate",
                   default="elemmax_then_mean", metavar="A",
                   help="덩어리 평균의 시간 집계. elemmax_then_mean | mean_then_timemax | both "
                        "(default elemmax_then_mean). elemmax_then_mean = 요소별 시간 극값의 공간 평균"
                        "(stress_mean, 서로 다른 시각의 피크를 합쳐 과대평가 쪽). "
                        "mean_then_timemax·both = 같은 시각 덩어리 평균의 시간 극값을 군집마다 "
                        "mean_timemax·mean_timemax_time 으로 더 낸다(둘의 출력은 같다). "
                        "상태를 한 번 더 훑으므로 그만큼 느려진다")
    # ── per-part renderAllPartSections options (lsprepost backend) ──
    p.add_argument("--section-view-iso-clip", dest="section_view_iso_clip",
                   action="store_true",
                   help="(per-part 전용) iso clip view 추가 생성 (LSPrePost backend)")
    p.add_argument("--no-section-view-iso-clip", dest="section_view_iso_clip",
                   action="store_false",
                   help="(per-part 전용) iso clip view 비활성")
    p.set_defaults(section_view_iso_clip=True)
    p.add_argument("--section-view-section-position", type=float, default=0.5,
                   metavar="P", help="(per-part) 단면 위치 part bbox 비율 0..1 (default 0.5)")
    p.add_argument("--section-view-section-margin", type=float, default=-0.3,
                   metavar="M", help="(per-part) section view zin 마진 (default -0.3)")
    p.add_argument("--section-view-iso-clip-margin", type=float, default=-0.3,
                   metavar="M", help="(per-part) iso clip zin 마진 (default -0.3, 더 음수=더 zoom out)")
    p.add_argument("--section-view-edge-width", type=int, default=2,
                   metavar="N", help="(per-part) edge width 1-5 (default 2)")
    p.add_argument("--section-view-crf", type=int, default=23,
                   metavar="N", help="H264 CRF for ffmpeg re-encode (default 23)")
    p.add_argument("--section-view-reverse-cut", dest="section_view_reverse_cut",
                   action="store_true",
                   help="(per-part) cut 방향 뒤집기 — 카메라 쪽이 잘려서 내부 단면이 정면으로 (default ON)")
    p.add_argument("--no-section-view-reverse-cut", dest="section_view_reverse_cut",
                   action="store_false",
                   help="(per-part) cut 방향 원래대로 (멀리 있는 쪽이 잘림)")
    p.set_defaults(section_view_reverse_cut=True)
    # ── sliding section view ──
    p.add_argument("--section-view-sliding", dest="section_view_sliding",
                   action="store_true",
                   help="(per-part) 단면 슬라이딩 영상 생성 — 시뮬 진행 + cut plane이 part bbox 끝→끝 슬라이딩")
    p.set_defaults(section_view_sliding=False)
    p.add_argument("--section-view-sliding-steps", type=int, default=20, metavar="N",
                   help="(sliding) cut 위치 step 수 (default 20)")
    p.add_argument("--section-view-sliding-near-to-far",
                   dest="section_view_sliding_near_to_far", action="store_true",
                   help="(sliding) bbox.max → bbox.min 방향 (카메라 가까운 쪽 → 먼 쪽, default)")
    p.add_argument("--section-view-sliding-far-to-near",
                   dest="section_view_sliding_near_to_far", action="store_false",
                   help="(sliding) bbox.min → bbox.max 방향")
    p.set_defaults(section_view_sliding_near_to_far=True)
    p.add_argument("--section-view-sliding-pad", type=float, default=0.05, metavar="P",
                   help="(sliding) bbox 밖 padding 비율 (default 0.05)")
    p.add_argument("--section-view-sliding-freeze-time", dest="section_view_sliding_freeze_time",
                   action="store_true",
                   help="(sliding) 시간 고정 모드 — 각 step의 peak_time frame만 사용해서 plane만 슬라이딩하는 영상 생성")
    p.set_defaults(section_view_sliding_freeze_time=False)
    p.add_argument("--section-view-sliding-peak-time", type=float, default=-1.0, metavar="T",
                   help="(sliding freeze_time) 고정할 시뮬 시간 (sec). -1 = auto (시뮬 끝 95%%)")
    # sliding style toggles
    p.add_argument("--section-view-sliding-section-style",
                   dest="section_view_sliding_section_style", action="store_true",
                   help="(sliding) section 스타일 (drawcut + projectview) ON (default ON)")
    p.add_argument("--no-section-view-sliding-section-style",
                   dest="section_view_sliding_section_style", action="store_false",
                   help="(sliding) section 스타일 OFF")
    p.set_defaults(section_view_sliding_section_style=True)
    p.add_argument("--section-view-sliding-iso-style",
                   dest="section_view_sliding_iso_style", action="store_true",
                   help="(sliding) iso 스타일 (clipplane + isometric) ON (default ON)")
    p.add_argument("--no-section-view-sliding-iso-style",
                   dest="section_view_sliding_iso_style", action="store_false",
                   help="(sliding) iso 스타일 OFF")
    p.set_defaults(section_view_sliding_iso_style=True)

    # ── 리포트 그림 (figures/ — 최대 순간 스냅샷 PNG·SVG 호버 · 차트 · manifest.json) ──
    p.add_argument("--no-figures", action="store_true",
                   help="리포트 그림 꾸러미를 만들지 않는다 (기본은 만든다)")
    p.add_argument("--figure-top", type=int, default=5, metavar="N",
                   help="그릴 상위 파트 수 — 안전율 낮은 순, 안전율이 없으면 최대 응력 순 (default 5)")
    p.add_argument("--figure-parts", nargs="+", type=int, default=None, metavar="ID",
                   help="그릴 파트를 직접 고른다 — 주면 상위 N 대신 이것")
    p.add_argument("--hide-parts", nargs="+", type=int, default=None, metavar="ID",
                   help="그림 · 영상에서 숨길 파트 — 그림은 바닥(환경 파트)을 늘 자동으로 숨기고 이것을 더한다. "
                        "영상(단면 · 개관)은 이 파트들을 빼고 카메라 · 단면 위치도 그것을 빼고 정한다")
    # 영상 바닥 숨김 — 기본 켬(사용자 결정 11-06: 바닥 요소가 커서 타겟이 작게 보이던 문제, 자동화 셸을 안 고쳐도 닿게)
    p.add_argument("--hide-floor", dest="hide_floor", action="store_true",
                   help="영상에서 바닥(환경 파트 — 다른 파트를 다 합친 상자보다 두 축 이상에서 1.5배 넘게 큰 파트)을 숨긴다. "
                        "카메라 · 단면 위치도 바닥을 빼고 정한다 (기본 켬)")
    p.add_argument("--no-hide-floor", dest="hide_floor", action="store_false",
                   help="영상에 바닥을 그대로 둔다(예전 모양)")
    p.set_defaults(hide_floor=True)
    # 카메라 타겟 맞춤 — 기본값 None = 안 줌(설정 파일이 채울 수 있다). 직접 준 값은 설정 파일을 이긴다
    p.add_argument("--view-fit", choices=["model", "target"], default=None,
                   help="LS-PrePost 단면 영상의 카메라 맞춤. target = 타겟 파트(--section-view-target-ids · "
                        "--section-view-target-patterns, 단면뷰를 끄면 --part-pattern · --per-part-render)의 "
                        "단면(잘린 면)에 화면을 맞춘다 — 영상을 오려 확대하는 것이 아니라 카메라를 당기는 것이라 "
                        "해상도가 그대로다. model = 보이는 모델 전체의 단면 (default model)")
    p.add_argument("--view-margin", type=_view_margin, default=None, metavar="M",
                   help="--view-fit target 의 여백 — zin 약속: 음수 = 넓게(-0.3 = 꼭 맞을 때의 1.6배 범위), 0 = 꼭 맞게, "
                        "양수 = 타겟 안쪽으로. 0.5 보다 작아야 한다 (default -0.3)")
    p.add_argument("--figure-context-opacity", type=float, default=0.15, metavar="A",
                   help="그림의 주변 파트 불투명도 0–1 (default 0.15)")


def _load_design_overrides(path_str: str) -> dict[int, dict] | None:
    """Load per-part design overrides from JSON file."""
    if not path_str:
        return None
    p = Path(path_str)
    if not p.exists():
        return None
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
        return {int(k): v for k, v in raw.items()}
    except Exception:
        return None


def _load_material_overrides(path_str: str) -> dict[str, dict] | None:
    """Load per-material design overrides from JSON file.

    Keys can be MID numbers (as strings) or MAT type names.
    """
    if not path_str:
        return None
    p = Path(path_str)
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Lightweight YAML config parser (no PyYAML dependency)
# ---------------------------------------------------------------------------
def _parse_config_yaml(path: str) -> dict:
    """Parse koo_deep_report YAML config file into a flat dict.

    Handles the YAML format generated by GUI's build_yaml().
    Returns a dict with keys matching argparse namespace attributes.
    """
    text = Path(path).read_text(encoding="utf-8")

    cfg: dict = {}

    # input.d3plot
    m = re.search(r'^\s*d3plot:\s*["\']?([^"\'#\n]+)', text, re.MULTILINE)
    if m:
        cfg["path"] = m.group(1).strip()

    # output.directory
    m = re.search(r'directory:\s*["\']?([^"\'#\n]+)', text)
    if m:
        cfg["output"] = m.group(1).strip()

    # performance
    m = re.search(r'(?<!\w)threads:\s*(\d+)', text)
    if m:
        cfg["ua_threads"] = int(m.group(1))

    m = re.search(r'render_threads:\s*(\d+)', text)
    if m:
        cfg["render_threads"] = int(m.group(1))

    m = re.search(r'verbose:\s*(true|false)', text, re.IGNORECASE)
    if m:
        cfg["verbose"] = m.group(1).lower() == "true"

    m = re.search(r'install_dir:\s*["\']?([^"\'#\n]+)', text)
    if m:
        cfg["install_dir"] = m.group(1).strip()

    # design_criteria
    m = re.search(r'global_stress_limit:\s*([\d.eE+\-]+)', text)
    if m:
        v = float(m.group(1))
        if v > 0:
            cfg["yield_stress"] = v

    m = re.search(r'global_strain_limit:\s*([\d.eE+\-]+)', text)
    if m:
        v = float(m.group(1))
        if v > 0:
            cfg["strain_limit"] = v

    # design_criteria.material_overrides → write temp JSON
    mat_overrides: dict[str, dict] = {}
    mo_start = text.find("material_overrides:")
    if mo_start >= 0:
        mo_block = text[mo_start:]
        # Truncate at next sibling key (2-space indented, like "  overrides:" or "  global_")
        sib = re.search(r'\n  \w', mo_block[len("material_overrides:"):])
        if sib:
            mo_block = mo_block[:len("material_overrides:") + sib.start()]
        # Each key: indented 4+ spaces, can be number (MID) or name (MAT type)
        for key_m in re.finditer(r'^\s{4,}(\w+):\s*$', mo_block, re.MULTILINE):
            key = key_m.group(1)
            after = mo_block[key_m.end():key_m.end() + 300]
            after = re.split(r'\n\s{4}\w+:|^\S', after, maxsplit=1, flags=re.MULTILINE)[0]
            mov: dict[str, float] = {}
            sl = re.search(r'stress_limit:\s*([\d.eE+\-]+)', after)
            if sl:
                mov["stress_limit"] = float(sl.group(1))
            el = re.search(r'strain_limit:\s*([\d.eE+\-]+)', after)
            if el:
                mov["strain_limit"] = float(el.group(1))
            if mov:
                mat_overrides[key] = mov
    if mat_overrides:
        import tempfile
        mo_path = Path(tempfile.mkdtemp()) / "material_overrides.json"
        mo_path.write_text(json.dumps(mat_overrides, indent=2))
        cfg["material_overrides"] = str(mo_path)

    # design_criteria.overrides → write temp JSON
    overrides: dict[int, dict] = {}
    # Find "overrides:" that is NOT "material_overrides:"
    for ov_m in re.finditer(r'(?<!material_)overrides:', text):
        ov_block = text[ov_m.start():]
        for pid_m in re.finditer(r'^\s{4,}(\d+):\s*$', ov_block, re.MULTILINE):
            pid = int(pid_m.group(1))
            after = ov_block[pid_m.end():pid_m.end() + 300]
            after = re.split(r'\n\s{4}\d+:|^\S', after, maxsplit=1, flags=re.MULTILINE)[0]
            ov: dict[str, float] = {}
            sl = re.search(r'stress_limit:\s*([\d.eE+\-]+)', after)
            if sl:
                ov["stress_limit"] = float(sl.group(1))
            el = re.search(r'strain_limit:\s*([\d.eE+\-]+)', after)
            if el:
                ov["strain_limit"] = float(el.group(1))
            if ov:
                overrides[pid] = ov
        break  # only first match
    if overrides:
        import tempfile
        ov_path = Path(tempfile.mkdtemp()) / "design_overrides.json"
        ov_path.write_text(json.dumps({str(k): v for k, v in overrides.items()}, indent=2))
        cfg["design_overrides"] = str(ov_path)

    # analysis_jobs → determine analysis types + parts
    analysis_types = re.findall(r'type:\s*(\w+)', text)
    if "element_quality" in analysis_types:
        cfg["element_quality"] = True

    # parts (from any analysis_job)
    m = re.search(r'parts:\s*\[([^\]]+)\]', text)
    if m:
        try:
            cfg["parts"] = [int(x.strip().strip('"')) for x in m.group(1).split(",") if x.strip()]
        except ValueError:
            pass

    # part_pattern
    m = re.search(r'part_pattern:\s*["\']?([^"\'#\n]+)', text)
    if m:
        cfg["part_pattern"] = m.group(1).strip()

    # 카메라 타겟 맞춤 — 분석기 렌더 작업 키와 같은 이름. 맨 위 · section_view 블록 · 렌더 작업 어디에 써도 받는다
    # (줄 머리에서만 찾는다 — 주석 처리한 줄은 아니다). 틀린 값은 말하고 버린다
    m = re.search(r'^[ \t]*view_fit:[ \t]*(.*?)[ \t]*(?:#.*)?$', text, re.MULTILINE)
    if m:
        v = m.group(1).strip('"\'').lower()
        if v in ("model", "target"):
            cfg["view_fit"] = v
        else:
            print(f"[koo_deep_report] 설정 파일 view_fit: {m.group(1)!r} 는 model · target 이 아니다 — 무시",
                  file=sys.stderr)
    m = re.search(r'^[ \t]*view_margin:[ \t]*(.*?)[ \t]*(?:#.*)?$', text, re.MULTILINE)
    if m:
        try:
            cfg["view_margin"] = _view_margin(m.group(1).strip('"\''))
        except argparse.ArgumentTypeError as e:
            print(f"[koo_deep_report] 설정 파일 view_margin: {e} — 무시", file=sys.stderr)

    # render_jobs → render enabled/disabled
    cfg["no_render"] = "render_jobs:" not in text

    # section_view block
    # 핫스팟 군집 블록. _extract_top_block 은 0열이고 콜론 뒤가 빈 줄인 키만
    # 인식하므로, 스칼라(hotspot_clusters: true)로 쓰면 조용히 무시된다.
    hs_block = _extract_top_block(text, "hotspot_clusters")
    if hs_block is not None:
        hs: dict = {}
        list_key = None  # 값이 빈 키 — 다음 줄들이 블록 목록("- a")일 수 있다
        for raw in hs_block.splitlines():
            line = raw.split("#", 1)[0].rstrip()
            s = line.strip()
            if not s:
                continue
            # 블록 목록 항목. 콜론이 없어 아래에서 버려지면 기준이 조용히 기본값으로 돈다.
            if s == "-" or s.startswith("- "):
                if list_key in ("criterion", "criteria"):
                    hs.setdefault("criterion", []).extend(_split_criteria(s[1:]))
                else:
                    print(f"[koo_deep_report] hotspot_clusters: 목록을 받지 않는 키 아래의 항목 무시 — {s}",
                          file=sys.stderr)
                continue
            if ":" not in line:
                continue
            k, _, v = line.partition(":")
            k = k.strip(); v = v.strip().strip('"').strip("'")
            list_key = None if v else k
            if not v:
                continue
            if k == "enabled":
                hs["enabled"] = v.lower() in ("true", "yes", "1", "on")
            elif k in ("top_percent", "distance_factor"):
                try: hs[k] = float(v)
                except ValueError: pass
            elif k in ("min_elements", "max_clusters"):
                try: hs[k] = int(v)
                except ValueError: pass
            elif k in ("criterion", "criteria"):
                # "von_mises, max_principal" / "[von_mises, min_principal]" 둘 다.
                # 이름 검증은 엔진 허용 목록을 아는 _build_hotspot_config 에서 한다.
                hs.setdefault("criterion", []).extend(_split_criteria(v))
            elif k == "time_aggregate":
                hs["time_aggregate"] = v
            else:
                print(f"[koo_deep_report] hotspot_clusters: 알 수 없는 키 무시 — {k}",
                      file=sys.stderr)
        if hs:
            cfg["hotspot_clusters"] = hs

    sv_block = _extract_top_block(text, "section_view")
    if sv_block is not None:
        sv_cfg = _parse_section_view_block(sv_block)
        if sv_cfg:
            cfg["section_view"] = sv_cfg
            # section_view enabled keeps render path active so lsprepost_path
            # resolution still runs even when render_jobs: block is absent.
            if sv_cfg.get("section_view") is True:
                cfg["no_render"] = False

    return cfg


def _extract_top_block(text: str, key: str) -> str | None:
    """Extract the body of a top-level YAML block by key.

    Returns the indented body lines (excluding the key line itself), or None
    if the key is not found at top level (column 0). Block ends at the next
    top-level key or end of text.
    """
    pattern = rf'^{re.escape(key)}:\s*$'
    m = re.search(pattern, text, re.MULTILINE)
    if not m:
        return None
    start = m.end()
    # Find next top-level key (line starting at column 0 with `word:`)
    nxt = re.search(r'^[A-Za-z_][\w]*:', text[start:], re.MULTILINE)
    end = start + nxt.start() if nxt else len(text)
    return text[start:end]


def _parse_section_view_block(block: str) -> dict:
    """Parse the body of a section_view: YAML block into a dict matching
    argparse-style attribute names.
    """
    out: dict = {}

    def _bool(s: str) -> bool:
        return s.strip().lower() in ("true", "yes", "on", "1")

    # enabled
    m = re.search(r'^\s+enabled:\s*(true|false|yes|no|on|off|1|0)\s*(?:#.*)?$',
                  block, re.MULTILINE | re.IGNORECASE)
    if m:
        out["section_view"] = _bool(m.group(1))

    # backend
    m = re.search(r'^\s+backend:\s*["\']?(\w+)["\']?\s*(?:#.*)?$',
                  block, re.MULTILINE)
    if m:
        out["section_view_backend"] = m.group(1).strip()

    # center_mode
    m = re.search(r'^\s+center_mode:\s*["\']?(\w+)["\']?\s*(?:#.*)?$',
                  block, re.MULTILINE)
    if m:
        out["section_view_center"] = m.group(1).strip()

    # mode
    m = re.search(r'^\s+mode:\s*["\']?(\w+)["\']?\s*(?:#.*)?$',
                  block, re.MULTILINE)
    if m:
        out["section_view_mode"] = m.group(1).strip()

    # axes (flow list: [x, y, z])
    m = re.search(r'^\s+axes:\s*\[([^\]]+)\]\s*(?:#.*)?$',
                  block, re.MULTILINE)
    if m:
        items = [x.strip().strip('"').strip("'") for x in m.group(1).split(",")]
        out["section_view_axes"] = [x for x in items if x]

    # fields (flow list)
    m = re.search(r'^\s+fields:\s*\[([^\]]+)\]\s*(?:#.*)?$',
                  block, re.MULTILINE)
    if m:
        items = [x.strip().strip('"').strip("'") for x in m.group(1).split(",")]
        out["section_view_fields"] = [x for x in items if x]

    # target_part_ids (flow list of ints)
    m = re.search(r'^\s+target_part_ids:\s*\[([^\]]*)\]\s*(?:#.*)?$',
                  block, re.MULTILINE)
    if m:
        try:
            ids = [int(x.strip()) for x in m.group(1).split(",") if x.strip()]
            out["section_view_target_ids"] = ids
        except ValueError:
            pass

    # target_patterns (flow list of strings)
    m = re.search(r'^\s+target_patterns:\s*\[([^\]]*)\]\s*(?:#.*)?$',
                  block, re.MULTILINE)
    if m:
        items = [x.strip().strip('"').strip("'") for x in m.group(1).split(",")]
        out["section_view_target_patterns"] = [x for x in items if x]

    # part_keywords (flow list of strings) — 파트별 단면을 찍을 이름 키워드
    m = re.search(r'^\s+part_keywords:\s*\[([^\]]*)\]\s*(?:#.*)?$',
                  block, re.MULTILINE)
    if m:
        items = [x.strip().strip('"').strip("'") for x in m.group(1).split(",")]
        out["section_view_part_keywords"] = [x for x in items if x]

    # per_part
    m = re.search(r'^\s+per_part:\s*(true|false|yes|no|on|off|1|0)\s*(?:#.*)?$',
                  block, re.MULTILINE | re.IGNORECASE)
    if m:
        out["section_view_per_part"] = _bool(m.group(1))

    # fade
    m = re.search(r'^\s+fade:\s*([\d.eE+\-]+)\s*(?:#.*)?$',
                  block, re.MULTILINE)
    if m:
        try:
            out["section_view_fade"] = float(m.group(1))
        except ValueError:
            pass

    # sv_threads
    m = re.search(r'^\s+sv_threads:\s*(\d+)\s*(?:#.*)?$',
                  block, re.MULTILINE)
    if m:
        out["sv_threads"] = int(m.group(1))

    # ── per-part renderAllPartSections fields ──
    m = re.search(r'^\s+iso_clip_view:\s*(true|false|yes|no|on|off|1|0)\s*(?:#.*)?$',
                  block, re.MULTILINE | re.IGNORECASE)
    if m:
        out["section_view_iso_clip"] = _bool(m.group(1))

    m = re.search(r'^\s+section_position:\s*([\d.eE+\-]+)\s*(?:#.*)?$',
                  block, re.MULTILINE)
    if m:
        try:
            out["section_view_section_position"] = float(m.group(1))
        except ValueError:
            pass

    m = re.search(r'^\s+section_margin:\s*([\d.eE+\-]+)\s*(?:#.*)?$',
                  block, re.MULTILINE)
    if m:
        try:
            out["section_view_section_margin"] = float(m.group(1))
        except ValueError:
            pass

    m = re.search(r'^\s+iso_clip_margin:\s*([\d.eE+\-]+)\s*(?:#.*)?$',
                  block, re.MULTILINE)
    if m:
        try:
            out["section_view_iso_clip_margin"] = float(m.group(1))
        except ValueError:
            pass

    m = re.search(r'^\s+edge_width:\s*(\d+)\s*(?:#.*)?$',
                  block, re.MULTILINE)
    if m:
        out["section_view_edge_width"] = int(m.group(1))

    m = re.search(r'^\s+crf:\s*(\d+)\s*(?:#.*)?$',
                  block, re.MULTILINE)
    if m:
        out["section_view_crf"] = int(m.group(1))

    m = re.search(r'^\s+reverse_cut:\s*(true|false|yes|no|on|off|1|0)\s*(?:#.*)?$',
                  block, re.MULTILINE | re.IGNORECASE)
    if m:
        out["section_view_reverse_cut"] = _bool(m.group(1))

    m = re.search(r'^\s+sliding_view:\s*(true|false|yes|no|on|off|1|0)\s*(?:#.*)?$',
                  block, re.MULTILINE | re.IGNORECASE)
    if m:
        out["section_view_sliding"] = _bool(m.group(1))

    m = re.search(r'^\s+sliding_section_style:\s*(true|false|yes|no|on|off|1|0)\s*(?:#.*)?$',
                  block, re.MULTILINE | re.IGNORECASE)
    if m:
        out["section_view_sliding_section_style"] = _bool(m.group(1))

    m = re.search(r'^\s+sliding_iso_style:\s*(true|false|yes|no|on|off|1|0)\s*(?:#.*)?$',
                  block, re.MULTILINE | re.IGNORECASE)
    if m:
        out["section_view_sliding_iso_style"] = _bool(m.group(1))

    m = re.search(r'^\s+sliding_steps:\s*(\d+)\s*(?:#.*)?$',
                  block, re.MULTILINE)
    if m:
        out["section_view_sliding_steps"] = int(m.group(1))

    m = re.search(r'^\s+sliding_near_to_far:\s*(true|false|yes|no|on|off|1|0)\s*(?:#.*)?$',
                  block, re.MULTILINE | re.IGNORECASE)
    if m:
        out["section_view_sliding_near_to_far"] = _bool(m.group(1))

    m = re.search(r'^\s+sliding_pad:\s*([\d.eE+\-]+)\s*(?:#.*)?$',
                  block, re.MULTILINE)
    if m:
        try:
            out["section_view_sliding_pad"] = float(m.group(1))
        except ValueError:
            pass

    m = re.search(r'^\s+sliding_freeze_time:\s*(true|false|yes|no|on|off|1|0)\s*(?:#.*)?$',
                  block, re.MULTILINE | re.IGNORECASE)
    if m:
        out["section_view_sliding_freeze_time"] = _bool(m.group(1))

    m = re.search(r'^\s+sliding_peak_time:\s*([\d.eE+\-]+)\s*(?:#.*)?$',
                  block, re.MULTILINE)
    if m:
        try:
            out["section_view_sliding_peak_time"] = float(m.group(1))
        except ValueError:
            pass

    m = re.search(r'^\s+background_alpha:\s*([\d.eE+\-]+)\s*(?:#.*)?$',
                  block, re.MULTILINE)
    if m:
        try:
            out["section_view_background_alpha"] = float(m.group(1))
        except ValueError:
            pass

    return out


def _apply_config_to_args(args: argparse.Namespace) -> None:
    """If --config is given, parse YAML and fill in unset args."""
    config_path = getattr(args, "config", "")
    if not config_path:
        return

    p = Path(config_path)
    if not p.exists():
        print(f"ERROR: 설정 파일을 찾을 수 없습니다: {config_path}", file=sys.stderr)
        sys.exit(1)

    print(f"[koo_deep_report] config: {p}")
    cfg = _parse_config_yaml(config_path)

    # YAML values fill in defaults; explicit CLI args take priority.
    # argparse defaults: path=None, output="./single_report", yield_stress=0.0, etc.
    if not args.path and "path" in cfg:
        args.path = cfg["path"]
    if args.output == "./single_report" and "output" in cfg:
        args.output = cfg["output"]
    if args.yield_stress == 0.0 and "yield_stress" in cfg:
        args.yield_stress = cfg["yield_stress"]
    if getattr(args, "strain_limit", 0.0) == 0.0 and "strain_limit" in cfg:
        args.strain_limit = cfg["strain_limit"]
    if args.ua_threads == 0 and "ua_threads" in cfg:
        args.ua_threads = cfg["ua_threads"]
    if args.render_threads == 1 and "render_threads" in cfg:
        args.render_threads = cfg["render_threads"]
    if not args.verbose and cfg.get("verbose"):
        args.verbose = True
    if not getattr(args, "element_quality", False) and cfg.get("element_quality"):
        args.element_quality = True
    # render_jobs: 가 없는 설정 파일은 「렌더 없음」 이지만, CLI 로 --section-view 를 줬으면 끄지 않는다(CLI 가 우선)
    if not getattr(args, "no_render", False) and cfg.get("no_render") and not getattr(args, "section_view", False):
        args.no_render = True
    if not getattr(args, "design_overrides", "") and "design_overrides" in cfg:
        args.design_overrides = cfg["design_overrides"]
    if not getattr(args, "material_overrides", "") and "material_overrides" in cfg:
        args.material_overrides = cfg["material_overrides"]
    if not args.parts and "parts" in cfg:
        args.parts = cfg["parts"]

    # 핫스팟 군집 — CLI 인자가 우선, 설정 파일은 '기본값 그대로일 때만' 채운다.
    # 활성화는 store_true(2-상태)라 not-getattr 가드로 충분하다.
    hs_cfg = cfg.get("hotspot_clusters") or {}
    if hs_cfg:
        if not getattr(args, "hotspot_clusters", False) and hs_cfg.get("enabled"):
            args.hotspot_clusters = True
        if getattr(args, "hotspot_top_percent", 5.0) == 5.0 and "top_percent" in hs_cfg:
            args.hotspot_top_percent = hs_cfg["top_percent"]
        if getattr(args, "hotspot_distance_factor", 1.5) == 1.5 and "distance_factor" in hs_cfg:
            args.hotspot_distance_factor = hs_cfg["distance_factor"]
        if getattr(args, "hotspot_min_elements", 5) == 5 and "min_elements" in hs_cfg:
            args.hotspot_min_elements = hs_cfg["min_elements"]
        if getattr(args, "hotspot_max_clusters", 20) == 20 and "max_clusters" in hs_cfg:
            args.hotspot_max_clusters = hs_cfg["max_clusters"]
        if not getattr(args, "hotspot_criterion", None) and "criterion" in hs_cfg:
            args.hotspot_criterion = hs_cfg["criterion"]
        if (getattr(args, "hotspot_time_aggregate", "elemmax_then_mean") == "elemmax_then_mean"
                and "time_aggregate" in hs_cfg):
            args.hotspot_time_aggregate = hs_cfg["time_aggregate"]
    if not getattr(args, "part_pattern", "") and "part_pattern" in cfg:
        args.part_pattern = cfg["part_pattern"]
    if not getattr(args, "install_dir", "") and "install_dir" in cfg:
        args.install_dir = cfg["install_dir"]
    # 카메라 타겟 맞춤 — CLI 가 안 준 것(None)만 채운다
    if getattr(args, "view_fit", None) is None and "view_fit" in cfg:
        args.view_fit = cfg["view_fit"]
    if getattr(args, "view_margin", None) is None and "view_margin" in cfg:
        args.view_margin = cfg["view_margin"]

    # section_view block: only apply YAML when CLI did not override (defaults intact).
    sv_cfg = cfg.get("section_view") or {}
    if sv_cfg:
        if not getattr(args, "section_view", False) and "section_view" in sv_cfg:
            args.section_view = bool(sv_cfg["section_view"])
        if (getattr(args, "section_view_backend", "lsprepost") == "lsprepost"
                and "section_view_backend" in sv_cfg):
            args.section_view_backend = sv_cfg["section_view_backend"]
        if (getattr(args, "section_view_mode", "section") == "section"
                and "section_view_mode" in sv_cfg):
            args.section_view_mode = sv_cfg["section_view_mode"]
        if (getattr(args, "section_view_center", "aabb") == "aabb"
                and "section_view_center" in sv_cfg):
            args.section_view_center = sv_cfg["section_view_center"]
        if (getattr(args, "section_view_background_alpha", 0.3) == 0.3
                and "section_view_background_alpha" in sv_cfg):
            args.section_view_background_alpha = sv_cfg["section_view_background_alpha"]
        if (getattr(args, "section_view_per_part", None) is None
                and "section_view_per_part" in sv_cfg):
            args.section_view_per_part = bool(sv_cfg["section_view_per_part"])
        if (getattr(args, "section_view_axes", None) == ["x", "y", "z"]
                and "section_view_axes" in sv_cfg):
            args.section_view_axes = sv_cfg["section_view_axes"]
        if (getattr(args, "section_view_fields", None) is None
                and "section_view_fields" in sv_cfg):
            args.section_view_fields = sv_cfg["section_view_fields"]
        if (getattr(args, "section_view_target_ids", None) is None
                and "section_view_target_ids" in sv_cfg):
            args.section_view_target_ids = sv_cfg["section_view_target_ids"]
        if (getattr(args, "section_view_target_patterns", None) is None
                and "section_view_target_patterns" in sv_cfg):
            args.section_view_target_patterns = sv_cfg["section_view_target_patterns"]
        if (getattr(args, "section_view_part_keywords", None) is None
                and "section_view_part_keywords" in sv_cfg):
            args.section_view_part_keywords = sv_cfg["section_view_part_keywords"]
        if (getattr(args, "section_view_fade", 0.0) == 0.0
                and "section_view_fade" in sv_cfg):
            args.section_view_fade = sv_cfg["section_view_fade"]
        if (getattr(args, "sv_threads", 2) == 2
                and "sv_threads" in sv_cfg):
            args.sv_threads = sv_cfg["sv_threads"]
        # per-part renderAllPartSections fields
        if (getattr(args, "section_view_iso_clip", True) is True
                and "section_view_iso_clip" in sv_cfg):
            args.section_view_iso_clip = bool(sv_cfg["section_view_iso_clip"])
        if (getattr(args, "section_view_section_position", 0.5) == 0.5
                and "section_view_section_position" in sv_cfg):
            args.section_view_section_position = sv_cfg["section_view_section_position"]
        if (getattr(args, "section_view_section_margin", -0.3) == -0.3
                and "section_view_section_margin" in sv_cfg):
            args.section_view_section_margin = sv_cfg["section_view_section_margin"]
        if (getattr(args, "section_view_iso_clip_margin", -0.3) == -0.3
                and "section_view_iso_clip_margin" in sv_cfg):
            args.section_view_iso_clip_margin = sv_cfg["section_view_iso_clip_margin"]
        if (getattr(args, "section_view_edge_width", 2) == 2
                and "section_view_edge_width" in sv_cfg):
            args.section_view_edge_width = sv_cfg["section_view_edge_width"]
        if (getattr(args, "section_view_crf", 23) == 23
                and "section_view_crf" in sv_cfg):
            args.section_view_crf = sv_cfg["section_view_crf"]
        if (getattr(args, "section_view_reverse_cut", True) is True
                and "section_view_reverse_cut" in sv_cfg):
            args.section_view_reverse_cut = bool(sv_cfg["section_view_reverse_cut"])
        if (not getattr(args, "section_view_sliding", False)
                and "section_view_sliding" in sv_cfg):
            args.section_view_sliding = bool(sv_cfg["section_view_sliding"])
        if (getattr(args, "section_view_sliding_section_style", True) is True
                and "section_view_sliding_section_style" in sv_cfg):
            args.section_view_sliding_section_style = bool(sv_cfg["section_view_sliding_section_style"])
        if (getattr(args, "section_view_sliding_iso_style", True) is True
                and "section_view_sliding_iso_style" in sv_cfg):
            args.section_view_sliding_iso_style = bool(sv_cfg["section_view_sliding_iso_style"])
        if (getattr(args, "section_view_sliding_steps", 20) == 20
                and "section_view_sliding_steps" in sv_cfg):
            args.section_view_sliding_steps = sv_cfg["section_view_sliding_steps"]
        if (getattr(args, "section_view_sliding_near_to_far", True) is True
                and "section_view_sliding_near_to_far" in sv_cfg):
            args.section_view_sliding_near_to_far = bool(sv_cfg["section_view_sliding_near_to_far"])
        if (getattr(args, "section_view_sliding_pad", 0.05) == 0.05
                and "section_view_sliding_pad" in sv_cfg):
            args.section_view_sliding_pad = sv_cfg["section_view_sliding_pad"]
        if (not getattr(args, "section_view_sliding_freeze_time", False)
                and "section_view_sliding_freeze_time" in sv_cfg):
            args.section_view_sliding_freeze_time = bool(sv_cfg["section_view_sliding_freeze_time"])
        if (getattr(args, "section_view_sliding_peak_time", -1.0) == -1.0
                and "section_view_sliding_peak_time" in sv_cfg):
            args.section_view_sliding_peak_time = sv_cfg["section_view_sliding_peak_time"]


def _resolve_install_dir(explicit: str) -> Path | None:
    """Resolve install directory for binary discovery.

    Priority: --install-dir > auto-detect from script location.
    Auto-detect: if sys.argv[0] is inside an installed bin/ dir,
    use its parent as install root (e.g. installed/bin/koo_deep_report → installed/).
    """
    if explicit:
        p = Path(explicit).resolve()
        if p.is_dir():
            return p
    # Auto-detect: script in .../bin/koo_deep_report → parent is .../bin/ → grandparent is install root
    script = Path(sys.argv[0]).resolve()
    bin_dir = script.parent
    if bin_dir.name == "bin":
        install_root = bin_dir.parent
        # Sanity check: install root should have bin/ with unified_analyzer
        if (bin_dir / "unified_analyzer").exists() or (bin_dir / "unified_analyzer.exe").exists():
            return install_root
    return None


# 엔진 --capabilities 를 못 읽을 때(바이너리 없음·옛 바이너리)만 쓰는 목록이자 도움말의 근거.
# 실제 허용 목록은 _engine_hotspot_caps 가 실행할 엔진에 묻는다 — 이 튜플만 믿다가
# 엔진에 기준을 더한 커밋(f686483·81304f8)이 여기를 몰라 7종 중 4종을 거절했다.
_HOTSPOT_CRITERIA = ("von_mises", "max_principal", "min_principal", "max_shear",
                     "x_tension", "y_tension", "z_tension", "plastic_strain", "plastic_work")
# 기준을 주지 않았을 때 — 응력 상위 밖의 소성 영역도 군집한다(사용자 결정 2026-11-07).
# 엔진이 모르는 이름(옛 판)은 조용히 빼서, 고르지도 않은 기본값 때문에 멈추지 않게 한다.
_HOTSPOT_DEFAULT_CRITERIA = ("von_mises", "plastic_strain")
_HOTSPOT_TIME_AGGREGATES = ("elemmax_then_mean", "mean_then_timemax", "both")
# 엔진 parseHotspotCriterion(HotspotClusterAnalyzer.cpp) 과 같은 별칭.
# capabilities 는 별칭을 내지 않으므로 표를 두고, tests/test_hotspot_wiring.py 가 C++ 소스와 대조한다.
_HOTSPOT_CRITERION_ALIASES = {
    "vm": "von_mises", "vonmises": "von_mises",
    "sigma1": "max_principal", "s1": "max_principal", "p1": "max_principal",
    "maxprincipal": "max_principal",
    "sigma3": "min_principal", "s3": "min_principal", "p3": "min_principal",
    "minprincipal": "min_principal",
    "maxshear": "max_shear", "tau_max": "max_shear", "taumax": "max_shear", "tresca": "max_shear",
    "xtension": "x_tension", "sigma_xx": "x_tension", "sxx": "x_tension",
    "ytension": "y_tension", "sigma_yy": "y_tension", "syy": "y_tension",
    "ztension": "z_tension", "sigma_zz": "z_tension", "szz": "z_tension",
    "plasticstrain": "plastic_strain", "eps_p": "plastic_strain", "effective_plastic_strain": "plastic_strain",
    "plasticwork": "plastic_work", "w_p": "plastic_work", "plastic_work_density": "plastic_work",
}


@functools.lru_cache(maxsize=None)
def _engine_hotspot_caps(install_dir: Path | None) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """실행할 unified_analyzer 에 (허용 기준, 허용 시간 집계) 를 묻는다.

    못 물으면 내장 목록으로 검사하고 한 줄 알린다. 엔진을 못 찾은 경우라면
    어차피 분석 단계에서 "unified_analyzer not found" 로 멈춘다.
    """
    ua = find_unified_analyzer(install_dir)
    if ua is not None:
        try:
            proc = subprocess.run([str(ua), "--capabilities"], capture_output=True,
                                  text=True, timeout=30)
            hs = json.loads(proc.stdout)["hotspot"]
            crits = tuple(str(c) for c in hs["criteria"])
            # time_aggregate 가 없는 엔진은 기본 방식만 안다
            aggs = tuple(str(a) for a in hs.get("time_aggregate") or ("elemmax_then_mean",))
            if crits:
                return crits, aggs
        except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
            pass
    print("[koo_deep_report] 핫스팟: unified_analyzer --capabilities 를 읽지 못해 내장 목록으로 "
          "기준 이름을 검사합니다", file=sys.stderr)
    return _HOTSPOT_CRITERIA, _HOTSPOT_TIME_AGGREGATES



# 파트별 단면 영상 표준(사용자 결정 2026-11-08) — 대상 ID 가 없으면 이름에 공통 키워드가 든 파트만 찍는다.
_SV_PART_KEYWORDS_DEFAULT = ("BGA",)


def _sv_part_scope(args: argparse.Namespace) -> tuple[bool, list[str]]:
    """파트별 단면 영상의 범위 — (켬 여부, 이름 키워드). run_single · _run_one 이 같이 쓴다(예전엔 블록이 복제돼 있었다).

    - --section-view-per-part 를 명시하면 모든 파트(키워드 없음), --no-section-view-per-part 면 끔.
    - 대상 ID 를 주면 그 파트들(키워드는 쓰지 않는다). 패턴만 주면 종전대로 끔.
    - 아무것도 없으면 이름에 키워드(기본 BGA, --section-view-part-keywords)가 든 파트만 — 모든 파트를 찍으면 서버에서 너무 느리다.
    """
    ids = getattr(args, "section_view_target_ids", None) or []
    pats = getattr(args, "section_view_target_patterns", None) or []
    user_pp = getattr(args, "section_view_per_part", None)
    if user_pp is not None:
        return bool(user_pp), []
    if ids:
        return True, []
    if pats:
        return False, []
    raw = getattr(args, "section_view_part_keywords", None)
    kws = [k.strip() for item in (raw if raw is not None else _SV_PART_KEYWORDS_DEFAULT)
           for k in str(item).split(",") if k.strip()]
    return bool(kws), kws

def _split_criteria(value) -> list[str]:
    """리스트·쉼표 문자열·대괄호 표기를 이름 목록으로 나눈다 (검증은 안 한다)."""
    if isinstance(value, (list, tuple)):
        items = [str(x) for x in value]
    else:
        items = str(value).replace("[", "").replace("]", "").split(",")
    return [s for s in (it.strip().strip('"').strip("'").strip() for it in items) if s]


def _normalize_criteria(value, allowed) -> str:
    """기준량 목록을 'a,b' 문자열로 정규화한다. 리스트·쉼표 문자열·대괄호 표기 허용.

    모르는 이름은 여기서 걸러 즉시 알린다 — C++ 쪽도 무시하지만 그때는 이미
    분석이 끝난 뒤라, 사용자는 "왜 min_principal 항목이 없지" 하고 한참 뒤에 안다.
    """
    out: list[str] = []
    for it in _split_criteria(value):
        k = it.lower().replace("-", "_").replace(" ", "_")
        k = _HOTSPOT_CRITERION_ALIASES.get(k, k)
        if k not in allowed:
            raise SystemExit(f"[koo_deep_report] --hotspot-criterion: 알 수 없는 기준량 '{it}' "
                             f"(허용: {', '.join(allowed)})")
        if k not in out:
            out.append(k)
    return ",".join(out) if out else "von_mises"


def _build_hotspot_config(args: argparse.Namespace, install_dir: Path | None) -> dict | None:
    """CLI 인자 -> 핫스팟 설정 dict. 이름은 install_dir 로 찾은 엔진의 허용 목록으로 검사한다.

    🔴 run_single() 과 _run_one()(batch) 에 설정 구성 블록이 복제돼 있다.
       한쪽만 고치면 batch 에서 옵션이 경고 없이 무시되므로 헬퍼로 뽑아 둘 다 부른다.
    """
    if not getattr(args, "hotspot_clusters", False):
        return None
    crits, aggs = _engine_hotspot_caps(install_dir)
    agg = str(getattr(args, "hotspot_time_aggregate", "elemmax_then_mean")).strip().lower()
    if agg not in aggs:
        raise SystemExit(f"[koo_deep_report] --hotspot-time-aggregate: 알 수 없는 방식 '{agg}' "
                         f"(허용: {', '.join(aggs)})")
    raw = getattr(args, "hotspot_criterion", None)
    if raw:
        criterion = _normalize_criteria(raw, crits)          # 사용자가 준 이름은 엄격하게
    else:
        criterion = ",".join(c for c in _HOTSPOT_DEFAULT_CRITERIA if c in crits) or "von_mises"
    return {
        "enabled": True,
        "top_percent": getattr(args, "hotspot_top_percent", 5.0),
        "distance_factor": getattr(args, "hotspot_distance_factor", 1.5),
        "min_elements": getattr(args, "hotspot_min_elements", 5),
        "max_clusters": getattr(args, "hotspot_max_clusters", 20),
        "criterion": criterion,
        "time_aggregate": agg,
    }


def run_single(args: argparse.Namespace) -> None:
    # Apply YAML config if provided (fills unset args)
    _apply_config_to_args(args)

    if not args.path:
        print("ERROR: 경로를 지정하세요. 예: koo_deep_report /data/sim_dir", file=sys.stderr)
        print("       또는: koo_deep_report --config analysis.yaml", file=sys.stderr)
        sys.exit(1)

    target = Path(args.path).resolve()
    output_dir = Path(args.output).resolve()

    # 경로가 d3plot 파일이면 부모 디렉토리를 sim_dir로
    if target.is_file() and target.name.startswith("d3plot"):
        sim_dir = target.parent
    elif target.is_dir():
        sim_dir = target
    else:
        print(f"ERROR: '{target}' 는 유효한 디렉토리 또는 d3plot 파일이 아닙니다.", file=sys.stderr)
        sys.exit(1)

    print(f"[koo_deep_report] 시뮬 경로: {sim_dir}")
    print(f"[koo_deep_report] 출력 디렉토리: {output_dir}")

    # install_dir: 명시 > 스크립트 위치 자동 탐색
    install_dir = _resolve_install_dir(getattr(args, "install_dir", ""))
    # 핫스팟 이름은 파일을 읽기 전에 검사한다 — glstat·binout 을 다 읽은 뒤에 멈추지 않게.
    hotspot_cfg = _build_hotspot_config(args, install_dir)

    # 1. 파일 탐지 + 종료 판단
    sim_info = find_files(sim_dir)
    print(f"[koo_deep_report] 분석 Tier: {sim_info.tier_label} | 종료: {'정상' if sim_info.normal_termination else ('오류' if sim_info.normal_termination is False else '불명')} ({sim_info.termination_source})")

    if not sim_info.can_analyze:
        print("ERROR: 분석 불가 (오류 종료 또는 d3plot 없음). --verbose로 상세 확인.", file=sys.stderr)
        sys.exit(2)

    # 2. glstat 파싱
    glstat_data = None
    if sim_info.glstat:
        glstat_data = parse_glstat(sim_info.glstat)
        if glstat_data and glstat_data.t:
            print(f"[koo_deep_report] glstat: {len(glstat_data.t)}개 타임스텝, "
                  f"에너지 비율 min={glstat_data.energy_ratio_min:.4f}" if glstat_data.energy_ratio_min else "")

    # 2b. binout 파싱 (lasso 있을 때)
    binout_data = None
    if sim_info.binout:
        binout_data = parse_binout(sim_info.binout)
        if binout_data:
            n_rc = len(binout_data.rcforc)
            n_sl = len(binout_data.sleout)
            print(f"[koo_deep_report] binout: 접촉 인터페이스 {n_rc}개, 슬라이딩 {n_sl}개")

    # 3. unified_analyzer 실행 (analysis + render)
    render_cfg = RenderConfig(
        enabled=not args.no_render,
        per_part_render=args.per_part_render,
        part_pattern=args.part_pattern or "",
    )

    # Section view rendering config
    sv_cfg = None
    if getattr(args, "section_view", False):
        sv_fields = getattr(args, "section_view_fields", None) or ["von_mises", "strain"]
        # per-part default: ON when neither target_ids nor target_patterns
        # specified — covers every part of the model. User can force OFF
        # with --no-section-view-per-part.
        _ids = getattr(args, "section_view_target_ids", None) or []
        _pats = getattr(args, "section_view_target_patterns", None) or []
        sv_per_part, sv_keywords = _sv_part_scope(args)
        sv_cfg = SectionViewRenderConfig(
            enabled=True,
            backend=getattr(args, "section_view_backend", "lsprepost"),
            view_mode=getattr(args, "section_view_mode", "section"),
            center_mode=getattr(args, "section_view_center", "aabb"),
            state_step=max(1, int(getattr(args, "section_view_state_step", 1) or 1)),
            background_alpha=getattr(args, "section_view_background_alpha", 0.3),
            axes=getattr(args, "section_view_axes", ["x", "y", "z"]),
            scalar_fields=sv_fields,
            target_part_ids=_ids,
            target_patterns=_pats,
            fade_distance=getattr(args, "section_view_fade", 0.0),
            per_part_render=sv_per_part,
            part_keywords=sv_keywords,
            sv_threads=getattr(args, "sv_threads", 2),
            iso_clip_view=getattr(args, "section_view_iso_clip", True),
            section_position=getattr(args, "section_view_section_position", 0.5),
            section_margin=getattr(args, "section_view_section_margin", -0.3),
            iso_clip_margin=getattr(args, "section_view_iso_clip_margin", -0.3),
            edge_width=getattr(args, "section_view_edge_width", 2),
            crf=getattr(args, "section_view_crf", 23),
            reverse_cut=getattr(args, "section_view_reverse_cut", True),
            sliding_view=getattr(args, "section_view_sliding", False),
            sliding_section_style=getattr(args, "section_view_sliding_section_style", True),
            sliding_iso_style=getattr(args, "section_view_sliding_iso_style", True),
            sliding_steps=getattr(args, "section_view_sliding_steps", 20),
            sliding_near_to_far=getattr(args, "section_view_sliding_near_to_far", True),
            sliding_pad=getattr(args, "section_view_sliding_pad", 0.05),
            sliding_freeze_time=getattr(args, "section_view_sliding_freeze_time", False),
            sliding_peak_time=getattr(args, "section_view_sliding_peak_time", -1.0),
        )

    print(f"[koo_deep_report] unified_analyzer 실행 중... (렌더{'ON' if render_cfg.enabled else 'OFF'}"
          f"{' | 단면뷰ON' if sv_cfg else ''})")
    try:
        _apply_video_hide(args, sim_info.d3plot, render_cfg, sv_cfg)
        _apply_view_fit(args, render_cfg, sv_cfg)
        d3plot_result = run_analysis(
            d3plot_path=sim_info.d3plot,
            output_dir=output_dir,
            render_config=render_cfg,
            part_ids=args.parts,
            threads=args.ua_threads,
            render_threads=args.render_threads,
            verbose=args.verbose,
            element_quality=getattr(args, "element_quality", False),
            install_dir=install_dir,
            section_view_config=sv_cfg,
            hotspot=hotspot_cfg,
        )
    except RuntimeError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        sys.exit(3)

    # 4. 집계 (SingleResult)
    design_overrides = _load_design_overrides(getattr(args, "design_overrides", ""))
    material_overrides = _load_material_overrides(getattr(args, "material_overrides", ""))
    result = _aggregate(
        sim_info=sim_info,
        d3plot_result=d3plot_result,
        glstat_data=glstat_data,
        binout_data=binout_data,
        yield_stress=args.yield_stress,
        strain_limit=getattr(args, "strain_limit", 0.0),
        label=args.label or sim_dir.name,
        design_overrides=design_overrides,
        material_overrides=material_overrides,
    )

    # 5. result.json 저장
    result_json_path = output_dir / "result.json"
    result_json_path.write_text(
        json.dumps(result.to_compare_dict(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"[koo_deep_report] result.json 저장: {result_json_path}")
    _write_ua_schema(output_dir)

    # 5b. 파트간 에너지 흐름 CSV (binout 있을 때만, 무회귀)
    try:
        from .core.energy_flow_csv import write_energy_flow_csv
        _csv = write_energy_flow_csv(output_dir, binout_data,
                                     getattr(sim_info, "keyword", None),
                                     d3plot_path=sim_info.d3plot)
        if _csv is not None:
            print(f"[koo_deep_report] energy_flow_edges.csv 저장: {_csv}")
    except Exception as _e:  # noqa: BLE001
        print(f"[koo_deep_report] energy-flow CSV skip: {type(_e).__name__}: {_e}")

    # 5c. 접촉력 계측·검증 (rcforc 있을 때만). 없으면 사유를 담아 그대로 저장 —
    #     '계측 안 함' 을 파일 부재로 표현하면 소비자가 0 과 구분하지 못한다.
    try:
        from .core.contact_metrics import build_for_sim
        cmet = build_for_sim(binout_data,
                             keyword_path=getattr(sim_info, "keyword", None),
                             d3plot_path=sim_info.d3plot)
        (output_dir / "contact_metrics.json").write_text(
            json.dumps(cmet, ensure_ascii=False, indent=2), encoding="utf-8")
        result.contact_metrics = cmet          # HTML 접촉 탭이 소비
        if cmet.get("available"):
            n3 = (cmet.get("checks") or {}).get("newton3") or {}
            print(f"[koo_deep_report] 접촉력 계측: 인터페이스 {cmet['n_interfaces']}개 "
                  f"(파트쌍 {cmet.get('n_resolved', 0)}개) | 뉴턴3법칙 "
                  f"max {n3.get('max_rel')} / 한쪽만 {n3.get('n_one_sided')}")
        else:
            print(f"[koo_deep_report] 접촉력 미계측: {cmet.get('reason', '')[:60]}")
    except Exception as _e:  # noqa: BLE001
        print(f"[koo_deep_report] contact-metrics skip: {type(_e).__name__}: {_e}")

    # 5d. 리포트 그림 (figures/) — HTML 「리포트 그림」 탭이 소비하므로 HTML 앞에
    _write_figures(result, output_dir, args)

    # 6. HTML 생성
    html_path = output_dir / "report.html"
    generate_html(result, html_path)

    # 6b. 온톨로지 꾸러미 (DynaForge 해석 어휘) — HTML 뒤에(머리에 HTML 지문을 싣는다).
    #     실패해도 리포트는 그대로 나간다
    try:
        from .ontology.deep import write_for_result
        print(f"[koo_deep_report] 온톨로지 꾸러미 저장: {write_for_result(result, output_dir)}")
    except Exception as _e:  # noqa: BLE001
        print(f"[koo_deep_report] ontology skip: {type(_e).__name__}: {_e}")
    # 6c. AI 브리프 — 원장 값 · 단위 · 정의 · 품질 표지를 몇 KB 로(HTML · 꾸러미 뒤 — 출처 sha256). 실패해도 리포트는 그대로
    try:
        from .brief import write_for_result as write_brief
        print(f"[koo_deep_report] AI 브리프 저장: {write_brief(result, output_dir)[1]}")
    except Exception as _e:  # noqa: BLE001
        print(f"[koo_deep_report] brief skip: {type(_e).__name__}: {_e}")
    print(f"[koo_deep_report] 완료: {html_path}")

    _print_summary(result)

    # 7. 브라우저에서 리포트 자동 열기
    import webbrowser
    try:
        webbrowser.open(html_path.as_uri())
    except Exception:
        pass


#: unified_analyzer 산출물 스키마. **산출물이 늘거나 값이 달라지면 올린다.**
#: 예전에는 result.json 존재만 보고 스킵해서, 분석기가 산출물을 늘려도
#: (σ1 주응력 CSV 등) 기존 case 가 영원히 옛 산출물로 남았다.
#: 이 값은 scripts/post_analyze.sh 의 UA_OUTPUT_SCHEMA 와 같아야 한다 —
#: 한쪽만 올리면 다른 쪽이 수정 전 산출물을 계속 '최신' 으로 본다
#: (tests/test_ua_schema_marker.py 가 두 사본을 묶어 감시한다).
#:   v2: max/min principal stress CSV (von Mises 와 항상 동반 생성)
#:   v3: 시계열 20점 잘림 제거 + 수치 표기 교정(유효숫자 10, 비유한값 null),
#:       표면 응력·요소 면 위상 수정 — 산출물 목록이 아니라 **값**이 달라졌다.
UA_OUTPUT_SCHEMA = 3
UA_SCHEMA_MARKER = ".ua_schema"


def _write_ua_schema(output_dir: Path) -> None:
    """분석 성공 후 산출물 스키마 마커 기록 (실패해도 본작업에 영향 없음)."""
    try:
        (output_dir / UA_SCHEMA_MARKER).write_text(f"{UA_OUTPUT_SCHEMA}\n", encoding="utf-8")
    except OSError:
        pass


def _apply_video_hide(args: argparse.Namespace, d3plot, render_cfg, sv_cfg) -> list[int]:
    """영상에서 숨길 파트 — --hide-parts 에, --hide-floor(기본 켬)면 d3plot 형상에서 감지한 바닥(환경 파트)을 더해
    렌더 설정 둘 다에 싣는다. 감지가 실패해도 분석 · 렌더는 그대로 간다(숨김만 빠진다)."""
    hide = set(getattr(args, "hide_parts", None) or [])
    if getattr(args, "hide_floor", True) and d3plot is not None:
        try:
            from .figures.mesh import environment_parts_d3plot
            env = environment_parts_d3plot(d3plot)
            print(f"[koo_deep_report] 바닥(환경 파트) 감지: {env or '없음'}")
            hide |= set(env)
        except Exception as e:  # noqa: BLE001
            print(f"[koo_deep_report] 바닥 감지 실패 — 영상에서 숨기지 못한다: {type(e).__name__}: {e}",
                  file=sys.stderr)
    ids = sorted(hide)
    for cfg in (render_cfg, sv_cfg):
        if cfg is not None:
            cfg.hide_part_ids = ids
    if ids:
        print(f"[koo_deep_report] 영상에서 숨길 파트: {ids}")
    return ids


def _apply_view_fit(args: argparse.Namespace, render_cfg, sv_cfg) -> bool:
    """카메라 타겟 맞춤(--view-fit target · --view-margin)을 렌더 설정 둘 다에 싣는다. 켰으면 True."""
    fit = (getattr(args, "view_fit", None) or "model") == "target"
    margin = getattr(args, "view_margin", None)
    if margin is None:
        margin = -0.3
    for cfg in (render_cfg, sv_cfg):
        if cfg is not None:
            cfg.view_fit_target = fit
            cfg.view_margin = margin
    if fit:
        print(f"[koo_deep_report] 카메라 맞춤: 타겟(여백 {margin:g})")
    return fit


def _write_figures(result: SingleResult, output_dir: Path, args: argparse.Namespace) -> None:
    """리포트 그림 꾸러미(figures/) — 기본으로 만든다(--no-figures 로 끈다). 실패해도 리포트는 그대로 나간다.

    UA 산출물이 아니라 그 위에서 만드는 것이라 UA_OUTPUT_SCHEMA 는 올리지 않는다.
    """
    if getattr(args, "no_figures", False) or result.d3plot_result is None or result.sim_info.d3plot is None:
        return
    try:
        from .figures import pack
        m = pack.build(pack.inputs_from_result(result), output_dir / "figures",
                       top=getattr(args, "figure_top", 5),
                       figure_parts=getattr(args, "figure_parts", None),
                       hide_parts=getattr(args, "hide_parts", None),
                       context_opacity=getattr(args, "figure_context_opacity", 0.15))
        result.figures = m                       # HTML 「리포트 그림」 탭이 소비
        print(f"[koo_deep_report] 리포트 그림 ({output_dir.name}): {pack.summary(m)} → {output_dir / 'figures'}")
        for n in m.get("notes") or []:
            print(f"[koo_deep_report]   · {n}")
    except Exception as e:  # noqa: BLE001
        print(f"[koo_deep_report] figures skip ({output_dir.name}): {type(e).__name__}: {e}")


def _outputs_are_current(case_out: Path) -> bool:
    """이 case 가 최신 스키마 산출물을 갖고 있는가.

    result.json 만 보면 '분석은 돌았다' 는 알 수 있어도 '지금 분석기가 내는
    산출물을 다 갖고 있다' 는 알 수 없다. 마커가 없거나 값이 다르면 낡은 것이다.
    """
    if not (case_out / "result.json").exists():
        return False
    try:
        return (case_out / UA_SCHEMA_MARKER).read_text(encoding="utf-8").strip() == str(UA_OUTPUT_SCHEMA)
    except OSError:
        return False


def _batch_case_names(sim_paths: list[Path], root: Path) -> list[str]:
    """케이스별 출력 폴더 이름을 배치 루트 기준 상대 경로로 만든다.

    잎 폴더 이름만 쓰면 Test_A/output/Run_001 과 Test_B/output/Run_001 이,
    표준 배치(output/Run_xxx/Output)에서는 모든 런이 한 폴더로 겹쳐
    서로를 덮어쓴다 — 배치 리포트에는 마지막 것 하나만 남고 나머지는
    실패로도 기록되지 않는다.
    """
    names: list[str] = []
    used: set[str] = set()
    for sp in sim_paths:
        try:
            rel = sp.relative_to(root)
        except ValueError:
            rel = Path(sp.name)
        parts = [p for p in rel.parts if p not in ("", ".", "/")]
        if not parts:
            parts = [sp.name or "case"]
        name = "__".join(parts)
        if name in used:
            k = 2
            while f"{name}__{k}" in used:
                k += 1
            name = f"{name}__{k}"
        used.add(name)
        names.append(name)
    return names


def run_batch(args: argparse.Namespace) -> None:
    import concurrent.futures
    import threading
    from .core.sim_detector import find_all
    from .report.batch_report import generate_batch_html, load_results_from_dir

    # 🔴 single 과 같은 함정 (903줄 참고). 전에는 여기서 안 불러 `batch --config`
    #    가 설정 파일 전체를 **경고 없이 무시했다** — 항복응력·스레드·단면뷰·
    #    핫스팟이 전부 기본값으로 돌았고 사용자는 설정대로 돈 줄 알았다.
    _apply_config_to_args(args)

    # batch 의 path 는 필수 위치인자라 설정 파일의 d3plot 경로는 쓰이지 않는다.
    # 조용히 버리면 "설정에 적은 경로를 돌았겠지" 하고 오해하므로 알린다.
    _cfg_file = getattr(args, "config", "")
    if _cfg_file:
        _cfg_path = _parse_config_yaml(_cfg_file).get("path")
        if _cfg_path and Path(_cfg_path).resolve() != Path(args.path).resolve():
            print(f"[batch] ※ 설정 파일의 경로({_cfg_path})는 쓰지 않습니다 — "
                  f"배치 루트는 명령행 인자입니다: {args.path}")

    target = Path(args.path).resolve()
    output_root = Path(args.output).resolve()
    output_root.mkdir(parents=True, exist_ok=True)

    # 핫스팟 이름은 폴더를 훑기 전에 검사한다. _run_one 에서야 검사하면 폴더를 다 훑고
    # 첫 케이스의 glstat·binout 까지 읽은 뒤에 배치 전체가 멈춘다.
    _build_hotspot_config(args, _resolve_install_dir(getattr(args, "install_dir", "")))

    print(f"[batch] 탐색 중: {target}")
    sims = find_all(target, recursive=True)
    all_sims = sims
    sims = [s for s in sims if s.can_analyze]
    skipped_t0 = _batch_case_names([s.path for s in all_sims if not s.can_analyze], target)
    print(f"[batch] 분석 가능: {len(sims)}개 | T0(스킵): {len(skipped_t0)}개")

    failed: list[str] = []
    skipped_existing: list[str] = []
    stale_existing: list[str] = []
    lock = threading.Lock()

    # 출력 폴더 이름은 배치 루트 기준 상대 경로로 만든다 — 잎 이름만 쓰면
    # 서로 다른 해석이 같은 폴더에 겹쳐 조용히 덮어쓴다.
    case_names = _batch_case_names([s.path for s in sims], target)
    _leaf = [s.path.name for s in sims]
    if len(set(_leaf)) < len(_leaf):
        print(f"[batch] ※ 잎 폴더 이름이 겹치는 해석이 있습니다 "
              f"({len(_leaf) - len(set(_leaf))}개) — 출력 폴더는 배치 루트 기준 "
              f"상대 경로로 이름 짓습니다.")

    def run_one_safe(job):
        sim_info, case_name = job
        case_out = output_root / case_name
        if args.skip_existing and _outputs_are_current(case_out):
            with lock:
                skipped_existing.append(case_name)
            return "skip", case_name
        # 산출물은 있는데 스키마가 낡아 다시 도는 경우를 따로 센다
        if args.skip_existing and (case_out / "result.json").exists():
            with lock:
                stale_existing.append(case_name)

        try:
            _run_one(sim_info, case_out, args, label=case_name)
            return "ok", case_name
        except Exception as e:
            with lock:
                failed.append(case_name)
            return "fail", f"{case_name}: {e}"

    n = len(sims)
    threads = max(1, args.threads)
    done = [0]

    jobs = list(zip(sims, case_names))
    if threads == 1:
        for i, job in enumerate(jobs, 1):
            status, name = run_one_safe(job)
            tag = {"ok": "OK", "skip": "SKIP", "fail": "FAIL"}[status]
            print(f"[batch] [{i}/{n}] {name} → {tag}")
    else:
        print(f"[batch] 병렬 실행: {threads}개 스레드")
        with concurrent.futures.ThreadPoolExecutor(max_workers=threads) as ex:
            futures = {ex.submit(run_one_safe, j): j for j in jobs}
            for f in concurrent.futures.as_completed(futures):
                with lock:
                    done[0] += 1
                    i = done[0]
                status, name = f.result()
                tag = {"ok": "OK", "skip": "SKIP", "fail": "FAIL"}[status]
                print(f"[batch] [{i}/{n}] {name} → {tag}")

    # failed_cases.txt
    if stale_existing:
        print(f"\n[batch] ※ {len(stale_existing)}개는 산출물이 낡아(스키마 ≠ {UA_OUTPUT_SCHEMA}) "
              f"--skip-existing 에도 불구하고 다시 분석했습니다.")
        print("        분석기의 산출물이 늘었거나 같은 항목의 값이 달라졌습니다.")

    all_skipped = skipped_existing + skipped_t0
    if failed:
        fail_path = output_root / "failed_cases.txt"
        fail_path.write_text("\n".join(failed), encoding="utf-8")
        print(f"\n실패: {len(failed)}개 → {fail_path}")

    # batch_report.html — 이번 배치가 만든 케이스만 읽는다. output_root 를
    # 통째로 훑으면 옛 이름으로 남은 폴더까지 함께 세어져 같은 해석이 두 줄로
    # 나오고 KPI·평균 응력·파트 비교 열이 틀어진다.
    results, found_dirs = load_results_from_dir(output_root, case_names=case_names)
    orphans = [d for d in found_dirs if d not in set(case_names)]
    notes: list[str] = []
    if orphans:
        shown = ", ".join(orphans[:5]) + (" …" if len(orphans) > 5 else "")
        msg = (f"이번 배치에 없는 산출물 폴더 {len(orphans)}개를 표에서 뺐습니다 "
               f"(출력 폴더 이름 규칙이 바뀌기 전에 만들어진 것일 수 있습니다): {shown}")
        notes.append(msg)
        print(f"\n[batch] ※ {msg}")
    batch_html = output_root / "batch_report.html"
    generate_batch_html(
        results=results,
        failed=failed,
        skipped=all_skipped,
        output_root=output_root,
        output_path=batch_html,
        yield_stress=getattr(args, "yield_stress", 0.0),
        notes=notes,
    )
    print(f"[batch] 완료. 출력: {output_root}")
    print(f"[batch] 배치 리포트: {batch_html}")


def _run_one(sim_info, output_dir: Path, args: argparse.Namespace,
             label: str = "") -> None:
    glstat_data = None
    if sim_info.glstat:
        glstat_data = parse_glstat(sim_info.glstat)

    binout_data = None
    if sim_info.binout:
        binout_data = parse_binout(sim_info.binout)

    render_cfg = RenderConfig(
        enabled=not args.no_render,
        per_part_render=getattr(args, "per_part_render", False),
        part_pattern=getattr(args, "part_pattern", "") or "",
    )
    install_dir = _resolve_install_dir(getattr(args, "install_dir", ""))
    sv_cfg = None
    if getattr(args, "section_view", False):
        sv_fields = getattr(args, "section_view_fields", None) or ["von_mises", "strain"]
        # Same auto-enable rule as single mode.
        _ids = getattr(args, "section_view_target_ids", None) or []
        _pats = getattr(args, "section_view_target_patterns", None) or []
        sv_per_part, sv_keywords = _sv_part_scope(args)
        sv_cfg = SectionViewRenderConfig(
            enabled=True,
            backend=getattr(args, "section_view_backend", "lsprepost"),
            view_mode=getattr(args, "section_view_mode", "section"),
            center_mode=getattr(args, "section_view_center", "aabb"),
            state_step=max(1, int(getattr(args, "section_view_state_step", 1) or 1)),
            background_alpha=getattr(args, "section_view_background_alpha", 0.3),
            axes=getattr(args, "section_view_axes", ["x", "y", "z"]),
            scalar_fields=sv_fields,
            target_part_ids=_ids,
            target_patterns=_pats,
            fade_distance=getattr(args, "section_view_fade", 0.0),
            per_part_render=sv_per_part,
            part_keywords=sv_keywords,
            sv_threads=getattr(args, "sv_threads", 2),
            iso_clip_view=getattr(args, "section_view_iso_clip", True),
            section_position=getattr(args, "section_view_section_position", 0.5),
            section_margin=getattr(args, "section_view_section_margin", -0.3),
            iso_clip_margin=getattr(args, "section_view_iso_clip_margin", -0.3),
            edge_width=getattr(args, "section_view_edge_width", 2),
            crf=getattr(args, "section_view_crf", 23),
            reverse_cut=getattr(args, "section_view_reverse_cut", True),
            sliding_view=getattr(args, "section_view_sliding", False),
            sliding_section_style=getattr(args, "section_view_sliding_section_style", True),
            sliding_iso_style=getattr(args, "section_view_sliding_iso_style", True),
            sliding_steps=getattr(args, "section_view_sliding_steps", 20),
            sliding_near_to_far=getattr(args, "section_view_sliding_near_to_far", True),
            sliding_pad=getattr(args, "section_view_sliding_pad", 0.05),
            sliding_freeze_time=getattr(args, "section_view_sliding_freeze_time", False),
            sliding_peak_time=getattr(args, "section_view_sliding_peak_time", -1.0),
        )
    _apply_video_hide(args, sim_info.d3plot, render_cfg, sv_cfg)
    _apply_view_fit(args, render_cfg, sv_cfg)
    d3plot_result = run_analysis(
        d3plot_path=sim_info.d3plot,
        output_dir=output_dir,
        render_config=render_cfg,
        part_ids=getattr(args, "parts", None),
        threads=getattr(args, "ua_threads", 0),
        render_threads=getattr(args, "render_threads", 1),
        verbose=False,
        element_quality=getattr(args, "element_quality", False),
        install_dir=install_dir,
        section_view_config=sv_cfg,
        hotspot=_build_hotspot_config(args, install_dir),
    )
    result = _aggregate(
        sim_info=sim_info,
        d3plot_result=d3plot_result,
        glstat_data=glstat_data,
        binout_data=binout_data,
        yield_stress=getattr(args, "yield_stress", 0.0),
        strain_limit=getattr(args, "strain_limit", 0.0),
        label=getattr(args, "label", "") or label or sim_info.path.name,
    )
    (output_dir / "result.json").write_text(
        json.dumps(result.to_compare_dict(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    try:
        from .core.energy_flow_csv import write_energy_flow_csv
        write_energy_flow_csv(output_dir, binout_data,
                              getattr(sim_info, "keyword", None),
                              d3plot_path=sim_info.d3plot)
    except Exception:  # noqa: BLE001 — 배치 무회귀
        pass
    _write_figures(result, output_dir, args)
    generate_html(result, output_dir / "report.html")
    try:
        from .ontology.deep import write_for_result
        write_for_result(result, output_dir)
    except Exception as _e:  # noqa: BLE001 — 배치 무회귀
        print(f"[koo_deep_report] ontology skip ({output_dir.name}): {type(_e).__name__}: {_e}")
    try:
        from .brief import write_for_result as write_brief
        write_brief(result, output_dir)
    except Exception as _e:  # noqa: BLE001
        print(f"[koo_deep_report] brief skip ({output_dir.name}): {type(_e).__name__}: {_e}")


def _aggregate(
    sim_info,
    d3plot_result,
    glstat_data,
    yield_stress: float,
    label: str,
    binout_data=None,
    strain_limit: float = 0.0,
    design_overrides: dict[int, dict] | None = None,
    material_overrides: dict[str, dict] | None = None,
) -> SingleResult:
    from .core.keyword_parser import find_and_parse_keyword

    result = SingleResult(
        sim_info=sim_info,
        d3plot_result=d3plot_result,
        glstat_data=glstat_data,
        binout_data=binout_data,
        label=label,
        yield_stress=yield_stress,
    )

    if d3plot_result is None:
        return result

    # Parse keyword file for per-part material data
    design_criteria = {}
    kw_data = None
    if sim_info.d3plot:
        kw_data = find_and_parse_keyword(sim_info.d3plot)
        if kw_data:
            n_mat = len(kw_data.materials)
            n_part = len(kw_data.parts)
            print(f"[koo_deep_report] keyword: {n_part} parts, {n_mat} materials parsed from {kw_data.source_path}")
            for w in kw_data.warnings:
                # 못 읽은 것은 못 읽었다고 말한다 — 조용히 빠지면 그 파트는
                # 이름도 설계기준도 없이 '기준 없음' 으로 보인다.
                print(f"[koo_deep_report] keyword 경고: {w}")
            design_criteria = kw_data.get_design_criteria(design_overrides, material_overrides)

    # Back-fill keyword part names into PartTimeSeries and MotionData
    # (C++ output may have empty part_name since d3plot doesn't store names)
    if kw_data:
        for series_list in [d3plot_result.stress, d3plot_result.strain, d3plot_result.acceleration,
                           d3plot_result.max_principal, d3plot_result.min_principal,
                           d3plot_result.max_principal_strain, d3plot_result.min_principal_strain]:
            for s in series_list:
                if not s.part_name:
                    pm = kw_data.parts.get(s.part_id)
                    if pm and pm.name:
                        s.part_name = pm.name
        for pid, md in d3plot_result.motion.items():
            if not md.part_name:
                pm = kw_data.parts.get(pid)
                if pm and pm.name:
                    md.part_name = pm.name

    # Build part name lookup from keyword parser (most reliable source)
    kw_name_map: dict[int, str] = {}
    if kw_data:
        for pid_k, pm in kw_data.parts.items():
            if pm.name:
                kw_name_map[pid_k] = pm.name

    # 부품별 집계
    all_part_ids = set(
        [s.part_id for s in d3plot_result.stress] +
        [s.part_id for s in d3plot_result.strain] +
        list(d3plot_result.motion.keys())
    )

    for pid in all_part_ids:
        st = d3plot_result.get_stress(pid)
        sr = d3plot_result.get_strain(pid)
        mo = d3plot_result.get_motion(pid)
        s1 = d3plot_result.get_max_principal(pid)
        s3 = d3plot_result.get_min_principal(pid)
        e1 = d3plot_result.get_max_principal_strain(pid)
        e3 = d3plot_result.get_min_principal_strain(pid)
        evm = d3plot_result.get_vm_strain(pid)
        # 전 상태에서 미계측인 시계열(최대가 None)은 없는 시계열과 같게 다룬다 — 「측정된 0」 으로 쓰지 않는다
        st_unmeasured = st is not None and st.global_max is None
        st, sr, s1, s3, e1, e3, evm = (None if s is not None and s.global_max is None and s.global_min is None else s
                                       for s in (st, sr, s1, s3, e1, e3, evm))

        # Priority: keyword name > C++ output name > fallback
        part_name = kw_name_map.get(pid, "")
        if not part_name:
            part_name = (
                (st.part_name if st and st.part_name else "")
                or (sr.part_name if sr and sr.part_name else "")
                or (mo.part_name if mo and mo.part_name else "")
            )

        ps = PartSummary(
            part_id=pid,
            part_name=part_name,
            # 응력 이력(stress_history)은 솔리드 · 셸 · 두꺼운 셸(셸 계열은 층 최대)과 적분점 응력을 기록한 빔
            # (적분점 최대)이다 — 적분점 응력이 없는 빔 · 이산 요소와 옛 해석기 판의 셸 · 빔은 없다. 없는 파트를
            # 0 으로 채우면 '측정된 0 MPa' 로 읽혀 가장 안전해 보인다.
            peak_stress=st.global_max if st else None,
            time_of_peak_stress=st.time_of_max if st else None,
            peak_stress_reason=("" if st else
                                "응력이 전 상태에서 계측되지 않았다(해석기 global_unmeasured)" if st_unmeasured else
                                "응력 이력 없음 — 적분점 응력이 없는 빔(BEAMIP 0 · 합력 빔 · 트러스) · "
                                "이산 요소이거나, 그 요소 종류를 집계하지 않던 옛 해석기 판"),
            stress_element_type=(getattr(st, "element_type", "") if st else ""),
            peak_element_id=st.peak_element_id if st else None,
            peak_element_reason=(st.peak_element_reason if st else ""),
            # 없는 시계열은 None 이다 — 0 으로 채우면 운동만 있는 파트가 「소성 변형률 · 주응력 0 으로 측정됐다」 로 읽힌다
            peak_strain=sr.global_max if sr else None,
            peak_max_principal=s1.global_max if s1 else None,
            peak_min_principal=s3.global_min if s3 else None,
            peak_max_principal_strain=e1.global_max if e1 else None,
            peak_min_principal_strain=e3.global_min if e3 else None,
            peak_vm_strain=(evm.global_max if evm else None),
            peak_disp_mag=mo.peak_disp_mag if mo else None,
            peak_avg_disp_mag=mo.peak_avg_disp_mag if mo else None,
            peak_disp_node=mo.peak_disp_node if mo else None,
            peak_disp_reason=(mo.peak_disp_reason if mo else "motion CSV 없음"),
            peak_vel_mag=mo.peak_vel_mag if mo else None,
            peak_acc_mag=mo.peak_acc_mag if mo else None,
        )

        # Apply design criteria (per-part from keyword, or global fallback)
        dc = design_criteria.get(pid)
        if dc:
            ps.mat_type = dc.mat_type
            ps.stress_limit = dc.stress_limit
            ps.stress_source = dc.stress_source
            ps.strain_limit = dc.strain_limit
            ps.strain_source = dc.strain_source
        else:
            # Global fallback overrides (when keyword data not available for this part)
            if yield_stress > 0:
                ps.stress_limit = yield_stress
                ps.stress_source = "manual"
            if strain_limit > 0:
                ps.strain_limit = strain_limit
                ps.strain_source = "manual"

        # ε_p 칸이 뜻이 있나 — 탄성 · 강체 재료면(파서 has_plasticity False) 측정값이 아니다. 재료를 모르면 관측 음수로만 가른다
        # (유효 소성 변형률은 음수가 될 수 없다 — 실측 소성 파트의 최소는 정확히 0, 2026-12-03)
        if ps.peak_strain is not None:
            if dc and dc.has_plasticity is False:
                ps.peak_strain = None
                ps.peak_strain_reason = (f"{dc.mat_type or '탄성'} 재료 — 유효 소성 변형률이 정의되지 않는다"
                                         "(d3plot 의 그 칸은 측정값이 아니다)")
            elif sr is not None and sr.global_min is not None and sr.global_min < 0:
                ps.peak_strain = None
                ps.peak_strain_reason = (f"관측된 ε_p 최소 {sr.global_min:.4g} < 0 — 유효 소성 변형률은 음수가 될 수 없어 "
                                         "이 칸은 ε_p 가 아니다")

        # Compute ratios and safety factor
        if ps.stress_limit > 0 and ps.peak_stress is not None and ps.peak_stress > 0:
            ps.safety_factor = ps.stress_limit / ps.peak_stress
            ps.stress_ratio = ps.peak_stress / ps.stress_limit
        if ps.strain_limit > 0 and ps.peak_strain is not None and ps.peak_strain > 0:
            ps.strain_ratio = ps.peak_strain / ps.strain_limit

        result.parts[pid] = ps

    # 글로벌 요약
    if result.parts:
        stressed = [p for p in result.parts.values() if p.peak_stress is not None]
        if stressed:
            best = max(stressed, key=lambda p: p.peak_stress)
            result.peak_stress_global = best.peak_stress
            result.peak_stress_part_id = best.part_id
        strains = [p.peak_strain for p in result.parts.values() if p.peak_strain is not None]
        result.peak_strain_global = max(strains) if strains else None
        # 절점 최대 변위가 하나도 계측되지 않았으면 0 이 아니라 None 이다.
        disps = [p.peak_disp_mag for p in result.parts.values()
                 if p.peak_disp_mag is not None]
        result.peak_disp_global = max(disps) if disps else None

    if glstat_data:
        result.energy_ratio_min = glstat_data.energy_ratio_min

    return result


def _print_summary(result: SingleResult) -> None:
    warn_icon = {"ok": "  ", "warn": "!! ", "crit": "[X]", "none": "  "}

    print("\n-- Summary ------------------------------------------")
    print(f"  Tier         : {result.sim_info.tier_label}")
    print(f"  종료 상태    : {'정상' if result.sim_info.normal_termination else ('오류' if result.sim_info.normal_termination is False else '불명')}")
    peak_part_name = result.parts.get(result.peak_stress_part_id, None)
    peak_label = f"Part {result.peak_stress_part_id}"
    if peak_part_name and peak_part_name.part_name:
        peak_label += f" ({peak_part_name.part_name})"
    if result.peak_stress_global is None:
        print("  피크 응력    : 미산출 (응력 이력이 있는 파트 없음)")
    else:
        # 단위 라벨은 해석기가 준 값을 쓴다 — d3plot 은 단위계를 싣지 않아 'MPa' 를
        # 지어내면 kg-mm-ms(GPa)·SI(Pa) 덱을 3~6자리 틀리게 읽는다.
        _su = next((x.unit for x in (result.d3plot_result.stress or []) if x.unit), "") if result.d3plot_result else ""
        _su = "덱 단위" if (not _su or _su == "deck_units") else _su
        print(f"  피크 응력    : {result.peak_stress_global:.4g} {_su} ({peak_label})")
    n_nostress = sum(1 for p in result.parts.values() if p.peak_stress is None)
    if n_nostress:
        print(f"               ({n_nostress}개 파트는 응력 미산출 — 적분점 응력이 없는 빔 · 이산 요소, "
              "또는 그 요소 종류를 집계하지 않던 옛 해석기 판)")
    if result.peak_strain_global is None:
        print("  피크 변형률  : 미산출 (소성 변형률 이력이 있는 파트 없음)")
    else:
        print(f"  피크 변형률  : {result.peak_strain_global:.4f}")
    if result.peak_disp_global is None:
        print("  피크 변위    : 미계측 (motion CSV 에 Max_Disp_Mag 열 없음)")
    else:
        print(f"  피크 변위    : {result.peak_disp_global:.2f} mm (절점 최대)")
    if result.energy_ratio_min is not None:
        print(f"  에너지 비율  : {result.energy_ratio_min:.4f} (min)")
    if result.d3plot_result and result.d3plot_result.element_quality:
        eqs = result.d3plot_result.element_quality
        ar_vals = [q.peak_aspect_ratio for q in eqs if q.aspect_measured]
        jac_vals = [q.min_jacobian for q in eqs if q.jacobian_measured]
        n_neg = max(q.max_negative_jacobian_count for q in eqs)
        n_na = sum(1 for q in eqs if not q.jacobian_measured)
        ar_s = f"{max(ar_vals):.2f}" if ar_vals else "—"
        jac_s = f"{min(jac_vals):.3f}" if jac_vals else "—"
        # 축퇴 파트 수를 함께 찍는다. "—" 만 보이면 계산이 빠진 건지
        # 정의가 안 되는 건지 구분이 안 된다.
        na_s = f" | 미산출={n_na}파트" if n_na else ""
        print(f"  요소 품질    : AR={ar_s} | Jac={jac_s} | 음수Jac={n_neg}개{na_s}")

    # Per-part design criteria warnings
    warnings = [(ps, ps.worst_warning) for ps in result.parts.values() if ps.worst_warning in ("warn", "crit")]
    if warnings:
        print("\n-- Design Criteria Warnings -------------------------")
        for ps, level in sorted(warnings, key=lambda x: ("crit", "warn").index(x[1]) if x[1] in ("crit", "warn") else 2):
            icon = warn_icon[level]
            details = []
            if ps.stress_warning in ("warn", "crit"):
                details.append(f"σ={ps.peak_stress:.4g}/{ps.stress_limit:.4g} ({ps.stress_ratio:.0%})")
            if ps.strain_warning in ("warn", "crit"):
                details.append(f"ε={ps.peak_strain:.4f}/{ps.strain_limit:.4f} ({ps.strain_ratio:.0%})")
            print(f"  {icon} Part {ps.part_id} ({ps.part_name}): {', '.join(details)}")
            if ps.mat_type:
                print(f"       MAT: {ps.mat_type} | source: σ={ps.stress_source}, ε={ps.strain_source}")

    print("---------------------------------------------")


if __name__ == "__main__":
    main()
