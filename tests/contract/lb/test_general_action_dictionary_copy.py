"""General 動作字典的 MOST 複本必須與 LB 檔案內容相同（ADR-044；LB 回覆 Q7）。

LB 以 `general_action_dictionary.json` 分類 General 列的 `action` 文字，LB 加詞只改那個檔、不改程式；
MOST 的匯出前檢查（`lb_projection.general_dictionary`）用複本模擬同一份分類。LB 改字典時，
這個測試變紅＝重抄複本。LB 目錄不存在（CI 等）→ skip。

複本來源：LB master `src/optimization/features/general_task/general_action_dictionary.json`，commit `354ab287`。
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from ddm_v2.lb_projection.general_dictionary import DICTIONARY_PATH

pytestmark = pytest.mark.contract

_REL = "src/optimization/features/general_task/general_action_dictionary.json"
# LB repo 位置：環境變數 LB_REPO_DIR 優先，否則依序試這兩個預設路徑。
_DEFAULT_LB_DIRS = (
    "/home/howard/workspace/lb_wt_e2e",
    "/home/howard/workspace/line-balance_stream-weaver_v2",
)


def _candidates() -> list[Path]:
    env = os.environ.get("LB_REPO_DIR")
    dirs = [env] if env else list(_DEFAULT_LB_DIRS)
    return [Path(d) / _REL for d in dirs]


def test_copy_exists_and_is_wellformed() -> None:
    raw = json.loads(DICTIONARY_PATH.read_text(encoding="utf-8"))
    assert raw["priority"] == ["first_station_once", "outbound", "inbound"]
    assert set(raw["categories"]) == set(raw["priority"])


def test_copy_equals_lb_file() -> None:
    tried = _candidates()
    found = next((p for p in tried if p.exists()), None)
    if found is None:
        pytest.skip("LB 字典不在本機，試過：" + "；".join(str(p) for p in tried))
    assert json.loads(DICTIONARY_PATH.read_text(encoding="utf-8")) == json.loads(found.read_text(encoding="utf-8"))
