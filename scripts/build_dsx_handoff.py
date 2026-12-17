#!/usr/bin/env python3
"""把 DSX 交付包打成一個 zip（契約、說明、範例檔、自我檢查腳本、假 DSX）。

    python3 scripts/build_dsx_handoff.py [輸出路徑]    # 預設 /tmp/most-dsx-handoff-<契約版本>.zip

來源都在 repo 內（單一事實來源），zip 只是交付用的快照，不進版控。
"""
from __future__ import annotations

import pathlib
import re
import sys
import zipfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
ARCH = ROOT / "docs" / "architecture"
HANDOFF = ARCH / "dsx-handoff"


def main() -> None:
    contract = ARCH / "dsx-station-layout-contract.md"
    ver = re.search(r"契約（(v[\d.]+)）", contract.read_text(encoding="utf-8"))
    if ver is None:
        sys.exit("契約標題找不到版本（預期「# MOST ↔ DSX 工作站設置契約（vX.Y）」）")
    out = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else pathlib.Path(f"/tmp/most-dsx-handoff-{ver.group(1)}.zip")
    files: list[tuple[pathlib.Path, str]] = [(contract, "dsx-station-layout-contract.md"),
                                             (ROOT / "scripts" / "dsx_dummy_server.py", "dsx-handoff/dsx_dummy_server.py")]
    files += [(p, f"dsx-handoff/{p.relative_to(HANDOFF)}") for p in sorted(HANDOFF.rglob("*")) if p.is_file() and "__pycache__" not in p.parts]
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for src, arc in files:
            z.write(src, arc)
    print(f"{out}  ({len(files)} files)")


if __name__ == "__main__":
    main()
