"""ADR-043 D1–D3：類別規則、端點規則（純函式）、v2_0063 的類別對應。"""
from __future__ import annotations

import importlib.util
import pathlib
import uuid
from decimal import Decimal
from types import SimpleNamespace

import pytest

from ddm_v2.services.v2 import distance_service as dist
from ddm_v2.services.v2 import vocab_kinds as vk

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(("kind", "zone", "ok"), [
    ("part", "pick", True), ("part", "tool", False), ("part", "fixture", False),
    ("tool", "tool", True), ("tool", "pick", False),
    ("place", "pick", True), ("place", "fixture", True), ("place", "trash", True), ("place", "assembly", True),
    ("hand", "pick", False),
    ("object", "pick", True), ("to", "fixture", True),  # 舊類別名稱照新規則
])
def test_zone_rules(kind, zone, ok):
    assert vk.zone_allowed(kind, zone) is ok


def test_field_kinds_and_defaults():
    assert vk.default_kind("object_vocab_id") == "part"
    assert vk.default_kind("from_vocab_id") == "place" and vk.default_kind("to_vocab_id") == "place"
    assert vk.default_kind("to_vocab_id", " Left Hand ") == "hand"
    assert vk.default_kind("from_vocab_id", "左手") == "hand", "從哪裡也可以是手（從右手交到左手）"
    assert vk.allowed("object_vocab_id", "tool") and not vk.allowed("object_vocab_id", "place")
    assert not vk.allowed("component_vocab_id", "tool") and vk.allowed("to_vocab_id", "hand")
    assert vk.tool_flip("part", "tool") and vk.tool_flip("tool", "place") and not vk.tool_flip("part", "place")


@pytest.mark.parametrize(("role", "seq", "fixture"), [
    ("object", "GM", False), ("object", "CM", True), ("from", "GM", True), ("to", "GM", True), ("to", "CM", True),
])
def test_a_part_is_on_the_product_except_as_the_gm_target(role, seq, fixture):
    assert vk.uses_fixture("part", role, seq) is fixture
    assert vk.uses_fixture("place", role, seq) is False


def _zone(code: str, xyz):
    return SimpleNamespace(id=uuid.uuid4(), dsx_zone_code=code, center_x=Decimal(xyz[0]), center_y=Decimal(xyz[1]),
                           center_z=Decimal(xyz[2]))


def _loc(*fixtures, default=None):
    pick = _zone("PICK", (30, 20, 90))
    zs = {pick.id: pick, **{f.id: f for f in fixtures}}
    types = {pick.id: "pick", **{f.id: "fixture" for f in fixtures}}
    part, old = uuid.uuid4(), uuid.uuid4()
    a = SimpleNamespace(zone_id=pick.id, object_x=None, object_y=None, object_z=None)
    loc = dist.Locator(zs, {part: a}, None, uuid.uuid4(), kinds={part: "part", old: "place"}, merged={old: part},
                       zone_types=types, default_fixture_zone_id=default)
    return loc, part, old, pick


def test_endpoint_rules():
    f1, f2 = _zone("F1", (0, 40, 90)), _zone("F2", (0, 60, 90))
    loc, part, old, pick = _loc(f1)
    assert loc.endpoint("object", part).zone_id == pick.id
    e = loc.endpoint("to", part)
    assert (e.source, e.zone_id) == ("fixture_for_part", f1.id)
    assert loc.endpoint("object", old).zone_id == pick.id, "被合併掉的詞彙用保留者的類別與歸區"
    loc2, part2, *_ = _loc(f1, f2)
    e = loc2.endpoint("to", part2)
    assert (e.point, e.reason, e.needs_ie) == (None, "fixture_ambiguous", True)
    loc3, part3, *_ = _loc(f1, f2, default=f2.id)
    assert loc3.endpoint("to", part3).zone_id == f2.id
    loc4, part4, *_ = _loc()
    e = loc4.endpoint("to", part4)
    assert (e.reason, e.needs_ie) == ("no_fixture_zone", False)


def test_suggestions_never_turn_same_fixture_or_hand_into_numbers():
    f1 = _zone("F1", (0, 40, 90))
    loc, part, *_ = _loc(f1)
    hand = uuid.uuid4()
    loc.kinds[hand] = "hand"
    person = dist.Endpoint("person", point=(0, 0, 95), source="person_offset")
    rows = dist.suggest_row("GM", person=person, origin=loc.endpoint("from", part), destination=loc.endpoint("to", part),
                            threshold_cm=70, ladder_components=0)
    a3 = next(s for s in rows if s.slot == "a3")
    assert (a3.status, a3.reason, a3.distance_cm) == ("needs_ie", "same_fixture_endpoints", None)
    rows = dist.suggest_row("GM", person=person, origin=loc.endpoint("object", part), destination=loc.endpoint("to", hand),
                            threshold_cm=70, ladder_components=0)
    assert {s.slot: (s.status, s.reason) for s in rows}["a3"] == ("needs_ie", "to_hand")
    assert {s.slot: s.status for s in rows}["a0"] == "suggested"
    assert loc.endpoint("from", hand).reason == "from_hand"
    # 產品上的零件 → 放到歸在同一個治具區的地點（「從機殼拆下螺絲放到治具上」）：同一個中心，也不算 0
    jig = uuid.uuid4()
    loc.kinds[jig] = "place"
    loc.assignments[jig] = SimpleNamespace(zone_id=f1.id, object_x=None, object_y=None, object_z=None)
    rows = dist.suggest_row("GM", person=person, origin=loc.endpoint("from", part), destination=loc.endpoint("to", jig),
                            threshold_cm=70, ladder_components=0)
    assert {s.slot: (s.status, s.reason) for s in rows}["a3"] == ("needs_ie", "same_fixture_endpoints")


def _migration():
    p = pathlib.Path(__file__).resolve().parents[2] / "migrations" / "versions_v2" / "v2_0063_vocab_object_categories.py"
    spec = importlib.util.spec_from_file_location("_v2_0063", p)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.mark.parametrize(("kind", "zh", "en", "new"), [
    ("object", "螺絲", None, "part"), ("component", "DIMM", None, "part"), ("tool", "起子", None, "tool"),
    ("from", "料盒", None, "place"), ("to", "治具", None, "place"), ("to", "手", None, "hand"),
    ("to", "機器中文", "hand", "hand"), ("hand", "右手", None, "hand"), ("part", "x", None, "part"),
])
def test_migration_kind_mapping(kind, zh, en, new):
    assert _migration()._new_kind(kind, zh, en) == new


def test_migration_hand_names_match_the_service():
    import ddm_v2.services.v2.vocab_kinds as kinds

    assert _migration().HAND_NAMES == kinds._HAND_NAMES


@pytest.mark.parametrize(("a", "b", "similar"), [
    ("k2x card", "k2x", True), ("k2x", "finished k2x", True), ("slide rail", "completed slide rail", True),
    ("m3", "m3 screw", False),        # 較短者不到 3 個英數字
    ("rail", "guardrail", False),     # 不是完整單字
    ("螺絲盒", "螺絲", True), ("手", "左手", False),  # 中文較短者至少 2 個字
    ("k2x", "k2x", False),            # 相同＝同一個（比對時就對上），不是「相似」
    ("fan", "fan bracket", True),
])
def test_similar_names(a, b, similar):
    from ddm_v2.services.v2.object_carry import similar_names

    assert similar_names(a, b) is similar


def test_m3_needs_no_distance_for_non_ladder_verbs():
    p = dist.Endpoint("person", point=(0, 0, 95), source="person_offset")
    none = dist.Endpoint("to", reason="endpoint_missing")
    s = dist.suggest_slot("m3", p, none, threshold_cm=70, ladder_components=0, m_distance_free=True)
    assert (s.status, s.reason) == ("not_needed", "m_not_ladder"), "按壓、鎖附：TMU 不依距離"
    s = dist.suggest_slot("m3", p, p, threshold_cm=70, ladder_components=0)
    assert (s.status, s.reason) == ("needs_ie", "m_component_missing"), "沒有 M 動作：仍交 IE"
    s = dist.suggest_slot("m3", p, p, threshold_cm=70, ladder_components=0, m_foot=True)
    assert (s.status, s.reason) == ("needs_ie", "m_foot_distance"), "腳步類要距離：交 IE"
    kinds = {"m_press": "fixed", "m_rotate": "rotate", "m_push": "ladder", "m_foot": "foot"}
    assert dist.m_shape({"m3": {"m_components": [{"verb_code": "m_press"}, {"verb_code": "m_rotate"}]}}, kinds) == (0, True, False)
    assert dist.m_shape({"m3": {"m_components": [{"verb_code": "m_foot"}]}}, kinds) == (0, False, True)
    assert dist.m_shape({"m3": {"m_components": [{"verb_code": "m_unknown"}]}}, kinds) == (0, False, False), "不認得：不放行"


def test_cm_without_destination_returns_from_the_object():
    f1 = _zone("F1", (0, 40, 90))
    loc, part, *_ = _loc(f1)
    e = dist.cm_destination(loc, "CM", None, part)
    assert (e.role, e.source, e.zone_id) == ("to", "fixture_for_part", f1.id), "CM 的零件在產品上：A6 從治具區回來"
    assert dist.cm_destination(loc, "GM", None, part).reason == "endpoint_missing", "GM 沒寫到哪裡仍要補"
    # 地點或工具當 CM 目標物、沒寫從哪裡與到哪裡：起點與終點同一點，ladder 的 M3 交 IE（不算 0）
    box = uuid.uuid4()
    loc.kinds[box] = "place"
    loc.assignments[box] = SimpleNamespace(zone_id=f1.id, object_x=None, object_y=None, object_z=None)
    rows = dist.suggest_row("CM", person=dist.Endpoint("person", point=(0, 0, 95), source="person_offset"),
                            origin=loc.endpoint("object", box, "CM"), destination=dist.cm_destination(loc, "CM", None, box),
                            threshold_cm=70, ladder_components=1)
    assert {s.slot: (s.status, s.reason) for s in rows}["m3"] == ("needs_ie", "m_destination_missing")


def test_compute_fingerprint_includes_the_rules_version(monkeypatch):
    from ddm_v2.services.v2 import draft_distance_service as dds

    loc, *_ = _loc()
    a = dds.compute_fingerprint({"cycle": {"seq": "GM"}}, loc, None)
    monkeypatch.setattr(dds, "COMPUTE_RULES_VERSION", "next")
    assert dds.compute_fingerprint({"cycle": {"seq": "GM"}}, loc, None) != a, "規則改了：已算過的草稿要判計算過期"
