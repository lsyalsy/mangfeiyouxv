#!/usr/bin/env python3
"""为 bench_recorder summary 补充本轮场景与运行时证据路径。

不修改 RTF、状态、样本数等实测字段；只追加 tier_context/runtime_evidence，
并把 summary/CSV 复制到本轮 *_files 目录，便于单点交接。
"""
from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--summary", type=Path, required=True)
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--world", required=True)
    parser.add_argument("--trees", type=int, required=True)
    parser.add_argument("--spawn", required=True)
    parser.add_argument("--note", default="")
    args = parser.parse_args()

    summary_path = args.summary.resolve()
    run_dir = args.run_dir.resolve()
    data = json.loads(summary_path.read_text(encoding="utf-8"))
    data.setdefault("runtime_evidence", {})
    for name in (
        "environment.txt", "world.sha256", "preflight.log",
        "gz_console.log", "px4_console.log", "recorder_console.log",
    ):
        if (run_dir / name).is_file():
            data["runtime_evidence"][name] = name
    data["runtime_evidence"]["run_directory"] = run_dir.name
    if args.note:
        data["runtime_evidence"]["driver_note"] = args.note
    data["tier_context"] = {
        "trees": args.trees,
        "world": args.world,
        "world_name": Path(args.world).stem,
        "spawn_gz_enu_m": args.spawn,
        "spawn_coordinate_frame": "GAZEBO_ENU_XYZ_NOT_PX4_NED",
        "headless_server_only": True,
        "vehicle_armed": None,
        "arming_state_evidence": "NOT_DIRECTLY_OBSERVED; fresh PX4, no offboard/arm node or arm command launched by benchmark driver",
        "arm_requests_sent_by_driver": False,
        "flight": False,
        "camera": False,
        "wind": False,
        "deposition": False,
        "events": False,
        "site_status": "PUBLIC_DEM_SITE_UNCONFIRMED",
        "scope": (
            "STATIC_NO_ARM_COMMAND_HEADLESS_SITL; "
            "NOT_FLIGHT_OR_FULL_MISSION_PERFORMANCE"
        ),
    }
    summary_path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8", newline="\n",
    )
    shutil.copy2(summary_path, run_dir / summary_path.name)
    csv_path = summary_path.with_name(summary_path.name.replace("_summary.json", ".csv"))
    if csv_path.is_file():
        shutil.copy2(csv_path, run_dir / csv_path.name)
    print(f"bench metadata finalized: {summary_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
