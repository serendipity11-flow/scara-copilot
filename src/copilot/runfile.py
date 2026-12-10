"""One run = one Parquet file: the run's 10 ms samples plus its metadata in the key `scara.run`.

`scripts/prep.py` writes these files from the SCARAB-data session files; the ingest Lambda reads them.
"""
from __future__ import annotations

import json
from dataclasses import dataclass

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from .schema import SAMPLE_COLUMNS

RUN_KEY = b"scara.run"


@dataclass
class Run:
    table: pa.Table           # raw samples, SCARAB column names
    meta: dict                # meta.json of the run
    events: list              # [[host_t_ns, event], ...]
    reference: dict           # reference waypoints, columns -> lists

    @property
    def run_id(self) -> int:
        return int(self.meta["run"]["run_id"])

    @property
    def shape(self) -> str:
        return str(self.meta["run"]["shape"])

    def col(self, name: str) -> np.ndarray:
        return self.table.column(name).to_numpy(zero_copy_only=False)


def write_run(path_or_sink, table: pa.Table, run_entry: dict) -> None:
    md = dict(table.schema.metadata or {})
    md = {k: v for k, v in md.items() if k not in (b"scara.runs", b"scara.part")}
    md[RUN_KEY] = json.dumps(run_entry).encode()
    pq.write_table(table.replace_schema_metadata(md), path_or_sink, compression="zstd")


def read_run(path_or_buffer) -> Run:
    table = pq.read_table(path_or_buffer)
    md = table.schema.metadata or {}
    if RUN_KEY not in md:
        raise ValueError("not a run file: key 'scara.run' missing in the Parquet metadata")
    entry = json.loads(md[RUN_KEY])
    return Run(table=table, meta=entry["meta"], events=entry.get("events", []),
               reference=entry.get("reference", {}))


def slim_samples(run: Run) -> pa.Table:
    """The samples table for Athena: joint angles in degrees, tracking error, currents, torques."""
    q1, q2 = run.col("sensor_joint1_angle_deg"), run.col("sensor_joint2_angle_deg")
    r1 = np.degrees(run.col("planner_joint1_position_rad"))
    r2 = np.degrees(run.col("planner_joint2_position_rad"))
    n = len(q1)
    phase = run.table.column("phase")
    if pa.types.is_dictionary(phase.type):
        phase = pc.cast(phase, pa.string())
    cols = {
        "run_id": pa.array(np.full(n, run.run_id, dtype=np.int32)),
        "speed_mps": pa.array(np.full(n, float(run.meta["run"]["speed_mps"]))),
        "t_s": pa.array(run.col("t_s").astype(float)),
        "phase": phase.combine_chunks() if hasattr(phase, "combine_chunks") else phase,
        "stroke": pa.array(run.col("stroke").astype(np.int32)),
        "pen_down": pa.array(run.col("pen_down").astype(bool)),
        "q1_deg": pa.array(q1), "q2_deg": pa.array(q2),
        "q1_ref_deg": pa.array(r1), "q2_ref_deg": pa.array(r2),
        "e1_deg": pa.array(q1 - r1), "e2_deg": pa.array(q2 - r2),
        "dq1_deg_s": pa.array(run.col("sensor_joint1_velocity_deg_s")),
        "dq2_deg_s": pa.array(run.col("sensor_joint2_velocity_deg_s")),
        "current1_a": pa.array(run.col("motor_joint1_limited_current_a")),
        "current2_a": pa.array(run.col("motor_joint2_limited_current_a")),
        "torque1_nm": pa.array(run.col("motor_joint1_requested_torque_nm")),
        "torque2_nm": pa.array(run.col("motor_joint2_requested_torque_nm")),
        "pwm1": pa.array(run.col("motor_joint1_pwm_duty")),
        "pwm2": pa.array(run.col("motor_joint2_pwm_duty")),
        "saturated": pa.array(run.col("motor_joint1_saturated") | run.col("motor_joint2_saturated")),
    }
    assert list(cols) == list(SAMPLE_COLUMNS)
    return pa.table(cols)
