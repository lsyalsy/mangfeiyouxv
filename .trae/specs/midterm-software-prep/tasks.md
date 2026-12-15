# 中期前软件准备包 — 实施计划

## Task 1: 建立离线测试基线并修复事件库复现
- **Status**: `completed`
- **Completion Evidence**:
  - `tests/test_events.py` 6 项通过：旧 v1 30 组逐字节重建、跨进程默认 manifest 一致、非法参数拒绝、校验器及重复 ID 报告。
  - `events/gen_events.py` 默认日期固定 `20261204`，默认不写 `created_at`；旧 v1 使用 `generator_version=1.0.0` 与原创建时间可精确重建。
  - 实际命令 `python -m unittest tests.test_events -v` 通过；现有 v1 文件未改写。
- **Priority**: high
- **Depends On**: None
- **Description**:
  - 增加 `源码/tests/` 测试骨架与事件库回归测试。
  - 默认事件日期固定为 `20261204`，manifest 不再写当前时间；保留显式 `--date` 与 `--created-at` 兼容入口。
  - 不修改 `源码/events/out/` 现有 v1 数据；验证 30 个组哈希与 manifest 一致。
- **Acceptance Criteria Addressed**: AC-1, AC-7
- **Test Requirements**:
  - `rule` TR-1.1：同参跨进程/跨日重生成的两组 JSON 与 manifest 字节一致。
  - `rule` TR-1.2：现有 v1 30 个事件组 sha256 全部匹配，校验器零错误。
  - `rule` TR-1.3：非法比例、半径、组数等参数以非零退出码拒绝。

## Task 2: 实现地形采样门禁与 SQLite 数据底座
- **Status**: `completed`
- **Completion Evidence**:
  - `scene/terrain_grid.py` 支持 NPZ/ASC、南首行约定、双线性采样、来源/原点状态与哈希；`dem/build_terrain.py` 导出兼容 NPZ，并增加 `--bounds-known`。
  - `scene/db.py` 直接从 Schema.md 提取 10 表 DDL；20 株与 4000 株实际导入均通过 `foreign_key_check=[]`、`integrity_check=ok`。
  - `tests/test_scene.py` 地形/数据库用例及 `tests/test_dem.py` 通过；无地形且未显式合成时拒绝生成。
- **Priority**: high
- **Depends On**: Task 1
- **Description**:
  - 新增 `源码/scene/terrain_grid.py`：读取真实 DEM 管线导出的高程网格/NPZ/ASC，双线性采样，提供合成坡地生成器。
  - 新增 `init_db.py`：从数据模型 Schema 文档提取并执行核心 DDL，导入 plot/tree/event，执行 `foreign_key_check`、`integrity_check` 与计数核对。
  - 明确局部坐标与 UTM 原点的元数据，不把占位原点写成真实坐标。
- **Acceptance Criteria Addressed**: AC-2, AC-3
- **Test Requirements**:
  - `rule` TR-2.1：已知平面/坡面的株点高程采样误差 <0.01 m。
  - `rule` TR-2.2：未显式允许合成时，缺失真实 DEM 输入返回退出码 2；合成来源在 manifest 中为 `SYNTHETIC_TEST`。
  - `rule` TR-2.3：SQLite 外键、CHECK、主键和导入计数测试通过，非法 event/tree 被拒绝。

## Task 3: 实现单株布设、8×8 分块与 GLB/SDF 场景生成
- **Status**: `completed`
- **Completion Evidence**:
  - 实际生成 `results/orchard_synthetic_4000/`：4000 唯一 ID、96 块、192 个合并 GLB、97 个 SDF 模型、194 个 URI、4000 树 + 3676 事件入库，约 13.7 MB；全部 GLB 结构校验和 SDF 资产存在性检查通过。
  - `tests/test_scene.py` 9 项通过，覆盖 4000 布局、事件 ID 一致、小场景端到端、障碍、复现、非法参数。
  - 修复树干参数名、NORMAL 包围盒误判、accessor 越界判断、SDF 缺失系统插件、DEM 南北采样翻转。
  - 98.7 亩按“约100亩”处理；小于95亩才标小测试地块。`SYNTHETIC_TEST` 与真实 DEM 严格区分；Gazebo 实际加载仍待 Ubuntu。
- **Priority**: high
- **Depends On**: Task 2
- **Description**:
  - 新增 `build_orchard.py`：生成 3×4 或 4×5 规则布设、树高/冠幅/健康扰动、唯一 ID、block_id、CSV/SQLite。
  - 实现无第三方建模依赖的二进制 glTF 2.0 写出，按 8×8 合并视觉几何；每块生成独立 GLB，碰撞用简化圆柱并写入 SDF。
  - 支持障碍物基元、静态实体计数、场景 manifest、输入/输出哈希和真实/合成来源标记。
  - 提供小规模演示配置；4000 株做布局与分块回归，不强制在 Windows 生成全部重资产。
- **Acceptance Criteria Addressed**: AC-2, AC-3, AC-7
- **Test Requirements**:
  - `rule` TR-3.1：4000 个布局点 ID 唯一，8×8 block 编号与行列对应，株距/行距误差符合配置。
  - `rule` TR-3.2：小规模场景的 GLB 可被二进制解析，accessor/bufferView 长度自洽；SDF XML 可解析且每个 URI 文件存在。
  - `rule` TR-3.3：树模型按块合并，视觉节点数等于块数而非株数；碰撞几何使用圆柱。
  - `rule` TR-3.4：相同种子和参数生成的属性表/manifest 核心字段可复现。

## Task 4: 实现点云预处理、单木分割、冠层反演与评测
- **Status**: `completed`
- **Completion Evidence**:
  - `pointcloud/` 实现 XYZ/CSV/PLY、体素/离群处理、地面归一化、峰值分割、逐株参数、匈牙利匹配与 CLI。
  - `python -m unittest tests.test_pointcloud -v`：25 项通过。
  - 实际合成 16 株：TP=16/FP=0/FN=0、F1=1.0、树高相对误差中位数 0.7647%；`results/pointcloud_synthetic.json` 明确 `SYNTHETIC_TEST`，真实精度 `BLOCKED_EXTERNAL`。
  - TR-4.3 自评 5/5：逐株参数、TP/FP/FN、匹配明细、误差分布、输入哈希与来源标记齐全。
- **Priority**: high
- **Depends On**: Task 1
- **Description**:
  - 新增 `源码/pointcloud/`：XYZ/CSV/PLY 读取、体素下采样、地面归一化、CHM 局部峰值分割、点归属、树高/冠幅/体积估算。
  - 提供带真值的合成点云生成器与批量评测：匹配 TP/FP/FN、F1、树高/冠幅误差。
  - 真实 LAS/LAZ/Open3D 作为可选后端；缺依赖时给出明确提示。
- **Acceptance Criteria Addressed**: AC-4
- **Test Requirements**:
  - `rule` TR-4.1：合成分离林分测试 F1 ≥0.90，树高相对误差中位数 ≤10%，输出含 `SYNTHETIC_TEST`。
  - `rule` TR-4.2：空点云、无树点、非法坐标和不存在文件有可读错误及非零退出码。
  - `rubric` TR-4.3：输出可追溯性；scale 1-5；1=只有总数，3=有逐株结果但无匹配明细，5=逐株参数+TP/FP/FN+误差分布+输入哈希+真实/合成标记；阈值 ≥4。

## Task 5: 实现实拍图库审计与检测/OOD 指标计算
- **Status**: `completed`
- **Completion Evidence**:
  - `perception/gallery_audit.py`、`evaluate_predictions.py` 实现 YOLO 配对/授权/重复/跨集合泄漏检查与检测/OOD 指标。
  - `python -m unittest tests.test_perception -v`：25 项通过；AUROC 由手算向量与已保存的随机交叉检查测试覆盖（R1/F8 指出“1208”这一额外数量未单独留痕，因此不把该次数作为验收证据）。
  - 实际空图库报告 `results/gallery_gap.json`：`DATA_NOT_READY`，PEST/DISEASE 各缺 500、GROWTH 300、FOREIGN 200、FIRE 100、OOD 300，授权缺失；未生成虚假图片或指标。
- **Priority**: medium
- **Depends On**: Task 1
- **Description**:
  - 新增 `源码/perception/gallery_audit.py`：扫描图片与 YOLO 标签，按类别统计数量、检查配对、重复/泄漏清单和授权状态，输出缺口报告。
  - 新增 `源码/perception/evaluate_predictions.py`：从 CSV 计算 TP/FP/FN、precision/recall/F1、负样本虚警率、OOD AUROC 与阈值覆盖率。
  - 不下载或生成冒充实拍的图片，不生成未训练的模型权重。
- **Acceptance Criteria Addressed**: AC-5
- **Test Requirements**:
  - `rule` TR-5.1：已知预测向量的 precision/recall/F1/FPR/AUROC 与手算结果误差 <1e-9。
  - `rule` TR-5.2：空图库返回“数据未就绪”和各类缺口，不输出达标结论；缺授权单独标记。
  - `rule` TR-5.3：重复图片/跨集合泄漏与孤立标签可被检出。

## Task 6: 补齐 ROS 2/PX4 中期联调代码与多机配置
- **Status**: `completed`
- **Completion Evidence**:
  - 新增 `ros2_ws/src/mango_bridge/`：offboard 节点、NED↔ENU、任务状态机、位姿桥接、ros_gz YAML、launch、示例航点和多机脚本；注入器增加去重纯函数。
  - `python -m unittest tests.test_ros2_logic -v`：31 项通过；12 个 ROS Python 文件 AST 解析通过。
  - TR-6.3 自评 5/5：包结构、参数/航点、安全状态、桥接、多机模板和 Ubuntu 清单齐全。
  - **边界**：colcon/px4_msgs/QoS、SITL/HITL、多机起飞、坐标配准均为 `PENDING_UBUNTU`，没有声称飞行通过。
- **Priority**: high
- **Depends On**: Task 1
- **Description**:
  - 新增或扩展 `源码/ros2_ws/src/`：PX4 offboard 航点节点、任务状态机纯逻辑模块、VehicleOdometry→PoseStamped（NED→ENU）桥接、ros_gz 桥接 YAML。
  - 支持命名空间、参数化话题、航点 JSON、到位判定、悬停、超时、返航；提供多机 SITL 会话脚本与联调清单。
  - 对现有注入器补充可独立测试的距离触发/去重逻辑，避免重复发布同一事件。
  - 未在 Ubuntu 构建和飞行前，所有结果保持 `PENDING_UBUNTU`。
- **Acceptance Criteria Addressed**: AC-6
- **Test Requirements**:
  - `rule` TR-6.1：所有 Python 文件通过语法编译，包配置/launch/YAML/JSON 可解析。
  - `rule` TR-6.2：航点状态机的到位、悬停、超时、返航与事件去重单元测试通过；NED→ENU 转换已知点正确。
  - `rubric` TR-6.3：交接完整性；scale 1-5；1=伪代码，3=可阅读但难运行，5=包结构/参数/安全逻辑/桥接/多机说明/外部验收齐全；阈值 ≥4。

## Task 7: 统一离线验收、使用文档与中期前状态报告
- **Status**: `completed`
- **Completion Evidence**:
  - 实际运行 `python scripts/verify_offline.py`：**Ran 100 tests, OK**；点云合成与空图库冒烟均符合预期，退出码 0。
  - `results/midterm_offline_status.json` 列出 AC-1~AC-7 证据与 11 项外部阻塞；中期完成率保持 `null`，不自动估算。
  - `README.md` 已增加场景/点云/图库/ROS 命令、真实数据替换步骤和状态边界；`requirements-offline.txt` 固定离线依赖。
  - TR-7.3 自评 5/5：新成员可从一键验收进入各模块，并清楚区分离线通过与真实/Ubuntu 待验收。
- **Priority**: high
- **Depends On**: Task 2, Task 3, Task 4, Task 5, Task 6
- **Description**:
  - 新增 `源码/scripts/verify_offline.py`：发现并运行全部 `unittest`，执行小规模端到端冒烟，生成 `源码/results/midterm_offline_status.json`。
  - 更新 `源码/README.md`：新增模块用法、依赖边界、真实数据替换步骤和外部验收清单；增加中期前任务—产物—状态对照表。
  - 生成的状态报告区分 `OFFLINE_PASS`、`BLOCKED_EXTERNAL`、`PENDING_UBUNTU`，不填写虚构完成率。
- **Acceptance Criteria Addressed**: AC-7
- **Test Requirements**:
  - `rule` TR-7.1：一条命令在当前 Anaconda Python 下退出码 0，全部离线测试通过；故意存在失败测试时返回非零（可用临时单元测试验证）。
  - `rule` TR-7.2：报告包含 AC-1~AC-7 的证据路径及至少 6 项外部阻塞的原因/解除条件。
  - `rubric` TR-7.3：交接可读性；scale 1-5；1=命令零散，3=有用法但状态不清，5=新成员可按步骤替换真实输入并知道哪些结果仍待实测；阈值 ≥4。

## Task 8: 独立复核与问题修复
- **Status**: `completed`
- **Completion Evidence**:
  - R1~R4 共 11 项问题（含安全分支、复现校验、ASC、事件导入、glTF 轴向、局部报告、空中重启、未知 armed、时间基准和畸形输入）均已物化为 I-1~I-11 并修复。
  - R5 独立复核结果 `pass`，无 actionable/advisory；实跑 115 项 unittest OK。详见 `review.md`。
- **Priority**: high
- **Depends On**: Task 7
- **Description**:
  - 队列完成后由独立上下文按 spec/tasks 复核代码、测试与证据。
  - 所有 actionable finding 转为修复任务并回归，直至 Review pass。
- **Acceptance Criteria Addressed**: AC-1~AC-7
- **Test Requirements**:
  - `rule` TR-8.1：每项 AC 都有独立复核证据，无伪造运行结果。
  - `rule` TR-8.2：复核发现的 actionable 问题全部关闭并留痕。

## Issue I-1: 已解锁且无有效里程计时必须请求 RTL
- **Status**: `completed`
- **Completion Evidence**: `WAIT_ODOM` 现在优先处理本帧/历史 armed 且定位无效的情况，首次更新即进入 RTL 且不发位置设定点；未解锁仍等待。`tests/test_ros2_logic.py` 34 项通过，其中新增 3 个回归。
- **Priority**: high
- **Depends On**: Task 6
- **Discovered By**: Review R1 / F1
- **Description**:
  - `MissionState.WAIT_ODOM` 首次无 odom 时提前返回，即使 `armed=True` 也不请求 RTL。必须在等待定位分支前处理“已解锁但定位失效”，并验证不依赖后续 tick 才触发。
- **Acceptance Criteria Addressed**: AC-6
- **Test Requirements**:
  - `rule` TR-I-1.1：`armed=True` 且无新鲜 odom 的首次更新产生 RTL action/状态；`armed=False` 仍保持等待且不解锁。
  - `rule` TR-I-1.2：现有起飞前等待、定位恢复和失效保护测试全部通过。

## Issue I-2: 防止 README 引导覆盖旧 v1 事件库
- **Status**: `completed`
- **Completion Evidence**: README 重生成示例改为 `events/out_v2 --lib-version v2`，明确 `events/out` 归档只读；旧 v1 全部哈希保持不变。
- **Priority**: medium
- **Depends On**: Task 7
- **Discovered By**: Review R1 / F2
- **Description**:
  - README 第 2 节示例 `--out 源码/events/out` 会改写已归档 v1 manifest。改为独立临时/新版本目录，并明确旧库只读；生成器增加可选的覆盖保护或文档警示。
- **Acceptance Criteria Addressed**: AC-1, AC-7
- **Test Requirements**:
  - `rule` TR-I-2.1：README 不再包含直接写 `events/out` 的重新生成命令；现有 v1 哈希保持不变。

## Issue I-3: 完整校验事件 manifest 与复现配置
- **Status**: `completed`
- **Completion Evidence**: 校验器新增 groups 数量/重复文件/seed 序列/lib_version/totals 校验；生成器新版记录 `tree_count`，1.0.0 保持旧配置结构以逐字节重建。`tests/test_events.py` 8 项通过，含缺组与错 totals 负向用例。
- **Priority**: medium
- **Depends On**: Task 1
- **Discovered By**: Review R1 / F3
- **Description**:
  - `check_manifest` 未核对 groups 数量、totals、seed/lib_version 和关键配置；缺组可能零错误。生成配置补入 `tree_count`，同时保持旧 v1 可精确重建（旧 manifest 缺字段时按兼容策略处理）。
- **Acceptance Criteria Addressed**: AC-1
- **Test Requirements**:
  - `rule` TR-I-3.1：删除/新增/替换一个登记组、改错 totals/seed/lib_version 均返回非零并进入 JSON errors。
  - `rule` TR-I-3.2：现有 v1 仍通过且可按旧参数精确重建；新 manifest 配置包含 `tree_count`。

## Issue I-4: 修复无 NODATA 的 ASC 头部解析
- **Status**: `completed`
- **Completion Evidence**: 头部按首个非头部数据行终止，NODATA 可省略；`test_asc_two_by_two_with_and_without_nodata_header` 验证两种格式及高程/范围，场景 13 项测试通过。
- **Priority**: medium
- **Depends On**: Task 2
- **Discovered By**: Review R1 / F4
- **Description**:
  - 读取 ASC 时不应以“识别满 6 个字段”为停止条件；应在 `cellsize` 后结束头部，允许省略 NODATA。
- **Acceptance Criteria Addressed**: AC-3
- **Test Requirements**:
  - `rule` TR-I-4.1：无 NODATA 的标准 2×2 ASC 能读取为正确高程和尺寸；含 NODATA 的旧格式仍兼容。

## Issue I-5: 事件先校验 plot/基础约束再处理缺树，并汇总真实 seed/version
- **Status**: `completed`
- **Completion Evidence**: 缺树跳过前先校验 plot 一致性、必填字段、category/truth/severity/disposal/action/status；新增非法事件不被缺树掩盖的测试。manifest 汇总 seeds/lib_versions，真实 v1 4000 树测试确认 30 个 seed、lib_version=v1；4000 株演示库 3676 事件全部入库。
- **Priority**: medium
- **Depends On**: Task 2, Task 3
- **Discovered By**: Review R1 / F5
- **Description**:
  - 当前缺树事件在 plot 一致性和字段 CHECK 前被跳过，可能掩盖非法 plot/category。先做 plot 与基础字段/枚举校验，再决定缺树跳过；保留 SQLite CHECK 作为最终防线。manifest 汇总实际导入组的 seed/lib_version。
- **Acceptance Criteria Addressed**: AC-2
- **Test Requirements**:
  - `rule` TR-I-5.1：错误 plot、非法 category、非法 severity 即使缺 tree_id 也报错；合法缺树事件仍按策略跳过。
  - `rule` TR-I-5.2：导入 manifest_v1 后 scene manifest 的 events 汇总包含 seed 列表/集合与 lib_version=v1，而非 null。

## Issue I-6: 明确并修复 GLB 的 Z-up 到 glTF Y-up 转换
- **Status**: `completed`
- **Completion Evidence**: 写出时将位置和法线由 Z-up `(x,y,z)` 转为 glTF Y-up `(x,z,-y)`，自动重算 min/max；SDF pose 保持 Gazebo Z-up。新增已知点/法线/包围盒测试，小场景端到端与 GLB 严格解析通过。Gazebo 实际渲染方向仍待 Ubuntu。
- **Priority**: medium
- **Depends On**: Task 3
- **Discovered By**: Review R1 / F6
- **Description**:
  - glTF 2.0 规范为 +Y up，当前顶点直接使用局部 x,y,z。对网格顶点实施 `(x, z, -y)`（或等价节点旋转），并同步检查 SDF 中模型 pose、块中心和碰撞位置，避免为了查看器转换破坏 Gazebo 坐标。
- **Acceptance Criteria Addressed**: AC-2
- **Test Requirements**:
  - `rule` TR-I-6.1：已知局部点写出后满足 Y-up 映射，法线同步变换，accessor min/max 与数据一致；SDF 仍按 Gazebo Z-up 放置块。
  - `rule` TR-I-6.2：小场景 GLB 严格解析、SDF 资产引用和现有布局测试通过；Gazebo 实际渲染方向保留 `PENDING_UBUNTU`，不夸大验证。

## Issue I-7: 局部 test-label 验收必须标记 PARTIAL 且不得覆盖正式报告
- **Status**: `completed`
- **Completion Evidence**: `--test-label` 输出 `overall_offline=PARTIAL`、`scope=SELECTED_TESTS_ONLY`、AC 为未评估，并写 `offline_partial_status.json/log`；正式报告保持不变。局部模式同时跳过冒烟，不覆盖正式 pointcloud/gallery 证据。`tests/test_verify_offline.py` 3 项通过，含正式报告哈希与无冒烟产物断言。

## Issue I-8: manifest 必须能发现配置篡改和未登记文件
- **Status**: `completed`
- **Priority**: medium
- **Depends On**: Issue I-3
- **Discovered By**: Review R2 / I-3 not-closed
- **Description**:
  - R2 指出仅比较 groups/totals 不足以发现 seed/date/tree_count/events_per_group 等配置篡改、缺分类计数和未登记事件文件；字符串 seed 还可能触发 TypeError。
- **Completion Evidence**:
  - 新增按 manifest config+seed 重放每组事件并逐字段比较；校验必填配置、seed 类型/序列、五类与真伪计数键、totals、重复/未登记文件；旧 v1 字段名 `radius_min_m/radius_max_m` 与无 `tree_count` 兼容。
  - 负向测试覆盖 seed 改值/改类型、date/tree_count/events_per_group 篡改、缺 seed、缺分类计数、未登记文件；`tests/test_events.py` 9 项通过，旧 v1 仍字节级重建。

## Issue I-9: 已解锁/空中重启不得把当前位置当 home 后重新起飞
- **Status**: `completed`
- **Priority**: high
- **Depends On**: Issue I-1
- **Discovered By**: Review R2 / N1
- **Description**:
  - 控制器首帧已有位置且 armed=True 时，原逻辑会把当前位置设为 home 并进入 WARMUP/REQUEST_ARM/TAKEOFF；缺少原 home 与航点基准。
- **Completion Evidence**:
  - WAIT_ODOM 首次收到有效位置但已 armed/has_armed 时，不设置 home、不进入起飞流程，立即 `RTL/armed_restart_without_home` 且不发位置设定点；后续位置不会使其跳回 TAKEOFF。
  - 新增已知空中位置 `(100,200,-25)` 回归；`tests/test_ros2_logic.py` 35 项通过。显式 in-air resume 不在本范围，仍需后续设计与 SITL 验证。

## Issue I-10: armed 状态未知不得默认 unarmed，manifest null 不得回落默认
- **Status**: `completed`
- **Priority**: high（ROS）/ medium（manifest）
- **Depends On**: Issue I-8, Issue I-9
- **Discovered By**: Review R3 / F1、F2、F3
- **Completion Evidence**:
  - `armed=None` 时 WAIT_ODOM 不设置 home、不发起飞设定点；后续若变为 armed=True 走 `armed_restart_without_home→RTL`，持续未知到 `startup_timeout_s` 走 `arm_state_unknown→RTL`。ROS 36 项测试通过。
  - 新增 config 严格类型检查：null、数字字符串、bool 按字段类型报错；重放不再跳过 null。显式 manifest 与目录模式都检查同目录未登记事件文件。事件 9 项测试通过。
  - 第四次全量验收 113 项 OK。

## Issue I-11: 首帧时间基准与畸形 manifest 异常处理
- **Status**: `completed`
- **Priority**: medium
- **Depends On**: Issue I-10
- **Discovered By**: Review R4 / F1、F2
- **Completion Evidence**:
  - `state_entered_s/now_s` 首帧前为 `None`，首 tick 用实际单调时钟建立基准；`t0=1,000,000 s` 时不会立即超时，19 s 仍等待、20.1 s 才 RTL。ROS 37 项通过。
  - 非法数值配置不再参与宽度/半径运算；`config.groups/totals.groups` 严格整数检查；顶层 list、groups=null/number 与显式/目录扫描均不再崩溃。新增畸形结构与非法数值回归，事件 10 项通过。
  - 第五次全量验收 115 项 OK。

### I-7 原始验收要求（保留）
- **Acceptance Criteria Addressed**: AC-7
- **Test Requirements**:
  - `rule` TR-I-7.1：局部运行退出码可反映所选测试，但报告为 `PARTIAL`、`scope=SELECTED_TESTS_ONLY`，正式报告哈希不变。
  - `rule` TR-I-7.2：全量运行仍生成 `PASS/FAIL` 与完整 AC 证据。
