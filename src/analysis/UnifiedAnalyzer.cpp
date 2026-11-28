/**
 * @file UnifiedAnalyzer.cpp
 * @brief Unified job-based analyzer implementation
 *
 * Note: processRenderJobs is implemented in UnifiedAnalyzerRender.cpp
 * to avoid circular dependency with kood3plot_render library.
 */

#include "kood3plot/analysis/UnifiedAnalyzer.hpp"
#include "kood3plot/analysis/UnifiedConfigParser.hpp"
#include "kood3plot/analysis/PartAnalyzer.hpp"
#include "kood3plot/analysis/TimeHistoryAnalyzer.hpp"
#include "kood3plot/analysis/SinglePassAnalyzer.hpp"
#include "kood3plot/analysis/SurfaceStressAnalyzer.hpp"
#include "kood3plot/analysis/SurfaceExtractor.hpp"
#include "kood3plot/analysis/BeamAnalyzer.hpp"
#include "kood3plot/analysis/HotspotClusterAnalyzer.hpp"
#include "kood3plot/parsers/KeywordSetParser.hpp"
#include "kood3plot/data/NodeKinematics.hpp"
#include "kood3plot/data/LiveNodes.hpp"
#include "kood3plot/data/SolidIpLayout.hpp"
#include "kood3plot/Version.hpp"
#include <algorithm>
#include <cmath>
#include <limits>
#include <iterator>
#include <map>
#include <tuple>
#include <utility>
#include <filesystem>
#include <set>
#include <cstdio>
#include <cstdlib>
#include <fstream>
#include <sstream>
#include <string>
#include <unordered_set>

#ifdef _OPENMP
#include <omp.h>
#endif

namespace kood3plot {
namespace analysis {

namespace {

// 이 프로세스가 더 쓸 수 있는 메모리(바이트) — /proc/meminfo 의 MemAvailable 과 자기 cgroup 한도(Slurm 작업 ·
// systemd scope: v2 memory.max − memory.current, v1 limit − usage) 중 작은 것. 모르면 0.
uint64_t availableBytes() {
#ifdef __linux__
    uint64_t avail = 0;
    {
        std::ifstream mi("/proc/meminfo");
        std::string k, unit;
        uint64_t v = 0;
        while (mi >> k >> v >> unit) {
            if (k == "MemAvailable:") { avail = v * 1024ULL; break; }
        }
    }
    auto readNum = [](const std::string& path, uint64_t& out) -> bool {
        std::ifstream f(path);
        std::string t;
        if (!(f >> t) || t == "max") return false;
        try { out = std::stoull(t); return true; } catch (...) { return false; }
    };
    auto cap = [&](uint64_t limit, uint64_t used) {
        if (limit > used && limit < (1ULL << 60)) avail = avail ? std::min(avail, limit - used) : limit - used;
    };
    std::ifstream cg("/proc/self/cgroup");
    std::string line;
    while (std::getline(cg, line)) {
        // v2: "0::/system.slice/…"   v1: "N:memory:/…"
        auto a = line.find(':'), b = line.find(':', a == std::string::npos ? 0 : a + 1);
        if (a == std::string::npos || b == std::string::npos) continue;
        std::string ctrl = line.substr(a + 1, b - a - 1), path = line.substr(b + 1);
        uint64_t lim = 0, cur = 0;
        if (line.compare(0, 2, "0:") == 0 && ctrl.empty()) {
            std::string base = "/sys/fs/cgroup" + path;
            if (readNum(base + "/memory.max", lim) && readNum(base + "/memory.current", cur)) cap(lim, cur);
        } else if (ctrl.find("memory") != std::string::npos) {
            std::string base = "/sys/fs/cgroup/memory" + path;
            if (readNum(base + "/memory.limit_in_bytes", lim) && readNum(base + "/memory.usage_in_bytes", cur)) cap(lim, cur);
        }
    }
    return avail;
#else
    return 0;
#endif
}

// 메모리 안전장치 — 분석기는 상태를 모두 메모리에 올린다(상태당 수 MB, 4,952 상태 런이면 30 GB 넘게). 읽기 전에 어림해
// 가용보다 크면 숫자와 함께 멈춘다 — 조용히 OOM · earlyoom 에 죽으면 deep · post_analyze 는 원인을 모른다(2026-11-07).
// KOOD3PLOT_MEMORY_CHECK=warn 이면 경고만 하고 계속, =off 면 보지 않는다. 어림을 못 하면 그냥 지나간다.
bool memoryBudgetOk(D3plotReader& reader, const UnifiedProgressCallback& callback, std::string& why) {
    const char* env = std::getenv("KOOD3PLOT_MEMORY_CHECK");
    const std::string mode = env ? env : "";
    if (mode == "off") return true;
    const size_t n = reader.get_num_states();
    if (n < 2) return true;
    // 상태 하나의 크기는 헤더로 셈한다(StateDataParser 와 같은 워드 수, 메모리에서는 대부분 double 8 바이트).
    // 🔴 여기서 reader.read_state() 를 부르면 안 된다 — 첫 호출이 전 상태를 리더 캐시에 올려, 뒤의 전 상태 읽기와
    //    합쳐 두 벌을 쥔다(2026-11-07 실측 Test_006: 6.7 GB → 13.6 GB, 27 s → 212 s).
    const auto& c = reader.get_control_data();
    const double words = 1.0 + double(c.NGLBV) + double(c.NND) + double(c.ENN) + double(c.DELNN);
    const size_t per = static_cast<size_t>(words * 8.0);
    const uint64_t avail = availableBytes();
    if (per == 0 || avail == 0) return true;
    const double need = double(per) * double(n) * 1.10;                             // 읽는 동안의 덤 10%
    char buf[256];
    std::snprintf(buf, sizeof buf, "상태 %zu개 × %.1f MB ≈ %.1f GB 필요, 가용 %.1f GB(MemAvailable · cgroup 한도 중 작은 것)",
                  n, per / 1048576.0, need / 1073741824.0, avail / 1073741824.0);
    if (need > double(avail)) {
        if (mode == "warn") {
            std::fprintf(stderr, "WARNING: 메모리 부족 예상 — %s. KOOD3PLOT_MEMORY_CHECK=warn 이라 계속한다\n", buf);
            if (callback) callback(std::string("WARNING: 메모리 부족 예상 — ") + buf);
            return true;
        }
        why = std::string("메모리 부족 예상으로 멈춘다 — ") + buf +
              ". 분석기는 상태를 모두 메모리에 올린다 — 메모리가 넓은 노드에서 돌리거나, 그래도 시도하려면 "
              "KOOD3PLOT_MEMORY_CHECK=warn";
        return false;
    }
    if (need > 0.7 * double(avail)) {
        std::fprintf(stderr, "WARNING: 메모리 빠듯함 — %s\n", buf);
        if (callback) callback(std::string("WARNING: 메모리 빠듯함 — ") + buf);
    }
    return true;
}

}  // namespace

ExtendedAnalysisResult UnifiedAnalyzer::analyze(const UnifiedConfig& config) {
    return analyze(config, nullptr);
}

ExtendedAnalysisResult UnifiedAnalyzer::analyze(const UnifiedConfig& config, UnifiedProgressCallback callback) {
    success_ = false;
    section_views_ok_ = true;
    last_error_.clear();
    ExtendedAnalysisResult result;

    // Validate configuration
    if (config.d3plot_path.empty()) {
        last_error_ = "d3plot path is required";
        return result;
    }

    if (config.analysis_jobs.empty() && config.render_jobs.empty() &&
        config.section_views.empty() && config.set_reports.empty()) {
        last_error_ = "No analysis or render jobs defined";
        return result;
    }

    if (callback) callback("Opening d3plot file...");

    // Open d3plot file
    D3plotReader reader(config.d3plot_path);
    ErrorCode err = reader.open();
    if (err != ErrorCode::SUCCESS) {
        last_error_ = "Failed to open d3plot file";
        return result;
    }

    {
        std::string why;
        if (!memoryBudgetOk(reader, callback, why)) {
            last_error_ = why;
            return result;
        }
    }

    if (callback) callback("Reading all states (parallel)...");

    // Read all states in parallel (family files read concurrently)
    // 읽기 실패(잘림·누락·메모리 부족)는 예외로 온다 — 받아서 실패로 끝낸다.
    // 잡지 않으면 main 까지 올라가 terminate(SIGABRT) 로 죽는다.
    std::vector<data::StateData> all_states;
    try {
        all_states = reader.read_all_states_parallel(config.num_threads);
    } catch (const std::exception& e) {
        last_error_ = std::string("상태 읽기 실패 — ") + e.what();
        return result;
    }
    if (all_states.empty()) {
        last_error_ = "No states found in d3plot";
        return result;
    }

    if (callback) {
        callback("Read " + std::to_string(all_states.size()) + " states");
    }

    // Categorize jobs by type
    std::vector<AnalysisJob> stress_jobs;
    std::vector<AnalysisJob> strain_jobs;
    std::vector<AnalysisJob> motion_jobs;
    std::vector<AnalysisJob> surface_stress_jobs;
    std::vector<AnalysisJob> surface_strain_jobs;
    std::vector<AnalysisJob> beam_jobs;

    for (const auto& job : config.analysis_jobs) {
        switch (job.type) {
            case AnalysisJobType::VON_MISES:
                stress_jobs.push_back(job);
                break;
            case AnalysisJobType::EFF_PLASTIC_STRAIN:
                strain_jobs.push_back(job);
                break;
            case AnalysisJobType::PART_MOTION:
                motion_jobs.push_back(job);
                break;
            case AnalysisJobType::SURFACE_STRESS:
                surface_stress_jobs.push_back(job);
                break;
            case AnalysisJobType::SURFACE_STRAIN:
                surface_strain_jobs.push_back(job);
                break;
            case AnalysisJobType::BEAM_FORCE:
                beam_jobs.push_back(job);
                break;
            case AnalysisJobType::COMPREHENSIVE:
                // Comprehensive jobs get split into multiple categories
                if (job.requiresStress()) {
                    AnalysisJob stress_job = job;
                    stress_job.type = AnalysisJobType::VON_MISES;
                    stress_jobs.push_back(stress_job);
                }
                if (job.requiresStrain()) {
                    AnalysisJob strain_job = job;
                    strain_job.type = AnalysisJobType::EFF_PLASTIC_STRAIN;
                    strain_jobs.push_back(strain_job);
                }
                if (job.requiresDisplacement()) {
                    AnalysisJob motion_job = job;
                    motion_job.type = AnalysisJobType::PART_MOTION;
                    motion_jobs.push_back(motion_job);
                }
                break;
        }
    }

    // 표면 방향 분석 기본값 주입.
    // 사용자가 surface_stress/surface_strain 잡을 하나도 안 적었을 때만 개입한다
    // (하나라도 적었으면 그 의도를 존중해 그대로 둔다). 낙하/충격에서 바닥면
    // -Z 와 상면 +Z 는 사실상 항상 관심 대상이라 기본으로 뽑아 둔다.
    if (config.surface_defaults && surface_stress_jobs.empty() && surface_strain_jobs.empty()) {
        const double ang = config.surface_default_angle;
        const std::pair<Vec3, const char*> defaults[] = {
            {Vec3(0, 0, -1), "Bottom (-Z)"},
            {Vec3(0, 0,  1), "Top (+Z)"},
        };
        for (const auto& d : defaults) {
            AnalysisJob j;
            j.name = d.second;
            j.surface.direction = d.first;
            j.surface.angle = ang;
            j.type = AnalysisJobType::SURFACE_STRESS;
            surface_stress_jobs.push_back(j);
            j.type = AnalysisJobType::SURFACE_STRAIN;
            surface_strain_jobs.push_back(j);
        }
        if (callback) {
            callback("표면 방향 분석 기본값 적용: ±Z 각도 " + std::to_string(static_cast<int>(ang)) +
                     "° (응력·변형률 각 2방향). 끄려면 surface_defaults: false");
        }
    }

    // Custom Report: 세트 해석 + 파트셋 파트를 solid 잡에 주입.
    // 세트 파트가 stress/strain 잡에 없으면 per-part 이력이 안 생겨 집계가
    // 조용히 비므로, 전용 잡을 항상 주입한다 (processSolidJobs 는 잡들의
    // 파트 합집합으로 한 번만 돌기 때문에 중복 비용은 없다).
    {
        std::vector<int32_t> set_parts = prepareSetReports(reader, config, result, callback);
        if (!set_parts.empty()) {
            AnalysisJob j;
            j.name = "__set_report_auto";
            j.part_ids = set_parts;
            j.type = AnalysisJobType::VON_MISES;
            stress_jobs.push_back(j);
            j.type = AnalysisJobType::EFF_PLASTIC_STRAIN;
            strain_jobs.push_back(j);
        }
    }

    // Count total analysis steps for progress reporting
    int total_steps = 0;
    bool has_solid_jobs = !stress_jobs.empty() || !strain_jobs.empty();
    if (has_solid_jobs) total_steps++;  // single pass for stress + strain
    if (!motion_jobs.empty()) total_steps++;
    if (!surface_stress_jobs.empty()) total_steps++;
    if (!surface_strain_jobs.empty()) total_steps++;
    if (!beam_jobs.empty()) total_steps++;

    std::vector<AnalysisJob> quality_jobs;
    for (const auto& job : config.analysis_jobs) {
        if (job.type == AnalysisJobType::ELEMENT_QUALITY) {
            quality_jobs.push_back(job);
        }
    }
    if (!quality_jobs.empty()) total_steps++;
    if (config.hasSectionViews()) total_steps++;
    total_steps++; // metadata

    int current_step = 0;

    // Single-pass solid element analysis: stress + strain + principal in one loop
    if (has_solid_jobs) {
        current_step++;
        if (callback) callback("[Step " + std::to_string(current_step) + "/" + std::to_string(total_steps) + "] Solid analysis (" + std::to_string(all_states.size()) + " states, single pass)...");
        processSolidJobs(reader, stress_jobs, strain_jobs, all_states, result, callback, config);
    }

    // Custom Report 집계 (solid 이력이 준비된 직후) + 세트 뷰 렌더
    if (!result.set_report_results.empty()) {
        finalizeSetReports(config, result, callback);
        computeDirectSetMetrics(reader, all_states, result, callback);
        processSetViews(reader, config, all_states, result, callback);
    }

    if (!motion_jobs.empty()) {
        current_step++;
        if (callback) callback("[Step " + std::to_string(current_step) + "/" + std::to_string(total_steps) + "] Motion analysis (" + std::to_string(all_states.size()) + " states x " + std::to_string(motion_jobs.size()) + " jobs)...");
        processMotionJobs(reader, motion_jobs, all_states, result, callback);
    }

    if (!surface_stress_jobs.empty()) {
        current_step++;
        if (callback) callback("[Step " + std::to_string(current_step) + "/" + std::to_string(total_steps) + "] Surface stress analysis...");
        processSurfaceStressJobs(reader, surface_stress_jobs, all_states, result, callback);
    }

    if (!surface_strain_jobs.empty()) {
        current_step++;
        if (callback) callback("[Step " + std::to_string(current_step) + "/" + std::to_string(total_steps) + "] Surface strain analysis...");
        processSurfaceStrainJobs(reader, surface_strain_jobs, all_states, result, callback);
    }

    if (!beam_jobs.empty()) {
        current_step++;
        if (callback) callback("[Step " + std::to_string(current_step) + "/" + std::to_string(total_steps) + "] Beam force analysis...");
        processBeamJobs(reader, beam_jobs, all_states, result, callback);
    }

    if (!quality_jobs.empty()) {
        current_step++;
        if (callback) callback("[Step " + std::to_string(current_step) + "/" + std::to_string(total_steps) + "] Element quality analysis...");
        processElementQualityJobs(reader, quality_jobs, all_states, result, callback);
    }

    // Section view jobs — run here to share all_states (no d3plot re-read)
    if (config.hasSectionViews()) {
        current_step++;
        if (callback) callback("[Step " + std::to_string(current_step) + "/" + std::to_string(total_steps) + "] Section view rendering...");
        section_views_ok_ = processSectionViews(reader, config, all_states, callback);
        section_views_done_ = true;
    }

    // Fill metadata
    current_step++;
    if (callback) callback("[Step " + std::to_string(current_step) + "/" + std::to_string(total_steps) + "] Collecting metadata...");
    fillMetadata(reader, config, all_states, result);

    // Note: render jobs are processed separately in unified_analyzer.cpp main,
    // not here, to avoid double-execution.

    success_ = true;
    if (callback) callback("Analysis complete!");

    return result;
}

void UnifiedAnalyzer::processSolidJobs(
    D3plotReader& reader,
    const std::vector<AnalysisJob>& stress_jobs,
    const std::vector<AnalysisJob>& strain_jobs,
    const std::vector<data::StateData>& all_states,
    ExtendedAnalysisResult& result,
    UnifiedProgressCallback callback
,
    const UnifiedConfig& config
) {
    bool do_stress = !stress_jobs.empty();
    bool do_strain = !strain_jobs.empty();

    // Collect requested part IDs from both stress and strain jobs
    std::vector<int32_t> requested_parts;
    bool want_all = false;

    auto collect_parts = [&](const std::vector<AnalysisJob>& jobs) {
        for (const auto& job : jobs) {
            if (job.part_ids.empty() && job.part_pattern.empty()) {
                want_all = true;
                return;
            }
            for (int32_t pid : job.part_ids) {
                if (std::find(requested_parts.begin(), requested_parts.end(), pid) == requested_parts.end()) {
                    requested_parts.push_back(pid);
                }
            }
            if (!job.part_pattern.empty()) {
                auto pattern_parts = UnifiedConfigParser::filterPartsByPattern(reader, job.part_pattern);
                for (int32_t pid : pattern_parts) {
                    if (std::find(requested_parts.begin(), requested_parts.end(), pid) == requested_parts.end()) {
                        requested_parts.push_back(pid);
                    }
                }
            }
        }
    };

    collect_parts(stress_jobs);
    if (!want_all) collect_parts(strain_jobs);
    // 파트를 골랐는데(패턴) 맞는 파트가 하나도 없으면 빈 목록 = 전부로 분석한다 — 말없이 넘어가지 않게 한 줄 남긴다
    if (!want_all && requested_parts.empty() && callback)
        callback("  [parts] 요청한 파트 패턴에 맞는 파트가 없어 전 파트를 분석합니다");

    // Single-pass: Von Mises + Principal stress + Eff. plastic strain + Principal strain
    if (callback) {
        std::string desc;
        if (do_stress && do_strain) desc = "stress + strain";
        else if (do_stress) desc = "stress";
        else desc = "strain";
        callback("  Single-pass solid analysis: " + desc + " (" + std::to_string(all_states.size()) + " states)...");
    }

    SinglePassAnalyzer sp_analyzer(reader);
    AnalysisConfig sp_config;
    sp_config.analyze_stress = do_stress;
    sp_config.analyze_strain = do_strain;
    sp_config.part_ids = want_all ? std::vector<int32_t>{} : requested_parts;
    // 핫스팟 군집: 요소별 전 시간 최대 배열이 필요하므로 켤 때만 2차 패스가 돈다
    sp_config.hotspot_enabled       = config.hotspot_enabled;
    sp_config.hotspot_top_percent   = config.hotspot_top_percent;
    sp_config.hotspot_distance_factor = config.hotspot_distance_factor;
    sp_config.hotspot_min_elements  = config.hotspot_min_elements;
    sp_config.hotspot_max_clusters  = config.hotspot_max_clusters;
    sp_config.hotspot_criteria      = config.hotspot_criteria;

    auto sp_result = sp_analyzer.analyzeWithStates(sp_config, all_states,
        [&callback](size_t current, size_t total, const std::string&) {
            if (callback && (current % 20 == 0 || current == total)) {
                callback("    Solid analysis: state " + std::to_string(current) + "/" + std::to_string(total));
            }
        });

    // 침식(요소 삭제)이 있었다면 그 사실을 남긴다 — 삭제 요소는 응력·변형률 워드가
    // 0 으로 실려 통계에서 제외했다. 사유 없이 요소 수가 줄면 사람이 알 길이 없다.
    {
        const auto& ero = sp_analyzer.erosionSummary();
        if (ero.max_deleted_solids > 0) {
            result.metadata.erosion_max_deleted_solids = ero.max_deleted_solids;
            result.metadata.erosion_first_time = ero.first_time;
            result.metadata.erosion_first_state = static_cast<int32_t>(ero.first_state);
        }
        if (ero.max_deleted_solids > 0 && callback) {
            callback("  침식: 상태 " + std::to_string(ero.first_state + 1) +
                     " (t=" + std::to_string(ero.first_time) + ") 부터 solid 최대 " +
                     std::to_string(ero.max_deleted_solids) +
                     "개 삭제 — 파트·표면 통계에서 제외");
        }
    }

    // Move stress results (Von Mises + principal stress + tensors)
    if (do_stress) {
        result.stress_history = std::move(sp_result.stress_history);
        result.max_principal_history = std::move(sp_result.max_principal_history);
        result.min_principal_history = std::move(sp_result.min_principal_history);
        result.peak_element_tensors = std::move(sp_result.peak_element_tensors);

        if (callback) {
            callback("  Stress: " + std::to_string(result.stress_history.size()) + " parts, " +
                     "Principal: " + std::to_string(result.max_principal_history.size()) + " parts, " +
                     "Tensors: " + std::to_string(result.peak_element_tensors.size()) + " elements");
        }
    }

    // ── 핫스팟 군집 ──
    // 요소별 전 시간 최대 배열은 SinglePassAnalyzer 가 2차 패스로 채웠다.
    // 도심은 초기 형상 기준(계획서 §5) — 설계 도면과 대조하기 위함.
    if (config.hotspot_enabled) {
        const auto& all_ex = sp_analyzer.allElementExtremes();
        if (all_ex.empty()) {
            if (callback) callback("  Hotspot: 요소별 극값 배열이 비어 건너뜀");
        } else {
            // 메시는 핫스팟이 켜졌을 때만 읽는다 — 기존 경로에 비용을 더하지 않는다
            auto hs_mesh = reader.read_mesh();

            std::map<int32_t, std::string> pnames;
            for (const auto* parts : {&hs_mesh.solid_parts, &hs_mesh.thick_shell_parts, &hs_mesh.shell_parts}) {
                for (int32_t pid : *parts) {
                    if (!pnames.count(pid)) pnames[pid] = "Part_" + std::to_string(pid);
                }
            }

            // 기준 × 요소 종류마다 한 번씩 — 결과 배열에 파트×기준 항목이 쌓인다.
            // 순서: 설정에 적힌 기준 순서, 그 안에서 솔리드 → 두꺼운 셸 → 셸.
            // 셸이 없는 덱은 솔리드 항목만 나오므로 기존 출력과 같다.
            result.hotspot_clusters.clear();
            for (HotspotCriterion crit :
                 SinglePassAnalyzer::resolveHotspotCriteria(config.hotspot_criteria, /*warn=*/false)) {
                for (HotspotElementKind kind : {HotspotElementKind::Solid,
                                                HotspotElementKind::ThickShell,
                                                HotspotElementKind::Shell}) {
                    const ElementExtremes& ex = sp_analyzer.elementExtremes(kind, crit);
                    if (ex.value.empty()) continue;

                    HotspotClusterConfig hc;
                    hc.enabled = true;
                    hc.criterion = crit;
                    hc.top_percent = config.hotspot_top_percent;
                    hc.distance_factor = config.hotspot_distance_factor;
                    hc.min_cluster_elements = config.hotspot_min_elements;
                    hc.max_clusters_per_part = config.hotspot_max_clusters;

                    auto part = computeHotspotClusters(
                        hs_mesh, kind, ex,
                        (kind == HotspotElementKind::Shell) ? sp_analyzer.shellThickness()
                                                            : std::vector<double>{},
                        sp_analyzer.layerScheme(), pnames, hc,
                        sp_analyzer.plasticWorkDensity(kind),
                        sp_analyzer.plasticStrainMax(kind));
                    // 분석 작업의 parts — 요청한 파트의 군집만 남긴다(이력과 같은 목록, 비었으면 전부)
                    if (!want_all && !requested_parts.empty()) {
                        part.erase(std::remove_if(part.begin(), part.end(), [&](const PartHotspotResult& r) {
                            return std::find(requested_parts.begin(), requested_parts.end(), r.part_id) ==
                                   requested_parts.end();
                        }), part.end());
                    }

                    // ── 2패스: max_t(mean_e) ────────────────────────────
                    // 기본 stress_mean 은 mean_e(max_t) 라 서로 다른 시각의 피크를
                    // 합성한다(항상 과대평가). 같은 시각에 실제로 걸린 하중을
                    // 알려면 덩어리가 확정된 뒤 상태를 한 번 더 훑어야 한다.
                    if (config.hotspot_time_aggregate != "elemmax_then_mean") {
                        std::vector<std::pair<std::vector<size_t>, std::vector<double>>> mem;
                        std::vector<std::pair<size_t, size_t>> where;  // (파트 idx, 덩어리 idx)
                        for (size_t pi = 0; pi < part.size(); ++pi) {
                            for (size_t ci = 0; ci < part[pi].clusters.size(); ++ci) {
                                const auto& c = part[pi].clusters[ci];
                                if (c.member_idx.empty()) continue;
                                mem.emplace_back(c.member_idx, c.member_vol);
                                where.emplace_back(pi, ci);
                            }
                        }
                        if (!mem.empty()) {
                            std::vector<double> vals, times;
                            sp_analyzer.clusterTimeAggregate(all_states, kind, crit,
                                                             mem, vals, times);
                            for (size_t m = 0; m < where.size(); ++m) {
                                auto& c = part[where[m].first].clusters[where[m].second];
                                if (std::isfinite(vals[m])) {
                                    c.mean_timemax_available = true;
                                    c.mean_timemax = vals[m];
                                    c.mean_timemax_time = times[m];
                                }
                            }
                        }
                    }
                    // 멤버 목록은 2패스용 부산물이라 결과에 남기지 않는다 (크기)
                    for (auto& pr : part)
                        for (auto& c : pr.clusters) {
                            c.member_idx.clear(); c.member_idx.shrink_to_fit();
                            c.member_vol.clear(); c.member_vol.shrink_to_fit();
                        }

                    result.hotspot_clusters.insert(result.hotspot_clusters.end(),
                                                   std::make_move_iterator(part.begin()),
                                                   std::make_move_iterator(part.end()));
                }
            }

            if (callback) {
                size_t nc = 0;
                for (const auto& r : result.hotspot_clusters) nc += r.clusters.size();
                callback("  Hotspot: " + std::to_string(result.hotspot_clusters.size()) +
                         " part-criterion entries, " + std::to_string(nc) + " clusters");
            }
        }
    }

    // Move strain results (eff. plastic + principal strain)
    if (do_strain) {
        result.strain_history = std::move(sp_result.strain_history);
        result.vm_strain_history = std::move(sp_result.vm_strain_history);
        result.max_principal_strain_history = std::move(sp_result.max_principal_strain_history);
        result.min_principal_strain_history = std::move(sp_result.min_principal_strain_history);

        if (callback) {
            callback("  Strain: " + std::to_string(result.strain_history.size()) + " parts");
        }
    }
}

void UnifiedAnalyzer::processMotionJobs(
    D3plotReader& reader,
    const std::vector<AnalysisJob>& jobs,
    const std::vector<data::StateData>& all_states,
    ExtendedAnalysisResult& result,
    UnifiedProgressCallback callback
) {
    // Collect all part IDs (empty means all, or use part_pattern)
    std::vector<int32_t> all_parts;
    bool want_all = false;
    for (const auto& job : jobs) {
        if (job.part_ids.empty() && job.part_pattern.empty()) {
            want_all = true;
            all_parts.clear();
            break;
        }
        // Add explicit part IDs
        for (int32_t pid : job.part_ids) {
            if (std::find(all_parts.begin(), all_parts.end(), pid) == all_parts.end()) {
                all_parts.push_back(pid);
            }
        }
        // Add parts matching pattern
        if (!job.part_pattern.empty()) {
            auto pattern_parts = UnifiedConfigParser::filterPartsByPattern(reader, job.part_pattern);
            for (int32_t pid : pattern_parts) {
                if (std::find(all_parts.begin(), all_parts.end(), pid) == all_parts.end()) {
                    all_parts.push_back(pid);
                }
            }
        }
    }

    // Use MotionAnalyzer
    MotionAnalyzer analyzer(reader);
    if (!want_all) {
        analyzer.setParts(all_parts);
    }

    if (!analyzer.initialize()) {
        if (callback) callback("  Motion: Failed to initialize - " + analyzer.getLastError());
        return;
    }

    // Process each state
    for (size_t i = 0; i < all_states.size(); ++i) {
        analyzer.processState(all_states[i]);

        if (callback && (i == 0 || i == all_states.size() - 1 || (i + 1) % 20 == 0)) {
            callback("    Motion: state " + std::to_string(i + 1) + "/" + std::to_string(all_states.size()));
        }
    }

    // Get results
    result.motion_analysis = analyzer.getResults();
}

void UnifiedAnalyzer::processSurfaceStressJobs(
    D3plotReader& reader,
    const std::vector<AnalysisJob>& jobs,
    const std::vector<data::StateData>& all_states,
    ExtendedAnalysisResult& result,
    UnifiedProgressCallback callback
) {
    // 표면 응력/변형률은 **솔리드** 요소의 외피에서 뽑는다. 솔리드가 없는
    // 모델(순수 셸)에서는 solid_data 가 비어 있어 전 항목이 0 으로 나가고,
    // 보고서에서는 '응력 0' 으로 읽힌다. 사유를 남기고 산출물을 만들지 않는다.
    if (all_states.empty() || all_states.front().solid_data.empty()) {
        if (callback) {
            callback("  Surface stress: 솔리드 요소 데이터 없음 (순수 셸 모델로 보임) — "
                     "표면 분석은 솔리드 외피 기준이라 건너뜁니다");
        }
        return;
    }

    // Use SurfaceExtractor to get exterior surfaces
    SurfaceExtractor extractor(reader);
    if (!extractor.initialize()) {
        if (callback) callback("  Surface stress: Failed to initialize extractor - " + extractor.getLastError());
        return;
    }

    // Use SurfaceStressAnalyzer for stress calculation
    SurfaceStressAnalyzer surf_analyzer(reader);

    for (const auto& job : jobs) {
        if (callback) callback("  Surface stress: " + job.name);

        // Collect part IDs (empty means all, or use part_pattern)
        std::vector<int32_t> target_parts = job.part_ids;
        if (!job.part_pattern.empty()) {
            auto pattern_parts = UnifiedConfigParser::filterPartsByPattern(reader, job.part_pattern);
            for (int32_t pid : pattern_parts) {
                if (std::find(target_parts.begin(), target_parts.end(), pid) == target_parts.end()) {
                    target_parts.push_back(pid);
                }
            }
            // 🔴 패턴이 아무 파트도 못 잡으면 target_parts 가 비고, 빈 목록은
            //    아래에서 '전체 모델' 로 번진다 — 'PCB 하면' 이라는 이름표를 달고
            //    모델 전체의 -Z 면이 나간다. 사유를 남기고 산출물을 만들지 않는다.
            if (target_parts.empty()) {
                if (callback) {
                    callback("  Surface stress [" + job.name + "]: 이름 패턴 '" +
                             job.part_pattern + "' 에 맞는 파트 0개 — 전체 모델로 번지지 "
                             "않도록 건너뜁니다");
                }
                continue;
            }
        }

        // Extract faces for this surface
        // 솔리드 외피만 — extractExteriorSurfaces 는 셸 면도 돌려주는데, 셸 면의
        // element_id 는 셸 배열 순번이라 solid_data 로 읽으면 남의 응력이 나온다.
        SurfaceExtractionResult extraction = extractor.extractSolidExteriorSurfaces(target_parts);
        if (extraction.faces.empty()) {
            if (callback) {
                callback("  Surface stress [" + job.name + "]: 대상 파트에 솔리드 외피 면이 없음 "
                         "(셸 파트는 솔리드 응력 배열이 없어 표면 응력 대상이 아님) — 건너뜀");
            }
            continue;
        }

        // Filter by direction
        auto filtered = SurfaceExtractor::filterByDirection(extraction.faces, job.surface.direction, job.surface.angle);

        if (filtered.empty()) {
            // 무음 스킵 금지 — 방향/각도가 아무 면도 못 잡았다는 사실을 남긴다.
            if (callback) {
                callback("  Surface stress [" + job.name + "]: 조건에 맞는 면 0개 "
                         "(방향 " + std::to_string(job.surface.direction.x) + "," +
                         std::to_string(job.surface.direction.y) + "," +
                         std::to_string(job.surface.direction.z) + " / 각도 " +
                         std::to_string(job.surface.angle) + "°) — 건너뜀");
            }
            continue;
        }

        SurfaceAnalysisStats stats;
        stats.description = job.name;
        stats.reference_direction = job.surface.direction;
        stats.angle_threshold_degrees = job.surface.angle;
        stats.part_ids = job.part_ids;
        stats.num_faces = static_cast<int32_t>(filtered.size());

        // Process each state using SurfaceStressAnalyzer
        size_t states_with_skip = 0;
        size_t max_skipped = 0;
        size_t states_read = 0;
        for (size_t si = 0; si < all_states.size(); ++si) {
            const auto& state = all_states[si];
            // Use the analyzeState method that takes faces and state
            SurfaceStressStats stress_stats = surf_analyzer.analyzeState(filtered, state);
            if (stress_stats.num_faces_skipped > 0) {
                ++states_with_skip;
                max_skipped = std::max(max_skipped, stress_stats.num_faces_skipped);
            }
            if (stress_stats.num_faces > 0) ++states_read;

            SurfaceTimePointStats tp = SurfaceStressAnalyzer::toTimePoint(stress_stats);
            tp.time = state.time;
            stats.data.push_back(tp);

            if (callback && (si == 0 || si == all_states.size() - 1 || (si + 1) % 20 == 0)) {
                callback("    Surface stress [" + job.name + "]: state " + std::to_string(si + 1) + "/" + std::to_string(all_states.size()));
            }
        }

        // 응력을 못 읽은 면은 0 으로 섞지 않고 뺐다 — 뺀 사실은 남긴다.
        if (states_read == 0) {
            if (callback) {
                callback("  Surface stress [" + job.name + "]: 면 " + std::to_string(filtered.size()) +
                         "개 모두 요소 응력을 읽지 못함 — 결과를 내지 않습니다");
            }
            continue;
        }
        if (states_with_skip > 0 && callback) {
            callback("  Surface stress [" + job.name + "]: 경고 — " + std::to_string(states_with_skip) +
                     "개 상태에서 요소 응력을 못 읽은 면을 집계에서 뺐습니다 (상태당 최대 " +
                     std::to_string(max_skipped) + "/" + std::to_string(filtered.size()) + "면)");
        }

        result.surface_analysis.push_back(stats);
    }
}

void UnifiedAnalyzer::processSurfaceStrainJobs(
    D3plotReader& reader,
    const std::vector<AnalysisJob>& jobs,
    const std::vector<data::StateData>& all_states,
    ExtendedAnalysisResult& result,
    UnifiedProgressCallback callback
) {
    // 표면 응력/변형률은 **솔리드** 요소의 외피에서 뽑는다. 솔리드가 없는
    // 모델(순수 셸)에서는 solid_data 가 비어 있어 전 항목이 0 으로 나가고,
    // 보고서에서는 '응력 0' 으로 읽힌다. 사유를 남기고 산출물을 만들지 않는다.
    if (all_states.empty() || all_states.front().solid_data.empty()) {
        if (callback) {
            callback("  Surface strain: 솔리드 요소 데이터 없음 (순수 셸 모델로 보임) — "
                     "표면 분석은 솔리드 외피 기준이라 건너뜁니다");
        }
        return;
    }

    // Use SurfaceStrainAnalyzer
    SurfaceStrainAnalyzer analyzer(reader);

    // Add all surface specifications
    for (const auto& job : jobs) {
        // Collect part IDs (empty means all, or use part_pattern)
        std::vector<int32_t> target_parts = job.part_ids;
        if (!job.part_pattern.empty()) {
            auto pattern_parts = UnifiedConfigParser::filterPartsByPattern(reader, job.part_pattern);
            for (int32_t pid : pattern_parts) {
                if (std::find(target_parts.begin(), target_parts.end(), pid) == target_parts.end()) {
                    target_parts.push_back(pid);
                }
            }
            // 🔴 패턴 0매치 → 빈 목록 → '전체 모델'. 잡 이름만 남고 대상이 뒤바뀐다.
            if (target_parts.empty()) {
                if (callback) {
                    callback("  Surface strain [" + job.name + "]: 이름 패턴 '" +
                             job.part_pattern + "' 에 맞는 파트 0개 — 전체 모델로 번지지 "
                             "않도록 건너뜁니다");
                }
                continue;
            }
        }
        analyzer.addSurface(job.name, job.surface.direction, job.surface.angle, target_parts);
    }

    if (!analyzer.initialize()) {
        if (callback) callback("  Surface strain: Failed to initialize - " + analyzer.getLastError());
        return;
    }

    // Process each state
    for (size_t i = 0; i < all_states.size(); ++i) {
        analyzer.processState(all_states[i]);

        if (callback && (i == 0 || i == all_states.size() - 1 || (i + 1) % 20 == 0)) {
            callback("    Surface strain: state " + std::to_string(i + 1) + "/" + std::to_string(all_states.size()));
        }
    }

    // Get results
    result.surface_strain_analysis = analyzer.getResults();
}

// ============================================================
// Element Quality Computation Helpers
// ============================================================

namespace {

struct Vec3Q {
    double x = 0, y = 0, z = 0;
    Vec3Q() = default;
    Vec3Q(double a, double b, double c) : x(a), y(b), z(c) {}
    Vec3Q operator-(const Vec3Q& o) const { return {x-o.x, y-o.y, z-o.z}; }
    Vec3Q operator+(const Vec3Q& o) const { return {x+o.x, y+o.y, z+o.z}; }
    Vec3Q operator*(double s) const { return {x*s, y*s, z*s}; }
    double dot(const Vec3Q& o) const { return x*o.x + y*o.y + z*o.z; }
    Vec3Q cross(const Vec3Q& o) const {
        return {y*o.z - z*o.y, z*o.x - x*o.z, x*o.y - y*o.x};
    }
    double mag() const { return std::sqrt(x*x + y*y + z*z); }
};

// Get current position of node (initial + displacement)
Vec3Q getNodePos(const data::Mesh& mesh, const data::StateData& state, size_t node_idx) {
    // 이름과 달리 state.node_displacements 에는 **현재 좌표**가 들어 있다
    // (IU=1). SurfaceExtractor::getNodePosition 은 원래부터 그렇게 읽는다.
    // 여기서는 초기좌표에 더하고 있어서 실제로는 2·X0 + u 위에서 품질 지표를
    // 계산했다 — t=0 에 체적비가 1.0 이 아니라 2³=8 로 나오던 원인이다.
    if (!state.node_displacements.empty() && node_idx * 3 + 2 < state.node_displacements.size()) {
        return {state.node_displacements[node_idx * 3 + 0],
                state.node_displacements[node_idx * 3 + 1],
                state.node_displacements[node_idx * 3 + 2]};
    }
    return {mesh.nodes[node_idx].x, mesh.nodes[node_idx].y, mesh.nodes[node_idx].z};
}

Vec3Q getNodeInitialPos(const data::Mesh& mesh, size_t node_idx) {
    return {mesh.nodes[node_idx].x, mesh.nodes[node_idx].y, mesh.nodes[node_idx].z};
}

// Aspect ratio: max edge length / min edge length
std::pair<double, bool> computeAspectRatio4(const Vec3Q& p0, const Vec3Q& p1, const Vec3Q& p2, const Vec3Q& p3) {
    double edges[4] = {
        (p1 - p0).mag(), (p2 - p1).mag(), (p3 - p2).mag(), (p0 - p3).mag()
    };
    double mn = edges[0], mx = edges[0];
    for (int i = 1; i < 4; ++i) {
        if (edges[i] < mn) mn = edges[i];
        if (edges[i] > mx) mx = edges[i];
    }
    // 상대 임계값 — computeAspectRatio8 과 같은 이유 (붕괴 요소 제외)
    if (mn <= 1e-20 || mn <= mx * 1e-9) return {0.0, false};
    return {mx / mn, true};
}

// Skewness for quad: max deviation of corner angles from 90 degrees / 90
double computeSkewness4(const Vec3Q& p0, const Vec3Q& p1, const Vec3Q& p2, const Vec3Q& p3) {
    auto angle = [](const Vec3Q& a, const Vec3Q& b, const Vec3Q& c) -> double {
        Vec3Q ba = a - b, bc = c - b;
        double d = ba.dot(bc);
        double m = ba.mag() * bc.mag();
        if (m < 1e-20) return 0;
        double cosA = std::max(-1.0, std::min(1.0, d / m));
        return std::acos(cosA) * 180.0 / 3.14159265358979;
    };
    double angles[4] = {
        angle(p3, p0, p1), angle(p0, p1, p2), angle(p1, p2, p3), angle(p2, p3, p0)
    };
    double max_dev = 0;
    for (int i = 0; i < 4; ++i) {
        double dev = std::abs(angles[i] - 90.0) / 90.0;
        if (dev > max_dev) max_dev = dev;
    }
    return max_dev;
}

// Warpage for quad: angle between normals of two triangles
double computeWarpage4(const Vec3Q& p0, const Vec3Q& p1, const Vec3Q& p2, const Vec3Q& p3) {
    Vec3Q n1 = (p1 - p0).cross(p2 - p0);
    Vec3Q n2 = (p2 - p0).cross(p3 - p0);
    double m1 = n1.mag(), m2 = n2.mag();
    if (m1 < 1e-20 || m2 < 1e-20) return 0;
    double cosA = std::max(-1.0, std::min(1.0, n1.dot(n2) / (m1 * m2)));
    return std::acos(cosA) * 180.0 / 3.14159265358979;
}

// Area of quad (sum of two triangle areas)
double computeArea4(const Vec3Q& p0, const Vec3Q& p1, const Vec3Q& p2, const Vec3Q& p3) {
    return 0.5 * ((p1 - p0).cross(p2 - p0).mag() + (p2 - p0).cross(p3 - p0).mag());
}

// 8절점 hex 의 부호 있는 부피 — 등매개 사상의 정의대로 적분한다.
//
//   V = ∫∫∫ det(J) dξ dη dζ   over [-1,1]^3
//
// 🔴 예전에는 5-사면체 분해를 썼는데, 그것은 **면이 평면일 때만 정확**하다.
//    솔버가 쓰는 요소 정의는 3선형 등매개 사상이므로 면이 뒤틀리면 값이 갈린다.
//    실측(MinimumModel.k 의 hex 10,400개를 요소 크기 h 기준으로 섭동):
//
//      섭동 0      요소별 |오차| 0.00%      (초기 정형 메시 — 면이 평면)
//      섭동 0.05h  최대 8.18%,  >5% 가 0.21%
//      섭동 0.10h  최대 16.81%, >5% 가 6.04%
//      섭동 0.20h  최대 36.79%, >5% 가 33.13%
//
//    총합은 오차가 대칭이라 상쇄돼 0.02% 이내지만, 이 함수의 소비처는
//    **요소별** 부피 변화율(volume_change_min/max, worst_volume_change_elem)이다.
//    즉 찌그러진 요소를 잡아내려는 지표가 바로 그 요소에서 최대 37% 틀렸다.
//
// wedge(6고유) / pyramid(5고유) 축퇴에도 그대로 성립한다(해석해 대조 검증).
// **단 tet(4고유) 은 성립하지 않는다** → computeSolidVolume 참고.
double computeHexVolume(const Vec3Q* p) {
    double xyz[8][3];
    for (int i = 0; i < 8; ++i) { xyz[i][0] = p[i].x; xyz[i][1] = p[i].y; xyz[i][2] = p[i].z; }
    return isoparametricHexVolume(xyz);
}

// Scaled Jacobian (Verdict 정의) — 8개 코너에서 모서리 3벡터의 정규화 삼중곱의 최소값.
//
// 정육면체 = +1, 찌그러질수록 0 에 접근, 뒤집히면 음수. 예전에는 체적 부호만
// 보고 ±1 을 넣어서 '뒤집힘 여부' 밖에 못 봤고, 보고서의 `< 0.3` 경고 밴드가
// 구조적으로 절대 발동하지 않았다.
//
// 반환: {scaled_jacobian, 유효 코너 존재 여부}. LS-DYNA 는 tet/wedge 를 노드가
// 겹친 hex8 로 싣기 때문에 길이 0 모서리가 생긴다. 그런 코너는 값이 정의되지
// 않으므로 건너뛰고, 유효 코너가 하나도 없으면 false 를 돌려 '미산출' 로 남긴다
// (1.0 으로 채우면 완벽한 요소로 위장된다).
std::pair<double, bool> computeScaledJacobian8(const Vec3Q* p) {
    // 각 코너에서 오른손 방향이 되도록 고른 인접 노드 3개
    static const int adj[8][3] = {
        {1, 3, 4}, {2, 0, 5}, {3, 1, 6}, {0, 2, 7},
        {7, 5, 0}, {4, 6, 1}, {5, 7, 2}, {6, 4, 3}
    };

    double sj_min = 2.0;
    bool any = false;

    for (int c = 0; c < 8; ++c) {
        const Vec3Q a = p[adj[c][0]] - p[c];
        const Vec3Q b = p[adj[c][1]] - p[c];
        const Vec3Q d = p[adj[c][2]] - p[c];

        const double la = a.mag(), lb = b.mag(), ld = d.mag();
        if (la < 1e-20 || lb < 1e-20 || ld < 1e-20) {
            continue;  // 축퇴 코너 — 정의되지 않음
        }

        const double sj = a.cross(b).dot(d) / (la * lb * ld);
        if (sj < sj_min) sj_min = sj;
        any = true;
    }

    if (!any) return {0.0, false};
    return {sj_min, true};
}

// 고유 절점 수에 맞는 부호 있는 부피.
//
// LS-DYNA 는 tet 을 노드가 겹친 hex8 (a,b,c,d,d,d,d,d) 로 싣는데, 이 패턴에서는
// hex 5-사면체 분해의 다섯 항이 **모두** 0 이 되어 부피가 항상 0 으로 나온다.
// 그 결과 뒤집힘 판정(vol < 0)이 tet 에서는 영원히 걸리지 않았다 —
// tet 메시가 아무리 뒤집혀도 보고서엔 "음수 Jac 0개" 로 찍혔다는 뜻이다.
// 4고유일 때만 직접 사면체 부피를 쓰고, 5/6/8 고유는 기존 분해가 성립한다.
double computeSolidVolume(const Vec3Q* p, const std::vector<int32_t>& nid) {
    int uniq[8];
    int nu = 0;
    for (int i = 0; i < 8; ++i) {
        bool dup = false;
        for (int j = 0; j < nu; ++j) {
            if (nid[uniq[j]] == nid[i]) { dup = true; break; }
        }
        if (!dup && nu < 8) uniq[nu++] = i;
    }
    if (nu == 4) {
        const Vec3Q& a = p[uniq[0]];
        const Vec3Q& b = p[uniq[1]];
        const Vec3Q& c = p[uniq[2]];
        const Vec3Q& d = p[uniq[3]];
        return (b - a).dot((c - a).cross(d - a)) / 6.0;
    }
    return computeHexVolume(p);
}

// Aspect ratio for hex: max edge / min edge (12 edges).
// 반환 {값, 정의됨}. 축퇴(길이 0 모서리)면 정의되지 않는다.
std::pair<double, bool> computeAspectRatio8(const Vec3Q* p) {
    int edges[12][2] = {
        {0,1},{1,2},{2,3},{3,0},
        {4,5},{5,6},{6,7},{7,4},
        {0,4},{1,5},{2,6},{3,7}
    };
    double mn = 1e30, mx = 0;
    for (int i = 0; i < 12; ++i) {
        double len = (p[edges[i][1]] - p[edges[i][0]]).mag();
        if (len < mn) mn = len;
        if (len > mx) mx = len;
    }
    // 길이 0 모서리가 있으면 종횡비는 정의되지 않는다. 예전에는 1e6 을 넣었고
    // 그 값이 peak_aspect_ratio 로 올라가 tet 가 섞인 파트는 전부
    // "AR=1000000, > 10 이므로 crit" 이 됐다. 이제 미정의로 돌려준다.
    // 임계값은 **상대** 로 본다. 절대 1e-20 은 붕괴한 요소(실측 case_shell 에서
    // 최소 모서리가 최대의 1e-16 배)를 못 걸러 AR 이 1.3e16 으로 튀었고,
    // 그 값이 파트 최대를 삼켰다. 비율이 1e9 를 넘으면 수치적으로 붕괴다.
    if (mn <= 1e-20 || mn <= mx * 1e-9) return {0.0, false};
    return {mx / mn, true};
}

} // anonymous namespace

namespace {
/// 요소 연결성의 절점 참조 → 내부 인덱스.
///
/// 🔴 요소 연결성에 든 값은 **사용자 절점 ID 가 아니라 LS-DYNA 내부
///    1-based 인덱스**다. 규격 원문(ls-dyna_database.txt):
///      "the node numbers are the LS-DYNA internal numbers for nodes,
///       these will be the same as the user's numbers if NARBS = 0"
///    GeometryParser 도 IX8 워드를 아무 변환 없이 node_ids 에 담는다.
///    따라서 유일하게 옳은 변환은 `mesh.nodes[nid - 1]` 이다.
///
///    예전에는 real_node_ids 로 역맵을 만들어 조회했는데, 그 배열이 비항등인
///    덱에서 **요소가 통째로 사라진다.** 실측(results/d3plot, NUMNP=29624):
///      · 연결성 값 집합 = 정확히 {1..29624}
///      · real_node_ids 는 인덱스 28293 부터 29625..30955 로 비항등
///      · 역맵 조회 시 요소 1,000 / 44,657 (2.24%) 가 8절점 전부 MISS
///    real_node_ids 가 항등인 덱에서는 두 규약이 같은 답을 내므로
///    테스트가 통과해 버린다 — 그래서 오래 살아남았다.
///
///    이전 주석은 case_shell 덱을 역맵의 근거로 들었으나 오귀인이다.
///    그 덱은 real_node_ids 가 항등(1..3876)이라 두 규약이 동일하다
///    (실측 확인). 당시 버그의 실제 원인은 같은 커밋의 기준상태 변경이다.
///
///    real_node_ids 는 **인덱스를 이미 아는 상태에서 사용자 ID 를 얻는**
///    출력용 표로만 쓴다.
struct NodeIndexResolver {
    const data::Mesh& mesh;

    explicit NodeIndexResolver(const data::Mesh& m) : mesh(m) {}

    int32_t operator()(int32_t node_ref) const {
        const int64_t idx = static_cast<int64_t>(node_ref) - 1;
        if (idx < 0 || static_cast<size_t>(idx) >= mesh.nodes.size()) return -1;
        return static_cast<int32_t>(idx);
    }
};
} // namespace

std::vector<int32_t> UnifiedAnalyzer::resolveSegmentParentElements(
    const data::Mesh& mesh,
    const std::vector<std::array<int32_t, 4>>& segments,
    size_t& unresolved
) {
    unresolved = 0;

    // 연결성 → 내부 인덱스. 규약이 하나뿐이다 (NodeIndexResolver 주석 참고).
    const NodeIndexResolver node_index(mesh);

    // 세그먼트 절점(사용자 ID) → 내부 인덱스. real_node_ids 가 없으면 항등으로 본다.
    std::map<int32_t, int32_t> user2idx;
    for (size_t ni = 0; ni < mesh.real_node_ids.size(); ++ni) {
        user2idx[mesh.real_node_ids[ni]] = static_cast<int32_t>(ni);
    }
    auto seg_index = [&](int32_t user_id) -> int32_t {
        if (!user2idx.empty()) {
            auto it = user2idx.find(user_id);
            return it != user2idx.end() ? it->second : -1;
        }
        return node_index(user_id);
    };

    // 절점 → solid 요소 역인덱스 (연결성은 내부 인덱스)
    // 요소당 **고유** 절점만 넣는다. LS-DYNA 는 사면체를 (a,b,c,d,d,d,d,d),
    // 피라미드를 (n1..n4,n5,n5,n5,n5) 로 적으므로, 중복을 그대로 넣으면 아래
    // hit 이 '공유 절점 수' 가 아니게 되어 절점 1개만 걸친 사면체(5회)가
    // 절점 4개를 공유한 진짜 부모(4회)를 이기고, best_n >= 3 임계도 무력화된다.
    std::map<int32_t, std::vector<int32_t>> node2elem;
    for (size_t ei = 0; ei < mesh.solids.size(); ++ei) {
        std::set<int32_t> uniq;
        for (int32_t node_ref : mesh.solids[ei].node_ids) {
            const int32_t ni = node_index(node_ref);
            if (ni >= 0) uniq.insert(ni);
        }
        for (int32_t ni : uniq) node2elem[ni].push_back(static_cast<int32_t>(ei));
    }

    std::set<int32_t> parents;
    for (const auto& seg : segments) {
        // 세그먼트 절점 3개 이상을 담은 요소 = 부모
        std::map<int32_t, int> hit;
        const bool tria = (seg[3] == seg[2]);
        const int nn = tria ? 3 : 4;
        for (int k = 0; k < nn; ++k) {
            const int32_t ni = seg_index(seg[k]);
            if (ni < 0) continue;
            auto itv = node2elem.find(ni);
            if (itv == node2elem.end()) continue;
            for (int32_t ei : itv->second) hit[ei]++;
        }
        int32_t best = -1;
        int best_n = 0;
        for (const auto& kv : hit) {
            if (kv.second > best_n) { best_n = kv.second; best = kv.first; }
        }
        if (best >= 0 && best_n >= 3) parents.insert(best);
        else ++unresolved;
    }

    return std::vector<int32_t>(parents.begin(), parents.end());
}

namespace {

/// 세트 필드명 → (이력 컨테이너 선택자, 압축측 여부)
struct SetFieldSource {
    const char* name;
    std::vector<PartTimeSeriesStats> AnalysisResult::*member;
    bool compressive;   // true 면 최소값이 worst (σ3/ε3)
};

const SetFieldSource kSetFieldSources[] = {
    {"von_mises",            &AnalysisResult::stress_history,               false},
    {"eff_plastic_strain",   &AnalysisResult::strain_history,               false},
    {"max_principal_stress", &AnalysisResult::max_principal_history,        false},
    {"min_principal_stress", &AnalysisResult::min_principal_history,        true},
    {"vm_strain",            &AnalysisResult::vm_strain_history,            false},
    {"max_principal_strain", &AnalysisResult::max_principal_strain_history, false},
    {"min_principal_strain", &AnalysisResult::min_principal_strain_history, true},
};

}  // namespace

std::vector<int32_t> UnifiedAnalyzer::prepareSetReports(
    D3plotReader& reader,
    const UnifiedConfig& config,
    ExtendedAnalysisResult& result,
    UnifiedProgressCallback callback
) {
    std::vector<int32_t> inject_parts;
    if (config.set_reports.empty()) return inject_parts;

    // 낡은 산출물 정리 — 이번 실행이 만들 세트 폴더를 미리 비운다.
    // (planes/fields 를 줄여 재실행하면 이전 뷰 파일이 남아 최신 보고서에
    //  현재 산출물인 척 실리는 무음 stale 오염이 있었다.)
    {
        namespace fs = std::filesystem;
        for (const auto& sp : config.set_reports) {
            const fs::path set_dir = fs::path(config.output_directory) /
                                     "set_reports" / sanitizeSetName(sp.name);
            std::error_code ec;
            fs::remove_all(set_dir, ec);   // 없으면 no-op, 실패해도 분석은 진행
        }
    }

    // 세트 파일 결정: 명시 > d3plot 옆 자동 탐색
    std::string sets_path = config.sets_file;
    // 세트 파일은 이제 **선택**이다 — set_id/하이라이트를 참조하는 항목만
    // 필요하다. parts/part_patterns 로만 고른 항목은 파일 없이도 동작한다.
    const bool need_file = std::any_of(
        config.set_reports.begin(), config.set_reports.end(),
        [](const SetReportSpec& sp) {
            return sp.set_id > 0 || !sp.highlight_segment_sets.empty();
        });

    parsers::KeywordSetParseResult parsed;
    bool have_file = false;
    if (!sets_path.empty()) {
        parsed = parsers::parseKeywordSetFile(sets_path);
        have_file = parsed.ok;
        if (!parsed.ok && need_file && callback) {
            callback("  Set report: " + parsed.error);
        }
        if (parsed.ok && callback) {
            callback("  Set report: " + sets_path + " 에서 세트 " +
                     std::to_string(parsed.sets.size()) + "개 로드" +
                     (parsed.warnings.empty() ? "" :
                      " (경고 " + std::to_string(parsed.warnings.size()) + "건)"));
            for (const auto& w : parsed.warnings) callback("    [set] " + w);
        }
    } else if (need_file && callback) {
        callback("  Set report: 세트 파일 없음 — set_id/하이라이트 참조 항목은 사유 기록");
    }

    // 메시의 실제 파트 ID 집합
    auto mesh = reader.read_mesh();
    std::set<int32_t> mesh_pids;
    for (int32_t p : mesh.solid_parts) mesh_pids.insert(p);
    for (int32_t p : mesh.shell_parts) mesh_pids.insert(p);
    for (int32_t p : mesh.thick_shell_parts) mesh_pids.insert(p);
    for (int32_t p : mesh.beam_parts) mesh_pids.insert(p);

    std::set<int32_t> inject_set;

    for (const auto& spec : config.set_reports) {
        SetReportResult sr;
        sr.name = spec.name;
        sr.set_type = spec.set_type;
        sr.set_id = spec.set_id;

        // ---- 파트 후보 수집: 세트 파일 + 직접 ID + 이름 패턴의 **합집합** ----
        std::vector<int32_t> candidates;
        auto add_candidate = [&](int32_t pid) {
            if (std::find(candidates.begin(), candidates.end(), pid) == candidates.end()) {
                candidates.push_back(pid);
            }
        };

        bool node_or_segment_ref = false;

        if (spec.set_id > 0) {
            parsers::KeywordSet::Kind kind;
            if (!parsers::setKindFromString(spec.set_type, kind)) {
                sr.notes.push_back("알 수 없는 set_type '" + spec.set_type +
                                   "' (part/node/segment 중 하나)");
            } else if (!have_file) {
                sr.notes.push_back("세트 파일이 없어 *SET_" +
                                   std::string(parsers::setKindName(kind)) + " " +
                                   std::to_string(spec.set_id) + " 을 해석하지 못함");
            } else {
                const auto* set = parsed.find(kind, spec.set_id);
                if (!set) {
                    sr.notes.push_back("*SET_" + std::string(parsers::setKindName(kind)) +
                                       " " + std::to_string(spec.set_id) +
                                       " 이 세트 파일에 없음");
                } else {
                    sr.title = set->title;
                    if (kind == parsers::KeywordSet::Kind::PART) {
                        for (int32_t pid : set->ids) add_candidate(pid);
                    } else if (kind == parsers::KeywordSet::Kind::NODE) {
                        // 절점 실 ID → 내부 인덱스 (real_node_ids 있으면 매핑)
                        sr.num_nodes = set->ids.size();
                        sr.metric_source = "nodes";
                        node_or_segment_ref = true;
                        std::map<int32_t, int32_t> nid2idx;
                        for (size_t ni = 0; ni < mesh.real_node_ids.size(); ++ni) {
                            nid2idx[mesh.real_node_ids[ni]] = (int32_t)ni;
                        }
                        size_t miss = 0;
                        for (int32_t nid : set->ids) {
                            int32_t idx = -1;
                            if (!nid2idx.empty()) {
                                auto itn = nid2idx.find(nid);
                                if (itn != nid2idx.end()) idx = itn->second;
                            } else if (nid >= 1 && (size_t)nid <= mesh.nodes.size()) {
                                idx = nid - 1;
                            }
                            if (idx >= 0) sr.resolved_node_idx.push_back(idx);
                            else ++miss;
                        }
                        if (miss) {
                            sr.notes.push_back("메시에 없는 절점 " + std::to_string(miss) +
                                               "개는 제외하고 진행");
                        }
                        if (sr.resolved_node_idx.empty()) {
                            sr.notes.push_back("세트의 절점이 메시에 하나도 없음 — 지표 미산출");
                        }
                    } else {
                        // 세그먼트 → 부모 solid 요소 해석. 지표는 부모 요소의
                        // σ/ε 직접 스윕으로, 뷰는 부모 파트 + 자기 하이라이트로.
                        sr.num_segments = set->segments.size();
                        sr.metric_source = "segments";
                        node_or_segment_ref = true;

                        std::vector<std::array<int32_t, 4>> segs;
                        segs.reserve(set->segments.size());
                        for (const auto& seg : set->segments) {
                            segs.push_back({seg.n[0], seg.n[1], seg.n[2], seg.n[3]});
                        }
                        size_t unresolved = 0;
                        sr.parent_elem_idx =
                            resolveSegmentParentElements(mesh, segs, unresolved);
                        if (unresolved) {
                            sr.notes.push_back("부모 solid 요소를 못 찾은 세그먼트 " +
                                               std::to_string(unresolved) +
                                               "개 (셸 면이거나 절점 미존재) — 제외");
                        }
                        if (sr.parent_elem_idx.empty()) {
                            sr.notes.push_back("부모 요소가 하나도 없음 — 지표 미산출");
                        } else {
                            // 뷰: 부모 요소들의 파트 + 자기 세그먼트 하이라이트
                            for (int32_t ei : sr.parent_elem_idx) {
                                if ((size_t)ei < mesh.solid_parts.size()) {
                                    add_candidate(mesh.solid_parts[ei]);
                                }
                            }
                            SetReportResult::HighlightSet self;
                            self.sid = spec.set_id;
                            self.title = set->title;
                            for (const auto& seg : set->segments) {
                                self.segments.push_back({seg.n[0], seg.n[1],
                                                         seg.n[2], seg.n[3]});
                            }
                            sr.highlights.push_back(std::move(self));
                        }
                    }
                }
            }
        }

        for (int32_t pid : spec.part_ids) add_candidate(pid);

        // 이름 패턴 (글롭). 정확한 파트 이름도 패턴으로 그대로 동작한다.
        for (const auto& pat : spec.part_patterns) {
            auto matched = UnifiedConfigParser::filterPartsByPattern(reader, pat);
            if (matched.empty()) {
                sr.notes.push_back("이름 패턴 '" + pat + "' 에 맞는 파트 없음");
            }
            for (int32_t pid : matched) add_candidate(pid);
        }

        if (candidates.empty() && !node_or_segment_ref &&
            spec.highlight_segment_sets.empty()) {
            sr.notes.push_back("파트 선택이 비어 있음 — set_id / parts / part_patterns "
                               "중 하나는 필요");
        }

        for (int32_t pid : candidates) {
            if (mesh_pids.count(pid)) {
                sr.resolved_parts.push_back(pid);
                inject_set.insert(pid);
            } else {
                sr.missing_parts.push_back(pid);
            }
        }
        if (!sr.missing_parts.empty()) {
            sr.notes.push_back("메시에 없는 파트 " +
                               std::to_string(sr.missing_parts.size()) +
                               "개는 제외하고 진행");
        }
        if (!candidates.empty() && sr.resolved_parts.empty()) {
            sr.notes.push_back("선택된 파트가 메시에 하나도 없음 — 지표 미산출");
        }

        // ---- 연동 세그먼트 셋 해석 (렌더 하이라이트 + 영역 최대값) ----
        for (int32_t hsid : spec.highlight_segment_sets) {
            if (!have_file) {
                sr.notes.push_back("하이라이트 세그먼트 셋 " + std::to_string(hsid) +
                                   " — 세트 파일이 없어 해석 불가");
                continue;
            }
            const auto* hs = parsed.find(parsers::KeywordSet::Kind::SEGMENT, hsid);
            if (!hs) {
                sr.notes.push_back("하이라이트용 *SET_SEGMENT " + std::to_string(hsid) +
                                   " 이 세트 파일에 없음");
                continue;
            }
            SetReportResult::HighlightSet h;
            h.sid = hsid;
            h.title = hs->title;
            for (const auto& seg : hs->segments) {
                h.segments.push_back({seg.n[0], seg.n[1], seg.n[2], seg.n[3]});
            }
            if (h.segments.empty()) {
                sr.notes.push_back("*SET_SEGMENT " + std::to_string(hsid) +
                                   " 이 비어 있음 — 하이라이트 생략");
                continue;
            }
            sr.highlights.push_back(std::move(h));
        }

        result.set_report_results.push_back(std::move(sr));
    }

    inject_parts.assign(inject_set.begin(), inject_set.end());
    return inject_parts;
}

void UnifiedAnalyzer::finalizeSetReports(
    const UnifiedConfig& config,
    ExtendedAnalysisResult& result,
    UnifiedProgressCallback callback
) {
    for (size_t si = 0; si < result.set_report_results.size(); ++si) {
        auto& sr = result.set_report_results[si];
        if (sr.metric_source != "parts") continue; // node/segment 는 직접 스윕이 채운다
        if (sr.resolved_parts.empty()) continue;   // 사유는 이미 notes 에

        const auto& spec = (si < config.set_reports.size())
                           ? config.set_reports[si]
                           : SetReportSpec{};

        // 요청 필드 (비우면 전부)
        std::vector<std::string> want = spec.fields;
        if (want.empty()) {
            for (const auto& src : kSetFieldSources) want.push_back(src.name);
        }

        for (const auto& fname : want) {
            const SetFieldSource* src = nullptr;
            for (const auto& c : kSetFieldSources) {
                if (fname == c.name) { src = &c; break; }
            }

            SetFieldResult fr;
            fr.field = fname;
            if (!src) {
                fr.note = "알 수 없는 필드";
                sr.fields.push_back(std::move(fr));
                continue;
            }

            // 멤버 파트의 이력 수집
            const auto& hist = result.*(src->member);
            std::vector<const PartTimeSeriesStats*> members;
            for (const auto& h : hist) {
                if (std::find(sr.resolved_parts.begin(), sr.resolved_parts.end(),
                              h.part_id) != sr.resolved_parts.end()) {
                    members.push_back(&h);
                }
            }
            if (members.empty()) {
                fr.note = "이 덱에서 미계측 (이력 없음)";
                sr.fields.push_back(std::move(fr));
                continue;
            }

            const size_t n_state = members.front()->data.size();
            fr.times.reserve(n_state);
            fr.values.reserve(n_state);

            const bool comp = src->compressive;
            double best = comp ? std::numeric_limits<double>::max()
                               : -std::numeric_limits<double>::max();

            for (size_t t = 0; t < n_state; ++t) {
                double v = comp ? std::numeric_limits<double>::max()
                                : -std::numeric_limits<double>::max();
                int32_t elem = 0, part = 0;
                double time = 0.0;
                for (const auto* m : members) {
                    if (t >= m->data.size()) continue;
                    const auto& tp = m->data[t];
                    time = tp.time;
                    // 압축 필드는 min_value 가 worst, 아니면 max_value
                    const double cand = comp ? tp.min_value : tp.max_value;
                    const int32_t cand_elem = comp ? tp.min_element_id : tp.max_element_id;
                    if ((comp && cand < v) || (!comp && cand > v)) {
                        v = cand;
                        elem = cand_elem;
                        part = m->part_id;
                    }
                }
                fr.times.push_back(time);
                fr.values.push_back(v);
                if ((comp && v < best) || (!comp && v > best)) {
                    best = v;
                    fr.peak = v;
                    fr.peak_time = time;
                    fr.peak_state = static_cast<int32_t>(t);
                    fr.peak_element_id = elem;
                    fr.peak_part_id = part;
                }
            }
            fr.measured = true;
            sr.fields.push_back(std::move(fr));
        }

        if (callback) {
            std::string line = "  Set report [" + sr.name + "]: 파트 " +
                               std::to_string(sr.resolved_parts.size()) + "개";
            for (const auto& f : sr.fields) {
                if (f.measured && f.field == "von_mises") {
                    line += ", σ_vm 피크 " + std::to_string(f.peak) +
                            " @ t=" + std::to_string(f.peak_time);
                }
            }
            callback(line);
        }
    }
}

void UnifiedAnalyzer::computeDirectSetMetrics(
    D3plotReader& reader,
    const std::vector<data::StateData>& all_states,
    ExtendedAnalysisResult& result,
    UnifiedProgressCallback callback
) {
    // node/segment 세트의 지표를 상태 직접 스윕으로 채운다.
    // 파트 이력 집계(finalize)를 쓰면 '파트 전체 최대' 가 세트 값으로
    // 위장되므로 여기서 정확한 대상(세트 절점/부모 요소)만 본다.
    bool need = false;
    for (const auto& sr : result.set_report_results) {
        if ((sr.metric_source == "nodes" && !sr.resolved_node_idx.empty()) ||
            (sr.metric_source == "segments" && !sr.parent_elem_idx.empty())) {
            need = true;
            break;
        }
    }
    if (!need || all_states.empty()) return;

    auto mesh = reader.read_mesh();
    const auto& cd = reader.get_control_data();
    const int nv3d = cd.NV3D;
    const data::SolidIpLayout solid_ip = data::SolidIpLayout::from(cd);
    const size_t n_state = all_states.size();

    for (auto& sr : result.set_report_results) {
        // ---- node 세트: 절점 운동 (변위/속도/가속도 크기의 세트 최대) ----
        if (sr.metric_source == "nodes" && !sr.resolved_node_idx.empty()) {
            struct NF { const char* name; bool available; };
            SetFieldResult f_disp, f_vel, f_acc;
            f_disp.field = "disp_mag";
            f_vel.field = "vel_mag";
            f_acc.field = "acc_mag";

            const bool has_v = !all_states.front().node_velocities.empty();
            const bool has_a = !all_states.front().node_accelerations.empty();
            // 침식 덱 — 그 상태에서 산 요소에 하나도 속하지 않는 절점(지운 요소에만 속해 떨어져 나간 절점)은 뺀다.
            // 그 좌표 · 속도는 발산해도 유한값일 수 있다(erode7 ~1e21) — NaN 만 거르면 세트 피크를 차지한다.
            data::LiveNodes live(mesh);

            for (size_t t = 0; t < n_state; ++t) {
                const auto& st = all_states[t];
                const std::vector<char>* alive = live.forState(st);
                double dmax = -1.0, vmax = -1.0, amax = -1.0;
                int32_t d_id = 0, v_id = 0, a_id = 0;
                for (int32_t ni : sr.resolved_node_idx) {
                    if (alive && (size_t)ni < alive->size() && !(*alive)[(size_t)ni]) continue;
                    const double dm = data::nodeDisplacementMagnitude(mesh, st, (size_t)ni);
                    if (dm > dmax) {
                        dmax = dm;
                        d_id = ((size_t)ni < mesh.nodes.size()) ? mesh.nodes[ni].id : ni + 1;
                    }
                    const size_t b = (size_t)ni * 3;
                    if (has_v && b + 2 < st.node_velocities.size()) {
                        const double vx = st.node_velocities[b], vy = st.node_velocities[b+1],
                                     vz = st.node_velocities[b+2];
                        const double vm = std::sqrt(vx*vx + vy*vy + vz*vz);
                        if (vm > vmax) {
                            vmax = vm;
                            v_id = ((size_t)ni < mesh.nodes.size()) ? mesh.nodes[ni].id : ni + 1;
                        }
                    }
                    if (has_a && b + 2 < st.node_accelerations.size()) {
                        const double ax = st.node_accelerations[b], ay = st.node_accelerations[b+1],
                                     az = st.node_accelerations[b+2];
                        const double am = std::sqrt(ax*ax + ay*ay + az*az);
                        if (am > amax) {
                            amax = am;
                            a_id = ((size_t)ni < mesh.nodes.size()) ? mesh.nodes[ni].id : ni + 1;
                        }
                    }
                }
                auto push = [&](SetFieldResult& f, double v, int32_t id, bool avail) {
                    if (!avail) return;
                    f.times.push_back(st.time);
                    f.values.push_back(v);
                    if (!f.measured || v > f.peak) {
                        f.peak = v;
                        f.peak_time = st.time;
                        f.peak_state = (int32_t)t;
                        f.peak_element_id = id;   // 절점 ID (필드명이 말해준다)
                    }
                    f.measured = true;
                };
                // 세트 절점이 전부 NaN(지운 요소에만 속한 절점)인 상태는 값이 없다 — 초기값 −1 을 찍지 않는다
                push(f_disp, dmax, d_id, dmax >= 0.0);
                push(f_vel, vmax, v_id, has_v && vmax >= 0.0);
                push(f_acc, amax, a_id, has_a && amax >= 0.0);
            }
            if (!has_v) f_vel.note = "속도 미기록 (IV=0)";
            if (!has_a) f_acc.note = "가속도 미기록 (IA=0)";
            sr.fields.push_back(std::move(f_disp));
            sr.fields.push_back(std::move(f_vel));
            sr.fields.push_back(std::move(f_acc));
            if (callback) {
                callback("  Set report [" + sr.name + "]: 절점 " +
                         std::to_string(sr.resolved_node_idx.size()) +
                         "개, 변위 피크 " + std::to_string(sr.fields[sr.fields.size()-3].peak));
            }
        }

        // ---- segment 세트: 부모 요소 σ_vm / 유효소성변형률 ----
        if (sr.metric_source == "segments" && !sr.parent_elem_idx.empty() && nv3d >= 7) {
            SetFieldResult f_vm, f_eps;
            f_vm.field = "von_mises";
            f_eps.field = "eff_plastic_strain";

            for (size_t t = 0; t < n_state; ++t) {
                const auto& st = all_states[t];
                if (st.solid_data.empty()) continue;
                double smax = -1.0, emax = -1.0;
                int32_t s_id = 0, e_id = 0;
                // 피크를 낸 요소의 **인덱스**도 들고 간다 — 파트를 매기려면 실 ID 가
                // 아니라 인덱스가 필요하다 (mesh.solid_parts 는 인덱스로 찾는다).
                int32_t s_idx = -1, e_idx = -1;
                // 지운 부모(상태별 삭제 목록 — 1부터 순번)는 거른다. 워드가 0 이라 부모가 다 지워진 상태가 0 으로,
                // ε_p 워드가 음수인 덱에서는 지운 부모의 0 이 최대로 나왔다. 다 지워졌으면 아래에서 그 상태를 건너뛴다.
                const std::unordered_set<int32_t> dead(st.deleted_solids.begin(), st.deleted_solids.end());
                for (int32_t ei : sr.parent_elem_idx) {
                    if (dead.count(ei + 1)) continue;
                    const size_t base = (size_t)ei * nv3d;
                    // 적분점 여덟 자리 덱은 요소 블록 전체가 있어야 자리를 고를 수 있다
                    const size_t need_words = solid_ip.nip > 1 ? (size_t)nv3d : 7;
                    if (base + need_words > st.solid_data.size()) continue;
                    // 요소 값 = 값이 실린 적분점 가운데 최대 — 파트 이력의 Max 와 같은 정의다.
                    // 첫 자리만 읽으면 여덟 자리 덱에서 파트의 요소를 다 덮는 세트가 그 파트의
                    // 이력보다 낮게 나온다. 한 자리 덱은 자리 0 하나라 종전과 같은 식이다.
                    const double* blk = st.solid_data.data() + base;
                    const data::SolidIpSet ips = data::solidIps(blk, solid_ip);
                    double vm = 0.0, ep = 0.0;
                    for (int k = 0; k < ips.n; ++k) {
                        const double* p = blk + (size_t)ips.ip[k] * solid_ip.stride;
                        const StressTensor sig(p[0], p[1], p[2], p[3], p[4], p[5]);
                        const double vm_k = sig.vonMises();
                        if (k == 0 || vm_k > vm) vm = vm_k;
                        if (k == 0 || p[6] > ep) ep = p[6];
                    }
                    const int32_t rid = ((size_t)ei < mesh.solids.size())
                                        ? mesh.solids[ei].id : ei + 1;
                    // 첫 부모의 값에서 시작한다 — 초기값 −1 에서 시작하면 ε_p 워드가 전부 −1 보다 작은 상태에 −1 이 나갔다
                    if (s_idx < 0 || vm > smax) { smax = vm; s_id = rid; s_idx = ei; }
                    if (e_idx < 0 || ep > emax) { emax = ep; e_id = rid; e_idx = ei; }
                }
                if (s_idx < 0) continue;
                // 세그먼트 세트는 부모 solid 요소를 훑는다. 그 요소가 어느 파트인지는
                // 알 수 있는데 종전에는 채우지 않아 **peak_part_id 가 0 으로 남았다**
                // (파트 ID 는 1부터라 0 은 존재하지 않는 파트다 — 화면에 "0" 으로 찍혀
                // 실제 파트처럼 읽혔다). 2026-10-18 pykoocae-53 이 MCP e2e 에서 지적.
                auto push = [&](SetFieldResult& f, double v, int32_t id, int32_t idx) {
                    f.times.push_back(st.time);
                    f.values.push_back(v);
                    if (!f.measured || v > f.peak) {
                        f.peak = v;
                        f.peak_time = st.time;
                        f.peak_state = (int32_t)t;
                        f.peak_element_id = id;
                        f.peak_part_id = (idx >= 0 && (size_t)idx < mesh.solid_parts.size())
                                         ? mesh.solid_parts[idx] : 0;
                    }
                    f.measured = true;
                };
                push(f_vm, smax, s_id, s_idx);
                push(f_eps, emax, e_id, e_idx);
            }
            if (!f_vm.measured) f_vm.note = "solid 결과 없음";
            if (!f_eps.measured) f_eps.note = "solid 결과 없음";
            sr.fields.push_back(std::move(f_vm));
            sr.fields.push_back(std::move(f_eps));
            if (callback) {
                callback("  Set report [" + sr.name + "]: 세그먼트 부모 요소 " +
                         std::to_string(sr.parent_elem_idx.size()) +
                         "개, σ_vm 피크 " +
                         std::to_string(sr.fields[sr.fields.size()-2].peak));
            }
        }
    }
}

void UnifiedAnalyzer::processBeamJobs(
    D3plotReader& reader,
    const std::vector<AnalysisJob>& jobs,
    const std::vector<data::StateData>& all_states,
    ExtendedAnalysisResult& result,
    UnifiedProgressCallback callback
) {
    BeamAnalyzer analyzer(reader);
    if (!analyzer.initialize()) {
        // 무음 스킵 금지 — 왜 산출물이 없는지 남긴다.
        if (callback) callback("  Beam force: " + analyzer.getLastError() + " — 건너뜁니다");
        return;
    }

    for (const auto& job : jobs) {
        std::vector<int32_t> target_parts = job.part_ids;
        if (!job.part_pattern.empty()) {
            auto pattern_parts = UnifiedConfigParser::filterPartsByPattern(reader, job.part_pattern);
            for (int32_t pid : pattern_parts) {
                if (std::find(target_parts.begin(), target_parts.end(), pid) == target_parts.end()) {
                    target_parts.push_back(pid);
                }
            }
        }
        analyzer.setTargetParts(target_parts);

        auto stats = analyzer.analyze(all_states);
        if (stats.empty()) {
            if (callback) callback("  Beam force [" + job.name + "]: 대상 파트에 빔 요소 없음 — 건너뜁니다");
            continue;
        }
        if (callback) {
            callback("  Beam force [" + job.name + "]: 빔 " + std::to_string(analyzer.numBeams()) +
                     "개 / 산출물 " + std::to_string(stats.size()) + "건");
        }
        for (auto& st : stats) {
            result.beam_analysis.push_back(std::move(st));
        }
    }
}

/// 요소 품질 시계열을 산출물에 실을 때의 점 개수 상한.
/// 소비처(koo_deep_report 의 _downsample_group)가 다른 모든 시계열에 쓰는 값과
/// 같게 맞춘다. 요약값은 이 상한과 무관하게 전 상태에서 나온다.
static constexpr size_t kElementQualityMaxPoints = 500;

void UnifiedAnalyzer::processElementQualityJobs(
    D3plotReader& reader,
    const std::vector<AnalysisJob>& jobs,
    const std::vector<data::StateData>& all_states,
    ExtendedAnalysisResult& result,
    UnifiedProgressCallback callback
) {
    auto mesh = reader.read_mesh();
    const NodeIndexResolver node_index(mesh);

    // Collect target parts
    std::vector<int32_t> target_parts;
    bool want_all = false;
    for (const auto& job : jobs) {
        if (job.part_ids.empty() && job.part_pattern.empty()) {
            want_all = true;
            break;
        }
        for (int32_t pid : job.part_ids) {
            if (std::find(target_parts.begin(), target_parts.end(), pid) == target_parts.end())
                target_parts.push_back(pid);
        }
        if (!job.part_pattern.empty()) {
            auto pparts = UnifiedConfigParser::filterPartsByPattern(reader, job.part_pattern);
            for (int32_t pid : pparts) {
                if (std::find(target_parts.begin(), target_parts.end(), pid) == target_parts.end())
                    target_parts.push_back(pid);
            }
        }
    }

    // Build part → element index maps
    struct ElemInfo {
        size_t idx;          // index in mesh.shells / mesh.solids
        bool is_solid;      ///< true = 8절점(solid/thick shell), false = 4절점 shell
        bool is_tshell = false;  ///< 두께셸이면 mesh.thick_shells 에서 꺼낸다
    };
    std::map<int32_t, std::vector<ElemInfo>> part_elements;
    std::map<int32_t, std::string> part_types;  // "shell" or "solid"

    for (size_t i = 0; i < mesh.shells.size(); ++i) {
        int32_t pid = (i < mesh.shell_parts.size()) ? mesh.shell_parts[i] : 0;
        if (!want_all && std::find(target_parts.begin(), target_parts.end(), pid) == target_parts.end())
            continue;
        part_elements[pid].push_back({i, false, false});
        part_types[pid] = "shell";
    }
    for (size_t i = 0; i < mesh.solids.size(); ++i) {
        int32_t pid = (i < mesh.solid_parts.size()) ? mesh.solid_parts[i] : 0;
        if (!want_all && std::find(target_parts.begin(), target_parts.end(), pid) == target_parts.end())
            continue;
        part_elements[pid].push_back({i, true, false});
        part_types[pid] = "solid";
    }
    // 두께셸 — 8절점이라 hex 와 같은 지표를 그대로 쓸 수 있다.
    // 예전에는 이 루프가 아예 없어서 두께셸 모델은 요소품질 산출물이
    // 통째로 비었고 사유도 안 남았다 (실측: 3750요소 26상태 → 0 파트).
    for (size_t i = 0; i < mesh.thick_shells.size(); ++i) {
        int32_t pid = (i < mesh.thick_shell_parts.size()) ? mesh.thick_shell_parts[i] : 0;
        if (!want_all && std::find(target_parts.begin(), target_parts.end(), pid) == target_parts.end())
            continue;
        part_elements[pid].push_back({i, true, true});
        part_types[pid] = "tshell";
    }

    // 기준 형상 = **첫 출력 상태**. 기하 섹션이 아니다.
    //
    // 체적/면적 변화율은 정의상 t=0 에 정확히 1.0 이어야 한다. 예전에는
    // 기하 섹션(mesh.nodes)을 기준으로 삼았는데, 기하 섹션과 첫 상태가
    // 어긋난 모델에서는 t=0 부터 비율이 깨졌다 (실측 case_shell:
    // t=0 면적비가 [0.000, 1607.09]). 첫 상태를 기준으로 하면 이 불변식이
    // 구조적으로 보장되고, 기하==상태0 인 모델(Test_006)에서는 결과가 같다.
    const auto& ref_state = all_states.front();
    if (callback && !mesh.nodes.empty() && !ref_state.node_displacements.empty()) {
        // 두 좌표계가 어긋나면 그 사실 자체가 진단 정보다 — 조용히 넘기지 않는다.
        double max_d2 = 0.0;
        const size_t n_chk = std::min<size_t>(mesh.nodes.size(),
                                              ref_state.node_displacements.size() / 3);
        for (size_t i = 0; i < n_chk; ++i) {
            const double dx = ref_state.node_displacements[i * 3 + 0] - mesh.nodes[i].x;
            const double dy = ref_state.node_displacements[i * 3 + 1] - mesh.nodes[i].y;
            const double dz = ref_state.node_displacements[i * 3 + 2] - mesh.nodes[i].z;
            max_d2 = std::max(max_d2, dx * dx + dy * dy + dz * dz);
        }
        if (max_d2 > 1e-12) {
            callback("  Quality: 기하 섹션과 첫 상태 좌표가 어긋남 (최대 " +
                     std::to_string(std::sqrt(max_d2)) +
                     ") — 변화율 기준은 첫 상태로 잡습니다");
        }
    }

    // Compute initial volumes/areas for reference
    struct InitialMetric {
        double volume_or_area;
    };
    std::map<int32_t, std::vector<InitialMetric>> initial_metrics;
    for (auto& [pid, elems] : part_elements) {
        auto& metrics = initial_metrics[pid];
        metrics.resize(elems.size());
        for (size_t ei = 0; ei < elems.size(); ++ei) {
            const auto& info = elems[ei];
            if (info.is_solid) {
                const auto& elem = info.is_tshell ? mesh.thick_shells[info.idx]
                                                  : mesh.solids[info.idx];
                if (elem.node_ids.size() >= 8) {
                    Vec3Q p[8];
                    bool ok8 = true;
                    for (int n = 0; n < 8 && ok8; ++n) {
                        const int32_t ni = node_index(elem.node_ids[n]);
                        if (ni < 0 || static_cast<size_t>(ni) >= mesh.nodes.size()) { ok8 = false; break; }
                        p[n] = getNodePos(mesh, ref_state, static_cast<size_t>(ni));
                    }
                    if (!ok8) continue;
                    metrics[ei].volume_or_area = std::abs(computeSolidVolume(p, elem.node_ids));
                }
            } else {
                const auto& elem = mesh.shells[info.idx];
                if (elem.node_ids.size() >= 4) {
                    Vec3Q p[4];
                    bool ok4 = true;
                    for (int n = 0; n < 4 && ok4; ++n) {
                        const int32_t ni = node_index(elem.node_ids[n]);
                        if (ni < 0 || static_cast<size_t>(ni) >= mesh.nodes.size()) { ok4 = false; break; }
                        p[n] = getNodePos(mesh, ref_state, static_cast<size_t>(ni));
                    }
                    if (!ok4) continue;
                    metrics[ei].volume_or_area = computeArea4(p[0], p[1], p[2], p[3]);
                }
            }
        }
    }

    // 🔴 전 상태를 본다. 예전에는 등간격 10개만 표본으로 봤는데, 그 결과가
    //    "전 시간 피크"(min_jacobian / max_negative_jacobian_count /
    //    peak_aspect_ratio / min·max_volume_change) 라는 이름으로 나갔다.
    //    992상태 덱이면 표본 간격이 111상태라, 충격 순간에만 뒤집혔다가 회복하는
    //    요소는 통째로 빠지고 보고서에는 '음수Jac=0개' 가 찍혔다.
    const size_t n_states = all_states.size();
    const size_t report_every = std::max<size_t>(1, n_states / 10);

    // Initialize result stats
    std::map<int32_t, ElementQualityStats> stats_map;
    for (auto& [pid, elems] : part_elements) {
        auto& qs = stats_map[pid];
        qs.part_id = pid;
        qs.part_name = "Part_" + std::to_string(pid);
        qs.element_type = part_types[pid];
        qs.num_elements = elems.size();
    }

    // Process every state
    for (size_t state_idx = 0; state_idx < n_states; ++state_idx) {
        const auto& state = all_states[state_idx];

        if (callback && (state_idx == 0 || state_idx + 1 == n_states ||
                         (state_idx + 1) % report_every == 0)) {
            callback("    Quality: state " + std::to_string(state_idx + 1) +
                     "/" + std::to_string(n_states));
        }

        // 침식(삭제)된 요소는 이미 죽은 요소다 — 절점이 계속 움직여 음수 Jacobian·
        // 종횡비 폭주를 만들지만 모델에는 더 이상 없다. 품질 지표에서 뺀다.
        // deleted_* 는 해당 요소 배열 내 1-based 순번이다.
        auto deadSet = [](const std::vector<int32_t>& del) {
            std::set<size_t> s;
            for (int32_t ord : del) {
                if (ord >= 1) s.insert(static_cast<size_t>(ord) - 1);
            }
            return s;
        };
        const std::set<size_t> dead_solid  = deadSet(state.deleted_solids);
        const std::set<size_t> dead_tshell = deadSet(state.deleted_thick_shells);
        const std::set<size_t> dead_shell  = deadSet(state.deleted_shells);

        for (auto& [pid, elems] : part_elements) {
            ElementQualityTimePoint tp;
            tp.time = state.time;

            double ar_sum = 0, sk_sum = 0, wp_sum = 0, jac_sum = 0;
            int count = 0;
            int jac_count = 0;   // scaled Jacobian 이 정의된 요소만 따로 센다
            int ar_count = 0;    // 종횡비가 정의된 요소만 따로 센다
            int sk_count = 0;    // 왜곡도/뒤틀림이 정의된 요소(사각 셸)만

            for (size_t ei = 0; ei < elems.size(); ++ei) {
                const auto& info = elems[ei];
                int32_t elem_id = 0;

                if (info.is_solid) {
                    if ((info.is_tshell ? dead_tshell : dead_solid).count(info.idx)) continue;
                    const auto& elem = info.is_tshell ? mesh.thick_shells[info.idx]
                                                      : mesh.solids[info.idx];
                    elem_id = elem.id;
                    if (elem.node_ids.size() < 8) continue;

                    Vec3Q p[8];
                    bool node_ok = true;
                    for (int n = 0; n < 8 && node_ok; ++n) {
                        const int32_t ni = node_index(elem.node_ids[n]);
                        if (ni < 0 || static_cast<size_t>(ni) >= mesh.nodes.size()) { node_ok = false; break; }
                        p[n] = getNodePos(mesh, state, static_cast<size_t>(ni));
                    }
                    if (!node_ok) continue;

                    auto [ar, ar_ok] = computeAspectRatio8(p);
                    double vol = computeSolidVolume(p, elem.node_ids);
                    double init_vol = initial_metrics[pid][ei].volume_or_area;
                    double vol_ratio = (init_vol > 1e-20) ? std::abs(vol) / init_vol : 1.0;

                    // scaled Jacobian 은 8절점이 모두 서로 다를 때만 의미가 있다.
                    // LS-DYNA 는 tet/wedge 를 노드가 겹친 hex8 로 싣는데, 그 경우
                    // hex 정규화를 적용하면 완벽한 정사면체도 0.707 로 나오고
                    // 절점 순서에 따라 부호까지 뒤집혀 '뒤집힌 요소' 로 오판된다.
                    bool distinct8 = true;
                    for (int a = 0; a < 8 && distinct8; ++a)
                        for (int b = a + 1; b < 8; ++b)
                            if (elem.node_ids[a] == elem.node_ids[b]) { distinct8 = false; break; }

                    if (distinct8) {
                        auto [sj, ok] = computeScaledJacobian8(p);
                        if (ok) {
                            if (!tp.jacobian_measured || sj < tp.jacobian_min) {
                                tp.jacobian_min = sj;
                                tp.worst_jacobian_elem = elem_id;
                            }
                            tp.jacobian_measured = true;
                            if (sj < 0) tp.n_negative_jacobian++;
                            jac_sum += sj;
                            jac_count++;
                        } else {
                            tp.n_jacobian_unavailable++;
                            if (vol < 0) tp.n_negative_jacobian++;
                        }
                    } else {
                        // 축퇴 요소는 scaled Jacobian 값을 못 내지만, 뒤집힘
                        // 자체는 체적 부호로 여전히 잡을 수 있다 — 개수는 센다.
                        tp.n_jacobian_unavailable++;
                        if (vol < 0) tp.n_negative_jacobian++;
                    }

                    if (ar_ok) {
                        if (ar > tp.aspect_ratio_max) { tp.aspect_ratio_max = ar; tp.worst_aspect_ratio_elem = elem_id; }
                        if (ar > 5.0) tp.n_high_aspect++;
                        tp.aspect_measured = true;
                        ar_sum += ar;
                        ar_count++;
                    } else {
                        tp.n_aspect_unavailable++;
                    }
                    if (distinct8 && init_vol > 1e-20) {
                        if (!tp.volume_measured || vol_ratio < tp.volume_change_min) {
                            tp.volume_change_min = vol_ratio;
                            tp.worst_volume_change_elem = elem_id;
                        }
                        if (!tp.volume_measured || vol_ratio > tp.volume_change_max) tp.volume_change_max = vol_ratio;
                        tp.volume_measured = true;
                    }

                    count++;
                } else {
                    if (dead_shell.count(info.idx)) continue;
                    const auto& elem = mesh.shells[info.idx];
                    elem_id = elem.id;
                    if (elem.node_ids.size() < 4) continue;

                    // Check for degenerate quad (tria element: node 3 == node 4)
                    bool is_tria = (elem.node_ids[2] == elem.node_ids[3]);

                    Vec3Q p[4];
                    bool node_ok = true;
                    for (int n = 0; n < 4 && node_ok; ++n) {
                        const int32_t ni = node_index(elem.node_ids[n]);
                        if (ni < 0 || static_cast<size_t>(ni) >= mesh.nodes.size()) { node_ok = false; break; }
                        p[n] = getNodePos(mesh, state, static_cast<size_t>(ni));
                    }
                    if (!node_ok) continue;

                    double ar = 0, sk, wp, area;
                    bool ar_ok;
                    if (is_tria) {
                        // Triangle: aspect ratio from 3 edges
                        double e0 = (p[1]-p[0]).mag(), e1 = (p[2]-p[1]).mag(), e2 = (p[0]-p[2]).mag();
                        double mn = std::min({e0,e1,e2}), mx = std::max({e0,e1,e2});
                        ar_ok = (mn > 1e-20);
                        if (ar_ok) ar = mx / mn;
                        sk = 0; wp = 0;
                        area = 0.5 * (p[1]-p[0]).cross(p[2]-p[0]).mag();
                    } else {
                        std::tie(ar, ar_ok) = computeAspectRatio4(p[0], p[1], p[2], p[3]);
                        sk = computeSkewness4(p[0], p[1], p[2], p[3]);
                        wp = computeWarpage4(p[0], p[1], p[2], p[3]);
                        area = computeArea4(p[0], p[1], p[2], p[3]);
                    }

                    double init_area = initial_metrics[pid][ei].volume_or_area;
                    double area_ratio = (init_area > 1e-20) ? area / init_area : 1.0;

                    if (ar_ok) {
                        if (ar > tp.aspect_ratio_max) { tp.aspect_ratio_max = ar; tp.worst_aspect_ratio_elem = elem_id; }
                        if (ar > 5.0) tp.n_high_aspect++;
                        tp.aspect_measured = true;
                        ar_sum += ar;
                        ar_count++;
                    } else {
                        // 붕괴한 요소는 각도 자체가 의미 없다 (왜곡도 1.0,
                        // 뒤틀림 179° 가 나와 파트 최대를 삼킨다). 통째로 제외.
                        tp.n_aspect_unavailable++;
                        count++;
                        continue;
                    }
                    // 삼각형 셸은 왜곡도/뒤틀림이 정의되지 않아 위에서 0 을 넣는다
                    // — 그건 '측정된 0' 이 아니므로 사각형일 때만 measured 로 친다.
                    if (!is_tria) {
                        if (sk > tp.skewness_max) { tp.skewness_max = sk; tp.worst_skewness_elem = elem_id; }
                        if (wp > tp.warpage_max) { tp.warpage_max = wp; tp.worst_warpage_elem = elem_id; }
                        tp.skewness_measured = true;
                        tp.warpage_measured = true;
                        sk_count++;
                    }
                    if (init_area > 1e-20) {
                        if (!tp.volume_measured || area_ratio < tp.volume_change_min) {
                            tp.volume_change_min = area_ratio;
                            tp.worst_volume_change_elem = elem_id;
                        }
                        if (!tp.volume_measured || area_ratio > tp.volume_change_max) tp.volume_change_max = area_ratio;
                        tp.volume_measured = true;
                    }

                    if (!is_tria) { sk_sum += sk; wp_sum += wp; }
                    count++;
                }
            }

            // 왜곡도/뒤틀림 평균도 정의된 요소로만 나눈다. 예전에는 솔리드를
            // 포함한 전체 count 로 나눠서 솔리드 파트가 0.0 을 냈다.
            if (sk_count > 0) {
                tp.skewness_avg = sk_sum / sk_count;
                tp.warpage_avg = wp_sum / sk_count;
            }
            if (ar_count > 0) {
                tp.aspect_ratio_avg = ar_sum / ar_count;
            }
            // Jacobian 평균은 값이 정의된 요소로만 나눈다. 예전에는 셸을 포함한
            // 전체 count 로 나눠서, 셸 파트는 jac_sum=0 / count>0 → 0.0 이 나왔다
            // (완전 축퇴로 읽히는 값). 이제 미측정이면 손대지 않는다.
            if (jac_count > 0) {
                tp.jacobian_avg = jac_sum / jac_count;
            }

            stats_map[pid].data.push_back(tp);
        }
    }

    // Compute global stats and add to result.
    // 요약값은 **전 상태**에서 구하고(위 순회), 산출물에 싣는 시계열만 상한을 둔다.
    // 전 상태 순회로 바뀐 뒤 이 절만 상태 수에 비례해 부풀어(992상태면 파트당
    // 992점 × 15키) deep 보고서의 단일 HTML 을 MB 단위로 키웠다. 소비처의 다른
    // 시계열이 쓰는 상한(_downsample_group 의 n_max=500)에 맞춘다.
    for (auto& [pid, qs] : stats_map) {
        qs.computeGlobalStats();
        qs.downsampleData(kElementQualityMaxPoints);
        result.element_quality.push_back(std::move(qs));
    }

    if (callback) callback("  Element quality complete: " + std::to_string(result.element_quality.size()) + " parts");
}

void UnifiedAnalyzer::fillMetadata(
    D3plotReader& reader,
    const UnifiedConfig& config,
    const std::vector<data::StateData>& all_states,
    ExtendedAnalysisResult& result
) {
    result.metadata.d3plot_path = config.d3plot_path;
    result.metadata.setCurrentDate();
    result.metadata.kood3plot_version = Version::get_version_string();
    result.metadata.tool_commit = Version::build_commit();
    result.metadata.tool_built  = Version::build_date();
    result.metadata.num_states = static_cast<int32_t>(all_states.size());
    // 설정을 그대로 실행하지 못한 사유를 산출물에 그대로 옮긴다 (있을 때만).
    result.metadata.config_issues = config.config_issues;

    if (!all_states.empty()) {
        result.metadata.start_time = all_states.front().time;
        result.metadata.end_time = all_states.back().time;
    }

    // Collect all analyzed parts
    std::vector<int32_t> all_parts;
    for (const auto& stats : result.stress_history) {
        if (std::find(all_parts.begin(), all_parts.end(), stats.part_id) == all_parts.end()) {
            all_parts.push_back(stats.part_id);
        }
    }
    for (const auto& stats : result.strain_history) {
        if (std::find(all_parts.begin(), all_parts.end(), stats.part_id) == all_parts.end()) {
            all_parts.push_back(stats.part_id);
        }
    }
    for (const auto& stats : result.motion_analysis) {
        if (std::find(all_parts.begin(), all_parts.end(), stats.part_id) == all_parts.end()) {
            all_parts.push_back(stats.part_id);
        }
    }

    std::sort(all_parts.begin(), all_parts.end());
    result.metadata.analyzed_parts = all_parts;
}

// Note: processRenderJobs is implemented in UnifiedAnalyzerRender.cpp
// when KOOD3PLOT_HAS_RENDER is defined. This is a stub for when
// render support is not available.
#ifndef KOOD3PLOT_HAS_RENDER
bool UnifiedAnalyzer::processRenderJobs(
    D3plotReader& /* reader */,
    const UnifiedConfig& config,
    UnifiedProgressCallback callback
) {
    if (config.render_jobs.empty()) {
        return true;  // No render jobs to process
    }

    // Render module not available
    if (callback) callback("  Render jobs skipped: LSPrePost renderer not available");
    if (callback) callback("  Build with KOOD3PLOT_BUILD_V4_RENDER=ON to enable rendering");
    return false;
}

bool UnifiedAnalyzer::processPartSectionRenders(
    D3plotReader& /* reader */,
    const UnifiedConfig& config,
    const std::vector<int32_t>& /* analysis_result_part_ids */,
    UnifiedProgressCallback callback
) {
    if (config.part_section_renders.empty()) return true;
    if (callback) callback("  Part section renders skipped: LSPrePost renderer not available");
    if (callback) callback("  Build with KOOD3PLOT_BUILD_V4_RENDER=ON to enable");
    return false;
}
#endif

#ifndef KOOD3PLOT_HAS_SECTION_RENDER
void UnifiedAnalyzer::processSetViews(
    D3plotReader&, const UnifiedConfig&,
    const std::vector<data::StateData>&,
    ExtendedAnalysisResult& result,
    UnifiedProgressCallback callback)
{
    // 섹션 렌더 빌드가 꺼져 있으면 뷰는 못 만든다 — 지표는 이미 나갔고,
    // 사유를 남긴다 (무음 금지).
    for (auto& sr : result.set_report_results) {
        if (!sr.resolved_parts.empty()) {
            sr.notes.push_back("세트 뷰 미생성 — SECTION_RENDER 빌드 꺼짐");
        }
    }
    if (callback) callback("  Set view: SECTION_RENDER 빌드가 꺼져 있어 뷰 생략");
}
#endif

// Note: processSectionViews is implemented in UnifiedAnalyzerSectionRender.cpp
// when KOOD3PLOT_HAS_SECTION_RENDER is defined.
#ifndef KOOD3PLOT_HAS_SECTION_RENDER
bool UnifiedAnalyzer::processSectionViews(
    D3plotReader& /* reader */,
    const UnifiedConfig& config,
    UnifiedProgressCallback callback
) {
    if (config.section_views.empty()) {
        return true;
    }
    if (callback) callback("  Section view jobs skipped: software renderer not available");
    if (callback) callback("  Build with KOOD3PLOT_BUILD_SECTION_RENDER=ON to enable");
    return false;
}

bool UnifiedAnalyzer::processSectionViews(
    D3plotReader& /* reader */,
    const UnifiedConfig& config,
    const std::vector<data::StateData>& /* all_states */,
    UnifiedProgressCallback callback
) {
    if (config.section_views.empty()) {
        return true;
    }
    if (callback) callback("  Section view jobs skipped: software renderer not available");
    return false;
}
#endif

} // namespace analysis
} // namespace kood3plot
