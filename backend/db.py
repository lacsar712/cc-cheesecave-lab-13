# -*- coding: utf-8 -*-
from __future__ import annotations
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DATA = Path(os.environ.get("CHEESECAVE_DATA") or "/data")
DB_PATH = DATA / "cheesecave.sqlite3"

SCHEMA = """
CREATE TABLE IF NOT EXISTS milk_tank(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  tank_no TEXT NOT NULL,
  farm TEXT NOT NULL,
  liters REAL NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS curd_cut(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  curd_no TEXT NOT NULL,
  tank_no TEXT NOT NULL,
  cut_min REAL NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS press_form(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  press_no TEXT NOT NULL,
  curd_no TEXT NOT NULL,
  press_bar REAL NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS brine_bath(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  brine_no TEXT NOT NULL,
  press_no TEXT NOT NULL,
  salt_pct REAL NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS cave_rack(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  rack_no TEXT NOT NULL,
  brine_no TEXT NOT NULL,
  shelf TEXT NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS flip_patrol(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  flip_no TEXT NOT NULL,
  rack_no TEXT NOT NULL,
  flip_n REAL NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS ripen_judge(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ripen_no TEXT NOT NULL,
  rack_no TEXT NOT NULL,
  days REAL NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS crate_seal(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  crate_no TEXT NOT NULL,
  ripen_no TEXT NOT NULL,
  box_code TEXT NOT NULL,
  status TEXT NOT NULL,
  note TEXT,
  actor TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  username TEXT UNIQUE NOT NULL,
  password TEXT NOT NULL,
  role TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS audit_log(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  table_name TEXT, row_id INTEGER, action TEXT, detail TEXT, actor TEXT, created_at TEXT
);
CREATE TABLE IF NOT EXISTS crate_reversal(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  reversal_no TEXT NOT NULL UNIQUE,
  crate_no TEXT NOT NULL,
  seal_id INTEGER,
  ripen_no TEXT,
  rack_no TEXT,
  tank_no TEXT,
  kind TEXT NOT NULL DEFAULT '出厂作废冲销',
  status TEXT NOT NULL DEFAULT '正式',
  actor TEXT,
  reason TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_crate_reversal_crate_formal
  ON crate_reversal(crate_no) WHERE status='正式';
CREATE TABLE IF NOT EXISTS rack_release(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  release_no TEXT NOT NULL UNIQUE,
  crate_no TEXT NOT NULL,
  reversal_no TEXT,
  seal_id INTEGER,
  rack_no TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT '可出',
  actor TEXT,
  reason TEXT,
  created_at TEXT,
  updated_at TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_rack_release_crate ON rack_release(crate_no);
CREATE TABLE IF NOT EXISTS void_intent(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  intent_no TEXT NOT NULL UNIQUE,
  crate_no TEXT NOT NULL,
  seal_id INTEGER,
  snapshot TEXT,
  missing TEXT,
  mode TEXT NOT NULL DEFAULT 'beta',
  status TEXT NOT NULL DEFAULT '待升正',
  actor TEXT,
  note TEXT,
  created_at TEXT,
  updated_at TEXT,
  promoted_at TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_void_intent_active
  ON void_intent(crate_no) WHERE status='待升正';
"""

# ---- 出厂作废信用域状态词 ----
CREDIT_SEAL_VOIDED = '已作废'
CREDIT_RACK_LOCKED = '锁扣'
CREDIT_RACK_AVAILABLE = '可出'
CREDIT_REVERSAL_FORMAL = '正式'
CREDIT_INTENT_PENDING = '待升正'
CREDIT_INTENT_PROMOTED = '已升正'

# 冲销票 × 可出凭证 × 签态 × 窖位态 的跨表双写联查（链：箱→熟成→架→盐渍→压榨→凝乳→奶）
CREDIT_JOINT_SQL = """
SELECT c.id AS seal_id, c.crate_no AS crate_no, c.ripen_no AS ripen_no,
       c.status AS seal_status, c.note AS seal_note, c.actor AS seal_actor,
       rj.id AS ripen_id, rj.rack_no AS ripen_rack_no,
       r.id AS rack_id, r.rack_no AS rack_no, r.status AS rack_status,
       rv.id AS reversal_id, rv.reversal_no AS reversal_no, rv.status AS reversal_status,
       rr.id AS release_id, rr.release_no AS release_no, rr.status AS release_status,
       vi.id AS intent_id, vi.intent_no AS intent_no, vi.status AS intent_status,
       vi.missing AS intent_missing
FROM crate_seal c
LEFT JOIN ripen_judge rj ON rj.ripen_no = c.ripen_no
LEFT JOIN cave_rack r ON r.rack_no = rj.rack_no
LEFT JOIN crate_reversal rv ON rv.crate_no = c.crate_no AND rv.status = '正式'
LEFT JOIN rack_release rr ON rr.crate_no = c.crate_no
LEFT JOIN void_intent vi ON vi.crate_no = c.crate_no AND vi.status = '待升正'
ORDER BY c.id DESC
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def connect() -> sqlite3.Connection:
    DATA.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def ensure_db() -> None:
    # 整段 SCHEMA 放在一个事务里执行，避免每条 DDL 各自提交/fsync（测试每库都要建表）。
    statements = [s.strip() for s in SCHEMA.split(";") if s.strip()]
    with connect() as conn:
        conn.execute("BEGIN")
        for stmt in statements:
            conn.execute(stmt)
        conn.commit()


def audit(table: str, row_id: int, action: str, detail: str, actor: str) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT INTO audit_log(table_name, row_id, action, detail, actor, created_at) VALUES (?,?,?,?,?,?)",
            (table, row_id, action, detail, actor, now_iso()),
        )
        conn.commit()


def audit_on(conn: sqlite3.Connection, table: str, row_id: int | None, action: str,
             detail: str, actor: str) -> None:
    """在调用方事务连接上写审计账册（与业务写同事务，回滚则账册一并回滚）。"""
    conn.execute(
        "INSERT INTO audit_log(table_name, row_id, action, detail, actor, created_at) VALUES (?,?,?,?,?,?)",
        (table, row_id, action, detail, actor, now_iso()),
    )


def classify_credit_row(row: dict[str, Any]) -> dict[str, Any]:
    """按联查行判定木箱作废信用态。

    closed     : 签已熄且正式冲销票 + 可出凭证 + 架恢复「可出」三齐；
    crippled   : 签已熄（或被当作作废）但冲销/恢复缺项 —— 残废，出厂灯必须红；
    intent_pending : 乙案意图已快照、正式零改、待升正；
    active     : 在链正常木箱，尚无作废动作。
    """
    has_reversal = bool(row.get("reversal_id")) and row.get("reversal_status") == CREDIT_REVERSAL_FORMAL
    has_release = bool(row.get("release_id"))
    rack_available = str(row.get("rack_status") or "") == CREDIT_RACK_AVAILABLE
    seal_voided = str(row.get("seal_status") or "") == CREDIT_SEAL_VOIDED

    missing: list[str] = []
    if not has_reversal:
        missing.append("缺冲销")
    if not (has_release and rack_available):
        missing.append("缺恢复")

    if seal_voided:
        if has_reversal and has_release and rack_available:
            return {"state": "closed", "missing": []}
        return {"state": "crippled", "missing": missing}
    if row.get("intent_id"):
        return {"state": "intent_pending", "missing": missing}
    return {"state": "active", "missing": []}


def credit_joint_rows(conn: sqlite3.Connection | None = None) -> list[dict[str, Any]]:
    """冲销票 × 可出凭证 × 签/架 的跨表双写联查（可复用调用方事务连接）。"""
    own = conn is None
    if own:
        conn = connect()
    try:
        rows = conn.execute(CREDIT_JOINT_SQL).fetchall()
    finally:
        if own:
            conn.close()
    out: list[dict[str, Any]] = []
    for r in rows:
        d = dict(r)
        d.update(classify_credit_row(d))
        out.append(d)
    return out


def credit_reconcile() -> dict[str, Any]:
    """跨表对账：联查行 + 差异（残废）清单 + 分态计数。"""
    rows = credit_joint_rows()
    discrepancies = [
        {
            "crate_no": r["crate_no"],
            "seal_id": r["seal_id"],
            "state": r["state"],
            "missing": r["missing"],
            "seal_status": r["seal_status"],
            "rack_status": r["rack_status"],
            "reversal_no": r["reversal_no"],
            "release_no": r["release_no"],
        }
        for r in rows
        if r["state"] == "crippled"
    ]
    totals = {
        "crates": len(rows),
        "closed": sum(1 for r in rows if r["state"] == "closed"),
        "crippled": sum(1 for r in rows if r["state"] == "crippled"),
        "intent_pending": sum(1 for r in rows if r["state"] == "intent_pending"),
        "active": sum(1 for r in rows if r["state"] == "active"),
    }
    return {"rows": rows, "discrepancies": discrepancies, "totals": totals}
