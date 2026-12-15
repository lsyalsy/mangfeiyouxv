#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""提取代表性 GLB 的贴图并打印材质 Alpha 连接，定位抠图残留。"""

from pathlib import Path
import json
import struct
from PIL import Image
import io

ROOT = Path(__file__).resolve().parent.parent
FILES = {
    "tree": ROOT / "assets/library/trees/sketchfab_jungle_jim/tree_medium_a.glb",
    "rock": ROOT.parent.parent / "3D资源/full_photoscanned_rock_01.glb",
    "mavic": ROOT.parent.parent / "3D资源/dji_mavic_3_on_a_drone_landing_pad.glb",
}
OUT = Path(__file__).resolve().parent / "glb_texture_inspect"
OUT.mkdir(exist_ok=True)


def read_glb(path):
    data = path.read_bytes()
    off = 12
    gltf = None
    bins = []
    while off < len(data):
        n, kind = struct.unpack_from("<II", data, off)
        chunk = data[off + 8:off + 8 + n]
        if kind == 0x4E4F534A:
            gltf = json.loads(chunk.decode("utf-8").rstrip(" \x00"))
        elif kind == 0x004E4942:
            bins.append(chunk)
        off += 8 + n
    return gltf, bins


for label, path in FILES.items():
    gltf, bins = read_glb(path)
    folder = OUT / label
    folder.mkdir(exist_ok=True)
    print("\nASSET", label, path.name)
    for i, image in enumerate(gltf.get("images", [])):
        if "bufferView" not in image:
            continue
        view = gltf["bufferViews"][image["bufferView"]]
        payload = bins[view.get("buffer", 0)][view.get("byteOffset", 0):view.get("byteOffset", 0) + view["byteLength"]]
        ext = ".jpg" if image.get("mimeType") == "image/jpeg" else ".png"
        target = folder / f"image_{i:02d}{ext}"
        target.write_bytes(payload)
        with Image.open(io.BytesIO(payload)) as im:
            alpha = None
            if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
                rgba = im.convert("RGBA")
                a = rgba.getchannel("A")
                hist = a.histogram()
                alpha = {
                    "min": a.getextrema()[0], "max": a.getextrema()[1],
                    "transparent_pixels": hist[0], "opaque_pixels": hist[255],
                    "total": im.width * im.height,
                }
            print("IMAGE", i, im.size, im.mode, "alpha", alpha)
    for i, mat in enumerate(gltf.get("materials", [])):
        pbr = mat.get("pbrMetallicRoughness", {})
        print("MAT", i, mat.get("name"), "alphaMode", mat.get("alphaMode", "OPAQUE"),
              "doubleSided", mat.get("doubleSided"),
              "baseColorTexture", pbr.get("baseColorTexture"),
              "alphaCutoff", mat.get("alphaCutoff"))
