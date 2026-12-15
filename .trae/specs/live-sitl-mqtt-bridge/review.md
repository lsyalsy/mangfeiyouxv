# PX4 SITL 实时控制与 MQTT 桥接 - Independent Review

- Review scope: 仅空场景 PX4 SITL、本机回环控制/MQTT、隔离 MySQL 3307 与离线测试。
- Evidence root: `源码/results/live_control/`、`源码/results/`、`源码/platform/dist/`。
- Final implementation baseline: 2026-12-13；196 offline tests PASS；前端 production build 成功；WSL `colcon --symlink-install` 成功。

## Checkpoints

- [x] CP-AC1: 实时链路、60 s 连续状态、断线/stale 与恢复
  - **Type**: `rule`
  - **Covers**: AC-1, TR-3.1, TR-4.1
  - **Evidence**: `20261212_230659/status.jsonl` 连续 306 s、545 条状态，armed/nav_state/landed/preflight/odom/NED/任务字段完整；`20261213_022218/agent_outage_drill.json` 实测 status_age=6.848 s、odom_age=6.543 s、`status_fresh=false`、`telemetry_fresh=false`，恢复后 status_age=0.428 s 且 odom/telemetry fresh；网关停止后 `20261212_230659/disconnected_status.json` 为 connected=false、无顶层 armed、缓存 stale。
  - **Result**: `pass`。真实飞行中 VehicleStatus 断流后的 RTL 锁存未注入，见 R4-R1，不冒充该额外故障演练通过。

- [x] CP-AC2: 授权启动与安全边界
  - **Type**: `rule`
  - **Covers**: AC-2, TR-2.2, TR-3.1
  - **Evidence**: `tests/test_live_control.py` 覆盖 armed/None、preflight、failsafe、odom/home/status stale、NaN、高度/围栏、错误坐标系与重复启动；`20261212_230659/preflight.json` 记录真实 disarmed、preflight=true、odom/home/status fresh 和四个转换后 NED 航点；preflight 先 fsync+原子落盘再激活，写失败无激活测试通过。
  - **Result**: `pass`。

- [x] CP-AC3: 四航点、暂停/继续与长暂停时序
  - **Type**: `rule`
  - **Covers**: AC-3, TR-2.1, TR-7.1
  - **Evidence**: `20261212_230659/run_summary.json` 为 CURRENT schema，四个 HOLD index 0–3、顺序有效、final index=4、PAUSED/RESUMED、RTL、新鲜 landed/disarmed，`ac3_scope_pass=true`；暂停 3.701 s / 原 timeout 20 s。`20261212_211240` 由审计时间算得暂停 13.0 s / 原 timeout 8.0 s，`ac3_longer_than_timeout_pass=true`；因其为旧格式、缺新鲜度字段，严格 `ac3_scope_pass=false`、`ac3_legacy_observations_pass=true`，不把缺失当新鲜。
  - **Result**: `pass`（AC-3 由新架次满足，长暂停加强证据由 legacy 架次按原始时序支持）。

- [x] CP-AC4: RTL、落地确认与故障保护
  - **Type**: `rule`
  - **Covers**: AC-4, TR-2.2, TR-7.2
  - **Evidence**: `20261213_033750/mqtt_outage_rtl_drill.json` 记录飞行中手动 RTL EXECUTED、最终 armed=false/landed=true/COMPLETE；`20261212_200751` 另有手动 RTL。odom 失效、failsafe、Offboard 丢失、航点超时纯逻辑测试通过；RTL 后停止位置设定点，仅 armed+landed 新鲜时完成；未见空中 disarm 路径。
  - **Result**: `pass`（AC-4 要求的真实 RTL 与四类纯逻辑故障测试均完成；真实 status 断流注入另列 R4-R1）。

- [x] CP-AC5: 认证、幂等、审计与崩溃恢复
  - **Type**: `rule`
  - **Covers**: AC-5, TR-3.2, TR-4.2, TR-R2-1, TR-R3-1
  - **Evidence**: 网关真实 HTTP 测试覆盖错误 Token=401、Origin=403、过期 timestamp=401、同 ID 重放、异 action=409，审计无 Token；隔离 MySQL 3307 实测未认证=401、缺确认=400、CSRF 失败=403、VIEWER=403，`platform_api_audit.json` 有对应 request_id 的 REJECTED 记录；前端固定并复用 request_id。崩溃重启将未完成回执置 `UNKNOWN_INTERRUPTED`、同 ID 409 且不入队，终态保持幂等。dist 精确扫描不含控制/MQTT Token 或 X-Control-Token。
  - **Result**: `pass`。

- [x] CP-AC6: MQTT 传感器接入、故障隔离与恢复
  - **Type**: `rule`
  - **Covers**: AC-6, TR-5.1, TR-5.2, TR-7.3
  - **Evidence**: 此前 23 条有效消息、错误 Token/未登记/非法载荷各拒绝 1；`tests/test_mqtt_bridge.py` 覆盖主题、大小、字段、认证、去重和 outbox。`20261213_033750/mqtt_outage_tick_evidence.json` 显示停 Broker 后 NAVIGATE tick/setpoint 均约 10 Hz、RTL 后位置 setpoint=0，独立控制链状态 fresh 且手动 RTL 成功；`mqtt_recovery_followup.json` 为重连后 accepted=5、rejected=0。3307 隔离 MySQL 按 device.id 同步实测 1 条且重复调用仍 1 条，测试数据已清理。
  - **Result**: `pass`。正式 3306 同步不在本轮已验证范围。

- [x] CP-AC7: MQTT 只读飞行状态
  - **Type**: `rule`
  - **Covers**: AC-7, TR-5.3
  - **Evidence**: 11 条以上 flight status 样例含 SITL、时间戳、armed、nav_state、位置与任务字段；Review R3 对 `20261212_213452` 的 11/11 同时刻字段匹配复核；仅订阅 `devices/+/telemetry`，无 MQTT command 执行入口。
  - **Result**: `pass`。

- [x] CP-AC8: 实时工作台可用性与视觉一致性
  - **Type**: `rubric`
  - **Covers**: AC-8, TR-6.1, TR-6.2, TR-6.3
  - **Scale / Anchors**: 1=混乱易误操作；3=主流程可用但反馈不完整；5=状态/禁用/确认/错误/审计清晰且响应式无溢出。
  - **Score**: **4/5**。桌面与 390 px 实测无页面级横向溢出、操作宽度 159 px、控制台 0 error；在线/离线、缓存年龄、禁用原因、request_id、确认后果与 MQTT/审计分区清晰。`.page` 的 transform 包含块缺陷已修复，确认框实测 top=305.5/bottom=694.5、按钮在 1000 px 视口内；接入中心四张卡片和 18830 动态状态实测正确。未给 5：未做完整真实飞行中的浏览器点击与 UNKNOWN_INTERRUPTED 视觉故障注入。
  - **Evidence**: `ui_validation_20261213/ui_check.json`、`ui_modal_measure.json`、`integrations_check.json` 及截图 `desktop_offline.png`、`start_confirm_settled.png`、`mobile_390.png`、`integrations_mqtt.png`。
  - **Result**: `pass`（threshold >=4）。

- [x] CP-AC9: 回归、构建、哈希与独立复核闭环
  - **Type**: `rule`
  - **Covers**: AC-9, TR-8.1, TR-8.2, TR-8.3
  - **Evidence**: `results/midterm_offline_status.json`: **196 tests，exit 0，overall_offline=PASS**，12 项 skip 为显式可选 MySQL/外部测试；`test_ros2_logic` 40 tests OK；前端 `npm run build` 成功；WSL colcon 成功；`event_hash_verification_20261212.json` 为 **30/30 match**；文档含启动、停止、Token、主题、安全边界与故障排查；R2/R3 所有 actionable P1/P2 已修复并经新独立上下文复查，未发现新 P0/P1。
  - **Result**: `pass`。

## Residual Non-Blocking / Blocked Extra Drills

- **R4-R1（blocked extra fault injection）**: 真实飞行中停止 VehicleStatus 发布并验证锁存 RTL、恢复后禁止回到 NAVIGATE，尚未在 PX4 上注入。已有节点级无飞行回归和地面 Agent 断流 stale/恢复证据。该项不是 AC-4 的“四类纯逻辑故障测试”，也不改变 AC-1 已完成的真实 stale 判定；不得写成飞行中断流已实测。
- **R4-R2（deployment pending）**: 正式 MySQL 3306 未配置密码，因此正式库登录后的浏览器联调、正式库 MQTT 同步未做；隔离 3307 已完成对应功能测试。部署到正式库时仍需用户本机配置并复核。
- **范围外**: HITL、真机、果园航线、多机协同、真实精度、真实 DEM/UTM/传感器与喷施执行器均未声称完成。

## Review History

### Review R1
- **Result**: `fail`
- **Evidence**: 第一轮独立复核发现 6 P1 + 2 P2；已转为实现修复。

### Review R2
- **Result**: `fail`
- **Evidence**: 发现 request_id/审计语义、MySQL 导入/outbox、摘要严格性与起飞前断流问题；R2-1~R2-3 已闭环。

### Review R3
- **Result**: `fail`
- **Evidence**: 确认前述修复有效，但发现崩溃后非终态回执与旧摘要默认新鲜两个 P1；R3-1/R3-2 已修复。AC-6 的 10 Hz 直接证据当时不足，已在 20261213_033750 补齐。

### Review R4
- **Result**: `blocked`
- **Evidence**: 新独立上下文确认 R3 两项闭环且无新 P0/P1，但当时认为 AC-6 缺 Broker 停止期间 10 Hz 的直接时序证据，且 `review.md` 尚未形成最终签收记录。该 blocked 不是代码 fail；随后在 `20261213_033750` 增加 `tick_metrics.jsonl` 并取得直接证据，完成 MQTT 恢复续传和最终文档。

### Review R5
- **Result**: `pass`
- **Evidence**: 另一名最终独立 Reviewer 核对 spec、tasks、review、230659/033750/022218 证据、UI/MySQL/审计和 196 tests 后，逐项判定 AC-1~AC-9 全部 pass，未发现 actionable P0/P1。并明确：真实飞行中 VehicleStatus 断流 RTL 注入不是本 spec 强制项；正式 3306 不是本 spec 必需，隔离 3307 已覆盖对应功能。额外飞行断流注入与正式库部署联调仍如实列为未验证，不阻断本轮 SITL 验收。

### Review R6（Task 9 额外故障演练）
- **Result**: `pass`（仅 Task 9 的可控单 status 话题范围；不扩大 AC 或真机边界）
- **Evidence**:
  - `20261213_113539` 的 `vehicle_status_gate` 只阻断发往控制节点的 VehicleStatus，odom age 保持约 0.003 s；status stale 后控制器锁存 RTL。恢复后无 NAVIGATE/PAUSED/HOLD/TAKEOFF。
  - ULog `03_35_47.ulg` 提取显示：223.560 s 起 `nav_state=5 AUTO_RTL`，failsafe 始终为 0；`command=20` 三次；最终 landed=true、armed=false。293 个恢复后样本 status/odom 均 fresh，落点距 home 约 0.40 m（仅 SITL 观察，不代表真实精度）。
  - `20261213_104605` 联合 Agent 断流单独保留：PX4 `offboard_control_signal_lost` failsafe、nav_state=2、未观察 AUTO_RTL，并在距 home 约 32.9 m 处着陆。该异常未被改写成成功 RTL，也不能外推为所有断流组合安全。
  - 独立 Reviewer 未发现新 P0/P1；其指出的 `agent_outage_verification.json` 模板误标已修复，现按 source_drill 区分单话题与 Agent 联合断流。
- **Regression**: 最终全量离线 `196 tests`、exit 0、PASS；WSL colcon 构建成功；测试后 gate/control/PX4/Agent 均已停止。
- **Remaining**: 正式 MySQL 3306 联调、HITL/真机、其他失效组合及真实落点精度仍不在已验证范围。
