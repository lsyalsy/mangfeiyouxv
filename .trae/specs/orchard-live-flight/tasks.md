# 芒飞有序 · 果园动态仿真与网页实时展示 - 实施计划

## Task 1: 固化最终场景数据与可复现导出
- **Status**: `completed`
- **Completion Evidence**:
  - `rule` TR-1.1 PASS：Blender 4.5 后台只读重开 `orchard_final_clean.blend`，4921 个唯一 ID、全部 scale=2、CSV 位置错误 0；见 `源码/results/orchard_live/evidence/blender_reopen_tree_check.json`。
  - `rule` TR-1.2 PASS：`asset_preservation_check.json` 记录 90 个原始资源文件无变化；旧静态 SDF 保留，live 世界独立目录。
  - `rule` TR-1.3 PASS：`test_orchard_coords.py` 等坐标往返测试通过（包含于最终 85 项相关 Python 回归）。
- **Priority**: high
- **Depends On**: None
- **Description**:
  - 从 `orchard_final_clean.blend` 的 Empty 对象导出权威 `final_trees.csv`，包含 tree_id、variant、x/y/z、actual_height_m、scale_multiplier；保留旧 `annotated_2x_trees.csv`。
  - 将临时 `export_gazebo_preview.py` 整理为项目内可重复运行的导出脚本，默认读取最终 `.blend`，不重建树林、不覆盖原始资源。
  - 生成 `live_orchard_manifest.json`：场景原点、Blender/Gazebo/PX4 NED/local ENU/Three 变换、5 个站点、动态机站点、网格文件、树数、贴图和静态机清单。
  - 保留现有 `orchard_static` 与 `orchard_preview.sdf`，新飞行资产使用独立目录或明确的 live 文件名。
- **Acceptance Criteria Addressed**: AC-1, AC-3, AC-8
- **Test Requirements**:
  - `rule` TR-1.1: 重新打开 `.blend` 并核对导出 CSV，树数为 4921、ID 唯一、全部 scale=2；CSV 与 Empty 位置误差为 0，旧 CSV 未覆盖。
  - `rule` TR-1.2: 导出前后原始 `3D资源/` 文件哈希/修改时间不变；现有静态 SDF 仍可单独加载，飞行世界不依赖覆盖旧文件。
  - `rule` TR-1.3: 对清单中的坐标变换做往返单元测试，至少覆盖 SITE_03、home 北/东各 10 m、高度 12 m，误差小于 1e-6。
- **Notes**: 不盲目重跑 `refine_final_for_gazebo.py`，避免从旧文件重建并覆盖最终成果。

## Task 2: 构建可飞果园世界与一键生命周期
- **Status**: `completed`
- **Completion Evidence**:
  - `rule` TR-2.1 PASS：`orchard_final_11`、`orchard_web_12` 启动日志均有 `GZ_READY`、`PX4_ODOM_READY`、`ORCHARD_SITL_READY`；Gazebo 实体树、x500_live、H 平台由实际截图与 `/stats` 佐证。
  - `rule` TR-2.2 PASS：preflight/home_stable=true，odom_seq 持续增长，11 的 60 s 窗口 seq 增长 5971。
  - `rule` TR-2.3 PARTIAL：重复启动、UDP 8888 冲突、停止与之后多次干净启动通过；未做完整两轮自动化重启矩阵，故 AC-8 的该细项仍需独立审查判定。
  - `rule` TR-2.4 PASS_WITH_WARNINGS：实际飞行未见 ODE assertion、持续 spawn 失败或碰撞/翻车；PX4 末尾有 time-sync 警告，未记为无警告。
  - `rubric` TR-2.5：4/5。H 平台、x500、果树和远山清晰，见 `evidence/gazebo_x500_pad.png`；全局视角见 `gazebo_orchard_overview.png`。默认近景已固化，自动跟随未验收。
- **Priority**: high
- **Depends On**: Task 1
- **Description**:
  - 基于现有地形/道路/树冠/树干/停机坪网格生成 Gazebo live world；保留全部视觉树，不将高面数树干三角网格作为碰撞。
  - 为地形和必要停机坪设置稳定碰撞；动态机使用 PX4 x500 标准模型，其余四架保留明确的静态展示模型或从飞行世界移除以免误认。
  - 配置 WSLg GUI、光照、天空、初始相机、合理阴影/纹理与视距；提供 headless 选项用于自动验证。
  - 新增 `start_orchard_sitl.sh`、Windows 启动入口和停止机制，按 Gazebo clock/world、创建能力、Agent、PX4、ROS bridge、control 的依赖顺序就绪；避免重复 world/spawn 和全局 pkill。
  - 清理陈旧 session，写入 run_id、环境、PID/进程组和日志位置；提供只读状态查询。
- **Acceptance Criteria Addressed**: AC-2, AC-7, AC-8
- **Test Requirements**:
  - `rule` TR-2.1: 全新启动后 `gz topic -e -t /clock -n 1` 有连续仿真时间，world 名称唯一，x500 只出现一次，创建服务/实体查询通过；日志出现 `ORCHARD_SITL_READY`。
  - `rule` TR-2.2: PX4 与 Agent 连接成功，ROS 收到有效 VehicleOdometry/VehicleStatus；disarmed 状态下 3 s 位置稳定且 home 提交成功。
  - `rule` TR-2.3: 连续两次执行干净停止/启动，停止后本栈 PID/进程组不存在且无残留 x500；重复启动或端口占用时明确拒绝，不连接到不明旧 world。
  - `rule` TR-2.4: Gazebo 日志无 ODE `vertices` assertion、无持续缺法线/材质错误、无反复 spawn 失败；关键错误须区分已证实非致命警告。
  - `rubric` TR-2.5: Gazebo 初始展示质量；scale 1-5；1=黑屏/严重破面/无法看见飞机，3=完整但光照构图或阴影一般，5=果园道路清晰、飞机醒目、视角适合演示且无明显闪烁/穿地；阈值 >=4；证据为 WSLg 实际截图。
- **Notes**: 若采用 PX4 自动 spawn，先验证 `/world/<world>/create` 服务和 `PX4_GZ_STANDALONE` 路径；若直接在 world 中包含 x500，则使用 `PX4_GZ_MODEL_NAME` 绑定，避免双重 spawn。

## Task 3: 生成净空航线、校准坐标并完成真实首飞
- **Status**: `completed`
- **Completion Evidence**:
  - `rule` TR-3.1 PASS：7 点、12 m、70 m 围栏、25 m 高度上限；静态 `conflict_count=0`。
  - `rule` TR-3.2 PASS：坐标纯函数往返/轴向测试通过；实际飞行 home 与 Gazebo 方向一致，网页轨迹和 Gazebo 同架次可见。
  - `rule` TR-3.3 PASS：`orchard_final_11` 7/7 HOLD、COMPLETE、landed=true、armed=false，无 localization_fault；最大相邻 odom 跳变 0.887 m。`20261214_201329` 有界面完整 7 点，`orchard_web_12` 为当前版本网页 RTL 架次。
  - `rule` TR-3.4 PASS：`orchard_verify_05` 已验证 pause/resume 和手动 RTL；当前版本 `orchard_web_12` 经真实网页再次验证 start/pause/resume/RTL 并安全落地。
  - 实际航迹复核：7 点 HOLD 水平误差均值 0.433–0.837 m、最大 1.577 m；水平 4 m 内空中树顶采样 0，见 `evidence/actual_track_clearance.json`。树木无碰撞体，这不是碰撞/避障认证。
- **Priority**: high
- **Depends On**: Task 1, Task 2
- **Description**:
  - 以 SITE_03 为默认 home，从最终道路中心线和树位选择 6~10 个航点；控制在水平 80 m、相对高度 2~30 m 内，并依据每点地形高程设置超树冠安全高度。
  - 使用最终网格/树高执行点与线段净空检查，输出每点地形、高度、最近树距离、航段采样和冲突列表；必要时缩小到已验证的小块闭环，而不是放宽安全上限。
  - 生成控制网关直接接受的 `orchard_mission.json` 和网页可显示的 local ENU/Three 航线；保留“合成演示、非真实作业”标记。
  - 先执行低高度、短距离北向/东向坐标校准，再执行完整任务；验证 Gazebo/PX4/网页方向一致。
  - 完成至少一次 arm→offboard→takeoff→waypoints→RTL→land→disarm；修复实际发现的地形高度、home、航点或控制问题。
- **Acceptance Criteria Addressed**: AC-3, AC-4, AC-6
- **Test Requirements**:
  - `rule` TR-3.1: 航线 JSON 通过现有 `validate_start_request` 和 `MissionConfig`，点数/半径/高度/超时合法；净空报告零冲突，航段地形采样无无效区。
  - `rule` TR-3.2: 坐标校准中 PX4 北向位移对应 Gazebo +Y、网页 -Z，东向位移对应 Gazebo +X、网页 +X；方向误差不超过 5°，无镜像或高度反号。
  - `rule` TR-3.3: 一次无人工接管的完整架次最终 COMPLETE，具备全部航点到达、RTL、landed、disarmed 证据，且无碰撞/翻车/持续 failsafe；保存状态、事件、审计和 commander 输出。
  - `rule` TR-3.4: 至少在仿真中验证一次 pause/resume 和一次 RTL；可使用独立短架次，验证后均安全落地。
- **Notes**: 不允许通过删除树木、降低碰撞真实性或手工修改状态 JSON 使任务“通过”。若 80 m 内无满足净空的闭合路线，先报告具体阻塞并选择更小安全验证区域。

## Task 4: 丰富遥测并提供连续网页状态流
- **Status**: `in_progress`
- **Completion Evidence**:
  - `rule` TR-4.1 PASS：坐标、序号去重、非有限值与 stale 纯函数测试通过。
  - `rule` TR-4.2 PASS：`orchard_final_11` 60 s JSONL 201 帧/3.35 Hz；`orchard_web_12` 真实 SSE 59.672 s 收到 120 事件/2.011 Hz，seq 31348→37318，无 stale/断连。
  - `rule` TR-4.3 PARTIAL：SIGSTOP 后平台状态 3.25 s 标记 stale、恢复后 0.12 s 恢复；SSE/cache_stale 与心跳问题经 R1 修复并有 85+7 项测试。浏览器 EventSource 断网自动重连未做完整断网实测。
  - `rule` TR-4.4 BLOCKED：MQTT Broker 未连接，三通道一致性未验证。
- **Priority**: high
- **Depends On**: Task 2
- **Description**:
  - 在 `flight_control_node` 中增加姿态/航向、相对 home 高度、场景坐标、航线版本/原点和序号等兼容字段；保持现有 NED 字段和 JSONL schema 主版本可解析。
  - 记录 Gazebo ground-truth 或 ROS 位姿用于交叉校验；明确区分 PX4 状态与 Gazebo 真值。
  - 平台新增认证的 `/api/live/stream`（优先 SSE）或等效连续只读通道，复用当前状态缓存/网关；支持 run_id、序号、断线重连和 stale/cached 标记。
  - 统一 HTTP 轮询与 MQTT 发布字段；浏览器不直接持有飞控 Token，也不能通过流接口发送指令。
- **Acceptance Criteria Addressed**: AC-5, AC-9
- **Test Requirements**:
  - `rule` TR-4.1: 纯逻辑测试覆盖 NED→local ENU→Three、高度、yaw、run_id 变化、旧序号/重复帧、非有限值和 stale 判定。
  - `rule` TR-4.2: 连续 60 s 记录中同一 run_id 的位置与任务阶段持续更新；目标 >=4 Hz，若实际受网关 0.5 s 写盘限制则至少 2 Hz，并如实记录实测值。
  - `rule` TR-4.3: 停止节点或阻断状态源后 3 s 内数据标记过期；重启后 run_id 改变，旧轨迹不会混入新架次；SSE 断线可自动重连且不重复追加同序号点。
  - `rule` TR-4.4: MQTT 可用时核对同一时刻 HTTP/SSE/MQTT 的 run_id、位置和阶段一致；Broker 不可用时记录 blocked，不把它表述为已验证。
- **Notes**: 先保留 0.5 s 持久化节奏，实时内存快照可单独提高频率；避免高频写 JSONL 成为性能瓶颈。

## Task 5: 制作网页全局果园资产与实时三维组件
- **Status**: `completed`
- **Completion Evidence**:
  - `rule` TR-5.1 PASS：`orchard_showcase_06` 与 `orchard_web_12` 实际加载 4921 株、5 个变体全部图元、地形/道路/无人机；无贴图 404、无控制台错误。
  - `rule` TR-5.2 PASS：7 项前端测试覆盖坐标、seq 去重、新 run 清轨迹、6000 点上限、心跳与 stale。
  - `rule` TR-5.3 PASS：浏览器已验证 home/全航线/俯视/缩放/图层/跟随按钮存在且早期视角操作有可见响应；`web12` 验证 HD/流畅/HD 实际切换。自动跟随效果未单独量化。
  - `rubric` TR-5.4：4/5。全局果园、橙色轨迹和飞行仪表同屏，最终截图 `evidence/web_final12_complete.jpg`；弱机器长期性能和构图仍有提升空间。
- **Priority**: high
- **Depends On**: Task 1, Task 4
- **Description**:
  - 从最终 Gazebo/Blender 资产生成网页优先的 GLB：保留全部 4921 株的合并/实例化视觉，地形、道路、停机坪和动态机参考点完整；控制纹理和文件大小，不删除树。
  - 扩展或新增实时果园场景组件，统一使用 `live_orchard_manifest`，支持加载进度、失败回退、图层、缩放、旋转、俯视、复位和跟随。
  - 用真实状态驱动飞机模型的位置/朝向、高度、航线与累积轨迹；对重复序号去重，对短时间抖动做有限插值，断线保留最后位置并显示过期。
  - 驾驶舱和果园页明确区分“全局合成果园实时视图”和旧 12 株展示图；保留旧组件作为静态回退。
- **Acceptance Criteria Addressed**: AC-1, AC-6, AC-7
- **Test Requirements**:
  - `rule` TR-5.1: GLB/清单加载成功，网页场景树数或实例统计为 4921，无贴图 404；模型坐标与清单一致，加载失败时可回退且不显示虚假实时在线。
  - `rule` TR-5.2: 使用录制的真实 `status.jsonl` 做前端回放测试，同一 NED 点映射到预期 Three 坐标；轨迹按序号增长，重置 run_id 后清空旧轨迹。
  - `rule` TR-5.3: 实时模式下飞机移动、航向和高度与状态一致，支持跟随/自由视角；图层开关和视角按钮均有可见效果。
  - `rubric` TR-5.4: 网页展示质量；scale 1-5；1=模型错误/无法定位，3=完整但视觉或交互明显粗糙，5=场景清晰、飞机与轨迹易追踪、布局协调且运动连续；阈值 >=4；证据为实际浏览器截图和交互记录。
- **Notes**: 不使用外部占位图替代实际果园；若 GLB 较大，使用 Draco/meshopt 等可行压缩或分块加载，但须验证离线可用。

## Task 6: 接入任务选择、安全控制和端到端操作
- **Status**: `in_progress`
- **Completion Evidence**:
  - `rule` TR-6.1 PASS：未登录 401、缺 CSRF 403、错误果园 ack 400；R1 发现的“省略 mission_id 注入自定义航点”已修复并有回归测试。相同 request_id 幂等逻辑由现有 `test_live_control.py` 覆盖；VIEWER 实时路由专项未在隔离 MySQL 重跑。
  - `rule` TR-6.2 PASS：`orchard_showcase_06` 完成真实浏览器 7/7 任务；当前版本 `orchard_web_12` 经真实网页完成 start、7/7 HOLD、第 5 点前 pause/resume、剩余航点和 RTL，最终 COMPLETE/landed=true/armed=false；四个 request_id 与审计已保存。
  - `rule` TR-6.3 PARTIAL：离线缓存/stale 已实测，错误原因与确认弹窗可见；完整断网和请求超时的浏览器提示未做故障注入。
  - `rule` TR-6.4 PASS：`npm run build` 成功，7 项新增前端测试通过；相关 Python 85 项通过。
- **Priority**: high
- **Depends On**: Task 3, Task 4, Task 5
- **Description**:
  - 网页加载已校验的果园任务摘要，提供“启动演示任务 / 暂停 / 继续 / 返航降落”操作；沿用安全确认、CSRF、角色、request_id、请求状态轮询和审计。
  - 显示 home、当前航点、任务进度、相对高度、速度、nav/arming/land/failsafe、数据年龄、run_id 和合成/未配准警示。
  - 防止重复点击和重复 start；请求已受理但结果未知时保持“未知/待查询”，不自动重试危险命令。
  - 增加 Windows/浏览器可执行的端到端验证路径，并用实际 API 而非 mock 完成一次架次。
- **Acceptance Criteria Addressed**: AC-5, AC-6, AC-9
- **Test Requirements**:
  - `rule` TR-6.1: 未登录/无写权限请求被拒绝，写操作缺少 CSRF/安全确认被拒绝；相同 request_id 重放不产生第二次 arm/start。
  - `rule` TR-6.2: 浏览器实际完成启动并看到 run_id、实时位置、轨迹和航点进度；暂停/继续与 RTL 按钮调用正确 API，最终显示已落地/disarmed。
  - `rule` TR-6.3: 断网/网关离线、请求超时和拒绝原因在界面可见；旧缓存明确标为缓存或过期，不允许据此再次自动启动。
  - `rule` TR-6.4: `npm run build` 成功，新增前端逻辑测试通过，现有实时控制面板测试不回归。
- **Notes**: 浏览器自动化不保存密码、Token 或 Cookie 到交付证据。

## Task 7: 两端性能与视觉打磨
- **Status**: `in_progress`
- **Completion Evidence**:
  - `rule` TR-7.1 PARTIAL：Gazebo 采集 65 s，平均 RTF 1.022、中位/分位数待复核；网页有 5.013 s/29.53 FPS 与 20.004 s/165.02 FPS 两次不同视口采样。缺连续 60 s 浏览器资源/帧采样和同口径 CPU/显存数据。
  - `rubric` TR-7.2：4/5（实现者初评，待独立审查）。Gazebo 近景和网页最终截图可读，HD/流畅开关已实测；尚无同架次两端短视频。
- **Priority**: medium
- **Depends On**: Task 2, Task 5, Task 6
- **Description**:
  - 实测 Gazebo GUI 与浏览器在演示分辨率下的帧率、CPU/内存/显存或渲染回退情况；根据证据调整阴影、贴图、像素比、更新频率和视距。
  - 调整 Gazebo 初始跟随相机、光照和飞机可见性，必要时增加不干扰飞控的视觉标识；网页保持同一构图语言。
  - 提供“高/性能”画质选择（至少在网页）和 Gazebo headless 验证模式；不以减少 4921 株作为性能优化手段。
- **Acceptance Criteria Addressed**: AC-7, NFR-4
- **Test Requirements**:
  - `rule` TR-7.1: 记录连续至少 60 s 的 Gazebo 和浏览器资源/帧采样；若低于 30 FPS，实施有证据的优化并复测，仍不足则明确实际帧率、软件渲染限制和可用画质档位。
  - `rubric` TR-7.2: 两端最终视觉与运动质量达到 AC-7 的 >=4 阈值；保存 Gazebo 和网页同架次截图/短视频及说明性证据 JSON。
- **Notes**: 不承诺未实测的 60 FPS；优先保证物理实时因子、控制稳定和飞机可观察。

## Task 8: 回归验证、生命周期复核与交付证据
- **Status**: `in_progress`
- **Completion Evidence**:
  - `rule` TR-8.1 PARTIAL：相关 85 项 Python、7 项前端测试和生产构建通过；全量 discovery 另有 `test_verify_offline` 重复 event_id 历史失败，未完成 30 组事件 SHA-256 对比。
  - `rule` TR-8.2 PASS：11 完整航线、12 当前版本真实网页 start/pause/resume/RTL，以及停止与 stale 证据均已保存。
  - `rule` TR-8.3 PENDING：R1 为 fail；两个 P1 已修复并补回归，等待 R2 独立复审。
- **Priority**: high
- **Depends On**: Task 3, Task 4, Task 5, Task 6, Task 7
- **Description**:
  - 运行新增 Python/ROS 测试、现有 `test_ros2_logic`、平台相关测试、前端构建和可行的离线验收；核对业务事件哈希未受影响。
  - 完成干净停止/重启、旧 session 清理、端口冲突和关键进程退出测试；整理启动入口与实际验证摘要，不主动新建说明文档。
  - 保存 `live_flight_validation.json`，区分 pass/fail/blocked、真实覆盖范围和未验证项；更新 manifest 的动态仿真状态。
  - 进行独立只读 Review，并将可操作发现落实为修复任务后复审。
- **Acceptance Criteria Addressed**: AC-8, AC-9
- **Test Requirements**:
  - `rule` TR-8.1: 相关测试通过且数量不少于基线；`npm run build` 成功；30 组事件 SHA-256 若运行离线验收则保持不变；所有失败/跳过项有原因。
  - `rule` TR-8.2: 最终再完成一次从干净启动到网页实时显示、完整飞行和停止的验收；交付 `.blend` 路径、live world、启动脚本、网页地址和实测限制。
  - `rule` TR-8.3: 独立 Review 的每个 AC 均有证据，最终结果 pass；若 MySQL/MQTT/GUI 等环境证据不可用，明确 blocked，不以其他通过项抵消。
- **Notes**: 最终回复采用“结论 → 成果文件 → 关键参数 → 限制与下一步”，不声称真实 DEM、真实果园或多机协同已验证。

## Review Issue R1-P1-1: 果园任务白名单可被省略 mission_id 绕过
- **Status**: `completed`
- **Priority**: high
- **Source**: 全新只读 R1
- **Finding**: 原 `prepared_start_payload()` 只在请求含 `mission_id` 时替换批准航线；果园运行时省略 `mission_id` 可提交自定义航点。
- **Fix**: `源码/platform/live_control.py` 在 orchard runtime 的 start 动作缺少 mission_id 时直接返回 400；提供 mission_id 时仍只使用服务端任务文件中的航点、围栏和高度。
- **Completion Evidence**: 新增 `test_orchard_runtime_rejects_missing_mission_id_even_with_custom_waypoints`；最终相关 Python 85 项通过。`orchard_web_12` 真实 start/pause/resume/RTL 未出现回归。

## Review Issue R1-P1-2: SSE 心跳可能掩盖冻结遥测
- **Status**: `completed`
- **Priority**: high
- **Source**: 全新只读 R1
- **Finding**: `server.py` 未正确传递 cache_stale，浏览器又在每次心跳刷新 lastEventAt，冻结状态可能显示在线。
- **Fix**: `live_control.sse_status()` 根据状态年龄计算 stale，cache stale 同时设置 disconnected；server 传递这些字段；前端仅在变化的 server_time 且 connected 时刷新 lastDataAt，心跳只更新 lastEventAt。
- **Completion Evidence**: 新增 Python SSE 测试和 Node“heartbeat cannot make frozen telemetry fresh”测试；`orchard_web_12` 真实 SSE 59.672 s/120 事件无 stale/断连。SIGSTOP/SIGCONT 经 `status()` 实测 3.25 s stale、恢复 0.12 s；最终 SSE 端到端故障注入仍待补。

## Review Issue R1-P2-1: 网页截图证据口径夸大
- **Status**: `completed`
- **Priority**: low
- **Source**: 全新只读 R1
- **Finding**: 原 `live_flight_validation.json` 将 `web_orchard_live_20261214.jpg` 写成最终飞行后，实际为 WAIT_ODOM 就绪画面。
- **Fix**: 改为“web12 前实时场景/WAIT_ODOM”，并保存 `web_final12_complete.jpg` 作为 `orchard_web_12` COMPLETE 后的截图。
- **Completion Evidence**: `build_orchard_validation.py` 使用明确字段 `live_scene_before_web12_flight` 与 `final_flight_screenshot`；最终 JSON 已重新生成。

## Review Issue R2-P1-1: 运行标记缺失时果园白名单 fail-open
- **Status**: `completed`
- **Priority**: high
- **Source**: 全新只读 R2
- **Finding**: 平台仅在 `orchard_runtime_active()` 为真时拒绝省略 mission_id；标记丢失/损坏/超期时可转发自定义航点，飞控节点也未最终强制。
- **Fix**: 新增 `/v1/status` 网关身份查询，无法确认空场景则 fail closed；更重要的是飞控加载批准任务文件，将请求与批准任务经同一 home/默认值校验后的航点及完整配置逐字段比较。加载 manifest 时必须同时提供 mission 文件。
- **Completion Evidence**: 88 项相关 Python 通过，含缺失标记、网关果园身份、离线拒绝、注入航点/围栏/高度/超时回归；真实 `security_check_d` 直接认证绕过平台提交两类自定义 start 均被拒，armed=false、mission_started=false；`orchard_final_13` 批准任务完整 7/7 成功。

## Review Issue R2-P1-2: HTTP 兜底与前端 freshness 口径不一致
- **Status**: `completed`
- **Priority**: high
- **Source**: 全新只读 R2
- **Finding**: `status()` 对新鲜本地缓存未调用统一 stale 归一化；前端未直接识别 `status_fresh/telemetry_fresh/status_age_s`；启动按钮也未服从 stale。
- **Fix**: HTTP/SSE 共用 `sse_status()`，识别 status_stale、status_fresh=false、telemetry_fresh=false、status_age_s>3、cache_stale；前端同步判断；stale 时禁止 start/resume，RTL 保留。
- **Completion Evidence**: Python HTTP 新鲜度子测试和 Node 新增字段测试通过；真实 SSE `sse_stale_fault_e2e.json` 3.0 s stale/disconnected、9.015 s 恢复；`sse_flight13_events.jsonl` 留存 62 条原始事件，最后航点/RTL/落地阶段约 2 Hz、序号连续增长。最终浏览器最新构建复测仍待完成。

## Review Issue R2-P2: 审计目录与证据口径
- **Status**: `completed`
- **Priority**: medium
- **Source**: 全新只读 R2
- **Finding**: 审计固定读取旧 `results/live_control`；验证 JSON 未按最新模板生成；web12 人工 RTL 与自动 mission-complete RTL 顺序需区分；60 s SSE 仅保留尾部样本。
- **Fix**: 审计在果园与旧空场景 latest run 间按审计文件修改时间选择；摘要改为 final13 最新完整飞行、web12 完整 7/7 后人工 RTL 为重复确认；重新生成四 request_id 与完整时间线；新增 flight13 全量原始 SSE 留存及覆盖范围说明。
- **Completion Evidence**: `live_flight_validation.json` 由当前脚本生成，latest=orchard_final_13，request_id 已填入；`control_audit.jsonl` 保留 start/pause/resume/rtl 各两条平台与网关审计。

## Review Issue R3-P1: 最新前端缺少真实浏览器复测
- **Status**: `completed`
- **Priority**: high
- **Source**: 全新只读 R3
- **Fix/Evidence**: 最新 bundle `index-Bbn5iA2l.js` 真实登录并加载 canvas；离线时四个控制按钮全禁用、控制台 0 错误；`ui_fresh_check_e` 新鲜且 home_stable 时启动按钮可用且未点击；SIGSTOP 实际节点后进入 OFFLINE、所有命令禁用并显示果园专用启动提示。见 `evidence/browser_latest_ui_check.json` 与 `web_final_offline_disabled.jpg`。临时账号已停用、凭据已删除。

## Review Issue R3-P2: 缺失 freshness 字段可能按正常处理；确认依赖本地标记
- **Status**: `completed`
- **Priority**: low
- **Fix**: 当前 `mango-live-flight-v1` 且 connected 的快照必须 `status_fresh=true` 且 `telemetry_fresh=true`，否则 stale；前端同口径。批准 mission 预处理设置内部 `_orchard_gateway`，确认回执与实际批准路径一致，发送前删除该内部字段。
- **Evidence**: 新增 Python/Node 回归；最终相关 Python 90 项、Node 7 项通过，生产构建成功。

## Review Issue R3-P2: 主动停止返回 exit 6 且 ready 日志未持久化
- **Status**: `completed`
- **Priority**: low
- **Fix**: stop 写入 `stop_requested`，监控循环正常退出；新日志保留 `GZ_READY/PX4_ODOM_READY/ORCHARD_SITL_READY`。
- **Evidence**: `ui_fresh_check_e` 完整输出显示三项 ready、`ORCHARD_SITL_STOP_REQUESTED`、exit 0。
