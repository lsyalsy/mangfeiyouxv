# 果园碰撞、机群与草地真实性提升 - Independent Review

- [x] CP-R1: 4921/4921 树位具有位置一致、面数合规且被 SDF 实际引用的树干/树冠碰撞，原始视觉与航线未被误改。
  - **Type**: `rule`
  - **Covers**: AC-1, TR-1.1, TR-1.2, TR-6.1
  - **Evidence**: R7 pass — 4921 ID、9842 proxy、178 OBJ/206682 triangles、SDF 引用与覆盖 SHA 一致，任务/树 CSV 未误改

- [x] CP-R2: 树干和树冠均有真实接触证据；批准航线静态净空为 0 冲突，且新增碰撞后的 PX4 完整回归满足 7/7、RTL、landed/disarmed、无碰撞故障。
  - **Type**: `rule`
  - **Covers**: AC-2, AC-3, TR-2.1, TR-2.2
  - **Evidence**: R7 pass（限定）— trunk/canopy contact；661 samples/0 conflicts；历史 081218 7/7、RTL、landed/disarmed；非连续真值或新飞行证明

- [x] CP-R3: Gazebo 与网页均由同一清单生成恰好 1 dynamic + 7 display；展示机无升力/滑移，Gazebo 与网页旋翼运动及真实机飞行旋翼均有证据，PX4 控制链未被覆盖。
  - **Type**: `rule`
  - **Covers**: AC-4, AC-5, TR-3.1, TR-3.2, TR-4.1, TR-4.2
  - **Evidence**: R7 pass — 1 dynamic + 7 display、7 fixed/28 rotor；32 unique 运动实体、28 display moving/4 x500 static、展示机零漂移；历史 x500 4 旋翼证据保留

- [x] CP-R4: 两端草地贴图真实加载，尺度/颜色/法线配置可追溯，道路和主坪未被草地错误覆盖，既有静态资源与一键启动无回归。
  - **Type**: `rule`
  - **Covers**: AC-6, FR-6, FR-7, TR-5.1, TR-6.1
  - **Evidence**: R4 pass — Gazebo 同图道路+主坪+草地+多机，SHA/camera/log 绑定，网页 36244 草叶/0 失败资源，未 arm 冒烟

- [x] CP-U1: 最终默认与近景截图在草地尺度、机群层次、旋翼可辨识度、光影和道路协调上达到 >=4/5，且无明显可辨识穿模。
  - **Type**: `rubric`
  - **Covers**: AC-7, TR-5.2, TR-6.3
  - **Scale**: 1-5
  - **Anchors**: 1 = 纯绿/严重拉伸、机体不可辨；3 = 有纹理和 8 机但重复感或构图一般；5 = 近景自然、机群有层次、旋翼清晰且无明显穿模。
  - **Pass Threshold**: >= 4
  - **Evidence**: R4 pass（边界）— 独立评分 **4/5**；8 机编号/定位环改善可读性，树冠低模与草皮重复仍限制上限

- [x] CP-R5: 60 秒 Gazebo 平均 RTF >=0.80 且无持续 <0.30 区间，浏览器平均 >=25 FPS；相关测试/构建通过，性能限制与证据口径已如实记录。
  - **Type**: `rule`
  - **Covers**: AC-8, NFR-4, TR-6.2
  - **Evidence**: R7 pass — Gazebo 586/mean 0.9981869/min 0.5164454/0 个 <0.30；浏览器 60/mean 164.9667/min 164；Node 15/15；dist/public 清单一致

## Review History

### Review R1
- **Result**: `fail`
- **Evidence**:
  - CP-R1 pass：独立解析 4921 ID、9842 proxy、178 OBJ/206682 triangles，SHA 全匹配，无退化面、封闭边邻接为 2，SDF 引用 178 块，任务 SHA 未变。
  - CP-R2 pass：trunk/canopy contact 明确；独立复算航线 0 冲突、最小表面 5.777767m、保守下界 5.152767m；两次 PX4 均 7/7、RTL、landed/disarmed、failsafe=false。
  - CP-R3 pass（证据瑕疵）：1 dynamic + 7 display、fixed base/28 rotor，未见覆盖 PX4 电机链；原始姿态支持展示机和 x500 4 旋翼运动，但派生汇总/最终机位追溯需修复。
  - CP-R4 blocked：网页草地与资源通过；缺当前最终版 Gazebo 真实渲染/材质证据与最终完整一键启动冒烟。
  - CP-U1 fail：独立评分 **3/5**，草皮平且重复、树冠低模，机群遮挡和白色底板/铺装关系杂乱，未达 >=4。
  - CP-R5 pass（限定口径）：stats-only 60s RTF 0.973683、无持续 <0.30；浏览器 60 样本 mean 164.98/min 164 FPS；重 pose 订阅版本 mean 0.797829，不得宣称所有采样达标。
- **Findings**:
  - I-R1-1：`actionable`，P1，观感 3/5 未过 AC-7；需调整近景机位、展示机遮挡及草皮/树冠层次后重新截图评分。
  - I-R1-2：`actionable`，P1，当前最终版 Gazebo 草地渲染与一键启动冒烟证据不足；需实际启动并截图/检查材质和道路/主坪。
  - I-R1-3：`actionable`，P2，旋翼派生汇总 x500=0 与原始数据不符，展示机采样早于最后机位调整；需修正汇总或重采，并绑定布局哈希/运行 ID。
  - I-R1-4：`actionable`，P2，净空报告生成器 SHA 过期；90 个只读源资源缺独立逐文件基线。需更新指纹并补齐可审计基线/说明。
- **未证明边界**: 净空不含起降/RTL 连续轨迹、跟踪误差、风和动态障碍；0.5m 机球为假设；任务采样复算不是连续 Gazebo 真值碰撞检测；性能仅限记录视口和负载。

### Review R2
- **Result**: `fail`
- **Evidence**:
  - CP-R1 pass：4921 树、9842 proxy、178 块/206682 三角形可核对。
  - CP-R2 pass（限定）：独立复算 661 samples/0 conflicts；历史 run 20261215_081218 COMPLETE、landed/disarmed、7/7；无新飞行。
  - CP-R3 pass（证据瑕疵）：8 机/1 dynamic、7 fixed/28 rotor；原始姿态支持运动和零漂移。
  - CP-R4 blocked：Gazebo 图有主坪但未同图显示道路，缺世界/机位绑定及本次材质日志；READY 原生 stdout 需保存。
  - CP-U1 fail：**3/5**。少数机体清晰，近景仍有遮挡/裁切，草被重复且近景稀疏，旋翼不突出，橙色航线点/环与主坪争夺语义。
  - CP-R5 pass（限定）：最终视觉分区 587 samples、RTF mean 1.003807/min 0.5061/0 个 <0.3；浏览器 mean 164.67/min 162 FPS；不能外推 PX4 满载性能。
- **Findings**:
  - F-R2-01：`actionable`，P1，观感未达 >=4；需区分航线/起降坪、改善近景机位与草叶/旋翼可读性。
  - F-R2-02：`actionable`，P1，Gazebo 道路+主坪+草地同图及 SHA/机位/日志/READY 证据不完整。
  - F-R2-03：`actionable`，P2，`x500_flight_rotor_samples.json` 顶层汇总仍为 0，与原始姿态和 sidecar 冲突。
  - F-R2-04：`actionable`，P2，`OrchardLiveTab.jsx` 仍写“树木无碰撞”，manifest 仍写草地 excluding roads；同步源码和发布副本。
  - F-R2-05：`actionable`，P2，run 105435 control.log 有会话原子写 Permission denied，停止时有 shutdown traceback；需修复或明确非致命边界。
  - F-R2-A1：`advisory`，既有 trunk 视觉/碰撞与新增 proxy 的关系可复核；Gazebo 低模树冠限制真实性。
- **澄清**: run 105435 状态 9–130.5s 持续 home/preflight 且未 arm；10:57:35 收到 stop_requested 后才出现 PX4 Exiting，不是自行崩溃，也不是新飞行回归。
- **未证明边界**: 最终 browser JSON 未直接保存 grassOverlay/grassBladeCount，需在脚本结果中显式断言；未重跑完整 Python/MySQL/构建作为本次 R2 独立检查。

### Review R3
- **Result**: `fail`
- **Evidence**:
  - CP-R1 pass：独立核对 4921 ID、9842 proxy、178 OBJ/206682 triangles，锚点/缩放/chunk 路径错误为 0，SDF 实际引用齐全；任务 SHA=`6380a946…71f541`。
  - CP-R2 pass（限定）：trunk/canopy 均有接触；661 samples/0 conflicts、扣 0.5m 后最小 5.277767m、保守下界 5.152767m；历史 `20261215_081218` 7/7、RTL、landed/disarmed，无新飞行或连续真值无接触证明。
  - CP-R3 pass（有证据瑕疵）：layout/world SHA=`e533f33f…/900ca2b9…` 匹配，1 dynamic+7 display、7 fixed/28 revolute；28/28 展示旋翼运动、零基座漂移；x500 raw 复算 46/47/47/47，快照哈希匹配，历史边界明确。瑕疵见 F-R3-02。
  - CP-R4 pass：最终 Gazebo 图同图有道路、主坪、草地和至少 3 机；world/model/road/camera/image SHA 匹配，道路只改视觉绕序，物理仍用原 `roads.obj`。网页 grassOverlay=loaded、22,934 草叶、0 失败资源。`122218` 原生 tee READY/未 arm，但有旧 `.tmp` 警告；`122900` 无写会话/Traceback、60 次 Windows 读取、未 arm，不是新飞行。
  - CP-U1 fail：独立评分 **3/5**。航线弱化、H 坪清楚、道路/光影基本协调且无确证穿模；但机体偏小、部分与树冠/阴影重叠，两图均难让 8 机清晰可读，近景边缘布局局促；草皮重复、草叶稀疏生硬，静态图旋翼缺乏可辨识度。
  - CP-R5 pass（限定）：Gazebo 586 samples、mean=0.9981869、min=0.5164454、0 个 <0.30；最终浏览器 60 samples、mean=164.9667、min=163 FPS；仅 stats-only/记录视口。
- **Findings**:
  - F-R3-01：`actionable`，P1，观感未达 >=4；需改善 8 机屏幕可读性、树冠/边缘遮挡、草被过渡与旋翼静态辨识度后重新独立评分。
  - F-R3-02：`actionable`，P2，`display_rotor_samples_final_r3_bound.json` 的 `rotor_motion_by_entity` 含 32 个重复实体键，标准 JSON 解析后运动计数被 `{"model":…}` 覆盖；需去除重复键并说明生成方式，raw snapshots 仍支持 28/28，无需重采。
  - F-R3-03：`actionable`，P2，binding/总验证 JSON 的浏览器性能仍写 139.933/88，来源轮次不清；`live_orchard_manifest.json` 飞行回归仍指向 `orchard_final_13`。需标明真实来源或更新为 `081218`，不得冒充当前最终值。
  - F-R3-04：`actionable`，P2，只读资源清单逐文件大小/SHA 正确，但按声明算法复算 Merkle=`dd5b3efb…`，记录为 `ff30dc7b…`；需修正摘要或补充实际构造。
  - F-R3-A1：`advisory`，最终资源快照与本次复核不能独立证明改动前未修改；该结论只引用历史 `asset_preservation_check.json changed=[]`。
- **验证方式**: 全新只读上下文使用 Python `-B` 解析 CSV/JSON/XML、计算 SHA/三角形/性能/旋翼变化，逐张查看三张最终图并检索日志；未写仓库、未启动进程、未 arm。Node/control 测试与构建未由 R3 重跑。

### Review R4
- **Result**: `fail`（AC-7 已达 4/5；仅证据一致性 actionable）
- **Evidence**:
  - CP-R1 pass：任务/world/layout SHA 匹配，4921 树、9842 proxy、missing=0。
  - CP-R2 pass（限定）：661 samples/0 conflicts、扣 0.5m 后最小 5.277767m、保守下界 5.152767m；历史 081218 COMPLETE/7 号点/armed=false，后续 run 未 arm；无新飞行或连续真值接触证明。
  - CP-R3 pass：binding v3、32 unique、28 display moving、4 x500 static，备份 snapshots/stats 与迁移版一致，零漂移和历史 46/47/47/47 保留。
  - CP-R4 pass：Gazebo 图与 SHA 匹配；三份 manifest 均指向 081218 且有历史限定；网页 36244 草叶、grassOverlay=loaded、8 标签、0 失败资源。
  - CP-U1 pass（边界）：独立评分 **4/5**。D01–D07/PX4 清楚可见，投影避让/聚焦/地面环改善指挥定位，道路、主坪、光影基本协调，草被更密，未确证新的明显穿模；标签不是物理真实性、不做深度遮挡，机体仍小，旋翼静态难辨，低模树冠和草皮重复仍明显，故不给 5。
  - CP-R5 fail（性能本身达标）：当前浏览器 60 samples mean=164.9667/min=164/max=165，Gazebo 586/mean=0.9981869/min=0.5164454/0 个 <0.30，Node 实测 14/14；但 FPS 来源和构建字段未闭环。
- **Findings**:
  - F-R4-01：`actionable`，P2，净空 `geometry_source` 仍为 f4f64a28，当前完整生成器为 1ab96d8a；需更新或改为只哈希 canonical 碰撞定义，无需重飞。
  - F-R4-02：`actionable`，P2，总报告把 R3 139.9333/88 的 source 写成当时的 `final_composition_browser.json`，但该文件已被 R4 164.9667/164 覆盖；需找回原始轮次或明确标为未保存的历史中间值并移除错误 source。
  - F-R4-03：`actionable`，P3，总报告 `tests.final_build=index-DwL-FBSD.js` 不存在，当前 dist 为 `index-C7YLJ6Di.js`；需更正或标明历史构建。
  - F-R4-A1：`advisory`，建议补无标签近景或短视频证明旋翼细节；标签不能替代穿模/动态真实性证据。
  - F-R4-A2：`advisory`，90 资源清单仍为 final-state only，不能独立证明改动前未修改。
- **验证方式**: 全新只读上下文亲自查看默认/近景/Gazebo/道路图，Python -B 复算 SHA/统计/Merkle，实际运行 Node 14/14；未重建生产包、未全算约 2GB 资源内容（抽查 12 个含最大文件通过）、未启动仿真或 arm。

### Review R5
- **Result**: `fail`（性能与功能无新退化；仅 1 项历史证据绑定问题）
- **Evidence**:
  - F-R4-01 关闭：generator SHA=`1ab96d8a…`，collision definition=`ee0c77cb…`，`inspect.getsource(make_tree)` 含末尾换行可稳定重现，不含草叶/CLI；任务=`6380a946…`、树 CSV=`86a033ab…`。
  - F-R4-02 指定内容已改：139.933/88 标 unbound、source=null；当前浏览器 JSON SHA=`71279c78…`，60 samples/mean=164.9667/min=164/max=165，总报告与 binding 一致。
  - F-R4-03 关闭：`index-C7YLJ6Di.js` 与 dist 入口一致且存在。
  - CP-R1～R4 pass：4921 ID/9842 锚点/178 OBJ/206682 triangles，Chunk SHA 与 178 个 SDF 引用匹配；trunk/canopy contact；661/0 conflicts；32 unique、28 display moving、4 x500 static、零展示位移；manifest 指 081218 且限定历史；Merkle `dd5b3efb…`。
  - CP-R5 fail（仅证据绑定，性能本身 pass）：Gazebo 586/mean=0.9981869/min=0.5164454/0 个 <0.30；Node 实测 14/14。
  - CP-U1 pass：独立 **4/5**，D01–D07/PX4 清楚，道路、草被与机群层次达阈值；低模树冠、草皮重复、标签人工感仍在，不给 5。
- **Findings**:
  - F-R5-01：`actionable`，P2，`browser_final_r2` 仍写 `source=final_composition_browser.json`，数值 164.6667/min162；该路径当前已是 R4 文件，且无可绑定 R2 原始 JSON。需改为 `source=null` 的历史未绑定说明，不得改当前 R4 数值。
  - F-R5-A1：`advisory`，90 资源仅 final-state baseline；无新飞行、连续真值无接触证明、非避障；性能仅限记录视口和 stats-only 分区。
- **验证方式**: 全新只读上下文复算 SHA/canonical 指纹/CSV/覆盖/Chunk/SDF/布局/rotor/Merkle/统计，内存重算全部净空并与报告逐字段一致；实际运行 Node 14/14；亲自查看默认、近景、Gazebo 图。未全算约 2GB 资源内容，未新飞行或全负载测试。

### Review R6
- **Result**: `fail`（功能/观感/性能无新退化；仅发布证据一致性）
- **Evidence**: F-R5-01 关闭；mission/world/layout、碰撞、净空、rotor、Merkle、性能与截图均通过；CP-R1～R4 pass，CP-U1 独立 **4/5**，CP-R5 因发布清单未闭环而 fail（性能本身达标），Node 实测 14/14。
- **Findings**:
  - F-R6-01：`actionable`，P2，`platform/dist/live-orchard/manifest.json` 仍为 `run_id=orchard_final_13`，无历史标记；主清单/live_web/public 已是 081218。当前 JS 不读取该文件，不推翻页面结果，但属于当前 dist 发布目录的过期验证索引。
  - F-R6-A1：`advisory`，保留 final-state 资源基线、无新飞行/连续真值/避障与性能外推边界。
- **验证方式**: 全新只读上下文解析 JSON/XML、复算 SHA/统计/Merkle、检索旧 FPS 来源、查看两张网页截图；未启动仿真或平台、未修改文件。

### Review R7
- **Result**: `pass`
- **Evidence**:
  - F-R6-01 关闭：`live_web`、`platform/public`、`platform/dist` 三份 manifest SHA 均为 `0ac4555c7653f0ad6f1d024684f54203ad6d3f55d43bcee39a78ba9d57b5e029`，`run_id=20261215_081218`，scope 明确为历史 SITL 回归、非最终展示/草地变更后的新飞行。
  - 发布清单回归已存在并实测 **15/15 pass**；总报告 `tests.node=15/15` 一致。
  - mission=`6380a946…f541`、world=`900ca2b9…bafc`、layout=`e533f33f…b2bd` 均与冻结绑定一致；dist 入口 `index-C7YLJ6Di.js` 存在；浏览器证据 SHA=`71279c78…0261`，60 samples/mean 164.9667/min 164/max 165 未变。
  - CP-R1～R5 全部 pass；CP-U1 pass，独立 **4/5**（沿用 R6 对同一未变截图的评分）。
- **Findings**: 无 actionable。Advisory：保留 final-state 资源基线、无新飞行/连续真值接触/避障证明，性能仅限记录视口及 stats-only 分区。dist 中唯一 `orchard_final_13` 位于 `legacy_validation_index` 的明确历史说明，不是当前验证索引。
- **结论**: 所有必需 checkpoint 通过，每个 AC 有独立证据，Spec 可总体关闭。
- **验证方式**: 全新只读上下文实际运行 Node 15/15、复算三份 manifest 与关键 SHA、核对 dist 入口和最终 browser JSON；未启动服务/仿真、未 arm/飞行、未修改文件。几何/性能细节沿用 R6 未变证据。
