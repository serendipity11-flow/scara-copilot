"""Run the ingest logic (features + anomaly check) on all local run files in recorded order, without AWS.

    python scripts/offline_replay.py --runs data/runs [--csv data/runs_offline.csv]

Prints every anomaly and level shift. Use it to check the detector before a replay to AWS.
"""
from __future__ import annotations

import argparse
import csv
import glob
import os
import sys
from collections import defaultdict

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from copilot.anomaly import evaluate  # noqa: E402
from copilot.features import run_features  # noqa: E402
from copilot.runfile import read_run  # noqa: E402


def replay(run_dir: str) -> list[dict]:
    rows, by_shape = [], defaultdict(list)
    for path in sorted(glob.glob(os.path.join(run_dir, "*.parquet"))):
        f = run_features(read_run(path))
        f.update(evaluate(by_shape[f["shape"]], dict(f)))
        by_shape[f["shape"]].append(f)
        rows.append(f)
    return rows


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", default=os.path.join("data", "runs"))
    ap.add_argument("--csv", default=None)
    a = ap.parse_args()
    rows = replay(a.runs)
    for r in rows:
        if r["anomaly"] or r["level_shift"]:
            tag = "LEVEL SHIFT" if r["level_shift"] else "anomaly"
            print(f"{tag:11s} {r['shape']:18s} run {r['run_id']:3d} @ {r['speed_mps']:.3f} m/s: "
                  f"RMS {r['tracking_rms_mm']:.3f} mm vs {r['baseline_rms_mm']:.3f} "
                  f"({r['deviation_pct']:+.1f} %, z {r['robust_z']:+.1f}), regime since run {r['regime_start_run']}")
    print(f"{len(rows)} runs, {sum(r['anomaly'] for r in rows)} anomalies, {sum(r['level_shift'] for r in rows)} level shifts")
    if a.csv:
        with open(a.csv, "w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)


if __name__ == "__main__":
    main()
