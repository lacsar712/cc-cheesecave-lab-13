# -*- coding: utf-8 -*-
"""test_cave_credit_race —— 争用失败测：两席并发作废同一木箱，不得双成功、不得互相覆盖。

覆盖三层：
1. 服务层真实线程 + 真实 sqlite 文件（BEGIN IMMEDIATE 串行化 + 唯一约束兜底）；
2. http_core.handle 双请求（与线上 HTTP 同一路由、同一鉴权），必须 200/409 各一；
3. 乙案意图并发登记：同一木箱只许一张「待升正」意图。

半修只熄签若用「无条件 UPDATE 覆盖」会在此文件出现双成功/双票/覆盖 —— 必须仍红。
本文件在实现前必须先挂红。
"""
from __future__ import annotations

import threading
from typing import Any, Callable

import db
from credit_helpers import build_chain, call_handle, login_token, use_tmp_db
from services import crates_svc


def _run_two(fn: Callable[[int], Any]) -> list[tuple[str, Any]]:
    barrier = threading.Barrier(2)
    results: list[tuple[str, Any]] = []
    lock = threading.Lock()

    def worker(i: int) -> None:
        barrier.wait()
        try:
            value = fn(i)
            with lock:
                results.append(("ok", value))
        except Exception as e:  # noqa: BLE001 - 争用测试需要收集任一席的拒绝
            with lock:
                results.append(("err", type(e).__name__, getattr(e, "code", ""), str(e)))

    threads = [threading.Thread(target=worker, args=(i,), daemon=True) for i in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert len(results) == 2, f"两个并发席位都应返回，实际 {results}"
    return results


def test_race_two_concurrent_voids_exactly_one_winner_service(tmp_path):
    use_tmp_db(tmp_path)
    for round_i in range(3):
        k = build_chain(f"RACE{round_i}")
        results = _run_two(
            lambda i, k=k, r=round_i: crates_svc.void_crate(k["crate_id"], f"seat-{r}-{i}")
        )

        oks = [r for r in results if r[0] == "ok"]
        errs = [r for r in results if r[0] == "err"]
        assert len(oks) == 1, f"第{round_i}轮应恰有一席成功: {results}"
        assert len(errs) == 1, f"第{round_i}轮应恰有一席被拒: {results}"
        assert errs[0][2] == "VOID_RACE_CONFLICT", f"败席应为争用冲突: {errs[0]}"

        # 落库不变量：签只熄一次、冲销票唯一一张、可出凭证唯一一张、架恢复可出
        with db.connect() as conn:
            seal_n = conn.execute(
                "SELECT COUNT(*) c FROM crate_seal WHERE id=? AND status='已作废'",
                (k["crate_id"],),
            ).fetchone()["c"]
            rev_n = conn.execute(
                "SELECT COUNT(*) c FROM crate_reversal WHERE crate_no=?", (k["crate_no"],)
            ).fetchone()["c"]
            rel_n = conn.execute(
                "SELECT COUNT(*) c FROM rack_release WHERE crate_no=?", (k["crate_no"],)
            ).fetchone()["c"]
            rack_status = conn.execute(
                "SELECT status FROM cave_rack WHERE rack_no=?", (k["rack_no"],)
            ).fetchone()["status"]
            rev_no_rows = conn.execute(
                "SELECT DISTINCT reversal_no FROM crate_reversal WHERE crate_no=?",
                (k["crate_no"],),
            ).fetchall()
        assert (seal_n, rev_n, rel_n, rack_status) == (1, 1, 1, "可出")
        assert len(rev_no_rows) == 1  # 没有互相覆盖出两张不同票号

        detail = crates_svc.void_detail(k["crate_id"])
        assert detail["state"] == "closed"


def test_race_http_double_void_request_returns_one_200_one_409(tmp_path):
    use_tmp_db(tmp_path)
    k = build_chain("RACEHTTP")
    token = login_token("dispatcher")
    barrier = threading.Barrier(2)
    statuses: list[tuple[int, str | None]] = []
    lock = threading.Lock()

    def hit(_i: int) -> None:
        barrier.wait()
        st, data, _raw = call_handle(
            "POST", f"/api/crates/{k['crate_id']}/void", {"mode": "alpha"}, token=token
        )
        code = data.get("code") if isinstance(data, dict) else None
        with lock:
            statuses.append((st, code))

    threads = [threading.Thread(target=hit, args=(i,), daemon=True) for i in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    assert sorted(st for st, _ in statuses) == [200, 409], statuses
    conflict = [code for st, code in statuses if st == 409]
    assert conflict == ["VOID_RACE_CONFLICT"], statuses
    with db.connect() as conn:
        assert conn.execute(
            "SELECT COUNT(*) c FROM crate_reversal WHERE crate_no=?", (k["crate_no"],)
        ).fetchone()["c"] == 1


def test_race_beta_intent_double_register_single_pending(tmp_path):
    use_tmp_db(tmp_path)
    k = build_chain("RACEINT")
    results = _run_two(
        lambda i: crates_svc.register_void_intent(k["crate_id"], f"intent-seat-{i}")
    )
    oks = [r for r in results if r[0] == "ok"]
    errs = [r for r in results if r[0] == "err"]
    assert len(oks) == 1, results
    assert len(errs) == 1 and errs[0][2] == "VOID_RACE_CONFLICT", results

    pending = [
        i for i in crates_svc.list_intents()
        if i["crate_no"] == k["crate_no"] and i["status"] == "待升正"
    ]
    assert len(pending) == 1


def test_race_repeated_void_after_closed_is_conflict_not_second_success(tmp_path):
    """已闭环的箱子再点一次作废：必须冲突，不得开出第二张冲销票。"""
    use_tmp_db(tmp_path)
    k = build_chain("RACEAGAIN")
    first = crates_svc.void_crate(k["crate_id"], "seat-first")
    assert first["reversal"]["reversal_no"]

    try:
        crates_svc.void_crate(k["crate_id"], "seat-second")
    except crates_svc.VoidConflict as e:
        assert e.code == "VOID_RACE_CONFLICT"
    else:  # pragma: no cover - 必须抛冲突
        raise AssertionError("重复作废未被拒绝")

    assert len(crates_svc.list_reversals()) == 1
