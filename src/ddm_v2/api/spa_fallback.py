"""前端網址路由的後端配合（2026-12-29 網址路由）：深連結（`/cases/<id>/step/3` 等）回 SPA 的 index.html。

做成 404 handler 而不是 `/{path:path}` catch-all route：catch-all 會讓「對不存在路徑的 POST／PUT」
從 404 變成 405，也會讓 route 對帳多出一條。handler 只在**本來就要回 404** 時介入，且只對
GET／HEAD、非 `/api`、非 `/assets`、最後一段沒有副檔名（`/favicon.ico`、`/x.js` 仍是 404）的請求。
`/api/**` 不存在的路徑維持原本的 404 JSON。

注意：未知路徑的 404 不走 ADR-034 錯誤信封（照原行為，保留 FastAPI 預設的 `{"detail": "Not Found"}`）；
route 內主動丟的 NotFoundError 才是信封，由 error_handlers 處理，不經過這裡的 404 handler。
回 index.html 一律帶 `Cache-Control: no-cache`，讓前端改版後深連結不吃到舊的 index（它引用帶 hash 的 assets）。
"""
from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import FileResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

NO_CACHE = {"Cache-Control": "no-cache"}
_NO_FALLBACK_PREFIXES = ("/api/", "/assets/")
_NO_FALLBACK_EXACT = frozenset({"/api", "/assets", "/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect"})


def is_spa_path(method: str, path: str) -> bool:
    if method not in ("GET", "HEAD"):
        return False
    if path in _NO_FALLBACK_EXACT or path.startswith(_NO_FALLBACK_PREFIXES):
        return False
    return "." not in path.rsplit("/", 1)[-1]


def install_spa_fallback(app: FastAPI, dist: Path) -> None:
    @app.exception_handler(404)
    async def _not_found(request: Request, exc: StarletteHTTPException):
        index = dist / "index.html"
        if is_spa_path(request.method, request.url.path) and index.exists():
            return FileResponse(index, headers=NO_CACHE)
        return await http_exception_handler(request, exc)
