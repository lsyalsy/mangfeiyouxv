#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Gazebo 树干/树冠接触探针（在 WSL Python 中运行，不连接 PX4、不 arm）。

探针是独立动态小球，从目标高度的碰撞包络外侧以 2 cm 步进低速移入；
每次 set_pose 后等待少量物理时间，并订阅 Contact 与 dynamic_pose。
只有 contact 名称中明确出现 tree_trunk/tree_canopy 才记为对应接触。

示例：
  python3 probe_tree_collisions.py --partition mango_orchard_visual_k \
      --kind canopy --output /mnt/d/.../collision_probe_canopy.json
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import time
from pathlib import Path

from gz.msgs10.boolean_pb2 import Boolean
from gz.msgs10.contacts_pb2 import Contacts
from gz.msgs10.entity_factory_pb2 import EntityFactory
from gz.msgs10.entity_pb2 import Entity
from gz.msgs10.pose_pb2 import Pose
from gz.msgs10.pose_v_pb2 import Pose_V
from gz.transport13 import Node

SOURCE = Path(__file__).resolve().parents[2]
TREES = SOURCE / "scene" / "showcase" / "sculta_orchard_trial" / "final_trees.csv"
PROFILES = {
    1: (0.672, 3.0), 2: (1.0, 3.4), 3: (0.907, 3.8),
    4: (0.817, 4.1), 5: (0.95, 4.4),
}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--partition", required=True)
    parser.add_argument("--kind", choices=("trunk", "canopy"), required=True)
    parser.add_argument("--tree-id", default="M2663")
    parser.add_argument("--output", required=True)
    parser.add_argument("--hold-s", type=float, default=0.2)
    parser.add_argument("--name-suffix", default="")
    args = parser.parse_args()

    with TREES.open(encoding="utf-8-sig", newline="") as handle:
        rows = {row["tree_id"]: row for row in csv.DictReader(handle)}
    row = rows[args.tree_id]
    x, y, base = float(row["x"]), float(row["y"]), float(row["z"])
    variant = int(row["variant"])
    sx, sz = float(row["sx"]), float(row["sz"])
    yaw = float(row["rotation_z"])
    lower, top = PROFILES[variant]
    trunk_top_local = min(2.35, lower + 0.35)
    if args.kind == "trunk":
        z = base + min(0.55, trunk_top_local * sz * 0.45)
        start_radius, final_radius = 1.05 * sx + 0.65, 0.0
        marker = "tree_trunk"
    else:
        # 高于树干顶端，且从冠层外侧接近，避免把树干顶盖当成树冠。
        z = base + max(trunk_top_local + 0.85, lower + (top - lower) * 0.43) * sz
        start_radius, final_radius = 4.35 * sx, 0.75
        marker = "tree_canopy"

    probe = f"contact_probe_{args.kind}{args.name_suffix}"
    world = "mango_orchard_live"
    node = Node()
    latest = {}
    poses = []
    contacts = []

    def on_pose(msg):
        for pose in msg.pose:
            if pose.name == probe:
                latest["position"] = [pose.position.x, pose.position.y, pose.position.z]

    def on_contacts(msg):
        for contact in msg.contact:
            names = [contact.collision1.name, contact.collision2.name]
            if not any(probe in name for name in names):
                continue
            contacts.append({
                "t": round(time.monotonic() - t0, 4),
                "collision1": names[0], "collision2": names[1],
                "positions": [[p.x, p.y, p.z] for p in contact.position],
            })

    node.subscribe(Pose_V, f"/world/{world}/dynamic_pose/info", on_pose)
    node.subscribe(Contacts, f"/world/{world}/contact", on_contacts)
    sensor_topic = (f"/world/{world}/model/{probe}/link/link/sensor/"
                    "probe_contact/contact")
    node.subscribe(Contacts, sensor_topic, on_contacts)
    time.sleep(0.5)

    cos_yaw, sin_yaw = math.cos(yaw), math.sin(yaw)

    def world_at(radial):
        # 沿树局部 +X 的世界方向接近；z 由调用方固定。
        return x + radial * cos_yaw, y + radial * sin_yaw, z

    start_x, start_y, _ = world_at(start_radius)
    sdf = f'''<?xml version="1.0"?>
<sdf version="1.9"><model name="{probe}"><pose>{start_x:.6f} {start_y:.6f} {z:.6f} 0 0 0</pose>
<link name="link"><inertial><mass>0.2</mass><inertia>
<ixx>0.001</ixx><iyy>0.001</iyy><izz>0.001</izz></inertia></inertial>
<collision name="collision"><geometry><sphere><radius>0.16</radius></sphere></geometry>
<surface><friction><ode><mu>0.2</mu><mu2>0.2</mu2></ode></friction></surface></collision>
<visual name="visual"><geometry><sphere><radius>0.16</radius></sphere></geometry>
<material><ambient>0.9 0.05 0.05 1</ambient><diffuse>1 0.1 0.05 1</diffuse></material></visual>
<sensor name="probe_contact" type="contact"><always_on>1</always_on><update_rate>100</update_rate>
<contact><collision>collision</collision></contact></sensor>
</link></model></sdf>'''
    factory = EntityFactory(sdf=sdf, name=probe)
    spawn_ok, spawn_rep = node.request(f"/world/{world}/create", factory, EntityFactory, Boolean, 8000)
    t0 = time.monotonic()
    time.sleep(0.4)

    def set_pose(radial):
        px, py, pz = world_at(radial)
        req = Pose(name=probe)
        req.position.x, req.position.y, req.position.z = px, py, pz
        req.orientation.w = 1.0
        return node.request(f"/world/{world}/set_pose", req, Pose, Boolean, 3000)

    set_pose(start_radius)
    desired_contacts = []
    steps = int(abs(start_radius - final_radius) / 0.02) + 1
    direction = -1.0 if start_radius > final_radius else 1.0
    for index in range(steps):
        radial = start_radius + direction * min(
            abs(start_radius - final_radius), index * 0.02)
        ok, rep = set_pose(radial)
        time.sleep(0.025)
        now = time.monotonic() - t0
        if "position" in latest and index % 3 == 0:
            poses.append({"t": round(now, 3), "radial_requested": round(radial, 4),
                          "xyz": list(latest["position"])})
        desired_contacts = [c for c in contacts if marker in c["collision1"] + c["collision2"]]
        if desired_contacts and index > 4:
            # 一收到明确接触就停止推进并撤回 8 cm，避免连续穿透积累弹性能。
            ok, rep = set_pose(radial + 0.08)
            time.sleep(0.08)
            break

    hold_until = time.monotonic() + args.hold_s
    while time.monotonic() < hold_until:
        time.sleep(0.05)
        if "position" in latest:
            poses.append({"t": round(time.monotonic() - t0, 3),
                          "radial_requested": final_radius, "xyz": list(latest["position"])})

    desired_contacts = [c for c in contacts if marker in c["collision1"] + c["collision2"]]
    result = {
        "kind": args.kind, "tree_id": args.tree_id,
        "tree": {"x": x, "y": y, "z": base, "variant": variant, "sx": sx,
                 "sz": sz, "rotation_z": yaw},
        "probe": probe, "probe_radius_m": 0.16,
        "method": "2cm kinematic set_pose approach with dynamic sphere and Contact subscription",
        "requested_z": z, "start_radius_m": start_radius, "final_radius_m": final_radius,
        "spawn_ok": bool(spawn_ok and spawn_rep.data),
        "desired_contact": bool(desired_contacts),
        "desired_contact_count": len(desired_contacts),
        "all_contact_count_with_probe": len(contacts),
        "desired_contacts": desired_contacts[-12:],
        "other_contacts": [c for c in contacts if c not in desired_contacts][-12:],
        "samples": poses, "final": latest.get("position"),
        "interpretation": "contact names prove a collision encounter; they do not prove obstacle avoidance",
    }
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    remove_ok = False
    try:
        entity = Entity(name=probe, type=Entity.MODEL)
        ok, rep = node.request(f"/world/{world}/remove", entity, Entity, Boolean, 3000)
        remove_ok = bool(ok and rep.data)
    except Exception as exc:  # 清理失败不改变接触证据，但必须记录。
        result["remove_error"] = str(exc)
    result["remove_ok"] = remove_ok
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in result.items()
                      if k not in ("samples", "desired_contacts", "other_contacts")},
                     ensure_ascii=False))
    raise SystemExit(0 if result["spawn_ok"] and desired_contacts else 2)


if __name__ == "__main__":
    main()
