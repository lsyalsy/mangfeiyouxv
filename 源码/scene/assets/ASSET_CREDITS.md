# 场景第三方资产来源与署名

> 本文件只记录资产来源和许可证，不替代原始许可证。使用、修改、再分发或公开展示前，应核对对应来源的最新条款。项目内程序化生成的占位模型不在这里声明为第三方资产。

## CC0：地表材质

来源：Poly Haven，https://polyhaven.com/

- `materials/grass_ground/`：https://polyhaven.com/a/grass_ground
- `materials/farm_soil/`：https://polyhaven.com/a/farm_soil
- `materials/bark_brown_01/`：https://polyhaven.com/a/bark_brown_01
- 许可证：CC0 1.0 Universal，https://creativecommons.org/publicdomain/zero/1.0/
- 分辨率：1K JPG；包含 Base Color、OpenGL Normal、Roughness。
- 下载校验：`materials/polyhaven_sources.json`。

## CC0：写实岩石

来源：Poly Haven，https://polyhaven.com/

- `rocks/rock_07/`：https://polyhaven.com/a/rock_07
- `rocks/rock_09/`：https://polyhaven.com/a/rock_09
- `rocks/namaqualand_boulder_03/`：https://polyhaven.com/a/namaqualand_boulder_03
- 许可证：CC0 1.0 Universal。
- 分辨率：1K glTF + JPG；各目录另有 `source.json`。

## CC BY 4.0：芒果树

### Tropical Mango Trees（5 个变体）

- 名称：Tropical Mango Trees
- 作者：Jagobo，https://sketchfab.com/Jagobo
- 原始页面：https://sketchfab.com/3d-models/tropical-mango-trees-6997814540f14929bf13cf3828b5dc90
- 许可证：CC BY 4.0，https://creativecommons.org/licenses/by/4.0/
- 原始文件：`mango/jagobo/tropical_mango_trees.glb`，约 46.6 MiB，总计 754,911 三角面。
- 本地拆分：`library/trees/mango_variants/mango_jagobo_01.glb` 至 `_05.glb`。
- 修改记录：按 `structure / foliage / fruit` 拆为 5 个独立 GLB；原点移至底部中心；逐棵等比缩放到约 3.0～4.4 m 高。原包读入尺寸约 8.8～42 m，归一化数值不是实测树高。
- 2026-12-12 `lenong_dem_orchard.blend` 中仅使用 `_01`、`_02`：树皮几何减至 34%，果实几何减至 65%，叶冠保留原网格；20 株共享两套网格，仅变换、旋转和缩放不同。该减面与关联复制只存在于场景内，未覆盖原始或拆分 GLB。
- 公开使用时需按 CC-BY 4.0 保留作者、标题、来源、许可证及修改说明。

### Mango Tree（stealth86）

- 名称：Mango Tree
- 作者：stealth86，https://sketchfab.com/stealth86
- 原始页面：https://sketchfab.com/3d-models/mango-tree-4b186052228d43d8b3fbb63213677de8
- 许可证：CC BY 4.0。
- 原始文件：`mango/stealth86/mango_tree.glb`，130,451 三角面。
- 标准资产：`library/trees/tree_mango_stealth86.glb`，高度归一化到 3.8 m。
- 来源信息来自 GLB 的 `asset.extras` 及用户上传副本。

## CC BY 4.0：写实阔叶树

- 名称：Realistic Trees Collection
- 作者：Jungle Jim，https://sketchfab.com/jungle_jim
- 原始页面：https://sketchfab.com/3d-models/realistic-trees-collection-fe67c886eebf4bcb988d7c45e69995ad
- 许可证：CC BY 4.0，https://creativecommons.org/licenses/by/4.0/
- 项目使用副本：RR0/UfoAtHome，`public/models/jungle-jim-realistic-trees/`
  https://github.com/RR0/UfoAtHome/tree/main/public/models/jungle-jim-realistic-trees
- 本地目录：`realistic_trees/jungle_jim/`
- 已下载：`large-a.glb`、`medium-a.glb`、`medium-b.glb`。
- 复用副本的处理：单棵拆分、减面至约几千三角面、树皮和叶片贴图缩小；具体处理以原项目说明为准。

公开分享包含这些树的场景、视频、图片集或软件包时，需保留以下署名（来自原 `License.txt`）：

> This work is based on "Realistic Trees Collection" (https://sketchfab.com/3d-models/realistic-trees-collection-fe67c886eebf4bcb988d7c45e69995ad) by Jungle Jim (https://sketchfab.com/jungle_jim) licensed under CC-BY-4.0 (http://creativecommons.org/licenses/by/4.0/)

## CC0：人物

- 来源：MakeHuman system assets，经 MPFB / UFO@home 整理为 GLB。
- 项目使用副本：RR0/UfoAtHome，`public/models/makehuman-people/`
  https://github.com/RR0/UfoAtHome/tree/main/public/models/makehuman-people
- 本地目录：`people/makehuman/`
- 已下载：`farmer-40s.glb`、`man-overalls.glb`。
- 许可证：CC0 1.0；依据该目录 `CREDITS.md`，这两个模型由 MakeHuman 系统资产导出，属于 CC0。
- 说明：静态模型，未携带骨骼动画；后续如需行走或操作动作，要另行绑定骨骼。

## CC0：消费级四旋翼示意模型

- 名称：Drone quadcopter (DJI Mavic 3 size), after DJI's published dimensions
- 作者：UFO@home
- 来源：https://github.com/RR0/UfoAtHome/blob/main/public/models/ufoathome-drone-quadcopter/drone.gltf
- 许可证：CC0 1.0（依据上游 `public/models/index.json` 的该条目）。
- 本地目录：`drones/mavic3_size/`。
- 尺寸约 0.508 × 0.493 × 0.093 m；仅为外观示意，不是 PX4 动力学模型，也不代表项目已采购该机型。

## 风格化低模树（仅候选，不用于写实定稿）

- Kenney Nature Kit：https://kenney.nl/assets/nature-kit ，CC0；镜像 `shorepine/kenney`。
- Quaternius Nature Pack：https://quaternius.com/packs/ultimatestylizednature.html ，CC0；GLB 镜像 `trebeljahr/quaternius-showcase`。
- 本地目录：`trees/kenney/`、`trees/quaternius/`。
- 这些模型只用于风格对照，不应与写实资产混在同一正式镜头中。

## 新增地表与停机坪（2026-12-12）

| 文件 | 作者 | 许可证/来源 | 用途与修改 |
|---|---|---|---|
| `rough_dry_short_grass_soil.glb` | Tijerín Art Studio | CC-BY-4.0；https://sketchfab.com/3d-models/rough-dry-short-grass-soil-eec6a27b4c7a4506bb5f16dff6c91059 | 提取 BaseColor/ORM/Normal，4K 缩至 1K，作为 `Dry_Short_Grass_Soil_PBR`；在乐弄 DEM 展示场景中改为约 11.1 m 平铺，土壤混合比例由约 28% 经低频噪声在 10%～42% 间变化；另加 3000 丛合并的简单草叶，仅用于近景，原 GLB 未改 |
| `grass.glb` | Georgeous | Sketchfab Standard；https://sketchfab.com/3d-models/grass-674d42354f6348a7a85fc06a7f004db5 | 含多种野草/花丛卡片，本次未在正式场景使用；后续再分发前需核对 Standard 条款 |
| `dji_mavic_3_on_a_drone_landing_pad.glb` | Eyes On Ukraine | CC-BY-4.0；https://sketchfab.com/3d-models/dji-mavic-3-on-a-drone-landing-pad-e380b27d1c2d40c485f60a0c73bb874d | 保留飞机、圆形平台和标识，排除背景大板；平台宽度归一化到约 1.8 m。平台贴图含原作者/来源标志，项目公开演示前建议替换为项目自有标识 |
| `mountain_range_01.glb` | solararchitect | CC-BY-4.0；https://sketchfab.com/3d-models/mountain-range-01-6dff907d427f4c9f8d301075f8019c82 | 用于 `showcase/sculta_orchard_trial/mountain_orchard_scale.blend`：仅视觉参考，平面放大至约 1000×1000 m、高差约 174 m；原 GLB 未修改，未制作真实地理配准或碰撞体，不可当作实测攀西地形 |
| `peak_cliff_mountain_rock.glb`、`peak_mountain_hiking_trail.glb` | Metazeon | CC-BY-4.0；https://sketchfab.com/Metazeon | 已下载，本次未使用 |
| `pine_forest_at_sunset.glb` | Jagobo | CC-BY-4.0；https://sketchfab.com/3d-models/pine-forest-at-sunset-bef89be6b189456095db79107045d726 | 已下载，约 251 万面，本次未使用 |
| `anafi_parrot.glb` | Wilbruh | CC-BY-NC-ND-4.0；https://sketchfab.com/3d-models/anafi-parrot-819f17dba69b43098d979ede929f2f1e | **NC 非商业、ND 禁止衍生**；本次未使用、未修改，后续不要擅自改色或整合进再分发场景 |

## 用户下载的 `3D资源/`（2026-12-12 核验）

这些 GLB 的 `asset.extras` 已包含作者、来源和 CC-BY-4.0 信息。原始文件保留在项目根目录 `3D资源/`，未覆盖。

| 文件 | 作者 | 来源 | 用途/备注 |
|---|---|---|---|
| `realistic_trees_collection.glb` | Jungle Jim | https://sketchfab.com/3d-models/realistic-trees-collection-fe67c886eebf4bcb988d7c45e69995ad | 拆出 Medium010、Medium011、Large001 三株并归一化；其余对象未用于当前小场景 |
| `full_photoscanned_rock_01.glb` | BrainIess | https://sketchfab.com/3d-models/full-photoscanned-rock-01-cf65f193517544f68e38acf4f8cea592 | 10,728 面；`(1)` 文件与它 SHA256 完全相同，是重复副本 |
| `moss_rock_07_rock_pack_vol.1.glb` | Kless Gyzen | https://sketchfab.com/3d-models/moss-rock-07-rock-pack-vol1-ff15dfa4ff3f4cd3a1ae82745dc47fae | 8,994 面 |
| `dji_m350_with_zenmuse_l2_lidar_scanner.glb` | johnnokomis | https://sketchfab.com/3d-models/dji-m350-with-zenmuse-l2-lidar-scanner-6221a8447eb34495b6f9173c88e5991b | 846,809 面；照片扫描模型带白色垫板/地面残留，尚未删除 |
| `construction_worker_in_orange_safety_vest.glb` | restore50 | https://sketchfab.com/3d-models/construction-worker-in-orange-safety-vest-1a97c94b13114a1cac814e063da45399 | 239,650 面，静态无骨骼 |
| `casual_confidence.glb` | restore50 | https://sketchfab.com/3d-models/casual-confidence-892e69bfa04d407f97b21c01be6cc015 | 194,269 面，已下载但未放入当前场景 |
| `quadcopter_dji_matrice_300_rtk.glb` | 19vitali99 | https://sketchfab.com/3d-models/quadcopter-dji-matrice-300-rtk-6677d02d66df4b73aad0d8e7bb9e3d9c | 904,036 面、34 材质；已用于 `3D资源/Blend/双舱自动停靠平台/双舱无人机自动停靠平台.blend`：删除原运输箱、归一化展示翼展约 0.90 m、复制为 A/B 两舱实例；未改动机身贴图。该尺寸为展示比例，不是实测适配数据。派生可复用资产：`3D资源/Blend/无人机_动态/M300_四旋翼_动态.blend` 与 `3D资源/无人机_动态/M300_四旋翼_动态.glb`，将原 `lambert20` 螺旋桨对象按四个电机拆为 `Rotor_01…04_Blade/Pivot`，添加反向旋转关键帧；网页副本为 `源码/platform/public/live-orchard/m300_animated.glb`，仅实时 PX4 主机位按需加载，`?drone=simple` 可回退程序化低模；2026-12-19 网页副本经 `@gltf-transform/cli 4.5.1` 的 dedup/prune/weld/meshopt 压缩为 6,395,840 B（原 51,660,572 B，原 SHA-256 `53eedbc71c8651ecfdf2fde4c2dba9901549ae028021f8473150673a6214b1d1`，可从 git 提交 `4809d02` 恢复），无纹理，节点/材质/动画/三角形数量保持不变，来源与流程同步记录于 `live-orchard/manifest.json#m300_model_optimization` |

当前组合场景：`源码/scene/showcase/imported_orchard_scene.blend`、`.glb`、`imported_orchard_scene.png`。仅为静态资产导入和构图试验，不是真实 DEM、真实果园或仿真结果。

## Sketchfab 芒果树候选（尚未取得模型文件）

`reference_previews/sketchfab_candidates.json` 记录了候选页面、作者、面数和许可证。Sketchfab 原始文件下载需要登录；预览图只用于筛选，不视为模型授权交付。取得文件后必须补充实际作者、下载日期、许可证和修改记录。
