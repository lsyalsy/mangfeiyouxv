#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""PX4 + 果园 SDF 合并器的离线单元测试。

测试只构造临时 default/orchard XML 和仅用于存在性检查的 URI 文件，
不读取 WSL、不依赖真实 4000 株资产，也不启动 Gazebo。
"""

from __future__ import annotations

import contextlib
import copy
import io
import json
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from scene import px4_world


def _plugins_xml(*, omit: str = "") -> str:
    lines = []
    for filename, name in px4_world.REQUIRED_PLUGINS:
        if filename == omit:
            continue
        body = "<render_engine>ogre2</render_engine>" if name.endswith("Sensors") else ""
        lines.append(f'<plugin filename="{filename}" name="{name}">{body}</plugin>')
    return "\n".join(lines)


def _default_xml(*, omit_plugin: str = "", extra_models: str = "") -> str:
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<sdf version="1.9">
  <world name="default">
    <physics type="ode">
      <max_step_size>0.004</max_step_size>
      <real_time_factor>1.0</real_time_factor>
    </physics>
    {_plugins_xml(omit=omit_plugin)}
    <gui fullscreen="false">
      <plugin filename="MinimalScene" name="3D View">
        <engine>ogre2</engine>
      </plugin>
    </gui>
    <gravity>0 0 -9.8</gravity>
    <magnetic_field>6e-06 2.3e-05 -4.2e-05</magnetic_field>
    <atmosphere type="adiabatic"/>
    <scene>
      <grid>false</grid>
      <ambient>0.4 0.4 0.4 1</ambient>
      <background>0.7 0.7 0.7 1</background>
      <shadows>true</shadows>
    </scene>
    <model name="ground_plane">
      <static>true</static>
      <pose>0 0 0 0 0 0</pose>
    </model>
    {extra_models}
    <light name="sunUTC" type="directional">
      <pose>0 0 500 0 0 0</pose>
      <direction>0.001 0.625 -0.78</direction>
    </light>
    <spherical_coordinates>
      <surface_model>EARTH_WGS84</surface_model>
      <world_frame_orientation>ENU</world_frame_orientation>
    </spherical_coordinates>
  </world>
</sdf>
"""


ORCHARD_XML = """<?xml version="1.0" encoding="utf-8"?>
<sdf version="1.9">
  <world name="mango_orchard">
    <gravity>0 0 -9.8</gravity>
    <physics name="orchard-only" type="ignored">
      <max_step_size>0.001</max_step_size>
    </physics>
    <plugin filename="gz-sim-user-commands-system"
            name="gz::sim::systems::UserCommands"/>
    <scene>
      <background>0.60 0.80 0.90 1</background>
    </scene>
    <light name="sun" type="directional"/>
    <model name="terrain">
      <static>true</static>
      <pose>117.500000 140.000000 1245.771362 0 0 0</pose>
      <link name="terrain_link">
        <visual name="terrain_visual">
          <geometry><heightmap>
            <uri>heightmap.png</uri>
            <size>235 280 111.687866</size>
          </heightmap></geometry>
        </visual>
      </link>
    </model>
    <model name="block_B00-00">
      <static>true</static>
      <pose>16.000000 12.000000 1292.681093 0 0 0</pose>
      <link name="B00-00_link">
        <visual name="B00-00_visual"><geometry><mesh>
          <uri>blocks/B00-00_visual.glb</uri>
        </mesh></geometry></visual>
        <collision name="B00-00_collision"><geometry><mesh>
          <uri>blocks/B00-00_collision.glb</uri>
        </mesh></geometry></collision>
      </link>
    </model>
    <model name="block_B00-01">
      <static>true</static>
      <pose>46.000000 12.000000 1296.040309 0 0 0</pose>
      <link name="B00-01_link">
        <visual name="B00-01_visual"><geometry><mesh>
          <uri>blocks/B00-01_visual.glb</uri>
        </mesh></geometry></visual>
      </link>
    </model>
    <model name="obstacle_O-001">
      <static>true</static>
      <pose>20 15 1423 0 0 0</pose>
    </model>
    <model name="unexpected_vehicle">
      <pose>1 2 3 0 0 0</pose>
    </model>
  </world>
</sdf>
"""


class PX4WorldTestCase(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tempdir.name)
        self.orchard_dir = self.root / "orchard_scene"
        self.orchard_dir.mkdir()
        self.default_path = self.root / "default.sdf"
        self.orchard_path = self.orchard_dir / "orchard.sdf"
        self.output_path = self.orchard_dir / "sitl_world.sdf"

        self.default_path.write_text(_default_xml(), encoding="utf-8", newline="\n")
        self.orchard_path.write_text(ORCHARD_XML, encoding="utf-8", newline="\n")
        (self.orchard_dir / "heightmap.png").write_bytes(b"placeholder-heightmap")
        blocks = self.orchard_dir / "blocks"
        blocks.mkdir()
        for name in (
            "B00-00_visual.glb",
            "B00-00_collision.glb",
            "B00-01_visual.glb",
        ):
            (blocks / name).write_bytes(b"placeholder-glb")

    def tearDown(self):
        self.tempdir.cleanup()

    def _merge(self, **kwargs):
        return px4_world.merge_worlds(
            self.default_path,
            self.orchard_path,
            self.output_path,
            **kwargs,
        )

    def _read_output_world(self) -> ET.Element:
        root = ET.parse(self.output_path).getroot()
        self.assertEqual(root.tag, "sdf")
        self.assertEqual(root.get("version"), "1.9")
        return root.find("world")

    def _model_map(self, world: ET.Element) -> dict[str, ET.Element]:
        return {model.get("name"): model for model in world.findall("model")}

    def _assert_no_outputs(self):
        self.assertFalse(self.output_path.exists())
        self.assertFalse(px4_world.manifest_path_for(self.output_path).exists())

    def test_merge_preserves_px4_and_copies_selected_models_with_poses(self):
        manifest = self._merge(world_name="mango_test")
        world = self._read_output_world()
        self.assertEqual(world.get("name"), "mango_test")

        # PX4 的物理步长、九个插件及 Sensors 子配置必须原样保留。
        self.assertEqual(world.findtext("physics/max_step_size"), "0.004")
        self.assertEqual(len(world.findall("physics")), 1)
        actual_plugins = [
            (plugin.get("filename"), plugin.get("name"))
            for plugin in world.findall("plugin")
        ]
        self.assertEqual(list(actual_plugins), list(px4_world.REQUIRED_PLUGINS))
        sensors = next(
            plugin for plugin in world.findall("plugin")
            if plugin.get("filename") == "gz-sim-sensors-system"
        )
        self.assertEqual(sensors.findtext("render_engine"), "ogre2")

        # GUI、scene、大气、磁场、重力、太阳和球面坐标均只有 PX4 的一份。
        self.assertIsNotNone(world.find("gui/plugin[@filename='MinimalScene']"))
        self.assertIsNotNone(world.find("atmosphere[@type='adiabatic']"))
        self.assertEqual(world.findtext("magnetic_field"), "6e-06 2.3e-05 -4.2e-05")
        self.assertEqual(world.findtext("gravity"), "0 0 -9.8")
        self.assertEqual(len(world.findall("gravity")), 1)
        self.assertEqual(len(world.findall("scene")), 1)
        self.assertEqual(world.findtext("scene/background"), "0.7 0.7 0.7 1")
        lights = world.findall("light")
        self.assertEqual([light.get("name") for light in lights], ["sunUTC"])
        self.assertIsNotNone(world.find("spherical_coordinates"))

        models = self._model_map(world)
        self.assertNotIn("ground_plane", models)
        self.assertEqual(
            set(models),
            {"terrain", "block_B00-00", "block_B00-01", "obstacle_O-001"},
        )
        self.assertNotIn("unexpected_vehicle", models)

        source_world = ET.fromstring(ORCHARD_XML).find("world")
        source_models = self._model_map(source_world)
        for name in ("terrain", "block_B00-00", "block_B00-01", "obstacle_O-001"):
            self.assertEqual(
                models[name].findtext("pose"),
                source_models[name].findtext("pose"),
                name,
            )
        # 明确检查局部 x/y + 绝对海拔 z 未被平移或改写。
        self.assertEqual(
            models["terrain"].findtext("pose").split()[:3],
            ["117.500000", "140.000000", "1245.771362"],
        )
        self.assertEqual(
            models["block_B00-00"].findtext("pose").split()[:3],
            ["16.000000", "12.000000", "1292.681093"],
        )

        # 输出必须是无 BOM 的 UTF-8、LF 换行。
        payload = self.output_path.read_bytes()
        self.assertFalse(payload.startswith(b"\xef\xbb\xbf"))
        self.assertNotIn(b"\r", payload)
        self.assertTrue(payload.endswith(b"\n"))
        payload.decode("utf-8")

        manifest_path = px4_world.manifest_path_for(self.output_path)
        self.assertTrue(manifest_path.is_file())
        on_disk_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        self.assertEqual(on_disk_manifest, manifest)
        self.assertEqual(
            manifest["input_sha256"]["px4_default"],
            px4_world.sha256_file(self.default_path),
        )
        self.assertEqual(
            manifest["input_sha256"]["orchard"],
            px4_world.sha256_file(self.orchard_path),
        )
        self.assertEqual(
            manifest["output_sha256"],
            px4_world.sha256_file(self.output_path),
        )
        self.assertEqual(manifest["plugins"], [f for f, _ in px4_world.REQUIRED_PLUGINS])
        self.assertEqual(manifest["plugin_names"], [n for _, n in px4_world.REQUIRED_PLUGINS])
        self.assertEqual(manifest["plugin_count"], len(px4_world.REQUIRED_PLUGINS))
        self.assertEqual(manifest["terrain_count"], 1)
        self.assertEqual(manifest["block_count"], 2)
        self.assertEqual(manifest["obstacle_count"], 1)
        self.assertEqual(manifest["model_counts"]["imported"], 4)
        self.assertEqual(manifest["ground_plane_removed"], 1)
        self.assertFalse(manifest["exclude_blocks"])

    def test_exclude_blocks_only_imports_terrain_via_cli(self):
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            exit_code = px4_world.main([
                "--px4-default", str(self.default_path),
                "--orchard", str(self.orchard_path),
                "--output", str(self.output_path),
                "--world-name", "terrain_only",
                "--exclude-blocks",
            ])
        self.assertEqual(exit_code, 0, stdout.getvalue())
        summary = json.loads(stdout.getvalue())
        self.assertTrue(summary["exclude_blocks"])

        world = self._read_output_world()
        self.assertEqual(list(self._model_map(world)), ["terrain"])
        manifest = json.loads(
            px4_world.manifest_path_for(self.output_path).read_text("utf-8")
        )
        self.assertTrue(manifest["exclude_blocks"])
        self.assertEqual(manifest["block_count"], 0)
        self.assertEqual(manifest["obstacle_count"], 0)
        self.assertEqual(manifest["model_counts"]["imported"], 1)
        self.assertEqual(manifest["imported_models"], ["terrain"])

    def test_duplicate_with_default_model_is_rejected_without_overwrite(self):
        tree = ET.parse(self.default_path)
        world = tree.getroot().find("world")
        ET.SubElement(world, "model", {"name": "block_B00-00"})
        tree.write(self.default_path, encoding="utf-8", xml_declaration=True)

        with self.assertRaisesRegex(px4_world.PX4WorldError, "同名"):
            self._merge()
        self._assert_no_outputs()

    def test_duplicate_within_orchard_is_rejected(self):
        tree = ET.parse(self.orchard_path)
        world = tree.getroot().find("world")
        terrain = world.find("model[@name='terrain']")
        world.append(copy.deepcopy(terrain))
        tree.write(self.orchard_path, encoding="utf-8", xml_declaration=True)

        with self.assertRaisesRegex(px4_world.PX4WorldError, "重复 model 名称"):
            self._merge()
        self._assert_no_outputs()

    def test_output_outside_orchard_directory_is_rejected(self):
        outside_dir = self.root / "outside"
        outside_dir.mkdir()
        outside_output = outside_dir / "sitl_world.sdf"
        with self.assertRaisesRegex(px4_world.PX4WorldError, "同一目录"):
            px4_world.merge_worlds(
                self.default_path,
                self.orchard_path,
                outside_output,
            )
        self.assertFalse(outside_output.exists())
        self.assertFalse(px4_world.manifest_path_for(outside_output).exists())

        with self.assertRaisesRegex(px4_world.PX4WorldError, "不能覆盖输入 orchard"):
            px4_world.merge_worlds(
                self.default_path,
                self.orchard_path,
                self.orchard_path,
            )

    def test_missing_orchard_uri_asset_is_rejected_before_write(self):
        (self.orchard_dir / "heightmap.png").unlink()
        with self.assertRaisesRegex(px4_world.SDFError, "资产不存在"):
            self._merge()
        self._assert_no_outputs()

    def test_missing_required_px4_plugin_is_rejected(self):
        self.default_path.write_text(
            _default_xml(omit_plugin="gz-sim-navsat-system"),
            encoding="utf-8",
            newline="\n",
        )
        with self.assertRaisesRegex(px4_world.PX4WorldError, "NavSat"):
            self._merge()
        self._assert_no_outputs()

    def test_manifest_records_unconfirmed_site_and_safety_warning(self):
        self._merge()
        manifest = json.loads(
            px4_world.manifest_path_for(self.output_path).read_text("utf-8")
        )
        self.assertEqual(manifest["data_origin"], "PUBLIC_DEM_SITE_UNCONFIRMED")
        self.assertEqual(manifest["site_status"], "SITE_UNCONFIRMED")
        self.assertFalse(manifest["site_confirmed"])
        self.assertEqual(manifest["event_coordinate_registration"], "NOT_PERFORMED")
        self.assertFalse(manifest["flight_safety_approved"])
        for phrase in (
            "不是已确认样地",
            "未做事件坐标配准",
            "不是飞行安全许可",
        ):
            self.assertIn(phrase, manifest["warning"])
        self.assertIn("未做事件坐标配准", manifest["warning"])

        # 所有输出路径只记录文件名，避免把临时绝对路径写入可复现 manifest。
        self.assertNotIn(str(self.root), json.dumps(manifest, ensure_ascii=False))

    def test_cli_returns_2_for_invalid_output_location(self):
        stderr = io.StringIO()
        outside_output = self.root / "outside.sdf"
        with contextlib.redirect_stderr(stderr):
            code = px4_world.main([
                "--px4-default", str(self.default_path),
                "--orchard", str(self.orchard_path),
                "--output", str(outside_output),
            ])
        self.assertEqual(code, 2)
        self.assertIn("PX4 世界合并失败", stderr.getvalue())
        self.assertFalse(outside_output.exists())


if __name__ == "__main__":
    unittest.main()
