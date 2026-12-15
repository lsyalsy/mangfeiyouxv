# 源码 · 阶段一与中期前软件准备包

对应申报书年度计划：2026.11—12 环境、性能基线、地形、事件库；2027.01—04
场景/点云/图库、PX4 SITL/HITL 与多机联调准备。**2027.05 以后的航路网优化、
多机任务分配/排序、冲突消解和正式对照实验不在本包范围内。**

> 2026-12-11 实跑状态：Ubuntu 24.04/WSL2、ROS 2 Jazzy、Gazebo Harmonic、
> PX4 v1.15.2、px4_msgs v1.15.2 与 uXRCE-DDS Agent 已打通；单机 SITL 四航点、
> 主动 RTL、落地/disarm 和空中控制器重启保护已有日志/ULog 证据；双机/三机
> 命名空间、DDS/MAVLink 端口与只读桥接隔离已实测。S0—S2 的 RTF 结果以
> `results/sitl_benchmark/` 正式 summary 为准。多机起飞/协同、HITL、真机、
> 真实果园坐标/事件配准、真实点云/图库仍未完成，不得把 SITL、隔离测试或
> 合成场景结果写成真实果园作业结论。

所有脚本按项目版本矩阵编写：Ubuntu 24.04 + ROS 2 Jazzy + Gazebo Harmonic + PX4/px4_msgs v1.15.2（本轮锁定，不自行升级）。
Windows 可运行不依赖 ROS/GDAL/Gazebo 的离线部分，但不能据此声称仿真飞行、
真实 DEM、真实点云精度或 RTF 已验收。

## 0. 一键离线验收（先跑这个）

```powershell
# 本工作区指定的 Python 虚拟环境；其他机器换成自己的 Python 3.10+
# 若 trae_env 的 site-packages 不可写，把依赖装到项目内 D 盘 .pydeps\win-cp312：
D:\SoftWare\Anaconda\anaconda\envs\trae_env\python.exe -m pip install --target 源码\.pydeps\win-cp312 -r 源码\requirements-offline.txt
# 验收入口按操作系统和 Python 版本自动加载 .pydeps\<平台>-cpXYZ：
# Ubuntu/WSL 不要复用 win-cp312；优先用 apt/python3 已装依赖，或安装到 linux-cp312。
D:\SoftWare\Anaconda\anaconda\envs\trae_env\python.exe 源码\scripts\verify_offline.py
```

```bash
python3 -m pip install -r 源码/requirements-offline.txt
python3 源码/scripts/verify_offline.py
```

运行全部单元测试、点云合成回归和空图库缺口审计，生成：

- `源码/results/midterm_offline_status.json`：逐项 AC 证据与外部阻塞清单；
- `源码/results/offline_unittest.log`：完整测试日志；
- `源码/results/pointcloud_synthetic.json`：**仅合成林分**的分割回归；
- `源码/results/gallery_gap.json`：真实图库缺口与授权状态。

退出码 0 表示离线软件测试通过；真实样地/授权/硬件等外部依赖单列为
`BLOCKED_EXTERNAL`，缺少本机证据的 Ubuntu 运行项为 `PENDING_UBUNTU`，已有证据的
项目显示对应实测状态。它们**不计为离线测试失败，也不会被自动估算成中期完成率**；
报告只读取既有运行证据，不会因执行了离线验收就重新声称飞过或跑过 RTF。

## 目录

```
源码/
├─ events/                 事件库生成器、校验器、v1 数据（30 组 / 3676 条）
│  ├─ gen_events.py
│  ├─ validate_events.py
│  └─ out/                 manifest_v1.json + 30 个事件库 JSON + 校验报告
├─ ros2_ws/src/mango_injector/   ROS 2 事件注入器（time / pose / manual）
├─ dem/                    DEM → Gazebo 地形管线
│  ├─ build_terrain.py
│  ├─ check_scene.py
│  └─ requirements.txt
├─ bench/                  性能基线：场景矩阵、采集、包络曲线
├─ scene/                  地形采样、单株布设、8×8 GLB/SDF、MySQL 株级数据
├─ webplatform/            MySQL 连接/模式、认证授权、业务仓储与旧库迁移
├─ pointcloud/             点云 I/O、分割、冠层参数与真值评测
├─ perception/             图库审计、检测/OOD 指标
├─ tests/                  离线回归测试
├─ results/                验收报告与日志（不代表真实实验结果）
└─ scripts/                WSL2 / ROS 2 / PX4 安装、阶段一与离线验收
```

`ros2_ws/src/` 现有两个包：

- `mango_injector`：time/pose/manual 事件注入，带距离筛选与重复触发去重；
- `mango_bridge`：PX4 offboard 航点/RTL 状态机、VehicleOdometry→ENU 位姿、
  ros_gz 配置、launch 与多机 SITL tmux 模板。

### 直接运行各模块（不经过验收器）

`run.py` 会自动加载 `.pydeps/<平台>-cpXYZ`，避免直接 `python -m pointcloud.cli`
时找不到 SciPy。以下等价：

```bash
python run.py pointcloud.cli synthetic --rows 4 --cols 4
python run.py scene.build_orchard --help
python run.py scene.check_orchard results/orchard_synthetic_4000
python run.py perception.gallery_audit /path/to/gallery
```

`dem/check_scene.py` 只校验 `build_terrain.py` 生成的 **DEM 地形 world**；
`scene/check_orchard.py` 才用于校验含果树块的 `orchard.sdf`、GLB 哈希；新场景同时核对 MySQL，历史 `orchard.db` 只标为 SQLite 归档。

## 0.1 场景生成（2027.01—03 准备）

无真实 DEM 时，只能用显式 `--synthetic-terrain` 做软件冒烟：

```bash
cd 源码
python3 -m scene.build_orchard --out-dir results/scene_smoke \
  --width-m 40 --height-m 40 --tree-count 20 \
  --synthetic-terrain --heightmap-size 33
```

输出 `trees.csv`、`heightmap.png`、`blocks/*.glb`、`orchard.sdf` 和
`scene_manifest.json`，并将 plot/tree/obstacle/event 写入 MySQL。视觉与碰撞均按
8×8 块合并，不是每株一个模型；逐株 ID 与属性保留在 CSV/MySQL。无数据库的纯文件
回归可加 `--no-db`，但这不代表核心数据已入库；同一 plot_id 重建必须显式加
`--replace-plot-data`，且只清理该地块。场景入口默认只校验 Schema、不执行 DDL；
首次建表由管理员运行 `webplatform.manage init-db`，或显式使用 `--init-schema`。
平台第三方交互组件的来源与许可见 `platform/THIRD_PARTY_NOTICES.md`。

真实 GeoTIFF 可在 Ubuntu 使用 GDAL，也可在 Windows 使用项目内 Rasterio/pyproj
后端处理（两者都由 `dem/build_terrain.py` 自动选择，GDAL 优先）。已下载并验证的
GLO-30 候选瓦片及范围只用于软件测试，来源与范围状态见
`data/dem/raw/download_manifest.json`、`data/dem/candidate_area.json` 和
`results/dem_candidate_26p5_101p7/mango_terrain_meta.json`：

```powershell
# 候选范围约 235×280 m；bounds_known 仍为 false，不得称为已确认合作果园
python run.py dem.build_terrain `
  --dem data/dem/raw/Copernicus_DSM_COG_10_N26_00_E101_00_DEM.tif `
  --source-manifest data/dem/raw/download_manifest.json `
  --bounds 768998.45,2933748.273,769233.45,2934028.273 `
  --out-dir results/dem_candidate_26p5_101p7 --heightmap-size 257 --relative-uri
```

该候选输出已通过 `dem/check_scene.py` 的 19 项结构检查，并已在 Gazebo Harmonic
实际加载、收到 `/clock`；**这不等于南北朝向、真实地面精度或物理状态已经核验**。
真实样地范围确认前不要加 `--bounds-known`，也不要把该范围的面积/坡度写成真实果园结论。

真实 DEM 先按第 3 节生成 `elevation_grid.npz`，再执行：

```bash
python3 -m scene.build_orchard --out-dir out/orchard_real \
  --width-m 235 --height-m 280 --tree-count 4000 \
  --terrain-grid dem/out/terrain/elevation_grid.npz
# 原点、UTM/home/ENU 和事件 z/xy 配准完成前，不要加：
#   --events events/out/manifest_v1.json
```

- `--width-m/--height-m` 必须与 NPZ 一致；真实面积小于 100 亩会拒绝生成，
  不能用名义 100 亩掩盖。
- 小测试场景的 `plot.area_mu=100` 只是为满足 Schema CHECK 的名义值，
  manifest 的 `geometry_area_mu` 与 `test_subset` 才是实际几何面积。
- 事件导入时，缺失 `tree_id` 的事件默认跳过并计数；`--strict-events` 可改为
  报错。旧 235×280/4000 株合成布局与事件库 ID 曾核对一致，但这**不代表事件
  `x/y/z` 与公开候选 DEM 或真实样地已配准**；不得仅凭 ID 相同就把旧事件叠到
  新地形并生成作业航线。
- 若地形范围尚未核实，DEM 命令不要加 `--bounds-known`；原点状态会保留
  `UNKNOWN_PLACEHOLDER`。真实 100 亩范围确认后才加该开关。
- 4000/1000 株候选 DEM 果园 SDF 已在 Gazebo 实际加载；真实贴图、阶坎/障碍物、
  事件坐标配准和果园内安全飞行仍未验收。

## 0.2 点云与单木参数（2027.02 准备）

```bash
cd 源码
# 确定性合成林分：只验证软件，不是真实精度
python3 -m pointcloud.cli synthetic --rows 4 --cols 4 \
  --output results/pointcloud_synthetic.json

# 真实点云；有独立真值时才计算 F1/树高/冠幅误差
python3 -m pointcloud.cli real /path/to/orchard.las \
  --truth /path/to/trees_truth.json --output results/pointcloud_real.json
```

支持 XYZ/TXT/CSV/PLY；LAS/LAZ 需另装 `laspy`。真实结果在取得真值前为
`NOT_EVALUATED_NO_TRUTH`，不得用合成 F1 代替真实单木分割指标。

## 0.3 图库与检测/OOD 评价（2027.02—04 准备）

```bash
cd 源码
python3 -m perception.gallery_audit /path/to/gallery \
  --json-report results/gallery_audit.json
python3 -m perception.evaluate_predictions predictions.csv \
  --json-report results/detection_metrics.json
```

预测 CSV 至少含 `y_true,y_score`；OOD 可选 `ood_true,ood_score`。
图库退出码 1 表示 `DATA_NOT_READY`，不是程序故障。授权文件可命名为
`AUTHORIZATION.txt` 或 `license.json`，但“文件存在”只做形式检查，仍需人工
核验园主书面授权与使用范围。工具不会生成冒充实拍的图片或未训练的模型权重。

## 0.4 ROS 2/PX4 联调（单机飞行与多机隔离已实测；多机飞行/HITL 待办）

```bash
cd 源码/ros2_ws
colcon build --packages-select mango_injector mango_bridge
source install/setup.bash

# 先只监听，不请求 Offboard、不解锁
ros2 launch mango_bridge bridge.launch.py namespace:=/px4_0 \
  target_system:=1 enable_mission:=false use_sim_time:=true

# 多机模板与逐项清单（先看清单，不要直接启用任务）
bash src/mango_bridge/scripts/start_multi_sitl.sh --checklist
```

**已实测**：px4_msgs v1.15.2 字段/QoS、uXRCE-DDS、`/clock`、odometry→ENU、
Offboard/Arm、四航点/悬停、主动 RTL、落地/disarm 和空中控制器重启保护。
完整证据见 `results/sitl_runs/flight_square_20261211_042211/` 与
`results/sitl_runs/air_restart_20261211_043807/`。

**复跑注意**：
- 实际 ROS 工作区在 ext4 `/home/mango/mango_ros_ws`，PX4 在
  `/home/mango/PX4-Autopilot`；不要在 `/mnt/d` 的中文路径下 colcon/CMake。
- `vehicle_land_detected` 需加入 PX4 v1.15.2 的 `dds_topics.yaml` 并重建；
  否则 ROS 看不到落地确认，控制器不会仅凭 disarm 将 RTL 标记为 COMPLETE。
- source ROS 前不要继承 PX4 venv 的 `PYTHONPATH`；Jazzy setup 与 `set -u`
  不兼容，脚本中应临时 `set +u`。
- 空场景完整任务可用 `scripts/run_sitl_square.sh`；它会重新采样当前 home，
  生成相对高度的一次性航点。不要把生成的航点直接用于果园或真实地块。

**多机隔离已实测**：`results/multi_sitl/check_2_20261211_111801/` 与
`check_3_20261211_112020/` 中，`/px4_0..2` 的 odometry/status/global position
和 `/px4_i/inspection/uav_pose` 均正常，sysid=1/2/3，MAVLink 端口
14580–14582、18570–18572 独立。可用
`bash scripts/run_multi_sitl_check.sh 3 0` 复跑（只启动/只读，不 Arm）。
**多机起飞、编队、冲突消解与协同任务仍未验证**，不与隔离 PASS 混写。

**未完成事项**：多机飞行/协同、HITL/真机、果园内飞行、
UTM→ENU→起飞点→事件坐标配准。坐标配准前，不得把事件库局部 x/y 直接用于
真实航线触发。

## 1. 环境（你执行，脚本已备好）

```powershell
# Windows 11 管理员 PowerShell
powershell -ExecutionPolicy Bypass -File .\源码\scripts\setup_wsl.ps1
# 重启后打开 Ubuntu，创建用户，然后在 Ubuntu 内：
bash /mnt/d/ExperimentTRAE/芒飞有序/源码/scripts/install_ros2_jazzy.sh
bash /mnt/d/ExperimentTRAE/芒飞有序/源码/scripts/setup_px4_gz.sh
bash /mnt/d/ExperimentTRAE/芒飞有序/源码/scripts/verify_stage1.sh
```

`.wslconfig` 当前按 16 GB 机器分配 12 GB；若后续升级到 32 GB，运行脚本时传 `-MemoryGB 20`。
本机 Ubuntu-24.04 已直接导入 D 盘，虚拟磁盘为 `D:\WSL\Ubuntu-24.04\ext4.vhdx`；
重启后可用 `scripts/resume_wsl_after_reboot.ps1` 检查/恢复。新机器若由
`setup_wsl.ps1` 默认装到 C 盘，脚本末尾仍附有迁到 D 盘的可选命令。

算力策略（2026-12-04 定）：不升级本机内存。S0~S2 与日常开发在本机跑；
S3 以后、540 架次对照实验与模型训练按小时租 RTX 4090/3090（预估 800~2000 元/年，
走申报书“服务费”4000），不租包月整机。

## 2. 事件库（已生成，可直接用）

```bash
# 不要重写到 events/out：那里是已归档 v1，旧 manifest 的创建时间/版本需保持不变。
# 需要重新生成时，写到独立的新版本或临时目录：
python3 源码/events/gen_events.py --out 源码/events/out_v2 --lib-version v2
python3 源码/events/validate_events.py 源码/events/out/manifest_v1.json \
  --json-report 源码/results/validate_v1_report.json
```

固定种子 `20261204`，30 组共 3676 条：REAL 2192 / DECOY 1484，五类事件齐全；
虫害/病害/长势全部锚定 `tree_id`，异物/火点允许只给坐标。

**处置策略自 2026-12-10 起分为两个明确版本**：归档 v1 的
`v1_recheck` 保持 `SUSPECTED/UNKNOWN → RECHECK` 不变，旧文件和哈希不得改写；
新生成的 1.1.0 事件库默认 `suspected_spray15`：`SUSPECTED → SPRAY_UP`（剂量因子
1.15，即 +15%），`UNKNOWN → RECHECK`（无自动剂量），`CONFIRMED` 普通事件为
1.40，严重真实事件仍 `STOP/0`。策略与 `dose-v1` 写入 manifest 和每个事件组；
剂量映射见 `events/prescription.py`。需要复现旧策略时显式传
`--generator-version 1.0.0 --disposition-policy v1_recheck`，且只能输出到临时目录。
manifest 记录每组的 seed、条数、分类统计与 sha256，是复现三件套中的事件库部分。

## 3. 地形（公开 GLO-30 已预下载；真实样地边界仍待确认）

数据源纠正：ALOS PALSAR RTC 是雷达后向散射产品，不是高程 DEM。优先使用已下载的
Copernicus GLO-30；ALOS AW3D30/SRTM 可作交叉校验。真实样地 GeoTIFF 到位后：

```bash
sudo apt install gdal-bin python3-gdal
python3 -m pip install -r 源码/dem/requirements.txt

python3 源码/dem/build_terrain.py \
  --dem /mnt/d/ExperimentTRAE/芒飞有序/源码/data/dem/raw/Copernicus_DSM_COG_10_N26_00_E101_00_DEM.tif \
  --source-manifest /mnt/d/ExperimentTRAE/芒飞有序/源码/data/dem/raw/download_manifest.json \
  --bounds 768998.45,2933748.273,769233.45,2934028.273 \
  --heightmap-size 257 \
  --out-dir 源码/dem/out/terrain
# 只有确认这四个数就是真实样地范围后，才在命令末尾加 --bounds-known

python3 源码/dem/check_scene.py 源码/dem/out/terrain/mango_terrain.sdf
gz sim -r 源码/dem/out/terrain/mango_terrain.sdf
```

- `--bounds` 是 UTM 47N 的 `minx,miny,maxx,maxy`，按你实际地块改；
- `--flip-y` 默认开启；若加载后南北颠倒，加 `--no-flip-y` 重跑；
- `--terrace-step 3` 可叠加台地阶坎（阶段二会换成阶坎+树盘的精细模型）；
- 输出 `heightmap.png`（16 位、2^n+1）、`elevation_grid.npz`（供株级采样，
  row0=南/col0=西）、`<name>.sdf`、`<name>_meta.json`；
- 默认 `--flip-y` 只影响 Gazebo 显示高度图，不改变 NPZ 的南首行约定；
  `--no-flip-y` 也不会改变株点采样的南北方向。

## 4. 性能基线

离线生成场景矩阵与绘图：

```bash
python3 源码/bench/gen_scenarios.py --out 源码/bench/scenarios.yaml
python3 -m pip install -r 源码/bench/requirements.txt
python3 源码/bench/plot_envelope.py 源码/results/sitl_benchmark
```

本机 WSL 已验证的单级实跑入口（在 Ubuntu 内执行）：

```bash
bash /mnt/d/ExperimentTRAE/芒飞有序/源码/scripts/run_sitl_bench_tier.sh S0 300 20
bash /mnt/d/ExperimentTRAE/芒飞有序/源码/scripts/run_sitl_bench_tier.sh S1 300 20
bash /mnt/d/ExperimentTRAE/芒飞有序/源码/scripts/run_sitl_bench_tier.sh S2 300 20
```

脚本使用候选 DEM 的 S0（仅地形）、S1（1000 株）、S2（4000 株）世界，
独立 `GZ_PARTITION`、rootfs 和进程组；直接启动绝对路径 world，并以
`PX4_GZ_STANDALONE=1` 连接 PX4。不要改用全局 `pkill -f gz`，以免误杀其他项目。

每级输出 `S<n>_<时间>.csv`、`_summary.json` 和 `S<n>_<时间>_files/` 下的
world SHA256、版本、出生点、GZ/PX4/桥日志。`smoke/`、`cleanup_check/` 是调试
目录，不会被统一报告当成正式结果。

**已测结果**：S0/S1/S2 均为完整 300 s、20 s 预热、280 个有效样本，RTF
均值 1.000、P10 分别 0.9998/0.9998/0.9997；CPU 均值 1.5/8.5/17.9%，
内存峰值 576/854/878 MB。三级 PASS，未触发降级。

**口径限制**：当前正式 S0—S2 是无头 server、静态场景、驱动未发送 Arm 请求/未安排飞行、
无相机/风场/沉积/事件的基线；未直接采集 arming 状态，因此不能写成“已核实未解锁”。
它不是 GUI、实际飞行或 S3—S5 全链路 RTF。世界物理配置的
`real_time_factor=1.0`，因此 RTF≈1 只说明能维持实时目标，不是渲染 FPS
或还有同等性能余量的证明。判定阈值仍为 `rtf_mean ≥ 0.9`；若后续实测 FAIL，
保留结果并由项目负责人决定是否启用 30—50 亩降级预案，不能自行改阈值或把
INVALID 算成 PASS。

## 5. 事件注入器

```bash
cd 源码/ros2_ws
colcon build --packages-select mango_injector
source install/setup.bash

# 时间模式：每 3 s 顺序发一条（阶段一联调）
ros2 launch mango_injector injector.launch.py \
  library:=$PWD/../events/out/events_v1_g01_s20261204.json mode:=time

# 手动模式：答辩演示现场触发
ros2 run mango_injector injector_node --ros-args \
  -p library:=$PWD/../events/out/events_v1_g01_s20261204.json -p mode:=manual
```

手动命令：`list [n]`、`next`、`trigger <event_id>`、`pos <x> <y>`、`status`、`quit`。
发布话题 `/inspection/event`，消息为事件 JSON（`std_msgs/String`），触发记录写入
`triggered_events.jsonl`，便于与 bag 对齐统计。

## 6. 验收清单与状态边界

### 6.1 当前可离线验收

- [x] 事件库 v1 30 组/3676 条哈希与校验通过；同参跨日重跑可复现
- [x] 株级布局/8×8 分块/GLB/SDF 结构与端到端冒烟；核心数据已增加 MySQL 仓储（以测试报告为准）
- [x] 点云合成林分回归、图库缺口审计、检测/OOD 公式测试
- [x] PX4 状态机、坐标转换、注入器去重与配置静态检查
- [x] 以上各项以 `results/midterm_offline_status.json` 的最新完整运行为准；局部测试报告不能替代正式验收

### 6.2 必须在 Ubuntu / 真实输入上验收

- [x] `verify_stage1.sh` 按当前 ext4 工作区修正后 15 PASS / 0 FAIL / 0 WARN
- [x] 空场景 PX4 SITL 能发布 `/clock`，并完成 Offboard/Arm/航点/RTL（有 ULog）
- [x] S0 / S1 / S2 三组 300 s 正式基线有 CSV + summary，包络曲线已出图；仅为无头静态口径
- [x] 公开候选 DEM world 能加载，`check_scene.py` 全过；真实样地南北朝向仍待确认
- [x] 果园 SDF 已在 Gazebo 加载；真实贴图、障碍物、冷启动与事件可达性仍待检查
- [x] 事件注入器与桥接包 `colcon build`，time/pose 实际收发；manual 保留演示步骤
- [x] 单机 Offboard/Arm/航点/悬停/主动 RTL 与空中控制器重启保护（SITL）
- [x] 双机/三机 SITL 话题、命名空间、端口与只读桥接隔离；多机起飞/协同仍未验证，**不等于**航路网/调度算法已完成
- [ ] Pixhawk HITL、基础传感器 MQTT 与资产登记
- [ ] 真实点云与独立真值、实拍图库与授权、独立预测集指标

## 7. 已知待确认

1. **疑似事件处置已于 2026-12-10 由用户确定为“疑似轻度 +15%”**：新库默认
   `SUSPECTED → SPRAY_UP/1.15`，未知仍复检；旧 v1 保持 `RECHECK`。技术方案和规划书
   仍有旧句，且同名 Word 副本尚未确认权威版本，因此正式文档暂未覆盖，待确认后统一。
2. 旧事件库的 `470000/2930000`、`235×280 m` 是占位值；约略坐标 26.5°N/101.7°E
   实际对应 UTM47N 约 `769116/2933888`，两者不一致。已下载的 GLO-30 候选范围
   `768998.45,2933748.273,769233.45,2934028.273` 仅用于管线测试，需按真实地块替换；
   `--bounds-known` 只有在范围核实后才能使用。
3. 现有事件 `z` 为占位匀坡高程；真实 DEM 到位后需重新采样并核对事件坐标。
4. 地形朝向北南仍需结合已确认样地或已知控制点核对；不能因 Gazebo 已出 `/clock` 就认定朝向正确。若确认导出上下颠倒，再按 `dem/build_terrain.py` 的参数说明调整并重新校验，不要直接手改 PNG。
5. 调参期不要升级 ROS 2 / Gazebo / PX4 版本矩阵。
6. ROS 局部 ENU 与 UTM/起飞点尚未配准；完成前不能直接用事件局部 x/y 触发真实航线。
7. 当前场景是参数化低模，不含真实实拍贴图、精细台地阶坎与全部障碍物；
   点云单木分割在复杂重叠树冠和真实山地林分上的效果尚未验证。
