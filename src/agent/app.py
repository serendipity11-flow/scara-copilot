"""Agent Lambda: answers questions about the SCARA campaign with LangChain tool calling on Bedrock.

Invoke via its function URL (IAM auth, see scripts/ask.py) with {"question": "..."}.
"""
from __future__ import annotations

import base64
import json
import logging
import os
import time

from langchain_aws import ChatBedrockConverse
from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import tool

import tools as T

log = logging.getLogger()
log.setLevel(logging.INFO)

MODEL_ID = os.environ.get("AGENT_MODEL_ID", "eu.amazon.nova-pro-v1:0")
MAX_TOOL_CALLS = int(os.environ.get("MAX_TOOL_CALLS", "5"))
PRICE_IN = float(os.environ.get("PRICE_IN_PER_MTOK", "0.8"))    # USD per 1M input tokens; set for your model
PRICE_OUT = float(os.environ.get("PRICE_OUT_PER_MTOK", "3.2"))

_ENGINE = "DuckDB SQL (local files)" if T.LOCAL_DIR else f"Athena database {T.DB}"

SYSTEM = f"""You answer questions about a measurement campaign of a 2-joint SCARA robot that draws shapes with a pen.
Campaign: 5 shapes (PI, train, rect_spiral_center, Logo_svg_white, bicycle), each drawn 100 times:
10 speeds (speed_index 0-9 = 0.02 to 0.2 m/s) x 10 repetitions, one session per shape, Nov 24-26 2026.

{_ENGINE}. Tables (partition column `shape` in both; filter on it when you can):
- runs: one row per run. run_id, session, started_at (ISO text, recorded order), repetition, speed_index,
  speed_mps, pen_setup, flags, tracking_rms_mm / tracking_max_mm (pen-tip error from the encoders, mm),
  worst_stroke, worst_stroke_rms_mm, achieved_speed_mps, time_scale, duration_s, reference_length_m, strokes,
  corners, turn_rad_per_m, joint_err_rms_deg, joint_err_max_deg, current_rms_a, torque_peak_nm, pwm_peak,
  saturation_fraction, telemetry_gaps, baseline_rms_mm (median of earlier runs, same shape and speed),
  baseline_n, deviation_pct, robust_z, anomaly, level_shift, regime_start_run, report_verdict,
  report_headline, report_text.
- samples: one row per 10 ms sample. run_id, speed_mps, t_s, phase ('path' = drawing; also approach,
  pen_down_settle, path_settle, pen_up, pre, post), stroke, pen_down, q1_deg, q2_deg, q1_ref_deg, q2_ref_deg,
  e1_deg, e2_deg (joint tracking error), dq1_deg_s, dq2_deg_s, current1_a, current2_a, torque1_nm,
  torque2_nm, pwm1, pwm2, saturated. Always filter samples on shape AND run_id.

Example queries:
SELECT speed_mps, avg(tracking_rms_mm) AS rms FROM runs WHERE shape='bicycle' GROUP BY speed_mps ORDER BY speed_mps
SELECT run_id, started_at, deviation_pct, report_headline FROM runs WHERE anomaly OR level_shift ORDER BY started_at
SELECT t_s, e1_deg, e2_deg FROM samples WHERE shape='train' AND run_id=12 AND phase='path' ORDER BY t_s

A level shift is declared a few runs after a change; regime_start_run is the run where the change started,
so report that run as the start. Plot against run_id (not started_at) for trends over the session.
Rules: use the tools for every number; never guess. Cite run ids. Prefer one good query over many.
Use plot when a trend or a signal is asked for, and give its URL in the answer. At most {MAX_TOOL_CALLS} tool calls.
Answer in a few sentences with the key numbers and units."""

_plots: list[str] = []


@tool
def sql(query: str) -> str:
    """Run one read-only Athena SQL query (SELECT or WITH) on the tables runs and samples. Returns columns and rows (max 100)."""
    try:
        return T.as_text(T.run_sql(query))
    except Exception as e:
        return T.as_text({"error": str(e)})


@tool
def search(text: str, shape: str = "") -> str:
    """Find run reports similar to a description, e.g. 'stroke with a large error at slow speed'. Optional shape filter."""
    try:
        return T.as_text(T.search_reports(text, shape or None))
    except Exception as e:
        return T.as_text({"error": str(e)})


@tool
def plot(query: str, x: str, y: str, group: str = "", kind: str = "line", title: str = "") -> str:
    """Plot the result of a read-only SQL query: column x against column y, one series per value of column group (optional). kind: line or scatter. Returns a URL to the PNG."""
    try:
        res = T.make_plot(query, x, y, group or None, kind, title)
        _plots.append(res["url"])
        return T.as_text(res)
    except Exception as e:
        return T.as_text({"error": str(e)})


TOOLS = {t.name: t for t in (sql, search, plot)}


def answer(question: str) -> dict:
    _plots.clear()
    llm = ChatBedrockConverse(model=MODEL_ID, temperature=0, max_tokens=1500).bind_tools(list(TOOLS.values()))
    msgs = [SystemMessage(SYSTEM), HumanMessage(question)]
    calls, tin, tout, t0 = [], 0, 0, time.time()
    while True:
        ai = llm.invoke(msgs)
        msgs.append(ai)
        u = ai.usage_metadata or {}
        tin, tout = tin + u.get("input_tokens", 0), tout + u.get("output_tokens", 0)
        if not ai.tool_calls:
            break
        for tc in ai.tool_calls:
            if len(calls) >= MAX_TOOL_CALLS:
                out = T.as_text({"error": "tool call limit reached; answer with what you have"})
            elif tc["name"] not in TOOLS:
                out = T.as_text({"error": f"unknown tool {tc['name']}"})
            else:
                out = TOOLS[tc["name"]].invoke(tc["args"])
            calls.append({"tool": tc["name"], "args": tc["args"], "result_preview": out[:300]})
            msgs.append(ToolMessage(content=out, tool_call_id=tc["id"]))
        if len(calls) > MAX_TOOL_CALLS + 2:  # hard stop if the model ignores the limit
            break
    text = ai.content if isinstance(ai.content, str) else " ".join(
        b.get("text", "") for b in ai.content if isinstance(b, dict))
    cost = (tin * PRICE_IN + tout * PRICE_OUT) / 1e6
    res = {"answer": text.strip(), "plots": list(_plots), "tool_calls": calls,
           "usage": {"input_tokens": tin, "output_tokens": tout, "usd_estimate": round(cost, 5),
                     "seconds": round(time.time() - t0, 1), "model": MODEL_ID}}
    log.info(json.dumps({"question": question, "tools": [c["tool"] for c in calls], "usage": res["usage"]}))
    return res


def handler(event, context):
    body = event
    if "body" in event:  # function URL
        raw = event.get("body") or "{}"
        if event.get("isBase64Encoded"):
            raw = base64.b64decode(raw).decode()
        body = json.loads(raw)
    q = (body.get("question") or "").strip()
    if not q:
        return {"statusCode": 400, "body": json.dumps({"error": "send {\"question\": \"...\"}"})}
    if len(q) > 1000:
        return {"statusCode": 400, "body": json.dumps({"error": "question too long"})}
    res = answer(q)
    return {"statusCode": 200, "headers": {"Content-Type": "application/json"}, "body": json.dumps(res)}
