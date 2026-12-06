# -*- coding: utf-8 -*-
"""test_cave_credit_alpha —— 甲案：同事务三齐，缺冲销/缺恢复则整笔回滚、整废不立。

任务锚点：
- 作废必须同事务「熄 crate_seal 签 + 开 crate_reversal 冲销票 + 恢复 cave_rack 可出」；
- 冲销票或架恢复缺一则作废正式零增，拒因写明「缺冲销」/「缺恢复」；
- 半写内容随整笔回滚；两席抢作废不得双成功（争用另见 test_cave_credit_race）；
- 列表/详情/HTTP 同拒；收奶页读冲销集合不得把「只熄签」当成冲销。

本文件在实现前必须先挂红（见 /tmp/cc_red_alpha.log 之类的红跑证据）。
"""
from __future__ import annotations

import pytest

import db
from credit_helpers import (
    build_chain,
    build_crippled_void,
    call_handle,
    login_token,
    use_tmp_db,
)
from services import crates_svc, milks_svc, racks_svc


def test_alpha_happy_void_closes_seal_reversal_and_rack_in_one_tx(tmp_path):
    use_tmp_db(tmp_path)
    k = build_chain("AOK")

    res = crates_svc.void_crate(k["crate_id"], "dispatcher", reason="出厂作废-甲案齐套")

    # ① 熄签
    crate = crates_svc.get_item(k["crate_id"])
    assert crate["status"] == "已作废"

    # ② 冲销票（正式、唯一、挂木箱与窖位）
    reversals = crates_svc.list_reversals()
    assert len(reversals) == 1
    rev = reversals[0]
    assert rev["crate_no"] == k["crate_no"]
    assert rev["status"] == "正式"
    assert rev["reversal_no"]
    assert rev["rack_no"] == k["rack_no"]

    # ③ 可出凭证 + 窖位恢复可出
    detail = crates_svc.void_detail(k["crate_id"])
    assert detail["state"] == "closed"
    assert detail["missing"] == []
    assert detail["release"]["release_no"]
    assert detail["release"]["reversal_no"] == rev["reversal_no"]
    assert racks_svc.get_item(k["rack_id"])["status"] == "可出"
    assert any(r["rack_no"] == k["rack_no"] for r in racks_svc.available_set())

    # ④ 收奶侧跨表读到冲销集合（奶→…→架→熟→箱→冲销）
    milk_revs = milks_svc.reversal_set()
    assert any(
        r["reversal_no"] == rev["reversal_no"] and r["tank_no"] == k["tank_no"]
        for r in milk_revs
    )

    # ⑤ 跨表双写联查对账无差异
    rec = db.credit_reconcile()
    row = next(r for r in rec["rows"] if r["crate_no"] == k["crate_no"])
    assert row["state"] == "closed"
    assert not [d for d in rec["discrepancies"] if d["crate_no"] == k["crate_no"]]

    # ⑥ 审计账册在同一事务留痕
    with db.connect() as conn:
        actions = [
            r["action"]
            for r in conn.execute(
                "SELECT action FROM audit_log WHERE table_name='crate_seal' AND action='void'"
            ).fetchall()
        ]
    assert actions == ["void"]

    # 返回体自带三证
    assert res["reversal"]["reversal_no"] == rev["reversal_no"]
    assert res["release"]["crate_no"] == k["crate_no"]


def test_alpha_crippled_fixture_seal_extinguished_reversal_empty_is_rejected(tmp_path):
    """失败测甲：签已熄而冲销空（架也未恢复）——夹具先复现，再要求甲案拒废且正式零增。"""
    use_tmp_db(tmp_path)
    k = build_crippled_void("GAP")  # 旧口只熄签的残废夹具

    # 复现缺陷态：详情判定残废，缺两项
    detail = crates_svc.void_detail(k["crate_id"])
    assert detail["state"] == "crippled"
    assert "缺冲销" in detail["missing"]
    assert "缺恢复" in detail["missing"]
    assert detail["reversal"] is None
    assert detail["release"] is None

    # 收奶页读冲销为空；架可出集合为空 —— 熄签不得冒充闭环
    assert milks_svc.reversal_set() == []
    assert racks_svc.available_set() == []

    # 木箱签发页点作废：废不立，拒因写明缺冲销/缺恢复
    with pytest.raises(crates_svc.CreditRejected) as ei:
        crates_svc.void_crate(k["crate_id"], "seat-alpha")
    assert ei.value.code == "VOID_INCOMPLETE"
    assert "缺冲销" in ei.value.missing
    assert "缺恢复" in ei.value.missing
    assert "缺冲销" in str(ei.value)
    assert "缺恢复" in str(ei.value)

    # 收口：正式废零增 —— 冲销票仍为 0，窖位仍锁扣，签保持夹具原状
    assert crates_svc.list_reversals() == []
    assert crates_svc.get_item(k["crate_id"])["status"] == "已作废"
    assert racks_svc.get_item(k["rack_id"])["status"] == "锁扣"

    # 列表无残废伪装：信用视图明确标 crippled
    view = {r["id"]: r for r in crates_svc.list_credit_view()}
    assert view[k["crate_id"]]["credit_state"] == "crippled"
    assert "缺冲销" in view[k["crate_id"]]["missing"]

    # 残废进只读归档
    archive = crates_svc.archive_crippled()
    assert any(a["crate_no"] == k["crate_no"] for a in archive)


def test_alpha_missing_rack_link_rejects_with_rollback(tmp_path):
    """链断裂导致架恢复无目标 → 预检拒废，任何半写都不落库。"""
    use_tmp_db(tmp_path)
    k = build_chain("BROKEN")
    with db.connect() as conn:
        conn.execute(
            "UPDATE crate_seal SET ripen_no='RIPE-DOES-NOT-EXIST' WHERE id=?",
            (k["crate_id"],),
        )
        conn.commit()

    with pytest.raises(crates_svc.CreditRejected) as ei:
        crates_svc.void_crate(k["crate_id"], "seat-b")
    assert ei.value.code == "VOID_INCOMPLETE"
    assert "缺恢复" in ei.value.missing

    assert crates_svc.get_item(k["crate_id"])["status"] == "已签发"
    assert crates_svc.list_reversals() == []
    assert racks_svc.get_item(k["rack_id"])["status"] == "锁扣"
    with db.connect() as conn:
        assert conn.execute("SELECT COUNT(*) c FROM rack_release").fetchone()["c"] == 0


def test_alpha_half_write_crash_rolls_back_entire_transaction(tmp_path, monkeypatch):
    """半写内容随整笔回滚：冲销票已写、可出凭证步骤崩溃 → 签/票/架全部回到事务前。"""
    use_tmp_db(tmp_path)
    k = build_chain("HALF")

    def boom(*_args, **_kwargs):
        raise RuntimeError("simulated half-write crash")

    monkeypatch.setattr(crates_svc, "_write_rack_release", boom)

    with pytest.raises(RuntimeError, match="half-write crash"):
        crates_svc.void_crate(k["crate_id"], "seat-c")

    assert crates_svc.get_item(k["crate_id"])["status"] == "已签发"
    assert crates_svc.list_reversals() == []
    assert racks_svc.get_item(k["rack_id"])["status"] == "锁扣"
    with db.connect() as conn:
        assert conn.execute("SELECT COUNT(*) c FROM crate_reversal").fetchone()["c"] == 0
        assert conn.execute("SELECT COUNT(*) c FROM rack_release").fetchone()["c"] == 0


def test_alpha_http_void_returns_200_with_three_credentials(tmp_path):
    use_tmp_db(tmp_path)
    k = build_chain("HTTPOK")
    token = login_token("dispatcher")
    st, data, _ = call_handle(
        "POST", f"/api/crates/{k['crate_id']}/void", {"mode": "alpha", "reason": "页面点作废"}, token=token
    )
    assert st == 200, data
    assert data["item"]["status"] == "已作废"
    assert data["reversal"]["reversal_no"]
    assert data["release"]["rack_no"] == k["rack_no"]
    assert data["detail"]["state"] == "closed"


def test_alpha_http_crippled_void_400_with_missing_reasons_and_observer_403(tmp_path):
    use_tmp_db(tmp_path)
    k = build_crippled_void("HTTPGAP")

    token = login_token("dispatcher")
    st, data, _ = call_handle(
        "POST", f"/api/crates/{k['crate_id']}/void", {"mode": "alpha"}, token=token
    )
    assert st == 400, data
    assert data["code"] == "VOID_INCOMPLETE"
    assert "缺冲销" in data["missing"]
    assert "缺恢复" in data["missing"]
    assert "缺冲销" in data["error"] and "缺恢复" in data["error"]

    # 只读账号（observer）不得动作废写口
    obs = login_token("observer")
    st2, data2, _ = call_handle(
        "POST", f"/api/crates/{k['crate_id']}/void", {"mode": "alpha"}, token=obs
    )
    assert st2 == 403, data2

    # 详情路由同样写明缺项（详情页同拒/同说明）
    st3, detail, _ = call_handle("GET", f"/api/crates/{k['crate_id']}/void-detail", token=token)
    assert st3 == 200, detail
    assert detail["state"] == "crippled"
    assert "缺冲销" in detail["missing"] and "缺恢复" in detail["missing"]
