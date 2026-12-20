"""v2_0063：物件分三類、同名合併、工時表預設治具（ADR-043 D1–D3 與 §5，Howard 2026-12-20 核可）

1. 詞彙類別改值（每筆原類別存在 `attributes.kind_before_adr043`）：
   `object`、`component` → `part`；`tool` → `tool`；`hand` → `hand`；`from`、`to` → 名稱是「手」類詞的 → `hand`，其餘 → `place`。
2. 同名合併（未刪除的詞彙；名稱任一語言或同義詞正規化後相同，機器譯名不算）：
   - 零件與地點一組比；工具只和工具併、手只和手併（工具與非工具合併會改變 LB 的工具持有判定，不做，依審查建議）。
     正式詞彙之間、正式與候選之間、同 SKU 的候選之間才合併（不同 SKU 的候選不併）；兩筆都有外部碼且不同的不併（列入報告）。
   - 保留者：啟用優先於停用，正式優先於候選，零件優先於地點，再依引用列數多者，再依建立時間。組裡有零件而保留者是地點 →
     保留者改成零件（零件能放進地點能放的每一格，反之不行），列入報告。外部碼不同而整組不併時，同 SKU 同名的候選仍會併（唯一索引）。
   - **已凍結版本不改**：已核准、已退役版本的 `wi_rows` 不改指、`content_hash` 不變。被併掉的詞彙軟刪，記 `attributes.merged_into`
     與 `merged_by_migration`，類別保留自己的；程式依 `merged_into` 找保留者（距離、步驟 3）。
   - 草稿版本：`wi_rows` 五個詞彙欄、`wi_draft_rows.content` 與 `parse_snapshot.objects[*].vocab_id` 改指保留者；
     被改到的工時表 `content_hash` 設為 NULL（下次存檔重算；雜湊只供事件比對，草稿版本不出事件）。
   - `sku_object_zones` 移到保留者；同一設置版本兩者歸不同區 → 保留保留者的，另一筆列入報告。
   - 同義詞合併到保留者的 `attributes.aliases`（上限 50；機器譯名不記）。
   - `wi_row_distance_suggestions`、`wi_row_dsx_suggestions`、`bom_items`、`row_events`（append-only）、`i18n_review_state` 不改寫。
3. 歸區與類別不符（零件不在拿料區、工具不在工具區、手有歸區、或在舊組裝區）：不刪，列入報告；步驟 3 顯示「需重新歸區」。
4. CHECK 只收新類別；候選同名唯一改為零件與地點同一組。
5. `most_worksheets.default_fixture_zone_id`：一個設置版本有多個治具區時，零件在產品上的座標用哪一個（ADR-043 D2）。

報告寫到 log（logger `alembic.v2_0063`）與 `$DDM_MIGRATION_REPORT`（預設 `data/migration-reports/v2_0063-<UTC 時間>.txt`，
權限 0600、不覆蓋既有檔）。

downgrade：拒絕（合併不可逆；ADR-011 的例外，登記在 ADR-043 §5）。回退一律還原備份。跑之前先備份（`make db-backup`）。
"""
from __future__ import annotations

import json
import logging
import os
import re
import unicodedata
from collections import defaultdict
from datetime import datetime, timezone

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID as PG_UUID

revision = "v2_0063"
down_revision = "v2_0062"
branch_labels = None
depends_on = None

log = logging.getLogger("alembic.v2_0063")

ROW_COLS = ("object_vocab_id", "from_vocab_id", "to_vocab_id", "tool_vocab_id", "component_vocab_id")
KIND_MAP = {"object": "part", "component": "part", "tool": "tool", "hand": "hand"}
# 「手」類名稱（與 services/v2/vocab_kinds 相同；migration 凍結自己的一份）
HAND_NAMES = frozenset({"手", "左手", "右手", "雙手", "hand", "hands", "left hand", "right hand", "both hands",
                        "the other hand", "other hand"})
KIND_RANK = {"part": 0, "place": 1, "tool": 2, "hand": 3}
ZONE_RULES = {"part": {"pick"}, "tool": {"tool"}, "place": None, "hand": set()}
MAX_ALIASES = 50
_SPACES = re.compile(r"\s+")


def _clean(text: str) -> str:
    s = unicodedata.normalize("NFKC", text or "")
    s = "".join(" " if unicodedata.category(c) == "Cc" else c for c in s
                if unicodedata.category(c) not in {"Cf", "Cs", "Zl", "Zp"})
    return _SPACES.sub(" ", s).strip()


def _norm(text: str) -> str:
    return _clean(text).lower()


def _new_kind(kind: str, name_zh: str, name_en: str | None) -> str:
    if kind in KIND_MAP:
        return KIND_MAP[kind]
    if kind in ("from", "to"):
        return "hand" if _norm(name_zh) in HAND_NAMES or (name_en and _norm(name_en) in HAND_NAMES) else "place"
    return kind  # 已是新類別


class _UF:
    def __init__(self) -> None:
        self.p: dict = {}

    def find(self, x):
        self.p.setdefault(x, x)
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def union(self, a, b) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.p[rb] = ra


def upgrade() -> None:
    bind = op.get_bind()
    op.execute(sa.text("LOCK TABLE work_vocab_items IN EXCLUSIVE MODE"))

    op.add_column("most_worksheets", sa.Column(
        "default_fixture_zone_id", PG_UUID(as_uuid=True), sa.ForeignKey("sku_zones.id", ondelete="SET NULL"), nullable=True))

    # 舊 CHECK 的名稱在早期 migration 被命名慣例套了兩次（ck_work_vocab_items_ck_work_vocab_items_kind）；兩種都清
    for name in ("ck_work_vocab_items_kind", "ck_work_vocab_items_ck_work_vocab_items_kind"):
        op.execute(sa.text(f"ALTER TABLE work_vocab_items DROP CONSTRAINT IF EXISTS {name}"))
    op.drop_index("uq_work_vocab_items_candidate_name", table_name="work_vocab_items")

    report = merge_and_map(bind)

    op.create_check_constraint(op.f("ck_work_vocab_items_kind"), "work_vocab_items",
                               "kind IN ('part','tool','place','hand')")
    op.create_index(
        "uq_work_vocab_items_candidate_name", "work_vocab_items",
        ["candidate_sku_id", sa.text("(CASE WHEN kind IN ('part','place') THEN 'spatial' ELSE kind END)"),
         sa.text("lower(name_zh)")],
        unique=True, postgresql_where=sa.text("status = 'candidate' AND deleted_at IS NULL"))
    _write_report(report)


def _write_report(report: list[str]) -> None:
    for line in report:
        log.info(line)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = os.environ.get("DDM_MIGRATION_REPORT") or os.path.join("data", "migration-reports", f"v2_0063-{stamp}.txt")
    try:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write("\n".join(report) + "\n")
        log.info("v2_0063 report written to %s", path)
    except OSError as exc:  # 報告寫不出去不擋 migration（log 裡也有）
        log.warning("v2_0063 report not written to %s: %s", path, exc)


def merge_and_map(bind) -> list[str]:
    """類別改值與同名合併（不含 DDL）；回傳報告。抽出來給整合測試在交易內直接呼叫。"""
    report: list[str] = []
    rows = bind.execute(sa.text(
        "SELECT id, kind, name_zh, name_en, attributes, status, candidate_sku_id, deleted_at, created_at, "
        "is_active, external_code FROM work_vocab_items")).mappings().all()
    machine_en = {r[0] for r in bind.execute(sa.text(
        "SELECT scope_key FROM i18n_review_state WHERE entity_type = 'vocab_item' AND field = 'name' "
        "AND source IN ('machine','legacy_seed','untranslated')")).all()}
    items = {r["id"]: dict(r) for r in rows}
    for v in items.values():
        v["attributes"] = dict(v["attributes"] or {})
        v["new_kind"] = _new_kind(v["kind"], v["name_zh"], v["name_en"])

    def identity(v) -> set[str]:
        out = set()
        if not v["attributes"].get("name_zh_machine"):
            out.add(_norm(v["name_zh"]))
        if v["name_en"] and str(v["id"]) not in machine_en:
            out.add(_norm(v["name_en"]))
        for a in v["attributes"].get("aliases") or []:
            if isinstance(a, str) and a.strip():
                out.add(_norm(a))
        out.discard("")
        return out

    # 引用列數（保留者的排序用）
    refs: dict = defaultdict(int)
    for col in ROW_COLS:
        for vid, n in bind.execute(sa.text(f"SELECT {col}, count(*) FROM wi_rows WHERE {col} IS NOT NULL GROUP BY 1")):
            refs[vid] += n
    for (content,) in bind.execute(sa.text("SELECT content FROM wi_draft_rows WHERE status <> 'committed'")):
        for col in ROW_COLS:
            raw = (content or {}).get(col)
            vid = _as_uuid(raw) if raw else None
            if vid is not None:
                refs[vid] += 1

    # 同名分組
    alive = [v for v in items.values() if v["deleted_at"] is None]
    uf = _UF()
    skipped: set = set()
    by_key: dict[tuple[str, str], list] = defaultdict(list)
    for v in alive:
        group = {"hand": "hand", "tool": "tool"}.get(v["new_kind"], "spatial")
        keys = identity(v)
        if v["status"] == "candidate":
            keys.add(_norm(v["name_zh"]))  # 同 SKU 候選：中文名相同一定要併（唯一索引）
        for k in keys:
            by_key[(group, k)].append(v)
    for members in by_key.values():
        for i, a in enumerate(members):
            for b in members[i + 1:]:
                if a["status"] == "candidate" and b["status"] == "candidate":
                    if a["candidate_sku_id"] != b["candidate_sku_id"]:
                        continue
                    if not (identity(a) & identity(b)) and _norm(a["name_zh"]) != _norm(b["name_zh"]):
                        continue
                elif not (identity(a) & identity(b)):
                    continue  # 正式詞彙只依身分名稱併（機器中文碰巧同名不併）
                if a["external_code"] and b["external_code"] and a["external_code"] != b["external_code"]:
                    # 兩個外部系統的碼不同：可能真的是兩個東西，不併，交人判斷（經第三筆連起來的整組檢查見下）
                    skipped.add(tuple(sorted((a["id"], b["id"]), key=str)))
                    continue
                uf.union(a["id"], b["id"])
    comps: dict = defaultdict(list)
    for v in alive:
        comps[uf.find(v["id"])].append(v)

    for a, b in sorted(skipped, key=str):
        report.append(f"外部碼不同未併\t{items[a]['name_zh']}（{items[a]['external_code']}）／"
                      f"{items[b]['name_zh']}（{items[b]['external_code']}）")
    draft_ws = {r[0] for r in bind.execute(sa.text(
        "SELECT w.id FROM most_worksheets w JOIN process_versions pv ON pv.id = w.process_version_id "
        "WHERE pv.status = 'draft'"))}
    now = datetime.now(timezone.utc)
    touched_ws: set = set()
    merges = 0
    groups: list[list[dict]] = []
    for members in comps.values():
        if len(members) < 2:
            continue
        codes = {v["external_code"] for v in members if v["external_code"]}
        if len(codes) > 1:  # 經由第三筆連起來、但外部碼不同：整組不併
            report.append("外部碼不同未併\t" + "／".join(f"{v['name_zh']}（{v['external_code'] or '-'}）" for v in members))
            # 但同 SKU 中文名相同的候選仍要併（新的唯一索引不允許並存）
            by_name: dict = defaultdict(list)
            for v in members:
                if v["status"] == "candidate":
                    by_name[(v["candidate_sku_id"], _norm(v["name_zh"]))].append(v)
            groups += [g for g in by_name.values() if len(g) > 1]
            continue
        groups.append(members)
    for members in groups:
        members.sort(key=lambda v: (not v["is_active"], v["status"] != "active", KIND_RANK.get(v["new_kind"], 9),
                                    -refs.get(v["id"], 0), v["created_at"], str(v["id"])))
        keeper, losers = members[0], members[1:]
        # 有零件在組裡、保留者是地點 → 保留者改成零件：零件能放進地點能放的每一格（從哪裡、到哪裡），反之不行（目標物、元件）
        if keeper["new_kind"] == "place" and any(v["new_kind"] == "part" for v in losers):
            report.append(f"保留者改零件\t「{keeper['name_zh']}」({keeper['id']}) place → part（組裡有零件，避免格位放不下）")
            keeper["new_kind"] = "part"
        for lo in losers:
            merges += 1
            touched_ws |= _repoint(bind, lo["id"], keeper["id"], draft_ws, report)
            _move_zones(bind, lo["id"], keeper["id"], report)
            _add_aliases(keeper, lo, identity, machine_en)
            lo["attributes"].update({"merged_into": str(keeper["id"]), "merged_by_migration": "v2_0063"})
            lo["deleted_at"] = now
            report.append(f"合併\t{lo['kind']}→{lo['new_kind']}「{lo['name_zh']}」({lo['id']}) → "
                          f"{keeper['kind']}→{keeper['new_kind']}「{keeper['name_zh']}」({keeper['id']})")
            if lo["name_en"] and not keeper["name_en"]:
                report.append(f"英文名\t保留者「{keeper['name_zh']}」沒有英文名，被併者有「{lo['name_en']}」（只記成同義詞）")
    for wid in sorted(touched_ws, key=str):
        bind.execute(sa.text("UPDATE most_worksheets SET content_hash = NULL WHERE id = :id"), {"id": wid})

    for v in items.values():
        attrs = v["attributes"]
        if v["kind"] != v["new_kind"]:
            attrs.setdefault("kind_before_adr043", v["kind"])
        params = {"id": v["id"], "kind": v["new_kind"], "attrs": json.dumps(attrs, ensure_ascii=False),
                  "del": v["deleted_at"]}
        bind.execute(sa.text(
            "UPDATE work_vocab_items SET kind = :kind, attributes = CAST(:attrs AS jsonb), "
            "deleted_at = CAST(:del AS timestamptz), "
            "is_active = (CASE WHEN CAST(:del AS timestamptz) IS NULL THEN is_active ELSE false END) WHERE id = :id"), params)

    # 歸區與類別不符
    for vid, name, kind, code, lv in bind.execute(sa.text(
        "SELECT v.id, v.name_zh, v.kind, c.code, oz.layout_version_id FROM sku_object_zones oz "
        "JOIN work_vocab_items v ON v.id = oz.vocab_item_id JOIN sku_zones z ON z.id = oz.zone_id "
        "JOIN zone_categories c ON c.id = z.category_id")):
        rule = ZONE_RULES.get(kind, set())
        if rule is not None and code not in rule:
            report.append(f"需重新歸區\t{kind}「{name}」({vid}) 在 {code}（設置版本 {lv}）")

    report.insert(0, f"v2_0063 {now.isoformat()}：合併 {merges} 筆、改到 {len(touched_ws)} 份草稿工時表")
    return report


def _as_uuid(raw):
    import uuid

    try:
        return uuid.UUID(str(raw))
    except ValueError:
        return None


def _repoint(bind, old, new, draft_ws: set, report: list[str]) -> set:
    touched: set = set()
    if draft_ws:
        for col in ROW_COLS:
            for (wid,) in bind.execute(sa.text(
                f"UPDATE wi_rows SET {col} = :new WHERE {col} = :old AND worksheet_id = ANY(:ws) RETURNING worksheet_id"),
                    {"new": new, "old": old, "ws": list(draft_ws)}):
                touched.add(wid)
    s_old, s_new = str(old), str(new)
    for did, wid, content, snap in bind.execute(sa.text(
        "SELECT id, worksheet_id, content, parse_snapshot FROM wi_draft_rows "
        "WHERE status <> 'committed' AND (content::text LIKE :p OR parse_snapshot::text LIKE :p)"),
            {"p": f"%{s_old}%"}).all():
        if wid not in draft_ws:
            continue
        content = dict(content or {})
        changed = False
        for col in ROW_COLS:
            if content.get(col) == s_old:
                content[col] = s_new
                changed = True
        snap = dict(snap) if snap is not None else None
        if snap is not None and isinstance(snap.get("objects"), dict):
            objs = dict(snap["objects"])
            for k, o in list(objs.items()):
                if isinstance(o, dict) and o.get("vocab_id") == s_old:
                    objs[k] = {**o, "vocab_id": s_new}
                    changed = True
            snap["objects"] = objs
        if changed:
            bind.execute(sa.text("UPDATE wi_draft_rows SET content = CAST(:c AS jsonb), "
                                 "parse_snapshot = CAST(:s AS jsonb) WHERE id = :id"),
                         {"c": json.dumps(content, ensure_ascii=False),
                          "s": json.dumps(snap, ensure_ascii=False) if snap is not None else None, "id": did})
    return touched


def _move_zones(bind, old, new, report: list[str]) -> None:
    for lv, zone in bind.execute(sa.text(
            "SELECT layout_version_id, zone_id FROM sku_object_zones WHERE vocab_item_id = :old"), {"old": old}).all():
        mine = bind.execute(sa.text(
            "SELECT zone_id FROM sku_object_zones WHERE layout_version_id = :lv AND vocab_item_id = :new"),
            {"lv": lv, "new": new}).scalar_one_or_none()
        if mine is None:
            bind.execute(sa.text("UPDATE sku_object_zones SET vocab_item_id = :new "
                                 "WHERE layout_version_id = :lv AND vocab_item_id = :old"),
                         {"new": new, "lv": lv, "old": old})
            continue
        if mine != zone:
            report.append(f"歸區衝突\t{old} 在設置版本 {lv} 歸 {zone}，保留者 {new} 歸 {mine}：保留保留者的")
        bind.execute(sa.text("DELETE FROM sku_object_zones WHERE layout_version_id = :lv AND vocab_item_id = :old"),
                     {"lv": lv, "old": old})


def _add_aliases(keeper: dict, loser: dict, identity, machine_en: set) -> None:
    names = identity(keeper)
    attrs = keeper["attributes"]
    aliases = [a for a in (attrs.get("aliases") or []) if isinstance(a, str)]
    cands = []
    if not loser["attributes"].get("name_zh_machine"):
        cands.append(loser["name_zh"])
    if loser["name_en"] and str(loser["id"]) not in machine_en:
        cands.append(loser["name_en"])
    cands += [a for a in (loser["attributes"].get("aliases") or []) if isinstance(a, str)]
    for n in cands:
        c = _clean(n)[:200]
        if c and _norm(c) not in names and len(aliases) < MAX_ALIASES:
            aliases.append(c)
            names.add(_norm(c))
    if aliases:
        attrs["aliases"] = aliases


def downgrade() -> None:
    raise RuntimeError("v2_0063 downgrade refused: vocabulary merges are irreversible; restore the pre-migration backup.")
