# -*- coding: utf-8 -*-
"""奶酪成熟窖 · 出窖封箱（扣留匣/铅封/放行证/F0/渥堆/轧染 禁同骨）。"""
from __future__ import annotations

import json
import sqlite3
from typing import Any

import db
from db import audit, connect, now_iso
from services import racks_svc
from services.credit import CreditError, CreditRejected, VoidConflict, new_doc_no, join_missing

# 测试与路由统一从 crates_svc 取异常契约
__all__ = [
    "list_items", "get_item", "create_item", "update_status", "search_keyword",
    "summarize", "page_bundle",
    "void_crate", "register_void_intent", "promote_void_intent", "repair_crippled",
    "void_detail", "list_reversals", "list_intents", "archive_crippled",
    "list_credit_view", "review_bundle",
    "CreditRejected", "VoidConflict", "CreditError",
]

VOID_SEAL_STATUS = db.CREDIT_SEAL_VOIDED
RACK_AVAILABLE_STATUS = db.CREDIT_RACK_AVAILABLE


def list_items(limit: int = 200) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute("SELECT * FROM crate_seal ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]


def get_item(item_id: int) -> dict[str, Any] | None:
    with connect() as conn:
        r = conn.execute("SELECT * FROM crate_seal WHERE id=?", (item_id,)).fetchone()
    return dict(r) if r else None


def create_item(payload: dict[str, Any], actor: str) -> dict[str, Any]:
    data = dict(payload or {})
    data.setdefault("status", '草稿')
    data.setdefault("note", "")
    data.setdefault("actor", "system")
    if data.get("crate_no") in (None, ""):
        raise ValueError("crate_no不能为空")
    if data.get("ripen_no") in (None, ""):
        raise ValueError("ripen_no不能为空")
    if data.get("box_code") in (None, ""):
        raise ValueError("box_code不能为空")
    if data.get("status") in (None, ""):
        raise ValueError("status不能为空")

    data["created_at"] = now_iso()
    data["updated_at"] = now_iso()
    data["actor"] = actor or data.get("actor") or "system"
    cols = ['crate_no', 'ripen_no', 'box_code', 'status', 'note', 'actor', 'created_at', 'updated_at']
    values = [data.get(c) for c in cols]
    ph = ", ".join("?" for _ in cols)
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO crate_seal (" + ", ".join(cols) + ") VALUES (" + ph + ")",
            values,
        )
        conn.commit()
        item_id = int(cur.lastrowid)
    audit("crate_seal", item_id, "create", "出窖封箱写入", actor)
    item = get_item(item_id)
    if not item:
        raise ValueError("写入后读取失败")
    return item


def update_status(item_id: int, status: str, actor: str) -> dict[str, Any]:
    if not status:
        raise ValueError("状态不能为空")
    from services.policy import transition_note, validate_status
    validate_status("crate_seal", status)
    old = get_item(item_id)
    if not old:
        raise ValueError("记录不存在")
    with connect() as conn:
        conn.execute(
            "UPDATE crate_seal SET status=?, updated_at=? WHERE id=?",
            (status, now_iso(), item_id),
        )
        conn.commit()
    audit("crate_seal", item_id, "status", transition_note("crate_seal", str(old.get("status")), status), actor)
    item = get_item(item_id)
    if not item:
        raise ValueError("记录不存在")
    return item


# ==================== 出厂作废信用闭环（甲案/乙案/争用） ====================

def _tx_conn() -> sqlite3.Connection:
    """写事务连接：busy_timeout + BEGIN IMMEDIATE，让两席并发在写锁上串行化。"""
    conn = connect()
    conn.execute("PRAGMA busy_timeout=8000")
    conn.execute("BEGIN IMMEDIATE")
    return conn


def _chain_snapshot(conn: sqlite3.Connection, crate: dict[str, Any]) -> dict[str, Any] | None:
    """箱→熟成→架→盐渍→压榨→凝乳→奶 的贯通链快照（不抛错，供意图快照留存）。"""
    row = conn.execute(
        """
        SELECT c.crate_no, c.ripen_no, rj.rack_no AS ripen_rack_no,
               r.id AS rack_id, r.rack_no, r.brine_no, r.shelf, r.status AS rack_status,
               b.brine_no AS linked_brine, p.press_no, cu.curd_no, m.tank_no AS tank_no
        FROM crate_seal c
        LEFT JOIN ripen_judge rj ON rj.ripen_no = c.ripen_no
        LEFT JOIN cave_rack r ON r.rack_no = rj.rack_no
        LEFT JOIN brine_bath b ON b.brine_no = r.brine_no
        LEFT JOIN press_form p ON p.press_no = b.press_no
        LEFT JOIN curd_cut cu ON cu.curd_no = p.curd_no
        LEFT JOIN milk_tank m ON m.tank_no = cu.tank_no
        WHERE c.id = ?
        """,
        (crate["id"],),
    ).fetchone()
    return dict(row) if row else None


def _resolve_rack(conn: sqlite3.Connection, crate: dict[str, Any]) -> dict[str, Any]:
    """定位作废必须恢复的窖位；链断则判「缺恢复」并拒绝（调用方回滚整笔）。"""
    snap = _chain_snapshot(conn, crate)
    if snap is None or snap.get("rack_id") is None:
        raise CreditRejected(
            "作废未立：缺恢复（ripen_no 找不到贯通的 cave_rack 窖位，架无法恢复可出）",
            missing=["缺恢复"],
        )
    return snap


def _intent_to_dict(d: dict[str, Any]) -> dict[str, Any]:
    if "snapshot" in d:
        d["payload"] = d.pop("snapshot")
    return d


def _detail_on_conn(conn: sqlite3.Connection, item_id: int,
                    crow: sqlite3.Row | None = None) -> dict[str, Any] | None:
    if crow is None:
        crow = conn.execute("SELECT * FROM crate_seal WHERE id=?", (item_id,)).fetchone()
    if crow is None:
        return None
    crate = dict(crow)
    joint = next((r for r in db.credit_joint_rows(conn) if r["seal_id"] == item_id), None)
    rev = conn.execute(
        "SELECT * FROM crate_reversal WHERE crate_no=? AND status=? ORDER BY id DESC LIMIT 1",
        (crate["crate_no"], db.CREDIT_REVERSAL_FORMAL),
    ).fetchone()
    rel = conn.execute(
        "SELECT * FROM rack_release WHERE crate_no=? ORDER BY id DESC LIMIT 1",
        (crate["crate_no"],),
    ).fetchone()
    rack = None
    if joint and joint.get("rack_id"):
        rrow = conn.execute("SELECT * FROM cave_rack WHERE id=?", (joint["rack_id"],)).fetchone()
        rack = dict(rrow) if rrow else None
    intent = conn.execute(
        "SELECT * FROM void_intent WHERE crate_no=? AND status=? ORDER BY id DESC LIMIT 1",
        (crate["crate_no"], db.CREDIT_INTENT_PENDING),
    ).fetchone()
    state = joint["state"] if joint else "active"
    missing = list(joint["missing"]) if joint else []
    reasons: list[str] = []
    if "缺冲销" in missing:
        reasons.append("缺冲销：crate_reversal 无正式冲销票，收奶页冲销集合读不到该笔")
    if "缺恢复" in missing:
        reasons.append("缺恢复：rack_release 无可出凭证或 cave_rack 未恢复「可出」，窖位仍锁扣")
    return {
        "crate": crate,
        "state": state,
        "missing": missing,
        "reasons": reasons,
        "reversal": dict(rev) if rev else None,
        "release": dict(rel) if rel else None,
        "rack": rack,
        "intent": _intent_to_dict(dict(intent)) if intent else None,
    }


def void_detail(item_id: int) -> dict[str, Any] | None:
    """详情：写明齐套状态与缺冲销/缺恢复原因（详情页同拒同说明）。"""
    with connect() as conn:
        return _detail_on_conn(conn, item_id)


def _claim_seal(conn: sqlite3.Connection, crate: dict[str, Any], actor: str,
                reason: str = "") -> dict[str, Any]:
    """条件熄签：只有非「已作废」能被本席认领，rowcount!=1 即争用落败。"""
    ts = now_iso()
    cur = conn.execute(
        "UPDATE crate_seal SET status=?, updated_at=? WHERE id=? AND status<>?",
        (VOID_SEAL_STATUS, ts, crate["id"], VOID_SEAL_STATUS),
    )
    if cur.rowcount != 1:
        raise VoidConflict(f"木箱 {crate.get('crate_no')} 已被另一席抢先作废，两席抢作废不得双成功")
    crate["status"] = VOID_SEAL_STATUS
    crate["updated_at"] = ts
    return crate


def _write_reversal(conn: sqlite3.Connection, crate: dict[str, Any], rack: dict[str, Any],
                   actor: str, reason: str) -> dict[str, Any]:
    """开冲销票（crate_reversal，正式票按 crate_no 部分唯一索引兜底）。"""
    no = new_doc_no("REV")
    ts = now_iso()
    try:
        cur = conn.execute(
            "INSERT INTO crate_reversal(reversal_no, crate_no, seal_id, ripen_no, rack_no, tank_no,"
            " kind, status, actor, reason, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (no, crate["crate_no"], crate["id"], crate.get("ripen_no"),
             rack.get("rack_no"), rack.get("tank_no"),
             "出厂作废冲销", db.CREDIT_REVERSAL_FORMAL, actor,
             reason or "出厂作废同事务开冲销票", ts, ts),
        )
    except sqlite3.IntegrityError as e:
        raise VoidConflict(f"木箱 {crate['crate_no']} 已存在正式冲销票，禁止双开") from e
    return {"id": int(cur.lastrowid), "reversal_no": no, "crate_no": crate["crate_no"],
            "status": db.CREDIT_REVERSAL_FORMAL}


def _write_rack_release(conn: sqlite3.Connection, crate: dict[str, Any], rack: dict[str, Any],
                       reversal: dict[str, Any], actor: str, reason: str) -> dict[str, Any]:
    """写架可出凭证（rack_release，按 crate_no 唯一）。测试可 monkeypatch 此步制造半写崩溃。"""
    no = new_doc_no("REL")
    ts = now_iso()
    try:
        cur = conn.execute(
            "INSERT INTO rack_release(release_no, crate_no, reversal_no, seal_id, rack_no,"
            " status, actor, reason, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (no, crate["crate_no"], reversal["reversal_no"], crate["id"], rack["rack_no"],
             RACK_AVAILABLE_STATUS, actor, reason or "作废回冲：窖位恢复可出凭证", ts, ts),
        )
    except sqlite3.IntegrityError as e:
        raise VoidConflict(f"木箱 {crate['crate_no']} 已存在架可出凭证，禁止双写") from e
    return {"id": int(cur.lastrowid), "release_no": no, "crate_no": crate["crate_no"],
            "reversal_no": reversal["reversal_no"], "rack_no": rack["rack_no"],
            "status": RACK_AVAILABLE_STATUS}


def _audit_void_closure(conn: sqlite3.Connection, crate: dict[str, Any],
                        reversal: dict[str, Any], release: dict[str, Any],
                        rack: dict[str, Any], actor: str, reason: str,
                        seal_action: str = "void") -> None:
    detail = (
        f"同事务作废闭环：熄签 {crate['crate_no']}；冲销票 {reversal['reversal_no']}；"
        f"架可出凭证 {release['release_no']}；窖位 {rack.get('rack_no')} 恢复可出"
        + (f"；原因={reason}" if reason else "")
    )
    db.audit_on(conn, "crate_seal", crate["id"], seal_action, detail, actor)
    db.audit_on(conn, "crate_reversal", reversal["id"], "create",
                f"同事务开冲销票 {reversal['reversal_no']}", actor)
    db.audit_on(conn, "rack_release", release["id"], "create",
                f"同事务写架可出凭证 {release['release_no']}", actor)
    db.audit_on(conn, "cave_rack", rack.get("rack_id") or rack.get("id"),
                "restore_available", f"作废回冲：窖位 {rack.get('rack_no')} 恢复可出", actor)


def _close_three(conn: sqlite3.Connection, crate: dict[str, Any], rack: dict[str, Any],
                 actor: str, reason: str, *, claim: bool) -> dict[str, Any]:
    """同事务完成三齐（+审计）。claim=False 用于签已熄的残废补正。"""
    if claim:
        crate = _claim_seal(conn, crate, actor, reason)
    reversal = _write_reversal(conn, crate, rack, actor, reason)
    release = _write_rack_release(conn, crate, rack, reversal, actor, reason)
    rack_row = racks_svc.restore_available_on_conn(conn, int(rack["rack_id"]), actor)
    rack_view = dict(rack)
    rack_view.update(rack_row)
    _audit_void_closure(conn, crate, reversal, release, rack_view, actor, reason)
    return {"crate": crate, "reversal": reversal, "release": release, "rack": rack_view}


def void_crate(item_id: int, actor: str, reason: str = "") -> dict[str, Any]:
    """甲案作废写口：冲销与恢复未齐则废不立；齐则同事务三齐，否则整笔回滚、正式零增。"""
    actor = actor or "system"
    conn = _tx_conn()
    closure: dict[str, Any] | None = None
    try:
        crow = conn.execute("SELECT * FROM crate_seal WHERE id=?", (item_id,)).fetchone()
        if crow is None:
            raise CreditRejected(f"木箱记录不存在: id={item_id}")
        crate = dict(crow)
        if crate.get("status") == VOID_SEAL_STATUS:
            # 已熄签：残废夹具 → 写明缺项拒废；已闭环 → 争用冲突，绝不二次成功
            detail = _detail_on_conn(conn, item_id, crow=crow)
            if detail["state"] == "crippled":
                raise CreditRejected(
                    "作废未立：" + join_missing(detail["missing"])
                    + "；签已熄但冲销票/架恢复不齐，禁止只熄签冒充作废闭环",
                    missing=detail["missing"],
                )
            raise VoidConflict(
                f"木箱 {crate['crate_no']} 已作废闭环，两席抢作废不得双成功"
            )
        rack = _resolve_rack(conn, crate)
        closure = _close_three(conn, crate, rack, actor, reason, claim=True)
        conn.commit()
    except CreditError:
        conn.rollback()
        conn.close()
        raise
    except Exception:
        conn.rollback()
        conn.close()
        raise
    conn.close()
    return {
        "crate": get_item(item_id),
        "reversal": closure["reversal"],
        "release": closure["release"],
        "rack": closure["rack"],
        "detail": void_detail(item_id),
    }


def get_void_intent(intent_id: int) -> dict[str, Any] | None:
    with connect() as conn:
        r = conn.execute("SELECT * FROM void_intent WHERE id=?", (intent_id,)).fetchone()
    return _intent_to_dict(dict(r)) if r else None


def list_intents(limit: int = 200) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute("SELECT * FROM void_intent ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [_intent_to_dict(dict(r)) for r in rows]


def register_void_intent(item_id: int, actor: str, reason: str = "",
                         missing: list[str] | None = None) -> dict[str, Any]:
    """乙案：把作废意图写入快照表并沉审计账册；crate_seal/reversal/rack 正式零改。"""
    actor = actor or "system"
    conn = _tx_conn()
    try:
        crow = conn.execute("SELECT * FROM crate_seal WHERE id=?", (item_id,)).fetchone()
        if crow is None:
            raise CreditRejected(f"木箱记录不存在: id={item_id}")
        crate = dict(crow)
        detail = _detail_on_conn(conn, item_id, crow=crow)
        gap = list(missing) if missing is not None else list(detail["missing"])
        dup = conn.execute(
            "SELECT id FROM void_intent WHERE crate_no=? AND status=?",
            (crate["crate_no"], db.CREDIT_INTENT_PENDING),
        ).fetchone()
        if dup:
            raise VoidConflict(
                f"木箱 {crate['crate_no']} 已有待升正作废意图，两席不得重复登记"
            )
        intent_no = new_doc_no("VINT")
        ts = now_iso()
        snapshot = {
            "crate": crate,
            "chain": _chain_snapshot(conn, crate),
            "evaluated_state": detail["state"],
            "missing": gap,
            "reason": reason or "",
            "registered_at": ts,
        }
        payload = json.dumps(snapshot, ensure_ascii=False)
        try:
            cur = conn.execute(
                "INSERT INTO void_intent(intent_no, crate_no, seal_id, snapshot, missing, mode,"
                " status, actor, note, created_at, updated_at) VALUES (?,?,?,?,?,'beta',?,?,?,?,?)",
                (intent_no, crate["crate_no"], crate["id"], payload, ",".join(gap),
                 db.CREDIT_INTENT_PENDING, actor, reason or "", ts, ts),
            )
        except sqlite3.IntegrityError as e:
            raise VoidConflict(f"木箱 {crate['crate_no']} 的作废意图并发冲突，只许一席登记") from e
        intent_id = int(cur.lastrowid)
        db.audit_on(
            conn, "void_intent", intent_id, "register_intent",
            f"乙案作废意图快照入表并沉审计账册：{crate['crate_no']}；缺口={join_missing(gap)}；正式表零改",
            actor,
        )
        conn.commit()
    except CreditError:
        conn.rollback()
        conn.close()
        raise
    except Exception:
        conn.rollback()
        conn.close()
        raise
    conn.close()
    return get_void_intent(intent_id)  # type: ignore[return-value]


def promote_void_intent(intent_id: int, actor: str) -> dict[str, Any]:
    """乙案升正：在同一事务内补齐三齐，并把意图置为已升正；失败整体回滚仍待升正。"""
    actor = actor or "system"
    conn = _tx_conn()
    closure: dict[str, Any] | None = None
    try:
        irow = conn.execute("SELECT * FROM void_intent WHERE id=?", (intent_id,)).fetchone()
        if irow is None:
            raise CreditRejected(f"作废意图不存在: id={intent_id}")
        intent = dict(irow)
        if intent["status"] != db.CREDIT_INTENT_PENDING:
            raise CreditRejected(
                f"作废意图 {intent['intent_no']} 状态为 {intent['status']}，不可重复升正"
            )
        crow = conn.execute("SELECT * FROM crate_seal WHERE id=?", (intent["seal_id"],)).fetchone()
        if crow is None:
            raise CreditRejected("意图关联的木箱记录不存在")
        crate = dict(crow)
        rack = _resolve_rack(conn, crate)
        claim = crate.get("status") != VOID_SEAL_STATUS
        closure = _close_three(conn, crate, rack, actor, intent.get("note") or "乙案意图升正",
                               claim=claim)
        ts = now_iso()
        conn.execute(
            "UPDATE void_intent SET status=?, promoted_at=?, updated_at=? WHERE id=?",
            (db.CREDIT_INTENT_PROMOTED, ts, ts, intent_id),
        )
        db.audit_on(
            conn, "void_intent", intent_id, "promote",
            f"乙案意图升正：{crate['crate_no']} 已同事务熄签/开冲销 "
            f"{closure['reversal']['reversal_no']}/恢复架 {rack.get('rack_no')} 可出",
            actor,
        )
        conn.commit()
    except CreditError:
        conn.rollback()
        conn.close()
        raise
    except Exception:
        conn.rollback()
        conn.close()
        raise
    conn.close()
    return {"intent": get_void_intent(intent_id), "closure": closure}


def repair_crippled(item_id: int, actor: str) -> dict[str, Any]:
    """复核附页补正：对「签已熄但缺冲销/缺恢复」的残废记录同事务补齐三证（只读归档消项）。"""
    actor = actor or "system"
    conn = _tx_conn()
    closure: dict[str, Any] | None = None
    try:
        crow = conn.execute("SELECT * FROM crate_seal WHERE id=?", (item_id,)).fetchone()
        if crow is None:
            raise CreditRejected(f"木箱记录不存在: id={item_id}")
        crate = dict(crow)
        detail = _detail_on_conn(conn, item_id, crow=crow)
        if detail["state"] != "crippled":
            raise CreditRejected(
                f"木箱 {crate.get('crate_no')} 非缺证残废记录（state={detail['state']}），无需补正"
            )
        rack = _resolve_rack(conn, crate)
        closure = _close_three(
            conn, crate, rack, actor, "复核附页补正：补齐冲销票与架可出凭证", claim=False
        )
        db.audit_on(
            conn, "crate_seal", crate["id"], "repair_void",
            f"复核补正残废记录 {crate['crate_no']}：补开 {closure['reversal']['reversal_no']}，"
            f"补凭证 {closure['release']['release_no']}，架 {rack.get('rack_no')} 恢复可出",
            actor,
        )
        conn.commit()
    except CreditError:
        conn.rollback()
        conn.close()
        raise
    except Exception:
        conn.rollback()
        conn.close()
        raise
    conn.close()
    return closure  # type: ignore[return-value]


def list_reversals(limit: int = 200) -> list[dict[str, Any]]:
    """冲销票集合（复核附页对冲销进度的主读口）。"""
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM crate_reversal ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
    return [dict(r) for r in rows]


def archive_crippled() -> list[dict[str, Any]]:
    """残废只读归档：签已熄但冲销/恢复不齐的联查行（任何写操作都不走这里）。"""
    return [r for r in db.credit_joint_rows() if r["state"] == "crippled"]


def list_credit_view(limit: int = 200) -> list[dict[str, Any]]:
    """列表信用视图：每行带 credit_state 与 missing，列表不展示无残废伪装。"""
    view: list[dict[str, Any]] = []
    for r in db.credit_joint_rows()[:limit]:
        item = dict(r)
        item["id"] = r["seal_id"]
        item["credit_state"] = r["state"]
        view.append(item)
    return view


def review_bundle() -> dict[str, Any]:
    """复核附页数据：冲销进度 + 意图 + 残废归档 + 跨表对账。"""
    reversals = list_reversals(500)
    intents = list_intents(500)
    archive = archive_crippled()
    reconcile = db.credit_reconcile()
    return {
        "title": "复核附页 · 冲销进度",
        "generated_at": now_iso(),
        "reversal_total": len(reversals),
        "intent_total": len(intents),
        "pending_intent_total": sum(1 for i in intents if i["status"] == db.CREDIT_INTENT_PENDING),
        "closed_total": reconcile["totals"]["closed"],
        "crippled_total": reconcile["totals"]["crippled"],
        "reversals": reversals,
        "intents": intents,
        "archive": archive,
        "reconcile": reconcile,
    }


def search_keyword(kw: str) -> list[dict[str, Any]]:
    kw = (kw or "").strip()
    rows = list_items(500)
    if not kw:
        return rows
    return [r for r in rows if kw in "|".join(str(v) for v in r.values())]


def summarize() -> dict[str, Any]:
    rows = list_items(500)
    by: dict[str, int] = {}
    for r in rows:
        st = str(r.get("status") or "未知")
        by[st] = by.get(st, 0) + 1
    return {"title": "出窖封箱", "total": len(rows), "by_status": by}


def page_bundle() -> dict[str, Any]:
    return {
        "service": "crates_svc.py",
        "title": "出窖封箱",
        "table": "crate_seal",
        "summary": summarize(),
        "note": "出窖封箱写口只服务本工序；下游可读须走 cave_gate 联读。",
        "key_field": "crate_no",
    }


def cheesecave_check_01() -> str:
    """值班核对 1：出窖封箱与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '出窖封箱|核对1|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def cheesecave_check_02() -> str:
    """值班核对 2：出窖封箱与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '出窖封箱|核对2|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def cheesecave_check_03() -> str:
    """值班核对 3：出窖封箱与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '出窖封箱|核对3|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def cheesecave_check_04() -> str:
    """值班核对 4：出窖封箱与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '出窖封箱|核对4|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def cheesecave_check_05() -> str:
    """值班核对 5：出窖封箱与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '出窖封箱|核对5|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def cheesecave_check_06() -> str:
    """值班核对 6：出窖封箱与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '出窖封箱|核对6|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def cheesecave_check_07() -> str:
    """值班核对 7：出窖封箱与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '出窖封箱|核对7|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def cheesecave_check_08() -> str:
    """值班核对 8：出窖封箱与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '出窖封箱|核对8|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def cheesecave_check_09() -> str:
    """值班核对 9：出窖封箱与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '出窖封箱|核对9|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def cheesecave_check_10() -> str:
    """值班核对 10：出窖封箱与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '出窖封箱|核对10|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def cheesecave_check_11() -> str:
    """值班核对 11：出窖封箱与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '出窖封箱|核对11|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def cheesecave_check_12() -> str:
    """值班核对 12：出窖封箱与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '出窖封箱|核对12|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def cheesecave_check_13() -> str:
    """值班核对 13：出窖封箱与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '出窖封箱|核对13|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def cheesecave_check_14() -> str:
    """值班核对 14：出窖封箱与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '出窖封箱|核对14|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def cheesecave_check_15() -> str:
    """值班核对 15：出窖封箱与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '出窖封箱|核对15|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def cheesecave_check_16() -> str:
    """值班核对 16：出窖封箱与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '出窖封箱|核对16|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def cheesecave_check_17() -> str:
    """值班核对 17：出窖封箱与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '出窖封箱|核对17|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def cheesecave_check_18() -> str:
    """值班核对 18：出窖封箱与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '出窖封箱|核对18|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def cheesecave_check_19() -> str:
    """值班核对 19：出窖封箱与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '出窖封箱|核对19|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def cheesecave_check_20() -> str:
    """值班核对 20：出窖封箱与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '出窖封箱|核对20|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def cheesecave_check_21() -> str:
    """值班核对 21：出窖封箱与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '出窖封箱|核对21|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def cheesecave_check_22() -> str:
    """值班核对 22：出窖封箱与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '出窖封箱|核对22|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def cheesecave_check_23() -> str:
    """值班核对 23：出窖封箱与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '出窖封箱|核对23|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def cheesecave_check_24() -> str:
    """值班核对 24：出窖封箱与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '出窖封箱|核对24|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))

def cheesecave_check_25() -> str:
    """值班核对 25：出窖封箱与邻工序对照，防止同皮填槽。"""
    s = summarize()
    detail = '出窖封箱|核对25|key=' + str(s.get('total'))
    return detail + '|by=' + str(s.get('by_status'))


def cheesecave_bundle() -> list[str]:
    return [fn() for fn in [cheesecave_check_01, cheesecave_check_02, cheesecave_check_03, cheesecave_check_04, cheesecave_check_05, cheesecave_check_06, cheesecave_check_07, cheesecave_check_08, cheesecave_check_09, cheesecave_check_10, cheesecave_check_11, cheesecave_check_12, cheesecave_check_13, cheesecave_check_14, cheesecave_check_15, cheesecave_check_16, cheesecave_check_17, cheesecave_check_18, cheesecave_check_19, cheesecave_check_20, cheesecave_check_21, cheesecave_check_22, cheesecave_check_23, cheesecave_check_24, cheesecave_check_25]]
