#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""reconcile_credit —— 冲销票 × 可出凭证 × 签态 × 窖位态 跨表双写联查对账 CLI。

直接复用后端 db.credit_reconcile()（与 /api/credit/reconcile 同一真相，避免脚本另写一套 SQL 造成假绿）。

用法：
  python3 /workspace/scripts/reconcile_credit.py --data-dir /tmp/cc-live-data [--pretty]
  CHEESECAVE_DATA=/tmp/cc-live-data python3 /workspace/scripts/reconcile_credit.py

退出码：
  0  无残废差异（所有已熄签木箱三齐）；
  2  发现 crippled 差异（签已熄但缺冲销/缺恢复）；
  1  运行/路径错误。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path


def main() -> int:
    ap = argparse.ArgumentParser(description="出厂作废信用闭环跨表对账")
    ap.add_argument("--data-dir", default=os.environ.get("CHEESECAVE_DATA") or "/data",
                    help="服务使用的 CHEESECAVE_DATA 目录")
    ap.add_argument("--db", default=None, help="直接指定 sqlite 文件路径（优先于 --data-dir）")
    ap.add_argument("--pretty", action="store_true", help="JSON 缩进输出")
    args = ap.parse_args()

    db_file = Path(args.db) if args.db else Path(args.data_dir) / "cheesecave.sqlite3"
    if not db_file.is_file():
        print(json.dumps({"error": f"数据库不存在: {db_file}"}, ensure_ascii=False))
        return 1

    backend_dir = Path(__file__).resolve().parents[1] / "backend"
    sys.path.insert(0, str(backend_dir))
    try:
        import db  # type: ignore
    except Exception as e:  # pragma: no cover
        print(f"[reconcile] 无法导入后端 db 模块（{backend_dir}）：{e}", file=sys.stderr)
        return 1

    # db 模块在导入时按环境变量定型 DATA/DB_PATH；这里显式重指到目标库。
    db.DATA = db_file.parent
    db.DB_PATH = db_file

    rec = db.credit_reconcile()
    print(json.dumps(rec, ensure_ascii=False, indent=2 if args.pretty else None))

    totals = rec.get("totals", {})
    print(
        f"\n[reconcile] 总计 {totals.get('crates', 0)} 箱："
        f"闭环 {totals.get('closed', 0)} / 残废 {totals.get('crippled', 0)} / "
        f"意图待升正 {totals.get('intent_pending', 0)} / 在链 {totals.get('active', 0)}",
        file=sys.stderr,
    )
    if rec.get("discrepancies"):
        print(f"[reconcile] 发现 {len(rec['discrepancies'])} 条残废差异（出厂灯必须红）：", file=sys.stderr)
        for d in rec["discrepancies"]:
            print(
                f"  - {d.get('crate_no')}: {'、'.join(d.get('missing') or [])} "
                f"(签={d.get('seal_status')} 架={d.get('rack_status')} "
                f"冲销={d.get('reversal_no') or '无'} 凭证={d.get('release_no') or '无'})",
                file=sys.stderr,
            )
        return 2
    print("[reconcile] 无残废差异：已熄签木箱均三齐，对账干净。", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
