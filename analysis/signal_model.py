"""Offline analysis: how does tracking error depend on speed and path geometry? Can a model predict it
for a shape it has never seen?

    python scripts/offline_replay.py --csv data/runs_offline.csv
    python analysis/signal_model.py --csv data/runs_offline.csv --out figures

Leave-one-shape-out: train on 4 shapes, predict the 5th. Compared with a speed-only baseline
(mean RMS per speed over the training shapes). Bicycle runs after the pen reseat (run >= 45) are left
out, because they belong to a different hardware state.
"""
from __future__ import annotations

import argparse
import json
import os

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from sklearn.ensemble import GradientBoostingRegressor  # noqa: E402

FEATURES = ["speed_mps", "corners_per_m", "turn_rad_per_m", "strokes", "reference_length_m"]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", default=os.path.join("data", "runs_offline.csv"))
    ap.add_argument("--out", default="figures")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)

    df = pd.read_csv(a.csv)
    df["corners_per_m"] = df["corners"] / df["reference_length_m"]
    clean = df[~((df["shape"] == "bicycle") & (df["run_id"] >= 45))].copy()

    rows = []
    for held in sorted(clean["shape"].unique()):
        tr, te = clean[clean["shape"] != held], clean[clean["shape"] == held]
        base = tr.groupby("speed_index")["tracking_rms_mm"].mean()
        pred_base = te["speed_index"].map(base)
        gbr = GradientBoostingRegressor(n_estimators=300, max_depth=2, learning_rate=0.05, subsample=0.8,
                                        random_state=0).fit(tr[FEATURES], tr["tracking_rms_mm"])
        pred = gbr.predict(te[FEATURES])
        y = te["tracking_rms_mm"].to_numpy()
        rows.append({"held_out": held, "n": len(te),
                     "mae_speed_only_mm": float(np.mean(np.abs(y - pred_base))),
                     "mae_model_mm": float(np.mean(np.abs(y - pred))),
                     "spearman_model": float(pd.Series(pred).corr(pd.Series(y), method="spearman"))})
    res = pd.DataFrame(rows)
    print(res.round(3).to_string(index=False))
    summary = {"per_shape": rows, "mean_mae_speed_only_mm": res["mae_speed_only_mm"].mean(),
               "mean_mae_model_mm": res["mae_model_mm"].mean()}
    with open(os.path.join(a.out, "signal_model.json"), "w") as fh:
        json.dump(summary, fh, indent=1)
    print(f"mean MAE: speed-only {summary['mean_mae_speed_only_mm']:.3f} mm, "
          f"model {summary['mean_mae_model_mm']:.3f} mm")

    # Figure 1: tracking RMS vs speed per shape (median and range over repetitions)
    fig, ax = plt.subplots(figsize=(7, 4), dpi=150)
    for shape, g in clean.groupby("shape"):
        s = g.groupby("speed_mps")["tracking_rms_mm"]
        ax.plot(s.median().index, s.median().values, marker="o", ms=3, label=shape)
        ax.fill_between(s.min().index, s.min().values, s.max().values, alpha=0.15)
    ax.set_xscale("log")
    ax.set_xlabel("commanded speed (m/s)")
    ax.set_ylabel("tracking RMS (mm)")
    ax.set_title("Tracking error falls with speed for every shape")
    ax.grid(alpha=0.3, which="both")
    ax.legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(os.path.join(a.out, "rms_vs_speed.png"))

    # Figure 2: the bicycle session in recorded order, with the detected level shift
    b = df[df["shape"] == "bicycle"].sort_values("started_at")
    fig, ax = plt.subplots(figsize=(7, 3.2), dpi=150)
    rel = b["tracking_rms_mm"] / b.groupby("speed_index")["tracking_rms_mm"].transform(
        lambda v: v[b.loc[v.index, "run_id"] < 45].median())
    ax.plot(b["run_id"], 100 * (rel - 1), marker="o", ms=3, lw=0.8, color="#555")
    flagged = b[b["anomaly"] | b["level_shift"]]
    ax.scatter(flagged["run_id"], 100 * (rel[flagged.index] - 1), color="#c0392b", zorder=3,
               label="flagged by the ingest check")
    ax.axvline(44.5, color="#c0392b", ls="--", lw=1)
    ax.text(46, 1.0, "pen reseated after run 44", color="#c0392b", fontsize=8)
    ax.set_xlabel("bicycle run (recorded order)")
    ax.set_ylabel("RMS vs. same-speed median\nof runs 1-44 (%)")
    ax.grid(alpha=0.3)
    ax.legend(fontsize=8, loc="lower left")
    fig.tight_layout()
    fig.savefig(os.path.join(a.out, "bicycle_session.png"))
    print(f"figures written to {a.out}")


if __name__ == "__main__":
    main()
