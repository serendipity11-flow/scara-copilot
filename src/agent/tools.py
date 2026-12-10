"""Agent tools: read-only Athena SQL, similarity search over run reports, plots to S3."""
from __future__ import annotations

import json
import os
import re
import time
import uuid

import boto3

DB = os.environ.get("GLUE_DATABASE", "scara_copilot")
WORKGROUP = os.environ.get("ATHENA_WORKGROUP", "scara-copilot")
BUCKET = os.environ.get("DATA_BUCKET", "")
VECTOR_BUCKET = os.environ.get("VECTOR_BUCKET", "")
VECTOR_INDEX = os.environ.get("VECTOR_INDEX", "run-reports")
EMBED_MODEL = os.environ.get("EMBED_MODEL_ID", "amazon.titan-embed-text-v2:0")
MAX_ROWS = 100

_FORBIDDEN = re.compile(r"\b(insert|update|delete|merge|drop|create|alter|grant|revoke|unload|msck|vacuum|"
                        r"optimize|call|prepare|execute|deallocate|use)\b", re.I)


class SqlRejected(ValueError):
    pass


def check_sql(sql: str) -> str:
    """Allow exactly one SELECT/WITH statement. The Glue/IAM permissions are read-only as well."""
    s = re.sub(r"--[^\n]*", " ", sql)
    s = re.sub(r"/\*.*?\*/", " ", s, flags=re.S).strip().rstrip(";").strip()
    if ";" in s:
        raise SqlRejected("only one statement is allowed")
    if not re.match(r"^(select|with)\b", s, re.I):
        raise SqlRejected("only SELECT or WITH queries are allowed")
    if _FORBIDDEN.search(s):
        raise SqlRejected(f"forbidden keyword: {_FORBIDDEN.search(s).group(0)}")
    return s


def run_sql(sql: str, athena=None, timeout_s: float = 60) -> dict:
    athena = athena or boto3.client("athena")
    q = check_sql(sql)
    qid = athena.start_query_execution(QueryString=q, WorkGroup=WORKGROUP,
                                       QueryExecutionContext={"Database": DB})["QueryExecutionId"]
    t0, delay = time.time(), 0.3
    while True:
        st = athena.get_query_execution(QueryExecutionId=qid)["QueryExecution"]
        state = st["Status"]["State"]
        if state == "SUCCEEDED":
            break
        if state in ("FAILED", "CANCELLED"):
            raise RuntimeError(st["Status"].get("StateChangeReason", state))
        if time.time() - t0 > timeout_s:
            athena.stop_query_execution(QueryExecutionId=qid)
            raise TimeoutError("query took longer than 60 s")
        time.sleep(delay)
        delay = min(delay * 1.5, 2.0)
    rows, cols = [], None
    for page in athena.get_paginator("get_query_results").paginate(QueryExecutionId=qid):
        if cols is None:
            cols = [c["Name"] for c in page["ResultSet"]["ResultSetMetadata"]["ColumnInfo"]]
        for r in page["ResultSet"]["Rows"]:
            rows.append([d.get("VarCharValue") for d in r["Data"]])
        if len(rows) > MAX_ROWS + 1:
            break
    if rows and rows[0] == cols:
        rows = rows[1:]
    scanned = st.get("Statistics", {}).get("DataScannedInBytes", 0)
    return {"columns": cols or [], "rows": rows[:MAX_ROWS], "truncated": len(rows) > MAX_ROWS,
            "mb_scanned": round(scanned / 1e6, 2)}


def search_reports(query: str, shape: str | None = None, top_k: int = 5, bedrock=None, s3v=None) -> list[dict]:
    if not VECTOR_BUCKET:
        return [{"error": "vector search is not enabled in this deployment"}]
    bedrock = bedrock or boto3.client("bedrock-runtime")
    s3v = s3v or boto3.client("s3vectors")
    from copilot.llm import embed
    vec = embed(bedrock, EMBED_MODEL, query)
    kw = dict(vectorBucketName=VECTOR_BUCKET, indexName=VECTOR_INDEX, queryVector={"float32": vec},
              topK=max(1, min(int(top_k), 20)), returnMetadata=True, returnDistance=True)
    if shape:
        kw["filter"] = {"shape": shape}
    res = s3v.query_vectors(**kw)
    return [{"run": v["key"], "distance": round(v.get("distance", 0), 4), **v.get("metadata", {})}
            for v in res.get("vectors", [])]


def make_plot(sql: str, x: str, y: str, group: str | None = None, kind: str = "line",
              title: str = "", athena=None, s3=None) -> dict:
    os.environ.setdefault("MPLCONFIGDIR", "/tmp/mpl")
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    res = run_sql(sql, athena=athena)
    cols = res["columns"]
    for c in [x, y] + ([group] if group else []):
        if c not in cols:
            raise ValueError(f"column {c!r} is not in the query result {cols}")
    ix, iy = cols.index(x), cols.index(y)
    ig = cols.index(group) if group else None
    series: dict[str, tuple[list, list]] = {}
    for r in res["rows"]:
        if r[ix] is None or r[iy] is None:
            continue
        g = r[ig] if ig is not None else y
        xs, ys = series.setdefault(str(g), ([], []))
        try:
            xs.append(float(r[ix]))
        except ValueError:
            xs.append(r[ix])
        ys.append(float(r[iy]))
    fig, ax = plt.subplots(figsize=(7, 4), dpi=120)
    for g, (xs, ys) in series.items():
        if kind == "scatter":
            ax.scatter(xs, ys, s=14, label=g)
        else:
            order = sorted(range(len(xs)), key=lambda i: xs[i])
            ax.plot([xs[i] for i in order], [ys[i] for i in order], marker="o", ms=3, label=g)
    ax.set_xlabel(x)
    ax.set_ylabel(y)
    ax.set_title(title or f"{y} vs {x}")
    ax.grid(alpha=0.3)
    if len(series) > 1:
        ax.legend(fontsize=8)
    fig.tight_layout()
    path = f"/tmp/{uuid.uuid4().hex}.png"
    fig.savefig(path)
    plt.close(fig)
    s3 = s3 or boto3.client("s3")
    key = f"plots/{time.strftime('%Y%m%d')}/{os.path.basename(path)}"
    s3.upload_file(path, BUCKET, key, ExtraArgs={"ContentType": "image/png"})
    url = s3.generate_presigned_url("get_object", Params={"Bucket": BUCKET, "Key": key}, ExpiresIn=3600)
    return {"url": url, "points": sum(len(v[0]) for v in series.values()), "series": list(series)}


def as_text(obj) -> str:
    return json.dumps(obj, default=str)[:12000]
