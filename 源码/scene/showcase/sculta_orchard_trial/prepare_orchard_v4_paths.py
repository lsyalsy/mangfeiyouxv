#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""V3 路网的仅视觉/几何平滑版本；不改布局、树位、任务或碰撞。

输入 paths_v3.json 的已审计中心线，做端点固定的 Chaikin 圆角。每条候选
平滑线重新执行树木/坡度/其他机位和穿舱检查；不通过则退回原线。输出
paths_v4.json，供网页读取。V3 mission 的 paths SHA 是历史飞行绑定，不变。
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys
import time

HERE = Path(__file__).resolve().parent
WEB = HERE / "live_web"
PUBLIC = HERE.parents[2] / "platform" / "public" / "live-orchard"
DIST = HERE.parents[2] / "platform" / "dist" / "live-orchard"
EVIDENCE = HERE.parents[2] / "results" / "orchard_live" / "evidence"
sys.path.insert(0, str(HERE))
import prepare_orchard_v2 as old  # noqa: E402
import prepare_orchard_v3_docks as v3  # noqa: E402


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def chaikin(points, iterations: int):
    result = [(float(x), float(y)) for x, y in points]
    for _ in range(iterations):
        if len(result) < 3:
            break
        nxt = [result[0]]
        for a, b in zip(result, result[1:]):
            nxt.append((0.75 * a[0] + 0.25 * b[0],
                        0.75 * a[1] + 0.25 * b[1]))
            nxt.append((0.25 * a[0] + 0.75 * b[0],
                        0.25 * a[1] + 0.75 * b[1]))
        nxt.append(result[-1])
        result = nxt
    return result


def main() -> int:
    layout = json.loads((WEB / "drone_layout_v3.json").read_text(encoding="utf-8"))
    source = json.loads((WEB / "paths_v3.json").read_text(encoding="utf-8"))
    rows = old.base.load_trees()
    terrain = old.base.ObjTerrain(old.base.MESHES / "terrain.obj")
    roads = old.base.road_segments()
    trees = old.TreeIndex(rows)
    pads = [pad for zone in layout["zones"] for pad in zone["pads"]]
    zones = {zone["id"]: zone for zone in layout["zones"]}
    original_by_name = {r["name"]: r for r in source["ribbons"]}
    output = []
    audits = []

    for original in source["ribbons"]:
        name = original["name"]
        kind = original["kind"]
        width = float(original["width_m"])
        points = [tuple(p[:2]) for p in original["points"]]
        if kind == "public_road":
            # 既有主路是历史基线，V4 不改其中心线，也不重新解释其机位关系。
            selected = ("original", points, {"pass": True, "public_road_baseline": True})
            method = "original"
            audit = selected[2]
            centerline = points
            attempts = [{"method": "original", "pass": True, "public_road_baseline": True}]
        else:
            zone_id = name.split("_", 1)[0]
            zone = zones.get(zone_id)
            same_dock = {p["id"] for p in zone["pads"]} if zone else set()
            destination = None
            audit_pads = pads
            ignored = ()
            if kind == "pad_link":
                parts = name.split("_")
                destination = f"{parts[1]}_{parts[2]}" if len(parts) >= 4 else None
                ignored = same_dock
            elif kind == "road_spur":
                ignored = same_dock
            elif kind == "pedestrian_trail":
                # 与 V3 原审计一致：步道从舱前公共空地起步，允许邻近机位；
                # 仍检查树木/坡度，并单独检查穿舱。
                audit_pads = []

            def evaluate(candidate):
                checked = old.path_polyline_clearance(
                    candidate, width, trees, terrain, audit_pads, roads,
                    destination_pad=destination, pad_radius=0.9,
                    ignored_pad_ids=ignored,
                )
                hits = v3.path_hits_dock(zone, candidate) if zone else []
                return checked, hits, bool(checked["pass"]) and not hits

            def shortcut(raw):
                """保留端点，贪心合并所有可完整复核的可视直线段。"""
                if len(raw) <= 2:
                    return raw
                result = [raw[0]]
                i = 0
                while i < len(raw) - 1:
                    farthest = i + 1
                    for j in range(len(raw) - 1, i + 1, -1):
                        _, _, valid = evaluate([raw[i], raw[j]])
                        if valid:
                            farthest = j
                            break
                    result.append(raw[farthest])
                    i = farthest
                return result

            simplified = shortcut(points) if kind in {"road_spur", "pedestrian_trail"} else points
            candidates = [("shortcut_chaikin2", chaikin(simplified, 2)),
                          ("shortcut_direct", simplified)]
            if kind == "pad_link":
                candidates = [("direct", [points[0], points[-1]]),
                              ("chaikin1", chaikin(points, 1)),
                              ("original", points)]
            elif kind in {"road_spur", "pedestrian_trail"}:
                candidates.extend([(f"chaikin{i}", chaikin(points, i)) for i in (4, 2, 1)])
                candidates.append(("original", points))

            selected = None
            attempts = []
            for candidate_method, candidate in candidates:
                checked, hits, ok = evaluate(candidate)
                attempts.append({"method": candidate_method, "pass": ok,
                                 "clearance": checked["crown_edge_clearance_m"],
                                 "slope_max": checked["slope_max"],
                                 "pad_conflicts": checked["pad_conflicts"],
                                 "dock_hits": len(hits),
                                 "point_count": len(candidate)})
                if ok:
                    selected = (candidate_method, candidate, checked)
                    break
        if selected is None:
            raise RuntimeError(f"平滑路径全部失败：{name} {attempts}")
        method, centerline, audit = selected
        mesh = old.ribbon(centerline, width, terrain, name, kind)
        mesh["visual_smoothing"] = method
        mesh["source_points_sha256"] = hashlib.sha256(
            json.dumps(points, separators=(",", ":")).encode()).hexdigest()[:16]
        output.append(mesh)
        audits.append({"name": name, "kind": kind, "method": method,
                       "attempts": attempts, **audit, "dock_body_conflicts": 0})

    paths = {**source, "schema": "orchard-v4-smoothed-path-ribbons",
             "source_schema": source["schema"],
             "smoothing": "endpoints fixed; Chaikin candidates re-audited; original fallback",
             "ribbons": output}
    text = json.dumps(paths, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    target = WEB / "paths_v4.json"
    target.write_text(text, encoding="utf-8")
    for folder in (PUBLIC, DIST):
        if folder.is_dir():
            (folder / target.name).write_text(text, encoding="utf-8")
    evidence = {
        "schema": "orchard-v4-path-smoothing-audit-v1",
        "generated_at": time.time(),
        "paths_v3_sha256": sha(WEB / "paths_v3.json"),
        "paths_v4_sha256": sha(target),
        "layout_v3_sha256": sha(WEB / "drone_layout_v3.json"),
        "layout_changed": False,
        "mission_files_changed": False,
        "tree_positions_changed": False,
        "ribbon_count": len(output),
        "all_pass": all(row["pass"] for row in audits),
        "methods": {method: sum(r["method"] == method for r in audits)
                    for method in sorted({r["method"] for r in audits})},
        "audits": audits,
        "limitation": "这是中心线几何与净空复核，不是车辆转弯动力学或人体/采摘运输仿真。",
    }
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    (EVIDENCE / "orchard_v4_path_smoothing.json").write_text(
        json.dumps(evidence, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("PATHS_V4_OK", json.dumps({k: evidence[k] for k in (
        "paths_v4_sha256", "ribbon_count", "all_pass", "methods")}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
