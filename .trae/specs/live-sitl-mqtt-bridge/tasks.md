# PX4 SITL 实时控制与 MQTT 桥接 - 实施计划

## Task 1: 运行环境、端口与安全基线
- **Status**: `completed`
- **Completion Evidence**:
  - `check_wsl_env.sh` 确认 ROS Jazzy、PX4 SITL、Agent、工作区路径存在，无相关运行进程/端口；WSL IP 172.24.118.134，未安装 mosquitto/paho。
  - 控制端口 8790、MQTT 18830，避开平台 8787；`init_control_token.py` 已创建随机 Token 和 runtime/.gitignore，未输出密钥；启动说明见 `scripts/live/README.md`。
- **Priority**: high
- **Depends On**: None
- **Description**:
  - 复核 WSL/PX4/ROS 工作区、端口、现有进程和 Python 依赖，不升级版本矩阵。
  - 建立独立运行目录、本机配置模板和密钥生成方式；控制端口、MQTT 端口避开 8787 与已有服务。
  - 明确只允许空场景 SITL，记录进程组清理与紧急 RTL 命令。
- **Acceptance Criteria Addressed**: AC-1, AC-2, AC-5, AC-9
- **Test Requirements**:
  - `rule` TR-1.1: 输出 WSL ROS/PX4/Agent 路径、端口占用和依赖检查；任何现有进程只识别不擅杀，启动/停止脚本仅操作自己创建的进程组。
  - `rule` TR-1.2: 控制配置强制 `SITL_ONLY`、回环绑定、Token 从本机文件/环境读取；配置样例不含真实密钥。
- **Notes**: 若需 apt 安装系统级 Mosquitto，先向用户列出命令并取得确认；优先项目内 Python Broker/客户端。

## Task 2: 可暂停/继续的任务控制逻辑
- **Status**: `completed`
- **Completion Evidence**:
  - `mission_logic.py` 新增 PAUSED/RESUMED、位置保持、航点/hold/起飞计时冻结与恢复；`control_logic.py` 新增 home_relative_ned 校验、高度/围栏/航点限制、preflight 和幂等账本。
  - `python -m unittest tests.test_live_control tests.test_ros2_logic -q`：48 tests OK。首次暂停测试因测试时间轴少算 0.1 s 失败，已按真实 `_waypoint_started_s` 修正后通过，未放宽超时。
- **Priority**: high
- **Depends On**: Task 1
- **Description**:
  - 在保留原一次性任务行为的前提下，为 `mission_logic.py` 增加 PAUSED/RESUMED 语义、暂停位置保持、航点计时冻结和恢复。
  - 增加安全启动条件检查、任务进度快照、命令状态转换和请求 ID 幂等所需的纯逻辑接口。
  - 补充单元测试，覆盖暂停超时、继续、RTL、定位失效和重复状态。
- **Acceptance Criteria Addressed**: AC-2, AC-3, AC-4, AC-5
- **Test Requirements**:
  - `rule` TR-2.1: 暂停期间 index 不变且输出当前位置 setpoint；模拟时间推进超过原航点 timeout 后恢复，不发生航点超时，随后可到达并推进。
  - `rule` TR-2.2: armed、preflight 失败、odom 无效/home 未稳定、越界高度/围栏/NaN/错误 frame 均拒绝启动；启动后 odom 失效、failsafe、Offboard 丢失、航点超时均进入 RTL。
  - `rule` TR-2.3: 同一 request_id 重放不产生第二次 arm/takeoff/RTL 副作用；非法状态转换返回冲突。
  - `rule` TR-2.4: 原有 `test_ros2_logic.py` 全部通过，原 square 自动流程不回归。

## Task 3: WSL ROS 2 控制网关
- **Status**: `completed`
- **Completion Evidence**:
  - colcon 构建成功；真实 SITL 状态、认证、preflight、home、位置/速度和审计已验证；未认证 401。
  - 二次修复：request_id 原子占位+`command_receipts.json` 持久化；VehicleStatus 3 s stale 保护；committed home；暂停冻结设定点。58 项相关测试 OK。
  - `20261213_022218` 已在地面 disarmed 架次实测 Agent 断流 stale 与恢复；真实飞行中 VehicleStatus 断流后的 RTL 锁存注入仍未执行，作为额外演练边界保留，不影响 TR-3.1 允许的 mock/SITL 验收。
- **Priority**: high
- **Depends On**: Task 2
- **Description**:
  - 新增独立 `flight_control_node` 或扩展现有节点，提供回环 HTTP/HTTPS 控制 API、Token 认证、请求 ID、单调时钟、审计 JSONL 和状态 JSON 流。
  - 将命令映射到任务控制器，记录 armed/nav_state/landed/preflight/odom/home/位置/速度/current WP；提供健康检查和过期判定。
  - 网关退出/异常时停止旧设定点并尽可能请求 RTL；不提供空中 disarm。
- **Acceptance Criteria Addressed**: AC-1, AC-2, AC-4, AC-5, AC-7
- **Test Requirements**:
  - `rule` TR-3.1: 使用 mock ROS/状态传输或实际 SITL 证明 `/status` 字段完整， stale 条件正确；未认证、错误 Token、过期请求和非法 JSON 不执行。
  - `rule` TR-3.2: 审计包含 request_id/action/decision/reason/time，且不记录 Token 原文；日志扫描无完整密钥。
  - `rule` TR-3.3: `colcon build --packages-select mango_bridge` 成功，Python 语法和消息字段匹配 PX4 v1.15.2。
- **Notes**: HTTP 服务不能阻塞 rclpy executor；采用独立线程和有界队列，飞行 tick 保持 STEADY_TIME 10 Hz。

## Task 4: Windows 平台实时飞行代理与审计 API
- **Status**: `completed`
- **Completion Evidence**:
  - `/api/live/status|command|requests|audit|mqtt` 与 MQTT 设备/遥测接口接入现有登录、CSRF、WRITE_ROLES 和 MySQL 审计。
  - 代理无自动 POST 重试，超时携带 request_id；12 项代理/控制测试通过；Token 未进入 dist。
  - 隔离 MySQL UI 实测登录和接口正常；正式 3306 未配置密码，未声称正式库浏览器联调。
- **Priority**: high
- **Depends On**: Task 3
- **Description**:
  - 在 `server.py` 增加 `/api/live/*`：健康、状态、连接配置、启动、暂停、继续、RTL、审计和运行记录；代理到 WSL 控制网关。
  - 实现平台侧 CSRF/来源限制、危险动作确认字段、请求 ID 生成/传递、超时与错误映射，避免把代理超时误报为未执行。
  - 保存网页指令审计和最近状态；前端 Token 不下发，控制凭据仅由 Windows 后端读取。
- **Acceptance Criteria Addressed**: AC-1, AC-5, AC-9
- **Test Requirements**:
  - `rule` TR-4.1: 网关不可达时返回 `DISCONNECTED`/`STALE` 和可操作错误，不伪报 armed 或执行成功；超时但 request_id 已知时可查询真实处理结果。
  - `rule` TR-4.2: 无确认、非法来源、重复 request_id、参数越界均被拒绝/幂等处理；密钥不出现在 `/api/bootstrap`、前端包或日志。
  - `rule` TR-4.3: 现有平台 API、事件哈希和构建不回归。

## Task 5: 本机 MQTT Broker、传感器模拟与桥接
- **Status**: `completed`
- **Completion Evidence**:
  - 项目内 amqtt/paho，127.0.0.1:18830；23 条有效消息落盘、错误 Token/未登记/非法载荷各拒绝 1；Broker 重启后自动重连。
  - 飞行状态只读发布，采集到 11 条以上；代码无 MQTT command 执行入口。平台可查询本地 MQTT 设备和最近遥测。
  - 默认 LOCAL_JSONL；`MANGO_MYSQL_SYNC=1` 已在隔离 MySQL 3307 按 device.id 实测写入与幂等，失败 outbox 重试有单测；正式 3306 同步未实测。
- **Priority**: high
- **Depends On**: Task 1, Task 4
- **Description**:
  - 启动仅回环的 MQTT Broker，优先使用项目内 Python 依赖；提供配置、启动/停止脚本和模拟环境节点。
  - 实现订阅、设备身份/主题校验、载荷验证、SQLite/JSONL 遥测落盘、在线/重连状态和错误计数；复用/扩展平台设备记录并明确 `MQTT`、`SIMULATED_NODE`。
  - 发布限定频率的只读 SITL 飞行状态；不订阅任何飞行命令主题。
- **Acceptance Criteria Addressed**: AC-6, AC-7
- **Test Requirements**:
  - `rule` TR-5.1: 20 条有效模拟消息被接收并可在平台查询；错误 Token、未登记设备、非法/超大 JSON 被拒绝且不写入正常遥测。
  - `rule` TR-5.2: Broker 停止/重启时桥接显示 disconnected/reconnecting 并恢复；飞行控制进程与 10 Hz 设定点不依赖 MQTT。
  - `rule` TR-5.3: 连续 10 条 flight status 消息字段与网关一致；代码中无 MQTT flight command 执行入口。
  - `rule` TR-5.4: Broker 仅监听回环，凭据不进入前端/日志。
- **Notes**: 若项目内 Python Broker 不可用而必须 apt 安装 Mosquitto，暂停该子步骤并取得用户明确确认；可先完成客户端与自动测试。

## Task 6: 实时驾驶舱与接入中心前端
- **Status**: `completed`
- **Completion Evidence**:
  - 隔离 MySQL 实例 8791 完成真实登录、驾驶舱离线/在线状态、禁用原因、启动确认框、MQTT 最近消息、审计与 390 px 检查；无页面异常，前端 build/lint 0 error。
  - 浏览器未点击最终确认发送；真实飞行由同一后端代理脚本执行。视觉 rubric 自评 4/5：状态、权限、确认、错误和审计完整，窄屏单列。
  - 正式 3306 登录后的部署联调仍需用户密码配置。
- **Priority**: high
- **Depends On**: Task 4, Task 5
- **Description**:
  - 将驾驶舱分为“实时 SITL”和“历史回放”两种明确模式；实时模式显示连接、preflight、armed、nav_state、odom、高度/速度、航点和任务进度。
  - 提供启动安全任务、暂停、继续、RTL 的状态化按钮、危险确认、错误提示、request ID 和审计列表；禁用原因可见。
  - 设备/接入中心显示 MQTT Broker、模拟节点、最后消息、重连和拒绝计数；提供模拟节点启动说明与主题示例。
- **Acceptance Criteria Addressed**: AC-1, AC-3, AC-4, AC-6, AC-7, AC-8
- **Test Requirements**:
  - `rubric` TR-6.1: 实时控制可用性与视觉层级；scale 1-5；1=状态混乱/易误操作，3=主流程可用但反馈不完整，5=状态、禁用原因、二次确认、审计和错误均清晰且响应式无明显溢出；threshold >= 4；证据为浏览器操作与截图。
  - `rule` TR-6.2: 历史回放不会发送实时命令；实时模式不显示虚构轨迹/电量，命令 pending/timeout/actual state 有区分。
  - `rule` TR-6.3: 前端 `npm run build` 通过，主要页面无运行时错误。

## Task 7: 空场景 SITL 端到端飞行与故障演练
- **Status**: `completed`
- **Completion Evidence**:
  - `20261212_175849`：四航点、暂停/继续、AUTO_RTL、landed=true、armed=false；`20261212_200751`：操作员手动 RTL。
  - `20261212_211240`：8 s 航点 timeout、暂停约 13 s 后恢复，四航点完成并落地；暂停冻结点和 committed home 已验证。
  - MQTT 地面断线/恢复验证通过；`20261212_213452/mqtt_outage_drill.json` 如实保留早期错过窗口的记录。最终 `20261213_033750` 完成飞行中停 Broker、约 10 Hz tick/setpoint、独立控制链手动 RTL、落地/disarm，以及恢复后 5 accepted/0 rejected，TR-7.3 已通过。
  - VehicleStatus 飞行中真实断流注入未做；未将该额外演练写成通过。
- **Priority**: high
- **Depends On**: Task 3, Task 5, Task 6
- **Description**:
  - 启动空场景 SITL、Agent、时钟桥、控制网关、MQTT 和模拟节点；保存 preflight 与环境信息。
  - 通过真实网页/API 执行四航点任务，在飞行中暂停/继续，最终 RTL；另执行 RTL 或故障演练。
  - 停止/重启 Broker 验证控制隔离，保存状态 JSONL、审计、日志、轨迹和 ULog 索引，生成本次运行摘要。
- **Acceptance Criteria Addressed**: AC-1, AC-3, AC-4, AC-6, AC-7, AC-9
- **Test Requirements**:
  - `rule` TR-7.1: 本次运行真实观察 ARM、OFFBOARD、起飞高度、至少 4 航点、PAUSED/RESUMED、AUTO_RTL、landed=true、armed=false；摘要由日志/状态序列自动生成而非手工填写。
  - `rule` TR-7.2: 运行期间无越界/坠毁/非预期 FAILED；若失败，保留失败证据并回到实现修复，不沿用历史 square 结果替代。
  - `rule` TR-7.3: MQTT 停止期间飞行节点持续运行，控制代理仍可取得状态并执行独立 RTL；恢复后消息续传。
  - `rule` TR-7.4: 运行目录包含启动命令、版本、时间、请求 ID、日志和清理记录；不修改既有历史证据。
- **Notes**: 只允许空场景 SITL；一旦出现定位异常、未知 armed、PX4 failsafe 或进程异常，立即停止自动任务并使用已有安全 RTL/关闭流程，不进行真机操作。

## Issue R2-1: 超时重试的 request_id 与审计失败语义
- **Status**: `completed`
- **Priority**: high
- **Depends On**: Task 4, Task 6
- **Discovered By**: Review R2（独立只读复核）
- **Description**:
  - 前端每次点击生成新 request_id，首个请求超时后可能以新 ID 重复 RTL/start。
  - 飞控执行后 MySQL 审计异常会被平台包装为 500，可能诱导重复发送。
- **Acceptance Criteria Addressed**: AC-5, AC-9
- **Test Requirements**:
  - `rule` TR-R2-1.1: 确认框生成并显示固定 request_id；失败重试复用该 ID，先查询回执，终态不再次 POST。
  - `rule` TR-R2-1.2: 平台审计异常有独立 JSONL 降级记录，已执行网关结果不被改写为命令失败。
- **Completion Evidence**:
  - `LiveFlightPanel.jsx` 增加 requestId/attempted/reconcile；`server.py` 增加审计失败降级；`live_control.write_platform_audit_fallback`。
  - 待最终前端 build 与平台测试复核。

## Issue R2-2: MySQL 同步导入、设备匹配与失败补写
- **Status**: `completed`
- **Priority**: high
- **Depends On**: Task 5
- **Discovered By**: Review R2
- **Description**:
  - 从 platform 目录启动时 `webplatform` 导入路径缺失；本地 JSONL 去重会阻止首次 MySQL 失败后的补写。
  - 文档“同名设备”含糊，storage 仅凭环境变量宣称 MySQL。
- **Acceptance Criteria Addressed**: AC-6, AC-9
- **Test Requirements**:
  - `rule` TR-R2-2.1: 源码根进入 sys.path；SQL 按 `device.id` 匹配，不按显示名称。
  - `rule` TR-R2-2.2: MySQL 失败进入持久 outbox；重复消息不重复入队，恢复后补写成功并清除 pending。
- **Completion Evidence**:
  - `mqtt_bridge.py` 增加源码根路径、同步计数/错误和 outbox 重试；`mqtt_store.py` 增加持久 outbox。
  - `tests.test_mqtt_bridge` 的失败—重试—成功测试通过；真实 MySQL 同步仍需隔离库实测，未标为通过。

## Issue R2-3: 摘要证据严格性与起飞前断流收尾
- **Status**: `completed`
- **Priority**: medium
- **Depends On**: Task 3, Task 7
- **Discovered By**: Review R2
- **Description**:
  - 原摘要只看 index 集合和任意 HOLD，可能将乱序/最终陈旧样本算成完成；暂停时长判据固定 false。
  - WARMUP/REQUEST_ARM 阶段断流且从未 arm 时，恢复后无法走 has_armed 的完成分支。
- **Acceptance Criteria Addressed**: AC-1, AC-3, AC-4
- **Test Requirements**:
  - `rule` TR-R2-3.1: 四航点需逐点 HOLD、顺序、最终 index=count、RTL 和最终新鲜状态；暂停时长由审计计算，缺失基准为 null。
  - `rule` TR-R2-3.2: 起飞前断流恢复后，只有明确 disarmed 且 landed 新鲜才进入 FAILED 终止，不恢复任务。
- **Completion Evidence**:
  - 新增乱序 HOLD、陈旧最终样本、起飞前断流和摘要时间测试；`tests.test_live_control` 22 项通过。
  - 211240 重算为暂停 13.0 s、原超时 8.0 s；230659 为 3.701 s、20 s，长暂停加强证据为 false，基础 AC-3 证据为 true。

## Issue R3-1: 崩溃恢复的非终态回执不得伪装成仍会执行
- **Status**: `completed`
- **Priority**: high
- **Depends On**: Task 3, Task 4
- **Discovered By**: Review R3
- **Description**:
  - 已持久化 `ACCEPTED_FOR_EXECUTION` 但尚未入队/执行时网关崩溃，重启加载后同 ID 永远返回旧受理状态，命令可能未执行且无法安全重放。
- **Acceptance Criteria Addressed**: AC-5, AC-9
- **Test Requirements**:
  - `rule` TR-R3-1.1: 启动加载将非终态标记为 `UNKNOWN_INTERRUPTED`，同 ID 不再次入队并返回冲突；已 EXECUTED 回执保持幂等。
- **Notes**: 操作员须核对 PX4 实际状态；禁止 start 盲目自动重放，必要时人工确认后使用新 request_id。
- **Completion Evidence**:
  - `_load_receipts` 将非终态持久化为 `UNKNOWN_INTERRUPTED`；同 ID 提交 409 且不入队，终态回执仍幂等。前端识别未知终态并停止重放。
  - `test_restart_marks_unfinished_receipt_unknown_and_never_requeues` 通过。

## Issue R3-2: 摘要新鲜度缺失必须为 unknown，旧证据单列
- **Status**: `completed`
- **Priority**: high
- **Depends On**: Task 7
- **Discovered By**: Review R3
- **Description**:
  - `status_fresh/telemetry_fresh` 缺失时原逻辑以 `is not False` 视为新鲜，导致 211240 旧摘要显示 `final_status_fresh=true`。
- **Acceptance Criteria Addressed**: AC-1, AC-3, AC-9
- **Test Requirements**:
  - `rule` TR-R3-2.1: 新鲜度只能由显式 true 证明；缺失为 unknown，阻止严格 complete/four_waypoints；旧格式只保留 legacy 观察结论。
- **Completion Evidence**:
  - 新增 legacy 缺失字段测试；211240 重算为 `final_status_fresh=unknown`、严格 `ac3_scope_pass=false`、`ac3_legacy_observations_pass=true`；230659 严格通过。

## Task 9: 飞行中 Agent/状态断流锁存补充演练
- **Status**: `completed`
- **Priority**: medium
- **Depends On**: Task 3, Task 7
- **Description**:
  - 在空场景 SITL 的 NAVIGATE 阶段暂停本轮 Agent 进程组，使 VehicleStatus 与 odom 同时断流；观察节点 stale 锁存、RTL、恢复后不回到旧任务，以及最终 landed/disarmed。
  - 明确区分 Agent 双向传输中断与单 VehicleStatus 话题注入；若 PX4 原生 failsafe 先触发，保留时间线，不全部归因于控制节点。
- **Acceptance Criteria Addressed**: AC-1, AC-4, AC-9（额外故障证据，非扩大真机范围）
- **Test Requirements**:
  - `rule` TR-9.1: 保存 stop/stale/resume/recovery/landing 时间戳、request_id、审计和 tick 指标；恢复后不得出现 NAVIGATE/PAUSED 旧任务恢复。
  - `rule` TR-9.2: 演练结束恢复 Agent 并清理本栈进程；结果如实标注 PX4 failsafe 与节点 RTL 的可观察边界。
- **Completion Evidence（仅节点级联合断流与 ULog 归因）**:
  - `20261213_104605/agent_status_outage_drill.json`：NAVIGATE 中停止自有 Agent 组，status/odom 均 stale；最终 landed+disarm。
  - `agent_outage_verification.json`：odom 保护先进入**控制器内部 RTL**，VehicleStatus 3 s stale 锁存随后发生；`system-status-stale`、`-recovered(locked)`、`-landed` 审计各 1 条。首次 fresh 后的 110 个样本无旧任务状态，但其中 93 个 status/odom 均 fresh、17 个再次 stale。
  - `ulog_interpretation.json`：PX4 于 ULog 31.960 s 进入 nav_state=2、failsafe=1，`offboard_control_signal_lost=1`；全程未观察 AUTO_RTL(5)。地面真值最终也在距 home 约 32.9 m 处，不能声称节点 RTL 成功引导返航或精准落地。ULog 的 command 记录未见 RTL，但不能据此否认节点日志中的请求。
  - 范围限制：这是 Agent 联合传输中断，不是单 VehicleStatus 话题且 odom 持续新鲜的注入；首次 `103932` 因路径错误未执行故障注入，安全 RTL 落地后才用新架次重跑。
  - 新增 `stop_sitl_stack.sh` 按 run_id 和进程身份精确清理，KILL 前复核身份；`run_agent_status_outage.py` 对 stop 调用异常也会尝试 resume。本轮 WSL 进程已全部停止。
- **最终解锁证据（单 status 话题）**: `20261213_113539` 使用新增 `vehicle_status_gate` 仅阻断转发给控制节点的 VehicleStatus，odom 持续 fresh（约 0.003 s）、landed/setpoint/command 不经过 gate。status 3 s stale 后控制器锁存 RTL；恢复后 ULog 见 `nav_state=5 AUTO_RTL`、failsafe=0、command=20 三次，293 个恢复后样本全部 status/odom fresh 且无旧任务状态，最终 landed/disarm。`ulog_interpretation.json` 记录落点距 home 约 0.40 m（SITL 小范围，不代表真实精度）。
- **保留的异常证据**: `20261213_104605` 联合 Agent 断流导致 PX4 offboard signal lost/failsafe，未观察 AUTO_RTL，最终在距 home 约 32.9 m 处着陆；该架次不能写成成功 RTL 返航。它与 `113539` 的单话题结果分别保留，不外推为所有断流组合均安全。
- **清理与回归**: 新增 gate 默认不启用，仅 `MANGO_STATUS_GATE=1`；`stop_sitl_stack.sh` 精确清理 gate/control/clock/PX4/Agent。Task 9 所需节点与 ULog 证据齐全；全量回归与最终独立复核见 R6。

## Task 8: 全量回归、使用文档与独立复核
- **Status**: `completed`
- **Completion Evidence**:
  - 最终全量离线 `196 tests`、exit 0、PASS；前端 build 成功；WSL colcon 成功；30/30 事件 SHA-256 一致；使用说明已更新。
  - R1~R3 的 actionable findings 均转为 Issue 并闭环；`review.md` 记录 R1 fail、R2 fail、R3 fail、R4 blocked、R5 最终独立 `pass`，AC-1~AC-9 均有独立证据。
  - 额外飞行中 VehicleStatus 断流 RTL 注入、正式 3306 登录/同步联调仍明确未验证；不冒充已完成。
- **Priority**: medium
- **Depends On**: Task 7
- **Description**:
  - 运行新增测试、`test_ros2_logic`、平台构建、Python 编译和离线验收；复核事件哈希。
  - 更新平台使用说明与项目记忆，明确启动顺序、端口、密钥位置、故障处理、已验证/未验证范围。
  - 队列清空后创建 `review.md`，由独立上下文按规格复核代码、测试和飞行证据；发现问题转为 pending issue。
- **Acceptance Criteria Addressed**: AC-8, AC-9
- **Test Requirements**:
  - `rule` TR-8.1: 相关测试全部通过；若 155 项离线验收因 WSL 环境受限不能执行，记录 blocked 证据而不是声称通过；30 组事件 SHA-256 与运行前一致。
  - `rule` TR-8.2: 文档包含一键/分步启动、停止、Token 配置、MQTT 主题、SITL 安全边界和故障排查；不含真实密钥。
  - `rule` TR-8.3: 独立 Review 对每项 AC 给出 pass/fail/blocked 与证据，最终结果为 pass 才可交付。
