"""Ingest Lambda: S3 upload of one run file -> samples Parquet, run row, anomaly check, report, vector, alert.

Trigger: s3://<DATA_BUCKET>/raw/<name>.parquet (written by scripts/replay.py).
"""
from __future__ import annotations

import io
import json
import logging
import os
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

import boto3
import pyarrow.parquet as pq

from copilot.anomaly import evaluate
from copilot.features import run_features
from copilot.llm import embed, fallback_report, report_text, run_report
from copilot.runfile import read_run, slim_samples
from copilot.schema import RUN_COLUMNS

log = logging.getLogger()
log.setLevel(logging.INFO)

BUCKET = os.environ["DATA_BUCKET"]
REPORT_MODEL = os.environ.get("REPORT_MODEL_ID", "eu.amazon.nova-lite-v1:0")
EMBED_MODEL = os.environ.get("EMBED_MODEL_ID", "amazon.titan-embed-text-v2:0")
VECTOR_BUCKET = os.environ.get("VECTOR_BUCKET", "")
VECTOR_INDEX = os.environ.get("VECTOR_INDEX", "run-reports")
TOPIC_ARN = os.environ.get("ALERT_TOPIC_ARN", "")
WEBHOOK_URL = os.environ.get("WEBHOOK_URL", "")

s3 = boto3.client("s3")
bedrock = boto3.client("bedrock-runtime")
sns = boto3.client("sns")
s3v = boto3.client("s3vectors") if VECTOR_BUCKET else None


def run_key(shape: str, run_id: int) -> str:
    return f"runs/shape={shape}/run_{run_id:03d}.json"


def load_history(shape: str) -> list[dict]:
    keys = []
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=BUCKET, Prefix=f"runs/shape={shape}/"):
        keys += [o["Key"] for o in page.get("Contents", []) if o["Key"].endswith(".json")]

    def get(k):
        return json.loads(s3.get_object(Bucket=BUCKET, Key=k)["Body"].read())

    with ThreadPoolExecutor(16) as ex:
        return list(ex.map(get, keys))


def put_row(row: dict) -> None:
    out = {k: row.get(k) for k in RUN_COLUMNS}
    s3.put_object(Bucket=BUCKET, Key=run_key(row["shape"], row["run_id"]),
                  Body=(json.dumps(out) + "\n").encode(), ContentType="application/json")


def notify(row: dict) -> None:
    kind = "Level shift" if row["level_shift"] else "Anomaly"
    subject = f"[SCARA] {kind}: {row['shape']} run {row['run_id']}"[:100]
    body = {"kind": kind.lower().replace(" ", "_"), **{k: row.get(k) for k in (
        "shape", "run_id", "speed_mps", "tracking_rms_mm", "baseline_rms_mm", "deviation_pct", "robust_z",
        "regime_start_run", "report_headline", "report_text")}}
    if TOPIC_ARN:
        sns.publish(TopicArn=TOPIC_ARN, Subject=subject, Message=json.dumps(body, indent=1))
    if WEBHOOK_URL:
        req = urllib.request.Request(WEBHOOK_URL, data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"}, method="POST")
        try:
            urllib.request.urlopen(req, timeout=5).read()
        except Exception as e:  # a down webhook must not fail the ingest
            log.warning("webhook failed: %s", e)


def process(bucket: str, key: str) -> dict:
    obj = s3.get_object(Bucket=bucket, Key=key)["Body"].read()
    run = read_run(io.BytesIO(obj))
    row = run_features(run)

    buf = io.BytesIO()
    pq.write_table(slim_samples(run), buf, compression="zstd")
    s3.put_object(Bucket=BUCKET, Key=f"samples/shape={row['shape']}/run_{row['run_id']:03d}.parquet",
                  Body=buf.getvalue())

    history = [h for h in load_history(row["shape"]) if h["run_id"] != row["run_id"]]
    row.update(evaluate(history, dict(row)))
    row.update(report_verdict=None, report_headline=None, report_text=None, report_source=None)
    put_row(row)  # early, so the next run's anomaly check already sees this run

    usage = {}
    try:
        rep, usage = run_report(bedrock, REPORT_MODEL, row)
        row["report_source"] = REPORT_MODEL
    except Exception as e:
        log.warning("report model failed, using fallback: %s", e)
        rep = fallback_report(row)
        row["report_source"] = "fallback"
    row.update(report_verdict=rep["verdict"], report_headline=rep["headline"], report_text=report_text(row, rep))

    if s3v is not None:
        try:
            vec = embed(bedrock, EMBED_MODEL, row["report_text"])
            s3v.put_vectors(vectorBucketName=VECTOR_BUCKET, indexName=VECTOR_INDEX, vectors=[{
                "key": f"{row['shape']}/{row['run_id']:03d}",
                "data": {"float32": vec},
                "metadata": {"shape": row["shape"], "run_id": row["run_id"], "speed_mps": row["speed_mps"],
                             "verdict": rep["verdict"], "text": row["report_text"]},
            }])
        except Exception as e:
            log.warning("vector upsert failed: %s", e)

    put_row(row)
    if row["anomaly"] or row["level_shift"]:
        notify(row)
    log.info(json.dumps({"run": f"{row['shape']}/{row['run_id']}", "verdict": rep["verdict"],
                         "anomaly": row["anomaly"], "level_shift": row["level_shift"], "usage": usage}))
    return {"shape": row["shape"], "run_id": row["run_id"], "verdict": rep["verdict"]}


def handler(event, context):
    out = []
    for rec in event.get("Records", []):
        b = rec["s3"]["bucket"]["name"]
        k = urllib.parse.unquote_plus(rec["s3"]["object"]["key"])
        out.append(process(b, k))
    return out
