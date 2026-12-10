"""Split the SCARAB-data session files into one Parquet file per run, named in recorded order.

    python scripts/prep.py --src ../SCARAB-data/data --out data/runs

Get the data with:  git clone --depth 1 https://github.com/SCARAB-robot/data ../SCARAB-data
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import sys

import pyarrow.parquet as pq

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from copilot.runfile import write_run  # noqa: E402


def run_file_name(meta: dict) -> str:
    stamp = meta["started_at"].replace("-", "").replace(":", "").replace("T", "_").split(".")[0]
    return f"{stamp}_{meta['run']['shape']}_r{int(meta['run']['run_id']):03d}.parquet"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", default=os.path.join("..", "SCARAB-data", "data"))
    ap.add_argument("--out", default=os.path.join("data", "runs"))
    a = ap.parse_args()
    files = sorted(glob.glob(os.path.join(a.src, "*.parquet")))
    if not files:
        sys.exit(f"no Parquet files in {a.src}")
    os.makedirs(a.out, exist_ok=True)
    n = 0
    for f in files:
        pf = pq.ParquetFile(f)
        runs = json.loads(pf.metadata.metadata[b"scara.runs"])
        for g in range(pf.metadata.num_row_groups):
            t = pf.read_row_group(g)
            rid = str(int(t.column("run_id")[0].as_py()))
            entry = runs[rid]
            write_run(os.path.join(a.out, run_file_name(entry["meta"])), t, entry)
            n += 1
        print(f"{os.path.basename(f)}: {pf.metadata.num_row_groups} runs")
    print(f"wrote {n} run files to {a.out}")


if __name__ == "__main__":
    main()
