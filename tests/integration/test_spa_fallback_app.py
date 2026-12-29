"""create_app() 實際掛上 SPA fallback 後的行為（用當前 src/frontend/dist；沒 build 就 skip）。"""
from __future__ import annotations

import uuid
from pathlib import Path

import pytest

pytestmark = pytest.mark.integration

_DIST = Path(__file__).resolve().parents[2] / "src" / "frontend" / "dist" / "index.html"


@pytest.fixture(autouse=True)
def _need_dist():
    if not _DIST.exists():
        pytest.skip("frontend 未 build（src/frontend/dist/index.html 不存在）")


@pytest.mark.asyncio
async def test_unknown_api_path_is_404_json_not_index(client):
    r = await client.get("/api/v2/definitely-not-here")
    assert r.status_code == 404
    assert r.headers["content-type"].startswith("application/json")
    assert "<html" not in r.text.lower()


@pytest.mark.asyncio
async def test_existing_not_found_endpoint_keeps_error_envelope(client):
    r = await client.get(f"/api/v2/worksheets/{uuid.uuid4()}")
    assert r.status_code == 404
    assert r.headers["content-type"].startswith("application/json")
    assert "error" in r.json()


@pytest.mark.asyncio
async def test_deep_links_return_index_without_cache(client):
    for p in ("/", f"/cases/{uuid.uuid4()}/step/3", "/cases", "/users"):
        r = await client.get(p)
        assert r.status_code == 200 and "<html" in r.text.lower(), p
        assert r.headers["cache-control"] == "no-cache", p
    assert (await client.head(f"/cases/{uuid.uuid4()}/step/3")).status_code == 200


@pytest.mark.asyncio
async def test_docs_redoc_and_api_root_are_not_fallback(client):
    docs = await client.get("/docs")
    assert docs.status_code == 200 and "swagger" in docs.text.lower()
    redoc = await client.get("/redoc")
    assert redoc.status_code == 200 and "redoc" in redoc.text.lower()
    api = await client.get("/api")
    assert api.status_code == 404 and "<html" not in api.text.lower()
    assert (await client.get("/docsfoo")).status_code == 200


@pytest.mark.asyncio
async def test_encoded_dotdot_and_slash_api(client):
    for p in ("/%2e%2e/%2e%2e/etc/passwd", "/%2Fapi/v2/me", "/%2fapi/v2/me"):
        r = await client.get(p)
        assert r.status_code in (200, 404), p
        assert "employee_no" not in r.text and "root:" not in r.text, p
