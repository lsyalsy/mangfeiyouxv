#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""在 Blender 后台只读重开最终场景，核对 CSV 树位；由 blender --background --python 执行。"""
import csv
import importlib.util
import json
import sys
from pathlib import Path

SOURCE = Path(r"d:\ExperimentTRAE\芒飞有序\源码") if sys.platform == "win32" else Path("/mnt/d/ExperimentTRAE/芒飞有序/源码")
SCENE = SOURCE / "scene" / "showcase" / "sculta_orchard_trial"
spec = importlib.util.spec_from_file_location("export_live_orchard", SCENE / "export_live_orchard.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
rows = module.collect_trees()
with (SCENE / "final_trees.csv").open(encoding="utf-8-sig", newline="") as handle:
    expected = {row["tree_id"]: row for row in csv.DictReader(handle)}
actual = {row["tree_id"]: row for row in rows}
errors = []
for tree_id, row in actual.items():
    old = expected.get(tree_id)
    if old is None:
        errors.append(f"missing_csv:{tree_id}")
        continue
    for key in ("x", "y", "z"):
        if abs(float(old[key]) - row[key]) > 1e-6:
            errors.append(f"position:{tree_id}:{key}")
    if abs(float(old["scale_multiplier"]) - 2.0) > 1e-6:
        errors.append(f"scale:{tree_id}")
if set(expected) != set(actual):
    errors.append("tree_id_set_mismatch")
report = {
    "blender_reopen_readonly": True,
    "tree_count": len(rows),
    "unique_ids": len(actual),
    "all_scale_2": all(abs(row["scale_multiplier"] - 2.0) <= 1e-6 for row in rows),
    "csv_position_errors": errors[:20],
    "error_count": len(errors),
}
out = SOURCE / "results" / "orchard_live" / "evidence" / "blender_reopen_tree_check.json"
out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
print("BLENDER_TREE_RECHECK", json.dumps({k: v for k, v in report.items() if k != "csv_position_errors"}, ensure_ascii=False))
if errors:
    raise SystemExit(1)
