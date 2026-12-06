# -*- coding: utf-8 -*-
"""test_cave_credit_beta —— 乙案：意图快照 + 审计账册，正式零改；升正后改读冲销集合/可出集合；残废只读归档。

任务锚点（失败测乙）：cave_gate 出厂灯绝不能把「只熄签、无冲销、架未恢复」的残废
当齐套绿。假绿防线横跨 crates_svc / racks_svc / cave_gate / milks_svc 四个模块，
半修只熄签（或只补冲销）时本文件必须仍红。

本文件在实现前必须先挂红。
"""
from __future__ import annotations

import json

import db
from credit_helpers import (
    build_chain,
    build_crippled_void,
    call_handle,
    extinguish_seal_only,
    insert_reversal_only,
    login_token,
    use_tmp_db,
)
from services import cave_gate, crates_svc, milks_svc, racks_svc


def test_beta_gate_factory_light_must_not_show_green_for_crippled_seal(tmp_path):
    """失败测乙：cave_gate 出厂灯把残废当齐套绿 —— 此处断言它必须红。"""
    use_tmp_db(tmp_path)
    k = build_crippled_void("BETA")  # 签已熄、冲销空、架锁扣

    light = cave_gate.factory_light()
    assert light["ok"] is False
    assert light["tone"] == "red"
    item = next(x for x in light["lights"] if x["crate_no"] == k["crate_no"])
    assert item["state"] == "crippled"
    assert "缺冲销" in item["missing"]
    assert "缺恢复" in item["missing"]
    assert [r["crate_no"] for r in light["red"]] == [k["crate_no"]]

    # snapshot 联读里集成同一盏出厂灯（且 rules 占位不再炸）
    snap = cave_gate.snapshot()
    assert snap["factory_light"]["ok"] is False
    assert any(
        c["title"] == "出厂作废灯" and c["ok"] is False
        for c in snap["readiness"]["checks"]
    )

    # 跨表联查把残废列为差异
    rec = db.credit_reconcile()
    assert any(d["crate_no"] == k["crate_no"] for d in rec["discrepancies"])


def test_beta_gate_light_red_when_reversal_exists_but_rack_not_restored(tmp_path):
    """半修只补冲销票、架仍锁扣且无可出凭证 → 出厂灯仍红（缺恢复归 racks_svc 防线）。"""
    use_tmp_db(tmp_path)
    k = build_chain("BETAR")
    extinguish_seal_only(k)  # 旧口先只熄签（题面失败测前提：签已熄）
    insert_reversal_only(k)  # 半修：只补冲销票；架仍锁扣、无可出凭证

    # racks_svc 自己的可出集合不得收录仍锁扣的架
    assert racks_svc.available_set() == []
    rack_credit = racks_svc.rack_credit(k["rack_no"])
    assert rack_credit["restored"] is False
    assert rack_credit["release"] is None

    light = cave_gate.factory_light()
    assert light["ok"] is False
    item = next(x for x in light["lights"] if x["crate_no"] == k["crate_no"])
    assert item["state"] == "crippled"
    assert item["missing"] == ["缺恢复"]

    # milks_svc 读的是冲销票集合：半修票存在时能读到，但架未恢复仍是残废态
    milk_revs = milks_svc.reversal_set()
    assert any(r["reversal_no"] == k["reversal_no"] for r in milk_revs)


def test_beta_intent_writes_snapshot_and_audit_but_formal_tables_unchanged(tmp_path):
    """乙案登记：作废意图入快照表、沉审计账册；crate_seal/crate_reversal/cave_rack 正式零改。"""
    use_tmp_db(tmp_path)
    k = build_chain("INTENT")

    intent = crates_svc.register_void_intent(
        k["crate_id"], "dispatcher", reason="冲销/恢复通道暂缺，先登记作废意图（乙案）"
    )
    assert intent["status"] == "待升正"
    assert intent["intent_no"]
    payload = json.loads(intent["payload"])
    assert payload["crate"]["crate_no"] == k["crate_no"]
    assert payload["chain"]["rack_no"] == k["rack_no"]

    # 正式零改：签未熄、无正式冲销票、架仍锁扣
    assert crates_svc.get_item(k["crate_id"])["status"] == "已签发"
    assert crates_svc.list_reversals() == []
    assert racks_svc.get_item(k["rack_id"])["status"] == "锁扣"

    # 审计账册沉账（table_name=void_intent）
    with db.connect() as conn:
        audit_rows = conn.execute(
            "SELECT action, detail, actor FROM audit_log WHERE table_name='void_intent'"
        ).fetchall()
    assert len(audit_rows) >= 1
    assert any("意图" in r["detail"] for r in audit_rows)

    # 复核附页进度包含该意图
    bundle = crates_svc.review_bundle()
    assert bundle["intent_total"] >= 1
    assert any(i["id"] == intent["id"] for i in bundle["intents"])


def test_beta_promotion_switches_factory_read_to_reversal_set_and_rack_to_available(tmp_path):
    """升正：同事务补齐三齐；出厂改读冲销集合、架改读可出集合；灯转绿。"""
    use_tmp_db(tmp_path)
    k = build_chain("PROM")
    intent = crates_svc.register_void_intent(k["crate_id"], "seat-beta", reason="待升正")

    out = crates_svc.promote_void_intent(intent["id"], "seat-beta")
    assert out["intent"]["status"] == "已升正"
    assert out["closure"]["reversal"]["crate_no"] == k["crate_no"]

    detail = crates_svc.void_detail(k["crate_id"])
    assert detail["state"] == "closed" and detail["missing"] == []

    light = cave_gate.factory_light()
    assert light["ok"] is True and light["tone"] == "green"
    item = next(x for x in light["lights"] if x["crate_no"] == k["crate_no"])
    assert item["state"] == "closed"
    assert k["crate_no"] in light["reversal_set"]
    assert k["rack_no"] in light["available_racks"]

    assert any(r["crate_no"] == k["crate_no"] for r in milks_svc.reversal_set())
    assert any(r["rack_no"] == k["rack_no"] for r in racks_svc.available_set())

    rec = db.credit_reconcile()
    assert not [d for d in rec["discrepancies"] if d["crate_no"] == k["crate_no"]]


def test_beta_crippled_records_enter_readonly_archive_and_can_be_repaired(tmp_path):
    """残废进只读归档；复核附页补正（同事务补票+恢复）后归档消项、灯转绿。"""
    use_tmp_db(tmp_path)
    k = build_crippled_void("ARCH")

    archive = crates_svc.archive_crippled()
    assert any(
        a["crate_no"] == k["crate_no"] and "缺冲销" in (a.get("missing") or [])
        for a in archive
    )

    out = crates_svc.repair_crippled(k["crate_id"], "reviewer")
    assert out["reversal"]["reversal_no"]
    assert out["release"]["rack_no"] == k["rack_no"]
    assert crates_svc.void_detail(k["crate_id"])["state"] == "closed"

    assert not any(a["crate_no"] == k["crate_no"] for a in crates_svc.archive_crippled())
    assert cave_gate.factory_light()["ok"] is True


def test_beta_http_intent_and_promote_routes(tmp_path):
    use_tmp_db(tmp_path)
    k = build_chain("BHTTP")
    token = login_token("dispatcher")

    st, data, _ = call_handle(
        "POST", f"/api/crates/{k['crate_id']}/void", {"mode": "beta", "reason": "页面乙案"}, token=token
    )
    assert st == 200, data
    assert data["intent"]["status"] == "待升正"
    assert crates_svc.get_item(k["crate_id"])["status"] == "已签发"  # 正式零改

    iid = data["intent"]["id"]
    st2, data2, _ = call_handle(
        "POST", f"/api/credit/intents/{iid}/promote", {}, token=token
    )
    assert st2 == 200, data2
    assert data2["intent"]["status"] == "已升正"

    # 复核附页数据路由
    st3, review, _ = call_handle("GET", "/api/credit/review", token=token)
    assert st3 == 200 and review["reversal_total"] >= 1
    st4, recon, _ = call_handle("GET", "/api/credit/reconcile", token=token)
    assert st4 == 200 and "rows" in recon and "discrepancies" in recon
    st5, archive, _ = call_handle("GET", "/api/credit/archive", token=token)
    assert st5 == 200 and isinstance(archive, list)
