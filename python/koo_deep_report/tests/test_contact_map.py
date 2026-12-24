# contact_map 파서를 .k 발췌 tmp_path 픽스처로 검증 (172/173/TIED 92 + 강등 케이스)
"""Tests for contact_map.parse_contact_map.

A minimal keyword excerpt (mirroring Test_Impact_A: CID 172/173 automatic
surface-to-surface + one TIED CID 92 with two single-part segment sets) is
written to tmp_path and the resolution rules are asserted.
"""
from __future__ import annotations

import pytest

from koo_deep_report.core.contact_map import parse_contact_map


# --- minimal keyword excerpt --------------------------------------------------
# PID 1,2 elements feed the two TIED segment sets; PID 24,25 are master parts.
_KEXCERPT = """\
*KEYWORD
*PART
$ part 1
Front\\Metal
         1        13        23
*PART
$ part 2
Front\\Wall
         2        14        24
*PART
Impactor
        24         1        29
*PART
RigidWall
        25         2        30
*ELEMENT_SOLID
       1       1      11      12      13      14      15      16      17      18
       2       1      13      14      15      16      17      18      19      20
       3       2      31      32      33      34      35      36      37      38
       4       2      33      34      35      36      37      38      39      40
*SET_SEGMENT_TITLE
                                                                     SegmentSet1
         1     0.000     0.000     0.000     0.000      MECH         0
        11        12        13        13     0.000     0.000     0.000     0.000
        14        15        16        16     0.000     0.000     0.000     0.000
*SET_SEGMENT_TITLE
                                                                     SegmentSet2
         2     0.000     0.000     0.000     0.000      MECH         0
        31        32        33        33     0.000     0.000     0.000     0.000
        34        35        36        36     0.000     0.000     0.000     0.000
*CONTACT_TIED_SURFACE_TO_SURFACE_OFFSET_ID
$$     CID      NAME
        92                                                        Contact Region
$$    SSID      MSID     SSTYP     MSTYP    SBOXID    MBOXID       SPR       MPR
         1         2         0         0         0         0         1         1
$$      FS        FD        DC        VC       VDC    PENCHK        BT        DT
       0.0       0.0       0.0       0.0      10.0         0       0.0       0.0
*CONTACT_AUTOMATIC_SURFACE_TO_SURFACE_ID
$$     CID      NAME
       172                                                           Contact_172
$$    SSID      MSID     SSTYP     MSTYP    SBOXID    MBOXID       SPR       MPR
         0        25         5         3         0         0         0         0
$$      FS        FD        DC        VC       VDC    PENCHK        BT        DT
       0.3       0.2       0.0       0.0      10.0         1       0.0     1e+20
*CONTACT_AUTOMATIC_SURFACE_TO_SURFACE_ID
$$     CID      NAME
       173                                                           Contact_173
$$    SSID      MSID     SSTYP     MSTYP    SBOXID    MBOXID       SPR       MPR
         0        24         5         3         0         0         0         0
$$      FS        FD        DC        VC       VDC    PENCHK        BT        DT
       0.3       0.2       0.0       0.0      10.0         1       0.0     1e+20
*END
"""

# One TIED card whose segment set spans two parts 50/50 → majority share 0.5
# → demotion to kind="iface".
_KEXCERPT_MIXED = """\
*KEYWORD
*ELEMENT_SOLID
       1       1      11      12      13      14      15      16      17      18
       2       2      21      22      23      24      25      26      27      28
*SET_SEGMENT_TITLE
                                                                        MixedSet
         7     0.000     0.000     0.000     0.000      MECH         0
        11        12        13        13     0.000     0.000     0.000     0.000
        21        22        23        23     0.000     0.000     0.000     0.000
*SET_PART_LIST_TITLE
                                                                        BigSet
         8     0.000     0.000     0.000     0.000      MECH
         1         2
*CONTACT_TIED_SURFACE_TO_SURFACE_OFFSET_ID
$$     CID      NAME
        50                                                          Mixed Region
$$    SSID      MSID     SSTYP     MSTYP    SBOXID    MBOXID       SPR       MPR
         7         8         0         2         0         0         1         1
*END
"""


@pytest.fixture
def kfile(tmp_path):
    p = tmp_path / "excerpt.k"
    p.write_text(_KEXCERPT)
    return p


@pytest.fixture
def kfile_mixed(tmp_path):
    p = tmp_path / "mixed.k"
    p.write_text(_KEXCERPT_MIXED)
    return p


# --- rule 4 (all) + rule 1 (part id direct) ----------------------------------
def test_cid_172_all_slave_part_master(kfile):
    part_names = {24: "Impactor", 25: "RigidWall"}
    cmap = parse_contact_map(kfile, part_names)
    e = cmap.endpoints[172]
    assert e.slave.kind == "all"
    assert e.slave.node_id == "iface:172"
    assert e.master.kind == "part"
    assert e.master.part_id == 25
    assert e.master.node_id == "25"
    assert e.master.name == "RigidWall"
    assert e.confidence == 1.0


def test_cid_173_master_part_24(kfile):
    cmap = parse_contact_map(kfile, {24: "Impactor"})
    e = cmap.endpoints[173]
    assert e.slave.kind == "all"
    assert e.master.kind == "part"
    assert e.master.part_id == 24
    assert e.master.name == "Impactor"
    assert e.confidence == 1.0


# --- rule 3 (segment set majority → single part, share 1.0) ------------------
def test_cid_92_tied_both_parts(kfile):
    cmap = parse_contact_map(kfile, {1: "Front\\Metal", 2: "Front\\Wall"})
    e = cmap.endpoints[92]
    assert e.slave.kind == "part"
    assert e.slave.part_id == 1
    assert e.slave.node_id == "1"
    assert e.slave.name == "Front\\Metal"
    assert e.master.kind == "part"
    assert e.master.part_id == 2
    assert e.master.name == "Front\\Wall"
    assert e.confidence >= 0.9


def test_card_keyword_kept(kfile):
    # 묶임(TIED) 과 맞닿음을 가르려면 카드 이름이 남아야 한다 — 온톨로지 접촉 정의가 쓴다
    cmap = parse_contact_map(kfile, {})
    assert cmap.endpoints[92].keyword == "*CONTACT_TIED_SURFACE_TO_SURFACE_OFFSET_ID"
    assert cmap.endpoints[172].keyword == "*CONTACT_AUTOMATIC_SURFACE_TO_SURFACE_ID"


def test_no_demotions_in_clean_deck(kfile):
    cmap = parse_contact_map(kfile, {})
    demoted = sum(
        1 for e in cmap.endpoints.values()
        if e.slave.kind == "iface" or e.master.kind == "iface"
    )
    assert demoted == 0
    assert len(cmap.endpoints) == 3
    assert cmap.note == ""          # 따라가지 못한 *INCLUDE · 강등이 없으면 적을 것이 없다


# --- part_names fallback ------------------------------------------------------
def test_part_name_fallback_when_missing(kfile):
    cmap = parse_contact_map(kfile, part_names=None)
    e = cmap.endpoints[172]
    assert e.master.name == "Part_25"


# --- rule 2 (set_part multi member → kind="set") + rule 3 low-share demotion --
def test_mixed_set_demotes_and_set_part(kfile_mixed):
    cmap = parse_contact_map(kfile_mixed, {1: "A", 2: "B"})
    e = cmap.endpoints[50]
    # slave: segment set spanning two parts 50/50 → share 0.5 → demoted iface
    assert e.slave.kind == "iface"
    assert e.slave.node_id == "iface:50"
    # master: *SET_PART with 2 members → kind="set"
    assert e.master.kind == "set"
    assert e.master.node_id == "set:8"
    # endpoint confidence = min(0.5 slave, 1.0 master) = 0.5
    assert e.confidence == pytest.approx(0.5, abs=1e-6)
    assert "demoted" in cmap.note


# --- rule 5 (keyword absent) --------------------------------------------------
def test_missing_keyword_file(tmp_path):
    cmap = parse_contact_map(tmp_path / "does_not_exist.k", {})
    assert cmap.endpoints == {}
    assert "not found" in cmap.note


# --- LS-DYNA 고정폭(10칸) 카드 ----------------------------------------------------
# LS-PrePost 는 세트 첫 카드의 DA1..DA4 를 칸 사이 공백 없이 쓴다(`10.0000e+000.0000e+00…`). 공백으로만 나누면
# SID 를 못 읽어 세트를 잃고 그 접촉은 iface 로 강등됐다. 접촉 카드 1 의 빈 칸(단일면 접촉의 MSID · MSTYP)은
# 공백으로 나누면 뒤 필드가 앞으로 당겨져 SSTYP 를 MSID 로 읽었다. 요소 카드(8칸)는 종전대로 읽는다.
_KEXCERPT_FIXED = """\
*KEYWORD
*ELEMENT_SOLID
       1       1      11      12      13      14      15      16      17      18
       2       2      21      22      23      24      25      26      27      28
*SET_SEGMENT_TITLE
                                                                     SegmentSet1
         10.0000e+000.0000e+000.0000e+000.0000e+00      MECH         0
        11        12        13        13     0.000     0.000     0.000     0.000
*SET_PART_LIST
         80.0000e+000.0000e+000.0000e+000.0000e+00
         1         2
*CONTACT_TIED_SURFACE_TO_SURFACE_OFFSET_ID
        60                                                         Fixed Region
         1         8         0         2         0         0         1         1
*CONTACT_AUTOMATIC_SINGLE_SURFACE_ID
        61                                                          Single Body
         2                   3
*END
"""


@pytest.fixture
def kfile_fixed(tmp_path):
    p = tmp_path / "fixed.k"
    p.write_text(_KEXCERPT_FIXED)
    return p


def test_packed_set_first_cards(kfile_fixed):
    cmap = parse_contact_map(kfile_fixed, {1: "A", 2: "B"})
    e = cmap.endpoints[60]
    assert e.slave.kind == "part" and e.slave.part_id == 1, e.slave   # 세그먼트 세트 1 → 파트 1
    assert e.master.kind == "set" and e.master.node_id == "set:8", e.master
    assert "demoted" not in cmap.note


def test_blank_contact_fields_keep_positions(kfile_fixed):
    cmap = parse_contact_map(kfile_fixed, {1: "A", 2: "B"})
    e = cmap.endpoints[61]
    assert e.slave.kind == "part" and e.slave.part_id == 2, e.slave   # SSID 2 · SSTYP 3(파트 번호)
    assert e.master.kind == "all", e.master                          # MSID · MSTYP 빈 칸 → 0


# --- 접촉 머리 카드(CID I10 · HEADING A70) — 번호에 이름이 붙은 고정폭 ------------------------
# `         1Dent Indenter to Cell` 는 LS-DYNA 가 읽는 정상 카드다. 공백으로만 나누면 번호를 못 읽어 접촉을 통째로 버렸다
# (case_dent_stacked_shell_airbag: 인터페이스 넷이 모두 「파트쌍 아님」).
_HEAD = """\
*KEYWORD
*CONTACT_AUTOMATIC_SURFACE_TO_SURFACE_ID
{head}
        11        12         3         3         0         0         0         0
*END
"""


@pytest.mark.parametrize("head, cid, name", [
    ("         1Dent Indenter to Cell", 1, "Dent Indenter to Cell"),
    ("       501Pouch 2 to Stack", 501, "Pouch 2 to Stack"),
    ("        92                                                        Contact Region", 92, "Contact Region"),
    ("5 Contact Region", 5, "Contact Region"),          # 칸에 맞지 않게 공백으로 나눈 꼴
    ("7,Free Format Name", 7, "Free Format Name"),
    ("        33", 33, "Contact_33"),
])
def test_heading_fixed_width(tmp_path, head, cid, name):
    p = tmp_path / "h.k"
    p.write_text(_HEAD.format(head=head))
    cmap = parse_contact_map(p, {11: "A", 12: "B"})
    assert set(cmap.endpoints) == {cid}
    e = cmap.endpoints[cid]
    assert e.name == name and e.slave.part_id == 11 and e.master.part_id == 12


def test_unreadable_heading_is_reported(tmp_path):
    p = tmp_path / "h.k"
    p.write_text(_HEAD.format(head="abc"))
    cmap = parse_contact_map(p, {})
    assert cmap.endpoints == {} and "heading" in cmap.note


# --- *INCLUDE — 파트 이름은 따라가면서 접촉은 안 따라가면 힘만 있고 짝이 없다 ---------------------
def test_include_followed(tmp_path):
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "contacts.k").write_text(
        "*CONTACT_AUTOMATIC_SURFACE_TO_SURFACE_ID\n         3In Include\n"
        "        11         9         3         2         0         0         0         0\n*INCLUDE\nsets.k\n*END\n")
    (tmp_path / "sub" / "sets.k").write_text("*SET_PART_LIST\n         9\n        12\n")
    p = tmp_path / "main.k"
    p.write_text("*KEYWORD\n*INCLUDE\nsub/contacts.k\nmissing.k\n*INCLUDE_TRANSFORM\nmoved.k\n*END\n")
    cmap = parse_contact_map(p, {})
    e = cmap.endpoints[3]
    assert e.slave.part_id == 11 and e.master.part_id == 12
    assert "missing.k" in cmap.note and "*INCLUDE_TRANSFORM" in cmap.note
    assert "not tracked" not in cmap.note


# --- 번호 없는 접촉 — LS-DYNA 는 덱에 나온 차례를 번호로 쓴다(R16 매뉴얼 *CONTACT ID Card, 실측 rcforc ids) ----
def _c(kw, a, b, head=None):
    return f"*{kw}\n" + (head + "\n" if head else "") + f"{a:10d}{b:10d}         3         3\n"


def test_unnumbered_contacts_get_sequence_id(tmp_path):
    p = tmp_path / "n.k"
    p.write_text("*KEYWORD\n" + _c("CONTACT_AUTOMATIC_SURFACE_TO_SURFACE", 1, 2)
                 + _c("CONTACT_AUTOMATIC_SURFACE_TO_SURFACE_TIEBREAK", 3, 4) + "*END\n")
    cmap = parse_contact_map(p, {})
    assert {c: (e.slave.part_id, e.master.part_id) for c, e in cmap.endpoints.items()} == {1: (1, 2), 2: (3, 4)}


def test_unnumbered_among_numbered(tmp_path):
    # case_dent_wound_t-1_sfsat4 의 꼴 — 번호 1 · 3 · 2 뒤의 번호 없는 넷째가 rcforc 에서 4 다
    p = tmp_path / "n.k"
    p.write_text("*KEYWORD\n" + _c("CONTACT_AUTOMATIC_SURFACE_TO_SURFACE_ID", 1, 2, "         1a")
                 + _c("CONTACT_AUTOMATIC_SURFACE_TO_SURFACE_ID", 3, 4, "         3b")
                 + _c("CONTACT_AUTOMATIC_SURFACE_TO_SURFACE_ID", 5, 6, "         2c")
                 + _c("CONTACT_AUTOMATIC_SURFACE_TO_SURFACE_TIEBREAK", 7, 8) + "*END\n")
    assert parse_contact_map(p, {}).endpoints[4].slave.part_id == 7


def test_unnumbered_id_taken_is_not_guessed(tmp_path):
    # 차례 번호(1)를 다른 접촉이 이미 쓰면 어느 번호가 되는지 근거가 없다 — 짝짓지 않고 알린다
    p = tmp_path / "n.k"
    p.write_text("*KEYWORD\n" + _c("CONTACT_AUTOMATIC_SURFACE_TO_SURFACE", 7, 8)
                 + _c("CONTACT_AUTOMATIC_SURFACE_TO_SURFACE_ID", 1, 2, "         1a") + "*END\n")
    cmap = parse_contact_map(p, {})
    assert set(cmap.endpoints) == {1} and cmap.endpoints[1].slave.part_id == 1
    assert "no CID" in cmap.note


# --- MPP 옵션 — 카드 1 앞에 MPP 카드가 한두 장 더 있다 ------------------------------------------
@pytest.mark.parametrize("kw", ["CONTACT_AUTOMATIC_SURFACE_TO_SURFACE_MPP_ID", "CONTACT_AUTOMATIC_SURFACE_TO_SURFACE_ID_MPP"])
@pytest.mark.parametrize("second", ["", "&                  0       1.0         1\n"])
def test_mpp_cards_skipped(tmp_path, kw, second):
    p = tmp_path / "m.k"
    p.write_text(f"*KEYWORD\n*{kw}\n         6Mpp\n         1       200         0         3         2     1.005\n{second}"
                 "        11        12         3         3\n*END\n")
    e = parse_contact_map(p, {}).endpoints[6]
    assert e.slave.part_id == 11 and e.master.part_id == 12


# --- 10절점 요소 — 첫 줄은 EID PID 둘뿐이고 절점은 다음 줄 -------------------------------------
def test_ten_node_solid_two_line_cards(tmp_path):
    p = tmp_path / "t.k"
    p.write_text("*KEYWORD\n*ELEMENT_SOLID (ten nodes format)\n       1       5\n"
                 "      11      12      13      14      15      16      17      18      19      20\n"
                 "*ELEMENT_SOLID\n       2       610000001100000021000000310000004\n"
                 "*SET_SEGMENT\n         1\n        11        12        13        14\n        15        16        17        17\n"
                 "*SET_SEGMENT\n         2\n  10000001  10000002  10000003  10000004\n"
                 "*CONTACT_TIED_SURFACE_TO_SURFACE_ID\n         8Tet\n         1         2         0         0\n*END\n")
    e = parse_contact_map(p, {}).endpoints[8]
    assert e.slave.part_id == 5 and e.master.part_id == 6 and e.confidence == 1.0


def test_thick_shell_segments_vote(tmp_path):
    p = tmp_path / "ts.k"
    p.write_text("*KEYWORD\n*ELEMENT_TSHELL\n       1       9      11      12      13      14      15      16      17      18\n"
                 "*SET_SEGMENT\n         1\n        11        12        13        14\n"
                 "*CONTACT_TIED_SURFACE_TO_SURFACE_ID\n         8Tshell\n         1         3         0         3\n*END\n")
    assert parse_contact_map(p, {}).endpoints[8].slave.part_id == 9
