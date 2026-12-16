# 果园碰撞、机群与草地真实性提升 - 实施计划

## Task 1: 生成 4921 株简化碰撞资产
- **Status**: `completed`
- **Priority**: high
- **Depends On**: None
- **Description**:
  - 从树位与变体尺寸生成树干圆柱和低面数树冠包络，合并为 Gazebo 可加载的少量 OBJ 网格。
  - 保留视觉网格与原树位，不修改原始资源。
- **Acceptance Criteria Addressed**: AC-1, AC-3
- **Test Requirements**:
  - `rule` TR-1.1: 4921 个唯一 ID 均有 trunk/canopy 碰撞，位置与 CSV 误差 <=1e-5 m；报告含顶点/三角形数且总三角形 <=250000。
  - `rule` TR-1.2: live SDF 的 trunk/canopy collision 均引用新资产，XML 可解析，原视觉/航线文件哈希不被误改。
- **Notes**: 先采用保守的圆柱/低面数冠层包络；具体半径和冠高从现有变体网格测量，不臆造实测尺寸。
- **Completion Evidence**: `tree_collision_coverage.json` 逐树回读 4921×2=9842 个 trunk/canopy 首环锚点，missing=0、max origin error=0；178 chunk、206682 triangles；`export_live_orchard.py` 校验覆盖数及每块 SHA-256。碰撞基准已统一为 CSV `z`，侧面绕序已修正为外向。

## Task 2: 接触探针与批准航线净空复核
- **Status**: `completed`
- **Priority**: high
- **Depends On**: Task 1
- **Description**:
  - 在 Gazebo 中对树干和树冠做低速探针或接触验证。
  - 用同一碰撞包络复算 7 点航线，并在条件允许时执行 PX4 回归。
- **Acceptance Criteria Addressed**: AC-2, AC-3, AC-8
- **Test Requirements**:
  - `rule` TR-2.1: 至少 1 个 trunk 与 1 个 canopy 均有接触/阻挡证据，探针不会直接穿过。
  - `rule` TR-2.2: 批准航线与碰撞包络静态冲突为 0；真实飞行结果按实际覆盖记录，未飞不得标 PASS。
- **Notes**: 探针不得连接 PX4 或发送 Arm；可使用独立简单模型/设定位置。若 Gazebo 接触接口受限，保存失败原因并降级证据。
- **Completion Evidence**: `collision_probe_trunk_final.json` 与 `collision_probe_canopy_final.json` 明确记录 `tree_trunk_0_-1`、`tree_canopy_0_-1` contact；树冠探针 z=4.4526m，高于树干顶。`approved_route_clearance.json`：7 点 6 段 661 采样、0 冲突，0.5m 机球最小净空 5.278m。两次完整 PX4 回归 `20261215_075552`、`20261215_081218` 均 7/7、RTL、landed=true、armed=false，无 failsafe/localization_fault。探针弹开只作接触证据，不解释为避障或安全认证；二次起飞曾因 GPS 垂向漂移预检拒绝，未绕过。

## Task 3: 8 机统一布局与 Gazebo 旋翼动画
- **Status**: `completed`
- **Priority**: high
- **Depends On**: None
- **Description**:
  - 建立 8 架无人机布局：1 dynamic + 7 display，围绕 SITE_03 近景与道路布置。
  - Gazebo 展示机使用轻量机体与可视旋翼；真实 x500 保持 PX4 电机控制。
- **Acceptance Criteria Addressed**: AC-4, AC-5
- **Test Requirements**:
  - `rule` TR-3.1: 布局为 8 唯一 ID、1 dynamic/7 display，home 与任务不变；SDF 引用与坐标校验通过。
  - `rule` TR-3.2: Gazebo 至少 1 架展示机和 x500 有可见/可采样旋翼转动，展示机无升力、位置漂移 <=0.05 m。
- **Notes**: 优先使用 `gz-sim-multicopter-motor-model-system` 的可视关节能力或轻量 visual plugin；若自定义插件影响物理，则改为纯视觉 `gz-sim-track-visual` 等安全方案。
- **Completion Evidence**: `drone_layout.json` 为 8 唯一 ID、1 dynamic + 7 display，home 不变；SDF 含 7 个 fixed-base 展示模型与 28 个 rotor joints。`display_rotor_samples_final.json` 显示 28/28 展示旋翼角度变化、7 机 base 位移 0；`x500_flight_rotor_samples.json` 显示第二次航线飞行中 x500 的 4 个 rotor 分别有 46–47 个运动采样。未覆盖 PX4 电机链，展示机无升力。

## Task 4: 网页 8 机同步与旋翼状态
- **Status**: `completed`
- **Priority**: high
- **Depends On**: Task 3
- **Description**:
  - 网页改为读取统一 drone layout，生成 7 架展示机与 1 架实时机。
  - 展示机旋翼持续低速旋转，真实机依据 armed/飞行状态旋转；保留轨迹与视角。
- **Acceptance Criteria Addressed**: AC-4, AC-5, AC-8
- **Test Requirements**:
  - `rule` TR-4.1: 前端布局测试验证 8 个 ID、坐标转换、dynamic 唯一性与旧 site 兼容。
  - `rule` TR-4.2: 浏览器运行时 rotor 角度随时间变化，展示机无位置漂移，无 console/网络错误；构建通过。
- **Notes**: 不用 8 个高模 glTF，复用现有程序化轻量无人机。
- **Completion Evidence**: Node 11/11 通过；生产构建通过。真实浏览器曾实测 droneCount=8、display=7、droneLayout=drone_layout.json、8 个 ID、grassOverlay=loaded、rotorAngle 两次读数变化、FPS 62–138、0 失败请求/0 console error，截图 `web_orchard_final_default.jpg`。该截图早于最后展示机位/颜色微调；最终改动后 Node 布局测试与构建再次通过，最终浏览器复核另见验证汇总。

## Task 5: Gazebo 与网页草地 PBR 材质
- **Status**: `completed`
- **Priority**: medium
- **Depends On**: None
- **Description**:
  - 将现有 grass_ground diffuse/normal/roughness 接入 Gazebo 地形和网页地形。
  - 调整世界 UV/材质缩放、光照与色调，保持道路和停机坪醒目。
- **Acceptance Criteria Addressed**: AC-6, AC-7
- **Test Requirements**:
  - `rule` TR-5.1: 两端引用本地草地贴图且加载无 404/材质错误；重复尺度、颜色空间和法线配置有记录。
  - `rubric` TR-5.2: 近景/全景真实感；scale 1-5；1=纯绿或严重拉伸，3=有纹理但重复/接缝明显，5=自然且与道路协调；阈值 >=4，附截图。
- **Notes**: 不修改原始 terrain.obj 的几何；通过材质或额外叠加地表实现。
- **Completion Evidence**: TR-5.1：Gazebo MTL 引用本地派生 diffuse + normal bump，网页加载 diffuse/normal/roughness；最终浏览器 `grassOverlay=loaded`、34–35 个 resource timing 无 >=400、无场景错误。UV 2m/张、地表 +0.022m、10560 triangles；道路实测高地形 0.087–0.105m，因此取消 2m 网格挖空以消除路缘锯齿，仅保留主坪 3.1m 避让。TR-5.2 自评 **4/5**：`web_orchard_final_composition.jpg` 与 `web_orchard_final_close.jpg` 显示草地纹理、道路/停机坪和近景机群；未达 5 的原因是近景仍有纹理重复、树冠为低模且与真实草皮风格不完全统一。最终以独立审查评分为准。

## Task 6: 端到端验证、性能与独立审查
- **Status**: `completed`
- **Priority**: high
- **Depends On**: Task 2, Task 4, Task 5
- **Description**:
  - 更新 manifest、验证报告和一键启动说明所需的现有文件。
  - 运行 60 秒性能采样、相关测试、构建、真实浏览器/Gazebo 截图。
  - 独立审查碰撞、8 机、旋翼、材质和既有 PX4 回归。
- **Acceptance Criteria Addressed**: AC-1~8
- **Test Requirements**:
  - `rule` TR-6.1: 相关 Python/Node 测试和生产构建通过；原资源哈希与 4921 树位检查通过。
  - `rule` TR-6.2: 60 s Gazebo RTF 与浏览器 FPS 按 AC-8 阈值评估，原始数据保留。
  - `rubric` TR-6.3: 综合观感 >=4，由截图和独立审查评分。
- **Notes**: 若完整 PX4 飞行或性能受环境阻塞，明确标记 blocked，不以静态文件替代。
- **Completion Evidence**: manifest 已记录碰撞/布局/草地；启动脚本在 PX4 前执行生成与 world-only 导出，WSL 重复生成/导出成功；启动提示改为 7 display。Node 11/11、scene 15 通过/4 旧测试跳过、隔离 MySQL HTTP 登录/RBAC/设备上报测试通过、生产构建通过。Gazebo stats-only 60s 平均 RTF 0.9737、无持续 <0.30；浏览器最终 60s 采样 mean=min=164/165 FPS（60 样本）。`collision_realism_verification.json` 汇总证据与限制；航线 SHA-256 未变，readonly `3D资源` 90 文件。独立审查 R1 另见 `review.md`；R1 fail，以下 Issue I-R1-1~4 为必须处理的行动项，Task 6 的完成证据不覆盖这些审查发现。

## Issue I-R1-1: 主视角机群/铺装遮挡与草皮层次不足
- **Status**: `completed`（实现与证据完成；AC-7 最终是否通过由 R2 独立评分决定）
- **Priority**: high
- **Depends On**: None
- **Discovered By**: Review R1
- **Description**:
  - 独立观感评分 3/5。草皮平且重复、树冠低模，展示机遮挡及白色底板/铺装关系杂乱；需调整近景展示位、停机坪视觉与网页默认/近景构图，不移动真实树位或批准航线。
- **Acceptance Criteria Addressed**: AC-7, AC-4
- **Test Requirements**:
  - `rubric` TR-I-R1-1.1: 独立审查根据最终默认/近景/Gazebo 截图按 AC-7 1-5 评分，阈值 >=4；需说明遮挡、重复、层次和旋翼辨识度。
  - `rule` TR-I-R1-1.2: 仍恰好 8 机/1 dynamic，展示位与树/道路净距有记录，航线哈希不变，浏览器无资源/场景错误。
- **Completion Evidence**: 展示机改为主坪周边 7 个经校验位，树木最小 4.594m、道路边缘最小 >3m、机间 >=4.5m；深色小圆盘替代白色 H 板，道路补暖褐色，主坪顶面与 Gazebo 对齐，新增 14,471 簇网页草叶和低频草地明暗。修复过期缓存位姿导致真实机沉地，新增“机群近景”并修正 home 复位。最终截图 `web_orchard_final_composition.jpg`、`web_orchard_final_close.jpg`，浏览器 8 ID/0 资源失败。Gazebo 高模替换试验因透明材质错误已完整回退，Gazebo 树冠仍为低模；该限制不能被网页高模掩盖。
- **Notes**: 不得通过删除树、改变航线或只挑选特殊角度伪造通过；若仍无法达到 4，保持未通过并请用户决定是否调整验收口径。

## Issue I-R1-2: 最终 Gazebo 渲染与一键启动冒烟证据不足
- **Status**: `completed`
- **Priority**: high
- **Depends On**: None
- **Discovered By**: Review R1
- **Description**:
  - 当前最终道路连续化、机位/颜色版本尚缺 Gazebo 真实画面；最终代码也未再跑完整一键启动。静态 MTL/无报错日志不足以证明两端真实加载。
- **Acceptance Criteria Addressed**: AC-6, AC-8, FR-7
- **Test Requirements**:
  - `rule` TR-I-R1-2.1: 实际启动最终 Gazebo 世界，保存主坪/展示机与草地截图，日志无 OBJ/MTL/纹理解析错误，道路和主坪可见且未被草地覆盖。
  - `rule` TR-I-R1-2.2: 执行最终 `start_orchard_sitl.sh` 启动冒烟至 ORCHARD_SITL_READY（不 arm），随后安全停止；若完整启动受环境阻塞，记录具体阻塞，不得冒充通过。
- **Completion Evidence**: run `20261215_105435` 日志明确输出 `GZ_READY`、`PX4_ODOM_READY`、预飞 JSON、`ORCHARD_SITL_READY`，最后 status `armed=false/landed=true/preflight_pass=true/home_stable=true/failsafe=false`，随后由 `stop_orchard_sitl.sh` 安全停止。PX4 在就绪后的空闲常驻阶段退出，未执行新任务；记录为稳定性限制而非新飞行回归。Gazebo 实际相机帧 `gazebo_orchard_final_r2.jpg` + `gazebo_orchard_final_r2_camera.json`（1600×1000 RGB）显示草地/主坪/展示机；最新 server log 过滤未见 grass/texture/material file 错误。临时相机只存在于 /tmp 副本，正式 SDF 不含相机。

## Issue I-R1-3: 旋翼证据派生汇总与最终机位追溯失真
- **Status**: `completed`
- **Priority**: medium
- **Depends On**: I-R1-1
- **Discovered By**: Review R1
- **Description**:
  - `collision_realism_verification.json` 写 x500=0，但原始 `x500_flight_rotor_samples.json` 的 motion 分类未生成；展示机采样早于最后两个机位调整。需修复离线汇总/分类或重采，并绑定最终布局 SHA、运行 ID 与采样时段。
- **Acceptance Criteria Addressed**: AC-4, AC-5, NFR-3
- **Test Requirements**:
  - `rule` TR-I-R1-3.1: 从原始姿态可重算 28 展示 + 4 x500 旋翼运动，x500 样本与 armed 飞行时段相交；汇总与原始数据一致。
  - `rule` TR-I-R1-3.2: 最终布局 SHA、run_id（若新飞）或视觉 partition、采样开始/结束、SDF 机位一致性写入证据；展示机 base drift <=0.05m。
- **Completion Evidence**: 修复“首帧后发现实体即漏分类”和无运动计数 KeyError；从原始 x500 快照重算 4 个旋翼 46/47/47/47 个运动采样。最终视觉 partition `mango_orchard_visual_final_r2` 采样：7 models、28/28 angle change、每机 displacement 0；`rotor_evidence_final_binding.json` 绑定 layout SHA `6df3a63f…`、world SHA `ab476c68…` 和历史 run `20261215_081218`，明确旧 x500 采样早于最后构图调整且最终视觉世界 x500 静止属预期。

## Issue I-R1-4: 净空指纹与只读资源基线不完整
- **Status**: `completed`
- **Priority**: medium
- **Depends On**: None
- **Discovered By**: Review R1
- **Description**:
  - `approved_route_clearance.json` 的生成器 SHA 已因后续改动过期；90 个 `3D资源/` 文件只有“此前 changed=[]”和最终快照，缺独立逐文件基线。
- **Acceptance Criteria Addressed**: AC-1, AC-3, NFR-2, NFR-3
- **Test Requirements**:
  - `rule` TR-I-R1-4.1: 重跑最终净空脚本并更新生成器/几何定义指纹，数值保持 0 冲突；明确后续展示位改动不影响几何定义。
  - `rule` TR-I-R1-4.2: 提供 90 文件的路径/长度/SHA-256 清单及与既有资产保全证据可核对的方式；若无法重建初始基线，明确只能证明本次未主动修改/最终快照，不能宣称密码学意义的前后不变。
- **Completion Evidence**: 重跑 `verify_flight_track_clearance.py`，报告已绑定当前 `prepare_orchard_details.py` SHA，661 samples/0 conflicts/最小表面 5.777767m/扣 0.5m 后 5.277767m/保守下界 5.152767m，任务 SHA 未变。新增 `readonly_source_assets_file_hashes.json`：90 个相对路径、字节数和逐文件 SHA-256，总 2,069,684,626 bytes，明确为 final-state baseline 而非改动前基线；Merkle 构造单独写明，与旧摘要不直接比较。

## Issue F-R2-01: 航线标记抢占主坪语义，机群/草叶与旋翼可读性仍不足
- **Status**: `completed`（实现与客观证据完成；TR-F-R2-01.1 仅自评，最终由 R3 独立评分）
- **Priority**: high
- **Depends On**: None
- **Discovered By**: Review R2 / CP-U1 3/5
- **Test Requirements**:
  - `rubric` TR-F-R2-01.1: R3 独立查看最终全景/近景，按同一 anchors >=4；特别核查航线不再与主坪混淆、8 机可读、遮挡/裁切和草被层次。
  - `rule` TR-F-R2-01.2: 航线点坐标/任务 SHA 不变，8 机/1 dynamic 不变，浏览器 grassOverlay=loaded 与实际 blade count 有显式证据，资源失败 0。
- **Completion Evidence**: 航线改低对比蓝灰细虚线和小圆环，主坪保留醒目橙色 H；7 展示机位于主坪周边并保留树木/道路净距。草叶增至 22,934 个网页实例，高度 0.20–0.42m、spacing 0.27m；旋翼有动态和淡模糊圆盘。最终默认/近景截图 `web_orchard_final_composition.jpg`、`web_orchard_final_close.jpg` 均由当前构建实际采集，近景相机 `(12,38,26)` 相对 target `(1,0.7,-3)`，主坪与 7 展示机完整入镜。浏览器状态为 4921 树、8 机、7 display、grassOverlay=loaded、grassBladeCount=22934、rotorAngle 变化、0 失败资源；完整 60s 采样 60 个、mean=164.9667、min=163 FPS。自评 AC-7 **4/5**：道路、草地和机群层次较 R2 清晰，航线不再与 H 坪争夺语义；扣分仍因树冠低模、草皮近看重复和旋翼较小。该分数不是独立审查结论。任务 SHA 仍为 `6380a946…`，Node 13/13 通过。

## Issue F-R2-02: Gazebo 同图与证据绑定不足
- **Status**: `completed`
- **Priority**: high
- **Depends On**: None
- **Discovered By**: Review R2 / CP-R4 blocked
- **Test Requirements**:
  - `rule` TR-F-R2-02.1: 一张最终 Gazebo 图同时清晰显示道路、主坪、草地与至少 3 架无人机；metadata 保存 world SHA、camera pose/look_at/fov、topic、图像 SHA 和日志路径。
  - `rule` TR-F-R2-02.2: 保存最终一键启动原生 stdout/stderr 至 run 目录，包含 ORCHARD_SITL_READY 和未 arm；材质日志检索结果随证据保存。
- **Completion Evidence**: `gazebo_orchard_final_r3.jpg` 同图清楚包含道路、主坪、草地、PX4 真机和 7 展示机；`gazebo_orchard_final_r3.json` 绑定 world SHA `900ca2b9c4147e39e108c9643de5a662888c2998d8811ab1baf526a0cf45bafc`、model/road OBJ/MTL SHA、camera position/look_at/pitch/yaw/fov、topic、图像 SHA 和临时 camera-world SHA。道路不可见根因已证实为 OBJ 面/法线朝下：视觉副本 `roads_visual_up.obj` 反转绕序与 Z 法线，`roads.obj` 与物理几何不变；最终 `gazebo_final_r3_console.log` 无 `[Err]`、材质缺失、网格失败或 traceback，仅有 WSLg runtime-dir 属主警告。`20261215_122218/startup_console.log` 是启动管道直接 `tee` 的原生 stdout/stderr，含 `ORCHARD_SITL_READY`，`final_status_before_stop.json` 记录 armed=false、preflight/home=true，`stop_console.log` 记录正常停止；`gz.log` 材质错误检索为 0。第二次 `122900` 仅为控制器修复复验，因 tee 先于脚本创建目录而没有该文件，已在总报告明确说明，未补造。

## Issue F-R2-03: x500 历史派生汇总仍为 0
- **Status**: `completed`
- **Priority**: medium
- **Depends On**: None
- **Discovered By**: Review R2
- **Test Requirements**:
  - `rule` TR-F-R2-03.1: 从 raw snapshots 重生成/校正 x500_flight_rotor_samples.json 顶层 count，并保留原 raw 数据；sidecar 与汇总一致，记录源文件 SHA 和重算脚本/口径。
- **Completion Evidence**: `x500_flight_rotor_samples.json` 保留原始 `snapshots`，重算 summary 为 x500 rotor count=4、repeated motion=4、moving samples=46/47/47/47、display moving=28；旧错误值存于 `summary_correction.superseded_summary`，canonical snapshots SHA 为 `30b117f4…`。`rotor_evidence_final_binding.json` v2 同时记录当前 world/layout SHA、最终 `display_rotor_samples_final_r3_bound.json` SHA、28/28 运动、0 展示机位移，以及历史 x500 文件 SHA；明确历史 x500 证据属于 `20261215_081218`，不冒充最终布局新飞行。

## Issue F-R2-04: 旧碰撞与草地文案/发布副本矛盾
- **Status**: `completed`
- **Priority**: medium
- **Depends On**: None
- **Discovered By**: Review R2
- **Test Requirements**:
  - `rule` TR-F-R2-04.1: 网页不再宣称“树木无碰撞”，改为简化树干/树冠碰撞且非避障；manifest grass 描述改为道路位于草层上方、不按道路挖空。所有发布副本/构建文本同步，测试防止旧文案回归。
- **Completion Evidence**: `OrchardLiveTab.jsx`、`LiveFlightPanel.jsx` 与未来任务生成器均改为“简化树干/树冠碰撞包络、无真实避障”；manifest 明确道路位于草层上方、不按道路挖空。`live_web/`、`platform/public/live-orchard/` 与 Vite `dist/` 已随最终构建同步，Node 测试包含当前副本的碰撞/草地描述断言并 13/13 通过。批准的历史 `orchard_mission.json` 说明文字按 SHA 约束保持原文，不作为现行 UI 口径；其 SHA 已复核为 `6380a9465bd8d67161a14dca8c895093be4231fe729d4743a63ac486cb71f541`。

## Issue F-R2-05: 会话状态原子写 Permission denied 与 shutdown traceback
- **Status**: `completed`
- **Priority**: medium
- **Depends On**: None
- **Discovered By**: Review R2
- **Test Requirements**:
  - `rule` TR-F-R2-05.1: 定位 Windows/WSL 跨文件系统替换失败原因；采用安全的同目录唯一临时文件+重试，或记录可复现的非致命边界。不得忽略持久化失败而不提示。
  - `rule` TR-F-R2-05.2: 最终启动/停止冒烟无未解释 traceback；若第三方/信号关闭 traceback 仍存在，保存栈并说明是否影响状态与清理。
- **Completion Evidence**: 根因之一是 WSL 实际运行 `/home/mango/mango_ros_ws/src/mango_bridge`，此前只修改了 Windows 副本；两份文件除本次修复外无差异，已同步唯一 PID/thread 临时名、5 次 PermissionError 退避重试和 finally 清理，并在 WSL 重新 `colcon build --packages-select mango_bridge --symlink-install` 成功。`20261215_122218` READY/preflight/home=true/armed=false、正常停止且无 shutdown traceback；当时仍报旧固定 `.tmp` 路径，未将该次冒称修复通过。`122900` 加载新代码后，在 15s 内由 Windows 连续读取 session 60 次，`session_write_check.json` 记录 preflight/home=true、armed=false；`control.log` 对 `无法写 session|Traceback|ERROR` 检索为 0，停止后也无 shutdown traceback，runtime 无遗留 `live_flight_session*.tmp`、session 文件已清理。30/30 `test_live_control` 通过，含原子写清理与 PermissionError 重试用例。两次均为未 arm 冒烟，不是新飞行回归。

## Issue F-R3-01: 8 机屏幕可读性、草被过渡与旋翼辨识度仍不足
- **Status**: `completed`（实现与客观验证完成；最终观感由 R4 独立评分）
- **Priority**: high
- **Depends On**: None
- **Discovered By**: Review R3 / CP-U1 3/5
- **Test Requirements**:
  - `rubric` TR-F-R3-01.1: R4 独立查看当前默认与近景图，按同一 1-5 anchors >=4；8 机均可清楚定位，避免树冠/边缘遮挡，草被不再明显稀疏重复，旋翼静态/动态可辨识。
  - `rule` TR-F-R3-01.2: 不改变 4921 树位、批准任务 SHA、1 dynamic+7 display 和碰撞几何；最终浏览器无资源失败，保留真实 FPS 样本与当前构建。
- **Completion Evidence**: 网页新增 D01–D07/PX4 屏幕编号，按投影自动避让、可点击聚焦，且不改变 3D 模型位置、Gazebo 或 PX4；7 个展示位增加浅色地面环，旋翼增加黄色叶尖并提高模糊盘对比度。草叶 spacing 0.27→0.215、实例 22,934→36,244，仍只在网页渲染并避让主坪/道路/树干/展示盘；新增 `--grass-only` 保留布局与碰撞，layout SHA 仍为 `e533f33f…`。最终截图由当前构建实际采集，`visibleDroneLabels=8`、grassOverlay=loaded、0 失败资源；完整 60s 浏览器采样 mean=164.9667/min=164 FPS，构建 `index-C7YLJ6Di.js`，Node 14/14。自评观感 **4/5（边界）**：编号使 8 机均能定位、旋翼更醒目、草被更密；但低模树冠、近景草皮重复和标签的轻微人工感仍限制真实感，最终分数必须由 R4 独立给出。

## Issue F-R3-02: 旋翼采样 JSON 实体键重复导致覆盖
- **Status**: `completed`
- **Priority**: medium
- **Depends On**: None
- **Discovered By**: Review R3
- **Test Requirements**:
  - `rule` TR-F-R3-02.1: 修正采样器将运动记录与 model 元数据混入同一对象的问题，输出唯一实体键或分离结构；保留 raw snapshots，迁移最终证据并证明标准 JSON 解析后仍有 28 个运动条目及 4 个 x500 静止条目。
- **Completion Evidence**: `sample_display_drones.py` 新增独立 `rotor_model_by_entity`，运动映射只含 `max_step_delta_rad/moving_samples`，不再向同一实体对象写 `model`。最终 bound JSON 通过 object_pairs_hook 合并原始重复键：32 个唯一实体、28 个展示运动条目（均 moving_samples≥2）、4 个 x500 静止条目；`snapshots/stats` 未改，迁移前原文保存为 `display_rotor_samples_final_r3_bound_pre_r3_migration.json`。新增 Node 回归在标准 JSON 解析后逐项断言，14/14 通过。未重新启动或重采，world/layout SHA 不变。

## Issue F-R3-03: 性能来源与 manifest 飞行回归指向不一致
- **Status**: `completed`
- **Priority**: medium
- **Depends On**: None
- **Discovered By**: Review R3
- **Test Requirements**:
  - `rule` TR-F-R3-03.1: binding/总验证 JSON 的浏览器数值与明确轮次文件一致；`live_orchard_manifest.json` 的 flight regression 指向真实历史 run `20261215_081218` 或明确标为未执行，不保留误导性 `orchard_final_13`；同步发布副本并记录字段 SHA。
- **Completion Evidence**: `live_orchard_manifest.json`、`live_web/manifest.json` 与 `platform/public/live-orchard/manifest.json` 的 `flight_validation.run_id` 均为 `20261215_081218`，report 指向 `collision_realism_verification.json`，scope 明确“不是最终展示/草皮变更后的新飞行、连续真值接触证明或避障”；旧 `live_flight_validation.json` 的 `latest_complete_flight=orchard_final_13` 原样保留，并在 `legacy_validation_index` 说明未改写。导出器改为优先读取 `px4_regression.runs`，防止下次导出退回旧索引。manifest SHA 分别为 `cc2e401b…`、`0ac4555c…`、public 与 live_web 相同；world SHA 未变。浏览器性能最终轮次在完整采样结束后由脚本统一写入 binding/总报告，禁止再引用未标来源的中间值。

## Issue F-R3-04: 只读资源 Merkle 构造与摘要不一致
- **Status**: `completed`
- **Priority**: medium
- **Depends On**: None
- **Discovered By**: Review R3
- **Test Requirements**:
  - `rule` TR-F-R3-04.1: 按文件声明算法复算并修正 Merkle，或明确记录实际构造；90 文件逐项 SHA/大小保持一致，继续标明 final-state only。
- **Completion Evidence**: 对 90 个排序 POSIX 路径逐项计算 `sha256(path_utf8 + NUL + digest_bytes + NUL)`，结果为 `dd5b3efb022e26bc067b556bc826646ed0bab025c487db525055402ae354451a`，已替换不可复现的 `ff30dc7b…`；旧值和“构造无法复现”写入 `merkle_correction`，逐文件路径/大小/SHA 未改。仍明确 `final state only; not a pre-change baseline`，改动前保全结论只引用历史 `asset_preservation_check.json changed=[]`。

## Issue F-R4-01: 净空完整生成器指纹过期且无法区分草叶改动
- **Status**: `completed`
- **Priority**: medium
- **Depends On**: None
- **Discovered By**: Review R4
- **Test Requirements**:
  - `rule` TR-F-R4-01.1: 重跑净空报告，完整生成器 SHA 与当前文件一致，并提供仅覆盖实际碰撞几何的稳定定义指纹；数值保持 0 冲突，任务/树 CSV SHA 不变。
- **Completion Evidence**: `verify_flight_track_clearance.py` 新增 canonical `collision_definition` 指纹（PROFILES/SIDES、树干/树冠常量、`make_tree` 源码），完整 `geometry_source.sha256` 继续记录整个生成器并注明草叶/CLI 也会影响。重跑后完整 SHA=`1ab96d8ae52b857607c85dcd9a24e7c2f21fbc251b1e2f90cd6e0ecdcfe086be`，碰撞定义 SHA=`ee0c77cb44240d749597df940e65f66d1834e6d849c3d1fb145244e50bdd18f5`；7 点/6 段/661 samples/0 conflicts、最小表面 5.777767m、扣 0.5m 后 5.277767m、下界 5.152767m 均未变，任务 SHA 仍为 `6380a946…`、树 CSV 仍为 `86a033ab…`。未重飞。

## Issue F-R4-02: 旧 FPS 中间值指向已覆盖的 JSON
- **Status**: `completed`
- **Priority**: medium
- **Depends On**: None
- **Discovered By**: Review R4
- **Test Requirements**:
  - `rule` TR-F-R4-02.1: 总报告/binding 不再把 139.933/88 的来源写成当前 `final_composition_browser.json`；明确其不可复现的历史性质，最终 R4 数值绑定真实当前文件 SHA。
- **Completion Evidence**: 两处均将 `browser_final_r3` 改为 `browser_intermediate_r3_unbound`，`source=null`、`source_status=original intermediate JSON overwritten; console-only historical summary`；保留 139.933/88 仅作历史实现日志，保留 `final_composition_browser_r3_first.json` 的 129.1167/min4 及 4 个 <30 样本。最终 R4 字段继续绑定 `final_composition_browser.json` SHA `71279c78…`、60 samples、mean=164.9667/min=164/max=165。

## Issue F-R4-03: 总报告引用不存在的旧构建包
- **Status**: `completed`
- **Priority**: low
- **Depends On**: None
- **Discovered By**: Review R4
- **Test Requirements**:
  - `rule` TR-F-R4-03.1: `tests.final_build` 与当前 `dist/index.html` 实际引用且存在的 JS 一致，旧包若保留须明确为历史。
- **Completion Evidence**: `collision_realism_verification.json` 的 `tests.final_build` 已改为 `vite build pass, index-C7YLJ6Di.js`，与 `platform/dist/index.html` 一致且文件存在；`superseded_build_note` 说明 `index-DwL-FBSD.js` 只是更早相机版本，不是当前 dist 入口。

## Issue F-R5-01: R2 浏览器历史性能仍指向已覆盖的 JSON
- **Status**: `completed`
- **Priority**: medium
- **Depends On**: None
- **Discovered By**: Review R5
- **Test Requirements**:
  - `rule` TR-F-R5-01.1: R2 历史段不得把 `final_composition_browser.json` 写成来源；改为 `source=null` 的未绑定历史摘要，当前 R4 数值和 SHA 不变，JSON 可解析。
- **Completion Evidence**: `collision_realism_verification.json` 的 `browser_final_r2` 已重命名为 `browser_historical_r2_unbound`，`source=null`，`source_status` 明确原始 60s JSON 被后续浏览器运行覆盖、无法独立复现，`note` 标明不是当前 R4 证据且当前值见 `browser_final_r4`。R2 的 164.6667/162/166 仅作为历史控制台摘要保留；R4 的 164.9667/164/165 与 source SHA `71279c78…` 未改。

## Issue F-R6-01: dist 发布 manifest 仍是旧飞行验证索引
- **Status**: `completed`
- **Priority**: medium
- **Depends On**: None
- **Discovered By**: Review R6
- **Test Requirements**:
  - `rule` TR-F-R6-01.1: `live_web`、`public`、`dist` 三份 manifest 的 `flight_validation.run_id/scope` 与 081218 历史限定一致；新增回归防止 dist/public 漏同步，Node 全绿。
- **Completion Evidence**: 递归比较 live_web/public/dist 公共文件，唯一内容差异是 dist `manifest.json`（贴图仅目录布局不同，文件名和内容对应）。已将 live_web 当前 manifest 同步到 dist，三份 SHA 均为 `0ac4555c7653f0ad6f1d024684f54203ad6d3f55d43bcee39a78ba9d57b5e029`，run_id 均为 `20261215_081218`。新增 “published public and dist manifests…” Node 测试，逐份断言 run_id、历史 scope、layout 与 static drone policy；**15/15 pass**。无需重新构建 JS、重飞或重测性能，world/layout/截图 SHA 不变。
