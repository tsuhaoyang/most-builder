"""前端網址路由的後端 fallback：深連結回 index.html，/api 不存在的路徑仍是 404 JSON。"""
from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from ddm_v2.api.spa_fallback import install_spa_fallback, is_spa_path

pytestmark = pytest.mark.unit


@pytest.fixture()
def client(tmp_path):
    (tmp_path / "index.html").write_text("<html>SPA</html>")
    app = FastAPI()

    @app.get("/api/v2/ping")
    def ping():
        return {"ok": True}

    install_spa_fallback(app, tmp_path)
    return TestClient(app)


def test_deep_link_returns_index(client):
    for path in ("/cases", "/cases/11111111-1111-1111-1111-111111111111/step/3", "/users"):
        r = client.get(path)
        assert r.status_code == 200 and "SPA" in r.text, path


def test_api_unknown_path_is_404_json(client):
    r = client.get("/api/v2/nope")
    assert r.status_code == 404
    assert r.headers["content-type"].startswith("application/json")
    assert client.get("/api/v2/ping").json() == {"ok": True}


def test_assets_and_files_with_extension_stay_404(client):
    assert client.get("/assets/missing.js").status_code == 404
    assert client.get("/favicon.ico").status_code == 404


def test_non_get_unknown_path_stays_404_not_405(client):
    assert client.post("/cases/x/step/3").status_code == 404


def test_no_index_built_stays_404(tmp_path):
    app = FastAPI()
    install_spa_fallback(app, tmp_path)
    assert TestClient(app).get("/cases").status_code == 404


def test_is_spa_path():
    assert is_spa_path("GET", "/cases/abc/step/1")
    assert not is_spa_path("GET", "/api")
    assert not is_spa_path("GET", "/api/v2/x")
    assert not is_spa_path("POST", "/cases")


def test_index_has_no_cache_header(client):
    assert client.get("/cases").headers["cache-control"] == "no-cache"


def test_docs_prefix_lookalikes_still_fall_back_but_docs_do_not(client):
    # /docsfoo 不是 /docs：是前端路徑（交給 SPA）；/docs、/redoc、/openapi.json 精確排除
    assert client.get("/docsfoo").status_code == 200
    assert client.get("/redocs").status_code == 200
    for p in ("/docs", "/redoc", "/openapi.json", "/api", "/assets"):
        r = client.get(p)  # 測試 app 有預設 /docs 等真路由（200）；其餘 404；都不是 SPA 殼
        assert "SPA" not in r.text, p
    assert client.get("/api").status_code == 404 and client.get("/assets").status_code == 404
    assert not is_spa_path("GET", "/docs") and is_spa_path("GET", "/docsfoo")


def test_head_gets_index_and_head_unknown_api_is_404(client):
    assert client.head("/cases").status_code == 200
    assert client.head("/api/v2/nope").status_code == 404


def test_encoded_traversal_and_api_never_leak_api_or_files(client, tmp_path):
    (tmp_path.parent / "secret.txt").write_text("secret")
    for p in ("/%2e%2e/secret.txt", "/%2e%2e/%2e%2e/etc/passwd", "/%2Fapi/v2/ping", "/%2fapi/v2/ping"):
        r = client.get(p)
        # 只可能是 SPA 殼（200 index）或 404；絕不能是 API 的 JSON 或檔案內容
        assert "secret" not in r.text and '"ok"' not in r.text, p
        assert r.status_code in (200, 404), p
        if r.status_code == 200:
            assert "SPA" in r.text, p


def test_encoded_slash_after_api_is_decoded_to_the_real_route(client):
    # /api%2Fv2/ping 被解碼成 /api/v2/ping：與直接打同一條 route 完全一致（不是 fallback 的繞過）
    assert client.get("/api%2Fv2/ping").json() == client.get("/api/v2/ping").json() == {"ok": True}
