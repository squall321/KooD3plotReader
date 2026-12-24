# LS-DYNA *CONTACT 카드에서 인터페이스→파트 매핑을 해석하는 파서
"""
contact_map.py — Resolve which parts each *CONTACT interface (CID) connects.

rcforc only records per-interface force time series and carries no part
mapping. This parser bridges that gap by reading the *CONTACT cards of a
keyword (.k) deck and resolving each interface's slave/master side down to a
concrete part (or an honestly-demoted pseudo node when it cannot).

Resolution priority (never invents parts — demotes honestly instead):
  1. SSTYP/MSTYP == 3  → SSID/MSID is a part ID (direct read),      conf 1.0
  2. SSTYP/MSTYP == 2  → *SET_PART: single member → that part,      conf 1.0
                         multiple members → kind="set"
  3. SSTYP/MSTYP == 0  → *SET_SEGMENT: segment nodes → element PID
                         majority vote. top share is confidence;
                         share < 0.9 → demote to kind="iface".
  4. SSTYP == 5 or SSID == 0 → single-surface / ALL → kind="all",   conf 1.0
  5. keyword absent / CID not found → both ends kind="iface",       conf 0.0

  *INCLUDE files are followed (same rule as keyword_parser). *INCLUDE_TRANSFORM
  and other include options are not — their ID offsets are not applied — and are
  listed in `note`, as are include files that could not be found.
  Contacts without a CID take their position in the deck as their ID — the
  LS-DYNA default (manual *CONTACT, ID Card), so rcforc carries the same number.
"""
from __future__ import annotations

from .keyword_fields import card_fields

import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path


# ---------------------------------------------------------------------------
# Return schema — consumed by the P3 energy-flow builder. DO NOT change shape.
# ---------------------------------------------------------------------------
@dataclass
class PartRef:
    kind: str                 # "part" | "set" | "all" | "iface"
    part_id: int | None       # real PID only when kind=="part", else None
    node_id: str              # graph node key: part→str(pid), set→"set:<sid>",
                              #                 all/iface→"iface:<cid>"
    name: str                 # display name


@dataclass
class ContactEndpoint:
    cid: int
    name: str                 # card NAME (or "Contact_<cid>")
    slave: PartRef
    master: PartRef
    confidence: float         # 1.0=direct part id, <1.0=vote share, 0.0=demoted
    keyword: str = ""         # card keyword, e.g. "*CONTACT_TIED_SURFACE_TO_SURFACE_ID"
                              # (tied vs. sliding contact — the force means different things)


@dataclass
class ContactMap:
    endpoints: dict[int, ContactEndpoint] = field(default_factory=dict)
    note: str = ""


# ---------------------------------------------------------------------------
# Field readers
# ---------------------------------------------------------------------------
def _card_fields(line: str) -> list[int | None]:
    """10칸 카드(세트 · 접촉 카드 1)의 정수 필드 — 나누기는 `keyword_fields.card_fields`(공용 규칙).

    세트 첫 카드가 붙어 있어도(`10.0000e+000.0000e+00…`) SID 를 읽고, 접촉 카드 1 의 빈 칸(단일면 접촉의
    MSID · MSTYP)은 None 으로 자리를 지킨다.
    """
    out: list[int | None] = []
    for c in card_fields(line):
        try:
            out.append(int(float(c)) if c else None)
        except ValueError:
            out.append(None)
    return out


def _parse_heading(line: str) -> tuple[int | None, str]:
    """Parse a CID/NAME heading line: leading integer CID, rest is the name.

    NAME may contain spaces (e.g. "Contact Region"), so only the first token
    is taken as the CID and everything after it is the name.
    The card is fixed width (CID I10, HEADING A70), so the name may touch the
    number: `         1Dent Indenter to Cell`.
    """
    if line[:10].strip().isdigit():
        return int(line[:10]), line[10:].strip()
    parts = line.replace(",", " ", 1).split(None, 1)
    if not parts:
        return None, ""
    try:
        cid = int(float(parts[0]))
    except ValueError:
        return None, ""
    name = parts[1].strip() if len(parts) > 1 else ""
    return cid, name


def _is_comment(line: str) -> bool:
    s = line.lstrip()
    return s.startswith("$")


def _skip_comments(lines: list[str], i: int) -> int:
    while i < len(lines) and (not lines[i].strip() or _is_comment(lines[i])):
        i += 1
    return i


# ---------------------------------------------------------------------------
# Raw contact record (pre-resolution)
# ---------------------------------------------------------------------------
@dataclass
class _RawContact:
    cid: int | None           # None → 덱에 번호가 없다(차례로 매긴다)
    name: str
    ssid: int
    sstyp: int
    msid: int
    mstyp: int
    keyword: str = ""


# ---------------------------------------------------------------------------
# Pass 1 — parse *CONTACT, *SET_PART, *SET_SEGMENT (collect wanted nodes)
# ---------------------------------------------------------------------------
def _parse_contact(lines: list[str], i: int, keyword: str) -> tuple[_RawContact | None, int]:
    """Parse one *CONTACT block. Returns (raw, next_index); raw=None if a card is unreadable.

    Consumes up through Card 1 (SSID MSID SSTYP MSTYP ...); the outer loop
    harmlessly skips remaining option cards until the next keyword.
    """
    options = keyword.upper().split()[0].split("_")
    cid, name = None, ""
    if "ID" in options:
        # Heading card: CID + NAME
        i = _skip_comments(lines, i)
        if i >= len(lines):
            return None, i
        cid, name = _parse_heading(lines[i])
        i += 1
        if cid is None:
            return None, i
    if "MPP" in options:
        # MPP 카드 1, 그리고 첫 칸이 & 인 카드가 뒤따르면 MPP 카드 2 — 둘 다 카드 1 앞에 있다
        i = _skip_comments(lines, i) + 1
        i = _skip_comments(lines, i)
        if i < len(lines) and lines[i].startswith("&"):
            i += 1

    # Card 1: SSID MSID SSTYP MSTYP SBOXID MBOXID SPR MPR
    i = _skip_comments(lines, i)
    if i >= len(lines):
        return None, i
    f = _card_fields(lines[i])
    i += 1

    def g(idx: int) -> int:
        return f[idx] if idx < len(f) and f[idx] is not None else 0

    return _RawContact(cid=cid, name=name, ssid=g(0), sstyp=g(2),
                       msid=g(1), mstyp=g(3), keyword=keyword.split()[0]), i


def _parse_set_part(lines: list[str], i: int, has_title: bool,
                    set_part: dict[int, list[int]],
                    set_part_title: dict[int, str]) -> int:
    """Parse *SET_PART[_LIST][_TITLE]: SID line then 8-per-line member PIDs."""
    title = ""
    i = _skip_comments(lines, i)
    if has_title:
        if i < len(lines):
            title = lines[i].strip()
            i += 1
        i = _skip_comments(lines, i)
    if i >= len(lines):
        return i
    # SID line
    sid_fields = _card_fields(lines[i])
    i += 1
    sid = sid_fields[0] if sid_fields and sid_fields[0] is not None else None
    # Member lines until next keyword
    members: list[int] = []
    while i < len(lines):
        s = lines[i]
        if s.lstrip().startswith("*"):
            break
        if s.strip() and not _is_comment(s):
            for v in _card_fields(s):
                if v is not None and v > 0:
                    members.append(v)
        i += 1
    if sid is not None:
        set_part[sid] = members
        set_part_title[sid] = title or f"PartSet_{sid}"
    return i


def _parse_set_segment(lines: list[str], i: int, has_title: bool,
                       seg_sets: dict[int, set[int]],
                       wanted: set[int]) -> int:
    """Parse *SET_SEGMENT[_TITLE]: SID line then segment rows (N1 N2 N3 N4)."""
    i = _skip_comments(lines, i)
    if has_title:
        if i < len(lines):
            i += 1  # title line
        i = _skip_comments(lines, i)
    if i >= len(lines):
        return i
    # SID line (first field = SID; rest are floats + solver string)
    sid_fields = _card_fields(lines[i])
    i += 1
    sid = sid_fields[0] if sid_fields and sid_fields[0] is not None else None
    nodes: set[int] = seg_sets.setdefault(sid, set()) if sid is not None else set()
    # Segment rows until next keyword
    while i < len(lines):
        s = lines[i]
        if s.lstrip().startswith("*"):
            break
        if s.strip() and not _is_comment(s):
            f = _card_fields(s)
            for v in f[:4]:  # N1..N4
                if v is not None and v > 0:
                    nodes.add(v)
                    wanted.add(v)
        i += 1
    return i


# ---------------------------------------------------------------------------
# Pass 2 — stream *ELEMENT_SOLID / *ELEMENT_SHELL, build node→PID for wanted
# ---------------------------------------------------------------------------
def _scan_elements(lines: list[str], wanted: set[int]) -> dict[int, int]:
    """One streaming pass over element cards → {node: pid} for wanted nodes."""
    node2pid: dict[int, int] = {}
    i = 0
    n = len(lines)
    in_element = solid = False
    pid: str | None = None
    while i < n:
        s = lines[i]
        ls = s.lstrip()
        if ls.startswith("*"):
            up = ls.upper()
            solid = up.startswith("*ELEMENT_SOLID")
            in_element = solid or up.startswith(("*ELEMENT_SHELL", "*ELEMENT_TSHELL"))
            pid = None
            i += 1
            continue
        if in_element and s.strip() and not _is_comment(s):
            f = card_fields(s, width=8, max_fields=10)
            if pid is not None:                 # 앞 줄이 EID PID 뿐이었다 — 이 줄은 절점(10절점 꼴)
                nodes, npid, pid = f, pid, None
            elif solid and len(f) == 2:
                pid = f[1]
                i += 1
                continue
            else:
                nodes, npid = f[2:], f[1] if len(f) > 1 else ""
            if npid.isdigit():
                for v in nodes:
                    if v.isdigit() and int(v) in wanted:
                        node2pid.setdefault(int(v), int(npid))
        i += 1
    return node2pid


# ---------------------------------------------------------------------------
# Side resolution
# ---------------------------------------------------------------------------
def _resolve_side(styp: int, sid: int, cid: int, card_name: str,
                  part_names: dict[int, str],
                  set_part: dict[int, list[int]],
                  set_part_title: dict[int, str],
                  seg_vote: dict[int, Counter]) -> tuple[PartRef, float]:
    """Resolve one contact side to a PartRef + side confidence."""
    def part_ref(pid: int, conf: float) -> tuple[PartRef, float]:
        return PartRef(kind="part", part_id=pid, node_id=str(pid),
                       name=part_names.get(pid) or f"Part_{pid}"), conf

    def iface_ref(conf: float) -> tuple[PartRef, float]:
        return PartRef(kind="iface", part_id=None, node_id=f"iface:{cid}",
                       name=card_name), conf

    # Rule 1: part id direct
    if styp == 3:
        return part_ref(sid, 1.0)

    # Rule 2: *SET_PART
    if styp == 2:
        members = set_part.get(sid)
        if members is None:
            return iface_ref(0.0)          # set not found (e.g. *INCLUDE) → demote
        if len(members) == 1:
            return part_ref(members[0], 1.0)
        title = set_part_title.get(sid) or f"PartSet_{sid}"
        return PartRef(kind="set", part_id=None, node_id=f"set:{sid}",
                       name=title), 1.0

    # Rule 4: single surface / ALL
    if styp == 5 or sid == 0:
        return PartRef(kind="all", part_id=None, node_id=f"iface:{cid}",
                       name=card_name), 1.0

    # Rule 3: *SET_SEGMENT majority vote
    if styp == 0:
        vote = seg_vote.get(sid)
        if not vote:
            return iface_ref(0.0)          # no votes (guard-skipped / empty) → demote
        top_pid, top_count = vote.most_common(1)[0]
        total = sum(vote.values())
        share = top_count / total if total else 0.0
        if share >= 0.9:
            return part_ref(top_pid, share)
        return iface_ref(share)

    # Unknown SSTYP → honest demotion
    return iface_ref(0.0)


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------
_WANTED_NODE_LIMIT = 2_000_000

# 카드 1 이 SURFA SURFB … 가 아닌 *CONTACT 키워드 — 접촉 차례에 드는지 매뉴얼에 없어 번호 없는 접촉의 번호를 정할 수 없다
_NOT_INTERFACE_RE = re.compile(
    r"^\*CONTACT_(1D|2D|ADD_WEAR|AUTO_MOVE|COUPLING|ENTITY|EXCLUDE_INTERACTION|GEBOD|GUIDED_CABLE|INTERIOR|RIGID_SURFACE|SPG)")


def _read_deck(path: Path, notes: list[str], seen: set[str]) -> list[str]:
    """덱의 줄들 — 옵션 없는 *INCLUDE 는 그 자리에 펼친다(경로는 부른 파일 기준). 못 따라간 것은 notes 에 적는다."""
    key = str(path.resolve())
    if key in seen:
        return []
    seen.add(key)
    out: list[str] = []
    include = None                  # 읽고 있는 *INCLUDE 키워드
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        s = line.strip()
        if s.startswith("*"):
            include = s.split()[0].upper() if s.upper().startswith("*INCLUDE") else None
            if include is None:
                out.append(line)
            elif include != "*INCLUDE":
                notes.append(f"{include} not followed (ID offsets are not applied)")
        elif include is None:
            out.append(line)
        elif include == "*INCLUDE" and s and not s.startswith("$"):
            target = path.parent / s        # 절대 경로면 그대로다
            if target.is_file():
                out.extend(_read_deck(target, notes, seen))
            else:
                notes.append(f"*INCLUDE file not found: {s}")
    return out


def parse_contact_map(kfile: Path, part_names: dict[int, str] | None = None) -> ContactMap:
    """Parse a keyword deck's *CONTACT cards into a CID → part mapping.

    Args:
        kfile: path to the LS-DYNA keyword (.k) file.
        part_names: {pid: name} already parsed by the caller's keyword_parser.
                    Used for PartRef.name; falls back to "Part_<pid>" when None.

    Returns:
        ContactMap with one ContactEndpoint per resolvable CID. `note` records
        demotions / limitations (includes not followed, giant-deck guard, etc.).
    """
    part_names = part_names or {}
    kfile = Path(kfile)

    if not kfile.exists():
        return ContactMap(note="keyword file not found; interfaces unresolved")

    notes: list[str] = []
    lines = _read_deck(kfile, notes, set())

    contacts: list[tuple[int, _RawContact]] = []
    set_part: dict[int, list[int]] = {}
    set_part_title: dict[int, str] = {}
    seg_sets: dict[int, set[int]] = {}
    wanted: set[int] = set()
    position = 0                    # 접촉 정의의 차례(1부터) — 번호 없는 접촉의 번호
    ambiguous = False
    unmapped = 0
    unreadable = 0

    # --- Pass 1: contacts + sets ---
    i = 0
    n = len(lines)
    while i < n:
        line = lines[i]
        ls = line.lstrip()
        if not ls.startswith("*"):
            i += 1
            continue
        up = ls.upper().rstrip()

        if up.startswith("*CONTACT"):
            has_id = "ID" in up.split()[0].split("_")
            if _NOT_INTERFACE_RE.match(up) and not has_id:
                ambiguous = True
                i += 1
                continue
            position += 1
            raw, i = _parse_contact(lines, i + 1, up)
            if raw is None:
                unreadable += 1
            else:
                contacts.append((position, raw))
            continue

        if up.startswith("*SET_PART"):
            has_title = "_TITLE" in up
            i = _parse_set_part(lines, i + 1, has_title, set_part, set_part_title)
            continue

        if up.startswith("*SET_SEGMENT") and not up.startswith("*SET_SEGMENT_GENERAL"):
            has_title = "_TITLE" in up
            i = _parse_set_segment(lines, i + 1, has_title, seg_sets, wanted)
            continue

        i += 1

    # --- Pass 2: element scan + majority vote (guarded) ---
    seg_vote: dict[int, Counter] = {}
    guard_hit = len(wanted) > _WANTED_NODE_LIMIT
    if wanted and not guard_hit:
        node2pid = _scan_elements(lines, wanted)
        for sid, nodes in seg_sets.items():
            c: Counter = Counter()
            for nd in nodes:
                pid = node2pid.get(nd)
                if pid is not None:
                    c[pid] += 1
            if c:
                seg_vote[sid] = c

    # --- Build endpoints ---
    cmap = ContactMap()
    demoted = 0
    low_share = 0
    taken = {raw.cid for _, raw in contacts if raw.cid is not None}
    for seq, raw in contacts:
        if raw.cid is None:
            if ambiguous or seq in taken:
                unmapped += 1
                continue
            raw.cid = seq
        raw.name = raw.name or f"Contact_{raw.cid}"
        slave, sc = _resolve_side(raw.sstyp, raw.ssid, raw.cid, raw.name,
                                  part_names, set_part, set_part_title, seg_vote)
        master, mc = _resolve_side(raw.mstyp, raw.msid, raw.cid, raw.name,
                                   part_names, set_part, set_part_title, seg_vote)
        conf = min(sc, mc)
        cmap.endpoints[raw.cid] = ContactEndpoint(
            cid=raw.cid, name=raw.name, slave=slave, master=master, confidence=conf,
            keyword=raw.keyword)
        if slave.kind == "iface" or master.kind == "iface":
            demoted += 1
            if 0.0 < conf < 0.9:
                low_share += 1

    # --- Note ---
    if guard_hit:
        notes.append(f"segment-set nodes ({len(wanted)}) exceeded "
                     f"{_WANTED_NODE_LIMIT} guard — majority vote skipped, "
                     f"all *SET_SEGMENT sides demoted")
    if demoted:
        notes.append(f"{demoted} CID(s) demoted to pseudo-node "
                     f"({low_share} by low vote share)")
    if unreadable:
        notes.append(f"{unreadable} *CONTACT card(s) skipped (heading or card 1 unreadable)")
    if unmapped:
        notes.append(f"{unmapped} *CONTACT card(s) with no CID not mapped (their sequence number is not certain)")
    cmap.note = "; ".join(notes)
    return cmap
