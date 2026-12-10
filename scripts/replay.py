"""Replay the campaign: upload the run files to s3://<bucket>/raw/ in recorded order, one every few seconds.

    python scripts/replay.py --bucket scara-copilot-<account>-eu-central-1 --shape bicycle --interval 2
    python scripts/replay.py --bucket ... --all --interval 2        # all 500 runs (~17 min)

Each upload triggers the ingest Lambda. Keep --interval >= 2 so each run sees its predecessors.
"""
from __future__ import annotations

import argparse
import glob
import os
import time

import boto3


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--bucket", required=True)
    ap.add_argument("--runs", default=os.path.join("data", "runs"))
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--shape", help="PI, train, rect_spiral_center, Logo_svg_white or bicycle")
    g.add_argument("--all", action="store_true")
    ap.add_argument("--interval", type=float, default=2.0, help="seconds between uploads")
    ap.add_argument("--start", type=int, default=1, help="first run id (with --shape)")
    ap.add_argument("--limit", type=int, default=0, help="stop after this many uploads")
    ap.add_argument("--region", default=None)
    a = ap.parse_args()

    files = sorted(glob.glob(os.path.join(a.runs, "*.parquet")))
    if a.shape:
        files = [f for f in files if f"_{a.shape}_r" in os.path.basename(f)
                 and int(os.path.basename(f).rsplit("_r", 1)[1][:3]) >= a.start]
    if a.limit:
        files = files[: a.limit]
    if not files:
        raise SystemExit("no run files found; run scripts/prep.py first")
    s3 = boto3.client("s3", region_name=a.region)
    print(f"uploading {len(files)} runs to s3://{a.bucket}/raw/ every {a.interval} s")
    for i, f in enumerate(files, 1):
        s3.upload_file(f, a.bucket, f"raw/{os.path.basename(f)}")
        print(f"[{i}/{len(files)}] {os.path.basename(f)}", flush=True)
        if i < len(files):
            time.sleep(a.interval)


if __name__ == "__main__":
    main()
