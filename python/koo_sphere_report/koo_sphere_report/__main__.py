"""CLI entry point: python -m koo_sphere_report"""
import argparse
import json
import sys
import time
from pathlib import Path

from .analyzer import analyze
from .report.html_report import generate_html
from .report.json_report import save_json


def _report_load_losses(report, test_dir: Path) -> None:
    """적재에서 빠진 런을 사실대로 알린다. 전멸이면 exit 3.

    배경 (2026-10, M3_P2 979런). 샤드가 "Loaded 0 results" 만 찍고 성공으로
    끝났다. 런 폴더는 있는데 `output/<run>/DropSet.json` 이 없어 전부 탈락한
    것이었지만, 로더가 `sr is None` 을 조용히 버려 **까닭을 아무도 몰랐다.**
    수동 복구에 9시간이 들었다.

    여기서 못박는 것 — **빠진 런은 사유별로 세어 말하고, 전멸이면 실패로
    끝낸다.** 0건 성공은 성공이 아니다.
    """
    reasons = getattr(report, "drop_reasons", None) or {}
    n_loaded = report.successful_runs
    n_drop = sum(reasons.values())
    if not n_drop:
        return

    lines = [f"  - {why}: {cnt}런" for why, cnt in
             sorted(reasons.items(), key=lambda kv: -kv[1])]
    if n_loaded == 0:
        print(f"Error: {test_dir}/analysis_results 에 런 폴더가 "
              f"{n_drop}개 있지만 하나도 읽지 못했습니다.", file=sys.stderr)
        print("\n".join(lines), file=sys.stderr)
        print("  → 해석이 산출물을 남겼는지, output/<run>/ 에 DropSet.json 이 "
              "있는지 확인하세요.", file=sys.stderr)
        sys.exit(3)

    # 부분 손실 — 보고서는 나가되, 몇 개가 왜 빠졌는지 적는다.
    print(f"Warning: 런 {n_loaded + n_drop}개 중 {n_drop}개를 읽지 못했습니다 "
          f"(보고서는 {n_loaded}개로 만듭니다).", file=sys.stderr)
    print("\n".join(lines), file=sys.stderr)


def main():
    parser = argparse.ArgumentParser(
        prog="koo_sphere_report",
        description="KooReport - Full-angle drop simulation analysis report",
    )

    # Mutually exclusive input modes
    input_group = parser.add_mutually_exclusive_group(required=True)
    input_group.add_argument(
        "--test-dir",
        help="Path to test directory with analysis_results/ (d3plot mode)",
    )
    input_group.add_argument(
        "--from-json",
        metavar="JSON_FILE",
        help="Re-generate report from an existing report.json (no d3plot needed)",
    )

    parser.add_argument(
        "--output", "-o", default=None,
        help="Output HTML file path",
    )
    parser.add_argument(
        "--json", default=None,
        help="Output JSON file path",
    )
    parser.add_argument(
        "--terminal-only", action="store_true",
        help="Print terminal report only, no file output",
    )
    parser.add_argument(
        "--format", nargs="+", default=["html", "terminal"],
        choices=["html", "json", "terminal"],
        help="Output formats (default: html terminal)",
    )
    parser.add_argument(
        "--yield-stress", type=float, default=0.0,
        help="Material yield stress (MPa) for safety factor calculation",
    )
    parser.add_argument(
        "-j", "--parallel-runs", type=int, default=1, metavar="N",
        help="에너지 흐름 적재를 N개 프로세스로 (기본 1 = 현행, "
             "0 = SLURM_CPUS_PER_TASK 또는 코어 수)",
    )
    parser.add_argument(
        "--yield-map", default="", metavar="FILE",
        help="파트별 항복 한계 JSON (값은 **덱 단위**, MPa 아님). 생략하면 "
             "첫 DropSet.json 의 model.part_yield 를 쓴다",
    )
    parser.add_argument(
        "--ts-points", type=int, default=0,
        help="Time series points per chart (0=auto)",
    )
    parser.add_argument(
        "--viewer", default="canvas", choices=["canvas", "plotly"],
        help="핫스팟 3D 뷰어 (기본 canvas = 외부 스크립트 0). "
             "plotly 는 호버·범례·축을 주지만 리포트가 1.6MB 커진다. "
             "둘 다 번들이라 네트워크가 없어도 동작한다.",
    )
    parser.add_argument(
        "--hotspot-part", default=None, metavar="PID[,PID...]",
        help="핫스팟 군집을 이 파트로만 좁힌다 (쉼표 구분). 생략하면 전부 싣는다.",
    )
    args = parser.parse_args()

    hotspot_part_ids = None
    if args.hotspot_part:
        hotspot_part_ids = set()
        for tok in args.hotspot_part.split(","):
            tok = tok.strip()
            if not tok:
                continue
            try:
                hotspot_part_ids.add(int(tok))
            except ValueError:
                print(f"Error: --hotspot-part 값이 파트 ID 가 아닙니다 — {tok!r}",
                      file=sys.stderr)
                sys.exit(2)
        if not hotspot_part_ids:
            print("Error: --hotspot-part 에 파트 ID 가 하나도 없습니다", file=sys.stderr)
            sys.exit(2)

    # ── Load data ────────────────────────────────────────────
    if args.from_json:
        from .from_json import load_report_from_json
        json_in = Path(args.from_json)
        if not json_in.exists():
            print(f"Error: {json_in} does not exist", file=sys.stderr)
            sys.exit(1)
        print(f"Loading from JSON: {json_in}")
        t0 = time.time()
        try:
            report = load_report_from_json(json_in, yield_stress=args.yield_stress,
                                           hotspot_part_ids=hotspot_part_ids)
        except (ValueError, json.JSONDecodeError) as e:
            print(f"Error: {json_in} 을 리포트로 읽지 못했습니다 — {e}", file=sys.stderr)
            sys.exit(2)
        except (OSError, UnicodeDecodeError) as e:
            print(f"Error: {json_in} 을 읽지 못했습니다 ({type(e).__name__}: {e})",
                  file=sys.stderr)
            sys.exit(2)
        except Exception as e:   # noqa: BLE001 — 생 트레이스백 대신 정직한 에러
            print(f"Error: {json_in} 을 리포트로 해석하지 못했습니다 "
                  f"({type(e).__name__}: {e}) — koo_sphere_report 의 report.json "
                  f"인지 확인하세요.", file=sys.stderr)
            sys.exit(2)
        base_dir = str(json_in.parent.resolve())
        print(f"Loaded {report.successful_runs} results in {time.time()-t0:.1f}s")
    else:
        test_dir = Path(args.test_dir)
        if not test_dir.exists():
            print(f"Error: {test_dir} does not exist", file=sys.stderr)
            sys.exit(1)
        if not (test_dir / "analysis_results").exists():
            print(f"Error: No analysis_results in {test_dir}", file=sys.stderr)
            print("Run unified_analyzer --recursive first.", file=sys.stderr)
            sys.exit(1)
        print(f"Loading data from {test_dir}...")
        t0 = time.time()
        report = analyze(test_dir, yield_stress=args.yield_stress,
                         yield_map_path=args.yield_map,
                         parallel_runs=args.parallel_runs,
                         hotspot_part_ids=hotspot_part_ids)
        base_dir = str(test_dir.resolve())
        # 🔴 이 줄이 **먼저** 나가야 한다 — 상류 자동화 셸이 이 줄을 보고,
        #    없으면 경고하고 0 이면 자기도 rc 3 을 낸다. 아래 진단보다 뒤로
        #    밀리면 셸이 "줄이 없다" 로 읽어 우리 사유가 묻힌다.
        print(f"Loaded {report.successful_runs} results in {time.time()-t0:.1f}s")
        # 파이프로 보내면 stdout 은 블록 버퍼, stderr 는 무버퍼라 **아래 진단이
        # 먼저 나간다.** 상류 셸이 'Loaded N results' 를 찾으므로 순서를 지킨다.
        sys.stdout.flush()
        _report_load_losses(report, test_dir)

    formats = ["terminal"] if args.terminal_only else args.format

    # ── Terminal output ──────────────────────────────────────
    if "terminal" in formats:
        try:
            from .report.terminal import print_report
            print_report(report)
        except ImportError:
            print("Warning: rich not installed, skipping terminal output", file=sys.stderr)

    # ── HTML output ──────────────────────────────────────────
    if "html" in formats:
        if args.output:
            html_path = args.output
        elif args.from_json:
            html_path = str(Path(args.from_json).with_suffix(".html"))
        else:
            html_path = str(Path(args.test_dir) / "report.html")
        print(f"Generating HTML report: {html_path}")
        t0 = time.time()
        generate_html(report, html_path, ts_points=args.ts_points, test_dir=base_dir,
                      viewer=args.viewer)
        print(f"HTML report saved in {time.time()-t0:.1f}s ({Path(html_path).stat().st_size/1024:.0f} KB)")

    # ── JSON output ──────────────────────────────────────────
    if "json" in formats:
        if args.json:
            json_path = args.json
        elif args.from_json:
            json_path = str(Path(args.from_json).parent / (report.project_name + "_regenerated.json"))
        else:
            json_path = str(Path(args.test_dir) / "report.json")
        save_json(report, json_path)
        print(f"JSON report saved: {json_path}")

        # 온톨로지 꾸러미 — HTML 곁에 <줄기>.ontology.json.
        # stcx 후처리 예약(7-1) 셸은 post_analyze 를 거치지 않고 이 도구를 바로
        # 부른다. "세 리포트는 늘 함께 낸다" 를 지키려면 도구가 스스로 내야 한다.
        # 실패해도 리포트는 그대로다 (emit.beside 가 예외를 올리지 않는다).
        # 항복값을 리포트와 **같은 인자**로 넘겨야 꾸러미 안전율이 소견과 같다.
        try:
            from koo_deep_report.ontology.emit import beside
        except ImportError:
            print("Warning: 온톨로지 꾸러미 모듈(koo_deep_report.ontology)이 없어 건너뜀",
                  file=sys.stderr)
        else:
            beside("sphere", json_path, html_path if "html" in formats else None,
                   test_dir=Path(args.test_dir) if args.test_dir else None,
                   yield_map_path=args.yield_map, yield_stress=args.yield_stress)

        # 캠페인 브리프 — HTML 곁에 <줄기>.campaign_brief.json · .md.
        # 이름에 campaign 이 붙는 까닭 — sphere 의 HTML 은 report.html 이라
        # <줄기>.brief.json 이면 런(deep) 브리프 report.brief.json 과 겹친다.
        # 온톨로지 꾸러미와 **형제**다. 둘 다 방금 쓴 report.json 에서만 갈라져
        # 나오고(새 숫자를 만들지 않는다), 소비자가 다르다 — 꾸러미는 DynaForge
        # 반입, 브리프는 LLM 이 읽는다. 그래서 같은 자리에서 나란히 낸다.
        # 실패해도 리포트는 그대로다 (brief_campaign.beside 가 예외를 올리지 않는다).
        try:
            from koo_deep_report.brief_campaign import beside as brief_beside
        except ImportError:
            print("Warning: 캠페인 브리프 모듈(koo_deep_report.brief_campaign)이 없어 건너뜀",
                  file=sys.stderr)
        else:
            brief_beside("sphere", json_path, html_path if "html" in formats else None)

    print("Done.")


if __name__ == "__main__":
    main()
