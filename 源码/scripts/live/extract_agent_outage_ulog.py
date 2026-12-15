#!/usr/bin/env python3
"""从本次 PX4 ULog 提取故障归因所需的小型变化序列，不改原始日志。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(SOURCE / ".pydeps" / "win-cp312"))
from pyulog import ULog  # noqa: E402


def field(data, name, default=None):
    return data.data.get(name, [default] * len(data.data["timestamp"]))


def changes(data, fields, limit=400):
    rows = []
    previous = None
    for i, timestamp in enumerate(data.data["timestamp"]):
        row = {"t_s": round((int(timestamp) - data.data["timestamp"][0]) / 1e6, 3)}
        for name in fields:
            values = data.data.get(name)
            if values is not None and i < len(values):
                value = values[i]
                if hasattr(value, "item"):
                    value = value.item()
                row[name] = value
        signature = tuple(row.get(name) for name in fields)
        if signature != previous:
            rows.append(row)
            previous = signature
    return rows[-limit:]


def main():
    ulog_path = Path(sys.argv[1])
    out_path = Path(sys.argv[2])
    ulog = ULog(str(ulog_path))
    datasets = {d.name: d for d in ulog.data_list}
    result = {
        "ulog_source": str(ulog_path),
        "ulog_bytes": ulog_path.stat().st_size,
        "duration_s": round((ulog.last_timestamp - ulog.start_timestamp) / 1e6, 3),
        "scope": "READ_ONLY_ULOG_EXTRACTION",
    }
    if "vehicle_status" in datasets:
        result["vehicle_status_changes"] = changes(
            datasets["vehicle_status"],
            ["nav_state", "arming_state", "failsafe", "pre_flight_checks_pass"], 500)
    if "failsafe_flags" in datasets:
        names = [name for name in datasets["failsafe_flags"].data
                 if name not in {"timestamp", "timestamp_sample"}]
        result["failsafe_flag_fields"] = names
        result["failsafe_flags_changes"] = changes(datasets["failsafe_flags"], names, 200)
    if "vehicle_local_position" in datasets:
        local = datasets["vehicle_local_position"]
        fields = ["x", "y", "z", "reset_counter", "xy_reset_counter", "z_reset_counter",
                  "xy_valid", "z_valid", "estimator_type"]
        available = [name for name in fields if name in local.data]
        rows = []
        for i, timestamp in enumerate(local.data["timestamp"]):
            row = {"t_s": round((int(timestamp) - local.data["timestamp"][0]) / 1e6, 3)}
            for name in available:
                value = local.data[name][i]
                row[name] = value.item() if hasattr(value, "item") else value
            if i == 0 or i == len(local.data["timestamp"]) - 1 or (
                    i % max(1, len(local.data["timestamp"]) // 120) == 0):
                rows.append(row)
            elif any(name.endswith("reset_counter") and i > 0
                     and local.data[name][i] != local.data[name][i - 1]
                     for name in available if name.endswith("reset_counter")):
                row["reset_event"] = True
                rows.append(row)
        result["local_position_samples_and_resets"] = rows
    if "vehicle_local_position_groundtruth" in datasets:
        truth = datasets["vehicle_local_position_groundtruth"]
        result["groundtruth_final"] = {
            name: float(truth.data[name][-1])
            for name in ("x", "y", "z") if name in truth.data
        }
    if "vehicle_command" in datasets:
        commands = datasets["vehicle_command"]
        rows = []
        for i, timestamp in enumerate(commands.data["timestamp"]):
            command = int(commands.data["command"][i])
            if command in {20, 176, 400}:
                rows.append({
                    "t_s": round((int(timestamp) - commands.data["timestamp"][0]) / 1e6, 3),
                    "command": command,
                    "param1": float(commands.data["param1"][i]),
                    "param2": float(commands.data["param2"][i]),
                    "source_system": int(commands.data.get("source_system", [0])[i]),
                })
        result["flight_commands"] = rows
    if "estimator_status_flags" in datasets:
        estimator = datasets["estimator_status_flags"]
        names = [name for name in estimator.data if any(k in name for k in (
            "reset", "innovation", "gps", "yaw", "position"))][:80]
        result["estimator_flags_changes"] = changes(estimator, names, 150)
    out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str),
                        encoding="utf-8")
    print(json.dumps({key: (len(value) if isinstance(value, list) else value)
                      for key, value in result.items() if key not in {
                          "vehicle_status_changes", "failsafe_flags_changes",
                          "local_position_samples_and_resets", "estimator_flags_changes"}},
                     ensure_ascii=False, indent=2))
    print(f"OUT={out_path}")


if __name__ == "__main__":
    main()
