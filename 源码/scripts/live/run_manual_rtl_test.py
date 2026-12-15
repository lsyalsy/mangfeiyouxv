#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""第二轮 SITL：起飞并进入首个航点后，由操作员显式请求 RTL。"""
import json
import os
from pathlib import Path
import sys
import time

PLATFORM = Path(__file__).resolve().parents[2] / "platform"
sys.path.insert(0, str(PLATFORM))
import live_control
from run_sitl_mission import request

# 独立日志文件，避免 import 主任务脚本时执行 main（其有 __main__ 保护）。
run = live_control.status()
if not run.get("connected") or run.get("armed") is not False or run.get("mission_started"):
    raise SystemExit(f"需要全新 disarmed SITL 网关：{run}")
run_id = run["run_id"]
out = live_control.RESULTS_DIR / run_id / "manual_rtl_driver.json"
record = {"run_id": run_id, "result": "RUNNING", "started_at": time.time(), "states": []}

def save():
    out.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")

start = {
    "frame": "home_relative_ned", "takeoff_altitude_m": 5,
    "geofence_radius_m": 40, "max_altitude_m": 20,
    "waypoints": [
        {"name": "manual_rtl_point", "x": 8, "y": 0, "relative_z": 5, "hold_s": 5},
        {"name": "unused_point", "x": 8, "y": 8, "relative_z": 5, "hold_s": 5},
    ],
}
result = request("start", f"manual-{run_id}-start", **start)
record["start"] = result
save()
rtl_sent = False
deadline = time.monotonic() + 180
while time.monotonic() < deadline:
    status = live_control.status()
    state = status.get("mission_state")
    if not record["states"] or record["states"][-1].get("state") != state:
        record["states"].append({"t": time.time(), "state": state,
                                 "armed": status.get("armed"),
                                 "nav_state": status.get("nav_state"),
                                 "position_ned": status.get("position_ned")})
        save()
        print(state, status.get("armed"), status.get("nav_state"), flush=True)
    if state == "FAILED":
        record["result"] = "FAILED"; save(); raise SystemExit(4)
    if state == "COMPLETE" and status.get("landed") and status.get("armed") is False:
        record["result"] = "COMPLETE"; record["completed_at"] = time.time()
        record["final_status"] = status; save()
        print("MANUAL_RTL_COMPLETE landed=true armed=false")
        raise SystemExit(0)
    if not rtl_sent and state in {"NAVIGATE", "HOLD"}:
        delay = float(os.environ.get("MANUAL_RTL_DELAY_S", "0"))
        if "navigate_since" not in record:
            record["navigate_since"] = time.time()
            save()
        if time.time() - record["navigate_since"] < delay:
            time.sleep(0.4)
            continue
        result = request("rtl", f"manual-{run_id}-rtl")
        record["rtl"] = result; record["rtl_at"] = time.time(); rtl_sent = True
        save(); print("RTL_REQUESTED", result, flush=True)
    time.sleep(0.4)
record["result"] = "TIMEOUT"; save()
raise SystemExit(5)
