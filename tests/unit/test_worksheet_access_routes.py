"""ADR-047 步驟 5b 路由表走訪：任何帶「工時表相關路徑參數」的端點都必須宣告 `worksheet_access` 系列依賴。

漏掛一個端點就是一個洞（ADR-019 的假安全教訓），所以這支測試是最後一道網：
- 走訪全部 mounted 路由（經 `route_registry.iter_mounted_api_routes`，不直接掃 app.routes）；
- 路徑參數 `worksheet_id`／`wi_row_id`／`draft_id`／`import_id`／`run_id` 各自要有對應的守門依賴（依賴以
  `__worksheet_guard__` 屬性標記，且函式要對得上參數）；
- 路徑參數名稱看起來跟工時表有關、卻不在上面也不在白名單 → 失敗（強迫新端點表態）；
- 白名單每筆附理由。
"""
from __future__ import annotations

import re

from ddm_v2.api.route_registry import iter_mounted_api_routes
from ddm_v2.auth import worksheet_access as wa
from ddm_v2.main import create_app

# 路徑參數 → 必須出現的守門依賴
REQUIRED = {
    "worksheet_id": wa.worksheet_access,
    "wi_row_id": wa.wi_row_access,
    "draft_id": wa.draft_access,
    "import_id": wa.import_access,
    "run_id": wa.parse_run_access,
}

# query／body 欄位名看起來跟工時表、列、匯入有關
FIELD_RELATED = re.compile(r"worksheet|wi_row|import")

# 看起來跟工時表有關的路徑參數名稱；不在 REQUIRED 也不在 ALLOW 就失敗
RELATED = re.compile(r"worksheet|wi_row|draft|import|run_id|layout|cycle|process_version")

# (路徑, 參數) → 理由。白名單只放「刻意不守」的
ALLOW = {
    ("/api/v2/layouts/{layout_id}", "layout_id"): (
        "設置版本跟著所屬工時表版本走（S2）：處理函式內用 `layout_service.layout_visible` 反查 process_version_id 後過 "
        "`can_access`，無權＝404（與不存在同形狀）；孤兒（process_version_id 為 NULL）維持公開。路徑參數是 layout_id、"
        "不是工時表 id，所以沒有路徑依賴；由 tests/integration/test_worksheet_access.py 驗證"
    ),
}

# 有 worksheet／wi_row／import 欄位、但守門另有做法且已逐項確認的端點（附理由；要新增請先確認有逐端點的整合測試）
SCOPED_BY_ROLE_OR_OWNER_FILTER: set[tuple[str, str]] = set()

# 除路徑參數外，body／query 另帶工時表或列 id、因此在處理函式內呼叫 require_* 的端點；
# 由 tests/integration/test_worksheet_access.py 逐一以非擁有者驗證 404
INLINE_GUARDED = {
    ("POST", "/api/v2/imports/upload"),  # query worksheet_id
    ("POST", "/api/v2/imports/{import_id}/submit"),  # body worksheet_id
    ("POST", "/api/v2/worksheets/nl-draft"),  # body worksheet_id（選填）
    ("POST", "/api/v2/dsx/a3-distance"),  # body wi_row_id（選填）
    ("GET", "/api/v2/cases"),  # 清單過濾
    ("GET", "/api/v2/skus/{sku_id}/worksheets"),  # 清單過濾
    ("GET", "/api/v2/skus/{sku_id}/layouts"),  # 清單照所屬工時表版本過濾（S2；孤兒公開）
    ("GET", "/api/v2/layouts/{layout_id}"),  # 單筆照所屬工時表版本 can_access（S2）
}


def _deps(dependant, acc: set) -> set:
    for sub in dependant.dependencies:
        acc.add(sub.call)
        _deps(sub, acc)
    return acc


def _params(path: str) -> list[str]:
    return re.findall(r"\{(\w+)", path)


def test_every_worksheet_related_route_declares_the_guard():
    app = create_app()
    checked = 0
    missing: list[str] = []
    unknown: list[str] = []
    for r in iter_mounted_api_routes(app):
        calls = _deps(r.dependant, set())
        for p in _params(r.path):
            if p in REQUIRED:
                checked += 1
                if REQUIRED[p] not in calls:
                    missing.append(f"{r.label} 缺 {REQUIRED[p].__name__}")
            elif RELATED.search(p) and (r.path, p) not in ALLOW:
                unknown.append(f"{r.label} 的路徑參數 {p} 不認得（請掛守門或加白名單並附理由）")
    assert checked >= 60, f"走訪到的工時表端點只有 {checked}，走訪邏輯可能失效"
    assert not missing, "以下端點沒有存取守門：\n" + "\n".join(missing)
    assert not unknown, "\n".join(unknown)


def test_guard_is_resolved_before_role_dependency():
    """守門必須排在 require_role 之前：非擁有者對需要較高角色的端點也要拿 404，而不是 403。"""
    app = create_app()
    bad: list[str] = []
    checked = 0  # 同時有守門與 require_role 的端點數（至少命中一批，避免標記改名後整支空轉）
    for r in iter_mounted_api_routes(app):
        if not any(p in REQUIRED for p in _params(r.path)):
            continue
        if any(hasattr(d.call, "__role_guard__") for d in r.dependant.dependencies):
            checked += 1
        order = [getattr(d.call, "__worksheet_guard__", False) for d in r.dependant.dependencies]
        first_guard = order.index(True) if True in order else None
        if first_guard is None:
            continue
        # 守門前面只允許 current_user／session 這類無角色門檻的依賴
        for d in r.dependant.dependencies[:first_guard]:
            if hasattr(d.call, "__role_guard__"):  # require_role 回傳的內層函式（以屬性標記，不靠名稱）
                bad.append(r.label)
    assert not bad, "require_role 排在守門之前：\n" + "\n".join(bad)
    assert checked >= 40, f"檢查到的「守門＋角色門檻」端點只有 {checked}，走訪邏輯可能空轉"


def test_every_route_with_worksheet_like_query_or_body_fields_is_listed():
    """query／body 欄位名含 worksheet、wi_row、import 的端點（路徑沒帶參數、守門在處理函式內）要列入 INLINE_GUARDED，
    強迫新端點表態；列入的由 tests/integration/test_worksheet_access.py 以非擁有者驗證 404。"""
    app = create_app()
    found: set[tuple[str, str]] = set()
    for r in iter_mounted_api_routes(app):
        if any(p in REQUIRED for p in _params(r.path)):
            continue  # 路徑參數已由守門依賴處理
        names = [f.name for f in r.dependant.query_params]
        for bp in r.dependant.body_params:  # body：單一 Pydantic 模型就展開欄位名，否則用參數名（含 Form／File）
            model = getattr(getattr(bp, "field_info", None), "annotation", None)
            fields = getattr(model, "model_fields", None)
            names += list(fields) if fields else [bp.name]
        if any(FIELD_RELATED.search(n) for n in names):
            for m in r.methods:
                found.add((m, r.path))
    assert len(found) >= 3, f"掃到的端點只有 {len(found)}，走訪邏輯可能空轉"
    missing = found - INLINE_GUARDED - SCOPED_BY_ROLE_OR_OWNER_FILTER
    assert not missing, "以下端點的 query／body 帶工時表或匯入欄位，卻沒列入 INLINE_GUARDED（或附理由的白名單）：\n" + "\n".join(
        f"{m} {p}" for m, p in sorted(missing))


def test_allowlist_has_reasons_and_inline_routes_exist():
    assert all(ALLOW.values())
    app = create_app()
    have = {(m, r.path) for r in iter_mounted_api_routes(app) for m in r.methods}
    assert INLINE_GUARDED <= have, INLINE_GUARDED - have
    assert {p for p, _ in ALLOW} <= {r.path for r in iter_mounted_api_routes(app)}
