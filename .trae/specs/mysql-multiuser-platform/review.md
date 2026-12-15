# 多用户 Web 平台与 MySQL 中心化 - Independent Review

- [x] CP-R1: MySQL 唯一运行数据源，旧 SQLite/JSON 仅存在于迁移与归档路径
  - **Type**: `rule`
  - **Covers**: AC-1, TR-1.2, TR-2.2, TR-5.1
  - **Evidence**: R5 独立静态搜索确认运行层无 SQLite/JSON 业务回退；8 项 MySQL 测试通过。

- [x] CP-R2: 4000 株旧库及非空 runtime 数据无损、幂等迁移，源文件不变
  - **Type**: `rule`
  - **Covers**: AC-2, AC-5, TR-3.1, TR-3.2, TR-3.3
  - **Evidence**: R4/R5 独立核验 4000 株报告与源哈希；R3 台账新增、回滚、删除后重建及漏插负例均通过。

- [x] CP-R3: 认证、会话、CSRF、角色与最后管理员保护在服务端有效
  - **Type**: `rule`
  - **Covers**: AC-3, TR-4.1, TR-4.2, TR-4.3
  - **Evidence**: R5 核对认证、401/403/429、CSRF、会话撤销、最后管理员保护及哈希存储测试证据。

- [x] CP-R4: 并发遥测、业务持久化和地块隔离保持一致
  - **Type**: `rule`
  - **Covers**: AC-4, AC-5, TR-2.1, TR-2.3, TR-5.2, TR-5.3
  - **Evidence**: R5 核对 25 路遥测计数、重启持久化、用户归属及 P01/P02 地块隔离真实 MySQL 断言。

- [x] CP-U1: 多用户界面与所选工作台流程可用、权限状态清晰
  - **Type**: `rubric`
  - **Covers**: AC-7, TR-6.1, TR-6.2
  - **Scale**: 1-5
  - **Anchors**: 1 = 无法登录或主要流程崩溃；3 = 基本可用但权限/状态/移动端有明显缺口；5 = 三种角色流程、错误反馈、用户管理、选中联动和窄屏均完整且无明显视觉破坏
  - **Pass Threshold**: >= 4
  - **Evidence**: R5 评分 4/5；既有独立浏览器记录覆盖三角色、用户管理、任务、只读、移动端和会话修复，构建及 DawnUI 声明一致。

- [x] CP-U2: 配置、迁移、备份恢复和正式库边界交接可信
  - **Type**: `rubric`
  - **Covers**: AC-6, AC-8, TR-7.1, TR-8.1, TR-8.2, TR-8.3
  - **Scale**: 1-5
  - **Anchors**: 1 = 文档与实现矛盾或泄露凭据；3 = 步骤不全或测试/正式库口径混淆；5 = 新维护者可执行初始化、迁移、启动、备份与测试，报告明确隔离测试和正式库 blocked 边界
  - **Pass Threshold**: >= 4
  - **Evidence**: R5 评分 4/5；最新报告为 2026-12-12 16:33，独立临时库复现 PK/UK 负向检查，文档与 formal_db_blocked.md 明确正式库未授权、未迁移。

## Review History

### Review R1
- **Result**: `fail`
- **Evidence**: 独立只读审查确认：直接 `python server.py` 缺模块；runtime 迁移可漏数据仍 passed；登录检查/写入间存在并发窗口；verify_core_database 未核对关键 FK/唯一键；最小 DML 账号无法按文档首次 init-db。另发现 is_active 字符串布尔化、未知用户/退出审计不完整。
- **Checkpoint Results**: CP-R1 fail、CP-R2 fail、CP-R3 fail、CP-R4 blocked、CP-U1 blocked、CP-U2 fail。
- **Remediation**: 已在 tasks.md 建立 I-R1-1～I-R1-8；全部标记 completed。R2 聚焦修复有效性与剩余阻断项。

### Review R2
- **Result**: `fail`
- **Evidence**: 发现 runtime 重跑核验空转/复核复活/失败续跑，迁移与场景入口隐式 DDL 导致 DML 文档不可执行；另有唯一键漏项、忽略/模板错误、许可分发和证据缺口。
- **Remediation**: I-R2-1～I-R2-6 已完成；DML 实测迁移和场景写入通过，首轮 4000 株差异报告与强断言已补，等待 R3。

### Review R3
- **Result**: `fail`
- **Evidence**: allow_existing 后对不存在的复核一律跳过且不登记 expected，导致新增复核/失败回滚可假通过；主键未纳入约束核验且缺少删索引负向测试；最终测试报告时间早于最新代码。
- **Remediation**: 建立 I-R3-1/2：持久化 migration_item 与用户删除标记、补齐全部 PK/UK 和负向测试，完成后重跑最终套件并申请 R4。

### Review R4
- **Result**: `fail`
- **Evidence**: 全新只读上下文独立运行 8 项 MySQL 测试、171 项离线 discover（4 项旧 SQLite 用例 skip）及现有 4000 库迁移核验，确认 R3 台账修复有效；CP-R1～R4 通过，CP-U1 自评记录与源码核对为 4/5，正式库 blocked 口径清楚。但发现 F1：`verify_core_database` 将所有唯一索引用于匹配主键，若先增加同列唯一索引再删除 `event` 真主键，实测仍返回 `ok=true`、`missing_primary_keys=[]`，因此 CP-U2 fail。
- **Checkpoint Results**: CP-R1 pass、CP-R2 pass、CP-R3 pass、CP-R4 pass、CP-U1 pass（4/5）、CP-U2 fail。
- **Remediation**: I-R4-1 已完成；主键只认 `INDEX_NAME='PRIMARY'`，新增“同列替代唯一索引 + 删除真主键”的负向回归并通过，最终报告于 16:33 刷新。

### Review R5
- **Result**: `pass`
- **Evidence**: 全新独立上下文确认 R4 F1 已修复：另行创建 `mango_test_r5_*` 临时库，初始 `ok=true`；存在同列替代 UK 但无 PRIMARY 时 `ok=false` 且精确列出 `event`；恢复后 `ok=true`。删除 `event_review(source_key)` UK 也能检出。独立运行 8 项 MySQL 测试全部通过；最新 171 项离线与 8 项 MySQL 报告由 16:33 生成，晚于修复。R3 台账及源文件哈希复核无回归。
- **Checkpoint Results**: CP-R1 pass、CP-R2 pass、CP-R3 pass、CP-R4 pass、CP-U1 pass（4/5）、CP-U2 pass（4/5）。
- **Findings**: 无 actionable finding。正式 `mango_orchard` 因缺少管理员授权仍 blocked，不属于隔离验收缺陷；不得宣称正式迁移或备份恢复已完成。
- **Conclusion**: Task 8 可标记 completed；本期隔离环境实现与验证通过，正式环境上线仍需解除授权阻塞。
