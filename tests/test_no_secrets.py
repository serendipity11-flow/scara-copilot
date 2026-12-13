"""Fail if anything that looks like an AWS credential is in a tracked file."""
import os
import re
import subprocess

import pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
PATTERNS = [
    re.compile(r"\b(AKIA|ASIA)[0-9A-Z]{16}\b"),                                  # access key id
    re.compile(r"aws_secret_access_key\s*[=:]\s*\S+", re.I),                     # credentials-file line
    re.compile(r"(?i)secret[_ ]?access[_ ]?key['\"]?\s*[=:]\s*['\"][A-Za-z0-9/+]{40}['\"]"),
]


def tracked_files():
    try:
        out = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("not a git checkout")
    return [f for f in out.splitlines() if not f.endswith((".png", ".parquet"))]


def test_no_aws_credentials_in_tracked_files():
    hits = []
    for f in tracked_files():
        if f == "tests/test_no_secrets.py":
            continue
        with open(os.path.join(ROOT, f), encoding="utf-8", errors="ignore") as fh:
            text = fh.read()
        hits += [f"{f}: {p.pattern[:30]}" for p in PATTERNS if p.search(text)]
    assert not hits, "possible AWS credentials in tracked files:\n" + "\n".join(hits)
