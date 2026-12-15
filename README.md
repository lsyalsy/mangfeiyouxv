# “芒”飞有序

攀西山地芒果园低空航路网优化推演与数字孪生调度平台，大学生创新创业训练计划 · 创新训练项目 · 校级。

项目目标是在电脑中构建一座约 100 亩、约 4000 株的山地芒果园数字孪生体，面向“巡检—飞防—运输”多任务研究低空航路网优化与多机调度，并以 Gazebo + PX4 SITL 为主线开展仿真推演；配套 Web 平台、MySQL 数据管理与离线验收测试。

> 仿真与合成数据结论不等同于真实果园、实机或已验收的作业结论。项目边界、版本锁定和当前状态以 `项目设计文档/`、`源码/README.md`、`PROJECT_MEMORY.md` 与 `云端运行交接.md` 为准。

## 仓库范围

本仓库以**核心源码与项目文档**为主，便于代码浏览、版本管理与协作。为保证仓库轻量，以下大体积或本机专用内容**未纳入**：

- `3D资源/`、所有 `*.blend/*.blend1`（体积大，仅重新导出场景时需要）；
- `源码/data/` 的 DEM 高程数据、`源码/scene/assets/` 场景素材库、`源码/scene/showcase/` 的模型与渲染产物；
- `源码/results/` 下各次运行明细、ULog、rootfs、日志与截图（仅保留 `results` 顶层核验报告）；
- `node_modules/`、`.pydeps/`、`.tools/`、`build/install`、缓存与临时目录；
- 本地密钥与数据库密码文件（`control_token`、MQTT token、`mysql.env.local.cmd`）。

完整场景素材、演示资产与云端部署分卷包保留在项目本机工作目录中。

## 目录结构

| 路径 | 内容 |
|---|---|
| `项目设计文档/` | 申报书、技术方案、规划书、答辩材料、图与旧版存档；正式 Word 位于 `项目设计文档/Word/` |
| `源码/scene/` | DEM 地形采样、果园布局、GLB/SDF 场景生成、MySQL 株级数据；`showcase/` 仅保留脚本与清单 |
| `源码/events/` | 事件库生成器、校验器与 v1 数据 |
| `源码/bench/` | 性能基线场景矩阵与采集/绘图脚本 |
| `源码/pointcloud/`、`源码/perception/` | 点云处理、图库审计与检测/OOD 评价 |
| `源码/ros2_ws/src/` | ROS 2 事件注入器与 PX4 桥接（`mango_injector`、`mango_bridge`） |
| `源码/webplatform/` | MySQL 连接、模式、认证授权与业务仓储 |
| `源码/platform/` | Web 平台服务端与 React/Vite 前端源码 |
| `源码/scripts/`、`源码/tests/` | 环境、联调、离线验收脚本与回归测试 |
| `.trae/specs/` | 项目规格与审查记录 |

## 快速开始

```powershell
# 离线验收（按 源码/README.md 准备 Python 依赖；仓库未附带大体积数据）
D:\SoftWare\Anaconda\anaconda\envs\trae_env\python.exe 源码\scripts\verify_offline.py
```

- 各模块用法、依赖与验收口径见 `源码/README.md`。
- Web 平台启动与 MySQL 环境变量配置见 `源码/platform/使用说明.md`；需自行设置 `MANGO_MYSQL_*`，仓库不保存真实密码。
- ROS 2 / Gazebo / PX4 版本锁定与联调步骤见 `源码/README.md` 和 `云端运行交接.md`；需要 Ubuntu 24.04 + ROS 2 Jazzy + Gazebo Harmonic + PX4 v1.15.2。
- 尚未纳入仓库的场景素材、DEM 与前端 public 资源，请在运行完整仿真/平台前从本机完整包中补齐。

## 文档口径

- 三份正式 Word 文档冲突时，以 `项目设计文档/Word/芒飞有序_项目申报书.docx` 当前版为准；
- 技术细节查 `项目设计文档/Word/芒飞有序_技术方案.docx`，进度与叙述查规划书；
- 当前边界、状态与后续计划以 `PROJECT_MEMORY.md` 和 `云端运行交接.md` 为准。
