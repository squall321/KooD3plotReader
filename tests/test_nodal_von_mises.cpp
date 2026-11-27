// 뷰어 색에 쓰는 절점 von Mises(data::nodalVonMises)가 LS-PrePost 규칙과 적분점 선택지를 따르는지 메모리 덱으로 보는 시험
/**
 * @file test_nodal_von_mises.cpp
 * @brief 절점 von Mises — 요소 값을 절점에 평균한다
 *
 * koo_viewer 의 색은 종전에 솔리드 첫 적분점만 읽고, 지운 요소의 0 을 섞고, 사면체 (a,b,c,d,d,d,d,d) 의 d 를 다섯 번 세고,
 * 셸 · 두꺼운 셸을 빼놓았다. 이 함수는
 *   - 솔리드: 적분점 여덟 자리 덱을 mode 로 줄인다(Max = LS-PrePost 「max IP. value」 — 뷰어 기본, First · Mean)
 *   - 셸 · 두꺼운 셸: 층 배치를 믿을 때 층을 같은 mode 로 줄인다(Max = 층 최대, First = 층 0, Mean = 평균 층 텐서)
 *   - 지운 요소(상태별 삭제 목록 — 1부터 순번)는 뺀다
 *   - 요소의 절점은 고유한 것만 한 번씩 센다
 * 덱 — 육면체 0(절점 1~8, 여덟 자리 σxx = 100 + 10k), 사면체 1(절점 5,6,7,9 — 앞 네 자리 σxx = 40), 육면체 2(절점 10~17, 지움),
 *   셸 3(절점 5,6,10,11 — 층 셋 σxx = 30 · 60 · 90), 두꺼운 셸 없음.
 *
 * Run: ./test_nodal_von_mises
 */

#include "kood3plot/data/NodalVonMises.hpp"

#include <cmath>
#include <cstdio>
#include <string>
#include <vector>

using namespace kood3plot;

namespace {

int g_failed = 0;
int g_checks = 0;

void expectNear(double got, double want, const std::string& what) {
    ++g_checks;
    if (std::abs(got - want) <= 1e-9 * std::max(1.0, std::abs(want))) return;
    ++g_failed;
    std::printf("  FAIL %s — %.9g (기대 %.9g)\n", what.c_str(), got, want);
}

Element el(ElementType t, int id, std::vector<int32_t> nodes) {
    Element e;
    e.id = id;
    e.type = t;
    e.node_ids = std::move(nodes);
    return e;
}

}  // namespace

int main() {
    std::printf("절점 von Mises — 뷰어 색\n");
    data::Mesh mesh;
    mesh.nodes.resize(17);
    for (int i = 0; i < 17; ++i) mesh.nodes[i] = {i + 1, double(i), 0.0, 0.0};
    mesh.solids.push_back(el(ElementType::SOLID, 1, {1, 2, 3, 4, 5, 6, 7, 8}));
    mesh.solids.push_back(el(ElementType::SOLID, 2, {5, 6, 7, 9, 9, 9, 9, 9}));
    mesh.solids.push_back(el(ElementType::SOLID, 3, {10, 11, 12, 13, 14, 15, 16, 17}));
    mesh.solid_parts = {1, 1, 2};
    mesh.shells.push_back(el(ElementType::SHELL, 1, {5, 6, 10, 11}));
    mesh.shell_parts = {3};

    data::ControlData c;
    c.NDIM = 4;
    c.NV3D = 56;          // 8 × 7
    c.NEIPH = 0;
    c.IOSOL[0] = c.IOSOL[1] = 1;
    c.MAXINT = 3;
    c.IOSHL[0] = c.IOSHL[1] = 1;
    c.IOSHL[2] = c.IOSHL[3] = 0;
    c.NEIPS = 0;
    c.NV2D = 21;          // 3 × 7

    data::StateData st;
    st.solid_data.assign(3 * 56, 0.0);
    for (int k = 0; k < 8; ++k) st.solid_data[static_cast<size_t>(k) * 7] = 100.0 + 10.0 * k;
    for (int k = 0; k < 4; ++k) st.solid_data[56 + static_cast<size_t>(k) * 7] = 40.0;
    for (int k = 0; k < 8; ++k) st.solid_data[112 + static_cast<size_t>(k) * 7] = 999.0;   // 지운 요소의 워드 — 섞이면 드러난다
    st.deleted_solids = {3};
    st.shell_data.assign(21, 0.0);
    st.shell_data[0] = 30.0;
    st.shell_data[7] = 60.0;
    st.shell_data[14] = 90.0;

    struct Case { data::IpMode m; double hex, tet, shell; };
    const Case cases[] = {
        {data::IpMode::Max, 170.0, 40.0, 90.0},
        {data::IpMode::First, 100.0, 40.0, 30.0},
        {data::IpMode::Mean, 135.0, 40.0, 60.0},
    };
    for (const Case& k : cases) {
        const data::NodalVonMises r = data::nodalVonMises(mesh, c, st, k.m);
        const std::string tag = std::string(data::ipModeName(k.m)) + " ";
        expectNear(r.element_max, std::max(k.hex, k.shell), tag + "요소 최대(지운 요소의 999 는 뺀다)");
        expectNear(r.nodal[0], k.hex, tag + "절점 1 — 육면체만");
        expectNear(r.nodal[4], (k.hex + k.tet + k.shell) / 3.0, tag + "절점 5 — 육면체 · 사면체 · 셸");
        expectNear(r.nodal[6], (k.hex + k.tet) / 2.0, tag + "절점 7 — 육면체 · 사면체");
        expectNear(r.nodal[7], k.hex, tag + "절점 8 — 육면체만");
        expectNear(r.nodal[8], k.tet, tag + "절점 9 — 사면체의 겹친 절점(다섯 번이 아니라 한 번)");
        expectNear(r.nodal[9], k.shell, tag + "절점 10 — 셸만(지운 육면체 2 는 뺀다)");
        expectNear(r.nodal[16], 0.0, tag + "절점 17 — 지운 육면체 2 에만 속한다(값 없음 = 0)");
    }

    if (g_failed == 0) std::printf("  [OK]   검사 %d개\n", g_checks);
    else std::printf("  [FAIL] %d건(검사 %d개)\n", g_failed, g_checks);
    return g_failed == 0 ? 0 : 1;
}
