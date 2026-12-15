#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把用户下载的 GLB 串行转换为贴图已打包的 BLEND，不修改原始资产。

批次模式用 Anaconda Python 运行；worker/verify 模式由 Blender 内置 Python 执行。
"""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time

BLENDER = Path(r"D:\SoftWare\Blender Foundation\Blender 4.5\blender.exe")
DEFAULT_SOURCE = Path(r"d:\ExperimentTRAE\芒飞有序\3D资源")
DEFAULT_OUTPUT = Path(r"d:\ExperimentTRAE\芒飞有序\3D资源\Blend")
BELOW_NORMAL_PRIORITY_CLASS = 0x00004000


def available_ram_mb() -> float:
    class MemoryStatus(ctypes.Structure):
        _fields_ = [
            ("length", ctypes.c_ulong),
            ("memory_load", ctypes.c_ulong),
            ("total_phys", ctypes.c_ulonglong),
            ("avail_phys", ctypes.c_ulonglong),
            ("total_page", ctypes.c_ulonglong),
            ("avail_page", ctypes.c_ulonglong),
            ("total_virtual", ctypes.c_ulonglong),
            ("avail_virtual", ctypes.c_ulonglong),
            ("avail_extended", ctypes.c_ulonglong),
        ]

    status = MemoryStatus()
    status.length = ctypes.sizeof(MemoryStatus)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status))
    return status.avail_phys / 1048576.0


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def worker(args) -> int:
    import bpy
    from mathutils import Vector

    source = args.input.resolve()
    destination = args.output.resolve()
    print(f"WORKER_SOURCE {source}", flush=True)
    print(f"WORKER_RAM_FREE_MB {available_ram_mb():.0f}", flush=True)
    if available_ram_mb() < 500:
        print("WORKER_ABORT_LOW_MEMORY", flush=True)
        return 2

    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=str(source))
    bpy.context.view_layer.update()

    mesh_objects = [obj for obj in bpy.data.objects if obj.type == "MESH"]
    if not mesh_objects:
        raise RuntimeError("导入后没有网格对象")

    bpy.ops.object.select_all(action="DESELECT")
    points = []
    for obj in mesh_objects:
        for corner in obj.bound_box:
            points.append(obj.matrix_world @ Vector(corner))
    low = Vector(tuple(min(point[i] for point in points) for i in range(3)))
    high = Vector(tuple(max(point[i] for point in points) for i in range(3)))
    center = (low + high) * 0.5
    dimensions = high - low
    diagonal = max(dimensions.length, 0.1)

    for screen in bpy.data.screens:
        for area in screen.areas:
            if area.type != "VIEW_3D":
                continue
            space = area.spaces.active
            space.clip_start = 0.01 if diagonal < 100 else max(0.05, diagonal / 1000)
            space.clip_end = max(10000.0, diagonal * 100.0)
            space.shading.type = "SOLID"
            space.shading.color_type = "MATERIAL"
            space.shading.show_shadows = True
            space.shading.show_cavity = True
            region = space.region_3d
            region.view_location = center
            region.view_distance = max(diagonal * 1.35, max(dimensions) * 2.2)
            direction = Vector((1.0, -1.0, 0.75)).normalized()
            region.view_rotation = direction.to_track_quat("-Z", "Y")
            region.view_perspective = "PERSP"

    scene = bpy.context.scene
    scene.unit_settings.system = "METRIC"
    scene.unit_settings.length_unit = "METERS"
    scene["source_glb"] = str(source)
    scene["source_sha256"] = sha256(source)
    scene["conversion_note"] = "仅从GLB转换并打包贴图；未减面、未改变换、未重新归一化尺寸。原始GLB保留。"
    scene["source_bounds_min"] = tuple(low)
    scene["source_bounds_max"] = tuple(high)

    bpy.context.preferences.filepaths.save_version = 0
    bpy.ops.file.pack_all()
    unpacked = [
        image.name for image in bpy.data.images
        if image.source == "FILE" and not image.packed_file
    ]
    if unpacked:
        raise RuntimeError(f"仍有未打包贴图：{unpacked}")

    destination.parent.mkdir(parents=True, exist_ok=True)
    for stale in (destination, Path(str(destination) + "@")):
        if stale.exists():
            stale.unlink()
    bpy.ops.wm.save_as_mainfile(filepath=str(destination), compress=False)
    print(
        f"CONVERSION_OK meshes={len(mesh_objects)} "
        f"objects={len(bpy.data.objects)} images={len(bpy.data.images)} "
        f"dimensions={tuple(round(v, 5) for v in dimensions)}",
        flush=True,
    )
    return 0


def verify(args) -> int:
    import bpy

    mesh_objects = [obj for obj in bpy.data.objects if obj.type == "MESH"]
    unpacked = [
        image.name for image in bpy.data.images
        if image.source == "FILE" and not image.packed_file
    ]
    if not mesh_objects:
        raise RuntimeError("重开后没有网格")
    if unpacked:
        raise RuntimeError(f"重开后存在未打包贴图：{unpacked}")
    print(
        f"VERIFY_OK objects={len(bpy.data.objects)} meshes={len(mesh_objects)} "
        f"images={len(bpy.data.images)} packed=yes",
        flush=True,
    )
    return 0


def run_blender(script: Path, mode: str, source: Path, target: Path,
                log_path: Path, timeout: int) -> tuple[int, float]:
    command = [
        str(BLENDER), "--background", "--factory-startup", "--threads", "2",
        "--python", str(script), "--", mode,
        "--input", str(source), "--output", str(target),
    ]
    started = time.monotonic()
    with log_path.open("w", encoding="utf-8") as log:
        process = subprocess.Popen(
            command,
            stdout=log,
            stderr=subprocess.STDOUT,
            creationflags=BELOW_NORMAL_PRIORITY_CLASS,
        )
        try:
            returncode = process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=30)
            returncode = 124
    return returncode, time.monotonic() - started


def batch(args) -> int:
    source_root = args.source.resolve()
    output_root = args.out.resolve()
    log_root = output_root / "_logs"
    log_root.mkdir(parents=True, exist_ok=True)
    report_path = output_root / "conversion_report.json"
    script = Path(__file__).resolve()

    sources = sorted(source_root.rglob("*.glb"), key=lambda path: path.stat().st_size)
    if args.only:
        needles = args.only
        sources = [path for path in sources if any(n.lower() in path.name.lower() for n in needles)]
    if args.limit:
        sources = sources[:args.limit]

    report = {"blender": str(BLENDER), "source_root": str(source_root),
              "output_root": str(output_root), "files": []}
    if report_path.exists() and not args.only and not args.limit:
        try:
            report = json.loads(report_path.read_text(encoding="utf-8"))
        except Exception:
            pass

    for index, source in enumerate(sources, 1):
        relative = source.relative_to(source_root)
        destination = output_root / relative.with_suffix(".blend")
        record = {
            "source": str(source), "destination": str(destination),
            "source_mib": round(source.stat().st_size / 1048576, 2),
        }
        if destination.exists() and not args.overwrite and not args.verify_only:
            record["status"] = "skipped_exists"
            record["blend_mib"] = round(destination.stat().st_size / 1048576, 2)
            print(f"[{index}/{len(sources)}] SKIP {source.name}", flush=True)
            report["files"].append(record)
            continue

        free_mb = available_ram_mb()
        print(f"[{index}/{len(sources)}] {source.name} "
              f"({record['source_mib']} MiB), RAM free {free_mb:.0f} MB", flush=True)
        if free_mb < args.min_ram_mb:
            record["status"] = "deferred_low_memory"
            print("  DEFERRED: available RAM below threshold", flush=True)
            report["files"].append(record)
            report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
            continue

        temporary = destination.with_name(destination.stem + ".converting.blend")
        if temporary.exists():
            temporary.unlink()
        temporary_at = Path(str(temporary) + "@")
        if temporary_at.exists():
            temporary_at.unlink()
        destination.parent.mkdir(parents=True, exist_ok=True)
        log_path = log_root / f"{index:02d}_{source.stem}.log"

        if not args.verify_only:
            code, elapsed = run_blender(script, "--worker", source, temporary,
                                        log_path, args.timeout)
            record["convert_seconds"] = round(elapsed, 1)
            if code != 0 or not temporary.exists():
                record["status"] = "failed"
                record["returncode"] = code
                print(f"  FAILED code={code}; see {log_path}", flush=True)
                report["files"].append(record)
                report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
                continue
            os.replace(temporary, destination)
            record["blend_mib"] = round(destination.stat().st_size / 1048576, 2)
            print(f"  SAVED {record['blend_mib']} MiB in {elapsed:.1f}s", flush=True)

        verify_log = log_root / f"{index:02d}_{source.stem}.verify.log"
        code, elapsed = run_blender(script, "--verify", source, destination,
                                    verify_log, args.verify_timeout)
        record["verify_seconds"] = round(elapsed, 1)
        if code == 0:
            record["status"] = "verified"
            print(f"  VERIFIED ({elapsed:.1f}s)", flush=True)
        else:
            record["status"] = "verify_failed"
            record["returncode"] = code
            print(f"  VERIFY FAILED code={code}; see {verify_log}", flush=True)
        report["files"].append(record)
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    counts = {}
    for item in report["files"]:
        counts[item["status"]] = counts.get(item["status"], 0) + 1
    report["summary"] = counts
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print("BATCH_SUMMARY " + json.dumps(counts, ensure_ascii=False), flush=True)
    print(f"REPORT {report_path}", flush=True)
    return 0


def build_parser():
    parser = argparse.ArgumentParser()
    parser.add_argument("--worker", action="store_true")
    parser.add_argument("--verify", action="store_true")
    parser.add_argument("--batch", action="store_true")
    parser.add_argument("--input", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--only", nargs="*")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--overwrite", action="store_true")
    parser.add_argument("--verify-only", action="store_true")
    parser.add_argument("--min-ram-mb", type=float, default=1100)
    parser.add_argument("--timeout", type=int, default=900)
    parser.add_argument("--verify-timeout", type=int, default=300)
    return parser


def main(argv=None):
    parser = build_parser()
    if argv is None and "--" in sys.argv:
        argv = sys.argv[sys.argv.index("--") + 1:]
    args = parser.parse_args(argv)
    if args.worker:
        return worker(args)
    if args.verify:
        return verify(args)
    return batch(args)


if __name__ == "__main__":
    raise SystemExit(main())
