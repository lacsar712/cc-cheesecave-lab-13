#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""void_race_probe —— 出厂作废「冲销并发双请求」脚本（任务书要求）。

验证契约：
  1. 两席（两个真实线程）在 Barrier 对齐后同时 POST /api/crates/{id}/void（甲案）；
  2. 恰一个请求 200（同事务熄签+开冲销票+写可出凭证+恢复架可出），
     另一个 409 且 code=VOID_RACE_CONFLICT（两席抢作废不得双成功）；
  3. 赛后跨表对账：该箱 state=closed，crate_reversal / rack_release 各恰好 1 张，
     cave_rack.status='可出'，不存在双票/双凭证/互相覆盖。

脚本纯标准库（urllib + sqlite3 + threading），不 import 项目模块；
它直接向服务所用 SQLite 库插入一条完整八表键链作为试验木箱
（与 tests/credit_helpers.build_chain 同一夹具形态）。

用法（先启动服务，例如 CHEESECAVE_DATA=/tmp/cc-live-data 起 main.py）：
  python3 /workspace/scripts/void_race_probe.py \
      --base-url http://127.0.0.1:14100 --data-dir /tmp/cc-live-data
  python3 /workspace/scripts/void_race_probe.py --rounds 5   # 多轮争用

退出码：全部断言通过 0；任一失败 1。
"""
from __future__ import annotations

import argparse
import json
import os
import secrets
import sqlite3
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def http_request(method: str, url: str, token: str | None = None, body: dict | None = None):
    """返回 (status, data_dict, raw_text)；HTTP 错误状态也正常返回（不抛）。"""
    data = None
    headers = {"Accept": "application/json"}
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if token:
        headers["X-Cheesecave-Token"] = token
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, json.loads(raw or "{}"), raw
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace")
        try:
            return e.code, json.loads(raw or "{}"), raw
        except json.JSONDecodeError:
            return e.code, {"error": raw}, raw


def login(base_url: str, username: str, password: str) -> str:
    st, data, _ = http_request("POST", base_url + "/api/login",
                                body={"username": username, "password": password})
    if st != 200 or not data.get("token"):
        raise SystemExit(f"[probe] 登录失败 status={st} data={data}")
    print(f"[probe] 登录成功：{username}（token {data['token'][:8]}…）")
    return data["token"]


def build_chain(db_path: Path, tag: str) -> dict:
    """直接造一条完整主链（八表键链），窖位锁扣、木箱已签发 —— 正常可作废形态。"""
    suffix = secrets.token_hex(4)
    ts = now_iso()
    keys = {
        "tank_no": f"TANK-{tag}-{suffix}",
        "curd_no": f"CURD-{tag}-{suffix}",
        "press_no": f"PRES-{tag}-{suffix}",
        "brine_no": f"BRIN-{tag}-{suffix}",
        "rack_no": f"RACK-{tag}-{suffix}",
        "flip_no": f"FLIP-{tag}-{suffix}",
        "ripen_no": f"RIPE-{tag}-{suffix}",
        "crate_no": f"CRAT-{tag}-{suffix}",
        "box_code": f"BOX-{tag}-{suffix}",
    }
    conn = sqlite3.connect(str(db_path), timeout=15)
    try:
        conn.execute("PRAGMA busy_timeout=8000")
        conn.execute(
            "INSERT INTO milk_tank(tank_no,farm,liters,status,note,actor,created_at,updated_at)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (keys["tank_no"], "FARM-RACE", 42.0, "在罐", "race-probe", "probe", ts, ts),
        )
        conn.execute(
            "INSERT INTO curd_cut(curd_no,tank_no,cut_min,status,note,actor,created_at,updated_at)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (keys["curd_no"], keys["tank_no"], 12.0, "已切", "race-probe", "probe", ts, ts),
        )
        conn.execute(
            "INSERT INTO press_form(press_no,curd_no,press_bar,status,note,actor,created_at,updated_at)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (keys["press_no"], keys["curd_no"], 3.5, "已压", "race-probe", "probe", ts, ts),
        )
        conn.execute(
            "INSERT INTO brine_bath(brine_no,press_no,salt_pct,status,note,actor,created_at,updated_at)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (keys["brine_no"], keys["press_no"], 18.0, "已盐渍", "race-probe", "probe", ts, ts),
        )
        cur = conn.execute(
            "INSERT INTO cave_rack(rack_no,brine_no,shelf,status,note,actor,created_at,updated_at)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (keys["rack_no"], keys["brine_no"], f"SHELF-{suffix}", "锁扣",
             "race-probe 初始锁扣", "probe", ts, ts),
        )
        keys["rack_id"] = int(cur.lastrowid)
        conn.execute(
            "INSERT INTO flip_patrol(flip_no,rack_no,flip_n,status,note,actor,created_at,updated_at)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (keys["flip_no"], keys["rack_no"], 3.0, "已巡", "race-probe", "probe", ts, ts),
        )
        conn.execute(
            "INSERT INTO ripen_judge(ripen_no,rack_no,days,status,note,actor,created_at,updated_at)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (keys["ripen_no"], keys["rack_no"], 60.0, "成熟", "race-probe", "probe", ts, ts),
        )
        cur = conn.execute(
            "INSERT INTO crate_seal(crate_no,ripen_no,box_code,status,note,actor,created_at,updated_at)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (keys["crate_no"], keys["ripen_no"], keys["box_code"], "已签发",
             "race-probe 待作废", "probe", ts, ts),
        )
        keys["crate_id"] = int(cur.lastrowid)
        conn.commit()
    finally:
        conn.close()
    print(f"[probe] 已建完整链：crate={keys['crate_no']} id={keys['crate_id']} rack={keys['rack_no']}")
    return keys


def race_once(base_url: str, token: str, keys: dict, round_no: int) -> list[tuple[int, dict]]:
    """两线程 Barrier 对齐并发作废，返回两个 (status, data)。"""
    barrier = threading.Barrier(2)
    results: list[tuple[int, dict]] = []
    lock = threading.Lock()

    def worker(seat: int):
        barrier.wait()  # 两席同时发出
        st, data, _ = http_request(
            "POST", f"{base_url}/api/crates/{keys['crate_id']}/void",
            token=token, body={"mode": "alpha", "reason": f"race-probe round{round_no} seat{seat}"},
        )
        with lock:
            results.append((st, data))

    t1 = threading.Thread(target=worker, args=(1,), name=f"seat-A-r{round_no}")
    t2 = threading.Thread(target=worker, args=(2,), name=f"seat-B-r{round_no}")
    t0 = time.time()
    t1.start(); t2.start(); t1.join(); t2.join()
    print(f"[probe] round {round_no} 并发双请求耗时 {time.time() - t0:.3f}s，状态={sorted(s for s, _ in results)}")
    return results


def verify_after(base_url: str, token: str, db_path: Path, keys: dict, results) -> list[str]:
    errors: list[str] = []
    statuses = sorted(st for st, _ in results)
    if statuses != [200, 409]:
        errors.append(f"状态码期望 [200,409]，实际 {statuses}；响应={results}")
    loser = next((d for st, d in results if st == 409), None)
    if loser is None or loser.get("code") != "VOID_RACE_CONFLICT":
        errors.append(f"败者未返回 code=VOID_RACE_CONFLICT：{loser}")
    winner = next((d for st, d in results if st == 200), None)
    if winner is None:
        errors.append("没有 200 胜者")
    else:
        item = winner.get("item") or {}
        rev = winner.get("reversal") or {}
        rel = winner.get("release") or {}
        rack = winner.get("rack") or {}
        if item.get("status") != "已作废":
            errors.append(f"胜者返回签态非已作废：{item.get('status')}")
        if not rev.get("reversal_no"):
            errors.append("胜者缺冲销票凭证")
        if not rel.get("release_no"):
            errors.append("胜者缺架可出凭证")
        if rack.get("status") != "可出":
            errors.append(f"胜者返回架态非可出：{rack.get('status')}")
        print(f"[probe] 胜者闭环：签=已作废 冲销={rev.get('reversal_no')} "
              f"凭证={rel.get('release_no')} 架={rack.get('rack_no')} 可出")

    # API 对账联查
    st, rec, _ = http_request("GET", f"{base_url}/api/credit/reconcile", token=token)
    if st != 200:
        errors.append(f"对账接口 status={st}")
    else:
        row = next((r for r in rec.get("rows", []) if r.get("crate_no") == keys["crate_no"]), None)
        if row is None:
            errors.append("对账联查找不到该木箱")
        elif row.get("state") != "closed":
            errors.append(f"对账态期望 closed，实际 {row.get('state')} missing={row.get('missing')}")
        else:
            print(f"[probe] 对账联查：{keys['crate_no']} state=closed missing=[]")

    # 直连库核对双写不变量（禁止双票/双凭证/架未恢复）
    conn = sqlite3.connect(str(db_path), timeout=15)
    try:
        seal_status = conn.execute(
            "SELECT status FROM crate_seal WHERE id=?", (keys["crate_id"],)).fetchone()[0]
        rev_n = conn.execute(
            "SELECT COUNT(*) FROM crate_reversal WHERE crate_no=? AND status='正式'",
            (keys["crate_no"],)).fetchone()[0]
        rel_n = conn.execute(
            "SELECT COUNT(*) FROM rack_release WHERE crate_no=?", (keys["crate_no"],)).fetchone()[0]
        rack_status = conn.execute(
            "SELECT status FROM cave_rack WHERE id=?", (keys["rack_id"],)).fetchone()[0]
        distinct_rev = conn.execute(
            "SELECT COUNT(DISTINCT reversal_no) FROM crate_reversal WHERE crate_no=?",
            (keys["crate_no"],)).fetchone()[0]
    finally:
        conn.close()
    invariants = {
        "seal=已作废": seal_status == "已作废",
        "正式冲销票=1": rev_n == 1,
        "可出凭证=1": rel_n == 1,
        "架=可出": rack_status == "可出",
        "distinct冲销号=1": distinct_rev == 1,
    }
    for name, ok in invariants.items():
        print(f"[probe] 不变量 {name}: {'OK' if ok else 'FAIL'}（实际 签={seal_status} 票={rev_n} 凭证={rel_n} 架={rack_status} 异号={distinct_rev}）")
        if not ok:
            errors.append("DB 不变量破坏：" + name)
    return errors


def main() -> int:
    ap = argparse.ArgumentParser(description="出厂作废并发双请求争用探针")
    ap.add_argument("--base-url", default="http://127.0.0.1:14100")
    ap.add_argument("--data-dir", default=None,
                    help="服务使用的 CHEESECAVE_DATA 目录（默认取环境变量或 /data）")
    ap.add_argument("--db", default=None, help="直接指定 sqlite 文件路径（优先于 --data-dir）")
    ap.add_argument("--user", default="dispatcher")
    ap.add_argument("--password", default="cheesecave")
    ap.add_argument("--rounds", type=int, default=1)
    args = ap.parse_args()

    db_path = Path(args.db) if args.db else Path(args.data_dir or os.environ.get("CHEESECAVE_DATA") or "/data") / "cheesecave.sqlite3"
    if not db_path.is_file():
        print(f"[probe] 找不到数据库 {db_path}；请先用 CHEESECAVE_DATA 指向同一目录启动服务，或用 --db 指定。")
        return 2

    token = login(args.base_url.rstrip("/"), args.user, args.password)
    all_errors: list[str] = []
    for r in range(1, args.rounds + 1):
        print(f"\n===== 争用轮次 {r}/{args.rounds} =====")
        keys = build_chain(db_path, f"R{r}")
        results = race_once(args.base_url.rstrip("/"), token, keys, r)
        all_errors.extend(verify_after(args.base_url.rstrip("/"), token, db_path, keys, results))

    print("\n===== 探针报告 =====")
    if all_errors:
        print(f"FAIL：{len(all_errors)} 项断言未通过：")
        for e in all_errors:
            print("  - " + e)
        return 1
    print(f"PASS：{args.rounds} 轮双席抢作废均为「一胜 200 / 一败 409 VOID_RACE_CONFLICT」，"
          f"赛后三齐且对账 closed、无双票双凭证。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
