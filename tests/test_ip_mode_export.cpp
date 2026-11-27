// 적분점 여덟 자리 솔리드의 값을 내보내기 쪽(쿼리 · 스트리밍 쿼리)이 first · max · mean 으로 줄이는지 합성 d3plot 으로 보는 시험
/**
 * @file test_ip_mode_export.cpp
 * @brief 내보내기의 적분점 선택지(data::IpMode)
 *
 * NINTSLD 8 덱은 솔리드 하나에 적분점 블록 여덟 개를 싣는다. 내보내기(쿼리 · 스트리밍 쿼리 · VTK 변환기 · C API)는 종전에 첫 자리만
 * 읽었다(날것 — 기본값 first 로 남긴다).
 * max 는 LS-PrePost 기본 「max IP. value」(쓰인 자리마다 낸 값의 최대, 성분도 같은 규칙), mean 은 쓰인 자리의 평균 블록에서 낸 값.
 *
 * 덱 — 육면체 둘(파트 1), NV3D 56(= 8 × 7, NEIPH 0), 상태 2개(상태 0 은 전부 0).
 *   요소 0 — 여덟 자리 모두 σxx = 100 + 10k, ε_p = (k+1)/64.
 *   요소 1 — 앞 네 자리만 σxx = −50 (k+1), ε_p = 1/32(뒤 네 자리는 0 — 쓰이지 않은 자리).
 * 기대값은 이 생성식에서 바로 낸다(분석기 코드와 따로).
 *
 * Run: ./test_ip_mode_export
 */

#include "kood3plot/D3plotReader.hpp"
#include "kood3plot/converter/D3plotToVtkConverter.h"
#include "kood3plot/converter/VtkReader.h"
#include "kood3plot/data/SolidIpLayout.hpp"
#include "kood3plot/query/D3plotQuery.h"
#include "kood3plot/query/StreamingQuery.hpp"
#include "kood3plot/writer/D3plotWriter.h"
#include "kood3plot_capi.h"

#include <cmath>
#include <cstdio>
#include <filesystem>
#include <map>
#include <string>
#include <vector>

using namespace kood3plot;
using namespace kood3plot::query;

namespace {

namespace fs = std::filesystem;

int g_failed = 0;
int g_checks = 0;

void expectNear(double got, double want, const std::string& what) {
    ++g_checks;
    if (std::abs(got - want) <= 1e-6 * std::max(1.0, std::abs(want))) return;
    ++g_failed;
    std::printf("  FAIL %s — %.9g (기대 %.9g)\n", what.c_str(), got, want);
}

void expect(bool ok, const std::string& what) {
    ++g_checks;
    if (ok) return;
    ++g_failed;
    std::printf("  FAIL %s\n", what.c_str());
}

double sxx(int e, int k) { return e == 0 ? 100.0 + 10.0 * k : (k < 4 ? -50.0 * (k + 1) : 0.0); }
double eps(int e, int k) { return e == 0 ? (k + 1) / 64.0 : (k < 4 ? 1.0 / 32.0 : 0.0); }

/// 요소 e · 방식 m 의 기대값 — 단축 응력이라 von Mises = |σxx|, 압력 = −σxx/3
struct Want { double vm, x, p, ep; };
Want want(int e, data::IpMode m) {
    const int used = e == 0 ? 8 : 4;
    if (m == data::IpMode::First) return {std::abs(sxx(e, 0)), sxx(e, 0), -sxx(e, 0) / 3.0, eps(e, 0)};
    if (m == data::IpMode::Max) {
        Want w{-1e300, -1e300, -1e300, -1e300};
        for (int k = 0; k < used; ++k) {
            w.vm = std::max(w.vm, std::abs(sxx(e, k)));
            w.x = std::max(w.x, sxx(e, k));
            w.p = std::max(w.p, -sxx(e, k) / 3.0);
            w.ep = std::max(w.ep, eps(e, k));
        }
        return w;
    }
    double sx = 0.0, ep = 0.0;
    for (int k = 0; k < used; ++k) { sx += sxx(e, k); ep += eps(e, k); }
    sx /= used;
    ep /= used;
    return {std::abs(sx), sx, -sx / 3.0, ep};
}

bool writeDeck(const std::string& path) {
    data::ControlData control;
    control.NDIM = 4;
    control.NUMNP = 12;
    control.NEL8 = 2;
    control.NV3D = 56;
    control.NEIPH = 0;
    control.NUMMAT8 = 1;
    control.NMMAT = 1;
    control.IU = 1;
    control.NGLBV = 6;
    control.NND = 3 * control.NUMNP;
    control.ENN = control.NEL8 * control.NV3D;
    control.IOSHL[0] = control.IOSHL[1] = 1;

    data::Mesh mesh;
    mesh.nodes.resize(12);
    for (int i = 0; i < 12; ++i) mesh.nodes[i] = {i + 1, double(i % 2), double((i / 2) % 2), double(i / 4)};
    mesh.solids.resize(2);
    mesh.solid_parts = {1, 1};
    for (int e = 0; e < 2; ++e) {
        mesh.solids[e].id = e + 1;
        mesh.solids[e].type = ElementType::SOLID;
        mesh.solids[e].material_id = 1;
        for (int k = 0; k < 8; ++k) mesh.solids[e].node_ids.push_back(4 * e + k + 1);
    }
    mesh.num_solids = 2;

    std::vector<data::StateData> states(2);
    for (int s = 0; s < 2; ++s) {
        data::StateData& st = states[s];
        st.time = 0.5 * s;
        st.global_vars.assign(control.NGLBV, 0.0);
        st.node_displacements.resize(36);
        for (int i = 0; i < 12; ++i) {
            st.node_displacements[i * 3 + 0] = mesh.nodes[i].x;
            st.node_displacements[i * 3 + 1] = mesh.nodes[i].y;
            st.node_displacements[i * 3 + 2] = mesh.nodes[i].z;
        }
        st.solid_data.assign(2 * 56, 0.0);
        if (s == 0) continue;
        for (int e = 0; e < 2; ++e) {
            for (int k = 0; k < 8; ++k) {
                double* w = &st.solid_data[static_cast<size_t>(e) * 56 + static_cast<size_t>(k) * 7];
                w[0] = sxx(e, k);
                w[6] = eps(e, k);
            }
        }
    }
    writer::D3plotWriter w(path);
    w.setControlData(control);
    w.setMesh(mesh);
    w.setStates(states);
    return w.write() == ErrorCode::SUCCESS;
}

const char* kQty[] = {"von_mises", "x_stress", "pressure", "plastic_strain"};

void checkPoints(const std::vector<ResultDataPoint>& pts, data::IpMode m, const std::string& who) {
    std::map<int, const ResultDataPoint*> byElem;
    for (const auto& p : pts) {
        if (p.state_index == 1) byElem[p.element_id] = &p;
    }
    expect(byElem.size() == 2, who + " — 상태 1 의 요소 둘");
    for (int e = 0; e < 2; ++e) {
        const auto it = byElem.find(e + 1);
        if (it == byElem.end()) continue;
        const Want w = want(e, m);
        const double vals[4] = {w.vm, w.x, w.p, w.ep};
        for (int q = 0; q < 4; ++q) {
            const auto v = it->second->values.find(kQty[q]);
            expect(v != it->second->values.end(), who + " " + kQty[q] + " 이 있다");
            if (v != it->second->values.end()) {
                expectNear(v->second, vals[q], who + " " + data::ipModeName(m) + " 요소 " + std::to_string(e + 1) + " " + kQty[q]);
            }
        }
    }
}

}  // namespace

int main() {
    std::printf("내보내기 적분점 선택지 — first · max · mean\n");

    // 1. 축약 함수 — 메모리 블록
    {
        data::ControlData c;
        c.NV3D = 56;
        c.NEIPH = 0;
        c.IOSOL[0] = c.IOSOL[1] = 1;
        const data::SolidIpLayout L = data::SolidIpLayout::from(c);
        expect(L.nip == 8 && L.stride == 7, "배치 — 여덟 자리 · 자리 7 워드");
        std::vector<double> blk(56, 0.0);
        for (int k = 0; k < 8; ++k) { blk[k * 7] = sxx(0, k); blk[k * 7 + 6] = eps(0, k); }
        const auto x = [](const double* p) { return p[0]; };
        expectNear(data::solidIpReduce(blk.data(), L, data::IpMode::First, x), 100.0, "축약 first");
        expectNear(data::solidIpReduce(blk.data(), L, data::IpMode::Max, x), 170.0, "축약 max");
        expectNear(data::solidIpReduce(blk.data(), L, data::IpMode::Mean, x), 135.0, "축약 mean");
        data::IpMode m;
        expect(data::ipModeFromString("MAX", m) && m == data::IpMode::Max && !data::ipModeFromString("avg", m), "이름 → 방식");
    }

    const fs::path dir = fs::temp_directory_path() / "kood3plot_test_ip_mode_export";
    fs::remove_all(dir);
    fs::create_directories(dir);
    const std::string d3 = (dir / "d3plot").string();
    expect(writeDeck(d3), "덱 쓰기");

    for (data::IpMode m : {data::IpMode::First, data::IpMode::Max, data::IpMode::Mean}) {
        // 2. D3plotQuery
        {
            D3plotReader reader(d3);
            expect(reader.open() == ErrorCode::SUCCESS, "덱 열기");
            D3plotQuery q(reader);
            q.selectAllParts().selectQuantities({"von_mises", "x_stress", "pressure", "plastic_strain"}).selectTime({1}).ipMode(m);
            const QueryResult r = q.execute();
            checkPoints(r.getDataPoints(), m, "D3plotQuery");
        }
        // 3. StreamingQuery
        {
            D3plotReader reader(d3);
            expect(reader.open() == ErrorCode::SUCCESS, "덱 열기");
            StreamingQuery q(reader);
            q.selectAllParts().selectQuantities({"von_mises", "x_stress", "pressure", "plastic_strain"}).selectTime({1}).ipMode(m).reportProgress(false);
            std::vector<ResultDataPoint> pts;
            q.forEach([&](const ResultDataPoint& p, size_t) { pts.push_back(p); return true; });
            checkPoints(pts, m, "StreamingQuery");
        }
    }

    // 4. VTK 변환기 — 메모리 덱을 VTK 로 써서 다시 읽는다(응력 6성분 · ε_p 를 성분마다 줄인다)
    {
        D3plotReader reader(d3);
        expect(reader.open() == ErrorCode::SUCCESS, "덱 열기");
        const data::Mesh mesh = reader.read_mesh();
        const data::ControlData control = reader.get_control_data();
        const data::StateData st = reader.read_state(1);
        for (data::IpMode m : {data::IpMode::First, data::IpMode::Max, data::IpMode::Mean}) {
            converter::D3plotToVtkOptions opt;
            opt.export_stress = true;
            opt.export_plastic_strain = true;
            opt.export_velocity = false;
            opt.ip_mode = m;
            converter::D3plotToVtkConverter conv;
            conv.setOptions(opt);
            const std::string out = (dir / (std::string("s_") + data::ipModeName(m) + ".vtk")).string();
            const auto res = conv.convert(control, mesh, st, out);
            expect(res.success, std::string("VTK 쓰기 ") + data::ipModeName(m) + " — " + res.error_message);
            converter::VtkReader vr(out);
            expect(vr.read() == ErrorCode::SUCCESS, "VTK 읽기");
            const converter::VtkDataArray* stress = nullptr;
            const converter::VtkDataArray* ep = nullptr;
            for (const auto& a : vr.getMesh().cell_data) {
                if (a.name == "stress") stress = &a;
                if (a.name == "effective_plastic_strain") ep = &a;
            }
            expect(stress && ep, "VTK stress · effective_plastic_strain 배열");
            // VTK 작성기는 6성분(Voigt)을 3×3 텐서 9칸으로 쓴다 — 읽은 배열의 성분 수로 건너뛴다(σxx 는 칸 0)
            const size_t nc = stress ? static_cast<size_t>(stress->num_components) : 0;
            if (!stress || !ep || nc == 0 || stress->data.size() < 2 * nc || ep->data.size() < 2) continue;
            for (int e = 0; e < 2; ++e) {
                const Want w = want(e, m);
                expectNear(stress->data[static_cast<size_t>(e) * nc], w.x, std::string("VTK ") + data::ipModeName(m) + " 요소 " + std::to_string(e + 1) + " σxx");
                expectNear(ep->data[static_cast<size_t>(e)], w.ep, std::string("VTK ") + data::ipModeName(m) + " 요소 " + std::to_string(e + 1) + " ε_p");
            }
        }
    }

    // 5. C API — 요소마다 7값(응력 6 · ε_p)
    {
        koo_handle_t h = koo_open(d3.c_str());
        expect(h != nullptr, "C API 열기");
        if (h) {
            std::vector<float> buf(14, -1.0f);
            const int32_t modes[3] = {KOO_IP_FIRST, KOO_IP_MAX, KOO_IP_MEAN};
            const data::IpMode ms[3] = {data::IpMode::First, data::IpMode::Max, data::IpMode::Mean};
            for (int k = 0; k < 3; ++k) {
                expect(koo_read_solid_element_stress(h, 1, modes[k], buf.data(), 14) == KOO_SUCCESS,
                       std::string("C API ") + data::ipModeName(ms[k]) + " 읽기");
                for (int e = 0; e < 2; ++e) {
                    const Want w = want(e, ms[k]);
                    expectNear(buf[static_cast<size_t>(e) * 7], w.x, std::string("C API ") + data::ipModeName(ms[k]) + " 요소 " + std::to_string(e + 1) + " σxx");
                    expectNear(buf[static_cast<size_t>(e) * 7 + 6], w.ep, std::string("C API ") + data::ipModeName(ms[k]) + " 요소 " + std::to_string(e + 1) + " ε_p");
                }
            }
            expect(koo_read_solid_element_stress(h, 1, 7, buf.data(), 14) == KOO_ERROR_INVALID_INDEX, "C API 모르는 방식은 거절");
            expect(koo_read_solid_element_stress(h, 1, KOO_IP_MAX, buf.data(), 13) == KOO_ERROR_OUT_OF_MEMORY, "C API 버퍼가 모자라면 거절");
            koo_close(h);
        }
    }

    fs::remove_all(dir);
    if (g_failed == 0) std::printf("  [OK]   검사 %d개\n", g_checks);
    else std::printf("  [FAIL] %d건(검사 %d개)\n", g_failed, g_checks);
    return g_failed == 0 ? 0 : 1;
}
