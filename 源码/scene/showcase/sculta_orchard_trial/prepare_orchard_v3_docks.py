#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""V3：用户双舱充电仓 + 8 个独立 PX4/M300 托盘机位。

不覆盖 V1/V2 布局、不移动树位、不修改公共道路中心线。V3 仅在原 V2
作业区附近重新安置 4 个舱体；Z1 的 UAV_01 保持历史 home，确保旧单机
任务的场景原点与起飞点不变。
"""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
import shutil
import sys

HERE = Path(__file__).resolve().parent
WEB = HERE / "live_web"
PUBLIC = HERE.parents[2] / "platform" / "public" / "live-orchard"
DIST = HERE.parents[2] / "platform" / "dist" / "live-orchard"
EVIDENCE = HERE.parents[2] / "results" / "orchard_live" / "evidence"
SOURCE = HERE.parents[3]
sys.path.insert(0, str(HERE))
import prepare_orchard_v2 as old  # noqa: E402

LAYOUT_V2 = WEB / "drone_layout_v2.json"
LAYOUT_V3 = WEB / "drone_layout_v3.json"
PATHS_V3 = WEB / "paths_v3.json"
ASSET_NAME = "mangfei_dual_dock_open.glb"
DRONE_ASSET_NAME = "m300_animated.glb"
# Blender 资产在第 150 帧的实测局部坐标（Blender Z-up，舱门朝 -Y）。
DOCK = {
    "asset": "mangfei_dual_dock_open_optimized.glb",
    "unmerged_asset": ASSET_NAME,
    "sha256": None,
    "size_m": [3.46, 2.10, 2.37],
    "bay_count": 2,
    "bay_ids": ["A", "B"],
    "bay_center_local_xy": {"A": [-0.807414, -1.2435], "B": [0.802586, -1.2435]},
    "tray_root_z": 0.50,
    "tray_support_top_z": 0.6235,
    "aircraft_origin_offset_z": 0.235,
    "tray_clearance_half_width": 0.78,
    "tray_clearance_half_length": 0.82,
    "body_half_size_xy": [1.73, 1.05],
    "source_frame": 150,
    "state": "DOORS_OPEN_TRAYS_EXTENDED_VISUAL; charge/dry sequence not connected to PX4",
    "charging_implemented": False,
    "battery_swap_implemented": False,
}


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def transform(cx, cy, yaw, lx, ly):
    c, s = math.cos(yaw), math.sin(yaw)
    return cx + c * lx - s * ly, cy + s * lx + c * ly


def dock_yaw(zone):
    """舱门/托盘朝道路方向；局部 -Y 为正面。"""
    bx, by = zone["base"]
    ax, ay = zone["anchor"]
    return math.atan2(ax - bx, -(ay - by))


def choose_center(zone, trees, terrain):
    """在原区中心附近网格搜索；Z1 由 UAV_01=历史 home 单独反推。"""
    old_bx, old_by = zone["base"]
    preferred_yaw = dock_yaw(zone)
    if zone["id"] == "Z1":
        home = old.base.HOME
        yaw = preferred_yaw
        lx, ly = DOCK["bay_center_local_xy"]["A"]
        cx = home["x"] - (math.cos(yaw) * lx - math.sin(yaw) * ly)
        cy = home["y"] - (math.sin(yaw) * lx + math.cos(yaw) * ly)
        return cx, cy, yaw

    candidates = []
    for radius in range(0, 11):
        for dx in range(-radius, radius + 1):
            for dy in range(-radius, radius + 1):
                if max(abs(dx), abs(dy)) != radius:
                    continue
                cx, cy = old_bx + dx, old_by + dy
                for dyaw in (0.0, -0.22, 0.22):
                    yaw = preferred_yaw + dyaw
                    trays = [transform(cx, cy, yaw, *DOCK["bay_center_local_xy"][bay])
                             for bay in ("A", "B")]
                    corners = [transform(cx, cy, yaw, sx * 1.73, sy * 1.05)
                               for sx in (-1, 1) for sy in (-1, 1)]
                    try:
                        tray_clear = [trees.pad_clearance(x, y) for x, y in trays]
                        body_clear = [trees.pad_clearance(x, y) for x, y in corners]
                        slopes = [old.slope_at(terrain, x, y) for x, y in corners + trays]
                        heights = [terrain.height_at(x, y) for x, y in corners]
                        if any(h is None for h in heights):
                            continue
                        if max(slopes) > 0.22 or max(heights) - min(heights) > 0.85:
                            continue
                        min_tray = min(item["crown_surface_m"] for item in tray_clear)
                        min_body = min(item["crown_surface_m"] for item in body_clear)
                        # 托盘上允许飞机/人员作业，保留比旧圆形坪更严格的树冠余量；
                        # 仓体只要求不与树干相交，不能把树冠表面净距当作不存在。
                        if min_tray < 1.65 or min_body < 0.15:
                            continue
                        shift = math.hypot(dx, dy) + abs(dyaw) * 2.0
                        score = (min(min_tray - 1.65, min_body - 0.15) * 0.35
                                 - shift * 0.08 - max(slopes) * 0.5)
                        candidates.append((score, cx, cy, yaw, tray_clear, body_clear))
                    except RuntimeError:
                        continue
    if not candidates:
        raise RuntimeError(f'{zone["id"]} 附近找不到满足双舱净空/坡度的位置')
    best = max(candidates, key=lambda row: row[0])
    _, cx, cy, yaw, tray_clear, body_clear = best
    return cx, cy, yaw


def point_in_dock(zone, x, y, *, margin=0.0) -> bool:
    """局部舱体/后设备区矩形；正面托盘伸出区允许专用入口。"""
    lx, ly = inverse_transform(zone["base"][0], zone["base"][1], zone["yaw"], x, y)
    return abs(lx) < 1.73 + margin and -1.05 - margin < ly < 1.05 + margin


def inverse_transform(cx, cy, yaw, x, y):
    dx, dy = x - cx, y - cy
    c, s = math.cos(yaw), math.sin(yaw)
    return c * dx + s * dy, -s * dx + c * dy


def path_hits_dock(zone, points, *, margin=0.08):
    hits = []
    for a, b in zip(points, points[1:]):
        length = math.hypot(b[0] - a[0], b[1] - a[1])
        count = max(1, math.ceil(length / 0.20))
        for index in range(count + 1):
            t = index / count
            x = a[0] + (b[0] - a[0]) * t
            y = a[1] + (b[1] - a[1]) * t
            if point_in_dock(zone, x, y, margin=margin):
                hits.append([round(x, 4), round(y, 4)])
                break
    return hits


def main() -> int:
    if not LAYOUT_V2.is_file():
        raise SystemExit("缺少 V2 布局；拒绝凭空重排")
    source = json.loads(LAYOUT_V2.read_text(encoding="utf-8"))
    rows = old.base.load_trees()
    terrain = old.base.ObjTerrain(old.base.MESHES / "terrain.obj")
    roads = old.base.road_segments()
    trees = old.TreeIndex(rows)
    dock_asset = PUBLIC / DOCK["asset"]
    if not dock_asset.is_file():
        raise SystemExit(f"缺少用户双舱派生资产：{dock_asset}")
    DOCK["sha256"] = sha256(dock_asset)
    drone_asset = PUBLIC / DRONE_ASSET_NAME
    if drone_asset.is_file():
        DOCK["drone_asset"] = DRONE_ASSET_NAME
        DOCK["drone_asset_sha256"] = sha256(drone_asset)

    zones = []
    pads = []
    for zone_v2 in source["zones"]:
        cx, cy, yaw = choose_center(zone_v2, trees, terrain)
        # 道路锚点优先沿用 V2；若新舱中心到旧 anchor 不可达，路由会报错而不是穿树。
        anchor = list(zone_v2["anchor"])
        zone = {
            "id": zone_v2["id"], "sector": zone_v2["sector"],
            "base": [cx, cy], "anchor": anchor, "yaw": yaw,
            "dock": {**DOCK, "id": f'{zone_v2["id"]}_DUAL_DOCK',
                     "x": cx, "y": cy, "yaw": yaw},
            "station": {"type": "user_dual_autonomous_dock", "planned": False,
                        "visual_asset": DOCK["asset"], "installed_visual": True,
                        "charging": False, "battery_swap": False,
                        "note": "已接入用户舱体展示；充电/干燥/换电流程未接入控制"},
            "pads": [],
        }
        for index, bay in enumerate(("A", "B")):
            pad_number = (len(pads) + 1)
            pad_id = f"UAV_{pad_number:02d}"
            lx, ly = DOCK["bay_center_local_xy"][bay]
            x, y = transform(cx, cy, yaw, lx, ly)
            clearance = trees.pad_clearance(x, y)
            terrain_z = terrain.height_at(x, y)
            support_top = DOCK["tray_support_top_z"]
            # 以舱体附近最高地形确定基座；舱内托盘高度在局部坐标中固定。
            body_heights = [terrain.height_at(*transform(cx, cy, yaw, sx * 1.73, sy * 1.05))
                            for sx in (-1, 1) for sy in (-1, 1)]
            foundation_top = max(h for h in body_heights if h is not None) + 0.10
            old_pad = next(p for z in source["zones"] if z["id"] == zone["id"]
                           for p in z["pads"] if p["id"] == pad_id)
            pad = {
                "id": pad_id, "bay": bay, "zone_id": zone["id"],
                "legacy_v2_xy": [old_pad["x"], old_pad["y"]],
                "dock_id": zone["dock"]["id"],
                "x": x, "y": y, "yaw": yaw,
                "terrain_z": terrain_z,
                "pad_top_z": support_top,
                "world_support_top_z": foundation_top + support_top,
                "dock_foundation_top_z": foundation_top,
                "foundation_height_m": max(0.32, foundation_top - min(body_heights) + 0.22),
                "local_offset_xy": [lx, ly],
                "nearest_tree_m": clearance["trunk_center_m"],
                "nearest_tree_id": clearance["tree_id"],
                "crown_clearance": clearance,
                "slope": old.slope_at(terrain, x, y),
                "spawn_z": foundation_top + support_top + DOCK["aircraft_origin_offset_z"],
                "support": "extended_tray_with_static_collision_TO_EXPORT",
                "clearance_policy": "tray crown surface >=1.65m; body corners >=0.15m; no tree relocation",
            }
            zone["pads"].append(pad)
            pads.append(pad)
        zones.append(zone)

    # 路由：主路 anchor -> 两托盘前方的公共汇流点 -> A/B 入口与株间步道。
    # 舱门/托盘正面朝向 anchor（局部 -Y），不得从舱后穿舱接路。
    ribbons = []
    path_audits = []
    for zone in zones:
        bx, by = zone["base"]
        anchor = zone["anchor"]
        yaw = zone["yaw"]
        front_hub = transform(bx, by, yaw, 0, -2.55)
        same_dock = {pad["id"] for pad in zone["pads"]}
        spur = old.route_access(anchor, front_hub, trees, terrain, roads,
                                width=2.4, all_pads=pads, search_radius=30,
                                pad_radius=0.9, ignored_pad_ids=same_dock)
        spur_mesh = old.ribbon(spur, 2.4, terrain, f'{zone["id"]}_road_spur', "road_spur")
        ribbons.append(spur_mesh)
        path_audits.append({"name": spur_mesh["name"], "kind": "road_spur",
                            **old.path_polyline_clearance(
                                spur, 2.4, trees, terrain, pads, roads,
                                pad_radius=0.9, ignored_pad_ids=same_dock)})
        zone["spur_end"] = list(front_hub)
        zone["road_hub"] = list(front_hub)
        for pad in zone["pads"]:
            # 公共汇流点到本机托盘前方的短支路，不穿越舱体或另一机位。
            front = transform(pad["x"], pad["y"], yaw, 0, -0.95)
            start = front_hub
            points = old.route_access(start, front, trees, terrain, roads,
                                      width=1.8, all_pads=pads,
                                      destination_pad=pad["id"], search_radius=22,
                                      pad_radius=0.9, ignored_pad_ids=same_dock)
            link = old.ribbon(points, 1.8, terrain,
                              f'{zone["id"]}_{pad["id"]}_link', "pad_link")
            ribbons.append(link)
            path_audits.append({"name": link["name"], "kind": "pad_link",
                                **old.path_polyline_clearance(
                                    points, 1.8, trees, terrain, pads, roads, pad["id"],
                                    pad_radius=0.9, ignored_pad_ids=same_dock)})
            pad["road_front_xy"] = list(front)
        # 株间步道从两托盘前的公共空地向林区延伸；沿用 V2 步道作为可达性参考，
        # 若新舱位到旧步道不可达则重新贪心选线。
        # 从舱前汇流点绕到舱侧与舱后，再进入株间；左右两侧都试，
        # 不允许为了缩短路径直接穿过舱体。
        trail_candidates = []
        for side in (-1, 1):
            for side_x in (2.35, 2.85):
                side_front = transform(bx, by, yaw, side * side_x, -2.55)
                side_rear = transform(bx, by, yaw, side * side_x, 1.75)
                rear = transform(bx, by, yaw, 0, 1.75)
                lead = [front_hub, side_front, side_rear, rear]
                lead_audit = old.path_polyline_clearance(
                    lead, 1.35, trees, terrain, [], roads)
                if not lead_audit["pass"] or path_hits_dock(zone, lead):
                    continue
                extension = old.plan_trail({"id": zone["id"], "base": rear,
                                            "anchor": anchor}, trees, terrain, [])
                if len(extension) < 2:
                    continue
                candidate = lead + extension[1:]
                audit = old.path_polyline_clearance(
                    candidate, 1.35, trees, terrain, [], roads)
                if audit["pass"] and not path_hits_dock(zone, candidate):
                    trail_candidates.append((len(candidate), side, side_x, candidate, audit))
        if not trail_candidates:
            raise RuntimeError(f'{zone["id"]} 未找到绕舱且不穿树的株间步道')
        _, trail_side, trail_side_x, trail, trail_audit = min(
            trail_candidates, key=lambda row: row[0])
        walking = old.ribbon(trail, 1.35, terrain, f'{zone["id"]}_pedestrian_trail',
                             "pedestrian_trail")
        ribbons.append(walking)
        path_audits.append({"name": walking["name"], "kind": "pedestrian_trail",
                            **trail_audit, "dock_side": trail_side,
                            "dock_side_x_m": trail_side_x,
                            "dock_body_conflicts": 0})
        zone["pedestrian_trail"] = trail

    # 既有主路贴地视觉覆盖层保持 4 条。
    manifest = json.loads((WEB / "manifest.json").read_text(encoding="utf-8"))
    for road in manifest.get("roads", []):
        points = [(float(p[0]), float(p[1])) for p in road.get("centerline", [])]
        if len(points) < 2:
            continue
        mesh = old.ribbon(points, float(road.get("width_m", 5.0)), terrain,
                          f'PUBLIC_{road["name"]}', "public_road")
        ribbons.append(mesh)

    failed = [row for row in path_audits if not row["pass"]]
    if failed:
        raise RuntimeError("V3 道路净空失败：" + json.dumps(failed, ensure_ascii=False)[:4000])
    dock_body_conflicts = []
    for zone in zones:
        for ribbon in ribbons:
            if not ribbon["name"].startswith(zone["id"] + "_"):
                continue
            if ribbon["kind"] not in {"road_spur", "pad_link", "pedestrian_trail"}:
                continue
            hits = path_hits_dock(zone, ribbon["points"])
            if hits:
                dock_body_conflicts.append({"name": ribbon["name"], "hits": hits[:10]})
    if dock_body_conflicts:
        raise RuntimeError("V3 道路/步道穿舱体：" + json.dumps(dock_body_conflicts, ensure_ascii=False))

    drones = []
    for pad in pads:
        index = int(pad["id"].rsplit("_", 1)[1]) - 1
        drones.append({
            # drone_id 是跨布局/审计/控制的稳定身份；V3 只更新其机位与视觉。
            "id": f"uav_v2_{index+1:02d}",
            "layout_visual_id": f"uav_v3_{index+1:02d}",
            "role": "px4_sitl_target", "dynamic": True,
            "primary": index == 0, "target_px4": True,
            "px4_instance": index, "zone_id": pad["zone_id"], "pad_id": pad["id"],
            "dock_id": pad["dock_id"], "bay": pad["bay"],
            "x": pad["x"], "y": pad["y"], "z": pad["spawn_z"],
            "ground_z": pad["terrain_z"], "pad_top_z": pad["pad_top_z"],
            "world_support_top_z": pad["world_support_top_z"],
            "yaw_gazebo": pad["yaw"], "scale": 1.0,
            "visual_model": DRONE_ASSET_NAME,
            "animation": "4 rotor clips driven by frontend; PX4 pose drives root",
        })
    layout = {
        "schema": "mango-drone-layout-v3-docks",
        "phase": "USER_DUAL_DOCK_8_PX4_TARGETS",
        "count": 8, "dynamic_count": 8, "display_count": 0, "target_px4_count": 8,
        "home": source["home"],
        "coordinate_frame": source["coordinate_frame"],
        "zones": zones, "drones": drones,
        "dock_asset": DOCK,
        "dynamic_count_semantics": "8 target PX4 identities; online status comes from fleet API, not this static flag",
        "clearance_policy": {
            **source["clearance_policy"],
            "v3_tray_crown_surface_min_m": 1.65,
            "v3_body_crown_surface_min_m": 0.15,
            "note": "旧 pad_radius 2.35 不再直接套用于双舱；按舱体/托盘局部几何检查",
        },
        "historical_layouts": {
            "v1": "drone_layout.json preserved",
            "v2": "drone_layout_v2.json preserved for B1 evidence",
        },
        "charging_note": "充电/干燥/换电仅有用户模型与流程预览，未接入 PX4/平台控制，不能声称自动充电已实现。",
    }
    paths = {"schema": "orchard-v3-path-ribbons", "home": source["home"],
             "coordinate_frame": "same as v2", "ribbons": ribbons}
    for name, payload in ((LAYOUT_V3.name, layout), (PATHS_V3.name, paths)):
        text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        for target in (WEB / name, PUBLIC / name):
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
        if DIST.is_dir():
            (DIST / name).write_text(text, encoding="utf-8")

    evidence = {
        "schema": "orchard-v3-dock-infrastructure-v1",
        "generated_at": __import__("time").time(),
        "layout_v2_sha256": sha256(LAYOUT_V2),
        "layout_v3_sha256": sha256(LAYOUT_V3),
        "paths_v3_sha256": sha256(PATHS_V3),
        "dock_asset_sha256": DOCK["sha256"],
        "zone_count": len(zones), "dock_count": len(zones), "pad_count": len(pads),
        "drones": drones, "zones": zones, "path_count": len(ribbons),
        "maintenance_and_interface_plan": {
            "status": "PLANNED_NOT_BUILT_NOT_CONNECTED",
            "center_maintenance_reserved": ["Z1"],
            "power_data_interface_reserved": ["Z2", "Z3", "Z4"],
            "built_or_controlled": [],
            "zones": [{"zone_id": source_zone["id"], **source_zone["station"],
                       "implemented": False} for source_zone in source["zones"]],
            "note": "双舱是已接入的用户视觉资产；为保持失败架次的 V3 布局/任务 SHA，"
                    "本规划只写入证据，不回写 V3 布局，也不表示已建设。",
        },
        "path_audits": path_audits,
        "old_mission_sha256": sha256(HERE / "orchard_mission.json"),
        "v2_mission_sha256": sha256(HERE / "orchard_mission_v2.json"),
        "limitations": [
            "托盘/舱体碰撞尚未导出与实测，不能起飞",
            "充电/干燥/换电未接入控制",
            "V3 机位尚未进行 PX4 home/preflight 验证",
            "旧 V2 B1 证据不随 V3 坐标自动迁移",
        ],
    }
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    (EVIDENCE / "orchard_v3_dock_infrastructure.json").write_text(
        json.dumps(evidence, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8")
    print("ORCHARD_V3_OK", json.dumps({"zones": len(zones), "docks": len(zones),
                                       "pads": len(pads), "paths": len(ribbons),
                                       "layout_sha256": evidence["layout_v3_sha256"]},
                                      ensure_ascii=False))
    for zone in zones:
        print("DOCK", zone["id"], "center", [round(v, 3) for v in zone["base"]],
              "yaw", round(zone["yaw"], 4),
              "pads", [(p["id"], round(p["x"], 3), round(p["y"], 3),
                        round(p["crown_clearance"]["crown_surface_m"], 3),
                        round(p["world_support_top_z"], 3)) for p in zone["pads"]])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
