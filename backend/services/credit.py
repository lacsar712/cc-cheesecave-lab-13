# -*- coding: utf-8 -*-
"""出厂作废信用域 · 共享契约。

甲案（alpha）：``crates_svc.void_crate`` 在单个 ``BEGIN IMMEDIATE`` 事务内完成
「熄 crate_seal 签 → 开 crate_reversal 冲销票 → 写 rack_release 可出凭证 →
恢复 cave_rack 可出 → 同事务审计」，任一缺失/失败整笔回滚、正式零增。

乙案（beta）：``crates_svc.register_void_intent`` 只把作废意图快照写入
``void_intent`` 并沉审计账册，正式表零改；``promote_void_intent`` 升正时才走
同一套三齐事务。

本模块只放异常与无状态规则；跨表分类/联查在 ``db.classify_credit_row`` /
``db.credit_joint_rows``，四个工序模块各自暴露诚实的读口，禁止单点假绿。
"""
from __future__ import annotations

import secrets
from datetime import datetime, timezone


class CreditError(ValueError):
    """作废信用错误基类；``missing`` 携带缺项令牌（缺冲销/缺恢复）。"""

    code = "CREDIT_ERROR"

    def __init__(self, message: str, missing: list[str] | None = None):
        super().__init__(message)
        self.missing: list[str] = list(missing or [])


class CreditRejected(CreditError):
    """冲销票或架恢复未齐 → 废不立（甲案整笔回滚 / 页面 400）。"""

    code = "VOID_INCOMPLETE"


class VoidConflict(CreditError):
    """两席抢作废 / 重复提交 / 并发意图 → 只许一席成功（页面 409）。"""

    code = "VOID_RACE_CONFLICT"


def new_doc_no(prefix: str) -> str:
    """生成带 UTC 时间戳与随机段的业务单号（唯一约束兜底）。"""
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    return f"{prefix}-{stamp}-{secrets.token_hex(3)}"


def join_missing(missing: list[str] | None) -> str:
    return "、".join(missing or []) or "无"
