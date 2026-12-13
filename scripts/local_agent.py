"""Run the agent in-process against the local lake (DuckDB + local vectors); only Bedrock is on AWS.

Used by ask.py --local and eval_agent.py --local.
"""
from __future__ import annotations

import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
_app = None


def local_answer(question: str, lake: str | None = None, profile: str | None = None,
                 region: str | None = None) -> dict:
    global _app
    if _app is None:
        # must be set before the agent modules are imported (they read them at import time)
        os.environ["COPILOT_LOCAL_DIR"] = os.path.abspath(lake or os.path.join(ROOT, "lake"))
        os.environ.setdefault("AWS_PROFILE", profile or "scara")
        os.environ.setdefault("AWS_DEFAULT_REGION", region or "eu-central-1")
        os.environ.setdefault("AWS_REGION", os.environ["AWS_DEFAULT_REGION"])
        for p in (os.path.join(ROOT, "src"), os.path.join(ROOT, "src", "agent")):
            if p not in sys.path:
                sys.path.insert(0, p)
        import app  # noqa: PLC0415
        _app = app
    return _app.answer(question)
