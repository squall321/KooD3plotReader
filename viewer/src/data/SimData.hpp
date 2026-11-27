#pragma once
#include "kood3plot/D3plotReader.hpp"
#include "kood3plot/data/NodalVonMises.hpp"
#include "kood3plot/analysis/SurfaceExtractor.hpp"
#include "gpu/MeshGPU.hpp"
#include <vector>
#include <string>
#include <thread>
#include <atomic>
#include <mutex>

struct SimData {
    // Mesh
    kood3plot::data::Mesh mesh;
    kood3plot::data::ControlData control;
    std::vector<kood3plot::analysis::Face> extFaces;

    // States
    std::vector<kood3plot::data::StateData> states;

    // Node coords (float, interleaved x,y,z)
    std::vector<float> initialCoords;

    // Loading status
    std::atomic<bool> meshLoaded{false};
    std::atomic<bool> statesLoaded{false};
    std::atomic<int> statesProgress{0};
    std::string loadError;

    // Load mesh (blocking)
    bool loadMesh(const std::string& d3plotPath);

    // Load states (background thread)
    void loadStatesAsync(const std::string& d3plotPath, int threads = 4);

    // Load states with memory budget (background thread).
    // maxMemMB: approximate memory budget in MB for state data.
    // Automatically computes stride to stay within budget.
    void loadStatesBudgeted(const std::string& d3plotPath, int maxMemMB = 2048);

    // Build GPU input faces from SurfaceExtractor result
    std::vector<MeshGPU::InputFace> buildGPUFaces() const;

    // Get deformed coords for state
    std::vector<float> getDeformedCoords(int stateIdx) const;

    // Get per-node Von Mises fringe for state
    /// 절점 von Mises 를 요소 최대로 나눈 0~1 색. 적분점 여덟 자리 솔리드 · 셸 층은 ipMode 로 줄이고(기본 Max — LS-PrePost 와 같다),
    /// 지운 요소는 빼고, 요소의 겹친 절점은 한 번만 센다(kood3plot::data::nodalVonMises)
    std::vector<float> getVonMisesFringe(int stateIdx) const;
    /// 모든 화면이 함께 쓰는 적분점 축약 방식 — 화면의 「적분점」 칸이 바꾼다
    static inline kood3plot::data::IpMode ipMode = kood3plot::data::IpMode::Max;
    // 화면은 매 프레임 색을 묻는다 — 상태 · 축약 방식이 같으면 지난 결과를 그대로 준다(읽은 상태는 바뀌지 않는다)
    mutable int fringeCacheState_ = -1;
    mutable kood3plot::data::IpMode fringeCacheMode_ = kood3plot::data::IpMode::Max;
    mutable std::vector<float> fringeCache_;

    int numStates() const { return static_cast<int>(states.size()); }
    double stateTime(int idx) const { return (idx >= 0 && idx < numStates()) ? states[idx].time : 0.0; }

private:
    std::thread loadThread_;
};
