# -*- coding: utf-8 -*-
"""Framework-agnostic handlers; adapters translate Request/Response."""
from __future__ import annotations

import json
from importlib import import_module
from pathlib import Path
import os

from auth import ensure_users, login, user_of
from db import ensure_db, credit_reconcile
from seed import seed_data
from session_util import COOKIE, TOKEN_HDR, current_user, require_login, require_write
from services.policy import policy_bundle
from services import GATE_MOD
from services import crates_svc, racks_svc, milks_svc

FRONTEND = Path(os.environ.get("LAB_FRONTEND") or str(Path(__file__).resolve().parents[1] / "frontend"))


def boot() -> None:
    ensure_users()
    ensure_db()
    seed_data()


def json_bytes(data, status: int = 200):
    return status, json.dumps(data, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8"


def html_bytes(name: str):
    path = FRONTEND / name
    if not path.is_file():
        return 404, b"not found", "text/plain"
    return 200, path.read_text(encoding="utf-8").encode("utf-8"), "text/html; charset=utf-8"


def static_bytes(rel: str):
    base = FRONTEND.resolve()
    fp = (FRONTEND / rel).resolve()
    if not str(fp).startswith(str(base)) or not fp.is_file():
        return 404, b"not found", "text/plain"
    ctype = "application/octet-stream"
    if fp.suffix == ".css":
        ctype = "text/css; charset=utf-8"
    elif fp.suffix == ".js":
        ctype = "application/javascript; charset=utf-8"
    return 200, fp.read_bytes(), ctype


def handle(method: str, path: str, body: dict | None, cookies: dict, headers: dict, path_params: dict | None = None):
    """Return (status, body_bytes, content_type, set_cookie|None, del_cookie|None, redirect|None)."""
    class R:
        pass
    req = R()
    req.cookies = cookies or {}
    req.headers = headers or {}
    req.json_body = body or {}
    req.query = {}
    if "?" in path:
        path, qs = path.split("?", 1)
        for part in qs.split("&"):
            if "=" in part:
                k, v = part.split("=", 1)
                req.query[k] = v

    path_params = path_params or {}

    def _user():
        return current_user(req)

    if method == "GET" and path == "/login":
        st, b, ct = html_bytes("login.html")
        return st, b, ct, None, None, None
    if method == "GET" and path in ("/", ""):
        if not _user():
            return 302, b"", "text/plain", None, None, "/login"
        # first page
        from services import FIRST_PAGE
        st, b, ct = html_bytes(f"{FIRST_PAGE}.html")
        return st, b, ct, None, None, None
    if method == "GET" and path.endswith(".html"):
        if not _user():
            return 302, b"", "text/plain", None, None, "/login"
        st, b, ct = html_bytes(path.lstrip("/"))
        return st, b, ct, None, None, None
    if method == "GET" and path.startswith("/static/"):
        st, b, ct = static_bytes(path[len("/static/"):])
        return st, b, ct, None, None, None

    if method == "POST" and path == "/api/login":
        token = login(str((body or {}).get("username") or ""), str((body or {}).get("password") or ""))
        if not token:
            return json_bytes({"error": "用户名或密码错误"}, 401) + (None, None, None)
        st, b, ct = json_bytes({"ok": True, "user": user_of(token), "token": token})
        return st, b, ct, (COOKIE, token), None, None
    if method == "POST" and path == "/api/logout":
        st, b, ct = json_bytes({"ok": True})
        return st, b, ct, None, COOKIE, None
    if method == "GET" and path == "/api/me":
        try:
            u = require_login(req)
        except PermissionError:
            return json_bytes({"error": "未登录"}, 401) + (None, None, None)
        return json_bytes({"user": u}) + (None, None, None)
    if method == "GET" and path == "/api/policy":
        try:
            require_login(req)
        except PermissionError:
            return json_bytes({"error": "未登录"}, 401) + (None, None, None)
        return json_bytes(policy_bundle()) + (None, None, None)

    gate = import_module(f"services.{GATE_MOD}")
    if method == "GET" and path.startswith("/api/gate/snapshot"):
        try:
            require_login(req)
        except PermissionError:
            return json_bytes({"error": "未登录"}, 401) + (None, None, None)
        return json_bytes(gate.snapshot(req.query.get("ref") or req.query.get("batch_no") or "")) + (None, None, None)
    if method == "GET" and path == "/api/gate/triage":
        try:
            require_login(req)
        except PermissionError:
            return json_bytes({"error": "未登录"}, 401) + (None, None, None)
        return json_bytes(gate.triage()) + (None, None, None)
    if method == "GET" and path == "/api/gate/board":
        try:
            require_login(req)
        except PermissionError:
            return json_bytes({"error": "未登录"}, 401) + (None, None, None)
        return json_bytes(gate.board()) + (None, None, None)

    # ---- 出厂作废信用闭环：灯/对账/复核/归档/冲销集合（只读，登录可见） ----
    if method == "GET" and path == "/api/credit/light":
        try:
            require_login(req)
        except PermissionError:
            return json_bytes({"error": "未登录"}, 401) + (None, None, None)
        return json_bytes(gate.factory_light(req.query.get("ref") or "")) + (None, None, None)
    if method == "GET" and path == "/api/credit/reconcile":
        try:
            require_login(req)
        except PermissionError:
            return json_bytes({"error": "未登录"}, 401) + (None, None, None)
        return json_bytes(credit_reconcile()) + (None, None, None)
    if method == "GET" and path == "/api/credit/review":
        try:
            require_login(req)
        except PermissionError:
            return json_bytes({"error": "未登录"}, 401) + (None, None, None)
        return json_bytes(crates_svc.review_bundle()) + (None, None, None)
    if method == "GET" and path == "/api/credit/archive":
        try:
            require_login(req)
        except PermissionError:
            return json_bytes({"error": "未登录"}, 401) + (None, None, None)
        return json_bytes(crates_svc.archive_crippled()) + (None, None, None)
    if method == "GET" and path == "/api/credit/reversals":
        try:
            require_login(req)
        except PermissionError:
            return json_bytes({"error": "未登录"}, 401) + (None, None, None)
        return json_bytes(crates_svc.list_reversals()) + (None, None, None)
    if method == "GET" and path == "/api/credit/crates-view":
        try:
            require_login(req)
        except PermissionError:
            return json_bytes({"error": "未登录"}, 401) + (None, None, None)
        return json_bytes(crates_svc.list_credit_view()) + (None, None, None)
    if method == "GET" and path == "/api/racks/available":
        try:
            require_login(req)
        except PermissionError:
            return json_bytes({"error": "未登录"}, 401) + (None, None, None)
        return json_bytes(racks_svc.available_set()) + (None, None, None)
    if method == "GET" and path == "/api/milks/reversal-set":
        try:
            require_login(req)
        except PermissionError:
            return json_bytes({"error": "未登录"}, 401) + (None, None, None)
        return json_bytes(milks_svc.reversal_set(req.query.get("tank_no") or None)) + (None, None, None)

    # ---- 木箱作废详情（写明缺冲销/缺恢复） ----
    if method == "GET" and path.startswith("/api/crates/") and path.endswith("/void-detail"):
        try:
            require_login(req)
        except PermissionError:
            return json_bytes({"error": "未登录"}, 401) + (None, None, None)
        parts = [p for p in path.split("/") if p]
        try:
            item_id = int(parts[2])
        except Exception:
            return json_bytes({"error": "bad id"}, 400) + (None, None, None)
        detail = crates_svc.void_detail(item_id)
        if detail is None:
            return json_bytes({"error": "记录不存在"}, 404) + (None, None, None)
        return json_bytes(detail) + (None, None, None)

    # ---- 木箱作废写口：mode=alpha 甲案同事务三齐；mode=beta 乙案意图快照 ----
    if method == "POST" and path.startswith("/api/crates/") and path.endswith("/void"):
        try:
            u = require_write(req)
        except PermissionError as e:
            return json_bytes({"error": str(e)}, 403) + (None, None, None)
        parts = [p for p in path.split("/") if p]
        try:
            item_id = int(parts[2])
        except Exception:
            return json_bytes({"error": "bad id"}, 400) + (None, None, None)
        mode = str((body or {}).get("mode") or "alpha")
        reason = str((body or {}).get("reason") or "")
        try:
            if mode == "beta":
                result = {"intent": crates_svc.register_void_intent(item_id, u["username"], reason)}
            else:
                closed = crates_svc.void_crate(item_id, u["username"], reason)
                result = {
                    "item": closed["crate"],
                    "reversal": closed["reversal"],
                    "release": closed["release"],
                    "rack": closed["rack"],
                    "detail": closed["detail"],
                }
        except crates_svc.VoidConflict as e:
            return json_bytes({"error": str(e), "code": e.code, "missing": e.missing}, 409) + (None, None, None)
        except crates_svc.CreditRejected as e:
            return json_bytes({"error": str(e), "code": e.code, "missing": e.missing}, 400) + (None, None, None)
        except ValueError as e:
            return json_bytes({"error": str(e)}, 400) + (None, None, None)
        return json_bytes(result) + (None, None, None)

    # ---- 复核附页：残废补正（同事务补齐三证） ----
    if method == "POST" and path.startswith("/api/crates/") and path.endswith("/repair"):
        try:
            u = require_write(req)
        except PermissionError as e:
            return json_bytes({"error": str(e)}, 403) + (None, None, None)
        parts = [p for p in path.split("/") if p]
        try:
            item_id = int(parts[2])
        except Exception:
            return json_bytes({"error": "bad id"}, 400) + (None, None, None)
        try:
            result = crates_svc.repair_crippled(item_id, u["username"])
        except crates_svc.VoidConflict as e:
            return json_bytes({"error": str(e), "code": e.code, "missing": e.missing}, 409) + (None, None, None)
        except crates_svc.CreditRejected as e:
            return json_bytes({"error": str(e), "code": e.code, "missing": e.missing}, 400) + (None, None, None)
        except ValueError as e:
            return json_bytes({"error": str(e)}, 400) + (None, None, None)
        return json_bytes(result) + (None, None, None)

    # ---- 乙案意图升正 ----
    if method == "POST" and path.startswith("/api/credit/intents/") and path.endswith("/promote"):
        try:
            u = require_write(req)
        except PermissionError as e:
            return json_bytes({"error": str(e)}, 403) + (None, None, None)
        parts = [p for p in path.split("/") if p]
        try:
            intent_id = int(parts[3])
        except Exception:
            return json_bytes({"error": "bad intent id"}, 400) + (None, None, None)
        try:
            result = crates_svc.promote_void_intent(intent_id, u["username"])
        except crates_svc.VoidConflict as e:
            return json_bytes({"error": str(e), "code": e.code, "missing": e.missing}, 409) + (None, None, None)
        except crates_svc.CreditRejected as e:
            return json_bytes({"error": str(e), "code": e.code, "missing": e.missing}, 400) + (None, None, None)
        except ValueError as e:
            return json_bytes({"error": str(e)}, 400) + (None, None, None)
        return json_bytes(result) + (None, None, None)

    from services import API_MAP
    for slug, modname in API_MAP.items():
        base = f"/api/{slug}"
        if path == base and method == "GET":
            try:
                require_login(req)
            except PermissionError:
                return json_bytes({"error": "未登录"}, 401) + (None, None, None)
            svc = import_module(f"services.{modname}")
            return json_bytes({"items": svc.list_items()}) + (None, None, None)
        if path == base + "/summary" and method == "GET":
            try:
                require_login(req)
            except PermissionError:
                return json_bytes({"error": "未登录"}, 401) + (None, None, None)
            svc = import_module(f"services.{modname}")
            return json_bytes(svc.summarize()) + (None, None, None)
        if path == base and method == "POST":
            try:
                u = require_write(req)
            except PermissionError as e:
                return json_bytes({"error": str(e)}, 403) + (None, None, None)
            svc = import_module(f"services.{modname}")
            try:
                item = svc.create_item(body or {}, u["username"])
            except ValueError as e:
                return json_bytes({"error": str(e)}, 400) + (None, None, None)
            return json_bytes({"item": item}) + (None, None, None)
        if path.startswith(base + "/") and path.endswith("/status") and method == "POST":
            try:
                u = require_write(req)
            except PermissionError as e:
                return json_bytes({"error": str(e)}, 403) + (None, None, None)
            parts = path.strip("/").split("/")
            # api/{slug}/{id}/status
            try:
                item_id = int(parts[2])
            except Exception:
                return json_bytes({"error": "bad id"}, 400) + (None, None, None)
            svc = import_module(f"services.{modname}")
            try:
                item = svc.update_status(item_id, str((body or {}).get("status") or ""), u["username"])
            except ValueError as e:
                return json_bytes({"error": str(e)}, 400) + (None, None, None)
            return json_bytes({"item": item}) + (None, None, None)

    return 404, b"not found", "text/plain", None, None, None
