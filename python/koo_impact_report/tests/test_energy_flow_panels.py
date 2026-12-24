# s3 에너지 흐름 패널(그래프 배치 · 누적 흐름 · 보존 검사)이 잰 값을 그대로 보이는지 보는 시험
"""실측 Test_Impact_A(접촉이 있던 9개 위치)에서 드러난 결함을 막는다.

- 임팩터에서 이어지지 않은 노드가 depth 99 로 반지름 7000 px 에 놓여 화면에 2개만 보였다.
- 일(work)과 충격량(impulse)이 한 막대 축에 단위 없이 섞였다.
- 보존 검사의 소산을 '나머지' 로 정해 잔차가 늘 0 % 였다(glstat 총에너지는 12~22 % 늘었다).
- 위치를 바꿀 때마다 PLAY 버튼에 처리기가 하나씩 더 걸려 클릭이 상쇄됐다.
- 에너지 단위가 J 로 박혀 ton-mm-s 덱의 201 mJ 가 201 J 로 읽혔다.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from koo_impact_report.report.assets.js_core import _JS_HEAD  # noqa: E402
from koo_impact_report.report.sections.s3_verdict import _JS_S3  # noqa: E402

NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="node 없음")

_HARNESS = r"""
class _N {
  constructor(tag) {
    this.tag = tag; this.children = []; this.style = {}; this._attr = {}; this._t = ''; this._html = '';
    this._ev = {}; this.dataset = {}; this._cls = new Set();
    this.classList = { add: c => this._cls.add(c), remove: c => this._cls.delete(c),
                       toggle: (c, on) => on ? this._cls.add(c) : this._cls.delete(c), contains: c => this._cls.has(c) };
  }
  setAttribute(k, v) { this._attr[k] = v; }
  getAttribute(k) { return this._attr[k]; }
  addEventListener(t, f) { (this._ev[t] = this._ev[t] || []).push(f); }
  fire(t) { for (const f of (this._ev[t] || [])) f.call(this, {}); }
  appendChild(c) { this.children.push(c); return c; }
  removeChild(c) { this.children = this.children.filter(x => x !== c); return c; }
  get firstChild() { return this.children.length ? this.children[0] : null; }
  querySelector() { return null; }
  querySelectorAll() { return []; }
  getBoundingClientRect() { return _shown ? { width: 789, height: 420, left: 0, top: 0 } : { width: 0, height: 0, left: 0, top: 0 }; }
  getContext() { return new Proxy({}, { get: (o, k) => (k in o ? o[k] : () => {}), set: (o, k, v) => { o[k] = v; return true; } }); }
  set textContent(v) { this._t = String(v); this.children = []; }
  get textContent() { return this._t + this.children.map(c => c.textContent).join(''); }
  set innerHTML(v) { this._html = String(v); this._t = ''; this.children = []; }
  get innerHTML() { return this._html; }
}
const _nodes = {};
function _node(id) { if (!_nodes[id]) _nodes[id] = new _N('div'); return _nodes[id]; }
const document = {
  createElement: (t) => new _N(t), createElementNS: (ns, t) => new _N(t),
  createTextNode: (t) => { const n = new _N('#text'); n._t = String(t); return n; },
  getElementById: (id) => _node(id), querySelector: () => null, querySelectorAll: () => [],
};
let _shown = true, _onSize = null;
const window = { devicePixelRatio: 1, addEventListener(t, f) { if (t === 'resize') _onSize = f; } };
const requestAnimationFrame = () => 0;
function canvasZoomPan() { return null; }

__JS__

const out = {};
initEnergyGraph();
const _r = {};
for (const id in EG.nodes_pos) _r[id] = [EG.nodes_pos[id].x, EG.nodes_pos[id].y];
out.pos = _r;
const play = _node('eg-play');
out.play = [];
for (let i = 0; i < 3; i++) {
  if (i) initEnergyGraph();
  EG.playing = false; play.fire('click'); out.play.push(EG.playing);
}
_shown = false; initEnergyGraph(); _shown = true; _onSize();
out.reopened = [EG.canvas.width, EG.canvas.height, Object.values(EG.nodes_pos).reduce((m, p) => Math.max(m, Math.hypot(p.x, p.y)), 0)];
initSankey();
out.sankey = _node('sankey-rows').children.map(r => ({
  text: r.textContent,
  bar: ((r.children.find(c => c._attr['class'] === 'bar') || { style: {} }).style.width) || null,
}));
initConservation();
out.cons = ['consKE', 'consIE', 'consDISS', 'consRES'].map(i => _node(i).textContent);
out.consUnits = ['consKEUnit', 'consIEUnit', 'consDISSUnit'].map(i => _node(i).textContent);
initSunburst();
out.sun = _node('sunburst-svg').textContent;
out.sunNote = _node('sunburst-note').textContent;
EG.t_idx = 1; renderEG();
out.t = _node('eg-t').textContent;
initEnergyResidence();
out.res = _node('efd-residence-svg').textContent;
console.log(JSON.stringify(out));
"""

UNITS = {"time": "s", "energy": "mJ", "force": "N"}


def _node(nid, ke, ie, imp=False):
    return {"id": nid, "name": nid, "is_impactor": imp, "ke": ke, "ie": ie, "t": [0.0, 5e-4, 1e-3]}


def _edge(src, dst, cid, f, imp, w, total_w):
    return {"src": src, "dst": dst, "cid": cid, "name": "", "conf": 1.0, "t": [0.0, 5e-4, 1e-3],
            "f": f, "imp": imp, "w": w, "peak_f": max(f), "total_imp": imp[-1], "total_w": total_w}


def _flow(diss=30.0):
    """임팩터 → 접촉 노드까지만 이어지고 파트 6개는 이어지지 않은 실측과 같은 모양."""
    nodes = [_node("Imp", [100.0, 60.0, 50.0], [0.0, 1.0, 2.0], imp=True)]
    nodes += [_node(f"P{i}", [0.0, 1.0, 5.0], [0.0, 1.0, 1.0]) for i in range(6)]
    nodes.append({"id": "iface:173", "name": "Contact_173", "is_impactor": False, "ke": [], "ie": [], "t": []})
    edges = [
        _edge("Imp", "iface:173", 173, [0.0, 900.0, 0.0], [0.0, 0.05, 0.0826], [], 0.0),
        _edge("P0", "P1", 1, [0.0, 500.0, 100.0], [0.0, 0.02, 0.04], [0.0, 4.0, 7.25], 7.25),
        _edge("P2", "P3", 2, [0.0, 0.0, 300.0], [0.0, 0.0, 0.03], [0.0, 0.0, -2.5], -2.5),
    ]
    return {"ke_init": 100.0, "ke_final": 50.0, "dissipated": diss, "nodes": nodes, "edges": edges,
            "depth_map": {"Imp": 0, "iface:173": 1}, "propagation_order": []}


def _run(tmp_path, flow, units=UNITS):
    data = {"parts": [], "faces": [], "results": [], "device_bbox": None, "unit_labels": units,
            "energy_flows": {"A": flow}, "energy_conservation_tolerance": None}
    js = _JS_HEAD.replace("__PAYLOAD__", json.dumps(data)) + _JS_S3
    script = tmp_path / "h.js"
    script.write_text(_HARNESS.replace("__JS__", js), encoding="utf-8")
    res = subprocess.run([NODE, str(script)], capture_output=True, text=True)
    assert res.returncode == 0, res.stderr
    return json.loads(res.stdout.strip().splitlines()[-1])


@pytest.fixture()
def out(tmp_path):
    return _run(tmp_path, _flow())


def test_every_node_is_inside_the_canvas(out):
    """캔버스 789×420 안에 모든 노드가 들어온다 — 이어지지 않은 파트도."""
    assert len(out["pos"]) == 8
    for nid, (x, y) in out["pos"].items():
        assert abs(x) < 789 / 2 - 20 and abs(y) < 420 / 2 - 20, (nid, x, y)


def test_unreached_nodes_sit_outside_the_reached_rings(out):
    r = {k: (x * x + y * y) ** 0.5 for k, (x, y) in out["pos"].items()}
    assert r["Imp"] == 0 < r["iface:173"]
    assert all(r[f"P{i}"] > r["iface:173"] for i in range(6))


def test_deep_chain_also_fits(tmp_path):
    flow = _flow()
    flow["depth_map"].update({f"P{i}": i + 2 for i in range(6)})
    for nid, (x, y) in _run(tmp_path, flow)["pos"].items():
        assert abs(x) < 789 / 2 - 20 and abs(y) < 420 / 2 - 20, (nid, x, y)


def test_play_works_after_changing_position(out):
    assert out["play"] == [True, True, True]


def test_graph_comes_back_after_position_change_on_hidden_page(out):
    """다른 페이지에서 위치를 바꾸고 돌아와도(activateTab 이 resize 를 쏜다) 배치가 새 크기에 맞는다."""
    assert out["reopened"][:2] == [789, 420] and out["reopened"][2] > 150


def test_work_and_impulse_do_not_share_an_axis(out):
    rows = [r for r in out["sankey"] if r["bar"]]
    work = [r for r in rows if "P0" in r["text"] or "P2" in r["text"]]
    imp = [r for r in rows if "Contact_173" in r["text"]]
    assert "7.25 mJ" in work[0]["text"] and "-2.50 mJ" in work[1]["text"]
    assert "N·s" in imp[0]["text"] and "mJ" not in imp[0]["text"]
    # 충격량만 있는 접촉은 자기 묶음의 최댓값이라 막대가 꽉 찬다(일의 최댓값과 견주지 않는다).
    assert work[0]["bar"] == "100%" and imp[0]["bar"] == "100%"


def test_residual_uses_measured_dissipation(out):
    # IE 6·1 + 임팩터 2 = 8, KE 50 + 6·5 = 80, 소산 30 → 합 118, 초기 100 보다 18 % 많다.
    assert out["cons"][1].startswith("8.00")
    assert out["cons"][2].startswith("30.00")
    assert out["cons"][3] == "+18.00 %"


def test_residual_is_signed_when_energy_is_missing(tmp_path):
    assert _run(tmp_path, _flow(diss=2.0))["cons"][3] == "-10.00 %"


def test_negative_contact_energy_is_shown_as_is(tmp_path):
    """접촉이 에너지를 만들어 낸 런 — 0 으로 접지 않는다."""
    o = _run(tmp_path, _flow(diss=-5.0))
    assert o["cons"][2].startswith("-5.00") and o["cons"][3] == "-17.00 %"
    assert "NaN" not in o["sun"]


def test_energy_unit_comes_from_the_deck(out):
    assert "100.0 mJ" in out["sun"] and " J" not in out["sun"]
    assert out["consUnits"] == [" (mJ)", " (mJ)", " (mJ)"]
    assert "E (mJ)" in out["res"]
    assert out["t"] == "0.5000 ms"


def test_unknown_unit_is_not_invented(tmp_path):
    o = _run(tmp_path, _flow(), units={})
    assert "mJ" not in json.dumps(o) and " J" not in o["sun"] and "E (" not in o["res"]


def test_sunburst_says_when_the_account_does_not_close(out):
    assert "118" in out["sunNote"]


_CP_HARNESS = _HARNESS[:_HARNESS.index("const out = {};")] + r"""
cpS.metric = 'tw';
const _ctl = _node('cp-controls'); _ctl.querySelector = () => ({});
renderContactProfile();
console.log(JSON.stringify({ svg: _node('cp-svg').innerHTML, ctl: _ctl.innerHTML }));
"""


def _profile(tmp_path, tw):
    data = {"parts": [], "faces": [], "results": [], "device_bbox": None, "unit_labels": UNITS,
            "positions": [{"pos_id": f"P{i}"} for i in range(len(tw))],
            "contact_profile": {"pairs": [{"key": "1>2", "src": "1", "dst": "2", "cid": 1, "name": "",
                                           "resolved": True}], "pf": [tw], "ti": [tw], "tw": [tw]}}
    js = _JS_HEAD.replace("__PAYLOAD__", json.dumps(data)) + _JS_S3
    script = tmp_path / "cp.js"
    script.write_text(_CP_HARNESS.replace("__JS__", js), encoding="utf-8")
    res = subprocess.run([NODE, str(script)], capture_output=True, text=True)
    assert res.returncode == 0, res.stderr
    return json.loads(res.stdout.strip().splitlines()[-1])


def _ys(svg):
    import re
    pts = re.search(r'<polyline points="([^"]+)"', svg).group(1).split()
    return [float(p.split(",")[1]) for p in pts]


def test_negative_work_stays_inside_the_plot(tmp_path):
    """음수 일은 축 아래로 빠져나가지 않는다. 그림 칸은 y 14 ~ 254."""
    ys = _ys(_profile(tmp_path, [4.0, -4.0])["svg"])
    assert ys[0] == 14.0 and ys[1] == 254.0


def test_all_negative_work_is_not_drawn_as_zero(tmp_path):
    ys = _ys(_profile(tmp_path, [-1.0, -4.0])["svg"])
    assert ys[0] < ys[1] == 254.0


def test_lone_point_and_small_ticks_are_visible(tmp_path):
    svg = _profile(tmp_path, [None, 0.08, None])["svg"]
    assert "<circle" in svg and "0.0800" in svg and "0.0400" in svg


def test_profile_metric_units_come_from_the_deck(tmp_path):
    ctl = _profile(tmp_path, [1.0])["ctl"]
    assert "최대 접촉력 (N)" in ctl and "충격량 (N·s)" in ctl and "접촉 일 (mJ)" in ctl
