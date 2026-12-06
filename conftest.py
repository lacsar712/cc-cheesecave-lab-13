# -*- coding: utf-8 -*-
"""pytest 启动引导：把 backend/ 放到 sys.path，使测试可直接 import db / services。"""
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parent / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))
