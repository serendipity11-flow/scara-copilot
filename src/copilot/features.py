"""Per-run features: the lab's own metrics from meta.json, signal statistics while drawing, path geometry."""
from __future__ import annotations

import numpy as np

from .runfile import Run

CORNER_DEG = 45.0  # a turn sharper than this between reference segments counts as a corner


def path_geometry(reference: dict) -> dict:
    """Stroke count, corner count and total turning per metre of the reference path."""
    if not reference or "x_m" not in reference:
        return {"strokes": 0, "corners": 0, "turn_rad_per_m": float("nan")}
    stroke = np.asarray(reference["stroke"])
    x, y = np.asarray(reference["x_m"], float), np.asarray(reference["y_m"], float)
    corners, turn, length = 0, 0.0, 0.0
    for s in np.unique(stroke):
        px, py = x[stroke == s], y[stroke == s]
        d = np.stack([np.diff(px), np.diff(py)], axis=1)
        seg = np.hypot(d[:, 0], d[:, 1])
        d, seg = d[seg > 1e-6], seg[seg > 1e-6]
        length += seg.sum()
        if len(d) < 2:
            continue
        ang = np.arctan2(d[:, 1], d[:, 0])
        dang = np.abs((np.diff(ang) + np.pi) % (2 * np.pi) - np.pi)
        turn += dang.sum()
        corners += int((dang > np.radians(CORNER_DEG)).sum())
    return {"strokes": int(len(np.unique(stroke))), "corners": corners,
            "turn_rad_per_m": float(turn / length) if length > 0 else float("nan")}


def _rms(a: np.ndarray) -> float:
    return float(np.sqrt(np.mean(np.square(a)))) if a.size else float("nan")


def run_features(run: Run) -> dict:
    m = run.meta
    r, metrics = m["run"], m.get("metrics", {})
    phase = np.asarray(run.table.column("phase").to_pylist())
    draw = phase == "path"

    e1 = run.col("sensor_joint1_angle_deg") - np.degrees(run.col("planner_joint1_position_rad"))
    e2 = run.col("sensor_joint2_angle_deg") - np.degrees(run.col("planner_joint2_position_rad"))
    e = np.hypot(e1, e2)[draw]
    c1, c2 = run.col("motor_joint1_limited_current_a")[draw], run.col("motor_joint2_limited_current_a")[draw]
    t1, t2 = run.col("motor_joint1_requested_torque_nm")[draw], run.col("motor_joint2_requested_torque_nm")[draw]
    p1, p2 = run.col("motor_joint1_pwm_duty")[draw], run.col("motor_joint2_pwm_duty")[draw]

    strokes = m.get("strokes") or []
    worst = max(strokes, key=lambda s: s.get("tracking_rms_mm", -1), default=None)

    f = {
        "run_id": int(r["run_id"]),
        "shape": str(r["shape"]),
        "session": str(run.table.column("session")[0].as_py()) if "session" in run.table.column_names else "",
        "started_at": str(m["started_at"]),
        "repetition": int(r["repetition"]),
        "speed_index": int(r["speed_index"]),
        "speed_mps": round(float(r["speed_mps"]), 4),
        "pen_setup": str(run.table.column("pen_setup")[0].as_py()) if "pen_setup" in run.table.column_names else "",
        "flags": ",".join(str(x) for x in (m.get("flags") or [])),
        "tracking_rms_mm": float(metrics.get("tracking_rms_mm", np.nan)),
        "tracking_max_mm": float(metrics.get("tracking_max_mm", np.nan)),
        "worst_stroke": int(worst["stroke"]) if worst else -1,
        "worst_stroke_rms_mm": float(worst["tracking_rms_mm"]) if worst else float("nan"),
        "achieved_speed_mps": float(metrics.get("achieved_speed_mps", np.nan)),
        "time_scale": float(metrics.get("time_scale", np.nan)),
        "duration_s": float(metrics.get("actual_s", np.nan)),
        "reference_length_m": float(metrics.get("reference_length_m", np.nan)),
        **path_geometry(run.reference),
        "joint_err_rms_deg": _rms(e),
        "joint_err_max_deg": float(e.max()) if e.size else float("nan"),
        "current_rms_a": _rms(np.concatenate([c1, c2])),
        "torque_peak_nm": float(np.abs(np.concatenate([t1, t2])).max()) if t1.size else float("nan"),
        "pwm_peak": float(np.abs(np.concatenate([p1, p2])).max()) if p1.size else float("nan"),
        "saturation_fraction": float(metrics.get("saturation_fraction", 0.0)),
        "telemetry_gaps": int(metrics.get("telemetry_gaps", 0)),
    }
    return {k: (round(v, 5) if isinstance(v, float) and np.isfinite(v) else (None if isinstance(v, float) else v))
            for k, v in f.items()}
