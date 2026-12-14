"""V5 翻譯串接的實跑檢查（對真的 ai_service；不連資料庫、不寫資料）。

用法（金鑰從檔案讀，不印出）：
    DDM_AI_SERVICE_ENABLED=true DDM_AI_SERVICE_BASE_URL=http://172.17.0.1:8610 \
    DDM_AI_SERVICE_ALLOWED_HOSTS=172.17.0.1 DDM_AI_SERVICE_ALLOW_PLAINTEXT=true \
    DDM_AI_SERVICE_KEY_FILE=~/.secrets/most-ai-service.key DDM_AI_SERVICE_TIMEOUT_S=120 \
    PYTHONPATH=src python scripts/smoke_translate.py [--single-only|--batch-only]

ai_service 要 MOST 回報：單筆與批次各跑一次的結果、批次的規則回報欄位。輸出只印統計與譯文（測試句不含機敏資料）。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time

from ddm_v2.ai_integration.config import load_config, validate_config
from ddm_v2.ai_integration.schema import TEXT_TRANSLATE
from ddm_v2.ai_integration.translate import (
    DEFAULT_TRANSLATE_BUNDLE,
    GlossaryEntry,
    TranslateClient,
    TranslateItem,
    translate_config,
)

GLOSSARY = [
    GlossaryEntry(en="chassis", zh="機箱", zh_aliases=("機殼",)),
    GlossaryEntry(en="electric screwdriver", zh="電動起子"),
    GlossaryEntry(en="tray", zh="料盤"),
]
ZH = [
    "右手拿取電動起子，鎖附兩顆螺絲至機箱",
    "雙手將機箱從輸送帶搬至工作台",
    "目視檢查料盤內的零件數量，約 3 秒",
    "左手按住機殼，右手取 2 顆螺絲",
    "走 5 步至成品架放置成品",
]
EN = [
    "Take the chassis from the conveyor with both hands.",
    "Pick up the electric screwdriver and fasten two screws.",
    "Place the tray on the rack, wait 3 seconds.",
]


async def main(args: argparse.Namespace) -> int:
    cfg = load_config()
    if not cfg.enabled:
        print("DDM_AI_SERVICE_ENABLED 未開", file=sys.stderr)
        return 2
    tcfg = translate_config(cfg, DEFAULT_TRANSLATE_BUNDLE)
    validate_config(tcfg, kind=TEXT_TRANSLATE)  # 金鑰、位址、時限、bundle 用途與 hash 一次檢查
    client = TranslateClient(tcfg)
    rc = 0
    if not args.batch_only:
        print("== 單筆 ==")
        for text, (s, t) in [(ZH[0], ("zh", "en")), (EN[0], ("en", "zh")), (ZH[2], ("zh", "en")),
                             ("拿取16條DIMM插入主板，按壓3秒並確認2次", ("zh", "en"))]:
            r = await client.translate(text, source=s, target=t, glossary=GLOSSARY)
            flagged = {k: v for k, v in (r.reports or {}).items() if v}
            print(f"{s}→{t} [{r.model_served} {r.prompt_variant}/{r.prompt_version}] {text!r} -> {r.text!r} 回報={flagged}")
    if not args.single_only:
        print("== 批次 ==")
        items = [TranslateItem(f"z{i}", t, "zh", "en") for i, t in enumerate(ZH)]
        items += [TranslateItem(f"e{i}", t, "en", "zh") for i, t in enumerate(EN)]
        # 命名空間帶時間：idempotency_key 由內容決定，同內容在 24 小時窗口內會拿到同一個 run（不是新的實跑）
        ns = "smoke-" + time.strftime("%Y%m%d%H%M%S")
        res = await client.translate_batch(items, glossary=GLOSSARY, poll_interval_s=1.0, key_namespace=ns)
        print(f"run={res.run_id} ok={res.ok_count} failed={res.failed_count} polls={res.polls} {res.latency_ms} ms")
        flagged = 0
        for r in res.items:
            reports = {k: v for k, v in r.reports.items() if v}
            flagged += bool(reports)
            print(json.dumps({"id": r.item_id, "status": r.status, "tr": r.translation, "err": r.error_code,
                              "reports": reports}, ensure_ascii=False))
        print(f"有規則回報的筆數：{flagged}/{len(res.items)}")
        rc = 0 if res.failed_count == 0 else 1
    return rc


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--single-only", action="store_true")
    ap.add_argument("--batch-only", action="store_true")
    sys.exit(asyncio.run(main(ap.parse_args())))
