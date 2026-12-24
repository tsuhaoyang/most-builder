"""ADR-046：前置圖的檢查（環、atomic 跨 group、列不屬於本表、key 格式、重複歸屬）與 content_hash 規則。"""
from __future__ import annotations

import uuid

import pytest

from ddm_v2.errors.registry import ErrorCode
from ddm_v2.schemas.v2.precedence import (
    CardPos,
    PrecedenceAtomic,
    PrecedenceEdge,
    PrecedenceGroup,
    PrecedenceLayout,
)
from ddm_v2.services.v2.precedence_service import (
    PrecedenceInvalid,
    apply_explicit_level,
    derive_groups_atomics,
    find_cycle,
    validate_graph,
)
from ddm_v2.services.v2.worksheet_revision import content_hash_from_read

pytestmark = pytest.mark.unit

A, B, C, D = (uuid.UUID(int=i) for i in (1, 2, 3, 4))
ALL = {A, B, C, D}


def _e(a, b):  # a 要等 b
    return PrecedenceEdge(wi_row_id=a, pred_wi_row_id=b)


def _code(excinfo) -> str:
    return str(excinfo.value.detail["code"].value)


def test_find_cycle_none_for_dag_and_diamond() -> None:
    assert find_cycle([(B, A), (C, A), (D, B), (D, C)]) is None


def test_find_cycle_returns_nodes_on_the_loop_only() -> None:
    """A 是環外的入口：回傳只含環上的 B、C、D。"""
    cyc = find_cycle([(B, A), (C, B), (D, C), (B, D)])
    assert cyc is not None and set(cyc) == {B, C, D}


def test_find_cycle_self_loop() -> None:
    assert find_cycle([(A, A)]) == [A]


def test_valid_graph_passes_and_extra_edges_are_not_flagged() -> None:
    """多餘的線（1→2→3 又拉 1→3）不是錯：系統不清、不報。"""
    validate_graph(ALL, [_e(B, A), _e(C, B), _e(C, A)],
                   [PrecedenceGroup(key="cub1", members=[A, B])],
                   [PrecedenceAtomic(key="wcub1", group="cub1", members=[A, B])])


def test_cycle_error_carries_row_ids() -> None:
    with pytest.raises(PrecedenceInvalid) as ei:
        validate_graph(ALL, [_e(B, A), _e(C, B), _e(A, C)], [], [])
    assert _code(ei) == ErrorCode.PRECEDENCE_CYCLE.value
    assert set(ei.value.detail["wi_row_ids"]) == {str(A), str(B), str(C)}


def test_atomic_members_must_be_in_its_group() -> None:
    groups = [PrecedenceGroup(key="cub1", members=[A]), PrecedenceGroup(key="cub2", members=[B])]
    with pytest.raises(PrecedenceInvalid) as ei:
        validate_graph(ALL, [], groups, [PrecedenceAtomic(key="wcub1", group="cub1", members=[A, B])])
    assert _code(ei) == ErrorCode.ATOMIC_CROSS_GROUP.value
    assert ei.value.detail["wi_row_ids"] == [str(B)]


def test_atomic_without_group_or_with_unknown_group_is_cross_group() -> None:
    for grp in (None, "cub9"):
        with pytest.raises(PrecedenceInvalid) as ei:
            validate_graph(ALL, [], [PrecedenceGroup(key="cub1", members=[A])],
                           [PrecedenceAtomic(key="wcub1", group=grp, members=[A])])
        assert _code(ei) == ErrorCode.ATOMIC_CROSS_GROUP.value


def test_unknown_row_in_edge_group_or_atomic() -> None:
    stranger = uuid.UUID(int=99)
    cases = [
        ([_e(A, stranger)], [], []),
        ([_e(stranger, A)], [], []),
        ([], [PrecedenceGroup(key="cub1", members=[stranger])], []),
    ]
    for edges, groups, atomics in cases:
        with pytest.raises(PrecedenceInvalid) as ei:
            validate_graph(ALL, edges, groups, atomics)
        assert _code(ei) == ErrorCode.PRECEDENCE_ROW_UNKNOWN.value
        assert ei.value.detail["wi_row_ids"] == [str(stranger)]


def test_row_in_two_groups_or_two_atomics() -> None:
    with pytest.raises(PrecedenceInvalid) as ei:
        validate_graph(ALL, [], [PrecedenceGroup(key="cub1", members=[A]), PrecedenceGroup(key="cub2", members=[A])], [])
    assert _code(ei) == ErrorCode.PRECEDENCE_GROUP_INVALID.value and ei.value.detail["reason"] == "two_groups"
    with pytest.raises(PrecedenceInvalid) as ei:
        validate_graph(ALL, [], [PrecedenceGroup(key="cub1", members=[A])],
                       [PrecedenceAtomic(key="wcub1", group="cub1", members=[A]),
                        PrecedenceAtomic(key="wcub2", group="cub1", members=[A])])
    assert _code(ei) == ErrorCode.PRECEDENCE_GROUP_INVALID.value and ei.value.detail["reason"] == "two_atomics"


@pytest.mark.parametrize("key", [
    "cub", "cub0", "cub9000", "cub-1", "sub1", "Cub1", "cub1a", " cub1", "cub01x", "",
    "cub1\n",       # re.match + `$` 會放過結尾換行；fullmatch 不會
    "cub00001",      # 超過 4 位數
    "cub１",         # 全形數字
])
def test_bad_group_key(key: str) -> None:
    with pytest.raises(PrecedenceInvalid) as ei:
        validate_graph(ALL, [], [PrecedenceGroup(key=key, members=[])], [])
    assert _code(ei) == ErrorCode.PRECEDENCE_GROUP_INVALID.value and ei.value.detail["reason"] == "key_format"


@pytest.mark.parametrize("key", ["wcub", "wcub0", "wcub9000", "cub1", "w1"])
def test_bad_atomic_key(key: str) -> None:
    with pytest.raises(PrecedenceInvalid) as ei:
        validate_graph(ALL, [], [PrecedenceGroup(key="cub1", members=[A])],
                       [PrecedenceAtomic(key=key, group="cub1", members=[A])])
    assert _code(ei) == ErrorCode.PRECEDENCE_GROUP_INVALID.value


def test_key_number_bounds_accepted() -> None:
    validate_graph(ALL, [], [PrecedenceGroup(key="cub1", members=[A]), PrecedenceGroup(key="cub8999", members=[B])],
                   [PrecedenceAtomic(key="wcub8999", group="cub8999", members=[B])])


def test_duplicate_keys() -> None:
    with pytest.raises(PrecedenceInvalid) as ei:
        validate_graph(ALL, [], [PrecedenceGroup(key="cub1", members=[A]), PrecedenceGroup(key="cub1", members=[B])], [])
    assert ei.value.detail["reason"] == "duplicate_key"


def test_error_is_in_422_family() -> None:
    from ddm_v2.exceptions import ValidationError

    assert issubclass(PrecedenceInvalid, ValidationError)


# ── level 模式推導 group／atomic ──

def test_derive_groups_only_cub_in_level_mode_and_atomic_group_from_first_member() -> None:
    seq = {A: 1, B: 2, C: 3, D: 4}
    entries = [(A, "sub1", None), (B, "cub2", "wcub1"), (C, "cub2", "wcub1"), (D, "cub10", None)]
    groups, atomics = derive_groups_atomics(entries, seq, cub_only=True)
    assert [(g.key, g.members) for g in groups] == [("cub2", [B, C]), ("cub10", [D])]
    assert [(a.key, a.group, a.members) for a in atomics] == [("wcub1", "cub2", [B, C])]
    all_groups, _ = derive_groups_atomics(entries, seq, cub_only=False)
    assert [g.key for g in all_groups] == ["cub2", "cub10", "sub1"]


def test_derive_atomic_without_cub_has_no_group() -> None:
    _g, atomics = derive_groups_atomics([(A, None, "wcub1")], {A: 1}, cub_only=True)
    assert atomics[0].group is None


# ── 存檔時 explicit 模式保留 group／atomic ──

def test_apply_explicit_level_keeps_existing_group_and_clears_level_fields() -> None:
    from ddm_v2.schemas.v2.worksheet import LevelFieldsIn

    class _R:
        def __init__(self, i, lv):
            self.id, self.level = i, lv

    r_old = _R(A, LevelFieldsIn(countersignature="sub9", worker_cub="wcub7", level="3", ascription="main", order=2,
                                number="1", number_count=2, parent_countersignature="sub1", offline=True, station_pin=2))
    r_new = _R(B, LevelFieldsIn(countersignature="cub5"))
    apply_explicit_level([r_old, r_new], {A: ("cub1", "wcub1")})
    assert (r_old.level.countersignature, r_old.level.worker_cub) == ("cub1", "wcub1")
    assert (r_old.level.level, r_old.level.ascription, r_old.level.order, r_old.level.number,
            r_old.level.number_count, r_old.level.parent_countersignature) == (None,) * 6
    assert r_old.level.offline is True and r_old.level.station_pin == 2  # 其他屬性不動
    assert (r_new.level.countersignature, r_new.level.worker_cub) == (None, None)  # 新列不屬於任何 group


# ── content_hash ──

def _read(**extra):
    return {"allowance_percent": None, "rows": [{"wi_row_id": "r1", "seq_no": 1, "level": {"countersignature": "cub1"}}], **extra}


def test_hash_unchanged_for_level_mode_and_ignores_layout() -> None:
    base = content_hash_from_read(_read())
    assert content_hash_from_read(_read(precedence_mode="level", precedence_edges=[])) == base
    assert content_hash_from_read(_read(precedence_mode="level", precedence_layout={"cards": {"cub1": {"x": 1, "y": 2}}})) == base


def test_hash_includes_mode_and_sorted_edges_when_explicit() -> None:
    e1 = {"wi_row_id": "b", "pred_wi_row_id": "a"}
    e2 = {"wi_row_id": "c", "pred_wi_row_id": "b"}
    base = content_hash_from_read(_read())
    h = content_hash_from_read(_read(precedence_mode="explicit", precedence_edges=[e1, e2]))
    assert h != base
    assert h == content_hash_from_read(_read(precedence_mode="explicit", precedence_edges=[e2, e1]))
    assert h != content_hash_from_read(_read(precedence_mode="explicit", precedence_edges=[e1]))
    assert content_hash_from_read(_read(precedence_mode="explicit", precedence_edges=[])) != base


def test_layout_model_limits() -> None:
    PrecedenceLayout(cards={"cub1": CardPos(x=1, y=2)})
    with pytest.raises(ValueError):
        PrecedenceLayout(cards={"x" * 101: CardPos(x=0, y=0)})
    with pytest.raises(ValueError):
        CardPos(x=float("inf"), y=0)


# ── 審查修正（2026-12-24）：key／規模上限／mixed_groups ──

@pytest.mark.parametrize("key", ["cub1", "wcub12", "cub9999", f"row:{uuid.uuid4()}"])
def test_layout_accepts_known_key_shapes(key: str) -> None:
    PrecedenceLayout(cards={key: CardPos(x=0, y=0)})


@pytest.mark.parametrize("key", [
    "k", "cub", "cub1\n", "cub12345", "sub1", "Cub1", "row:", "row:not-a-uuid", f"row:{uuid.uuid4()}x", "__proto__", "x" * 100,
])
def test_layout_rejects_unknown_key_shapes(key: str) -> None:
    with pytest.raises(ValueError):
        PrecedenceLayout(cards={key: CardPos(x=0, y=0)})


def test_put_body_caps() -> None:
    from pydantic import ValidationError as PydanticError

    from ddm_v2.schemas.v2.precedence import MAX_EDGES, MAX_GROUPS, MAX_MEMBERS, PrecedencePut

    PrecedencePut(expected_revision_no=2_147_483_647)
    with pytest.raises(PydanticError):
        PrecedencePut(expected_revision_no=2_147_483_648)
    with pytest.raises(PydanticError):
        PrecedencePut(expected_revision_no=1, groups=[PrecedenceGroup(key="cub1234567890123", members=[])])
    with pytest.raises(PydanticError):
        PrecedencePut.model_validate({"expected_revision_no": 1, "edges": [{"wi_row_id": str(A), "pred_wi_row_id": str(B)}] * (MAX_EDGES + 1)})
    with pytest.raises(PydanticError):
        PrecedencePut.model_validate({"expected_revision_no": 1, "groups": [{"key": "cub1", "members": []}] * (MAX_GROUPS + 1)})
    with pytest.raises(PydanticError):
        PrecedencePut.model_validate({"expected_revision_no": 1, "atomics": [{"key": "wcub1", "members": []}] * (MAX_GROUPS + 1)})
    with pytest.raises(PydanticError):
        PrecedencePut.model_validate({"expected_revision_no": 1, "groups": [{"key": "cub1", "members": [str(A)] * (MAX_MEMBERS + 1)}]})


def test_derive_marks_atomic_spread_over_several_cubs_or_partly_in_cub() -> None:
    seq = {A: 1, B: 2, C: 3, D: 4}
    entries = [(A, "cub1", "wcub1"), (B, "cub2", "wcub1"),  # 跨 cub
               (C, "cub3", "wcub2"), (D, None, "wcub2")]      # 部分在 cub
    _g, atomics = derive_groups_atomics(entries, seq, cub_only=True)
    assert {a.key: a.mixed_groups for a in atomics} == {"wcub1": True, "wcub2": True}


def test_derive_does_not_mark_clean_or_cubless_atomic() -> None:
    seq = {A: 1, B: 2, C: 3, D: 4}
    entries = [(A, "cub1", "wcub1"), (B, "cub1", "wcub1"), (C, None, "wcub2"), (D, None, "wcub2")]
    _g, atomics = derive_groups_atomics(entries, seq, cub_only=True)
    assert {a.key: (a.mixed_groups, a.group) for a in atomics} == {"wcub1": (False, "cub1"), "wcub2": (False, None)}
