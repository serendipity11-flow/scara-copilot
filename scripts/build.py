"""Build the two Lambda packages with Linux wheels, on any OS and without Docker.

    python scripts/build.py            -> .aws-build/ingest, .aws-build/agent

pip downloads manylinux wheels for CPython 3.12 x86_64 (the Lambda runtime), then the shared package
`copilot` and the handler files are copied in. Fails if a package exceeds Lambda's 250 MB limit.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
OUT = os.path.join(ROOT, ".aws-build")
FUNCTIONS = {"ingest": "requirements/ingest.txt", "agent": "requirements/agent.txt"}
LIMIT_MB = 250
# botocore service models the handlers use (the rest is ~25 MB per package)
# (langchain-aws's ChatBedrockConverse also creates a `bedrock` control-plane client)
BOTO_SERVICES = {"s3", "s3vectors", "sns", "athena", "glue", "bedrock", "bedrock-runtime", "sts", "sso", "sso-oidc",
                 "lambda", "cloudformation", "logs"}
# pyarrow parts never imported here (Flight RPC, Substrait); keep acero, dataset, parquet
PYARROW_DROP = ("libarrow_flight", "_flight")


def du(path: str) -> int:
    return sum(os.path.getsize(os.path.join(d, f)) for d, _, fs in os.walk(path) for f in fs)


def trim(dest: str) -> None:
    """Remove what the handlers never load: test suites, headers, unused botocore service models."""
    for pkg in ("pyarrow", "numpy", "matplotlib", "pandas"):
        shutil.rmtree(os.path.join(dest, pkg, "tests"), ignore_errors=True)
    data = os.path.join(dest, "botocore", "data")
    if os.path.isdir(data):
        for svc in os.listdir(data):
            if os.path.isdir(os.path.join(data, svc)) and svc not in BOTO_SERVICES:
                shutil.rmtree(os.path.join(data, svc))
    pa = os.path.join(dest, "pyarrow")
    if os.path.isdir(pa):
        shutil.rmtree(os.path.join(pa, "include"), ignore_errors=True)
        shutil.rmtree(os.path.join(pa, "src"), ignore_errors=True)
        for f in os.listdir(pa):
            if f.endswith((".pyx", ".pxd", ".pxi", ".h", ".cc")) or f.startswith(PYARROW_DROP):
                os.remove(os.path.join(pa, f))


def build(name: str, req: str) -> None:
    dest = os.path.join(OUT, name)
    shutil.rmtree(dest, ignore_errors=True)
    os.makedirs(dest)
    subprocess.check_call([
        sys.executable, "-m", "pip", "install", "--quiet", "--disable-pip-version-check",
        "-r", os.path.join(ROOT, req), "--target", dest,
        "--platform", "manylinux2014_x86_64", "--implementation", "cp", "--python-version", "3.12",
        "--only-binary=:all:", "--upgrade",
    ])
    shutil.copytree(os.path.join(ROOT, "src", "copilot"), os.path.join(dest, "copilot"),
                    ignore=shutil.ignore_patterns("__pycache__"))
    for f in os.listdir(os.path.join(ROOT, "src", name)):
        if f.endswith(".py"):
            shutil.copy(os.path.join(ROOT, "src", name, f), dest)
    trim(dest)
    for d, dirs, _ in os.walk(dest, topdown=False):
        for sub in dirs:
            if sub == "__pycache__":
                shutil.rmtree(os.path.join(d, sub), ignore_errors=True)
    mb = du(dest) / 1e6
    print(f"{name}: {mb:.0f} MB unzipped")
    if mb > LIMIT_MB:
        sys.exit(f"{name} is {mb:.0f} MB, above the Lambda limit of {LIMIT_MB} MB")


def main() -> None:
    for name, req in FUNCTIONS.items():
        if len(sys.argv) > 1 and name not in sys.argv[1:]:
            continue
        build(name, req)


if __name__ == "__main__":
    main()
