# binout 범례 이름을 legend_ids 로 짝짓는지 보는 시험 — rcforc 범례엔 출력 없는 단일면 접촉 이름도 들어 있다
"""LS-DYNA binout 의 rcforc · sleout · matsum 범례(legend)는 80자 칸에 이름을 오른쪽 맞춤으로 늘어놓고,
그 순서의 번호를 legend_ids 에 싣는다. rcforc 는 단일면 접촉처럼 힘을 쓰지 않는 인터페이스의 이름도 범례에 남긴다 —
Test_Impact_A 덱은 legend_ids 28개(171 Body Interaction 포함) · rcforc 번호 27개다. 범례를 rcforc 번호 개수로 나누면
칸이 82자씩 밀려 172 에 「Body Interaction」, 173 에 「Contact_172」 가 붙었다.
"""
import numpy as np

from koo_deep_report.core.binout_reader import _parse_matsum, _parse_rcforc, _parse_sleout


def _legend(names):
    return "".join(f"{n:>70}{'':10}" for n in names)


class _FakeBinout:
    def __init__(self, branches):
        self.branches = branches

    def read(self, branch, var):
        return self.branches[branch][var]


def test_rcforc_names_follow_legend_ids_when_a_contact_has_no_output():
    names = [f"Contact Region {i}" for i in range(1, 26)] + ["Body Interaction", "Contact_172", "Contact_173"]
    legend_ids = list(range(92, 165, 3)) + [171, 172, 173]
    out_ids = [i for i in legend_ids if i != 171]            # 단일면 171 은 rcforc 가 없다
    ids = np.repeat(out_ids, 2)
    n = len(ids)
    f = np.zeros((3, n))
    b = _FakeBinout({"rcforc": {"time": np.array([0.0, 1.0, 2.0]), "ids": ids, "side": np.tile([0, 1], n // 2),
                                "legend": _legend(names), "legend_ids": np.array(legend_ids),
                                "x_force": f, "y_force": f, "z_force": f}})
    got = {r.interface_id: r.name for r in _parse_rcforc(b)}
    assert got[92] == "Contact Region 1" and got[164] == "Contact Region 25"
    assert got[172] == "Contact_172" and got[173] == "Contact_173"


def test_sleout_and_matsum_names_follow_legend_ids():
    b = _FakeBinout({
        "sleout": {"time": np.array([0.0, 1.0]), "ids": np.array([5, 9]), "legend": _legend(["A", "B", "C"]),
                   "legend_ids": np.array([1, 5, 9]), "total_energy": np.zeros((2, 2)), "friction_energy": np.zeros((2, 2))},
        "matsum": {"time": np.array([0.0, 1.0]), "ids": np.array([3, 4]), "legend": _legend(["P2", "P3", "P4"]),
                   "legend_ids": np.array([2, 3, 4]), "internal_energy": np.zeros((2, 2)), "kinetic_energy": np.zeros((2, 2))},
    })
    assert [s.name for s in _parse_sleout(b)] == ["B", "C"]
    assert _parse_matsum(b).part_names == ["P3", "P4"]


def test_without_legend_ids_the_old_split_stays():
    """legend_ids 가 없는 옛 binout — 범례를 번호 개수로 나눈다(예전 꼴)."""
    f = np.zeros((2, 2))
    b = _FakeBinout({"rcforc": {"time": np.array([0.0, 1.0]), "ids": np.array([7, 8]), "side": np.array([0, 0]),
                                "legend": _legend(["X", "Y"]), "x_force": f, "y_force": f, "z_force": f}})
    b.branches["rcforc"]["legend_ids"] = None
    got = {r.interface_id: r.name for r in _parse_rcforc(b)}
    assert got == {7: "X", 8: "Y"}
