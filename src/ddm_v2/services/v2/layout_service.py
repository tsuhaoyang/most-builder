"""工時表版本的工作站設置版本、DSX session、擷取、工時表釘版（ADR-041 §3.5 修訂；契約 dsx-station-layout-contract.md）。

流程：開 session（`open_session`，DSX 開原始工作站或還原某一版的 `scene`）→ 使用者在嵌入的 DSX 畫面調整 →
「擷取目前設置」（`capture`）把區域、作業員位置、`scene` 拉回來存成該工時表版本的新版本。版本不可變（DB trigger）。
`scene` 是 DSX 自己的場景資料：原樣保存、原樣送回，MOST 不解讀。

工時表只用自己釘住的設置版本（`ensure_pinned` 只讀、不釘版、不回退 SKU 最新版；ADR-047 D1、D6）：未釘版＝「還沒有設置」，
使用者要自己擷取。設置版本屬於工時表版本（`process_version_id`），找設置一律依工時表版本（`*_of_worksheet`）；可改用同一工時表版本的
另一版（`repin`）。開 session 與擷取也以工時表版本為範圍（ADR-047 D2、D5，步驟 3b）：edit 的底是該工時表自己釘的版本，沒釘版就用
DSX 原始工作站（不再以 SKU 最新版為底）；擷取的新版 `version_no` 在該工時表版本內遞增，成功後自動釘到新版。
鎖順序一律「先工時表、再 SKU」，避免互相等待而死結：歸區與改用新版都先鎖工時表（`worksheet_context(lock=True)`，鎖後會重讀版本狀態），
再鎖 SKU（`require_sku(lock=True)`，FOR NO KEY UPDATE，不擋對該 SKU 的子表新增）。擷取只鎖工時表（不鎖 SKU）。

過渡現況（ADR-047，步驟 4 前）：另存新檔（clone）的草稿工時表仍沿用來源工時表版本釘的設置版本（其 `process_version_id` 是來源的）。
工時表「自己釘的版本」一律用 `get_version` 讀（不檢查 `process_version_id`）；只有使用者指定的版本（含 `repin`）才驗屬於本工時表版本。
擷取的新版本仍落在本工時表版本。

DSX session 由 MOST 記在 `layout_sessions`（DSX 的回應不帶工時表）：擷取與關閉都要對得上工時表版本（`process_version_id`）且
`created_by` 等於呼叫者，擷取以記下的底為準；每人同時開的 session 數有上限（DSX 沒有認證，也沒有自己的上限）。
"""
from __future__ import annotations

import hashlib
import json
import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from sqlalchemy import delete, func, or_, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer

from ddm_v2.models.v2.distance import WiRowDistanceSuggestion
from ddm_v2.models.v2.layout import LayoutSession, SkuLayoutVersion
from ddm_v2.models.v2.org import Product, Site, Sku
from ddm_v2.models.v2.worksheet import MostWorksheet, ProcessVersion
from ddm_v2.models.v2.zone import SkuObjectZone, SkuZone, ZoneCategory
from ddm_v2.services.v2.access_rules import can_access, visibility_clause

if TYPE_CHECKING:
    from ddm_v2.auth.deps import CurrentUser
from ddm_v2.services.v2 import dsx_client
from ddm_v2.settings import get_settings

logger = logging.getLogger(__name__)


class SkuNotFound(Exception):
    pass


class LayoutNotFound(Exception):
    pass


class WorksheetNotFound(Exception):
    pass


class LayoutNotInWorksheet(LayoutNotFound):
    """設置版本不屬於這個工時表版本（別份工時表的版本，或 `process_version_id` 為 NULL）。ADR-047 D1。

    `reason` 只寫 log；對外一律和「不存在」同一個回應，不洩漏版本存在與否。
    """

    def __init__(self, layout_id: uuid.UUID, reason: str) -> None:
        super().__init__(str(layout_id))
        self.reason = reason


class NotEditable(Exception):
    """工時表版本已凍結（只有草稿版本能改用新設置）。"""


class ViewNeedsVersion(Exception):
    """檢視歷史設置要指定哪一版。"""


class SessionReadOnly(Exception):
    """這個 session 是唯讀（檢視歷史設置）的，不能存成新版本。"""


class SessionExpired(Exception):
    """DSX 說這個 session 不存在或已逾時。"""


class TooManySessions(Exception):
    """這個使用者在 DSX session 逾時前開太多個了。"""


class DsxDisabled(Exception):
    """DSX 整合開關關著（`DDM_DSX_INTEGRATION_ENABLED`）。"""


class DsxMisconfigured(Exception):
    """DSX 整合開著但設定不完整（沒有 base URL）。"""


# 每人在 SESSION_TTL 內最多開幾個 session；DSX 的 session 逾時建議 1 小時（契約 §1），MOST 記錄留 24 小時再清
MAX_SESSIONS_PER_USER = 10
SESSION_TTL = timedelta(hours=1)
SESSION_KEEP = timedelta(hours=24)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _dsx_settings() -> tuple[str, float]:
    s = get_settings()
    if not s.dsx_integration_enabled:
        raise DsxDisabled("DSX 整合未開啟")
    if not s.dsx_api_base_url:
        raise DsxMisconfigured("DDM_DSX_INTEGRATION_ENABLED=1 但 DDM_DSX_API_BASE_URL 未設定")
    return s.dsx_api_base_url, s.dsx_timeout_s


def point_of(x: Decimal | None, y: Decimal | None, z: Decimal | None) -> dict[str, float] | None:
    if x is None or y is None or z is None:
        return None
    return {"x": float(x), "y": float(y), "z": float(z)}


def operator_point(v: SkuLayoutVersion | None) -> dict[str, Any] | None:
    """版本裡的作業員身體中心（DSX 沒給為 None）。"""
    op = v.operator if v is not None else None
    if not op:
        return None
    return {"code": op["code"], "x": float(op["x"]), "y": float(op["y"]), "z": float(op["z"])}


def zone_out(z: SkuZone) -> dict[str, Any]:
    return {
        "id": z.id, "layout_version_id": z.layout_version_id, "category_id": z.category_id, "name": z.name,
        "dsx_zone_code": z.dsx_zone_code, "center": point_of(z.center_x, z.center_y, z.center_z),
        "dsx_objects": list(z.dsx_objects or []),
    }


def version_out(v: SkuLayoutVersion) -> dict[str, Any]:
    return {
        "id": v.id, "sku_id": v.sku_id, "process_version_id": v.process_version_id,
        "version_no": v.version_no, "base_version_id": v.base_version_id,
        "operator": operator_point(v), "zone_count": v.zone_count, "scene_bytes": v.scene_bytes,
        "created_by": v.created_by, "created_at": v.created_at,
    }


# ── 讀 ──────────────────────────────────────────────────────────────────────

async def require_sku(session: AsyncSession, sku_id: uuid.UUID, *, lock: bool = False) -> Sku:
    stmt = select(Sku).where(Sku.id == sku_id)
    if lock:
        # 同一 SKU 的擷取、歸區依序執行（版本號、歸區帶過去不會被並行繞過）。NO KEY UPDATE：不擋對該 SKU 的子表新增
        stmt = stmt.with_for_update(key_share=True)
    sku = (await session.execute(stmt)).scalar_one_or_none()
    if sku is None:
        raise SkuNotFound(str(sku_id))
    return sku


_LIGHT = (defer(SkuLayoutVersion.scene),)
# 「最新」＝version_no 最大；同號（ADR-047 D7 的複本與原版同號）時較早建立的原版勝出，再以 id 定案
_NEWEST_FIRST = (SkuLayoutVersion.version_no.desc(), SkuLayoutVersion.created_at.asc(), SkuLayoutVersion.id.asc())


async def list_versions(session: AsyncSession, sku_id: uuid.UUID, *, viewer: CurrentUser) -> list[SkuLayoutVersion]:
    """SKU 底下看得到的設置版本。設置版本跟著所屬工時表版本走（ADR-047 5b 審查 S2）：別人草稿工時表的設置不列出；
    沒綁工時表版本的孤兒（`process_version_id` 為 NULL，舊資料）維持公開。"""
    await require_sku(session, sku_id)
    visible_pv = select(ProcessVersion.id).where(ProcessVersion.sku_id == sku_id, visibility_clause(viewer))
    return list((await session.execute(
        select(SkuLayoutVersion).options(*_LIGHT).where(
            SkuLayoutVersion.sku_id == sku_id,
            or_(SkuLayoutVersion.process_version_id.is_(None), SkuLayoutVersion.process_version_id.in_(visible_pv)))
        .order_by(*_NEWEST_FIRST)
    )).scalars())


async def layout_visible(session: AsyncSession, viewer: CurrentUser, v: SkuLayoutVersion) -> bool:
    """單一設置版本看不看得到：照所屬工時表版本的 `can_access`；孤兒（`process_version_id` 為 NULL）公開。"""
    if v.process_version_id is None:
        return True
    pv = await session.get(ProcessVersion, v.process_version_id)
    return pv is None or can_access(viewer, pv.status, pv.owner_employee_no)


async def latest_version(session: AsyncSession, sku_id: uuid.UUID, *, with_scene: bool = False) -> SkuLayoutVersion | None:
    stmt = select(SkuLayoutVersion).where(SkuLayoutVersion.sku_id == sku_id)
    if not with_scene:
        stmt = stmt.options(*_LIGHT)
    return (await session.execute(stmt.order_by(*_NEWEST_FIRST).limit(1))).scalar_one_or_none()


async def list_versions_of_worksheet(session: AsyncSession, process_version_id: uuid.UUID) -> list[SkuLayoutVersion]:
    """某個工時表版本的設置版本（新到舊）。不含 `process_version_id` 為 NULL 的（孤兒）。"""
    return list((await session.execute(
        select(SkuLayoutVersion).options(*_LIGHT).where(SkuLayoutVersion.process_version_id == process_version_id)
        .order_by(*_NEWEST_FIRST)
    )).scalars())


async def latest_version_of_worksheet(session: AsyncSession, process_version_id: uuid.UUID, *,
                                      with_scene: bool = False) -> SkuLayoutVersion | None:
    stmt = select(SkuLayoutVersion).where(SkuLayoutVersion.process_version_id == process_version_id)
    if not with_scene:
        stmt = stmt.options(*_LIGHT)
    return (await session.execute(stmt.order_by(*_NEWEST_FIRST).limit(1))).scalar_one_or_none()


async def get_version(session: AsyncSession, layout_id: uuid.UUID, *, with_scene: bool = False) -> SkuLayoutVersion:
    stmt = select(SkuLayoutVersion).where(SkuLayoutVersion.id == layout_id)
    if not with_scene:
        stmt = stmt.options(*_LIGHT)
    v = (await session.execute(stmt)).scalar_one_or_none()
    if v is None:
        raise LayoutNotFound(str(layout_id))
    return v


async def zones_of(session: AsyncSession, layout_version_id: uuid.UUID) -> list[SkuZone]:
    return list((await session.execute(
        select(SkuZone).where(SkuZone.layout_version_id == layout_version_id).order_by(SkuZone.dsx_zone_code)
    )).scalars())


async def list_categories(session: AsyncSession) -> list[ZoneCategory]:
    return list((await session.execute(
        select(ZoneCategory).order_by(ZoneCategory.sort_order, ZoneCategory.code))).scalars())


# ── DSX session ─────────────────────────────────────────────────────────────

@dataclass
class OpenedSession:
    session_id: str
    embed_url: str
    mode: str
    base_version_id: uuid.UUID | None


async def open_session(
    session: AsyncSession, worksheet_id: uuid.UUID, *, mode: str, layout_version_id: uuid.UUID | None, actor: str,
) -> OpenedSession:
    """請 DSX 開編輯或唯讀的 session，並記在 `layout_sessions`（含工時表版本與開的人）。

    - edit：工時表版本必須是草稿（DSX 回來後在鎖內再驗一次）。底＝`layout_version_id`（使用者指定的要屬於這份工時表）；
      沒給就用這份工時表自己釘的版本（不檢查 `process_version_id`，clone 的釘版屬於來源）；沒釘版就開 DSX 的原始工作站
      （ADR-047 D2，不再用 SKU 最新版）。
    - view：必須指定版本；指定的是自己釘的版本就直接還原，否則要屬於這份工時表；DSX 以該版存的 `scene` 還原，唯讀。
    呼叫 DSX 前會結束目前交易（讀完要用的資料），等外部服務期間不占 DB 連線。
    """
    base_url, timeout_s = _dsx_settings()
    ws, pv = await worksheet_context(session, worksheet_id)
    base: SkuLayoutVersion | None
    if mode == "view":
        if layout_version_id is None:
            raise ViewNeedsVersion(str(worksheet_id))
        base = await _base_version(session, layout_version_id, ws, pv)
    else:
        if pv.status != "draft":
            raise NotEditable(f"版本狀態為 {pv.status}，已凍結不可修改（請另存新檔）")
        vid = layout_version_id or ws.layout_version_id
        base = await _base_version(session, vid, ws, pv) if vid else None
    site_code, sku_code = await _codes(session, pv.sku_id)
    sku_id, pv_id = pv.sku_id, pv.id
    scene = base.scene if base is not None else None
    base_id = base.id if base is not None else None
    now = _now()
    await session.execute(delete(LayoutSession).where(LayoutSession.created_at < now - SESSION_KEEP))
    open_now = (await session.execute(
        select(func.count()).select_from(LayoutSession)
        .where(LayoutSession.created_by == actor, LayoutSession.created_at >= now - SESSION_TTL))).scalar_one()
    if open_now >= MAX_SESSIONS_PER_USER:
        await session.commit()
        raise TooManySessions(actor)
    await session.commit()
    dsx = await dsx_client.create_session(base_url=base_url, timeout_s=timeout_s, site_code=site_code,
                                          sku_code=sku_code, mode=mode, scene=scene)
    # 同一個 session_id 不會重複（DSX 發的）；萬一重複就以新的為準
    if mode == "edit":
        # DSX 回來後工時表可能剛被核准：在工時表鎖內重驗草稿，凍結的不留 session
        _, pv2 = await worksheet_context(session, worksheet_id, lock=True)
        if pv2.status != "draft":
            status = pv2.status  # rollback 會讓物件過期，先取值
            await session.rollback()
            try:
                await dsx_client.close_session(base_url=base_url, timeout_s=timeout_s, session_id=dsx.session_id)
            except Exception:  # noqa: BLE001 - 盡力關閉，失敗留給 DSX 逾時
                logger.warning("close DSX session after freeze failed: %s", dsx.session_id)
            raise NotEditable(f"版本狀態為 {status}，已凍結不可修改（請另存新檔）")
    await session.merge(LayoutSession(session_id=dsx.session_id, sku_id=sku_id, process_version_id=pv_id, mode=mode,
                                      base_version_id=base_id, created_by=actor))
    await session.flush()
    return OpenedSession(dsx.session_id, dsx.embed_url, mode, base_id)


async def _session_of_worksheet(session: AsyncSession, pv_id: uuid.UUID, session_id: str, actor: str) -> LayoutSession:
    """MOST 開過、屬於這個工時表版本、且是呼叫者自己開的 session（ADR-047 D5）。

    沒有、屬於別份工時表（含舊的 `process_version_id` 為 NULL）、或是別人開的，一律當作不存在或已逾時（不洩漏存在性）。
    """
    row = (await session.execute(select(LayoutSession).where(LayoutSession.session_id == session_id))).scalar_one_or_none()
    if row is None or row.process_version_id != pv_id or row.created_by != actor:
        raise SessionExpired(session_id)
    return row


async def _codes(session: AsyncSession, sku_id: uuid.UUID) -> tuple[str, str]:
    row = (await session.execute(
        select(Site.external_code, Sku.sku_code).select_from(Sku)
        .join(Product, Product.id == Sku.product_id).join(Site, Site.id == Product.site_id)
        .where(Sku.id == sku_id)
    )).one_or_none()
    if row is None:
        raise SkuNotFound(str(sku_id))
    return row[0], row[1]


async def _version_of_worksheet(session: AsyncSession, layout_id: uuid.UUID, pv: ProcessVersion) -> SkuLayoutVersion:
    """版本必須屬於同一工時表版本（`process_version_id` 相等）；NULL（孤兒）一律不行。"""
    v = await get_version(session, layout_id, with_scene=True)
    if v.process_version_id is None:
        raise LayoutNotInWorksheet(layout_id, "no_worksheet_version")
    if v.process_version_id != pv.id:
        raise LayoutNotInWorksheet(layout_id, "other_worksheet_version")
    return v


async def _base_version(session: AsyncSession, layout_id: uuid.UUID, ws: MostWorksheet,
                        pv: ProcessVersion) -> SkuLayoutVersion:
    """開 session 的底：工時表自己釘的版本直接讀（clone 步驟 4 前仍指向來源的版本，不檢查歸屬）；使用者指定別版才驗歸屬。"""
    if layout_id == ws.layout_version_id:
        return await get_version(session, layout_id, with_scene=True)
    return await _version_of_worksheet(session, layout_id, pv)


async def close_session(session: AsyncSession, worksheet_id: uuid.UUID, session_id: str, actor: str) -> None:
    _, pv = await worksheet_context(session, worksheet_id)
    await _session_of_worksheet(session, pv.id, session_id, actor)
    await session.commit()
    base_url, timeout_s = _dsx_settings()
    await dsx_client.close_session(base_url=base_url, timeout_s=timeout_s, session_id=session_id)
    await session.execute(delete(LayoutSession).where(LayoutSession.session_id == session_id))
    await session.flush()


# ── 擷取 ────────────────────────────────────────────────────────────────────

def _r2(v: float) -> float:
    return round(float(v), 2)


def _digest(zones: list[dict[str, Any]], operator: dict[str, Any] | None, scene_hash: str) -> str:
    """版本內容的指紋（區域、作業員、scene）：和最新版相同就不建新版。座標以 2 位小數比（DB 的精度）。"""
    body = {
        "zones": sorted(
            ({"code": z["code"], "name": z["name"], "type": z["type"], "x": _r2(z["x"]), "y": _r2(z["y"]),
              "z": _r2(z["z"]), "objects": sorted((o["code"], o["label_zh"]) for o in z["objects"])} for z in zones),
            key=lambda z: z["code"]),
        "operator": ({"code": operator["code"], "x": _r2(operator["x"]), "y": _r2(operator["y"]),
                      "z": _r2(operator["z"])} if operator else None),
        "scene": scene_hash,
    }
    return hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _scene_hash(scene: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(scene, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


@dataclass
class Captured:
    version: SkuLayoutVersion
    unchanged: bool = False
    repinned: bool = False  # 內容沒變（unchanged），但工時表改釘到了這一版
    based_on_latest: bool = True
    carried: int = 0
    dropped: int = 0
    zones: list[SkuZone] = field(default_factory=list)


async def capture(session: AsyncSession, worksheet_id: uuid.UUID, *, session_id: str, actor: str) -> Captured:
    """把 DSX session 目前的設置擷取成這份工時表版本的新設置版本，並自動釘到新版。

    session 必須是 MOST 為這個工時表版本開的、且是呼叫者自己開的（`layout_sessions`）；以哪一版為底以開 session 時記的為準。
    工時表版本必須是草稿（凍結的回 `NotEditable`，不呼叫 DSX）。`version_no` 在該工時表版本內遞增。內容（區域、作業員、
    scene）和這份工時表自己的最新版完全相同就不建新版（`unchanged`；若因此改釘則 `repinned`）。`based_on_latest`＝所用的底版本
    是否就是這份工時表自己的最新版。物件歸區從擷取前的最新版依區域編號帶到新版；區域已不存在的不帶（回報掉了幾筆）；計數只報
    第一次帶入的結果（沒有最新版時才報釘版補帶的），不相加。成功後工時表改釘新版（補帶歸區、清距離建議，規則同 `repin`）。
    只鎖工時表，不鎖 SKU。
    """
    base_url, timeout_s = _dsx_settings()
    if session.new or session.dirty or session.deleted:
        raise RuntimeError("capture requires a session without pending writes")
    _, pv = await worksheet_context(session, worksheet_id)
    opened = await _session_of_worksheet(session, pv.id, session_id, actor)  # 先核對 session，再談可否編輯（不洩漏狀態）
    if pv.status != "draft":
        raise NotEditable(f"版本狀態為 {pv.status}，已凍結不可修改（請另存新檔）")
    if opened.mode != "edit":
        raise SessionReadOnly(session_id)
    base_version_id = opened.base_version_id
    await session.commit()
    try:
        layout = await dsx_client.get_layout(base_url=base_url, timeout_s=timeout_s, session_id=session_id)
    except dsx_client.DsxSessionNotFound:
        raise SessionExpired(session_id) from None
    if layout.mode != "edit":
        raise SessionReadOnly(session_id)

    ws, pv = await worksheet_context(session, worksheet_id, lock=True)
    if pv.status != "draft":  # 等 DSX 期間被核准／凍結
        raise NotEditable(f"版本狀態為 {pv.status}，已凍結不可修改（請另存新檔）")
    latest = await latest_version_of_worksheet(session, pv.id)
    based_on_latest = base_version_id == (latest.id if latest is not None else None)
    sh = _scene_hash(layout.scene)
    zones_in = [{"code": z.code, "name": z.name, "type": z.type, "x": z.x, "y": z.y, "z": z.z, "objects": z.objects}
                for z in layout.zones]
    op = ({"code": layout.operator.code, "x": layout.operator.x, "y": layout.operator.y, "z": layout.operator.z}
          if layout.operator else None)
    new_digest = _digest(zones_in, op, sh)
    if latest is not None:
        old_zones = await zones_of(session, latest.id)
        # scene 的雜湊在存版本時就算好了（用 DSX 回的原物件算，不經過 JSONB 往返），直接比，不必載入整份 scene
        old_digest = _digest(await _zones_for_digest(session, old_zones), latest.operator, latest.scene_hash)
        if old_digest == new_digest:
            pinned = await _pin(session, ws, pv, latest.id)  # 內容沒變也改釘到最新版（沒釘或釘舊版時）
            return Captured(latest, unchanged=True, repinned=not pinned.unchanged, based_on_latest=based_on_latest,
                            carried=pinned.carried, dropped=pinned.dropped, zones=old_zones)

    cats = {c.code: c.id for c in (await session.execute(select(ZoneCategory))).scalars()}
    version = SkuLayoutVersion(
        id=uuid.uuid4(), sku_id=pv.sku_id, process_version_id=pv.id,
        version_no=(latest.version_no + 1) if latest else 1,
        base_version_id=base_version_id, operator=op, scene=layout.scene, scene_hash=sh,
        scene_bytes=layout.scene_bytes, zone_count=len(zones_in), created_by=actor,
    )  # created_at 用資料庫的 NOW()：sku_zones 的 INSERT trigger 靠它判斷是不是同一個交易
    session.add(version)
    await session.flush()
    new_zones: dict[str, SkuZone] = {}
    for z in zones_in:
        row = SkuZone(id=uuid.uuid4(), layout_version_id=version.id, category_id=cats[z["type"]], name=z["name"],
                      dsx_zone_code=z["code"], center_x=Decimal(str(_r2(z["x"]))), center_y=Decimal(str(_r2(z["y"]))),
                      center_z=Decimal(str(_r2(z["z"]))), dsx_objects=z["objects"])
        session.add(row)
        new_zones[z["code"]] = row
    await session.flush()
    carried = dropped = 0
    if latest is not None:
        carried, dropped = await _carry_assignments(session, from_version=latest.id, to_version=version.id,
                                                    to_zones=new_zones, only_missing=False)
    # 自動釘到新版（ADR-047 D1）：舊的釘版若不是 latest，其歸區再補帶（只補新版沒有的）。計數不相加（同一物件可能兩邊都算到）：
    # 有 latest 就只報上面第一次帶入的；沒有 latest（例如 clone 沿用來源釘版）才報釘版補帶的
    pinned = await _pin(session, ws, pv, version.id)
    if latest is None:
        carried, dropped = pinned.carried, pinned.dropped
    return Captured(version, based_on_latest=based_on_latest, carried=carried, dropped=dropped,
                    zones=sorted(new_zones.values(), key=lambda z: z.dsx_zone_code))


async def _zones_for_digest(session: AsyncSession, zones: list[SkuZone]) -> list[dict[str, Any]]:
    cats = {c.id: c.code for c in (await session.execute(select(ZoneCategory))).scalars()}
    return [{"code": z.dsx_zone_code, "name": z.name, "type": cats[z.category_id], "x": z.center_x, "y": z.center_y,
             "z": z.center_z, "objects": list(z.dsx_objects or [])} for z in zones]


async def _carry_assignments(
    session: AsyncSession, *, from_version: uuid.UUID, to_version: uuid.UUID, to_zones: dict[str, SkuZone],
    only_missing: bool,
) -> tuple[int, int]:
    """把 from_version 的物件歸區依區域編號帶到 to_version。回傳 (帶過去幾筆, 區域已不存在而沒帶的幾筆)。

    only_missing：to_version 已有歸區的物件不動（改用新版時補帶用）。
    """
    old_zones = {z.id: z for z in await zones_of(session, from_version)}
    existing = set((await session.execute(
        select(SkuObjectZone.vocab_item_id).where(SkuObjectZone.layout_version_id == to_version)
    )).scalars()) if only_missing else set()
    carried = dropped = 0
    for a in (await session.execute(
        select(SkuObjectZone).where(SkuObjectZone.layout_version_id == from_version)
    )).scalars():
        if a.vocab_item_id in existing:
            continue
        old = old_zones.get(a.zone_id)
        target = to_zones.get(old.dsx_zone_code) if old is not None else None
        if old is None or target is None:
            dropped += 1
            continue
        # 物件自己的座標（D5.5 預留）是相對舊區域的：區域搬了就不帶，改用新區域的中心
        same_center = (old.center_x, old.center_y, old.center_z) == (target.center_x, target.center_y, target.center_z)
        session.add(SkuObjectZone(
            layout_version_id=to_version, vocab_item_id=a.vocab_item_id, zone_id=target.id,
            object_x=a.object_x if same_center else None, object_y=a.object_y if same_center else None,
            object_z=a.object_z if same_center else None, assigned_by=a.assigned_by, assigned_at=a.assigned_at))
        carried += 1
    await session.flush()
    return carried, dropped


# ── 工時表釘版 ──────────────────────────────────────────────────────────────

async def worksheet_context(
    session: AsyncSession, worksheet_id: uuid.UUID, *, lock: bool = False,
) -> tuple[MostWorksheet, ProcessVersion]:
    stmt = select(MostWorksheet).where(MostWorksheet.id == worksheet_id)
    if lock:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    ws = (await session.execute(stmt)).scalar_one_or_none()
    if ws is None:
        raise WorksheetNotFound(str(worksheet_id))
    if lock:
        # 鎖住工時表之後重讀版本狀態：identity map 可能留著鎖之前的舊物件（expire_on_commit=False），等 DSX 期間若剛被核准會看不到
        pv = (await session.execute(select(ProcessVersion).where(ProcessVersion.id == ws.process_version_id)
                                    .execution_options(populate_existing=True))).scalar_one_or_none()
    else:
        pv = await session.get(ProcessVersion, ws.process_version_id)
    assert pv is not None
    return ws, pv


async def ensure_pinned(session: AsyncSession, ws: MostWorksheet, pv: ProcessVersion) -> uuid.UUID | None:
    """工時表用哪一版設置：只讀釘住的值。沒釘（含已凍結的）＝還沒有設置，回 None；不回退 SKU 最新版、不寫 DB。

    （ADR-047 D1、D6。以前第一次需要時自動釘 SKU 最新版，現在要使用者自己擷取。）

    `session` 參數已不使用（空傳）；呼叫端很多，列入 ADR-047 後續清理項（移除參數時一併改）。
    """
    return ws.layout_version_id


async def pinned_for(session: AsyncSession, worksheet_id: uuid.UUID) -> tuple[uuid.UUID, uuid.UUID | None]:
    """(sku_id, 釘住的設置版本 id)。沒釘為 None（不釘版）。"""
    ws, pv = await worksheet_context(session, worksheet_id)
    return pv.sku_id, await ensure_pinned(session, ws, pv)


@dataclass
class WorksheetLayout:
    sku_id: uuid.UUID
    version: SkuLayoutVersion | None
    zones: list[SkuZone]
    latest_version_id: uuid.UUID | None
    is_latest: bool


async def worksheet_layout(session: AsyncSession, worksheet_id: uuid.UUID) -> WorksheetLayout:
    ws, pv = await worksheet_context(session, worksheet_id)
    vid = await ensure_pinned(session, ws, pv)
    latest = await latest_version_of_worksheet(session, pv.id)  # 該工時表版本的最新版
    if vid is None:
        return WorksheetLayout(pv.sku_id, None, [], latest.id if latest else None, latest is None)
    v = await get_version(session, vid)
    return WorksheetLayout(pv.sku_id, v, await zones_of(session, vid), latest.id if latest else None,
                           latest is not None and latest.id == vid)


@dataclass
class Repinned:
    unchanged: bool
    carried: int = 0
    dropped: int = 0


async def repin(session: AsyncSession, worksheet_id: uuid.UUID, layout_version_id: uuid.UUID) -> Repinned:
    """草稿工時表改用同一工時表版本的另一版設置：舊版有歸區、新版沒有歸區而區域編號仍存在的物件補帶過去；已存的距離建議刪除。"""
    ws, pv = await worksheet_context(session, worksheet_id, lock=True)
    if pv.status != "draft":
        raise NotEditable(f"版本狀態為 {pv.status}，已凍結不可修改（請另存新檔）")
    await require_sku(session, pv.sku_id, lock=True)
    return await _pin(session, ws, pv, layout_version_id)


async def _pin(session: AsyncSession, ws: MostWorksheet, pv: ProcessVersion, layout_version_id: uuid.UUID) -> Repinned:
    """釘版本體（呼叫者已鎖工時表、確認草稿）：`repin` 與擷取共用。"""
    old = await ensure_pinned(session, ws, pv)
    if old == layout_version_id:  # 已釘的版本不驗歸屬（clone 步驟 4 前仍指向來源的）
        return Repinned(unchanged=True)
    await _version_of_worksheet(session, layout_version_id, pv)
    carried = dropped = 0
    new_zones = {z.dsx_zone_code: z for z in await zones_of(session, layout_version_id)}
    if old is not None:
        carried, dropped = await _carry_assignments(
            session, from_version=old, to_version=layout_version_id, to_zones=new_zones, only_missing=True)
    # 預設治具（ADR-043 D2）依區域編號帶到新版；新版沒有同編號的區域就清掉
    fixture = None
    if ws.default_fixture_zone_id is not None:
        prev = await session.get(SkuZone, ws.default_fixture_zone_id)
        hit = new_zones.get(prev.dsx_zone_code) if prev is not None else None
        fixture = hit.id if hit is not None and hit.category_id == prev.category_id else None
    await session.execute(delete(WiRowDistanceSuggestion).where(WiRowDistanceSuggestion.worksheet_id == ws.id))
    await session.execute(update(MostWorksheet).where(MostWorksheet.id == ws.id).values(
        layout_version_id=layout_version_id, default_fixture_zone_id=fixture))
    ws.layout_version_id = layout_version_id
    ws.default_fixture_zone_id = fixture
    await session.flush()
    return Repinned(unchanged=False, carried=carried, dropped=dropped)


# clone 時原樣複製的欄位（其餘欄位在 SQL 裡另外給值）。新增欄位時 test_clone_layout_mode 的欄位完整性測試會擋下漏複製。
_CLONE_VERSION_COLS = ("sku_id", "operator", "scene", "scene_hash", "scene_bytes", "zone_count", "created_by")
_CLONE_ZONE_COLS = ("category_id", "name", "dsx_zone_code", "center_x", "center_y", "center_z", "dsx_objects")
_CLONE_ASSIGN_COLS = ("vocab_item_id", "object_x", "object_y", "object_z", "assigned_by", "assigned_at")


async def copy_version_for_clone(session: AsyncSession, src_version_id: uuid.UUID, new_pv_id: uuid.UUID,
                                 src_fixture_zone_id: uuid.UUID | None) -> tuple[uuid.UUID, uuid.UUID | None]:
    """另存新版沿用設置（ADR-047 D3 carry）：把來源的設置版本複製成新工時表版本自己的一份。

    `version_no=1`、`base_version_id`＝來源版本；區域、歸區依區域編號一對一複製。
    created_at 用資料庫 NOW()，與版本同交易才過得了 sku_zones 的 INSERT trigger（同 v2_0066 回填）。
    `created_by` 沿用來源的擷取者（設置內容是他擷取的）；版本擁有者是另存的人，記在 `ProcessVersion.owner_employee_no`。
    回傳 (新設置版本 id, 預設治具在新版的區域 id 或 None)。來源版本不存在拋 `LayoutNotFound`（對外 404）。
    **呼叫前 `new_pv_id` 對應的 ProcessVersion 必須已 flush**（FK 要看得到那一列）。
    """
    new_id = uuid.uuid4()
    p = {"new": new_id, "src": src_version_id, "pv": new_pv_id}
    vcols, zcols, acols = (", ".join(c) for c in (_CLONE_VERSION_COLS, _CLONE_ZONE_COLS, _CLONE_ASSIGN_COLS))
    res = await session.execute(text(
        f"INSERT INTO sku_layout_versions (id, process_version_id, version_no, base_version_id, created_at, {vcols}) "
        f"SELECT :new, :pv, 1, id, NOW(), {vcols} FROM sku_layout_versions WHERE id = :src"), p)
    if res.rowcount != 1:
        raise LayoutNotFound(str(src_version_id))
    await session.execute(text(
        f"INSERT INTO sku_zones (id, layout_version_id, {zcols}) "
        f"SELECT gen_random_uuid(), :new, {zcols} FROM sku_zones WHERE layout_version_id = :src"), p)
    oz_cols = ", ".join(f"oz.{c}" for c in _CLONE_ASSIGN_COLS)
    await session.execute(text(
        f"INSERT INTO sku_object_zones (layout_version_id, zone_id, {acols}) "
        f"SELECT :new, nz.id, {oz_cols} "
        "FROM sku_object_zones oz JOIN sku_zones sz ON sz.id = oz.zone_id "
        "JOIN sku_zones nz ON nz.layout_version_id = :new AND nz.dsx_zone_code = sz.dsx_zone_code "
        "WHERE oz.layout_version_id = :src"), p)
    fixture = None
    if src_fixture_zone_id is not None:
        fixture = (await session.execute(text(
            "SELECT nz.id FROM sku_zones sz JOIN sku_zones nz ON nz.layout_version_id = :new "
            "AND nz.dsx_zone_code = sz.dsx_zone_code AND nz.category_id = sz.category_id "
            "WHERE sz.id = :fz AND sz.layout_version_id = :src"), {**p, "fz": src_fixture_zone_id})).scalar_one_or_none()
    return new_id, fixture


async def count_versions(session: AsyncSession, sku_id: uuid.UUID) -> int:
    return (await session.execute(
        select(func.count()).select_from(SkuLayoutVersion).where(SkuLayoutVersion.sku_id == sku_id))).scalar_one()
