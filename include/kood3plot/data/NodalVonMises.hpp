// 요소 von Mises 를 절점에 평균하는 도우미 — 뷰어 색이 LS-PrePost 규칙(적분점 · 층 축약, 지운 요소 제외, 겹친 절점 한 번)을 따르게
#pragma once
/**
 * @file NodalVonMises.hpp
 * @brief 절점 von Mises — 요소 값을 그 요소의 고유 절점에 나눠 평균한다
 *
 * - 솔리드: 적분점 여덟 자리 덱은 mode 로 줄인다(Max = LS-PrePost 기본 「max IP. value」, First = 첫 자리, Mean = 평균 텐서).
 * - 셸 · 두꺼운 셸: 층 배치를 믿을 때(ShellLayerLayout) 층을 같은 mode 로 줄인다(Max = 층 최대, First = 층 0, Mean = 평균 층 텐서).
 *   믿지 못하면 블록 앞 6 워드(첫 층)를 쓴다.
 * - 지운 요소(상태별 삭제 목록 — 1부터 순번)는 뺀다. 지운 요소에만 속한 절점은 0 이다(값 없음).
 * - 요소의 절점은 고유한 것만 센다 — 사면체 (a,b,c,d,d,d,d,d) 의 d 를 다섯 번 세지 않는다.
 * 빔은 응력 텐서가 없어 넣지 않는다. 단면 렌더의 NodalAverager 와 같은 규칙이지만, 단면 렌더를 끈 빌드(GUI)에서도 쓰려고
 * 머리 파일 하나로 둔다.
 */

#include "kood3plot/data/ControlData.hpp"
#include "kood3plot/data/Mesh.hpp"
#include "kood3plot/data/ShellLayerLayout.hpp"
#include "kood3plot/data/SolidIpLayout.hpp"
#include "kood3plot/data/StateData.hpp"

#include <algorithm>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <vector>

namespace kood3plot {
namespace data {

struct NodalVonMises {
    std::vector<double> nodal;   ///< 절점마다(0부터 순번) 이웃 요소 값의 평균. 이웃이 없으면 0
    double element_max = 0.0;    ///< 넣은 요소 값의 최대(지운 요소 제외)
};

namespace detail {

inline double vonMises6(const double* p) {
    const double a = p[0] - p[1], b = p[1] - p[2], c = p[2] - p[0];
    return std::sqrt(0.5 * (a * a + b * b + c * c) + 3.0 * (p[3] * p[3] + p[4] * p[4] + p[5] * p[5]));
}

/// 층 블록(blk)의 von Mises 를 mode 로 — 층 배치를 믿지 못하면(L.layers == 0) 앞 6 워드
inline double layeredVonMises(const double* blk, const ShellLayerLayout& L, IpMode mode) {
    if (L.layers <= 0) return vonMises6(blk);
    if (mode == IpMode::First) return vonMises6(blk);
    if (mode == IpMode::Max) {
        double v = vonMises6(blk);
        for (int l = 1; l < L.layers; ++l) v = std::max(v, vonMises6(blk + static_cast<std::ptrdiff_t>(l) * L.stride));
        return v;
    }
    double mean[6] = {0, 0, 0, 0, 0, 0};
    for (int l = 0; l < L.layers; ++l) {
        for (int w = 0; w < 6; ++w) mean[w] += blk[static_cast<std::ptrdiff_t>(l) * L.stride + w];
    }
    for (double& x : mean) x /= static_cast<double>(L.layers);
    return vonMises6(mean);
}

}  // namespace detail

inline NodalVonMises nodalVonMises(const Mesh& mesh, const ControlData& control, const StateData& st,
                                   IpMode mode = IpMode::Max) {
    NodalVonMises out;
    const size_t nn = mesh.nodes.size();
    out.nodal.assign(nn, 0.0);
    std::vector<double> sum(nn, 0.0);
    std::vector<int32_t> cnt(nn, 0);
    std::vector<int32_t> uniq;

    const auto add = [&](const std::vector<int32_t>& node_ids, double v) {
        uniq.clear();
        for (int32_t n1 : node_ids) {
            if (n1 >= 1 && static_cast<size_t>(n1) <= nn) uniq.push_back(n1 - 1);
        }
        std::sort(uniq.begin(), uniq.end());
        uniq.erase(std::unique(uniq.begin(), uniq.end()), uniq.end());
        for (int32_t n : uniq) {
            sum[static_cast<size_t>(n)] += v;
            ++cnt[static_cast<size_t>(n)];
        }
        out.element_max = std::max(out.element_max, v);
    };
    const auto deadSet = [](const std::vector<int32_t>& del, size_t n) {
        std::vector<char> d(n, 0);
        for (int32_t o : del) {
            if (o >= 1 && static_cast<size_t>(o) <= n) d[static_cast<size_t>(o - 1)] = 1;
        }
        return d;
    };

    if (control.NV3D >= 6 && !st.solid_data.empty()) {
        const SolidIpLayout L = SolidIpLayout::from(control);
        const size_t nv = static_cast<size_t>(control.NV3D);
        const std::vector<char> dead = deadSet(st.deleted_solids, mesh.solids.size());
        for (size_t e = 0; e < mesh.solids.size(); ++e) {
            if (dead[e] || (e + 1) * nv > st.solid_data.size()) continue;
            const double* blk = st.solid_data.data() + e * nv;
            add(mesh.solids[e].node_ids, solidIpReduce(blk, L, mode, [](const double* p) { return detail::vonMises6(p); }));
        }
    }
    const auto layered = [&](const std::vector<Element>& els, const std::vector<double>& words, int nvi,
                             const std::vector<int32_t>& del, bool shell) {
        if (nvi < 6 || words.empty()) return;
        const ShellLayerLayout L = ShellLayerLayout::from(control, shell);
        const size_t nv = static_cast<size_t>(nvi);
        const std::vector<char> dead = deadSet(del, els.size());
        for (size_t e = 0; e < els.size(); ++e) {
            if (dead[e] || (e + 1) * nv > words.size()) continue;
            add(els[e].node_ids, detail::layeredVonMises(words.data() + e * nv, L, mode));
        }
    };
    layered(mesh.thick_shells, st.thick_shell_data, control.NV3DT, st.deleted_thick_shells, false);
    layered(mesh.shells, st.shell_data, control.NV2D, st.deleted_shells, true);

    for (size_t n = 0; n < nn; ++n) {
        if (cnt[n] > 0) out.nodal[n] = sum[n] / static_cast<double>(cnt[n]);
    }
    return out;
}

}  // namespace data
}  // namespace kood3plot
