"""CLI entry point: python -m koo_impact_report"""
from __future__ import annotations
import argparse
import os
import sys
import time
from pathlib import Path


def _parse_face_list(spec: str | None) -> list[str] | None:
    if not spec:
        return None
    return [s.strip() for s in spec.split(",") if s.strip()]


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="koo_impact_report",
        description="Multi-face partial-impact (DWI) DOE analysis report generator",
    )

    input_group = parser.add_mutually_exclusive_group(required=True)
    input_group.add_argument(
        "--test-dir",
        help="Path to test directory (scenario.json + F*/Run_*/analysis_result.json layout)",
    )
    input_group.add_argument(
        "--from-json",
        metavar="JSON_FILE",
        help="impact_payload.json sidecar 에서 HTML 재렌더 (loader/analyzer 생략, ~2s). "
             "schema_version 불일치 시 에러.",
    )

    parser.add_argument("--output", "-o", default=None, help="Output HTML file")
    parser.add_argument("--json", default=None, help="Also save report JSON to this path")
    parser.add_argument(
        "--format", nargs="+", default=["html", "terminal"],
        choices=["html", "json", "terminal"],
        help="Output formats (default: html terminal)",
    )

    parser.add_argument("--threshold-critical", type=float, default=None,
                        help="Critical threshold for the primary metric. "
                             "Units match the dataset (no implicit default).")
    parser.add_argument("--threshold-warning", type=float, default=None,
                        help="Warning threshold for the primary metric "
                             "(units match the dataset).")
    parser.add_argument("--yield-stress", type=float, default=None,
                        help="Global yield-stress override (units match peak_stress). "
                             "When omitted, per-part yield comes from the *MAT_ "
                             "card via the loader.")
    parser.add_argument("--faces", default=None,
                        help="Comma-separated face subset (e.g. F1,F2,F5). Default: all discovered.")
    parser.add_argument("--units", default=None,
                        choices=["SI", "ton-mm-s", "ton-mm-ms", "g-mm-ms"],
                        help="Override solver unit system. When omitted the loader "
                             "auto-detects from density + impactor radius. "
                             "Use this when auto-detection picks the wrong system "
                             "(e.g. SI-style density in a ton-mm-s deck).")
    parser.add_argument("--parallel-runs", type=int, default=0, metavar="N",
                        help="Concurrent DOE run workers (process pool). "
                             "0 = auto: SLURM_CPUS_PER_TASK (or CPU count) // threads-per-run. "
                             "Was hardcoded to 4 before — unreachable from chainrun.")
    parser.add_argument("--threads-per-run", type=int, default=2, metavar="N",
                        help="unified_analyzer threads per DOE worker (default 2).")
    parser.add_argument("--single-file", action="store_true",
                        help="HTML 출력 모드를 inline 단일 파일로 강제 (tier 자동 결정 무시).")
    parser.add_argument("--chunked", action="store_true",
                        help="HTML 출력 모드를 chunked(report_data/ 청크)로 강제.")
    parser.add_argument("--g-limit", type=float, default=None, metavar="G",
                        help="설계 가속도 한계 [G]. 제공 시 CRITICAL 판정이 자기분포 "
                             "P95 대신 이 절대값 기준이 됨 (NO DESIGN LIMITS 배지 해제).")
    parser.add_argument("--stress-limit", type=float, default=None, metavar="MPa",
                        help="설계 응력 한계 (stress 단위, 보통 MPa). 제공 시 s1 KPI/"
                             "s9 테이블에 한계 초과가 표시됨.")
    parser.add_argument("--no-cache", action="store_true",
                        help="per-run 증분 캐시(.impact_cache) 읽기/쓰기 모두 끔.")
    parser.add_argument("--refresh-cache", action="store_true",
                        help="캐시를 무시하고 전량 재계산 후 캐시 재작성.")

    args = parser.parse_args()

    # Sibling modules — import lazily so missing pieces don't kill --help
    from . import loader, analyzer
    try:
        from .report.html_report import generate_html
    except ImportError:
        def generate_html(report, path: str | None = None, **_):  # type: ignore
            html = "<html><body>STUB - html_report not available</body></html>"
            if path:
                Path(path).write_text(html, encoding="utf-8")
            return html
    try:
        from .report.json_report import save_json
    except ImportError:
        save_json = None  # type: ignore
    try:
        from .report.terminal import print_report
    except ImportError:
        print_report = None  # type: ignore

    # ── Load ──────────────────────────────────────────────────────
    if args.from_json:
        # sidecar → HTML 재렌더 전용 경로 (loader/analyzer 생략, P5-1).
        import json as _json
        json_in = Path(args.from_json)
        if not json_in.exists():
            print(f"Error: {json_in} does not exist", file=sys.stderr)
            sys.exit(1)
        from .report.emit import render_from_payload, SCHEMA_VERSION
        t0 = time.time()
        try:
            doc = _json.loads(json_in.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, _json.JSONDecodeError) as e:
            print(f"[main] ERROR: {json_in} 을 JSON 으로 읽지 못했습니다 "
                  f"({type(e).__name__}: {e}) — 사이드카 impact_payload.json 인지 "
                  f"확인하세요.", file=sys.stderr)
            sys.exit(2)
        if not isinstance(doc, dict):
            print(f"[main] ERROR: JSON 최상위가 객체가 아닙니다 ({type(doc).__name__}) — "
                  "--from-json 의 입력은 impact_payload.json (재렌더 사이드카)입니다.",
                  file=sys.stderr)
            sys.exit(2)
        got_ver = doc.get("schema_version")
        if got_ver != SCHEMA_VERSION:
            print(f"[main] ERROR: sidecar schema_version={got_ver!r} ≠ "
                  f"지원 버전 {SCHEMA_VERSION} — --test-dir 로 재생성하세요.",
                  file=sys.stderr)
            sys.exit(2)
        payload = doc.get("payload")
        # save_json 요약본(report.json)도 schema_version 1 이라 버전 검사만으론 못 거른다.
        # 게다가 truthy 검사만 하면 faces="garbage" 같은 쓰레기가 통과해 문자열 길이를
        # 면 개수로 지어낸다 — 구조까지 확인한다.
        bad = None
        if not isinstance(payload, dict):
            bad = f"payload 가 객체가 아님 ({type(payload).__name__})"
        elif not isinstance(payload.get("faces"), list):
            # 렌더 JS 는 faces 를 배열로 순회한다. dict 를 통과시키면 검증은
            # 지나가고 브라우저에서 리포트 전체가 죽는다 — 여기서 막는다.
            bad = f"payload.faces 가 배열이 아님 ({type(payload.get('faces')).__name__})"
        elif len(payload["faces"]) == 0:
            bad = "payload.faces 가 비어 있음"
        elif not all(isinstance(x, dict) and "code" in x for x in payload["faces"]):
            bad = "payload.faces 의 원소가 face 객체(code 필드 보유)가 아님"
        if bad:
            print(f"[main] ERROR: {bad} — --from-json 의 입력은 HTML 옆에 생성되는 "
                  "impact_payload.json (재렌더 사이드카)입니다. impact_report.json 은 "
                  "결과 요약 데이터라 재렌더 입력이 아닙니다.", file=sys.stderr)
            sys.exit(2)
        # --from-json 은 HTML 재렌더 전용이다. json/terminal 을 요청했다면
        # 조용히 무시하지 않고 무엇을 못 하는지 말한다.
        # 기본값(["html","terminal"])은 사용자가 명시한 것이 아니므로 경고하지 않는다.
        # 명시적으로 json 을 요구했을 때만 못 한다는 사실을 알린다.
        _asked = set(args.format or [])
        _explicit = _asked != {"html", "terminal"}
        _unmet = sorted(f for f in _asked if f == "json") if _explicit else []
        if _unmet or args.json:
            _what = "/".join(_unmet) if _unmet else "--json"
            print(f"[main] WARN: --from-json 은 HTML 재렌더 전용입니다 — "
                  f"{_what} 요청은 수행하지 않습니다. "
                  f"요약 JSON 이 필요하면 --test-dir 로 실행하세요.", file=sys.stderr)
        html_path = args.output or str(json_in.parent / "report.html")
        if payload.get("chunks") and Path(html_path).parent != json_in.parent:
            print(f"[main] WARN: chunks 매니페스트 존재 — 청크 상대경로가 깨지지 "
                  f"않도록 출력을 sidecar 와 같은 디렉터리에 두는 것을 권장.")
        render_from_payload(payload, html_path,
                            deferred=(None if not args.single_file else False))
        print(f"[main] --from-json re-render: {html_path} "
              f"({time.time() - t0:.1f}s)")
        return
    else:
        test_dir = Path(args.test_dir)
        if not test_dir.exists():
            print(f"Error: {test_dir} does not exist", file=sys.stderr)
            sys.exit(1)
        print(f"[main] Loading {test_dir} …")
        t0 = time.time()

        # Layout-aware dispatch:
        #   F*/Run_*/analysis_result.json present  → load_impact_report (face-tree)
        #   else output/Run_* with step_config + (d3plot OR deep_report output)
        #        → load_partial_impact_doe_report (flat DOE). _discover_test_impact_runs
        #        detects runs even when the d3plot was deleted but deep_report output
        #        (analysis_result.json + motion/) survives.
        face_dirs = loader._discover_face_dirs(test_dir)
        flat_runs = loader._discover_test_impact_runs(test_dir)
        if not face_dirs and flat_runs:
            _n_d3 = sum(1 for r in flat_runs if r["d3plot"].exists())
            _n_reuse = sum(1 for r in flat_runs if r.get("deep_dir"))
            print(
                f"[main] flat DOE / DWI layout detected "
                f"(output/Run_* or output/results/dwi_*/Run_*; {len(flat_runs)} runs; "
                f"{_n_d3} with d3plot, {_n_reuse} reusing deep_report output) "
                f"→ load_partial_impact_doe_report"
            )
            # 풀 크기: CLI > SLURM auto. 과거 4×2 하드코딩은 chainrun 에서
            # 조정 불가 + SLURM cpus-per-task 와 무관하게 고정이었다 (P2-3).
            threads_per_run = max(1, int(args.threads_per_run))
            parallel_runs = int(args.parallel_runs)
            if parallel_runs <= 0:
                cpus = int(os.environ.get("SLURM_CPUS_PER_TASK", 0) or 0) \
                    or (os.cpu_count() or 8)
                parallel_runs = max(1, cpus // threads_per_run)
            print(f"[main] pool: parallel_runs={parallel_runs}, "
                  f"threads_per_run={threads_per_run}")
            report = loader.load_partial_impact_doe_report(
                test_dir=test_dir,
                threads_per_run=threads_per_run,
                parallel_runs=parallel_runs,
                use_cache=not args.no_cache,
                refresh_cache=args.refresh_cache,
            )
        else:
            report = loader.load_impact_report(test_dir)
        print(f"[main] Loaded in {time.time() - t0:.1f}s")

        # 출처 메타 — CLI 레이어에서만 주입 (loader 는 결정적 유지, P2-5).
        try:
            from .provenance import build_provenance
            report.provenance = build_provenance(report)
        except Exception as e:
            print(f"[main] WARN provenance skipped: {type(e).__name__}: {e}")

        if not report.results:
            print(
                f"[main] ERROR: no (face, position, part) results discovered under {test_dir}. "
                f"Check that either F*/Run_*/analysis_result.json or "
                f"output/Run_*/Output/d3plot exists.",
                file=sys.stderr,
            )
            sys.exit(2)

    # 설계 한계 (H5-4): CLI 로 제공될 때만 sim_params 에 주입 — payload 가
    # CRIT 기준을 자기분포 P95 에서 사용자 절대값으로 전환한다.
    if args.g_limit is not None or args.stress_limit is not None:
        _dl = {}
        if args.g_limit is not None:
            _dl["g_limit_G"] = float(args.g_limit)
        if args.stress_limit is not None:
            _dl["stress_limit"] = float(args.stress_limit)
        report.sim_params["design_limits"] = _dl
        print(f"[main] design limits: {_dl}")

    # Optional explicit unit-system override (highest priority).
    if args.units:
        preset = loader.get_unit_preset(args.units)
        if preset:
            report.sim_params["units"] = preset["id"]
            report.sim_params["unit_labels"] = preset["labels"]
            print(f"[main] --units override: {preset['id']} "
                  f"(acc={preset['labels']['acc']}, stress={preset['labels']['stress']})")

    # Optional face filter
    face_subset = _parse_face_list(args.faces)
    if face_subset:
        before = len(report.results)
        report.results = [r for r in report.results if r.face in face_subset]
        report.faces = [f for f in report.faces if f.code in face_subset]
        report.positions_by_face = {
            k: v for k, v in report.positions_by_face.items() if k in face_subset
        }
        print(f"[main] Face filter {face_subset}: {before} → {len(report.results)} pair results")

    # Yield-stress dispatch:
    #   • Per-part from the *MAT_ cards (already in sim_params) is preferred.
    #   • Global --yield-stress overrides every part if supplied.
    yield_by_part = dict(report.sim_params.get("yield_stress_by_part", {}) or {})
    if args.yield_stress is not None:
        for p in report.parts:
            yield_by_part[p.part_id] = float(args.yield_stress)

    # ── Analyze ───────────────────────────────────────────────────
    analyzer.analyze(
        report,
        threshold_critical=args.threshold_critical,
        threshold_warning=args.threshold_warning,
        yield_stress_by_part=yield_by_part or None,
    )

    # ── Output ────────────────────────────────────────────────────
    formats = set(args.format)
    html_out = None   # 온톨로지 꾸러미가 짝지을 HTML (html 을 안 쓰면 None)

    if "terminal" in formats and print_report is not None:
        try:
            print_report(report)
        except Exception as e:  # noqa: BLE001
            print(f"[main] terminal output failed: {e}", file=sys.stderr)

    if "html" in formats:
        html_path = args.output or (
            str(Path(args.test_dir) / "report.html") if args.test_dir else "report.html"
        )
        print(f"[main] Generating HTML report: {html_path}")
        t0 = time.time()
        # 출력 모드: --single-file/--chunked 오버라이드 > tier 자동 (P4-3)
        _emit_mode = None
        if args.single_file:
            _emit_mode = "inline"
        elif args.chunked:
            _emit_mode = "chunked"
        try:
            from .report.emit import emit_report
            emit_report(report, html_path, mode=_emit_mode)
        except ImportError:
            Path(html_path).write_text(generate_html(report), encoding="utf-8")
        try:
            size_kb = Path(html_path).stat().st_size / 1024
        except OSError:
            size_kb = 0
        print(f"[main] HTML saved in {time.time() - t0:.1f}s ({size_kb:.0f} KB)")
        html_out = html_path

    if "json" in formats and save_json is not None:
        json_path = args.json or (
            str(Path(args.test_dir) / "report.json") if args.test_dir else "report.json"
        )
        save_json(report, json_path)
        print(f"[main] JSON saved: {json_path}")
        # 온톨로지 꾸러미 — HTML 곁에 <줄기>.ontology.json. post_analyze 를 거치지 않는 길(7-1)도
        # 같은 파일을 낸다. 실패해도 리포트는 그대로다(emit.beside 가 예외를 올리지 않는다).
        try:
            from koo_deep_report.ontology.emit import beside
        except ImportError:
            print("[main] 온톨로지 꾸러미 모듈(koo_deep_report.ontology)이 없어 건너뜀", file=sys.stderr)
        else:
            beside("impact", json_path, html_out)
        # AI 캠페인 브리프 — 같은 report.json 에서 파생, HTML 곁에 <줄기>.campaign_brief.json · .md. 실패해도 리포트는 그대로다.
        try:
            from koo_deep_report.brief_campaign import beside as brief_beside
        except ImportError:
            print("[main] 캠페인 브리프 모듈(koo_deep_report.brief_campaign)이 없어 건너뜀", file=sys.stderr)
        else:
            brief_beside("impact", json_path, html_out)

    print("[main] Done.")


if __name__ == "__main__":
    main()
