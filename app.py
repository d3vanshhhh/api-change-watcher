# -*- coding: utf-8 -*-
"""Entry point for hosting: uvicorn app:app --host 0.0.0.0 --port $PORT"""
import sys

sys.path.insert(0, "src")

from api_watcher.web import app  # noqa: E402,F401
