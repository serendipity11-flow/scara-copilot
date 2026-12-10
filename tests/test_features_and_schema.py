import json
import os

import pyarrow as pa
import yaml

from copilot.features import path_geometry, run_features
from copilot.runfile import read_run, slim_samples
from copilot.schema import RUN_COLUMNS, SAMPLE_COLUMNS

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def test_open_square_has_two_corners():
    ref = {"stroke": [0] * 4, "x_m": [0, 1, 1, 0], "y_m": [0, 0, 1, 1]}
    g = path_geometry(ref)
    assert g["strokes"] == 1 and g["corners"] == 2
    assert abs(g["turn_rad_per_m"] - 3.14159 / 3) < 1e-3  # two 90-degree turns over 3 m


def test_features_of_a_real_run(run_files):
    run = read_run(run_files[0])
    f = run_features(run)
    assert set(RUN_COLUMNS) - set(f) <= {"baseline_rms_mm", "baseline_n", "deviation_pct", "robust_z", "anomaly",
                                         "level_shift", "regime_start_run", "report_verdict", "report_headline",
                                         "report_text", "report_source"}
    assert 0.5 < f["tracking_rms_mm"] < 5 and f["strokes"] > 0 and f["joint_err_rms_deg"] > 0
    json.dumps(f)  # must be JSON-serialisable (no NaN objects, no numpy types)
    t = slim_samples(run)
    assert t.column_names == list(SAMPLE_COLUMNS)
    assert t.schema.field("run_id").type == pa.int32() and t.schema.field("phase").type == pa.string()


class _Loader(yaml.SafeLoader):
    pass


for tag in ("!Ref", "!Sub", "!GetAtt", "!If", "!Not", "!Equals"):
    _Loader.add_constructor(tag, lambda loader, node: None)


def test_template_columns_match_schema():
    with open(os.path.join(ROOT, "template.yaml")) as fh:
        tpl = yaml.load(fh, Loader=_Loader)

    def cols(res):
        return {c["Name"]: c["Type"] for c in tpl["Resources"][res]["Properties"]["TableInput"]
                ["StorageDescriptor"]["Columns"]}

    assert cols("RunsTable") == RUN_COLUMNS
    assert cols("SamplesTable") == SAMPLE_COLUMNS
