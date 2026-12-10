"""Anomaly check of one run against the earlier runs of the same session.

Stateless: `evaluate(history, current)` replays the session in recorded order, so the ingest Lambda
needs nothing but the earlier run rows, and the same function runs offline and in tests.

Rules (metric = tracking_rms_mm):
- Cell = same shape and speed. The baseline is the median of the earlier runs of the cell in the
  current regime (at least MIN_CELL runs); the spread is 1.4826 * MAD, with a floor of FLOOR_REL * median.
- A run is anomalous if |deviation| >= MIN_DEV_REL and |robust z| >= Z_MIN.
- SHIFT_RUNS anomalous runs in a row with the same sign are a level shift: a new regime starts at
  the first of them. Until a cell has MIN_CELL runs in the new regime, its baseline is the old median
  times the shift ratio, so the shifted level is not reported again on every following run.
"""
from __future__ import annotations

import math
from statistics import median

METRIC = "tracking_rms_mm"
MIN_CELL = 3
FLOOR_REL = 0.015
MIN_DEV_REL = 0.05
Z_MIN = 4.0
SHIFT_RUNS = 3


def _check(x: float, cell_vals: list[float], scale: float) -> dict:
    med = median(cell_vals) * scale
    mad = median(abs(v * scale - med) for v in cell_vals)
    spread = max(1.4826 * mad, FLOOR_REL * med)
    dev = (x - med) / med
    z = (x - med) / spread
    return {"baseline_rms_mm": round(med, 4), "baseline_n": len(cell_vals), "deviation_pct": round(100 * dev, 2),
            "robust_z": round(z, 2), "anomaly": abs(dev) >= MIN_DEV_REL and abs(z) >= Z_MIN}


def evaluate(history: list[dict], current: dict) -> dict:
    """history: earlier run rows of the session (any order); current: this run's features."""
    runs = sorted([h for h in history if h["started_at"] < current["started_at"]], key=lambda h: h["started_at"])
    runs.append(current)

    regime_start = 0          # index into runs
    scale = 1.0               # baseline scale for cells with too few runs in the current regime
    streak: list[int] = []    # indices of consecutive anomalous runs with the same sign
    result = None
    for i, run in enumerate(runs):
        x = run.get(METRIC)
        res = {"baseline_rms_mm": None, "baseline_n": 0, "deviation_pct": None, "robust_z": None,
               "anomaly": False, "level_shift": False}
        if x is not None and not math.isnan(x):
            cell = lambda j: runs[j]["speed_index"] == run["speed_index"] and runs[j].get(METRIC) is not None
            in_regime = [runs[j][METRIC] for j in range(regime_start, i) if cell(j)]
            before = [runs[j][METRIC] for j in range(0, regime_start) if cell(j)]
            if len(in_regime) >= MIN_CELL:
                res.update(_check(x, in_regime, 1.0))
            elif len(before) >= MIN_CELL:
                res.update(_check(x, before, scale))
            run["_base"] = res["baseline_rms_mm"]
            if res["anomaly"]:
                sign = math.copysign(1, res["deviation_pct"])
                if streak and math.copysign(1, runs[streak[-1]]["_dev"]) != sign:
                    streak = []
                run["_dev"] = res["deviation_pct"]
                streak.append(i)
                if len(streak) >= SHIFT_RUNS:
                    first = streak[0]
                    ratios = [runs[j][METRIC] / (runs[j]["_base"] or runs[j][METRIC]) for j in streak]
                    scale *= median(ratios)
                    regime_start, streak = first, []
                    res["level_shift"] = True
            else:
                streak = []
        res["regime_start_run"] = int(runs[regime_start]["run_id"])
        result = res
    for r in runs:
        r.pop("_dev", None)
        r.pop("_base", None)
    return result
