# 果园实时仿真独立审查记录

## R1 — FAIL

- P1-1：果园白名单可通过省略 `mission_id` 绕过。已修复并由 R2 继续核查。
- P1-2：SSE 心跳可能掩盖冻结遥测。已修复并补真实故障注入。
- P2：网页截图把 WAIT_ODOM 写成最终飞行后。已更正并保存 COMPLETE 截图。

## R2 — FAIL

- P1-1：本地 `orchard_runtime_active()` 标记缺失/过期时仍可能 fail-open，飞控节点未最终强制。
  - 修复：飞控加载批准任务，逐字段比较经 home/默认值归一化后的完整航点与 config；平台无法确认空场景时拒绝自定义 start。
  - 证据：`security_check_d` 直接绕过平台提交两类恶意 start，均被拒绝，armed=false；`orchard_final_13` 批准任务完整 7/7 成功。
- P1-2：HTTP 兜底与前端 freshness 口径不一致。
  - 修复：HTTP/SSE 共用归一化，前端识别 `status_fresh/telemetry_fresh/status_age_s`，start/resume 服从 stale。
  - 证据：90 项相关 Python、7 项 Node；真实 SSE 3.0 s stale/disconnected，9.015 s 恢复。
- P2：审计目录、验证 JSON、RTL 顺序、SSE 原始事件留存等证据口径。
  - 修复：审计按最近运行在果园/旧空场景间选择；重新生成报告；保存 flight13 全量 SSE。

## R3 — 核心通过；Spec 全项 FAIL / BLOCKED

R3 初次结论：未发现新的代码 P0/P1，白名单与 freshness 修复获确认；R3-P1 为最新前端尚未真实浏览器复测。另提出 unknown freshness 与确认标记两个 P2。

最终差异复核：**R3-P1 已关闭，最新差异未发现新的 P0/P1。核心合成 SITL 演示可交付。**

| AC | 最终判定 | 依据 / 未闭环项 |
|---|---|---|
| AC-1 | PASS | 4921 株、ID/scale/CSV 零误差、原始资源未改。 |
| AC-2 | PASS | Gazebo/PX4/odom/preflight 与完整飞行互证；`ui_fresh_check_e` 控制台含 ready 行和主动停止 exit 0。 |
| AC-3 | PASS | 批准航线静态/实际航迹复算；树木无碰撞体，不是真实避障或安全认证。 |
| AC-4 | PASS | final13：7/7 HOLD、COMPLETE、landed=true、armed=false；web12：当前版本网页完整 7/7、pause/resume、RTL。 |
| AC-5 | BLOCKED | HTTP/SSE 连续遥测和 stale 故障已验；MQTT Broker 未连接，三通道一致性未验。 |
| AC-6 | BLOCKED | 真实网页 start/pause/resume/RTL 与最新只读/禁用检查通过；VIEWER 专项、完整断网重连、connected-stale 中间态浏览器注入未完成。 |
| AC-7 | BLOCKED | 两端截图和多次 FPS 采样存在；缺连续 60 s 双端同口径资源/帧采样及独立视觉评分。 |
| AC-8 | PASS（限定范围） | 两次 A/B 干净启停、重复启动/UDP 冲突、主动停止 exit 0；TCP 冲突与逐进程退出矩阵未全部覆盖。 |
| AC-9 | FAIL（全量口径） | 相关 90 Python + 7 Node 和生产构建通过；全量 discovery 的 `test_verify_offline` 重复 event_id 历史失败未消除。 |

## 最终使用边界

仅 SITE_03 的 1 架 `x500_live` 为真实 PX4 SITL 动态机，其余 4 架为静态展示。合成场景非真实 DEM/实测果园；PX4 原点为默认 SITL 演示原点。树木无碰撞体；落地高度存在数分米级参考偏差。MQTT、多机、HITL、真机、真实避障、Gazebo 视频嵌入网页均未验证。

**因此不得宣称“Spec 所有验收项全部通过”；可以交付并使用已验证的“Gazebo + PX4 + 网页实时合成 SITL 演示”主链路。**
