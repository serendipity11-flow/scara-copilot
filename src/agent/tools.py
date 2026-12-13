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
# Local mode (no S3/Athena/S3 Vectors): a folder with runs/, samples/, vectors/, plots/ written by
# scripts/local_ingest.py. SQL runs in DuckDB; only the Bedrock calls go to AWS.
LOCAL_DIR = os.environ.get("COPILOT_LOCAL_DIR", "")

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


_DUCK_TYPES = {"int": "INTEGER", "double": "DOUBLE", "string": "VARCHAR", "boolean": "BOOLEAN"}


def _local_sql(q: str) -> dict:
    import duckdb
    from copilot.schema import RUN_COLUMNS

    root = LOCAL_DIR.replace("\\", "/")
    con = duckdb.connect()
    cols = "{" + ", ".join(f"'{k}': '{_DUCK_TYPES[v]}'" for k, v in RUN_COLUMNS.items()) + "}"
    con.execute(f"CREATE VIEW runs AS SELECT * FROM read_json('{root}/runs/shape=*/*.json', "
                f"columns={cols}, hive_partitioning=true, format='newline_delimited')")
    con.execute(f"CREATE VIEW samples AS SELECT * FROM read_parquet('{root}/samples/shape=*/*.parquet', "
                f"hive_partitioning=true)")
    cur = con.execute(q)
    names = [d[0] for d in cur.description]
    rows = cur.fetchmany(MAX_ROWS + 1)

    def txt(v):  # same shape as Athena results: strings, booleans lower case
        if v is None:
            return None
        if isinstance(v, bool):
            return str(v).lower()
        return str(v)

    return {"columns": names, "rows": [[txt(v) for v in r] for r in rows[:MAX_ROWS]],
            "truncated": len(rows) > MAX_ROWS, "mb_scanned": 0.0}


def run_sql(sql: str, athena=None, timeout_s: float = 60) -> dict:
    q = check_sql(sql)
    if LOCAL_DIR and athena is None:
        return _local_sql(q)
    athena = athena or boto3.client("athena")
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


def _local_search(query: str, shape: str | None, top_k: int, bedrock) -> list[dict]:
    import glob

    import numpy as np
    from copilot.llm import embed

    items = []
    for p in glob.glob(os.path.join(LOCAL_DIR, "vectors", "*.json")):
        with open(p) as fh:
            items.append(json.load(fh))
    if shape:
        items = [i for i in items if i["metadata"]["shape"] == shape]
    if not items:
        return [{"error": "no run reports indexed yet"}]
    q = np.asarray(embed(bedrock or boto3.client("bedrock-runtime"), EMBED_MODEL, query), dtype=np.float32)
    m = np.asarray([i["vector"] for i in items], dtype=np.float32)
    dist = 1.0 - m @ q / (np.linalg.norm(m, axis=1) * np.linalg.norm(q) + 1e-12)  # cosine, like the index
    order = np.argsort(dist)[: max(1, min(int(top_k), 20))]
    return [{"run": items[i]["key"], "distance": round(float(dist[i]), 4), **items[i]["metadata"]} for i in order]


def search_reports(query: str, shape: str | None = None, top_k: int = 5, bedrock=None, s3v=None) -> list[dict]:
    if LOCAL_DIR and s3v is None:
        return _local_search(query, shape, top_k, bedrock)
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
    if LOCAL_DIR and s3 is None:
        out_dir = os.path.join(LOCAL_DIR, "plots")
        os.makedirs(out_dir, exist_ok=True)
        path = os.path.abspath(os.path.join(out_dir, f"{time.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}.png"))
        fig.savefig(path)
        plt.close(fig)
        return {"url": path, "points": sum(len(v[0]) for v in series.values()), "series": list(series)}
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
