# PX4 SITL 实时控制与 MQTT 桥接 - 产品需求文档

## Overview
- **Summary**: 在现有 Web 平台中接入真实 PX4 SITL Offboard 控制链路与本机 MQTT 遥测链路，使平台从历史证据回放升级为可在明确安全边界内执行仿真任务的控制台。
- **Purpose**: 打通“网页指令—本机代理—ROS 2/PX4—状态与证据”以及“MQTT 传感器—设备档案—平台遥测”两条链路，为后续 HITL、ESP32 和真实设备接入建立可复用基础。
- **Target Users**: 项目开发者、答辩演示人员、后续设备联调人员。

## Goals
- 在空场景 PX4 SITL 中完成经授权的解锁、起飞、本地 NED 航点、暂停/继续、RTL、落地和 disarm 状态确认。
- 在网页显示真实连接、定位、armed、nav_state、高度、速度、航点和任务状态，不把历史回放冒充实时状态。
- 启动本机 MQTT Broker，接收模拟环境节点的 JSON 遥测并展示；将实时飞行状态发布为只读 MQTT 消息。
- 对控制指令进行本机认证、参数校验、幂等处理、二次确认和审计。
- 保持 MQTT 故障与飞行控制解耦，并保存可复跑脚本、测试和飞行证据。

## Non-Goals
- 不接入或解锁真实 Pixhawk/真机，不开展 HITL、果园首飞、障碍规避或真实喷施。
- 不完成 UTM/ENU/真实地块/home 配准，不直接执行平台中的本地演示航线或旧事件坐标。
- 不做多机起飞、编队、冲突消解、自动调度、航线优化或 MQTT 多机控制。
- 不开放 MQTT 飞行指令；本轮 MQTT 仅用于传感器接入和飞行状态只读发布。
- 不实现公网暴露、多租户登录、TLS、完整 RBAC、SQL Server 迁移、视频流或自动喷施执行器。

## Background & Context
- 已有 `px4_offboard_node.py` 与 `mission_logic.py`，并在 2026-12-11 完成单机 SITL 四航点、Offboard/Arm、RTL、landed/disarmed 与 ULog 证据。
- 当前节点是一次性任务状态机，缺少网页所需的暂停/继续、在线指令接口、命令幂等和实时状态 API。
- Windows 平台运行于 `127.0.0.1:8787`；PX4 v1.15.2、ROS 2 Jazzy、px4_msgs 与工作区位于 WSL `Ubuntu-24.04`。当前未发现 PX4、MicroXRCEAgent、MQTT Broker 或相关端口在运行。
- 平台已有 HTTP 设备登记、Token 哈希和 JSONL 遥测；可复用设备模型与前端页面，但不能把 HTTP 上报状态冒充 MQTT 在线。
- 用户已确认范围为“PX4 SITL 完整可控 + 本机 Mosquitto/模拟节点”，并允许项目内依赖。优先使用 Python 项目内 Broker/客户端依赖；若必须 apt 安装系统级 Mosquitto，需在实施前另行说明并取得确认。

## Functional Requirements
- **FR-1 实时连接与状态**: 控制网关提供健康检查和结构化飞行状态，包括 odom 新鲜度、position NED、armed、nav_state、failsafe、landed、preflight、home、任务状态、当前航点和最近错误。
- **FR-2 安全任务启动**: 仅当网关模式为 SITL、飞行器 disarmed、preflight 通过、定位新鲜且 home 稳定时，才允许创建并启动任务。任务使用当前 home 转换得到的局部 NED 坐标；默认空场景、最大相对高度和水平围栏受限。
- **FR-3 航点与暂停继续**: 支持至少 4 个本地 NED/相对 home 航点；飞行中可暂停到当前位置并继续原任务。暂停不得推进航点超时，继续后不得因暂停时长立即误判超时。
- **FR-4 RTL 与结束确认**: 支持经确认的 RTL；RTL 后停止航点设定点流，只有同时观察到 `landed=true` 与 `armed=false` 才显示完成。不提供正常/空中 disarm 指令。
- **FR-5 故障保护**: 定位失效、Offboard 丢失、failsafe、围栏/高度越界、状态机异常和航点超时沿用或强化 RTL 行为；控制网关退出时不得继续发送旧航点。
- **FR-6 认证与审计**: WSL 控制网关与 Windows 代理之间使用高熵本机 Token；所有控制请求验证 Token、请求 ID、时间戳/来源和参数。记录 accepted/rejected、请求 ID、动作、操作者、时间、结果与原因；密钥不落前端、不写日志。
- **FR-7 网页交互**: 新增/升级“实时控制”工作台，显示实时状态、连接链路、任务进度和审计；启动、暂停/继续、RTL 等操作按状态启用，危险操作需确认，命令结果和错误可见。
- **FR-8 MQTT 设备接入**: 本机 Broker 监听回环地址；模拟节点以独立设备身份发布温度、湿度、风速、电量等 JSON。桥接层校验主题、设备登记、载荷大小/字段和设备密钥，保存遥测并更新 MQTT 最后在线时间。无效设备/载荷被拒绝并计数。
- **FR-9 MQTT 飞行只读发布**: 将实时飞行状态以限定频率发布到独立只读主题，消息包含 `SITL`、时间戳和数据来源；MQTT 断开不影响 Offboard 循环与网页经控制代理执行的 RTL。
- **FR-10 启动与复现**: 提供启动/停止脚本或明确命令，启动空场景 SITL、Agent、ROS 时钟桥、控制网关、MQTT Broker 和模拟节点；保存环境、日志、指令审计、状态摘要和必要的 ULog 路径。脚本只清理自己启动的进程组，不使用全局 pkill。

## Non-Functional Requirements
- **NFR-1 实时性**: 飞行设定点继续由 WSL 内 10 Hz ROS 定时器发布；网页状态目标刷新周期不超过 2 s，MQTT 发布不进入飞控实时循环。
- **NFR-2 可靠性**: HTTP/代理超时、WSL 中断、MQTT 断线和网页刷新不得导致重复 Arm 或重复执行同一请求 ID；恢复后以 PX4 实际状态为准。
- **NFR-3 安全边界**: 所有启动配置显式标记 `SITL_ONLY`，拒绝真机/HITL 模式；默认仅绑定回环地址，不向局域网/公网暴露控制端口。
- **NFR-4 可测试性**: 暂停/继续、启动条件、请求幂等、参数边界、MQTT 主题/载荷校验可在无飞行条件下自动测试；真实飞行结论必须来自独立 SITL 证据。
- **NFR-5 可追溯性**: 每项飞行结论关联运行目录、日志、审计和 PX4 状态；不得把单元测试、Mock 或历史 square 记录写成本次实时飞行通过。
- **NFR-6 兼容性**: 不升级 ROS 2、Gazebo、PX4 版本矩阵；保留 v1.15.2 `vehicle_land_detected` 修补和现有事件/证据只读约束。

## Constraints
- **Technical**: Windows 无 ROS 2/PX4；飞控实时节点必须运行在 WSL。平台后端为 Python 标准库，前端为 React；新增依赖优先进入项目内依赖目录或独立虚拟环境。
- **Safety**: SITL 也必须使用明确的 preflight、围栏和 RTL 逻辑；禁止通过 MQTT 或未认证 HTTP 直接发送 `VehicleCommand`。
- **Data**: 旧事件、飞行证据、30 组事件哈希和正式 Word 不得被本功能改写；新运行数据写入独立目录。
- **Process**: 方案经用户批准后才能实施；真实 Arm/起飞仅可在空场景 SITL 自动测试中执行，不得对真实端点发送。
- **Dependencies**: WSL/PX4/ROS 工作区可用；本机端口 8787 已被平台使用，控制与 MQTT 端口需避开现有占用。

## Assumptions
- 本次验证使用 PX4 默认空场景或 equivalent 安全起飞区域，不使用候选果园作为首飞场景。
- WSL 的 PX4 构建、MicroXRCEAgent、px4_msgs 与 `mango_bridge` 可复用；若进程/构建状态失效，只修复本功能所需部分，不升级版本。
- 本机模拟传感器数据明确标记 `SIMULATED_NODE`，不是实测环境数据。
- 平台现有单用户“项目演示用户”仅用于显示，不代表生产身份认证；控制审计中的操作者标记为 `local-demo`。

## Acceptance Criteria

### AC-1: 实时链路与真实状态
- **Type**: `rule`
- **Given**: 空场景 PX4 SITL、Agent、ROS 时钟桥和控制网关已启动。
- **When**: 平台请求实时状态。
- **Then**: 返回与 PX4 一致的 armed/nav_state/landed/preflight、新鲜 odom、NED 位置和任务状态；断开 PX4 或网关后显示未连接/数据过期，不保留“在线”假象。
- **Pass Condition**: 至少一次连续 60 s 状态采样成功，字段完整；停止遥测后在配置的超时阈值内变为 stale/disconnected，且无未捕获服务异常。
- **Evidence**: 状态采样 JSON、网关/代理日志、断线测试记录、网页截图。

### AC-2: 授权启动与安全任务边界
- **Type**: `rule`
- **Given**: 网关处于 SITL_ONLY，且分别准备 disarmed/有效定位、armed、preflight 失败、odom 无效和越界参数场景。
- **When**: 请求启动任务。
- **Then**: 只有满足全部 preflight 条件且参数在限幅内的请求被接受；其余返回明确拒绝且不发送 Arm/Offboard 请求。
- **Pass Condition**: 单元测试覆盖每种拒绝条件；SITL 首次启动前有真实 disarmed/preflight/home 证据；越界高度、围栏、NaN、错误坐标系和重复请求均不能创建新任务。
- **Evidence**: 自动测试输出、请求/响应审计、preflight JSON、参数校验日志。

### AC-3: 四航点飞行与暂停继续
- **Type**: `rule`
- **Given**: 通过 AC-2 的空场景 SITL，任务为相对 home 的至少 4 个安全航点，高度不超过配置上限。
- **When**: 启动任务，在至少一个航点飞行中暂停并等待超过正常航点超时的一部分，再继续，直至完成航点。
- **Then**: 暂停期间保持当前位置且不推进 index；继续后恢复当前航点，不因暂停时长触发航点超时；最终进入 RTL。
- **Pass Condition**: 本次运行日志同时出现 ARM、OFFBOARD、起飞高度、至少 4 航点推进、PAUSED、RESUMED、RTL；位置轨迹和时间戳支持上述顺序，无坠毁、越界或非预期 FAILED。
- **Evidence**: 本次 `results/live_control/` 运行目录、offboard 日志、状态 JSONL、轨迹图/摘要、ULog（若可取得）和审计。

### AC-4: RTL、落地确认与故障保护
- **Type**: `rule`
- **Given**: 任务飞行中或暂停中。
- **When**: 用户请求 RTL；另在无飞行器单元测试中注入 odom 失效、failsafe、Offboard 丢失和航点超时。
- **Then**: RTL 后停止航点设定点重发，PX4 进入 AUTO_RTL；只有 landed=true 且 armed=false 才 COMPLETE；故障注入均产生 RTL，且没有空中 disarm 指令。
- **Pass Condition**: 一次真实 SITL RTL 完整落地/disarm；四类故障的纯逻辑测试通过；审计和消息中不存在 `ARM_DISARM param1=0` 的空中解除武装路径。
- **Evidence**: commander/land_detected 输出、状态序列、故障测试、代码检索与审计。

### AC-5: 控制认证、幂等和审计
- **Type**: `rule`
- **Given**: 控制代理与网关运行，配置有效 Token 和测试请求 ID。
- **When**: 发送无/错误 Token、非法来源、重复请求 ID、过期请求和不允许状态转换的请求。
- **Then**: 非法请求返回 401/403/409/400 中适当错误且不执行；重复请求 ID 返回同一处理结果而不再次 Arm/RTL；所有接受和拒绝均进入审计，Token 不明文出现在日志/前端。
- **Pass Condition**: 安全测试全部通过，审计可按 request_id 关联；日志扫描无完整 Token，前端构建产物不含 Token。
- **Evidence**: 自动测试、HTTP 状态码表、审计 JSONL、密钥扫描结果。

### AC-6: MQTT 传感器接入与故障隔离
- **Type**: `rule`
- **Given**: 本机 Broker、MQTT 桥接和已登记模拟节点运行。
- **When**: 模拟节点发布有效遥测，随后发布错误 Token、未登记设备和非法载荷，并停止/重启 Broker。
- **Then**: 有效遥测显示为 `MQTT + SIMULATED_NODE` 并落盘；无效消息被拒绝/计数；Broker 断开显示重连中，恢复后续传；飞行设定点和控制状态不依赖 Broker。
- **Pass Condition**: 至少 20 条有效消息被接收，3 类无效消息均未污染设备遥测；Broker 停止期间网关仍以 10 Hz 运行且可通过独立控制代理请求 RTL（若在飞行则结合 AC-4）。
- **Evidence**: MQTT 测试报告、设备 JSONL、桥接日志、重连与飞行循环时间证据。

### AC-7: MQTT 只读飞行状态
- **Type**: `rule`
- **Given**: 实时 SITL 状态正在更新。
- **When**: 订阅约定的飞行状态主题并检查消息和权限/入口。
- **Then**: 收到含 SITL 标记、时间戳、armed、nav_state、位置和任务状态的消息；不存在通过 MQTT 触发 Arm、起飞、RTL 或改航点的处理路径。
- **Pass Condition**: 连续收到至少 10 条与网关状态一致的消息；代码与主题处理测试证明 flight topic 为只读，命令 topic 不被订阅执行。
- **Evidence**: 订阅抓包/JSON 样例、自动测试、代码路径说明。

### AC-8: 实时工作台可用性与视觉一致性
- **Type**: `rubric`
- **Dimension**: 实时控制信息架构、状态可理解性和交互安全性。
- **Scale**: 1-5
- **Anchors**: 1 = 只是原始日志或按钮堆叠，状态不明且易误操作；3 = 能看到主要状态并执行流程，但确认/错误/禁用不完整；5 = 连接、飞行、MQTT、任务进度和审计分区清晰，危险操作有确认与后果说明，禁用原因和错误明确，沿用现有字体/配色且无明显溢出。
- **Pass Threshold**: >= 4
- **Evidence**: 桌面与窄屏截图、真实浏览器操作记录、控制台错误检查。

### AC-9: 回归、构建与独立复核
- **Type**: `rule`
- **Given**: 实现完成。
- **When**: 运行现有 ROS 2 逻辑测试、离线验收、Python 语法检查、前端生产构建和新增测试。
- **Then**: 所有相关测试通过，原始事件哈希不变；独立复核确认证据范围与未验证项。
- **Pass Condition**: 现有 155 项离线验收不减少且通过（若环境受限需明确 blocked），`test_ros2_logic` 全通过，前端 build 成功，30 组事件 SHA-256 无变化，最新独立 Review=pass。
- **Evidence**: 测试日志、构建输出、哈希复核、review.md。

## Open Questions
- 无（本轮范围已由用户确认为 SITL 完整控制、本机 MQTT 与模拟节点；实机不在范围内）。
