"""docs/l3-measurements.csv stays in step with config/: every named point has a row, and the column
"现在采用的值" (value in use now) is what the program really uses."""

from __future__ import annotations

import csv

from qumus_lab.config import REPO_ROOT, load_config

SHEET = REPO_ROOT / "docs" / "l3-measurements.csv"
COLUMNS = ["轮次", "编号", "位置", "格式", "现在采用的值", "来源", "这次测量值", "测量人", "日期", "怎么量", "写回哪里",
           "页面 id"]


def _rows():
    with open(SHEET, encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def _point_keys(target: str) -> list[str]:
    """'points.yaml arm_left.slot_S3 + stage_nozzle_deg' -> ['arm_left.slot_S3'];
    'points.yaml tape_gantry.apply_tape / peel_tape' -> ['tape_gantry.apply_tape', 'tape_gantry.peel_tape']."""
    if not target.startswith("points.yaml "):
        return []
    keys, dev = [], ""
    for part in target[len("points.yaml "):].split(" + ")[0].split(" / "):
        part = part.strip()
        if "." in part:
            dev = part.split(".")[0]
            keys.append(part)
        else:
            keys.append(f"{dev}.{part}")
    return keys


def _num(s: str) -> float | None:
    try:
        return float(s)
    except ValueError:
        return None


def test_columns():
    with open(SHEET, encoding="utf-8-sig", newline="") as fh:
        assert next(csv.reader(fh)) == COLUMNS


def test_ids_are_unique():
    rows = _rows()
    assert len({r["编号"] for r in rows}) == len(rows)


def test_every_named_point_has_a_row():
    points = load_config().points["points"]
    keys = {k for r in _rows() for k in _point_keys(r["写回哪里"])}
    named = {f"{dev}.{name}" for dev, pts in points.items() for name in pts}
    assert named <= keys, sorted(named - keys)
    assert keys <= named, sorted(keys - named)


def test_value_in_use_matches_the_config():
    """The sheet's "现在采用的值" is the program's value: arm xyz (+ the slot angle when the point has one),
    stage / stamp axes in the sheet's field order; '实测' in 来源 exactly when the point is source: measured."""
    points = load_config().points["points"]
    checked = 0
    for r in _rows():
        keys = _point_keys(r["写回哪里"])
        if len(keys) != 1:
            continue
        dev, _, name = keys[0].partition(".")
        pt = points[dev][name]
        fields, vals = r["格式"].split(), r["现在采用的值"].split()
        assert len(fields) == len(vals), r["编号"]
        if "xyz" in pt:
            assert [_num(v) for v in vals[:3]] == [float(v) for v in pt["xyz"]], r["编号"]
            angle = pt.get("holder_nozzle_deg", pt.get("stage_nozzle_deg"))
            if "θ" in fields and angle is not None:
                assert _num(vals[3]) == float(angle), r["编号"]
        else:
            pos = pt["pos"]
            for f, v in zip(fields, vals, strict=True):
                assert (_num(v) is None and f not in pos) or _num(v) == float(pos[f]), (r["编号"], f)
        assert ("实测" in r["来源"]) == (pt.get("source") == "measured"), r["编号"]
        checked += 1
    assert checked >= 70
