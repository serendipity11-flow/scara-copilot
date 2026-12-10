"""Ingest Lambda against a mocked S3/SNS (moto). Bedrock is stubbed to fail, so the fallback report is used."""
import importlib
import io
import json
import os
import sys

import pyarrow.parquet as pq
import pytest

moto = pytest.importorskip("moto")
BUCKET = "scara-copilot-test"


@pytest.fixture
def ingest(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "eu-central-1")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "test")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "test")
    monkeypatch.setenv("DATA_BUCKET", BUCKET)
    monkeypatch.setenv("VECTOR_BUCKET", "")
    with moto.mock_aws():
        import boto3
        boto3.client("s3").create_bucket(Bucket=BUCKET, CreateBucketConfiguration={
            "LocationConstraint": "eu-central-1"})
        topic = boto3.client("sns").create_topic(Name="alerts")["TopicArn"]
        monkeypatch.setenv("ALERT_TOPIC_ARN", topic)
        sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src", "ingest"))
        app = importlib.reload(importlib.import_module("app"))

        class NoBedrock:
            def converse(self, **kw):
                raise RuntimeError("no bedrock in tests")

        monkeypatch.setattr(app, "bedrock", NoBedrock())
        yield app, boto3.client("s3")
        sys.path.pop(0)


def test_ingest_writes_rows_samples_and_alerts(ingest, run_files, monkeypatch):
    app, s3 = ingest
    bicycle = [f for f in run_files if "_bicycle_r" in f][:47]
    alerts = []
    monkeypatch.setattr(app, "notify", lambda row: alerts.append((row["run_id"], row["level_shift"])))
    for f in bicycle:
        key = "raw/" + os.path.basename(f)
        s3.upload_file(f, BUCKET, key)
        app.handler({"Records": [{"s3": {"bucket": {"name": BUCKET}, "object": {"key": key}}}]}, None)

    row = json.loads(s3.get_object(Bucket=BUCKET, Key="runs/shape=bicycle/run_045.json")["Body"].read())
    assert row["anomaly"] is True and row["report_source"] == "fallback" and row["report_verdict"] == "anomalous"
    assert alerts == [(45, False), (46, False), (47, True)]

    t = pq.read_table(io.BytesIO(s3.get_object(Bucket=BUCKET, Key="samples/shape=bicycle/run_001.parquet")
                                 ["Body"].read()))
    assert t.num_rows > 1000 and "e1_deg" in t.column_names
