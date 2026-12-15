# 阶段一实跑与中期前闭环补全 — 需求说明

## Overview
- **Summary**：在已通过的 119 项离线测试和 4000 株结构场景基础上，补齐公开 DEM 真实数据入口、已确认的事件处置新策略、WSL/Ubuntu/ROS 2/Gazebo/PX4 环境，并尽可能完成真实仿真构建、地形加载、SITL、性能基线和 ROS 2 联调。
- **Purpose**：把“离线准备完成”推进到“目标环境可运行、真实公开数据可追溯、仿真结果有实测证据”，为 2027 年 1—4 月中期任务解除环境与基础链路阻塞。
- **Target Users**：项目负责人、场景/点云成员、感知成员、PX4/ROS 2 联调成员。

## Goals
- 保持旧事件库 v1 字节级可复现，同时按用户新决定提供“疑似轻度增量 +15%”的新策略版本。
- 获取并处理公开 Copernicus GLO-30 真实 DEM，跑通 GeoTIFF→高程网格→Gazebo 地形管线；未经核实的坐标只能标为候选区域，不得冒充真实样地。
- 在 D 盘优先配置 WSL2/Ubuntu 24.04，安装并验证锁定的 ROS 2 Jazzy、Gazebo Harmonic、PX4 v1.15.2 与构建依赖。
- 实际完成 colcon 构建、事件注入/桥接话题验证、PX4 SITL 基础飞行和 S0—S2 性能测试；保存日志、配置、版本与机器可读结果。
- 更新统一验收报告，明确已实测、未实测、外部数据/硬件阻塞及下一步解除条件。

## Non-Goals
- 不把 26.5°N/101.7°E 附近的公开 DEM 称为已确认样地，不虚构地块边界、面积、行向、真实障碍物或实拍贴图。
- 不生成或冒充实拍图库、真实点云真值、检测/OOD 模型精度、HITL 或多机飞行结果。
- 不提前实现 2027 年 5 月后的完整航路网优化、NSGA-II 多机调度、冲突消解、动态重调度及 540 架次正式对照实验。
- 不升级既定版本矩阵，不修改系统级 PowerShell 执行策略，不采购或操作真机/硬件。
- 不在本轮擅自覆盖多个同名正式 Word 文档；处置口径的文档副本差异另行列出，待确认权威文件后同步。

## Background & Context
- 2026-12-10 在当前 Windows 环境实跑 `scripts/verify_offline.py`：119 项 unittest OK，点云合成与空图库冒烟符合预期，报告仍列出 11 项外部阻塞。
- 已有 4000 株合成场景：96 个 8×8 块、192 个合并 GLB、SQLite 与 3676 事件，结构校验通过；尚未经 Gazebo 实际加载。
- 当前机器为 Windows 11 Build 26300、16 GB RAM、RTX 4060 Laptop；C/D 盘均有充足空间，HypervisorPresent=True，WSL 尚未安装；当前 PowerShell 非管理员。
- 用户已授权安装完整 WSL/Ubuntu/ROS 2/Gazebo/PX4 环境；如涉及 UAC、重启或 sudo 密码，需要用户配合。
- 用户决定疑似事件采用“轻度 +15%”，未知仍上报/复检，严重或已确认停喷规则保持不变。旧 v1 事件库及哈希是归档基线，不能被新策略原地改写。
- 技术方案旧表同时存在“疑似待复核、不自动增量”和“疑似/轻度 +15%”两种表述；本轮以用户最新决定为准修改软件默认策略，正式 Word 暂不覆盖。
- ASF ALOS PALSAR RTC 12.5 m 是雷达后向散射产品而非高程 DEM；公开无需账号的 Copernicus GLO-30 可作为本轮真实地形来源。
- 101.7°E、26.5°N 位于 UTM 47N；该坐标和 470000/2930000、235×280 m 均不能自动视为真实地块边界。

## Functional Requirements
- **FR-1 事件策略版本化**：保留 v1 的 `SUSPECTED→RECHECK` 重放与校验；新生成的事件库使用明确的新策略，`SUSPECTED→SPRAY_UP`，`UNKNOWN→RECHECK`，`CONFIRMED` 保持增量/停喷规则；manifest 记录策略与生成器版本。
- **FR-2 处方剂量映射**：提供独立、可测试的纯函数映射，疑似增量为 1.15，已确认普通增量为 1.40，停喷为 0，复检/未知不得被误写成已自动增量；映射不依赖 ROS。
- **FR-3 公开 DEM 获取与来源门禁**：提供 GLO-30 瓦片下载/拼接/裁剪说明或脚本，记录 URL、瓦片、下载时间、sha256、坐标、许可与 `SITE_UNCONFIRMED` 状态；没有真实样地确认时不得标记 `BOUNDS_KNOWN`。
- **FR-4 真实地形处理**：用 GDAL 将候选 GeoTIFF 裁剪/重投影到 EPSG:32647，导出 heightmap、SDF 与株级采样 NPZ，并通过现有地形校验；保留来源、范围、NoData 与分辨率信息。
- **FR-5 目标环境**：WSL2/Ubuntu 24.04 可进入，ROS 2 Jazzy、Gazebo Harmonic、GDAL、PX4 v1.15.2 及编译依赖版本可查询；发行版虚拟磁盘和 PX4/工作区优先放 D 盘。
- **FR-6 ROS 2 包构建**：`mango_injector`、`mango_bridge` 及匹配的 `px4_msgs` 在目标工作区完成 colcon 构建；launch、参数、消息字段和 QoS 与实际版本匹配。
- **FR-7 SITL 与话题链路**：至少完成一次无界面或 GUI 可用的 PX4 SITL 启动、`/clock`/里程计确认、Offboard/Arm/航点/悬停/RTL 验证；若安全状态或 PX4 接口阻止起飞，保留失败证据并停止在解锁前，不得伪造飞行通过。
- **FR-8 性能基线**：对 S0、S1、S2 使用相同采集口径记录 RTF、 wall time、CPU/内存与场景规模；无有效 `/clock` 或仿真未运行时不得产生 RTF=数值的假报告。S2 不达标时明确触发 30—50 亩降级决策，而不是修改阈值。
- **FR-9 状态汇总**：统一报告区分 `PASS`、`FAIL`、`BLOCKED_EXTERNAL`、`PENDING_USER`，记录命令、日志、版本、输入哈希和仍需人工完成的事项。

## Non-Functional Requirements
- **NFR-1 不破坏归档**：现有 `events/out/` 30 组 v1 JSON、manifest 和校验报告保持不变；旧 v1 重放仍逐字节一致。
- **NFR-2 可复现**：新事件库同参跨进程字节一致；DEM 与仿真报告保存输入来源/哈希、版本和参数；性能结果不得挑选最好一次冒充全部。
- **NFR-3 安全**：真实飞行只在 PX4 SITL 中进行；先监听后解锁，先单机后多机；未完成坐标配准前禁止把事件局部坐标直接作为真实地块航线。
- **NFR-4 资源可控**：16 GB 内存下限制 WSL 内存与并行编译任务；优先 headless、低分辨率和 S0—S2，不盲目启动 S3—S5 或 GPU 训练。
- **NFR-5 可交接**：所有实际执行的安装、构建、飞行和性能命令有日志；README 区分 Windows 离线、WSL 实跑、真实数据替换与硬件待办。
- **NFR-6 文档诚实**：候选 DEM、合成果树、真实 DEM、真实样地、真实精度分别标记；不自动填写中期完成率。

## Constraints
- **Technical**：Ubuntu 24.04、ROS 2 Jazzy、Gazebo Harmonic（gz-sim 8）、PX4 v1.15.x、Python 3.12/3.10 按系统适配；不得为绕过问题升级到未锁定版本。
- **Business**：不采购整机；硬件资产归学校；真实实拍需园主书面授权；不开展现场测绘；本轮不改动正式申报书格式与字数。
- **Environment**：当前无管理员会话，WSL 安装需要 UAC，首次安装可能重启；Ubuntu 软件安装需要用户 sudo 密码；GitHub/ROS 源可能受网络影响。
- **File rules**：代码放 `源码/`；大型 DEM/构建缓存/WSL 虚拟磁盘不放系统盘和第三方依赖目录；规格记录放本 spec 目录；不向项目根目录倾倒临时文件。
- **Authority**：三份正式 Word 如发生冲突仍以当前申报书为准；本轮不自动判断多个同名副本中哪一份是最终报送版。

## Assumptions
- 用户允许安装完整环境，但 UAC、重启和 sudo 交互仍由用户本人完成。
- 公开 GLO-30 瓦片可覆盖约 26.5°N、101.7°E；该区域只用于开发与管线验证，真实样地可能位于其他地块。
- 若 WSL2 因虚拟化、权限或重启暂不可用，Windows 侧策略与 DEM 下载/结构验证可先行，Ubuntu 验收保持阻塞。
- 若 PX4/Gazebo 编译或 GPU 渲染在 WSL 中不可用，可完成编译和无界面冒烟，但不得声称 GUI、RTF 或飞行指标通过。
- 疑似“轻度”暂以 `SUSPECTED` 映射 +15%；严重程度与“轻度”的进一步自动分级沿用现有 severity 字段，不在本轮训练识别模型。
- `UNKNOWN` 保持 RECHECK，不自动增量；若后续导师要求未知也停喷，需要另行变更规则和文档。

## Acceptance Criteria

### AC-1: 新旧事件处置策略兼容且可复现
- **Type**: `rule`
- **Given**：归档 v1 manifest、同一种子配置以及新策略参数。
- **When**：分别校验/重放 v1，并生成临时或 v2 事件库，再执行剂量映射测试。
- **Then**：v1 全部哈希与旧规则校验不变；新库 SUSPECTED 为 SPRAY_UP 且 manifest 记录新策略，UNKNOWN 仍 RECHECK；1.15/1.40/0 等剂量映射与已知输入一致，同参重跑字节一致。
- **Pass Condition**：新增回归与全量离线测试通过，v1 文件 sha256 未改变。
- **Evidence**：测试输出、v2 manifest/事件抽样、v1 哈希复核、统一验收 JSON。

### AC-2: 真实公开 DEM 可追溯且不冒充确认样地
- **Type**: `rule`
- **Given**：约 26.5°N、101.7°E 的候选区域和公开 GLO-30 数据。
- **When**：下载并处理至少一个真实覆盖瓦片，执行坐标、NoData、高程采样、heightmap/SDF 引用与来源检查。
- **Then**：输出能由 GDAL 读取，坐标系/范围/分辨率/哈希可查；来源标记为 `PUBLIC_DEM_SITE_UNCONFIRMED`，未设置 `bounds_known=true`，报告不把候选区域写成真实样地。
- **Pass Condition**：真实 GeoTIFF 处理与现有地形校验通过；若下载或网络失败，本项为 blocked 而非伪造通过。
- **Evidence**：DEM 元数据、下载清单与 sha256、GDAL 命令日志、NPZ/SDF 校验结果。

### AC-3: 锁定版本的 Ubuntu 仿真环境实际可用
- **Type**: `rule`
- **Given**：用户完成 UAC/重启/sudo 配合，网络可访问 Ubuntu、ROS、GitHub/PX4 源。
- **When**：进入 WSL/Ubuntu 执行版本查询、ROS rclpy、gz sim、GDAL 与 PX4 二进制检查。
- **Then**：系统为 Ubuntu 24.04，ROS Jazzy/Gazebo Harmonic 可用，PX4 v1.15.2 SITL 已编译；WSL 内存和磁盘位置有记录，未修改 PowerShell 执行策略。
- **Pass Condition**：`verify_stage1.sh` 无环境/构建类 FAIL；若需要用户重启或密码，则记录 `PENDING_USER`/`BLOCKED_EXTERNAL`，不得标记通过。
- **Evidence**：wsl 发行版与 `.wslconfig`、版本命令输出、构建日志、阶段一验收报告。

### AC-4: ROS 2 包与 PX4 基础链路通过实机软件在环验证
- **Type**: `rubric`
- **Dimension**：从构建到话题、安全状态和飞行证据的链路完整性。
- **Scale**：1-5。
- **Anchors**：1 = 仍只有 Windows 静态检查；3 = colcon 构建通过且话题可收发，但未完成起飞/航点/RTL；5 = 匹配的 px4_msgs/QoS、桥接和注入器实际运行，单机完成受控 SITL 任务与失效保护验证，日志齐全并明确多机/HITL 边界。
- **Pass Threshold**：>=4。
- **Evidence**：colcon 日志、ros2 topic/启动日志、PX4 飞行日志或 bag、状态机事件、失败时的阻塞原因。

### AC-5: S0—S2 性能基线真实且判定诚实
- **Type**: `rule`
- **Given**：同一 WSL/PX4/Gazebo 环境、固定场景参数与采集时长。
- **When**：分别运行 S0、S1、S2 并调用现有采集/绘图/判定脚本。
- **Then**：每个有效 run 有仿真时间、wall time、RTF、CPU/内存和退出状态；无 `/clock` 或异常退出标记无效；结果按阈值判定，未达标返回非零并保留原始数据。
- **Pass Condition**：至少 S0/S1 有可比较的有效结果，S2 已实际运行或记录明确的资源/崩溃阻塞；不得把未运行写成 RTF≥0.9。
- **Evidence**：各 tier 的 summary/CSV/日志、包络图或未出图原因、机器可读状态。

### AC-6: 中期前状态与后续替换步骤可交接
- **Type**: `rubric`
- **Dimension**：状态透明与可复现交接。
- **Scale**：1-5。
- **Anchors**：1 = 只有零散命令；3 = 有安装和测试记录但失败/阻塞不清；5 = README 给出已执行命令、真实数据替换、复现入口、日志位置和所有外部阻塞，报告不伪造完成率或真实指标。
- **Pass Threshold**：>=4。
- **Evidence**：更新后的 README、状态 JSON、日志索引和独立复核报告。

## Open Questions
- [ ] 真实样地的权威边界、原点、行向和授权仍待项目负责人/园主确认；候选 DEM 不能解除该问题。
- [ ] 多个同名正式 Word 副本内容/哈希不同，哪一份为当前报送版需后续确认；本轮不覆盖。
- [ ] 若 S2 未达到 RTF≥0.9，是否正式采用 30—50 亩降级方案需项目负责人和导师决定。
- [ ] Pixhawk/ESP32/树莓派到货时间、固件版本和资产登记状态待确认。
- [ ] 疑似 +15% 已由用户本轮决定；是否同步修改技术方案、规划书及项目记忆中的旧句，待确认权威文档副本后执行。
