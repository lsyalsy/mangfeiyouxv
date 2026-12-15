# 正式 MySQL 目标库状态

- **Status**: `formal_core_migrated`（2026-12-13；此前的管理员授权阻塞已解除）
- **实例**: Windows 服务 `MySQL80`，`127.0.0.1:3306`，MySQL 8.0.44，服务自动启动。
- **数据库**: `mango_orchard` 已创建；21 张表均为 InnoDB / utf8mb4。
- **Schema**: `check-db` 通过；16 个外键、21 组主键、10 组关键唯一键齐全，无缺失项。
- **应用账号**: `mango_app`@`localhost`，仅 `SELECT/INSERT/UPDATE/DELETE`，无授权选项；实际连接身份已核验为 `mango_app@localhost`。
- **本机连接文件**: `源码/platform/mysql.env.local.cmd` 已生成，供 `启动平台.cmd` 自动加载；该文件被 `.gitignore` 排除，Windows ACL 仅允许当前用户读取。密码不得写入报告、对话、命令行或示例文件。
- **Web 管理员**: `admin` 为启用的 `ADMIN`；密码未写入证据。真实登录、`/api/auth/me`、用户列表、审计、bootstrap 和退出登录均返回预期结果；退出后未撤销/未过期会话数为 0。
- **当前数据**: `plot=1`、`tree=4000`、`event=3676`；`app_user=1`（管理员）。obstacle/node/edge/task/assignment/occupancy/metric_result、device/telemetry/event_review/mission_draft/route_draft 均为 0（登录与审计表另有会话/审计行）。
- **正式迁移**: 2026-12-13 从 `results/orchard_synthetic_4000/orchard.db` 只读迁入；源 SHA-256 为 `f220e66042dc85501d335b3e4781d59ee5ddbe9df37513dd9757bc879336e8f3`，迁移前后不变。逐表 missing=0、changed=0、differences=[]；同文件重跑返回 `ALREADY_MIGRATED`，未重复插入。未导入 Token、`live_flight_session.json`、MQTT 状态或实时 spool；runtime 中旧业务 JSON 均为空。
- **备份恢复**: 迁移前 root 逻辑备份恢复到全新 `mango_restore_check_20261213`，21 表行数一致、约束通过，临时库已删除。迁移后 app 账号备份含 21 个 CREATE TABLE 及 tree/event/migration_run 数据，SHA-256 见报告；**迁移后的第二次恢复未执行**（root 密码窗口取消/超时，未发生变更），不得宣称迁移后恢复演练完成。
- **正式 MQTT**: 直接 `persist_mysql` 验证通过；另在独立回环 Broker `127.0.0.1:18831`、隔离运行目录和临时设备 `MQTT-FORMAL-E2E` 完成 **Broker→桥接→正式 3306** 端到端验证。QoS 1 同一消息发布两次：桥接 accepted=1、duplicates=1，MySQL 同消息/设备均 1 行、计数 1、outbox pending=0。临时设备/遥测、Token、JSONL 和 Broker 进程均已清理。**尚未验证 Broker 故障期间持久 outbox 的恢复重试时序，也未接入真实 ESP32。**
- **浏览器**: 已在真实登录态检查总览、果园、事件、设备、接入、用户审计、任务、航线、驾驶舱、证据 10 个页面；无页面错误、控制台错误或横向溢出。未做全尺寸视觉回归和所有写操作测试。

## 不含密码的验证证据

- `源码/results/mysql_formal_precheck.json`：初始化前确认目标库不存在。
- `源码/results/mysql_root_reset_status.json`：root 维护流程结果，不含密码。
- `源码/results/mysql_formal_provisioning.json`：建库、账号、建表与 Schema 结果。
- `源码/results/mysql_formal_admin.json`：管理员创建结果，不含密码或哈希。
- `源码/results/mysql_formal_platform_verification.json`：正式平台真实登录与接口验证。
- `源码/results/mysql_formal_schema_check.json`：应用账号权限、会话撤销和完整 Schema 检查。
- `源码/results/mysql_formal_backup_restore.json`：迁移前备份及新库恢复通过。
- `源码/results/mysql_formal_post_migration_backup.json`：迁移后逻辑备份与内容检查；未做恢复。
- `源码/results/mysql_formal_migration_report.json`、`mysql_formal_migration_idempotency.json`：正式迁移、逐表核验与幂等重跑。
- `源码/results/mysql_formal_mqtt_sync.json`：正式库 MQTT 持久化幂等与精确清理。
- `源码/results/mysql_formal_mqtt_broker_e2e.json`：独立 Broker 到正式库的 QoS 1 端到端、重复消息与清理证据；首轮检查事务快照假阴性已修正，最终 PASS，首轮结果已被最终报告覆盖，不作为平台失败。
- `源码/results/mysql_formal_browser_validation.json`：10 个页面的真实登录态检查。
- `源码/results/document_authority_precheck_20261213.json`：两组 Word 的文本/哈希差异与待确认口径，不含修改。

## 文档口径（2026-12-14 已处理）

- 用户已确认 `项目设计文档/Word/` 下三份为正式版；根目录旧主线申报书、规划书、`技术方案V1` 已移入 `旧版存档/`，标签 `20261214_旧主线`，移动前后 SHA-256 一致。
- 正式规划书 1 段、技术方案 7 个文本节点已同步 `suspected_spray15`：疑似 `SPRAY_UP/1.15`，普通确证 `1.40`，严重度 5 且 REAL 的确证 `STOP/0`，未知 `RECHECK` 且不给剂量；旧 `v1_recheck` 仅用于历史归档。原件备份为 `旧版存档/*_20261214_处方口径改前.docx`，修改差异见 `源码/results/document_policy_update_20261214.json`。
- 两份修改稿通过 OOXML/ZIP/文本校验，且每份仅 `word/document.xml` 变化。`PDF/` 中同名 PDF 尚未重新导出，仍是修改前发布快照；不得把 PDF 当作已同步。

## 仍不能宣称

- 不能宣称迁移包含真实果园属性、真实复核记录或 runtime 实时 spool；本次只导入已确认的合成 SQLite 核心数据。
- 不能宣称 Broker 故障期间持久 outbox 的恢复重试时序或真实 ESP32 接入已验证。
- 不能宣称迁移后备份已完成恢复演练，也不能宣称公网 HTTPS、局域网安全部署或集中备份已完成。
- 不得改写 `events/out` 历史证据哈希或旧 SITL 结果；正式初始化不修改这些文件。
- root/Web 管理员密码由维护者在本机保管，Agent 不保存明文。若密码曾进入聊天、命令行或截图，应在本机另行更换，且不要在多个账号间复用。

## 已完成的隔离验证（历史结论保留）

- 独立 `mysqld 8.0.44`，`127.0.0.1:3307`，仅用于测试；未修改正式 `MySQL80` 的数据目录。
- `mango_test_smoke` / 多个 `mango_test_<uuid>` / `mango_test_4000_migration` / `mango_test_browser`。
- 21 张表、16 个外键、21 组主键、10 组关键唯一键、InnoDB/utf8mb4 检查通过。
- 现有 `results/orchard_synthetic_4000/orchard.db` 只读迁移：plot=1、tree=4000、event=3676，差异 0，源 SHA-256 不变。
- 认证、CSRF、角色、会话撤销、并发遥测、幂等迁移和浏览器流程通过。

## 后续迁移与清理边界

- 如需导入旧数据，先备份目标库与源文件，再由维护者明确确认迁移范围并生成正式报告；迁移器不 DROP、不清空目标表。
- 自动化集成测试的 `mango_test_<uuid>` 库已在类结束时删除。
- 4000 株迁移演练库和浏览器联调库仅为隔离证据，可在复核后由维护者确认删除；不得对非 `mango_test_` 前缀数据库执行自动删除。
- 临时 MySQL 数据目录位于 `源码/.tmp/mysql80-test/`，其中没有正式业务数据。
