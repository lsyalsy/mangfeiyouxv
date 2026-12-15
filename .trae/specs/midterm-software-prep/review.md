# 中期前软件准备包 — 独立复核

- [x] CP-AC1: 事件库复现与 manifest 完整性
  - **Type**: `rule`
  - **Covers**: AC-1 / TR-1.1~1.3
  - **Evidence**: R5 独立确认旧 v1 rc0、30/30 哈希与字节重建一致；config+seed 重放、严格类型、totals 和未登记文件检查均有负例通过。

- [x] CP-AC2: 4000 株、8×8 分块与场景资产（结构）
  - **Type**: `rule`
  - **Covers**: AC-2 / TR-2.3、TR-3.1~3.4
  - **Evidence**: 4000 ID、96 块、192 GLB、194 URI、FK/CHECK 有独立证据；事件导入与 glTF Y-up 已修复并通过 R2 结构复核。Gazebo 实载仍待 Ubuntu。

- [x] CP-AC3: 地形采样与来源门禁（离线）
  - **Type**: `rule`
  - **Covers**: AC-3 / TR-2.1~2.2
  - **Evidence**: 平面采样、越界、合成门禁、无 NODATA ASC 与 DEM 行序测试通过；真实 DEM 质量仍待外部数据。

- [x] CP-AC4: 点云合成回归与真实数据边界
  - **Type**: `rule`
  - **Covers**: AC-4 / TR-4.1~4.3
  - **Evidence**: 合成 16 株 F1=1.0、树高中位相对误差 0.765%，报告明确 `SYNTHETIC_TEST`；真实精度仍阻塞。

- [x] CP-AC5: 图库缺口与检测/OOD 指标
  - **Type**: `rule`
  - **Covers**: AC-5 / TR-5.1~5.3
  - **Evidence**: 手算指标、空库和泄漏测试有效；F8 的额外随机向量证据留痕不足，按 advisory 修正记录。

- [x] CP-AC6: ROS 2/PX4 联调包安全与完整性（离线逻辑；Ubuntu 仍 blocked）
  - **Type**: `rubric`
  - **Covers**: AC-6 / TR-6.1~6.3
  - **Scale**: 1-5
  - **Anchors**: 1 = 伪代码或有重大安全缺口；3 = 基本完整但边界有明显缺陷；5 = 状态/坐标/桥接/交接完整且离线测试覆盖关键失效分支，Ubuntu 状态明确。
  - **Pass Threshold**: >=4
  - **Evidence**: R5 确认 armed/armed=None/空中重启/无 odom/大时间戳与正常 unarmed 主路径；离线完整性评分 5/5。Ubuntu colcon、QoS、SITL/HITL 仍为外部阻塞。

- [x] CP-AC7: 一键验收与状态透明
  - **Type**: `rule`
  - **Covers**: AC-7 / TR-7.1~7.3
  - **Evidence**: R5 实跑 115 项 unittest OK；正式报告含 AC 证据、11 项外部阻塞和 null 完成率；局部运行 `PARTIAL` 且不覆盖正式报告/冒烟文件。

## Review History

### Review R1
- **Result**: `fail`
- **Reviewer**: 独立 general-purpose 上下文（只读）
- **Evidence**: 实际运行事件哈希/重建、unittest、临时构造 manifest 缺组、ASC 无 NODATA、错误 plot/非法 category/缺失树事件、armed 无 odom 状态机、局部 test-label 报告等复现。
- **Findings**:
  - F1 `actionable/high`：`mission_logic.py` WAIT_ODOM 在 `armed=True` 时提前返回，未请求 RTL。
  - F2 `actionable/medium`：README 直接重生成到 `events/out` 可能改写旧 v1 manifest。
  - F3 `actionable/medium`：事件 manifest 未校验 groups 数量、totals、seed/lib_version/config；生成配置缺 `tree_count`。
  - F4 `actionable/medium`：ASC 读取以六个识别字段为停止条件，省略可选 NODATA 时会把数据行当头部。
  - F5 `actionable/medium`：事件在 plot 一致性和基础 CHECK 校验前因缺树被跳过；manifest 的 seed/lib_version 汇总为 null。
  - F6 `actionable/medium`：GLB 顶点直接使用 Z-up 坐标，未转换到 glTF 的 Y-up 规范，第三方查看器可能横躺。
  - F7 `actionable/medium`：`--test-label` 局部运行仍覆盖正式报告并给全部 AC 的 PASS 状态。
  - F8 `advisory/low`：tasks 中“1208 个随机向量”缺少可复现证据，改为已有测试证据或补脚本。
- **Route**: 返回 Implement，将 F1~F7 全部物化为 Issue I-1~I-7；F8 同步修正证据表述。修复后由新的独立上下文复审。

### Review R2
- **Result**: `fail`
- **Reviewer**: 第二个独立 general-purpose 上下文（只读）
- **Evidence**: 全量 110 项测试通过；I-1、I-2、I-4、I-5、I-6、I-7 主报告项关闭，旧 v1 可重建，192 个 GLB/384000 三角形与 SDF 数学结构独立解码通过。
- **Findings**:
  - I-3 `not-closed/actionable-medium`：manifest 未比较关键配置，删除 seed、篡改 tree_count/date/events_per_group、缺分类计数和未登记文件可零错误；字符串 seed 可触发异常。已物化为 I-8。
  - N1 `actionable-high`：首次已有位置且 armed=True 时把当前位置设为 home 并进入起飞流程，存在空中重启误起飞风险。已物化为 I-9。
  - N2 `actionable-low`：局部 test-label 仍运行并覆盖正式冒烟文件。已并入 I-7 修复。
- **Route**: 返回 Implement。I-8 增加 config+seed 重放及完整性校验；I-9 对 armed 重启直接 RTL；局部模式跳过冒烟。第三次全量 112 项测试通过，等待新上下文 R3。

### Review R3
- **Result**: `fail`
- **Reviewer**: 第三个独立 general-purpose 上下文（只读）
- **Evidence**: I-7 关闭；I-8 的 seed/date/tree_count/events_per_group 篡改、旧 v1 重建和 `_seq` 累积通过；I-9 的 armed 首帧/无 odom/unarmed 正常流程通过。
- **Findings**:
  - F1 `actionable-high`：首帧 `armed=None` 被当作未武装，先记录 home，随后 armed=True 仍可进入起飞。已并入 I-10。
  - F2 `actionable-medium`：自洽 manifest 的关键配置改 null、数字字符串可被跳过/接受。已并入 I-10。
  - F3 `actionable-medium`：显式传 manifest 时未检查同目录未登记事件文件。已并入 I-10。
- **Route**: 返回 Implement。修复 armed 未知状态、严格配置类型和显式 manifest 登记检查；第四次全量 113 项测试通过，等待 R4。

### Review R4
- **Result**: `fail`
- **Reviewer**: 第四个独立 general-purpose 上下文（只读）
- **Evidence**: I-9 关闭；I-8 的核心篡改/null/数字字符串/未登记文件可报错，旧 v1 合法；unarmed=False 主路径可到 TAKEOFF。
- **Findings**:
  - F1 `actionable-medium`：`state_entered_s=0` 与节点 `time.monotonic()` 大时间值导致首帧 armed=None 立即超时。已物化为 I-11。
  - F2 `actionable-medium`：非法宽高/半径仍参与运算，畸形顶层或 groups 结构会使显式扫描崩溃。已并入 I-11。
- **Route**: 返回 Implement。首帧建立时间基准，增加数值/结构防御；第五次全量 115 项测试通过，等待 R5。

### Review R5
- **Result**: `pass`
- **Reviewer**: 第五个独立 general-purpose 上下文（只读）
- **Evidence**: 独立验证 t0=1e6 首帧不超时、19 s 仍等待、20.1 s 才 RTL；unarmed=False 主路径到 TAKEOFF。非法数值、顶层 list、groups=null/number 均返回校验错误而非异常，旧 v1 rc0。实跑全量 `unittest discover`：115 tests OK。
- **Checkpoint Results**: CP-AC1 pass；CP-AC6 离线 pass；CP-AC7 pass；CP-AC2~5 沿用 R2/R3 独立证据。所有 rule 有通过证据；CP-AC6 评分 5/5，达到 ≥4 阈值。
- **Findings**: 无 actionable，无 advisory。
- **External Boundaries**: 真实 DEM/点云/实拍、Ubuntu colcon/QoS/ros_gz、SITL/HITL/多机飞行、RTF 仍为外部 blocked，不因本次离线 pass 解除。
- **Route**: 完成。
