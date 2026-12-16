# 实施计划：全林地、分布式机坪与 8 机自主协同 v2

> 执行原则：阶段 A（场景）→ B（8 PX4 只读隔离）→ C（安全/飞行/协同）。
> 每个任务完成后写 Completion Evidence；涉及 Arm/起飞的 TR 必须有用户当次明确批准，否则保持 blocked，不得擅自飞行。
> 历史批准任务 SHA 不变；新任务使用 `orchard_mission_v2.json` 等新版本文件。

## Task A1: 树木数据、材质与地形贴合审计
- **Status**: `completed`（数据审计闭环；视觉评分由 A2/A3 与 D1 分别取证）
- **Priority**: high
- **Depends On**: None
- **Acceptance Criteria Addressed**: AC-A1, AC-D1
- **Description**:
  - 解析 4921 树位、5 个 GLB 的材质/贴图/alpha、实例变换与地形高度，输出异常分类。
  - 核对页面 DEM 235×280 m 与树位大范围分布，区分演示核心区、DEM 区块与合成分布。
  - 抽查异常远距/穿路/穿坪/悬空/埋地树位；不全局重排。
- **Test Requirements**:
  - `rule` TR-A1.1: 审计覆盖全部 4921 ID、5 个 GLB、所有材质贴图与地形高度，异常按类型计数并可追溯到 tree_id。
  - `rule` TR-A1.2: 对“100 亩/235×280 m”和实际坐标范围给出统一口径及证据，不把不同范围混称。
  - `rubric` TR-A1.3: 视觉异常分类可信度 1-5；阈值 >=4；证据为网页/Gazebo 对照图与具体资产/行号，不能仅凭对象数量判定正常。
- **Completion Evidence（A1/A2 后续，2026-12-15 深夜）**: Gazebo 视觉根因已由独立修复闭环：GLB 需 Rx(+90)、glTF 轴向 scale 映射、逐变体 XY/底部校准；96 株近景树根 z 误差 0、树高误差约 2.2e-10m，`gazebo_v2_fixed_HOME_CLOSE/Z1..Z4.jpg` 可见褐干绿叶，估计可辨 11/19/20/21/24 株。178 个碰撞节点、9842 包络及 178 个 OBJ 哈希未变。稳定 RTF 均值约 1.045、RSS 约 2504MiB（非 PX4 满载）。远景仍为低模多面体，不能据此声称全林真实度已达 5；证据 `orchard_v2_gazebo_visual_fix.json`。网页 V3 继续保留 4921 实例与 0 资源失败，用户新 M300 8 份动画已加载。
- **Completion Evidence**: 新增并执行 `scripts/live/audit_orchard_v2.py`，输出 `evidence/orchard_v2_tree_audit.json`。4921 ID/5 GLB 全覆盖；地形高度缺失 0、树基高差 >0.2m 为 0（最大 0.145m）、树干在主路内 0、最近邻最小 7.038m、<3m 为 0。道路边缘 <1.5m 25 株，需在机位/步道选线时按树冠复核，不等于已穿路。GLB 均含 bark/foliage 贴图，foliage 为 MASK，5 变体共用 256×512 RGBA 叶贴图，alpha<16 约 53.4%。坐标范围 1330.20×1129.49m，已明确不能与旧候选 DEM 235×280m/约 98.7 亩混称；实际农艺排列和树冠侵路仍需视觉/净空复核。A1 自评审计可信度 4/5：数据与材质证据可复算，浏览器实际材质表现留待 A2。

## Task A2: 修复网页树木渲染与实例贴合
- **Status**: `completed`（网页侧；4/5 自评，D1 独立终审仍待执行）
- **Priority**: high
- **Depends On**: A1
- **Acceptance Criteria Addressed**: AC-A1, AC-D1
- **Description**:
  - 根据审计修复 alpha 裁剪、贴图色彩空间、法线/粗糙度、阴影、叶簇密度或实例尺度中的已证实问题。
  - 只修正有证据的异常树位；保留树 ID 与历史 CSV 原文，修正输出单独版本化。
  - 避免引入每株独立 draw call；保持 InstancedMesh 与资源失败为 0。
- **Test Requirements**:
  - `rule` TR-A2.1: 浏览器无树木贴图/GLB 404、无材质编译错误，4921 实例仍可按 ID 检索。
  - `rule` TR-A2.2: 异常树位修正前后清单可复核，未修正项均有理由；历史任务 SHA 不变。
  - `rubric` TR-A2.3: 独立查看近景/全景，叶片透明感、颜色、尺度和地形贴合较现状明显改善，阈值 >=4/5。
- **Completion Evidence**: 不移动任何树位（A1 未发现 >0.2m 高差、主路内树干或 <3m 拥挤），因此无树位重写，历史 CSV/任务 SHA 不变。`LiveOrchardScene.jsx` 对 foliage primitive 生成 2 层旋转/内缩叶冠（仍为 InstancedMesh，无每株 draw call），逐株 HSL 色差；只对树皮恢复自然色，果实不再被旧“所有 map 材质统一染绿”逻辑影响。Vite 构建通过，浏览器实测 treeCount/renderedTreeCount=4921、grassOverlay=loaded、droneCount=8、failedResources=[]、无场景错误。`web_tree_detail_v2.jpg` 可见叶片更密、树皮/叶色正常，无整树发黑/发白或资源缺失；性能待 A4 后完整采样，不以特写 FPS 代替 60s 数据。A2 自评 4/5，最终独立观感留 D1。

## Task A3: 细化 Gazebo 树木视觉并保留碰撞
- **Status**: `in_progress`（碰撞/位姿/性能通过；独立 D1 视觉复评 Gazebo 2.5/5，近景遮挡与远景低模未达观感阈值）
- **Priority**: high
- **Depends On**: A1
- **Acceptance Criteria Addressed**: AC-A1, AC-D1
- **Description**:
  - 评估近景高模/中模树与远景低模 LOD；重新验证材质与透明度，不沿用曾出现白色碎片的未验证转换。
  - 保持 178 个碰撞 chunk、9842 包络与航线净空可追溯；视觉和碰撞分离。
- **Test Requirements**:
  - `rule` TR-A3.1: Gazebo 无缺失材质/白色碎片/异常透明，近景至少 10 株可辨；碰撞覆盖数量不减少。
  - `rule` TR-A3.2: 性能与纹理内存有记录；若使用 LOD，切换距离和资产 SHA 明确。
  - `rubric` TR-A3.3: Gazebo 近景树冠可信度 >=4/5，且不遮挡道路/机位标识到不可读。

## Task A4: 全地形草地与作业区近景植被
- **Status**: `completed`（网页全地形与四区近景/性能通过；Gazebo 全地形材质统一仍属限制）
- **Priority**: high
- **Depends On**: A1
- **Acceptance Criteria Addressed**: AC-A2, AC-D1
- **Description**:
  - 让草地/土壤材质覆盖完整 terrain，取消仅 82 m 的主草地网格作为唯一绿色地表。
  - 草叶按 4 个作业区、道路/步道两侧和摄像机近景分区生成，避免全林地高密度实例爆炸。
  - 保留道路高于地表的关系与主坪/机位避让。
- **Test Requirements**:
  - `rule` TR-A4.1: 材质覆盖范围与 terrain bounds 一致；不再存在 25 m 草叶圈/82 m 绿色网格边界被误认为全果园覆盖。
  - `rule` TR-A4.2: 4 区均有近景植被，道路/机位/树干避让计数明确，浏览器资源失败 0。
  - `rule` TR-A4.3: 记录草叶数、draw call、显存/帧率；平均 FPS >=25 且无持续冻结，采样条件完整。

## Task A5: 四区八坪选址、道路支线与株间步道
- **Status**: `in_progress`（功能/净空/连通证据通过；独立 D1 网页复评 3.0/5，路网接驳与总览可读性待改善；PX4 动力起飞/回舱未通过）
- **Priority**: high
- **Depends On**: A1, A4
- **Acceptance Criteria Addressed**: AC-A3, AC-A4, AC-D1
- **Description**:
  - 沿主路、坡度、树位净空和地形筛选 4 个作业区，每区 2 个独立机位。
  - 生成主路—支路—机位—株间步道网络；步道宽度满足人行/运输叙述，不虚构可通行机动车。
  - 每区预留充换电/维修站址与接口；标注规划态。
  - 同步网页与 Gazebo，统一 layout/路网 manifest。
- **Test Requirements**:
  - `rule` TR-A5.1: 恰好 4 区、8 机位、1 机/位；机位间距、树木/道路/坡度净距有量化，冲突为 0 或经用户批准例外。
  - `rule` TR-A5.2: 8/8 机位通过路网图与主路连通，每区至少 1 条可步行株间通道；道路/步道不穿树干、不压机位。
  - `rule` TR-A5.3: 至少 1 个中心维修站预留和 4 区接口标记；全部明确“未建设/未实现自动充换电”。
  - `rubric` TR-A5.4: 独立查看全图与 4 区近景，路网/坪/步道可读性 >=4/5。
- **Completion Evidence（V3 用户双舱增量，2026-12-15）**: 用户 `.blend` 已派生第 150 帧开舱/伸托盘 GLB，原文件 SHA `583ea6e9…a540aa4` 未变；另有第 1 帧密闭版。网页使用 `mangfei_dual_dock_open_optimized.glb`（SHA `58a6e5ea…c433852`，114,320 三角面，20 材质组，无动画），4 舱共享；8 机使用用户 `M300_四旋翼_动态.glb`（SHA `53eedbc7…14b1d1`），实测 `m300_loaded_8`、`animatedDroneCount=8`、`dualDockLoaded=user_glb_4_instances`、failedResources=[]。V3 为 4 舱/8 托盘机位，drone_id 稳定为 `uav_v2_01..08`；Z1/UAV_01 保持历史 XY，home 参考改为托盘支撑面 z=1.210559；其余三区平移避让。支撑面为 `dock_foundation_top_z+0.6235`，不是托盘根 0.50。20 条路径改为主路—舱前 hub—A/B 入口及株间步道，避免穿舱，道路审计 0 失败；旧 V1/V2 布局保留。充电/干燥/换电未接控制。Gazebo SDF/碰撞、PX4 接地与飞行待验收，A5 未整体完成。
- **Completion Evidence（A3/A4/A5 收尾，2026-12-16）**: 主任务逐张复核 `gazebo_v2_fixed_HOME_CLOSE/Z1..Z4.jpg`、`gazebo_v3_dock_Z1..Z4.jpg` 与网页四区新截图。Gazebo 近景褐干绿叶可辨、96 株位姿误差为 0，178 碰撞 chunk/9842 包络未减少；远景仍为低模多面体。网页修正 V3 正面取景向量、path triangle winding、近景 depth test，并隐藏 17 个旧 PAD 网格节点；四区可见双舱/双机/接驳路，20 条路径、4284 地形三角面、36244 草叶、4 舱、8 个动画 M300、资源失败 0。60s 前台采样 60/60，mean/min/max=65.03/65/66 FPS（Edge 1600×1100、RTX 4060 Laptop，非通用基准）。94 项相关 Python 测试与 17 项 JS 测试通过。证据：`orchard_v3_browser_acceptance.json`、`final_composition_browser.json`、`orchard_v3_gazebo_docks.json`。Gazebo 4 舱共 24 个盒碰撞、8 个非动力盒探针静止支撑通过，但不是 X500/PX4 动力接地证明。Z1 中心维修站、Z2–Z4 电/通信接口为 `PLANNED_NOT_BUILT_NOT_CONNECTED`，见 `orchard_v3_dock_infrastructure.json`；为保持失败架次绑定，未回写 V3 布局 SHA。株间步道是几何人行/运输通道，不代表已完成人体或采摘运输仿真。

## Task B1: 8 机 PX4 启动与命名空间隔离
- **Status**: `in_progress`（历史 1/2 机 PASS；V3 修复后 1 机 PASS；8 机两次卡在 dataman/未生成模型，未通过）
- **Priority**: high
- **Depends On**: A5
- **Acceptance Criteria Addressed**: AC-B1
- **Description**:
  - 复用 `start_multi_sitl.sh` 的 `-i`、`PX4_UXRCE_DDS_NS`、MAV_SYS_ID、UXRCE key 与独立 rootfs。
  - 将果园启动脚本演进为 `FLEET_COUNT=1..8`、逐机 pose、独立日志和进程组；保留原单机入口兼容。
  - 先以 ENABLE_MISSION=false 启动 1→2→4→8，不 Arm。
- **Test Requirements**:
  - `rule` TR-B1.1: 8 个 PX4 进程/rootfs/log/sysid/namespace 一一对应，无端口或 run 目录串用。
  - `rule` TR-B1.2: 8/8 odom 新鲜且位姿与各自机位一致；订阅 `/px4_i/fmu/out/vehicle_odometry` 无串机。
  - `rule` TR-B1.3: 停止脚本只清理本 run 的 8 个实例、agent、bridge 与 Gazebo，无残留进程。

- **Completion Evidence（V3 启动修复，2026-12-16）**: 首次 `b1_v3_readonly_n8_20261216` 的 8 个 HTTP 网关可响应，但 Gazebo 无任何 x500，PX4 日志停在 dataman 后。根因是多机脚本漏设 `PX4_SIMULATOR=gz`，rcS 未进入 Gazebo simulator 分支；已补齐并注释。修复后 `b1_v3_gzfix_n1_20261216` 生成 x500_0，`check_orchard_fleet.py` 输出 `B1_INSTANCE 0 ... odom=150 fresh=True preflight=True home=True result=PASS`、`B1_ISOLATION_PASS`，位置 XY 误差约 `2.8e-5m`，armed=false。随后 `b1_v3_m300_n8_20261216` 已带项目级 M300 视觉覆盖（保留 X500 惯性/传感器/碰撞/电机插件）启动，但 8 机再次停在 dataman 后、Gazebo 无 x500；进程环境确认含 `PX4_SIMULATOR=gz`，内存充足，故不能再用该漏项解释，疑似多实例启动/dataman 竞争。默认 stagger 改为 5s 后，`b1_v3_m300_slow_n8_20261216` 最终 8/8 odom 新鲜、preflight 通过且 Gazebo 真值/命名空间隔离通过，8 机 XY 误差小于 0.0005m；但完整检查第一次 7 个 gz CLI 8s 超时，延长至 30s 后 UAV_03 home 峰峰值 0.33m>0.25m，末次 UAV_03 `http_preflight_pass=false`、UAV_07 `http_home_stable=false`，所以 B1 总体验收仍 FAIL，不能写成 8/8 稳定预检通过。三次结果保留为 `isolation_check_first_gz8s.json`、`isolation_check_gz30s.json`、`isolation_check_final.json`；阈值未放宽。所有 run 均由精确 run 停止脚本清理，`remaining=0`。没有 Arm/起飞。

## Task B2: 控制节点多实例与机队 API
- **Status**: `in_progress`（离线 14 项 + V3 双机真实刷新/单机断流隔离通过；8 机同时新鲜待 B1）
- **Priority**: high
- **Depends On**: B1
- **Acceptance Criteria Addressed**: AC-B2
- **Description**:
  - 参数化 `flight_control_node.py` 的 namespace、drone_id、control_port、session/audit；或采用一机一节点，禁止共享可变 run 状态。
  - Windows `live_control.py` 聚合 8 机状态，请求必须带 drone_id；保留 token、幂等、审计与过期保护。
  - 前端显示 8 机独立卡片/状态和全场 RTL。
- **Test Requirements**:
  - `rule` TR-B2.1: 单元测试覆盖 drone_id 必填、跨机 request_id 不串审计、重复请求幂等、过期状态拒绝和无空中 disarm。
  - `rule` TR-B2.2: 只读 SITL 下 8 机状态独立刷新；停掉其中一个 bridge/PX4 只影响该机并明确 stale，不污染其他机。
  - `rule` TR-B2.3: 原单机 30 项安全测试保持通过，新增多机用例全绿。

- **Completion Evidence（V3 双机只读与断流，2026-12-16）**: `b1_v3_m300_slow_n2_20261216` 使用 5s stagger，`check_orchard_fleet.py` 两架均 `odom=150 fresh=True preflight=True home=True result=PASS`，XY 误差约 2.8e-5/2.1e-5m。登录后 `/api/live/fleet` 返回 fresh_count=2，UAV_01/02 均 connected/preflight/home=true；精确停止 control_1 后 fresh_count=1，UAV_01 仍新鲜且预检通过，UAV_02 connected=false/status_stale=true/cache_stale=true，未污染另一机。证据 `evidence/b2_v3_control_outage_isolation.json` 与 run 目录 `isolation_check.json`。随后整 run 精确停止，remaining=0。未测 8 机同时在线，未做飞行中 RTL。

## Task C1: 连续轨迹碰撞检测与安全响应
- **Status**: `in_progress`（TR-C1.1 离线核心已验证；TR-C1.2 NOT_RUN，等待用户当次明确批准 SITL 接近测试；未接入 Offboard，AC-C1 未整体验收）
- **Priority**: high
- **Depends On**: B2
- **Acceptance Criteria Addressed**: AC-C1
- **Description**:
  - 对任务航线、实际 odom 与历史轨迹做连续/保守步长检测，记录距离时序与碰撞包络。
  - 在 Offboard 控制链加入接近减速、悬停和已验证绕行；失效时执行安全悬停/RTL。
  - 用受控障碍探针验证制动距离、误报/漏报和触发阈值。
- **Test Requirements**:
  - `rule` TR-C1.1: 离线对已知穿越轨迹能在接触前报警，对正常航线误报率有统计；检测步长/保守界明确。
  - `rule` TR-C1.2: 经批准的 SITL 接近测试中，无人机在包络外停止或绕行，0 次非预期穿越；失败分支触发悬停/RTL。
  - `rule` TR-C1.3: 报告不把 contact 探针、静态净空或离散采样冒充连续避障。
- **Completion Evidence（C1 离线切片，2026-12-15）**: `TR-C1.1=PASS(offline)`，`TR-C1.2=NOT_RUN`（未获当次 SITL 接近测试批准），`TR-C1.3=PASS(reporting_scope_only)`；27 项离线测试通过，旧主路保守包络报警 0/660 子段。详见 `源码/results/orchard_live/evidence/c1_collision_guard_offline.json` 与 `c1_unittest.log`。尚未接入 Offboard，不宣称连续避障或 SITL 接近测试通过，历史任务 SHA 保持 `6380a946…71f541`。

## Task C2: 新版本任务与分规模完整飞行回归
- **Status**: `in_progress`（V2/V3 静态 PASS；V3 单机已执行但 FAIL，未满足 COMPLETE_LANDED_DISARMED；2/4/8 机飞行 NOT_RUN）
- **Priority**: high
- **Depends On**: C1
- **Acceptance Criteria Addressed**: AC-C2
- **Description**:
  - 基于新 4 区路网/作业点生成版本化任务，保留旧批准任务 SHA。
  - 用户明确批准后按 1→2→4→8 执行起飞、航点/作业点、RTL、降落；每机独立日志与汇总。
  - 记录资源占用与 failsafe；无法执行的规模标 NOT_RUN。
- **Test Requirements**:
  - `rule` TR-C2.1: 新任务通过坐标、围栏、净空、预检和 SHA 校验；旧任务 SHA 不变。
  - `rule` TR-C2.2: 每个已执行架次有 7 点或等效作业点、COMPLETE、landed=true、armed=false 和原始 ULog/事件；未执行规模不写 PASS。
  - `rule` TR-C2.3: 8 机目标若因资源未执行，明确阻塞原因和实际完成规模，不以 8 个 idle 实例替代。
- **Completion Evidence（任务静态切片，2026-12-15）**: 新增 `orchard_mission_v2.json`（ID `ORCHARD_SITE03_ROAD_LOOP_V2_BASELINE`，SHA `14c50eef…0a207e`）与 `orchard_mission_v3.json`（ID `ORCHARD_SITE03_ROAD_LOOP_V3_DOCKS`，当前 SHA `3bd6258865c21fed6e82546a84c1b34cf5d9b7b3ee8da4ca8180a7acc89beb4b`），均复用已验证主路 7 点、8m 起飞/12m 航高/70m 围栏，明确非四区作业航线。V3 绑定 layout SHA `d7fe6905…d9a56e`、paths_v3 与 UAV_01 托盘支撑面 z=1.210559；连续树包络 660 子段 0 告警，证据 `c2_mission_v2_static_validation.json`、`c2_mission_v3_static_validation.json`、对应 route_collision JSON。V1 SHA 仍为 `6380a946…71f541`。平台/网关白名单、前端按实际 mission_id 选择与相关测试通过。**静态放行不等于飞行通过。**
- **Completion Evidence（V3 单机失败架次，2026-12-16 分析）**: run `c2_v3_preflight_20261215` 预检/home 稳定通过，Gazebo 真值初始位于托盘支撑面附近；任务在 TAKEOFF 阶段侧翻，未进入 NAVIGATE。碰撞保护触发 RTL（最近树 M2750），PX4 另进入原生 failsafe，后期 Gazebo 时钟停滞，最终 landed/armed 未确认，故 `TR-C2.2=FAIL`，不得改写为 COMPLETE。ULog 选择性对比显示 ARM=231.152s，+4.084s 前姿态近零，+4.104s 角速度突增，+4.148s roll≈−24.6°；此时真值上升约 0.712m、转向约 48°。Blender 实测托盘支撑面至舱顶下沿约 1.0065m，初始旋翼面高于支撑约 0.234m，后方旋翼接近舱顶前缘且圆盘伸入舱顶投影。**首要假设是上升转向时旋翼/机臂接触舱顶前缘或触发接触求解异常；尚无接触力证据，不能写成已证实碰撞。** 参数漂移、CPU 卡顿、EKF/yaw 初始换算的可能性相对较低。原始 ULog/事件/状态保留；下一次动力复飞必须取得用户当次明确同意。普通 RTL 还会回到舱顶上方而非托盘，自动回舱/降落流程未实现。

## Task C3: 最小多机分配、冲突检测与协同
- **Status**: `in_progress`（离线调度 5/5；两机 SITL NOT_RUN，未获飞行批准）
- **Priority**: medium
- **Depends On**: C2
- **Acceptance Criteria Addressed**: AC-C3
- **Description**:
  - 实现集中式任务认领/去重、按区分派、高度层或时序间隔、交叉冲突检测和等待/重规划。
  - 提供全场 RTL 与每机独立状态；不实现 MAPPO 或全局最优声称。
- **Test Requirements**:
  - `rule` TR-C3.1: 自动化用例证明任务不重复分配、交叉航线能检出、冲突时生成等待/分层/绕行决策。
  - `rule` TR-C3.2: 至少 2 机 SITL 分区域任务通过，轨迹最小间隔与 RTL 有证据；8 机协同未验证则明确范围。
  - `rubric` TR-C3.3: 调度结果可解释性 >=4/5：能说明为何等待/改层/分派，审计可回放。

## Task D1: 全林地与四区视觉终审
- **Status**: `in_progress`（两轮独立网页评分 2.8/3.0，Gazebo 2.5；未达到 >=4，不得标完成）
- **Priority**: medium
- **Depends On**: A5, C3
- **Acceptance Criteria Addressed**: AC-D1
- **Description**:
  - 冻结当前截图、相机、资产 SHA 和性能数据；由全新独立上下文审查全图与 4 区近景。
- **Test Requirements**:
  - `rubric` TR-D1.1: 按 AC-D1 同一 anchors 独立评分 >=4；不能用编号标签或对象数量替代树木/地表真实性。
  - `rule` TR-D1.2: 所有 AC 证据、限制、未执行规模和旧任务 SHA 汇总一致，无“8 机协同已完成/已实现自动充电”等夸大表述。

- **Completion Evidence（独立评审，2026-12-16）**: 全新只读上下文按 AC-D1 anchors 首轮总分 2.8/5（网页 3.0、Gazebo 2.5），第二轮网页 3.0/5，均低于 4。阻断项为总览林分与八坪层级不清、道路折角/路口拼接不自然、树冠与草地重复及合成感、近景枝叶遮挡和 Gazebo 双机/道路可读性。之后新增树位包围盒聚焦、总览林分点、像素宽道路线、每区双机位标签、同材质路面、路径可视段合并与 Chaikin 圆角；最新构建无运行时错误、4921 实例/20 路径/4 舱/8 动画 M300/0 资源失败，60s mean/min=64.83/59 FPS。尚未进行第三次独立评分，因此 D1 继续未通过。证据 `orchard_v3_browser_acceptance.json`、`orchard_v4_path_smoothing.json`、最新 `web_orchard_final_composition.jpg` 与 `web_zone_Z1..Z4_v2.jpg`。

## 建议执行批次

1. **第一批（无需飞行）**：A1→A2/A3/A4→A5，先解决用户最直观的树木、绿圈、拥挤和道路问题。
2. **第二批（只读 SITL）**：B1→B2，8 个 PX4 全部 idle/preflight，不 Arm。
3. **第三批（需逐次批准飞行）**：C1→C2→C3，先单机、再多机。
4. **终审**：D1。
