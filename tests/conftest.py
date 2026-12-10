import glob
import os
import sys

import pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path[:0] = [os.path.join(ROOT, "src"), os.path.join(ROOT, "src", "agent"), os.path.join(ROOT, "scripts")]

RUN_DIR = os.path.join(ROOT, "data", "runs")


@pytest.fixture(scope="session")
def run_files():
    files = sorted(glob.glob(os.path.join(RUN_DIR, "*.parquet")))
    if not files:
        pytest.skip("no run files; run scripts/prep.py first")
    return files
