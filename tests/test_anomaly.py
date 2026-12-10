import os

import random

from copilot.anomaly import evaluate


def session(values_by_run):
    """values_by_run: list of (speed_index, rms) in recorded order -> list of run rows."""
    return [{"run_id": i + 1, "started_at": f"2026-11-26T08:{i // 60:02d}:{i % 60:02d}", "speed_index": s,
             "tracking_rms_mm": v} for i, (s, v) in enumerate(values_by_run)]


def replay(rows):
    out, hist = [], []
    for r in rows:
        res = evaluate(hist, dict(r))
        out.append(res)
        hist.append(r)
    return out


def test_noise_only_gives_no_alarm():
    rng = random.Random(0)
    rows = session([(s, 1.8 - 0.03 * s + rng.gauss(0, 0.01)) for _ in range(10) for s in range(10)])
    res = replay(rows)
    assert not any(r["anomaly"] or r["level_shift"] for r in res)


def test_level_shift_found_once_and_regime_restarts():
    rng = random.Random(1)
    vals = []
    for rep in range(10):
        for s in range(10):
            base = 1.8 - 0.03 * s
            vals.append((s, base * (0.88 if rep >= 5 else 1.0) + rng.gauss(0, 0.01)))
    res = replay(session(vals))
    shifts = [i + 1 for i, r in enumerate(res) if r["level_shift"]]
    assert shifts == [53], shifts                       # third anomalous run after the change at run 51
    assert res[52]["regime_start_run"] == 51
    assert sum(r["anomaly"] for r in res[53:]) == 0      # the new level is not reported again


def test_too_little_history_is_not_judged():
    res = replay(session([(0, 1.8), (0, 1.8), (0, 2.5)]))
    assert res[-1]["baseline_n"] == 0 and not res[-1]["anomaly"]


def test_real_campaign_finds_only_the_pen_reseat(run_files):
    from offline_replay import replay as offline
    rows = offline(os.path.dirname(run_files[0]))
    shifts = [(r["shape"], r["run_id"], r["regime_start_run"]) for r in rows if r["level_shift"]]
    assert shifts == [("bicycle", 47, 45)]
    assert sum(r["anomaly"] for r in rows) <= 10        # at most 2 % alarms
