"""Local ingest: the same steps as the ingest Lambda, with a local folder instead of S3/S3 Vectors/SNS.

    python scripts/local_ingest.py [--shape bicycle] [--lake lake] [--workers 4] [--no-llm]

Per run, in recorded order: samples Parquet and run row (lake/samples, lake/runs, the same layout as the
S3 bucket), anomaly check against earlier runs, Nova Lite JSON report, Titan embedding (lake/vectors), and
an alert for anomalies (console, lake/alerts.jsonl, and WEBHOOK_URL if set). Only Bedrock is called on AWS.
Runs that already have a model report in the lake are not sent to Bedrock again.
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import sys
import threading
import time
import urllib.request
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor

import boto3
import pyarrow.parquet as pq
from botocore.config import Config

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "src"))
from copilot.anomaly import evaluate  # noqa: E402
from copilot.features import run_features  # noqa: E402
from copilot.llm import embed, fallback_report, report_text, run_report  # noqa: E402
from copilot.runfile import read_run, slim_samples  # noqa: E402
from copilot.schema import RUN_COLUMNS  # noqa: E402

REPORT_MODEL = os.environ.get("REPORT_MODEL_ID", "eu.amazon.nova-lite-v1:0")
EMBED_MODEL = os.environ.get("EMBED_MODEL_ID", "amazon.titan-embed-text-v2:0")
_lock = threading.Lock()


def run_path(lake: str, shape: str, run_id: int) -> str:
    return os.path.join(lake, "runs", f"shape={shape}", f"run_{run_id:03d}.json")


def put_row(lake: str, row: dict) -> None:
    p = run_path(lake, row["shape"], row["run_id"])
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w") as fh:
        fh.write(json.dumps({k: row.get(k) for k in RUN_COLUMNS}) + "\n")


def alert(lake: str, row: dict) -> None:
    kind = "level_shift" if row["level_shift"] else "anomaly"
    body = {"kind": kind, **{k: row.get(k) for k in (
        "shape", "run_id", "speed_mps", "tracking_rms_mm", "baseline_rms_mm", "deviation_pct", "robust_z",
        "regime_start_run", "report_headline", "report_text")}}
    with _lock:
        print(f"\n  *** ALERT {kind}: {row['shape']} run {row['run_id']} ({row['deviation_pct']:+.1f} %, "
              f"z {row['robust_z']:+.1f}) - {row['report_headline']}\n", flush=True)
        with open(os.path.join(lake, "alerts.jsonl"), "a") as fh:
            fh.write(json.dumps(body) + "\n")
    url = os.environ.get("WEBHOOK_URL", "")
    if url:
        try:
            urllib.request.urlopen(urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                   headers={"Content-Type": "application/json"}), timeout=5).read()
        except Exception as e:
            print(f"  webhook failed: {e}", flush=True)


def enrich(lake: str, row: dict, bedrock, use_llm: bool, usage_total: dict) -> str:
    """Report + embedding + alert for one run (runs in a worker thread)."""
    old = None
    p = run_path(lake, row["shape"], row["run_id"])
    if os.path.exists(p):
        with open(p) as fh:
            old = json.loads(fh.readline())
    vec_path = os.path.join(lake, "vectors", f"{row['shape']}_{row['run_id']:03d}.json")
    if old and old.get("report_source") == REPORT_MODEL and old.get("anomaly") == row["anomaly"] \
            and old.get("level_shift") == row["level_shift"] and os.path.exists(vec_path):
        rep = {"verdict": old["report_verdict"], "headline": old["report_headline"]}
        row.update(report_verdict=old["report_verdict"], report_headline=old["report_headline"],
                   report_text=old["report_text"], report_source=old["report_source"])
        put_row(lake, row)
    else:
        rep = None
        if use_llm:
            try:
                rep, usage = run_report(bedrock, REPORT_MODEL, row)
                row["report_source"] = REPORT_MODEL
                with _lock:
                    for k in ("inputTokens", "outputTokens"):
                        usage_total[k] += usage.get(k, 0)
            except Exception as e:
                print(f"  report model failed for {row['shape']}/{row['run_id']}, fallback: {e}", flush=True)
        if rep is None:
            rep = fallback_report(row)
            row["report_source"] = "fallback"
        row.update(report_verdict=rep["verdict"], report_headline=rep["headline"], report_text=report_text(row, rep))
        if use_llm:
            try:
                vec = embed(bedrock, EMBED_MODEL, row["report_text"])
                os.makedirs(os.path.dirname(vec_path), exist_ok=True)
                with open(vec_path, "w") as fh:
                    json.dump({"key": f"{row['shape']}/{row['run_id']:03d}", "vector": vec, "metadata": {
                        "shape": row["shape"], "run_id": row["run_id"], "speed_mps": row["speed_mps"],
                        "verdict": rep["verdict"], "text": row["report_text"]}}, fh)
            except Exception as e:
                print(f"  embedding failed for {row['shape']}/{row['run_id']}: {e}", flush=True)
        put_row(lake, row)
    if row["anomaly"] or row["level_shift"]:
        alert(lake, row)
    return rep["verdict"]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", default=os.path.join(ROOT, "data", "runs"))
    ap.add_argument("--lake", default=os.path.join(ROOT, "lake"))
    ap.add_argument("--shape", default=None, help="only this shape (all in recorded order otherwise)")
    ap.add_argument("--workers", type=int, default=4, help="parallel Bedrock calls")
    ap.add_argument("--no-llm", action="store_true", help="skip Bedrock (fallback reports, no vectors)")
    ap.add_argument("--profile", default=os.environ.get("AWS_PROFILE", "scara"))
    ap.add_argument("--region", default=os.environ.get("AWS_REGION", "eu-central-1"))
    a = ap.parse_args()

    bedrock = boto3.Session(profile_name=a.profile, region_name=a.region).client(
        "bedrock-runtime", config=Config(retries={"max_attempts": 8, "mode": "adaptive"}, max_pool_connections=16))
    if os.path.exists(os.path.join(a.lake, "alerts.jsonl")):
        os.remove(os.path.join(a.lake, "alerts.jsonl"))
    files = sorted(glob.glob(os.path.join(a.runs, "*.parquet")))
    history, futures, usage = defaultdict(list), [], {"inputTokens": 0, "outputTokens": 0}
    t0 = time.time()
    with ThreadPoolExecutor(max(1, a.workers)) as ex:
        for path in files:
            run = read_run(path)
            row = run_features(run)
            if a.shape and row["shape"] != a.shape:
                continue
            d = os.path.join(a.lake, "samples", f"shape={row['shape']}")
            os.makedirs(d, exist_ok=True)
            pq.write_table(slim_samples(run), os.path.join(d, f"run_{row['run_id']:03d}.parquet"), compression="zstd")
            row.update(evaluate(history[row["shape"]], dict(row)))  # sequential: sees all earlier runs
            history[row["shape"]].append(dict(row))
            futures.append((row["shape"], row["run_id"], ex.submit(enrich, a.lake, row, bedrock, not a.no_llm, usage)))
        n = len(futures)
        verdicts = defaultdict(int)
        for i, (shape, rid, f) in enumerate(futures, 1):
            verdicts[f.result()] += 1
            if i % 25 == 0 or i == n:
                with _lock:
                    print(f"[{i:3d}/{n}] {shape} run {rid}  {time.time() - t0:5.0f} s  {dict(verdicts)}", flush=True)
    # Nova Lite on-demand price (USD per 1M tokens, input/output); embeddings are a fraction of a cent here
    usd = usage["inputTokens"] * 0.06e-6 + usage["outputTokens"] * 0.24e-6
    print(f"\n{n} runs in {time.time() - t0:.0f} s; verdicts {dict(verdicts)}; report tokens {usage} "
          f"(~{usd:.3f} USD); lake: {a.lake}")


if __name__ == "__main__":
    main()
