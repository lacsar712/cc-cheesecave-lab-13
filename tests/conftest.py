# -*- coding: utf-8 -*-
"""tests 目录引导：确保 backend/ 在 sys.path；每个测试使用独立临时 sqlite。"""
import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))


@pytest.fixture(autouse=True)
def _hermetic_cheesecave_db(tmp_path, monkeypatch):
    """db.DB_PATH 在 import 时按环境变量定型，这里在每个测试前直接重指全局，

    使既有 test_seed/test_main_chain 与新增 credit 三组测试互不串库。
    """
    import db

    data = tmp_path / "test-data"
    data.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("CHEESECAVE_DATA", str(data))
    db.DATA = data
    db.DB_PATH = data / "cheesecave.sqlite3"
    yield
