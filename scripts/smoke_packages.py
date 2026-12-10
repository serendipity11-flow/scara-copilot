"""Import and exercise the built Lambda packages on Linux (CI or WSL), without AWS calls.

    python3.12 scripts/smoke_packages.py [run_file.parquet]
"""
from __future__ import annotations

import glob
import os
import subprocess
import sys
import tempfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))

INGEST = r"""
import sys, app
from copilot.runfile import read_run, slim_samples
from copilot.features import run_features
import boto3
assert "s3vectors" in boto3.session.Session().get_available_services(), "boto3 lacks s3vectors"
if len(sys.argv) > 1:
    r = read_run(sys.argv[1]); f = run_features(r); t = slim_samples(r)
    print("ingest ok:", f["shape"], f["run_id"], f["tracking_rms_mm"], t.num_rows, "samples")
else:
    print("ingest imports ok")
"""

AGENT = r"""
import app, tools
import matplotlib; matplotlib.use("Agg"); import matplotlib.pyplot as plt
plt.plot([1, 2], [3, 4]); plt.savefig("/tmp/smoke.png")
assert set(app.TOOLS) == {"sql", "search", "plot"}
print("agent ok:", sorted(app.TOOLS), "langchain tool schema:", list(app.TOOLS["plot"].args))
"""


def run(pkg: str, code: str, args: list[str]) -> None:
    env = dict(os.environ, PYTHONPATH=os.path.join(ROOT, ".aws-build", pkg), AWS_DEFAULT_REGION="eu-central-1",
               DATA_BUCKET="smoke", MPLCONFIGDIR=tempfile.mkdtemp())
    with tempfile.TemporaryDirectory() as cwd:
        subprocess.check_call([sys.executable, "-c", code, *args], env=env, cwd=cwd)


def main() -> None:
    if not sys.platform.startswith("linux"):
        sys.exit("run this on Linux (the packages contain Linux wheels)")
    sample = sys.argv[1:] or sorted(glob.glob(os.path.join(ROOT, "data", "runs", "*.parquet")))[:1]
    run("ingest", INGEST, sample)
    run("agent", AGENT, [])


if __name__ == "__main__":
    main()
