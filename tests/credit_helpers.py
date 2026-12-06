# -*- coding: utf-8 -*-
"""test_cave_credit_* 三组测试的共享夹具。

核心夹具 ``build_crippled_void`` 复现任务所述的线上缺陷：
旧的“出厂作废”写口**只熄了 crate_seal 的签**（status 置为 ``已作废``），
却 ① 不开 crate_reversal 冲销票、② 不写 rack_release 可出凭证、
③ 不把 cave_rack 恢复为 ``可出``（窖位仍锁扣）。

按任务纪律：该夹具先在未实现的代码上跑出挂红（复现），之后才允许动作废写口。
"""
from __future__ import annotations

import json
import secrets
from pathlib import Path
from typing import Any

import db


def use_tmp_db(tmp_path: Path) -> Path:
    """把 db 模块的全局库路径指到每个测试独立的临时库（db.connect 调用时读全局）。"""
    data = Path(tmp_path) / "data"
    data.mkdir(parents=True, exist_ok=True)
    db.DATA = data
    db.DB_PATH = data / "cheesecave.sqlite3"
    db.ensure_db()
    from auth import ensure_users
    ensure_users()
    return db.DB_PATH


def _suffix() -> str:
    return secrets.token_hex(4)


def build_chain(
    tag: str = "CR",
    actor: str = "fixture",
    *,
    rack_status: str = "锁扣",
    crate_status: str = "已签发",
    with_seed_users: bool = True,
) -> dict[str, Any]:
    """构造一条键值贯通的主链：

    milk_tank → curd_cut → press_form → brine_bath → cave_rack
    → flip_patrol → ripen_judge → crate_seal
    并返回各业务键与自增 id（crate_id / rack_id）。
    """
    ts = db.now_iso()
    s = _suffix()
    keys = {
        "tag": tag,
        "suffix": s,
        "tank_no": f"TANK-{tag}-{s}",
        "curd_no": f"CURD-{tag}-{s}",
        "press_no": f"PRES-{tag}-{s}",
        "brine_no": f"BRIN-{tag}-{s}",
        "rack_no": f"RACK-{tag}-{s}",
        "flip_no": f"FLIP-{tag}-{s}",
        "ripen_no": f"RIPE-{tag}-{s}",
        "crate_no": f"CRAT-{tag}-{s}",
        "box_code": f"BOX-{tag}-{s}",
    }
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO milk_tank(tank_no, farm, liters, status, note, actor, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (keys["tank_no"], f"FARM-{tag}", 12.5, "已完成", "夹具-收奶", actor, ts, ts),
        )
        conn.execute(
            "INSERT INTO curd_cut(curd_no, tank_no, cut_min, status, note, actor, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (keys["curd_no"], keys["tank_no"], 12.0, "已完成", "夹具-凝乳切割", actor, ts, ts),
        )
        conn.execute(
            "INSERT INTO press_form(press_no, curd_no, press_bar, status, note, actor, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (keys["press_no"], keys["curd_no"], 13.0, "已完成", "夹具-压榨", actor, ts, ts),
        )
        conn.execute(
            "INSERT INTO brine_bath(brine_no, press_no, salt_pct, status, note, actor, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (keys["brine_no"], keys["press_no"], 18.0, "已完成", "夹具-盐渍", actor, ts, ts),
        )
        conn.execute(
            "INSERT INTO cave_rack(rack_no, brine_no, shelf, status, note, actor, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (keys["rack_no"], keys["brine_no"], f"SHELF-{tag}", rack_status, "夹具-窖位锁扣", actor, ts, ts),
        )
        conn.execute(
            "INSERT INTO flip_patrol(flip_no, rack_no, flip_n, status, note, actor, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (keys["flip_no"], keys["rack_no"], 3.0, "已完成", "夹具-翻转", actor, ts, ts),
        )
        conn.execute(
            "INSERT INTO ripen_judge(ripen_no, rack_no, days, status, note, actor, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (keys["ripen_no"], keys["rack_no"], 21.0, "已完成", "夹具-成熟终点", actor, ts, ts),
        )
        conn.execute(
            "INSERT INTO crate_seal(crate_no, ripen_no, box_code, status, note, actor, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (keys["crate_no"], keys["ripen_no"], keys["box_code"], crate_status, "夹具-木箱签发", actor, ts, ts),
        )
        conn.commit()
        keys["crate_id"] = int(
            conn.execute("SELECT id FROM crate_seal WHERE crate_no=?", (keys["crate_no"],)).fetchone()["id"]
        )
        keys["rack_id"] = int(
            conn.execute("SELECT id FROM cave_rack WHERE rack_no=?", (keys["rack_no"],)).fetchone()["id"]
        )
        keys["ripen_id"] = int(
            conn.execute("SELECT id FROM ripen_judge WHERE ripen_no=?", (keys["ripen_no"],)).fetchone()["id"]
        )
    return keys


def extinguish_seal_only(keys: dict[str, Any], *, note: str = "旧作废口只熄签（漏冲销/未恢复架）") -> dict[str, Any]:
    """模拟旧写口：只把 crate_seal 熄成 ``已作废``，不产生任何冲销/恢复凭证。"""
    ts = db.now_iso()
    with db.connect() as conn:
        conn.execute(
            "UPDATE crate_seal SET status='已作废', note=?, updated_at=? WHERE id=?",
            (note, ts, keys["crate_id"]),
        )
        conn.commit()
    keys["crippled"] = True
    keys["crippled_missing"] = ["缺冲销", "缺恢复"]
    return keys


def build_crippled_void(tag: str = "CRIP", actor: str = "fixture") -> dict[str, Any]:
    """任务指定的“夹具作废漏冲销”复现：签已熄而冲销空、架未恢复。"""
    keys = build_chain(tag=tag, actor=actor, rack_status="锁扣", crate_status="已签发")
    return extinguish_seal_only(keys)


def insert_reversal_only(keys: dict[str, Any], actor: str = "half-fix") -> dict[str, Any]:
    """半修夹具：只补了一张正式冲销票，架仍锁扣、无可出凭证（用于“缺恢复”假绿测）。"""
    ts = db.now_iso()
    reversal_no = f"REV-HALF-{keys['suffix']}"
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO crate_reversal(reversal_no, crate_no, seal_id, rack_no, tank_no, kind, status,"
            " actor, reason, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (reversal_no, keys["crate_no"], keys["crate_id"], keys["rack_no"], keys["tank_no"],
             "出厂作废冲销", "正式", actor, "半修：只开冲销票", ts, ts),
        )
        conn.commit()
        keys["reversal_no"] = reversal_no
    return keys


def login_token(username: str = "dispatcher", password: str = "cheesecave") -> str:
    from auth import login
    token = login(username, password)
    assert token, f"登录失败: {username}"
    return token


def call_handle(method: str, path: str, body: dict[str, Any] | None = None, token: str | None = None,
                cookies: dict[str, str] | None = None) -> tuple[int, Any, bytes]:
    """直接走 framework-agnostic 的 http_core.handle（与 Starlette 适配层同一条路由）。"""
    import json
    from http_core import handle

    headers: dict[str, str] = {}
    if token:
        headers["X-Cheesecave-Token"] = token
    st, raw, _ct, _set_c, _del_c, _redir = handle(
        method, path, body or {}, cookies or {}, headers
    )
    try:
        data = json.loads(raw.decode("utf-8"))
    except Exception:
        data = None
    return st, data, raw


def snapshot_json(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True)
