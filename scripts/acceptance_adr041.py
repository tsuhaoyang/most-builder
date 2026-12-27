"""ADR-041 整體驗收（F5）：六步流程的後端走一遍，接真的 ai_service、假 DSX，拋棄式資料庫。

不是自動化測試（要真的 ai_service 與假 DSX 在跑），是上線前的人工驗收腳本；每一步印結果，最後印通過／失敗清單。
前置：
  - 拋棄式資料庫已 `alembic upgrade head` 並 seed（dev_seed_v2、dev_seed_templates、dev_seed_synonyms、dev_seed_i18n_labels）
  - 假 DSX：`python3 scripts/dsx_dummy_server.py --host 172.17.0.1 --port 8023`
  - 環境變數：DATABASE_URL、DDM_DSX_INTEGRATION_ENABLED=true、DDM_DSX_API_BASE_URL=http://172.17.0.1:8023、
    DDM_AI_SERVICE_*（ENABLED、BASE_URL、ALLOWED_HOSTS、ALLOW_PLAINTEXT、KEY_FILE、BUNDLE_CODE=…poc006）、
    DDM_WI_AI_AUTO_ENABLED 不要開（硬關）
  - PYTHONPATH=src python scripts/acceptance_adr041.py
座標是假的，只驗流程，不能當工時依據。
"""
from __future__ import annotations

import asyncio
import os
import sys
import uuid

import httpx

from ddm_v2.database import get_session_maker
from ddm_v2.main import create_app
from ddm_v2.models.v2.org import Product, Site, Sku
from ddm_v2.models.v2.worksheet import MostWorksheet, ProcessVersion
from ddm_v2.services.v2.policy_service import LEVEL_FACTORY_V1_ID, MODELING_FACTORY_V1_ID
from ddm_v2.services.v2.rule_set_service import get_active_rule_set

ADMIN = {"X-Username": os.environ["AUTH_DEV_USER"]}  # 必填：以哪個員編操作（需 admin）
results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> bool:
    results.append((name, ok, detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name} {detail}")
    return ok


async def build_world() -> tuple[uuid.UUID, uuid.UUID]:
    tag = uuid.uuid4().hex[:6]
    async with get_session_maker()() as s:
        site = Site(id=uuid.uuid4(), external_code=f"ACC-{tag}", name_zh="驗收廠")
        s.add(site)
        await s.flush()
        prod = Product(id=uuid.uuid4(), site_id=site.id, name_zh="驗收產品")
        s.add(prod)
        await s.flush()
        sku = Sku(id=uuid.uuid4(), product_id=prod.id, sku_code=f"ACC-{tag}", name_zh="驗收 SKU")
        s.add(sku)
        await s.flush()
        rs = await get_active_rule_set(s)
        pv = ProcessVersion(id=uuid.uuid4(), sku_id=sku.id, version_no="v1", status="draft", created_by=ADMIN["X-Username"])
        ws = MostWorksheet(id=uuid.uuid4(), process_version_id=pv.id, status="draft", default_rule_set_id=rs.id,
                           modeling_policy_version_id=MODELING_FACTORY_V1_ID, level_policy_version_id=LEVEL_FACTORY_V1_ID,
                           revision_no=1)
        s.add_all([pv, ws])
        await s.commit()
        return sku.id, ws.id


def _guard() -> None:
    """只准對拋棄式資料庫跑：會建資料，也會對真的 ai_service 計費。"""
    url = os.environ.get("DATABASE_URL", "")
    if os.environ.get("ACCEPTANCE_CONFIRM") != "YES" and not any(k in url.rsplit("/", 1)[-1] for k in ("acc", "tmp", "test")):
        sys.exit("拒絕執行：DATABASE_URL 的庫名要含 acc／tmp／test（拋棄式），或明確設 ACCEPTANCE_CONFIRM=YES")


async def main() -> int:
    _guard()
    sku, ws = await build_world()
    app = create_app()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://acc", headers=ADMIN,
                                 timeout=180) as c:
        # 步驟 1 工作站：開 DSX session → 擷取目前設置
        r = await c.post(f"/api/v2/worksheets/{ws}/layout-sessions", json={"mode": "edit"})
        if not check("1 開 DSX session", r.status_code == 200, r.text[:120]):
            return report()
        sid = r.json()["session_id"]
        r = await c.post(f"/api/v2/worksheets/{ws}/layouts/capture", json={"session_id": sid})
        ok = r.status_code == 200 and not r.json()["unchanged"]
        zones = r.json()["detail"]["zones"] if r.status_code == 200 else []
        if not check("1 擷取目前設置存成第 1 版", ok and len(zones) > 0, f"zones={len(zones)}"):
            return report()
        await c.delete(f"/api/v2/worksheets/{ws}/layout-sessions/{sid}")

        # 步驟 2 輸入：單句送 AI 解析
        r = await c.post(f"/api/v2/worksheets/{ws}/drafts/from-sentence",
                         json={"text": "右手從料盒拿取螺絲，放到治具上，鎖緊兩圈"})
        body = r.json() if r.status_code == 201 else {}
        n = len(body.get("items", []))
        ai = (body.get("ai") or {}).get("status")
        check("2 單句解析成草稿", r.status_code == 201 and n > 0, f"{n} 列，來源={ai}")
        check("2 AI 實際參與（不是降級）", ai == "ai_service", f"status={ai} reason={(body.get('ai') or {}).get('reason')}")

        # 步驟 3 物件歸區
        r = await c.get(f"/api/v2/worksheets/{ws}/drafts/objects")
        objs = r.json()["objects"] if r.status_code == 200 else []
        check("3 列出用到的物件", r.status_code == 200 and len(objs) > 0, f"{len(objs)} 個：" + "、".join(o["name_zh"] for o in objs))
        rows = (await c.get(f"/api/v2/worksheets/{ws}/work-rows")).json()
        before = sum(1 for i in rows["items"] if any(x["code"] == "object_not_zoned" for x in i["issues"]))
        check("3 歸區前有「未歸區」問題", before > 0, f"{before} 列")
        pick = [z for z in zones if z]
        items = [{"vocab_item_id": o["vocab_item_id"], "zone_id": pick[i % len(pick)]["id"]} for i, o in enumerate(objs)]
        r = await c.put(f"/api/v2/worksheets/{ws}/object-zones", json={"items": items})
        check("3 物件歸區", r.status_code == 200, r.text[:120])
        r = await c.post(f"/api/v2/worksheets/{ws}/drafts/compute-distances", json={})
        check("3 自動算 A、B", r.status_code == 200, r.text[:120])

        # 步驟 4 草稿與工時表
        rows = (await c.get(f"/api/v2/worksheets/{ws}/work-rows")).json()
        codes = {i["code"] for it in rows["items"] for i in it["issues"] if i["severity"] == "block"}
        check("4 統一列表有檢查與處理紀錄", all("stages" in it for it in rows["items"]), f"擋下問題={sorted(codes)}")
        # 還擋著的列：人處理（標「此動作無距離」）後才能確認
        for it in rows["items"]:
            if any(i["severity"] == "block" for i in it["issues"]) and it["kind"] == "draft":
                d = (await c.get(f"/api/v2/worksheets/{ws}/drafts")).json()["items"]
                content = next(x["content"] for x in d if x["id"] == it["id"])
                await c.patch(f"/api/v2/worksheet-drafts/{it['id']}", json={"content": {**content, "distance_status": "not_applicable"}})
        rows = (await c.get(f"/api/v2/worksheets/{ws}/work-rows")).json()
        rev = rows["revision_no"]
        r = await c.post(f"/api/v2/worksheets/{ws}/work-rows/confirm", json={"base_revision": rev})
        if r.status_code == 409:
            print("   被擋下：", (r.json().get("error") or {}).get("detail"))
        check("4 一次確認寫入工時表", r.status_code == 200, r.text[:160])
        wsr = (await c.get(f"/api/v2/worksheets/{ws}")).json()
        tmu = [row["cycle"]["total_tmu"] for row in wsr["rows"] if row.get("cycle")]
        if not check("4 工時表有列且 TMU 由引擎算出", len(tmu) > 0 and all(t > 0 for t in tmu), f"rows={len(tmu)} tmu={tmu}"):
            return report()
        ev = await c.get(f"/api/v2/worksheets/{ws}/rows/{wsr['rows'][0]['wi_row_id']}/events")
        stages = {e["stage"] for e in ev.json()["items"]} if ev.status_code == 200 else set()
        check("4 處理紀錄完整（輸入、確認）", {"input", "confirm"} <= stages, f"{sorted(stages)}")

        # 步驟 5／6：Level 驗證與核准
        r = await c.post(f"/api/v2/worksheets/{ws}/level/validate", json={})
        print("   level/validate →", r.status_code, r.text[:160])
        r = await c.post(f"/api/v2/worksheets/{ws}/publish")
        code = ((r.json().get("error") or {}).get("detail") or {}).get("code") if r.status_code != 200 else None
        issues = str(((r.json().get("error") or {}).get("detail") or {}).get("issues", "")) if r.status_code != 200 else ""
        # API 路徑沒有前端步驟 5 的「第一次打開自動整理工序關係」，所以預期被 Level 驗證擋下（R3_ORPHAN）；
        # 要驗核准通過得走畫面（步驟 5 整理並存檔）
        check("6 核准：通過，或被 Level 驗證明確擋下（R3_ORPHAN）",
              r.status_code == 200 or (code == "LEVEL_VALIDATION_FAILED" and "R3_ORPHAN" in issues), f"{r.status_code} {code}")
    return report()


def report() -> int:
    bad = [r for r in results if not r[1]]
    print(f"\n{len(results) - len(bad)}/{len(results)} 通過")
    for n, _ok, d in bad:
        print(f"  失敗：{n} {d}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
