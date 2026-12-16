#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""导出 Gazebo v2 视觉层：近景真实树冠 + 全地形草皮 + 四区道路/机坪。

严格边界：
- 不修改 final_trees.csv、3D资源/、历史 drone_layout.json；
- 不重写 tree_*_c*_*.obj 碰撞块或 tree_collision_coverage.json；
- 真实 GLB 的 geometry/material 仅用于 visual，不能替代 178 个碰撞 chunk。

Obj 采用每顶点独立 v/vt/vn（unfolded），避免 OBJ 索引组合歧义。
"""
from __future__ import annotations

import base64
import hashlib
import json
import math
import shutil
import struct
import sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
LIVE_WEB = HERE / "live_web"
PUBLIC = HERE.parents[2] / "platform" / "public" / "live-orchard"
MODEL = HERE / "gazebo_import" / "orchard_live"
MESHES = MODEL / "meshes"
MATERIALS = MODEL / "materials"
EVIDENCE = HERE.parents[2] / "results" / "orchard_live" / "evidence"
sys.path.insert(0, str(HERE))
import prepare_orchard_details as base  # noqa: E402


def add_face_normals(path):
    """三角化视觉 OBJ 的多边形并补逐面法线，保留 vt/usemtl 和原始顶点。

    旧实现只处理三角形；远景树干的四边侧面和多边顶面被原样保留且没有
    vn，Assimp/Gazebo 会显示成异常白色。这里采用扇形三角化，每个三角形
    写一条独立法线，面索引改为 v/vt/vn 或 v//vn。只用于视觉资产。
    """
    lines = path.read_text(encoding="ascii").splitlines()
    vertices = []
    output = []
    normal_count = 0
    triangle_count = 0
    polygon_count = 0
    degenerate_count = 0
    for line in lines:
        if line.startswith("vn "):
            # 重新生成法线，避免旧 vn 索引与新追加的法线编号冲突。
            continue
        if line.startswith("v "):
            vertices.append(tuple(float(value) for value in line.split()[1:4]))
            output.append(line)
        elif line.startswith("f "):
            tokens = line.split()[1:]
            if len(tokens) < 3:
                output.append(line)
                continue
            if len(tokens) > 3:
                polygon_count += 1
            indices = []
            for token in tokens:
                raw_index = int(token.split("/")[0])
                index = raw_index - 1 if raw_index > 0 else len(vertices) + raw_index
                if index < 0 or index >= len(vertices):
                    raise ValueError(f"{path.name} 面索引越界：{token}")
                indices.append(index)
            for corner in range(1, len(tokens) - 1):
                tri_tokens = (tokens[0], tokens[corner], tokens[corner + 1])
                a, b, c = (vertices[i] for i in (indices[0], indices[corner], indices[corner + 1]))
                ux, uy, uz = b[0]-a[0], b[1]-a[1], b[2]-a[2]
                vx, vy, vz = c[0]-a[0], c[1]-a[1], c[2]-a[2]
                nx, ny, nz = uy*vz-uz*vy, uz*vx-ux*vz, ux*vy-uy*vx
                length = math.sqrt(nx*nx + ny*ny + nz*nz)
                if length < 1e-12:
                    # 保留退化三角形并给一个确定法线，不能因无法线再次变白。
                    nx, ny, nz, length = 0.0, 0.0, 1.0, 1.0
                    degenerate_count += 1
                normal_count += 1
                triangle_count += 1
                output.append(f"vn {nx/length:.6f} {ny/length:.6f} {nz/length:.6f}")
                face = []
                for token in tri_tokens:
                    parts = token.split("/")
                    vertex = parts[0]
                    uv = parts[1] if len(parts) > 1 and parts[1] else ""
                    face.append(f"{vertex}/{uv}/{normal_count}" if uv else f"{vertex}//{normal_count}")
                output.append("f " + " ".join(face))
        else:
            output.append(line)
    path.write_text("\n".join(output) + "\n", encoding="ascii")
    return {"triangles": triangle_count, "triangulated_polygons": polygon_count,
            "degenerate_triangles": degenerate_count}


def read_glb(path):
    raw = path.read_bytes()
    if raw[:4] != b"glTF":
        raise ValueError(f"{path} 不是 GLB")
    offset = 12
    document = None
    binary = None
    while offset < len(raw):
        length, kind = struct.unpack_from("<II", raw, offset)
        offset += 8
        chunk = raw[offset:offset + length]
        offset += length
        if kind == 0x4E4F534A:
            document = json.loads(chunk.decode("utf-8"))
        elif kind == 0x004E4942:
            binary = chunk
    if document is None or binary is None:
        raise ValueError(f"{path} 缺少 JSON/BIN chunk")
    return document, binary


class GlbGeometry:
    def __init__(self, path):
        self.path = path
        self.document, self.binary = read_glb(path)
        self.bytes = path.read_bytes()
        self.sha256 = hashlib.sha256(self.bytes).hexdigest()
        self.views = self.document.get("bufferViews", [])
        self.accessors = self.document.get("accessors", [])

    def _buffer_view(self, index):
        view = self.views[index]
        if "buffer" in view and view["buffer"] != 0:
            raise ValueError("仅支持 GLB 内部 buffer")
        start = view.get("byteOffset", 0)
        return self.binary[start:start + view["byteLength"]]

    def accessor(self, index):
        accessor = self.accessors[index]
        view_index = accessor["bufferView"]
        view = self.views[view_index]
        component_type = accessor["componentType"]
        component_count = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}[accessor["type"]]
        dtype = {5120: "b", 5121: "B", 5122: "h", 5123: "H",
                 5125: "I", 5126: "f"}[component_type]
        size = struct.calcsize(dtype)
        count = accessor["count"]
        byte_offset = view.get("byteOffset", 0) + accessor.get("byteOffset", 0)
        stride = view.get("byteStride", component_count * size)
        result = []
        for item in range(count):
            pos = byte_offset + item * stride
            values = struct.unpack_from("<" + dtype * component_count, self.binary, pos)
            result.append(values)
        return result

    def primitives(self):
        for mesh in self.document.get("meshes", []):
            for primitive in mesh["primitives"]:
                attrs = primitive["attributes"]
                positions = self.accessor(attrs["POSITION"])
                normals = self.accessor(attrs["NORMAL"]) if "NORMAL" in attrs else None
                uvs = self.accessor(attrs["TEXCOORD_0"]) if "TEXCOORD_0" in attrs else None
                if "indices" in primitive:
                    indices = [row[0] for row in self.accessor(primitive["indices"])]
                else:
                    indices = list(range(len(positions)))
                material_index = primitive.get("material", 0)
                material = self.document["materials"][material_index]
                name = material.get("name", f"material_{material_index}")
                yield {"material": name, "positions": positions, "normals": normals,
                       "uvs": uvs, "indices": indices,
                       "alpha_mode": material.get("alphaMode", "OPAQUE"),
                       "alpha_cutoff": material.get("alphaCutoff", 0.5),
                       "double_sided": material.get("doubleSided", False)}

    def export_textures(self, target_dir):
        target_dir.mkdir(parents=True, exist_ok=True)
        images = self.document.get("images", [])
        records = []
        for index, image in enumerate(images):
            if "bufferView" not in image:
                continue
            data = self._buffer_view(image["bufferView"])
            mime = image.get("mimeType", "image/png")
            extension = {"image/png": ".png", "image/jpeg": ".jpg"}[mime]
            name = f"variant_{self.path.stem[-2:]}_image_{index}{extension}"
            target = target_dir / name
            target.write_bytes(data)
            records.append({"image": index, "file": name, "mime": mime,
                            "sha256": hashlib.sha256(data).hexdigest(),
                            "bytes": len(data)})
        return records


def gltf_to_zup(x, y, z):
    """glTF Y-up -> Blender/Gazebo Z-up；行列式为 +1，不反转面绕序。"""
    return x, -z, y


# main() 从 GLB 文档包围盒填充；仅用于旧的合并 OBJ 诊断导出。
NEAR_LOCAL_TRANSFORMS = {}


def transform_point(x, y, z, row):
    """glTF 局部坐标归一化到 Blender Z-up，再应用 CSV 的 yaw/尺度和平移。"""
    variant = int(row["variant"])
    calibration = NEAR_LOCAL_TRANSFORMS[variant]
    x, y, z = gltf_to_zup(x, y, z)
    k = calibration["base_scale"]
    x = (x - calibration["center_x"]) * k
    y = (y - calibration["center_y"]) * k
    z = (z - calibration["bottom_z"]) * k
    yaw = float(row["rotation_z"])
    cos, sin = math.cos(yaw), math.sin(yaw)
    sx, sy, sz = float(row["sx"]), float(row["sy"]), float(row["sz"])
    return (float(row["x"]) + cos * x * sx - sin * y * sy,
            float(row["y"]) + sin * x * sx + cos * y * sy,
            float(row["z"]) + z * sz)


def write_merged_obj(path, groups):
    """groups: material -> list of primitive instances."""
    lines = ["# visual-only high-detail mango trees; collision chunks unchanged"]
    vertex_offset = 0
    material_names = sorted(groups)
    lines.append("mtllib orchard_trees_v2.mtl")
    counts = {}
    for material_name in material_names:
        instances = groups[material_name]
        lines.append(f"usemtl {material_name}")
        triangle_count = 0
        for primitive, row in instances:
            positions = primitive["positions"]
            normals = primitive["normals"]
            uvs = primitive["uvs"]
            for index, point in enumerate(positions):
                x, y, z = transform_point(*point, row)
                lines.append(f"v {x:.6f} {y:.6f} {z:.6f}")
                if uvs:
                    u, v = uvs[index][:2]
                    lines.append(f"vt {u:.6f} {v:.6f}")
                if normals:
                    nx, ny, nz = normals[index][:3]
                    nx, ny, nz = gltf_to_zup(nx, ny, nz)
                    yaw = float(row["rotation_z"])
                    cos, sin = math.cos(yaw), math.sin(yaw)
                    # 非均匀尺度下法线只需近似旋转；这些资产用于视觉，不参与碰撞。
                    nnx = cos * nx - sin * ny
                    nny = sin * nx + cos * ny
                    length = math.hypot(nnx, nny, nz) or 1.0
                    lines.append(f"vn {nnx/length:.5f} {nny/length:.5f} {nz/length:.5f}")
            indices = primitive["indices"]
            if len(indices) % 3:
                raise ValueError("三角网格索引不是 3 的倍数")
            for i in range(0, len(indices), 3):
                face = []
                for local_index in indices[i:i + 3]:
                    vertex = vertex_offset + local_index + 1
                    if uvs and normals:
                        face.append(f"{vertex}/{vertex}/{vertex}")
                    elif uvs:
                        face.append(f"{vertex}/{vertex}")
                    elif normals:
                        face.append(f"{vertex}//{vertex}")
                    else:
                        face.append(str(vertex))
                lines.append("f " + " ".join(face))
                triangle_count += 1
            vertex_offset += len(positions)
        counts[material_name] = {"instances": len(instances), "triangles": triangle_count}
    path.write_text("\n".join(lines) + "\n", encoding="ascii")
    return counts


def write_tree_mtl():
    # texture 文件名由 export_textures 的 image index 决定：
    # 0/1/2 是 bark 的 JPEG；3 是 RGBA foliage；4/5/6 是 fruit。
    lines = [
        "newmtl bark", "Ka 0.32 0.28 0.22", "Kd 0.82 0.76 0.66",
        "Ks 0.015 0.015 0.015", "Ns 12", "map_Kd variant_01_image_1.jpg", "",
        "newmtl foliage", "Ka 0.34 0.38 0.30", "Kd 0.92 0.98 0.86",
        "Ks 0.0 0.0 0.0", "Ns 8", "d 1.0",
        "map_Kd variant_01_image_3.png", "alpha_test 0.22",
        "map_d variant_01_image_3.png", "",
        "newmtl fruit", "Ka 0.36 0.32 0.22", "Kd 0.95 0.90 0.72",
        "Ks 0.02 0.02 0.02", "Ns 16", "map_Kd variant_01_image_5.jpg",
    ]
    (MESHES / "orchard_trees_v2.mtl").write_text("\n".join(lines) + "\n", encoding="ascii")
    (MATERIALS / "orchard_trees_v2.mtl").write_text("\n".join(lines) + "\n", encoding="ascii")


def ico_template():
    phi = (1 + math.sqrt(5)) / 2
    vertices = []
    for x, y, z in [(-1, phi, 0), (1, phi, 0), (-1, -phi, 0), (1, -phi, 0),
                    (0, -1, phi), (0, 1, phi), (0, -1, -phi), (0, 1, -phi),
                    (phi, 0, -1), (phi, 0, 1), (-phi, 0, -1), (-phi, 0, 1)]:
        length = math.hypot(x, y, z)
        vertices.append((x / length, y / length, z / length))
    faces = [(0, 11, 5), (0, 5, 1), (0, 1, 7), (0, 7, 10), (0, 10, 11),
             (1, 5, 9), (5, 11, 4), (11, 10, 2), (10, 7, 6), (7, 1, 8),
             (3, 9, 4), (3, 4, 2), (3, 2, 6), (3, 6, 8), (3, 8, 9),
             (4, 9, 5), (2, 4, 11), (6, 2, 10), (8, 6, 7), (9, 8, 1)]
    return vertices, faces


def cylinder_template(sides=6):
    vertices = [(math.cos(math.tau * i / sides), math.sin(math.tau * i / sides), z)
                for z in (0, 1) for i in range(sides)]
    faces = [tuple(range(sides - 1, -1, -1)), tuple(range(sides, sides * 2))]
    for i in range(sides):
        j = (i + 1) % sides
        faces.append((i, j, sides + j, sides + i))
    return vertices, faces


def write_far_proxy_visuals(rows, selected):
    """生成排除近景高模树的远景低模；沿用原 ico/圆柱比例，仅视觉。"""
    ico_v, ico_f = ico_template()
    cyl_v, cyl_f = cylinder_template()
    for kind, template_v, template_f, material in [
            ("canopy", ico_v, ico_f, "canopy_mat"),
            ("trunk", cyl_v, cyl_f, "bark_mat")]:
        lines = ["mtllib trees_v2_far.mtl", f"usemtl {material}"]
        offset = 0
        count = 0
        for row in rows.values():
            if row["tree_id"] in selected:
                continue
            x, y, z = float(row["x"]), float(row["y"]), float(row["z"])
            # 与历史代理相同的高度/冠幅近似；CSV sz 约 2，actual_height 可由 profile 推得。
            height = base.PROFILES[int(row["variant"])]["top"] * float(row["sz"])
            if kind == "canopy":
                radius = min(3.15, 0.43 * height)
                cz = z + 0.63 * height
                rz = 0.78 * radius
                points = [(x + vx * radius, y + vy * radius, cz + vz * rz)
                          for vx, vy, vz in template_v]
            else:
                trunk_height = 0.56 * height
                radius = 0.18
                points = [(x + vx * radius, y + vy * radius, z + vz * trunk_height)
                          for vx, vy, vz in template_v]
            lines.extend(f"v {px:.6f} {py:.6f} {pz:.6f}" for px, py, pz in points)
            lines.extend("f " + " ".join(str(offset + i + 1) for i in face)
                         for face in template_f)
            offset += len(points)
            count += 1
        (MESHES / f"trees_far_v2_{kind}.obj").write_text("\n".join(lines) + "\n",
                                                          encoding="ascii")
        return_kind = {"kind": kind, "tree_count": count, "faces": count * len(template_f)}
        yield return_kind


def write_far_mtl():
    text = """newmtl canopy_mat
Kd 0.07 0.28 0.055
Ka 0.04 0.12 0.03
Ks 0.01 0.01 0.01
Ns 8
illum 2

newmtl bark_mat
Kd 0.18 0.11 0.055
Ka 0.08 0.05 0.03
Ks 0.01 0.01 0.01
Ns 8
illum 2
"""
    (MESHES / "trees_v2_far.mtl").write_text(text, encoding="ascii")
    # 旧 trees.mtl 被复制给其他历史远景；同步显式材质，防止默认白色。
    (MESHES / "trees.mtl").write_text(text, encoding="ascii")


def write_ogre_tree_material():
    """Gazebo Ogre2 使用独立 material 脚本；Obj MTL 的 alpha_test 不一定生效。"""
    script = """material MangoV2/Bark
{
  technique
  {
    pass
    {
      ambient 0.55 0.50 0.42 1
      diffuse 0.92 0.86 0.74 1
      specular 0.02 0.02 0.02 1 8
      texture_unit
      {
        texture variant_01_image_1.jpg
      }
    }
  }
}

material MangoV2/Foliage
{
  technique
  {
    pass
    {
      ambient 0.55 0.62 0.48 1
      diffuse 0.92 0.98 0.86 1
      specular 0.0 0.0 0.0 1 4
      alpha_rejection greater 56
      cull_hardware none
      cull_software none
      texture_unit
      {
        texture variant_01_image_3.png
      }
    }
  }
}

material MangoV2/Fruit
{
  technique
  {
    pass
    {
      ambient 0.55 0.50 0.36 1
      diffuse 0.96 0.92 0.76 1
      specular 0.02 0.02 0.02 1 12
      texture_unit
      {
        texture variant_01_image_5.jpg
      }
    }
  }
}
"""
    for target in (MATERIALS, MESHES):
        (target / "orchard_trees_v2.material").write_text(script, encoding="ascii")


def write_ribbon_obj(layout):
    paths = json.loads((LIVE_WEB / "paths_v2.json").read_text(encoding="utf-8"))
    by_kind = defaultdict(list)
    for ribbon in paths["ribbons"]:
        by_kind[ribbon["kind"]].append(ribbon)
    material = {"public_road": "v2_public_road", "road_spur": "v2_road_spur",
                "pad_link": "v2_pad_link", "pedestrian_trail": "v2_pedestrian_trail"}
    lines = ["mtllib orchard_v2_ground.mtl"]
    counts = {}
    for kind, ribbons in by_kind.items():
        lines.append(f"usemtl {material[kind]}")
        triangles = 0
        offset = 0
        for ribbon in ribbons:
            positions = ribbon["positions"]
            uvs = ribbon["uvs"]
            for i in range(0, len(positions), 3):
                lines.append(f"v {positions[i]:.6f} {positions[i+1]:.6f} {positions[i+2]:.6f}")
                uv_index = (i // 3) * 2
                lines.append(f"vt {uvs[uv_index]:.6f} {uvs[uv_index+1]:.6f}")
            for i in range(0, len(ribbon["indices"]), 3):
                face = [offset + index + 1 for index in ribbon["indices"][i:i+3]]
                lines.append("f " + " ".join(f"{v}/{v}" for v in face))
                triangles += 1
            offset += len(positions) // 3
        counts[kind] = {"ribbons": len(ribbons), "triangles": triangles}
    (MESHES / "orchard_paths_v2.obj").write_text("\n".join(lines) + "\n", encoding="ascii")
    mtl = """newmtl v2_public_road
Kd 0.30 0.22 0.13
Ka 0.15 0.11 0.07
Ks 0.005 0.005 0.005

newmtl v2_road_spur
Kd 0.34 0.25 0.15
Ka 0.16 0.12 0.08
Ks 0.005 0.005 0.005

newmtl v2_pad_link
Kd 0.43 0.33 0.20
Ka 0.18 0.14 0.09

newmtl v2_pedestrian_trail
Kd 0.52 0.43 0.28
Ka 0.20 0.17 0.12
"""
    (MESHES / "orchard_v2_ground.mtl").write_text(mtl, encoding="ascii")
    return counts


def write_pads_obj(layout):
    lines = ["mtllib orchard_v2_ground.mtl", "usemtl v2_pad_concrete"]
    # 复用道路材质文件并追加机位材质。
    mtl_path = MESHES / "orchard_v2_ground.mtl"
    with mtl_path.open("a", encoding="ascii") as handle:
        handle.write("""
newmtl v2_pad_concrete
Kd 0.34 0.38 0.34
Ka 0.16 0.18 0.16
Ks 0.01 0.01 0.01

newmtl v2_pad_marking
Kd 0.91 0.93 0.84
Ka 0.40 0.41 0.37
""")
    counts = {"pads": 0, "triangles": 0}
    vertex_offset = 0

    def add_cylinder(x, y, z, radius, height, sides=40):
        nonlocal vertex_offset
        top, bottom = z + height / 2, z - height / 2
        for zz in (bottom, top):
            for i in range(sides):
                angle = math.tau * i / sides
                lines.append(f"v {x + radius*math.cos(angle):.6f} "
                             f"{y + radius*math.sin(angle):.6f} {zz:.6f}")
        bottom_center = vertex_offset + sides * 2 + 1
        top_center = bottom_center + 1
        lines.append(f"v {x:.6f} {y:.6f} {bottom:.6f}")
        lines.append(f"v {x:.6f} {y:.6f} {top:.6f}")
        for i in range(sides):
            j = (i + 1) % sides
            a, b = vertex_offset + i + 1, vertex_offset + j + 1
            c, d = vertex_offset + sides + i + 1, vertex_offset + sides + j + 1
            lines.append(f"f {a} {b} {d}")
            lines.append(f"f {a} {d} {c}")
            lines.append(f"f {top_center} {c} {d}")
            lines.append(f"f {bottom_center} {b} {a}")
            counts["triangles"] += 4
        vertex_offset += sides * 2 + 2

    for zone in layout["zones"]:
        for pad in zone["pads"]:
            if pad.get("existing_main_pad"):
                continue
            add_cylinder(pad["x"], pad["y"], pad["pad_top_z"] - 0.16, 2.35, 0.32)
            counts["pads"] += 1
            # 顶面 H 标记与圆环仅视觉；使用超薄箱体，避免 z-fighting。
            top = pad["pad_top_z"] + 0.012
            lines.append("usemtl v2_pad_marking")
            for dx, dy, sx, sy in [(-0.32, 0, 0.13, 0.92), (0.32, 0, 0.13, 0.92),
                                   (0, 0, 0.72, 0.13)]:
                x, y = pad["x"] + dx, pad["y"] + dy
                for zz in (top - 0.004, top + 0.004):
                    for vx, vy in [(-sx/2, -sy/2), (sx/2, -sy/2),
                                   (sx/2, sy/2), (-sx/2, sy/2)]:
                        lines.append(f"v {x+vx:.6f} {y+vy:.6f} {zz:.6f}")
                base = vertex_offset + 1
                lines.extend([f"f {base+4} {base+5} {base+6}",
                              f"f {base+4} {base+6} {base+7}"])
                vertex_offset += 8
                counts["triangles"] += 2
    (MESHES / "orchard_pads_v2.obj").write_text("\n".join(lines) + "\n", encoding="ascii")
    return counts


def main():
    layout_path = LIVE_WEB / "drone_layout_v2.json"
    layout = json.loads(layout_path.read_text(encoding="utf-8"))
    rows = {row["tree_id"]: row for row in base.load_trees()}
    # 控制高模规模：每区最近 24 株且在 45m 内；不移动或删除任何树。
    selected = set()
    for zone in layout["zones"]:
        bx, by = zone["base"]
        zone_rows = [row for row in rows.values()
                     if math.hypot(float(row["x"]) - bx, float(row["y"]) - by) <= 45]
        zone_rows.sort(key=lambda row: math.hypot(float(row["x"]) - bx, float(row["y"]) - by))
        selected.update(row["tree_id"] for row in zone_rows[:24])
    if not selected:
        raise RuntimeError("近景高模树为空")

    documents = {}
    source_paths = {}
    texture_records = []
    material_triangles = defaultdict(int)
    material_instances = defaultdict(int)
    variant_counts = defaultdict(int)
    local_transforms = {}
    gazebo_glb_dir = HERE / "gazebo_glb"
    for variant in range(1, 6):
        # 优先使用 Blender 从最终模板导出的 Gazebo 专用完整叶片 GLB；
        # live_web 的 1400 面减面版只作为显式回退，不修改网页资产。
        full_path = gazebo_glb_dir / f"mango_variant_{variant:02d}.glb"
        path = full_path if full_path.is_file() else LIVE_WEB / f"mango_variant_{variant:02d}.glb"
        geometry = GlbGeometry(path)
        documents[variant] = geometry
        source_paths[variant] = str(path)
        # 导出的单网格 GLB 无节点变换，glTF accessor 是原始 Y-up 坐标。
        # Blender 模板的 Z 底部为 0、高度见 PROFILES；先平移 XY 包围盒
        # 中心/最低点，再归一化到原模板高度。CSV 的 sx/sy/sz 因此只作用一次。
        points_min = [math.inf] * 3
        points_max = [-math.inf] * 3
        for mesh in geometry.document.get("meshes", []):
            for primitive in mesh["primitives"]:
                position_index = primitive["attributes"]["POSITION"]
                accessor = geometry.accessors[position_index]
                if "min" not in accessor or "max" not in accessor:
                    raise RuntimeError(f"variant {variant} POSITION 缺少 min/max")
                for axis in range(3):
                    points_min[axis] = min(points_min[axis], accessor["min"][axis])
                    points_max[axis] = max(points_max[axis], accessor["max"][axis])
        # glTF (X,Y,Z) -> Blender/Gazebo (X,-Z,Y)。
        bottom_z = points_min[1]
        source_height = points_max[1] - bottom_z
        center_x = (points_min[0] + points_max[0]) * 0.5
        center_y = -(points_min[2] + points_max[2]) * 0.5  # q=(X,-Z,Y) 的 Y 中心
        base_height = float(base.PROFILES[variant]["top"])
        base_scale = base_height / source_height
        local_transforms[variant] = {
            "source_axis_up": "Y", "sdf_visual_pose_rpy": [math.pi / 2, 0, 0],
            "source_min": points_min, "source_max": points_max,
            "source_height_m": source_height, "base_height_m": base_height,
            "base_scale": base_scale, "bottom_z": bottom_z,
            "center_x": center_x, "center_y": center_y,
            "translation_after_rotation": [-center_x * base_scale,
                                             -center_y * base_scale,
                                             -bottom_z * base_scale],
            "translation_frame": "visual link translation T; p=T+R_x(+90)*S_glb*p_glb",
            "mesh_scale_gltf_xyz": ["base_scale*sx", "base_scale*sz", "base_scale*sy"],
        }
        NEAR_LOCAL_TRANSFORMS[variant] = local_transforms[variant]
        texture_records.extend({"variant": variant, **record}
                               for record in geometry.export_textures(MATERIALS))
        for record in texture_records:
            if record["variant"] == variant:
                shutil.copy2(MATERIALS / record["file"], MESHES / record["file"])
        primitives = list(geometry.primitives())
        for primitive in primitives:
            canonical = primitive["material"].split(".")[0]
            if canonical not in {"bark", "foliage", "fruit"}:
                raise ValueError(f"未知树木材质：{primitive['material']}")
            triangle_count = len(primitive["indices"]) // 3
            material_triangles[canonical] += triangle_count
            material_instances[canonical] += 1
        for row in rows.values():
            if int(row["variant"]) != variant or row["tree_id"] not in selected:
                continue
            variant_counts[str(variant)] += 1
    # 五个变体共用叶贴图；若哈希不同，MTL 不能只引用 variant_01。
    foliage_hashes = {record["sha256"] for record in texture_records
                      if record["image"] == 3 and record["file"].endswith(".png")}
    if len(foliage_hashes) != 1:
        raise RuntimeError(f"五个变体的叶贴图不一致：{len(foliage_hashes)} 种")
    write_tree_mtl()
    # 远景 OBJ 与历史 trees.mtl 位于同一 meshes 目录，缺失会显示为白色。
    shutil.copy2(base.MESHES / "trees.mtl", MESHES / "trees.mtl")
    mesh_counts = {
        material: {"shared_variant_primitives": material_instances[material],
                   "shared_variant_triangles": material_triangles[material]}
        for material in sorted(material_triangles)
    }
    write_ogre_tree_material()
    # 近景只引用这五份共享 GLB；旧的合并 OBJ 不参与 SDF，也不重写。
    for variant in range(1, 6):
        shutil.copy2(source_paths[variant], MESHES / f"mango_variant_{variant:02d}.glb")
    write_far_mtl()
    far_counts = list(write_far_proxy_visuals(rows, selected))
    path_counts = write_ribbon_obj(layout)
    pad_counts = write_pads_obj(layout)
    normal_reports = {}
    for name in ("trees_far_v2_canopy.obj", "trees_far_v2_trunk.obj",
                 "orchard_paths_v2.obj", "orchard_pads_v2.obj"):
        normal_reports[name] = add_face_normals(MESHES / name)
    report = {
        "schema": "orchard-v2-gazebo-visual-assets-v1",
        "visual_tree_count": len(selected),
        "visual_tree_ids": sorted(selected),
        "variant_counts": dict(variant_counts),
        "selection": "per-zone nearest <=24 trees within 45m of zone base; all other trees retain existing visual proxy",
        "mesh_counts": mesh_counts,
        "far_proxy": far_counts,
        "paths": path_counts, "pads": pad_counts,
        "normal_reports": normal_reports,
        "glb_assets": [{"variant": key, "sha256": value.sha256, "bytes": len(value.bytes)}
                       for key, value in sorted(documents.items())],
        "glb_axis_calibration": local_transforms,
        "textures": texture_records,
        "collision_policy": "UNCHANGED 178 chunks / 9842 tree-kind envelopes; visual high-detail meshes have no <collision>",
        "alpha_policy": "source GLB foliage MASK/cutoff/doubleSided retained; no leaf geometry or texture replacement",
        "material_policy": "near trees use original GLB primitives/textures; far bark/canopy MTL plus explicit SDF colors; all visual OBJ faces triangulated with normals",
        "limits": "screenshot verification is recorded separately in orchard_v2_gazebo_visual_fix.json",
    }
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    (EVIDENCE / "orchard_v2_gazebo_assets.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("V2_VISUALS_OK", json.dumps({"trees": len(selected), "materials": mesh_counts,
                                       "paths": path_counts, "pads": pad_counts},
                                      ensure_ascii=False))


if __name__ == "__main__":
    main()
