"""Bedrock calls of the ingest step: the structured run report (Converse + tool schema) and embeddings."""
from __future__ import annotations

import json

REPORT_TOOL = {
    "toolSpec": {
        "name": "run_report",
        "description": "Report on one SCARA drawing run for the engineers.",
        "inputSchema": {"json": {
            "type": "object",
            "properties": {
                "verdict": {"type": "string", "enum": ["normal", "watch", "anomalous"],
                            "description": "anomalous only if the anomaly check flagged the run"},
                "headline": {"type": "string", "description": "one line, at most 120 characters, with the key number"},
                "evidence": {"type": "array", "items": {"type": "string"},
                             "description": "2-4 facts taken from the numbers given, each with its value and unit"},
            },
            "required": ["verdict", "headline", "evidence"],
        }},
    }
}

SYSTEM = (
    "You write short reports on runs of a 2-joint SCARA robot that draws shapes with a pen. "
    "Use only the numbers you are given; never invent values. Tracking RMS is the pen-tip error in mm "
    "measured by the robot's encoders. The baseline is the median of earlier runs with the same shape and speed. "
    "verdict: 'anomalous' only if anomaly or level_shift is true; 'watch' if |deviation_pct| >= 3 or the run "
    "has flags or saturation; otherwise 'normal'. Call the tool run_report exactly once."
)

REPORT_KEYS = ["run_id", "shape", "speed_mps", "repetition", "pen_setup", "flags", "tracking_rms_mm",
               "tracking_max_mm", "worst_stroke", "worst_stroke_rms_mm", "achieved_speed_mps", "time_scale",
               "current_rms_a", "torque_peak_nm", "saturation_fraction", "telemetry_gaps", "baseline_rms_mm",
               "baseline_n", "deviation_pct", "robust_z", "anomaly", "level_shift", "regime_start_run"]


def fallback_report(row: dict) -> dict:
    """Deterministic report used when Bedrock is not reachable, so the pipeline never stops."""
    if row.get("anomaly") or row.get("level_shift"):
        verdict = "anomalous"
    elif abs(row.get("deviation_pct") or 0) >= 3 or row.get("flags") or (row.get("saturation_fraction") or 0) > 0:
        verdict = "watch"
    else:
        verdict = "normal"
    dev = row.get("deviation_pct")
    head = (f"{row['shape']} run {row['run_id']} at {row['speed_mps']:.3f} m/s: tracking RMS "
            f"{row['tracking_rms_mm']:.2f} mm" + (f" ({dev:+.1f} % vs baseline)" if dev is not None else ""))
    ev = [f"worst stroke {row['worst_stroke']}: {row['worst_stroke_rms_mm']} mm",
          f"current RMS {row['current_rms_a']} A"]
    if row.get("level_shift"):
        ev.insert(0, f"level shift: new regime since run {row['regime_start_run']}")
    return {"verdict": verdict, "headline": head[:120], "evidence": ev}


def run_report(bedrock, model_id: str, row: dict) -> tuple[dict, dict]:
    """Returns (report, usage). Raises on Bedrock errors; the caller falls back."""
    facts = {k: row.get(k) for k in REPORT_KEYS}
    resp = bedrock.converse(
        modelId=model_id,
        system=[{"text": SYSTEM}],
        messages=[{"role": "user", "content": [{"text": "Run data:\n" + json.dumps(facts)}]}],
        toolConfig={"tools": [REPORT_TOOL], "toolChoice": {"tool": {"name": "run_report"}}},
        inferenceConfig={"maxTokens": 400, "temperature": 0},
    )
    for block in resp["output"]["message"]["content"]:
        if "toolUse" in block:
            rep = block["toolUse"]["input"]
            if isinstance(rep, str):
                rep = json.loads(rep)
            if rep.get("verdict") not in ("normal", "watch", "anomalous"):
                raise ValueError(f"bad verdict {rep.get('verdict')!r}")
            rep["headline"] = str(rep.get("headline", ""))[:120]
            rep["evidence"] = [str(e) for e in rep.get("evidence", [])][:4]
            return rep, resp.get("usage", {})
    raise ValueError("model returned no tool call")


def report_text(row: dict, rep: dict) -> str:
    return f"{rep['headline']}. " + " ".join(f"{e}." for e in rep["evidence"])


def embed(bedrock, model_id: str, text: str, dims: int = 1024) -> list[float]:
    resp = bedrock.invoke_model(modelId=model_id, body=json.dumps({"inputText": text, "dimensions": dims,
                                                                   "normalize": True}))
    return json.loads(resp["body"].read())["embedding"]
