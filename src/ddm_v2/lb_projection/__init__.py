"""LB 投影層（`lb_projection`）：MOST worksheet → LB task CSV 的確定性翻譯。

最高原則：`docs/lb-integration/MOST_LB_DATA_CONTRACT_SPEC.md`（`most-lb-csv-v1.3`）。
邊界：`docs/decisions/ADR-035-lb-projection-layer-and-motion-decomposition.md`；
一個 motion 一列（不拆工具動作、20 欄）：`docs/decisions/ADR-044-lb-csv-v1-3-no-tool-split.md`。

本層**不 import** SQLAlchemy／FastAPI；唯一外部相依是 `most_engine.level.validate`（實作書 §1）。
DB 存取留在 `services/v2/export_service.py`。

公開表頭凍結所需的 `COLUMNS`／`CONTRACT_VERSION`；其餘 API 見 `project.project_rows`。
"""
from __future__ import annotations

from ddm_v2.lb_projection.emit import COLUMNS, CONTRACT_VERSION

__all__ = ["COLUMNS", "CONTRACT_VERSION"]
