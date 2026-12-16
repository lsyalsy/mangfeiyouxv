#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""B1 只读隔离检查。禁止发布任何 ROS 话题、MAVLink 命令或控制 POST。"""
from __future__ import annotations

import argparse
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import urllib.request

import rclpy
from rclpy.node import Node
from rclpy.qos import QoSProfile, ReliabilityPolicy, DurabilityPolicy, HistoryPolicy
from px4_msgs.msg import VehicleOdometry, VehicleStatus, VehicleGlobalPosition


def run(cmd, timeout=8, cwd=None):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                           cwd=cwd, errors="replace")
        return {"cmd": cmd, "rc": p.returncode, "stdout": p.stdout[-12000:],
                "stderr": p.stderr[-4000:]}
    except Exception as exc:
        return {"cmd": cmd, "rc": None, "error": f"{type(exc).__name__}: {exc}",
                "stdout": "", "stderr": ""}


def proc_env(pid):
    try:
        return dict(item.split("=", 1) for item in
                    Path(f"/proc/{pid}/environ").read_bytes().decode(errors="replace").split("\0")
                    if "=" in item)
    except (OSError, PermissionError):
        return {}


def proc_args(pid):
    try:
        return Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace")
    except OSError:
        return ""


def read_pid_entries(run_dir):
    entries = []
    path = run_dir / "pids.tsv"
    if path.exists():
        for line in path.read_text(errors="replace").splitlines():
            if "\t" not in line:
                continue
            name, pid = line.split("\t", 1)
            if pid.isdigit():
                entries.append((name, int(pid)))
    return entries


def parse_param(result, name):
    text = (result.get("stdout", "") + result.get("stderr", "")).replace("\x1b", "")
    # px4-param 输出形如：MAV_SYS_ID: 1 或 MAV_SYS_ID [..]: 1
    match = re.search(rf"\b{re.escape(name)}\b[^\n]*?(-?\d+)\s*(?:\n|$)", text)
    value = int(match.group(1)) if match else None
    return value, text[-3000:]


def gz_pose(partition, world, model, timeout=8):
    env = dict(os.environ)
    env["GZ_PARTITION"] = partition
    try:
        p = subprocess.run(["gz", "model", "-w", world, "-m", model, "-p"],
                           capture_output=True, text=True, timeout=timeout, env=env,
                           errors="replace")
        text = p.stdout + p.stderr
        if p.returncode != 0:
            # 兼容不支持 -w 的旧 CLI；partition 已提供隔离。
            p = subprocess.run(["gz", "model", "-m", model, "-p"],
                               capture_output=True, text=True, timeout=timeout, env=env,
                               errors="replace")
            text = p.stdout + p.stderr
        triplets = []
        for line in text.splitlines():
            stripped = line.strip()
            if not (stripped.startswith("[") and stripped.endswith("]")):
                continue
            found = re.findall(r"[-+]?(?:\d+\.\d*|\.\d+|\d+)(?:[eE][-+]?\d+)?", stripped)
            if len(found) == 3:
                triplets.append([float(v) for v in found])
        numbers = triplets[0] + triplets[1] if len(triplets) >= 2 else []
        return {"ok": len(numbers) == 6 and all(math.isfinite(v) for v in numbers),
                "pose": numbers or None, "raw": text[-3000:]}
    except Exception as exc:
        return {"ok": False, "pose": None, "error": str(exc)}


class FleetSubscriber(Node):
    def __init__(self, instances):
        super().__init__("mango_orchard_b1_readonly_check")
        qos = QoSProfile(history=HistoryPolicy.KEEP_LAST, depth=20,
                         reliability=ReliabilityPolicy.BEST_EFFORT,
                         durability=DurabilityPolicy.VOLATILE)
        self.data = {}
        for inst in instances:
            i = inst["instance"]
            item = {"odom": [], "status": [], "global": []}
            self.data[i] = item
            ns = f"/px4_{i}"
            self.create_subscription(VehicleOdometry, f"{ns}/fmu/out/vehicle_odometry",
                                     lambda msg, i=i: self.on_odom(i, msg), qos)
            self.create_subscription(VehicleStatus, f"{ns}/fmu/out/vehicle_status",
                                     lambda msg, i=i: self.on_status(i, msg), qos)
            self.create_subscription(VehicleGlobalPosition, f"{ns}/fmu/out/vehicle_global_position",
                                     lambda msg, i=i: self.on_global(i, msg), qos)

    def on_odom(self, i, msg):
        p = tuple(float(v) for v in msg.position[:3])
        if len(p) == 3 and all(math.isfinite(v) for v in p):
            self.data[i]["odom"].append({"mono": time.monotonic(), "position_ned": p,
                                         "pose_frame": int(msg.pose_frame),
                                         "timestamp": int(msg.timestamp),
                                         "reset_counter": int(getattr(msg, "reset_counter", -1))})
            if len(self.data[i]["odom"]) > 150:
                self.data[i]["odom"].pop(0)

    def on_global(self, i, msg):
        lat, lon = float(msg.lat), float(msg.lon)
        if math.isfinite(lat) and math.isfinite(lon):
            self.data[i]["global"].append({"mono": time.monotonic(), "lat": lat, "lon": lon})
            if len(self.data[i]["global"]) > 10:
                self.data[i]["global"].pop(0)

    def on_status(self, i, msg):
        self.data[i]["status"].append({"mono": time.monotonic(),
                                       "system_id": int(msg.system_id),
                                       "component_id": int(msg.component_id),
                                       "arming_state": int(msg.arming_state),
                                       "nav_state": int(msg.nav_state),
                                       "failsafe": bool(msg.failsafe),
                                       "preflight_pass": bool(msg.pre_flight_checks_pass)})
        if len(self.data[i]["status"]) > 10:
            self.data[i]["status"].pop(0)


def http_status(port, token):
    try:
        req = urllib.request.Request(f"http://127.0.0.1:{port}/v1/status",
                                     headers={"X-Control-Token": token})
        with urllib.request.urlopen(req, timeout=2) as r:
            return json.load(r)
    except Exception as exc:
        return {"error": f"{type(exc).__name__}: {exc}"}


def yaw_error(a, b):
    return abs((a - b + math.pi) % (2 * math.pi) - math.pi)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run-dir", required=True)
    ap.add_argument("--duration", type=float, default=18.0)
    ap.add_argument("--preflight-timeout", type=float, default=120.0)
    ap.add_argument("--output", default="")
    ap.add_argument("--evidence", default="")
    ap.add_argument("--gz-timeout", type=float, default=8.0,
                    help="单次 Gazebo 真值查询超时；超时只记为 unavailable，不等于位置超差")
    args = ap.parse_args()
    if not 2.0 <= args.gz_timeout <= 60.0:
        ap.error("--gz-timeout 必须在 2~60 秒")
    run_dir = Path(args.run_dir).resolve()
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    planned = json.loads((run_dir / "instances.planned.json").read_text(encoding="utf-8"))["instances"]
    count = int(manifest["fleet_count"])
    instances = planned[:count]
    token_file = Path(manifest.get("token_file", "源码/platform/runtime/control_token"))
    # token 路径不写入 manifest；固定从源码树读取，避免泄露 token 内容。
    source_root = Path(__file__).resolve().parents[2]
    token = (source_root / "platform/runtime/control_token").read_text().strip()
    partition = manifest["gz_partition"]
    output = Path(args.output) if args.output else run_dir / "isolation_check.json"

    pid_entries = read_pid_entries(run_dir)
    pids = {name: pid for name, pid in pid_entries}
    process_rows = {}
    for inst in instances:
        i = inst["instance"]
        name = f"px4_{i}"
        pid = pids.get(name)
        env = proc_env(pid) if pid else {}
        args_text = proc_args(pid) if pid else ""
        rootfs = run_dir / "rootfs" / f"px4_{i}"
        logs = sorted(str(p.relative_to(run_dir)) for p in (rootfs / "log").rglob("*")
                      if p.is_file()) if (rootfs / "log").exists() else []
        ulogs = [p for p in logs if p.endswith(".ulg")]
        process_rows[i] = {
            "pid": pid, "alive": bool(pid and Path(f"/proc/{pid}").exists()),
            "pgid": os.getpgid(pid) if pid and Path(f"/proc/{pid}").exists() else None,
            "argv": args_text[:1200], "env_run_dir": env.get("MANGO_ORCHARD_RUN_DIR"),
            "env_ns": env.get("PX4_UXRCE_DDS_NS"), "env_pose": env.get("PX4_GZ_MODEL_POSE"),
            "rootfs": str(rootfs), "rootfs_parameters_bson": str(rootfs / "parameters.bson"),
            "rootfs_log_files": logs[-30:], "ulog_files": ulogs,
            "px4_log": f"logs/px4_{i}.log", "control_log": f"logs/control_{i}.log",
        }

    # 参数查询通过 PX4 daemon 的只读 param show，不发送 Arm/模式/setpoint。
    param_results = {}
    px4_param = str(Path(manifest["px4_bin"]).parent / "px4-param")
    for inst in instances:
        i = inst["instance"]
        values = {}
        raw = {}
        for name in ("MAV_SYS_ID", "UXRCE_DDS_KEY"):
            result = run([px4_param, "--instance", str(i), "show", name], timeout=6,
                         cwd=run_dir / "rootfs" / f"px4_{i}")
            value, text = parse_param(result, name)
            values[name] = value
            raw[name] = {"value": value, "rc": result["rc"], "output_tail": text}
        param_results[i] = {"values": values, "raw": raw}

    rclpy.init()
    node = FleetSubscriber(instances)
    # 等待所有机器的 EKF/home 稳定；不降低 home_stability 的任何阈值。
    preflight_deadline = time.monotonic() + max(0.0, args.preflight_timeout)
    preflight_wait = []
    while True:
        rclpy.spin_once(node, timeout_sec=0.1)
        states = [http_status(inst["control_port"], token) for inst in instances]
        ready = [d.get("odom_fresh") is True and d.get("status_fresh") is True
                 and d.get("preflight_pass") is True and d.get("home_stable") is True
                 and d.get("armed") is False for d in states]
        if all(ready) or time.monotonic() >= preflight_deadline:
            preflight_wait = states
            break
        time.sleep(1.0)
    end = time.monotonic() + max(3.0, args.duration)
    while time.monotonic() < end:
        rclpy.spin_once(node, timeout_sec=0.1)

    # 再取一次状态和 HTTP；整个检查期间无发布者创建。
    rclpy.spin_once(node, timeout_sec=0.2)
    now = time.monotonic()
    report = {
        "schema": "mango-orchard-b1-isolation-v1",
        "run_id": manifest["run_id"], "fleet_count": count,
        "started_at": time.time(), "duration_s": args.duration,
        "preflight_wait_last": [{k: d.get(k) for k in (
            "odom_fresh","status_fresh","preflight_pass","home_stable",
            "home_stable_reason","armed","error")} for d in preflight_wait],
        "readonly": True, "arm_request_sent": False, "takeoff_request_sent": False,
        "readonly_checker_publishers_created": False, "control_post_sent_by_checker": False,
        "control_auto_start": False,
        "gz_partition": partition, "ros_domain_id": manifest["ros_domain_id"],
        "world_snapshot": json.loads((run_dir / "world_snapshot.json").read_text(encoding="utf-8")),
        "layout_sha256": manifest.get("layout_sha256"),
        "instances": {}, "overall": "PASS",
    }

    poses = {}
    for inst in instances:
        i = inst["instance"]
        model = f"x500_{i}"
        poses[i] = {"model": model, **gz_pose(
            partition, manifest["world"], model, timeout=args.gz_timeout)}

    for inst in instances:
        i = inst["instance"]
        item = node.data[i]
        odom = item["odom"]
        status = item["status"][-1] if item["status"] else None
        last = odom[-1] if odom else None
        fresh_age = now - last["mono"] if last else None
        recent = [p for p in odom if now - p["mono"] <= 3.0]
        unique = []
        for sample in odom:
            p = sample["position_ned"]
            if not any(sum((a-b)**2 for a,b in zip(p,q)) < 1e-8 for q in unique):
                unique.append(p)
        proc = process_rows[i]
        params = param_results[i]["values"]
        http = http_status(inst["control_port"], token)
        pose = poses[i]
        expected_xyz = [inst["x"], inst["y"], inst["spawn_z"]]
        # Gazebo ENU 与 layout 同系；允许静止接触/落地误差，不把 NED 原点直接减。
        pose_xy_err = None
        pose_z_err = None
        pose_yaw_err = None
        global_last = item["global"][-1] if item["global"] else None
        if pose.get("pose"):
            px, py, pz, roll, pitch, yaw = pose["pose"]
            pose_xy_err = math.hypot(px-inst["x"], py-inst["y"])
            pose_z_err = pz-inst["spawn_z"]
            pose_yaw_err = yaw_error(yaw, inst["yaw_gazebo"])
        px4_log_path = run_dir / f"logs/px4_{i}.log"
        log_text = px4_log_path.read_text(errors="replace") if px4_log_path.exists() else ""
        preflight_failures = sorted(set(re.findall(r"Preflight Fail: ([^\r\n\x1b]+)", log_text)))[-12:]
        px4_udp_ports = sorted({int(v) for v in re.findall(
            r"on udp port (\d+) remote port \d+", log_text)})
        checks = {
            "process_alive": proc["alive"] and proc["env_run_dir"] == str(run_dir)
                             and f"-i {i}" in proc["argv"],
            "namespace_env": proc["env_ns"] == f"px4_{i}",
            "rootfs_isolated": Path(proc["rootfs"]).is_dir(),
            "independent_px4_log": (run_dir / proc["px4_log"]).is_file(),
            "independent_control_log": (run_dir / proc["control_log"]).is_file(),
            "ulog_present": len(proc["ulog_files"]) > 0,
            "sysid_param": params.get("MAV_SYS_ID") == i + 1,
            "uxrce_key_param": params.get("UXRCE_DDS_KEY") == i + 1,
            "ros_sysid": bool(status and status["system_id"] == i + 1),
            "arming_state_disarmed": bool(status and status["arming_state"] == 1),
            "odom_samples": len(odom) >= 20 and len(recent) >= 5,
            "odom_fresh": fresh_age is not None and fresh_age <= 1.0,
            "odom_ned": bool(last and last["pose_frame"] == 1),
            "global_position": global_last is not None,
            "gz_pose_xy": pose_xy_err is not None and pose_xy_err <= 2.0,
            "gz_pose_z": pose_z_err is not None and abs(pose_z_err) <= 1.0,
            "gz_pose_yaw": pose_yaw_err is not None and pose_yaw_err <= 0.35,
            "gz_attitude_level": bool(pose.get("pose") and abs(pose["pose"][3]) <= 0.35
                                      and abs(pose["pose"][4]) <= 0.35),
            "http_connected": http.get("connected") is True,
            "http_odom_fresh": http.get("odom_fresh") is True,
            "http_status_fresh": http.get("status_fresh") is True,
            "http_armed_false": http.get("armed") is False,
            "http_preflight_pass": http.get("preflight_pass") is True,
            "http_home_stable": http.get("home_stable") is True,
            "http_no_mission": http.get("mission_started") is False
                               and http.get("mission_active") is False,
        }
        failures = [name for name, ok in checks.items() if not ok]
        row = {
            **inst, "layout_sha256": manifest.get("layout_sha256"),
            "subscribed_topics": [f"/px4_{i}/fmu/out/vehicle_odometry",
                                  f"/px4_{i}/fmu/out/vehicle_status",
                                  f"/px4_{i}/fmu/out/vehicle_global_position"],
            "process": proc, "parameters": param_results[i],
            "expected_sysid": i+1, "expected_uxrce_key": i+1,
            "status_last": status, "status_sample_count": len(item["status"]),
            "px4_preflight_failures_log": preflight_failures,
            "px4_udp_ports_from_log": px4_udp_ports,
            "odom_sample_count": len(odom), "odom_recent_count": len(recent),
            "odom_age_s": None if fresh_age is None else round(fresh_age, 4),
            "odom_first_ned": odom[0]["position_ned"] if odom else None,
            "odom_last_ned": last["position_ned"] if last else None,
            "odom_reset_counters": sorted({s["reset_counter"] for s in odom}),
            "unique_ned_position_count": len(unique),
            "gazebo_pose": pose, "expected_gazebo_xyz": expected_xyz,
            "gazebo_pose_xy_error_m": pose_xy_err,
            "gazebo_pose_z_error_m": pose_z_err,
            "gazebo_pose_yaw_error_rad": pose_yaw_err,
            "vehicle_global_position_last": global_last,
            "http_status": {k: http.get(k) for k in (
                "connected","odom_fresh","odom_age_s","status_fresh","armed","nav_state",
                "failsafe","landed","preflight_pass","home_stable","home_stable_reason",
                "home_ned","position_ned","mission_started","mission_active","odom_seq",
                "localization_fault","error")},
            "checks": checks, "failures": failures,
            "result": "PASS" if not failures else "FAIL",
        }
        if failures:
            report["overall"] = "FAIL"
        report["instances"][str(i)] = row
        print(f"B1_INSTANCE {i} sysid={params.get('MAV_SYS_ID')} key={params.get('UXRCE_DDS_KEY')} "
              f"odom={len(odom)} fresh={checks['odom_fresh']} arming={status and status['arming_state']} "
              f"xy_err={pose_xy_err} preflight={http.get('preflight_pass')} "
              f"home={http.get('home_stable')} result={row['result']} failures={failures}", flush=True)

    # 同一次 ROS 订阅内，各 ns 的 NED 原点独立；用 GZ 实际 x/y 与期望机位核对
    # 防止“所有数据来自同一架”。再比较各 ns 最新 NED 序列不能完全相同。
    signatures = {}
    for i, row in report["instances"].items():
        p = row["odom_last_ned"]
        if p is not None:
            signatures.setdefault(tuple(round(v, 3) for v in p), []).append(i)
    duplicate_groups = [ids for ids in signatures.values() if len(ids) > 1]
    report["duplicate_odom_position_groups"] = duplicate_groups
    # 各机 EKF 原点独立，不能直接比较 NED 绝对坐标。使用同一 world 的
    # VehicleGlobalPosition 经纬度差，与 layout_v2 的 ENU 向量逐对比较。
    global_pairs = []
    for a_idx, a in enumerate(instances):
        for b in instances[a_idx+1:]:
            ra, rb = report["instances"][str(a["instance"])], report["instances"][str(b["instance"])]
            ga, gb = ra["vehicle_global_position_last"], rb["vehicle_global_position_last"]
            expected_dx = b["x"] - a["x"]  # east
            expected_dy = b["y"] - a["y"]  # north
            expected_distance = math.hypot(expected_dx, expected_dy)
            observed_dx = observed_dy = observed_distance = None
            err = None
            ok = False
            if ga and gb:
                lat0 = math.radians((ga["lat"] + gb["lat"]) / 2.0)
                observed_dy = (gb["lat"] - ga["lat"]) * 111320.0
                observed_dx = (gb["lon"] - ga["lon"]) * 111320.0 * math.cos(lat0)
                observed_distance = math.hypot(observed_dx, observed_dy)
                err = math.hypot(observed_dx - expected_dx, observed_dy - expected_dy)
                # 大范围坐标下 GPS 噪声/原点误差应远小于 3m；方向也必须一致。
                ok = err <= 3.0 and abs(observed_distance - expected_distance) <= 3.0
            pair = {"a": a["instance"], "b": b["instance"],
                    "expected_east_m": expected_dx, "expected_north_m": expected_dy,
                    "expected_distance_m": expected_distance,
                    "observed_east_m": observed_dx, "observed_north_m": observed_dy,
                    "observed_distance_m": observed_distance,
                    "vector_error_m": err, "pass": ok}
            global_pairs.append(pair)
            if not ok:
                report["overall"] = "FAIL"
                for row, other in ((ra, b["instance"]), (rb, a["instance"])):
                    label = f"global_pair_{other}"
                    if label not in row["failures"]:
                        row["failures"].append(label)
                        row["result"] = "FAIL"
    report["global_layout_pairs"] = global_pairs

    # 端口/进程组/其他 run 安全边界。
    report["pids"] = [{"name": n, "pid": p} for n, p in pid_entries]
    report["process_groups"] = {n: os.getpgid(p) if Path(f"/proc/{p}").exists() else None
                                for n, p in pid_entries}
    report["stop_scope"] = "stop only exact MANGO_ORCHARD_RUN_DIR process groups"
    # 实际端口快照：每机 MAVLink/GCS/控制端口及共用 Agent。
    port_rows = []
    for inst in instances:
        i = inst["instance"]
        for proto, port, label in (
            ("udp", 14580+i, "mavlink_offboard_local"),
            ("udp", 18570+i, "mavlink_gcs_local"),
            ("tcp", inst["control_port"], "readonly_http"),
            ("udp", int(manifest["agent_port"]), "shared_agent"),
        ):
            result = run(["ss", "-lunp" if proto == "udp" else "-ltnp"], timeout=5)
            matching = [line for line in result["stdout"].splitlines()
                        if re.search(rf"[:.]{port}\s", line)]
            port_rows.append({"instance": i, "protocol": proto, "port": port,
                              "label": label, "socket_lines": matching,
                              "observed": bool(matching)})
    report["ports"] = port_rows
    # 控制审计在只读包装器下应为空；若存在 start/arm 等记录则失败。
    audit_rows = []
    for inst in instances:
        i = inst["instance"]
        path = run_dir / "control" / f"px4_{i}" / "control_audit.jsonl"
        if path.exists():
            for line in path.read_text(errors="replace").splitlines():
                try:
                    row = json.loads(line)
                    audit_rows.append({"instance": i, **row})
                    if row.get("action") not in ("post",) or row.get("decision") == "accepted":
                        # 正常只读 GET 不写审计；任何 accepted 命令都不可接受。
                        if row.get("decision") in ("accepted", "executed"):
                            report["overall"] = "FAIL"
                except json.JSONDecodeError:
                    pass
    report["control_audit"] = audit_rows[-100:]
    report["control_command_accepted_count"] = sum(
        1 for r in audit_rows if r.get("decision") in ("accepted", "executed"))
    if report["control_command_accepted_count"]:
        report["overall"] = "FAIL"

    node.destroy_node()
    rclpy.shutdown()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if args.evidence:
        evidence = Path(args.evidence)
        evidence.parent.mkdir(parents=True, exist_ok=True)
        evidence.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"B1_ISOLATION_{report['overall']} output={output}")
    return 0 if report["overall"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
