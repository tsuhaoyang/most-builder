#!/usr/bin/env python3
"""lb_projection_check.py — 跨 repo 冒煙檢查：把投影層產出的 task CSV 餵給 LB 端真程式。

驗證 LB 端能吃我們的 CSV：reader → validate_quantity_contract(MULTI_LINE) → GroupValidator →
is_general_candidate。印 groups／atomic／general（以 task_id 列出）。
ADR-044（v1.3）起 CSV 沒有 adjustable／tool_id／tool_action，LB 也已移除合併候選偵測，所以不再跑 merge 檢查。
LB v1.3 的上傳解析器請改用 LB 的 `CSVService.process_uploaded_file`（見 ADR-044 實作紀錄）。

用法：
    lb_projection_check.py --csv <path> [--lb-repo /home/howard/workspace/line-balance_stream-weaver_v2]

- 以 `<lb-repo>/test/.venv/bin/python`（reader/validator）跑內嵌腳本，PYTHONPATH=src。
- reader 讀 CSV 時會在檔案旁建 backup/ → 先複製 CSV 到暫存目錄再讀。
- LB repo 不存在 → 印 SKIP、exit 0（CI 不強制，跨 repo）。
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

DEFAULT_LB_REPO = "/home/howard/workspace/line-balance_stream-weaver_v2"

# reader + 契約/群組/general 驗證（在 <lb>/test/.venv、PYTHONPATH=<lb>/src 執行）
_READER_SCRIPT = r'''
import sys
csv_path = sys.argv[1]
from optimization.io.reader import read_problem_from_csv
from optimization.features.quantity.policy import validate_quantity_contract
from optimization.features.grouping.group_validator import GroupValidator
from optimization.features.general_task.processor import is_general_candidate

problem = read_problem_from_csv(csv_path)
tasks = problem.tasks
group_map = problem.group_map
atomic_map = problem.atomic_group_map

validate_quantity_contract(tasks, group_map, mode="MULTI_LINE")
GroupValidator().validate(group_map, tasks)
GroupValidator().validate_atomic_groups(atomic_map, group_map, tasks)

generals = sorted(tid for tid, t in tasks.items() if is_general_candidate(t))

print("READER_OK")
print("GROUPS", {int(k): sorted(v) for k, v in group_map.items()})
print("ATOMIC", {int(k): sorted(v) for k, v in atomic_map.items()})
print("GENERAL", generals)
'''

def _run(venv_python: Path, src: Path, script: str, csv_path: str) -> subprocess.CompletedProcess:
    import os

    env = dict(os.environ)
    env["PYTHONPATH"] = str(src)
    return subprocess.run(
        [str(venv_python), "-c", script, csv_path],
        capture_output=True, text=True, env=env,
    )


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", required=True)
    ap.add_argument("--lb-repo", default=DEFAULT_LB_REPO)
    args = ap.parse_args()

    lb = Path(args.lb_repo)
    if not lb.is_dir():
        print(f"SKIP: LB repo not found at {lb}")
        return 0

    test_py = lb / "test" / ".venv" / "bin" / "python"
    lb_src = lb / "src"
    if not test_py.exists():
        print(f"SKIP: LB test venv not found at {test_py}")
        return 0

    # reader 會在檔案旁建 backup/ → 複製到暫存目錄再讀
    with tempfile.TemporaryDirectory() as td:
        tmp_csv = Path(td) / "tasks.csv"
        shutil.copyfile(args.csv, tmp_csv)

        rc = _run(test_py, lb_src, _READER_SCRIPT, str(tmp_csv))
        print(rc.stdout.strip())
        if rc.returncode != 0:
            print("READER/VALIDATOR FAILED:", file=sys.stderr)
            print(rc.stderr.strip(), file=sys.stderr)
            return 1

    print("LB_PROJECTION_CHECK_OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
