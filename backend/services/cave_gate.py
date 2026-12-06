# -*- coding: utf-8 -*-
"""联读门闩 · 奶酪成熟窖。"""
from __future__ import annotations
from typing import Any
from db import connect, credit_reconcile


def factory_light(ref: str = "") -> dict[str, Any]:
    """出厂作废灯：读跨表联查，签熄而冲销/恢复不齐的残废一律红灯。

    绝不允许只看 crate_seal.status=='已作废' 就报齐套绿（cave_gate 防假绿）。
    升正/齐套后出厂读冲销集合（reversal_set），架读可出集合（available_racks）。
    """
    rec = credit_reconcile()
    rows = rec["rows"]
    lights = [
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
    ]
    red = [l for l in lights if l["state"] == "crippled"]
    amber = [l for l in lights if l["state"] == "intent_pending"]
    green = [l for l in lights if l["state"] == "closed"]
    reversal_set = sorted({
        r["crate_no"] for r in rows
        if r["state"] == "closed" or (r.get("reversal_id") and r.get("reversal_status") == "正式")
    })
    available_racks = sorted({
        r["rack_no"] for r in rows
        if r.get("rack_no") and r["rack_status"] == "可出"
    })
    if red:
        tone = "red"
        summary_zh = f"出厂灯红灯：{len(red)} 笔作废残废（只熄签/缺冲销/缺恢复），不得出厂闭环"
    elif amber:
        tone = "amber"
        summary_zh = f"出厂灯黄灯：{len(amber)} 笔作废意图待升正，正式零改"
    else:
        tone = "green"
        summary_zh = "出厂灯绿灯：作废冲销与架可出双写齐套"
    return {
        "ref": ref,
        "ok": not red,
        "tone": tone,
        "summary_zh": summary_zh,
        "lights": lights,
        "red": red,
        "amber": amber,
        "green": green,
        "reversal_set": reversal_set,
        "available_racks": available_racks,
        "totals": rec["totals"],
    }


def snapshot(ref: str = "") -> dict[str, Any]:
    with connect() as conn:
        packs = {
        "milks": conn.execute("SELECT * FROM milk_tank ORDER BY id DESC LIMIT 8").fetchall(),
        "curds": conn.execute("SELECT * FROM curd_cut ORDER BY id DESC LIMIT 8").fetchall(),
        "presses": conn.execute("SELECT * FROM press_form ORDER BY id DESC LIMIT 8").fetchall(),
        "brines": conn.execute("SELECT * FROM brine_bath ORDER BY id DESC LIMIT 8").fetchall(),
        "racks": conn.execute("SELECT * FROM cave_rack ORDER BY id DESC LIMIT 8").fetchall(),
        "flips": conn.execute("SELECT * FROM flip_patrol ORDER BY id DESC LIMIT 8").fetchall(),
        "ripenings": conn.execute("SELECT * FROM ripen_judge ORDER BY id DESC LIMIT 8").fetchall(),
        "crates": conn.execute("SELECT * FROM crate_seal ORDER BY id DESC LIMIT 8").fetchall(),
        }
    out = {k: [dict(r) for r in rows] for k, rows in packs.items()}
    checks = []
    for k, rows in out.items():
        ok = bool(rows)
        checks.append({
            "title": k,
            "ok": ok,
            "detail": ("已有记录" if ok else "尚无记录") + (f" · 引用={ref}" if ref else ""),
        })
    light = factory_light(ref)
    checks.append({
        "title": "出厂作废灯",
        "ok": light["ok"],
        "detail": light["summary_zh"] + (
            "；" + "；".join(f"{c['crate_no']}缺{'/'.join(c['missing'])}" for c in light["red"])
            if light["red"] else ""
        ),
    })
    from services.rules import rules_bundle
    return {
        "ref": ref,
        "pages": out,
        "rules": rules_bundle(),
        "factory_light": light,
        "readiness": {
            "summary_zh": "联读齐套概览（含出厂作废灯：冲销票×可出凭证跨表联查）",
            "checks": checks,
        },
    }


def triage() -> dict[str, Any]:
    items = []
    snap = snapshot()
    for c in snap["readiness"]["checks"]:
        if not c["ok"] and c["title"] != "出厂作废灯":
            items.append({"kind": "缺册", "ref": c["title"], "text": c["detail"]})
    light = snap["factory_light"]
    for c in light["red"]:
        items.append({
            "kind": "作废残废",
            "ref": c["crate_no"],
            "text": f"出厂作废未齐套：{'、'.join(c['missing'])}（签态={c['seal_status']}，架态={c['rack_status']}）；列表/详情同拒，进只读归档",
        })
    for c in light["amber"]:
        items.append({
            "kind": "作废意图待升正",
            "ref": c["crate_no"],
            "text": "乙案意图已写快照表并沉审计账册，正式零改；升正后改读冲销集合与可出集合",
        })
    from services.rules import all_rule_entries
    for e in all_rule_entries():
        if e.get("status") in {"草稿", "试焙", "试煮", "试凝", "试拆", "试配", "失败"}:
            items.append({"kind": "规则提示", "ref": e["slug"], "text": e["hint"]})
    return {"count": len(items), "items": items}


def board() -> dict[str, Any]:
    t = triage()
    from services.rules import rules_bundle
    return {"title": '奶酪成熟窖', "triage": t, "chain": '鲜奶收罐 → 凝乳切割 → 压榨成型 → 盐渍 → 上架入窖 → 翻转巡检 → 成熟终点 → 出窖封箱', "rules": rules_bundle()}
