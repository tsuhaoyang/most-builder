"""ai_service 輸出 schema 的 MOST 端複本（ADR-037 D2）。

ai_service 的 `structured-completion` 要求呼叫端送 `json_schema`（服務端用來驗證模型輸出，
不送給模型；ai_service ADR-002 D3）。MOST 持有一份複本 `schemas/wi-motion-parse.schema.json`，
來源與版本：

- 來源：`~/workspace/ai_service` 的 `packs/most/schemas/` 下對應 bundle 的檔案（見 `SCHEMAS`）
- poc003：`wi-motion-parse.schema.json`，commit `df399fc`（2026-11-14 複製）
- poc004：`wi-motion-parse.constrained.schema.json`，commit `7560d0d`（2026-11-27 複製；S-086 約束解碼）
- poc005：與 poc004 同一份檔（S-095 只換模型；2026-12-04 對 ai_service b00daf5 核對 sha256 相同）。
  上游若讓 poc005 的 schema 與 poc004 分岔，要拆成獨立複本檔。
- poc006：`wi-motion-parse-v2.constrained.schema.json`，ai_service main `658d5d4`（2026-12-11 複製；S-097）。
  motion 多 `from`／`to`／`component`（string|null）與 `from_inferred`／`to_inferred`（boolean），其他不變。
- poc007：`wi-motion-parse-v3.constrained.schema.json`，ai_service main `6ee900d`（檔案最後修改於 `0af29e0`，2026-12-17 複製；
  S-106）。motion 拿掉 `from_inferred`／`to_inferred`，GM 的 `to` 必填非 null，CM 有移動起點時可填 `from`。
  「推定」改由 MOST 以原句判斷（`mapper.is_inferred`，依 ai_service 契約 §3.5.6 的比對規則），所以這個 bundle 的 `derive_inferred=True`。

複本是漂移風險：ai_service 改 schema＝發新 bundle code（ai_service ADR-011 D5）。換 bundle 時
必須在 `SCHEMAS` 加上該 bundle 的複本、sha256 與來源 commit；`tests/contract/ai_service/` 會在 hash 不符時變紅。
已向 ai_service 提出「bundle 改用內建 schema 或提供 schema hash 查詢」（實作計畫 §7 第 3 項）。
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

WI_MOTION_PARSE = "wi-motion-parse"
TEXT_TRANSLATE = "text-translate"


@dataclass(frozen=True)
class VendoredSchema:
    path: Path
    sha256: str
    source_commit: str
    # bundle 的用途：`validate_config` 依此擋「把翻譯 bundle 設成解析 bundle」這類設定錯誤
    kind: str = WI_MOTION_PARSE
    # True＝輸出沒有 `*_inferred`，「句子沒寫、模型推定」由 MOST 拿原句比對判斷（poc007 起；ai_service 契約 §3.5.6）。
    # False＝沿用模型自報的旗標（poc006，不可靠，只用來標示）。
    derive_inferred: bool = False


_DIR = Path(__file__).parent / "schemas"

# bundle code → 送給 ai_service 的 json_schema 複本。約束解碼（poc004 起）用的是**呼叫端送的** schema，
# 送錯 bundle 的 schema 會被拒（ai_service 2026-11-27 通知：poc004 收舊 schema 會拒；schema 送錯時 Ollama 回 400，
# ai_service 轉成 502 PROVIDER_UNREACHABLE，不要誤認成 Ollama 掉線）。換 bundle 只改 `DDM_AI_SERVICE_BUNDLE_CODE`，複本由這張表依 bundle 選。
# 新增 bundle：從 ai_service `main` 複製 pack 檔、填 sha256 與 commit；`tests/contract/ai_service/` 會驗 hash 與 code 清單。
SCHEMAS: dict[str, VendoredSchema] = {
    "most-wi-motion-parse-poc003": VendoredSchema(
        _DIR / "wi-motion-parse.schema.json",
        "180c72803551c50192f596dc5974a8595362a65aa077ef603fea7845ca5442a3",
        "df399fc",
    ),
    # S-086：motion 改 oneOf（GM／CM 分開），response_format=json_schema 約束解碼；輸出形狀與 poc003 相同
    "most-wi-motion-parse-poc004": VendoredSchema(
        _DIR / "wi-motion-parse.constrained.schema.json",
        "71d2157ded5d364c3144635f02c630f8ddbb2e2586df411e9ab7eb5df3828a5c",
        "7560d0d",
    ),
    # S-095：與 poc004 只差模型（llama3.1:latest），schema 完全相同（ai_service b00daf5 確認仍是 7560d0d 那份）。
    # 只供流程與穩定性驗證，不作品質基準。
    "most-wi-motion-parse-poc005": VendoredSchema(
        _DIR / "wi-motion-parse.constrained.schema.json",
        "71d2157ded5d364c3144635f02c630f8ddbb2e2586df411e9ab7eb5df3828a5c",
        "7560d0d",
    ),
    # S-097（ADR-040 V6）：qwen2.5:7b；每個 motion 加 from／to／component 與 from_inferred／to_inferred。
    # 只走路徑 A（單句）；*_inferred 由模型自報、不可靠，MOST 只拿來標「AI 推定」，不影響 TMU。
    "most-wi-motion-parse-poc006": VendoredSchema(
        _DIR / "wi-motion-parse-v2.constrained.schema.json",
        "738bfc9e827906455dd5651bb864bc1f67ae1c9d16aad62e4556c3ae0f9506fc",
        "658d5d4",
    ),
    # S-106（ADR-040 V6 後續）：拿掉 *_inferred（MOST 以原句判斷）、GM `to` 必填、CM 有移動起點可填 `from`、中文輸出一律繁體
    # （簡體經 ai_service validator 檢查，重試後仍違規回 422，MOST 降級為規則解析）。只走路徑 A；路徑 B 不得用。
    "most-wi-motion-parse-poc007": VendoredSchema(
        _DIR / "wi-motion-parse-v3.constrained.schema.json",
        "e6b328bb78eace6da376250b725e66352209af93f26e042cf630e61921faa862",
        "6ee900d",
        derive_inferred=True,
    ),
    # V5（ADR-040 D4）：中↔英短文字翻譯。ai_service main 064e88c（檔案最後修改於 15293b7），2026-12-12 複製。
    # 輸出只有 {"translation": string}（1–8000 字元）。只供流程驗證（qwen2.5:7b），譯文標「機器翻譯、待覆核」。
    "most-text-translate-poc001": VendoredSchema(
        _DIR / "text-translate.constrained.schema.json",
        "a5efa6f1dab1e964f0e5003fd9df6cfd59ed8e1f9c007ad7597d2b0a5654e3ed",
        "064e88c",
        TEXT_TRANSLATE,
    ),
}

# 相容舊名（poc003）：既有測試與量測腳本引用
SCHEMA_PATH = SCHEMAS["most-wi-motion-parse-poc003"].path
SCHEMA_SHA256 = SCHEMAS["most-wi-motion-parse-poc003"].sha256
SCHEMA_SOURCE_COMMIT = SCHEMAS["most-wi-motion-parse-poc003"].source_commit
DEFAULT_SCHEMA_BUNDLE = "most-wi-motion-parse-poc003"


class UnknownSchemaBundle(LookupError):
    """設定的 bundle code 沒有對應的 schema 複本（不猜、不退回別的 schema）。"""


def _entry(bundle_code: str) -> VendoredSchema:
    try:
        return SCHEMAS[bundle_code]
    except KeyError:
        raise UnknownSchemaBundle(bundle_code) from None


def schema_sha256(bundle_code: str = DEFAULT_SCHEMA_BUNDLE) -> str:
    return hashlib.sha256(_entry(bundle_code).path.read_bytes()).hexdigest()


@lru_cache(maxsize=8)
def _load(bundle_code: str) -> str:
    e = _entry(bundle_code)
    raw = e.path.read_bytes()
    actual = hashlib.sha256(raw).hexdigest()
    if actual != e.sha256:
        # fail-fast：複本被改過卻沒更新釘值，送出去的 schema 與宣稱的不是同一份
        raise RuntimeError(f"wi-motion-parse schema hash mismatch for {bundle_code}: {actual} != pinned {e.sha256}")
    return raw.decode("utf-8")


def wi_motion_parse_schema(bundle_code: str = DEFAULT_SCHEMA_BUNDLE) -> dict[str, Any]:
    """每次回傳新的 dict（呼叫端可修改，不影響快取）。"""
    return json.loads(_load(bundle_code))


def bundle_schema(bundle_code: str) -> dict[str, Any]:
    """任一 bundle 的 schema 複本（同 `wi_motion_parse_schema`，名稱不限於解析）。"""
    return json.loads(_load(bundle_code))


def bundle_kind(bundle_code: str) -> str:
    return _entry(bundle_code).kind


def derives_inferred(bundle_code: str) -> bool:
    """這個 bundle 的輸出沒有 `*_inferred`，推定要由 MOST 拿原句判斷（poc007 起）。"""
    return _entry(bundle_code).derive_inferred
