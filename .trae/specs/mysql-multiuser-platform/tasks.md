# 多用户 Web 平台与 MySQL 中心化 — 实施计划

## Task 1: 建立 MySQL 连接、模式与隔离测试库基础
- **Status**: `completed`
- **Priority**: high
- **Depends On**: None
- **Completion Evidence**: 真实 MySQL 8.0.44 中 21 表幂等建立、16 外键/21 主键/10 组关键唯一键/InnoDB/utf8mb4 通过；错误配置无 SQLite 回退；集成测试覆盖约束与独立连接。
- **Description**:
  - 增加 PyMySQL 等依赖及 `platform/db.py`（或等价统一数据访问模块），从环境变量读取配置，按请求创建连接，管理事务、参数化查询和错误转换。
  - 将数据模型 Schema 第 5 节调整为 MySQL 8.0 DDL，并补充平台表：`app_user`、`user_session`、`device`、`telemetry`、`event_review`、`mission_draft`、`route_draft`、`audit_log`、`migration_run`。
  - 提供幂等 `init-db` 入口；只创建缺失表/索引，不 DROP、不清空。测试使用显式 `mango_test_` 数据库，禁止操作非测试库。
  - 增加连接与约束集成测试，记录 MySQL 版本和字符集；无真实 MySQL 配置时明确标记阻塞，不把跳过算作通过。
- **Acceptance Criteria Addressed**: AC-1, AC-8
- **Test Requirements**:
  - `rule` TR-1.1：使用测试配置可连接 MySQL 8.0，建表可重复执行且不删除已有行；所有核心表和平台表使用 InnoDB/utf8mb4，关键外键、唯一键和索引存在。
  - `rule` TR-1.2：错误密码、缺库和缺少必需环境变量分别产生可读错误，且不发生 SQLite/JSON 回退；SQL 注入样式输入不能改变查询结构。
  - `rule` TR-1.3：并发连接使用独立事务，违反 NOT NULL/CHECK/外键/唯一约束时回滚并可继续处理后续请求。

## Task 2: 将果园核心数据与场景生成切换到 MySQL
- **Status**: `completed`
- **Priority**: high
- **Depends On**: Task 1
- **Completion Evidence**: 20 株场景实际生成并写入 mango_test_smoke，manifest 记录 plot_tree_count=20；SceneMySQLTests 验证事件导入、CHECK/外键和 P01/P02 隔离重建；离线场景套件通过。
- **Description**:
  - 将 `scene/db.py` 的运行实现改为 MySQL 仓储：地块、树、障碍、事件导入，计数、外键检查和完整性报告；保留事件先校验、缺树策略和种子汇总行为。
  - `build_orchard.py` 不再删除/重建 `orchard.db`，改为通过显式 `--plot-id` 和安全的地块导入策略更新中心库；默认不得覆盖其他地块或全库数据。
  - `check_orchard.py` 对历史目录中的 `orchard.db` 只做归档识别；新场景通过 MySQL 连接和 manifest 中的 plot/scene 标识核对数量，不把旧文件当作新运行数据源。
  - 更新受影响的场景测试：纯布局/GLB/SDF 测试继续离线运行，MySQL 约束和端到端入库测试进入真实数据库测试套件。
- **Acceptance Criteria Addressed**: AC-1, AC-5, AC-8
- **Test Requirements**:
  - `rule` TR-2.1：小规模场景可写入隔离 MySQL 测试库，plot/tree/obstacle/event 数量、种子、lib_version、缺失树计数和约束行为与输入一致。
  - `rule` TR-2.2：同一中心库存在两个地块时，重建其中一个不会删除另一个；不生成新的 `orchard.db`，manifest 不再把 SQLite 文件列为必需资产。
  - `rule` TR-2.3：事件非法枚举、严重度、外键和重复主键被拒绝，事务回滚后无半批数据；原始 v1 JSON 不被修改。

## Task 3: 实现 SQLite/JSON/JSONL 一次性迁移与差异核验
- **Status**: `completed`
- **Priority**: high
- **Depends On**: Task 1, Task 2
- **Completion Evidence**: 现有 4000 株库在 mango_test_4000_migration 完整迁移为 plot=1/tree=4000/event=3676，10 表 missing/changed=0，源 SHA-256 不变；非空 runtime/遥测/复核迁移、重跑不覆盖由集成测试通过。
- **Description**:
  - 将 `scene` 中的 SQLite 访问隔离到明确命名的旧库迁移读取器；仅迁移命令可以导入 `sqlite3`。
  - 提供 `python run.py platform.migrate_mysql --sqlite ... --runtime-dir ... --report ...`（参数名可等价调整），按外键顺序迁移核心 10 表，以及设备、遥测、任务、航线和事件复核。
  - 保留 ID、时间、设备 Token 哈希、航点 JSON、复核备注等；通过稳定唯一键和不覆盖已有业务修改的方式支持安全重跑。
  - 生成逐表计数、主键差异、关键字段抽样/哈希、源文件 sha256 和迁移状态报告；失败返回非零退出码。
- **Acceptance Criteria Addressed**: AC-2, AC-5
- **Test Requirements**:
  - `rule` TR-3.1：用现有 4000 株数据库副本进行迁移，MySQL 中至少 plot=1/tree=4000/event=3676；报告无差异且源 SQLite 哈希不变。
  - `rule` TR-3.2：构造非空设备、任务、航线、复核及多条 JSONL 遥测样例，迁移后关键字段和行数一致；重复执行不产生重复行、不覆盖 MySQL 中的后续备注。
  - `rule` TR-3.3：制造源/目标字段差异时迁移核验失败；目标已有冲突数据时不会静默宣称成功，也不会删除目标数据。

## Task 4: 实现账号、会话、角色、CSRF 与审计
- **Status**: `completed`
- **Priority**: high
- **Depends On**: Task 1
- **Completion Evidence**: HTTP 正反向测试覆盖 401/403/CSRF、管理员用户接口、最后管理员保护；停用与重置密码撤销会话；密码/会话仅哈希保存；登录失败使用 MySQL 命名锁串行计数；审计脱敏。
- **Description**:
  - 提供首个管理员初始化命令（交互式密码或一次性环境变量），使用 PBKDF2/scrypt 等带随机盐的慢哈希；禁止默认弱密码和明文存储。
  - 实现 `/api/auth/login`、`/api/auth/logout`、`/api/auth/me`、`/api/auth/password` 和管理员用户 CRUD/状态接口。
  - 实现数据库会话、HttpOnly Cookie、过期与停用失效、CSRF 双提交令牌、登录失败延迟/基本限流和最后管理员保护。
  - 对登录、用户管理及关键业务写入记录审计；日志脱敏。所有权限在后端统一校验。
- **Acceptance Criteria Addressed**: AC-3, AC-4
- **Test Requirements**:
  - `rule` TR-4.1：匿名、错误密码、无效/过期会话访问受保护 API 返回 401；查看者写接口返回 403；编辑者允许的写接口成功；管理员用户管理成功。
  - `rule` TR-4.2：停用账号、重置密码或退出后旧会话按设计失效；最后一个有效管理员不能被停用/降级；无 CSRF 或错误 CSRF 的浏览器 POST 返回 403。
  - `rule` TR-4.3：数据库只保存密码哈希和会话令牌哈希，审计/控制台不出现明文密码、原始会话令牌或设备 Token；并发登录失败计数不会绕过基本限制。

## Task 5: 将平台业务 API 与设备接入迁移到 MySQL
- **Status**: `completed`
- **Priority**: high
- **Depends On**: Task 4
- **Completion Evidence**: 设备/遥测/任务/航线/复核均走 MySQL；24 路并发上报无丢失，幂等键重放不重复计数；浏览器创建任务并在刷新后存在；历史 SITL 证据保持只读。
- **Description**:
  - 设备登记/列表/详情、HTTP 上报、遥测查询、任务、航线和事件复核全部改走 MySQL repository，移除运行时 JSON/JSONL 写入和读取回退。
  - 保留历史 SITL 设备、内置 square 航线和只读证据的展示方式，但与用户新建数据明确区分。
  - 设备上报继续使用设备 Token；通过事务和原子计数保证遥测插入、设备最后上报时间、计数与 latest 状态一致。
  - 业务写入记录 `created_by/reviewed_by` 和审计；保留原有输入长度、枚举、航点数量与坐标范围校验。
- **Acceptance Criteria Addressed**: AC-1, AC-3, AC-4
- **Test Requirements**:
  - `rule` TR-5.1：编辑者创建设备/任务/航线、复核事件后，API 与 MySQL 均可查到；重启服务后数据仍存在，创建者和审计对象正确。
  - `rule` TR-5.2：错误设备 Token 返回 401，非 HTTP 协议设备返回 409；有效上报返回 202，并发 N 条后 telemetry=N 且 device.telemetry_count=N，最新状态与最后上报时间一致。
  - `rule` TR-5.3：查看者不能调用设备登记、任务/航线创建和事件复核写接口；纯处方试算可按明确权限对登录用户开放且不产生已执行记录。

## Task 6: 前端登录、权限状态与用户管理
- **Status**: `completed`
- **Priority**: medium
- **Depends On**: Task 5
- **Completion Evidence**: npm build 成功（1605 模块）；真实浏览器验证管理员建用户、编辑者建任务、查看者只读与 /users 重定向；修复登录请求循环和移动账号入口；采用 03-workbench 的选中联动/状态计数/窄屏表格模式。TR-6.2 自评 4/5，证据 results/mysql_multiuser_browser_check_20261212.json。
- **Description**:
  - 增加登录页、认证上下文、401 自动回登录、当前用户显示、退出和修改密码；统一 `api()` 的凭据与 CSRF 请求头处理。
  - 根据角色禁用/隐藏新建、登记、复核和用户管理入口，同时保留后端 403 的错误提示；管理员增加用户与审计查看界面。
  - 更新侧栏“本地证据模式/演示用户”等过时文案，明确“MySQL 中心库 + 只读历史证据”。
  - 保持现有路由、页面和视觉变量；不引入另一套 UI 框架或大规模重写。
- **Acceptance Criteria Addressed**: AC-3, AC-6, AC-7
- **Test Requirements**:
  - `rule` TR-6.1：`npm run build` 成功，浏览器可完成登录、退出、错误密码提示和修改密码；刷新后会话有效，退出后不能回到已认证数据页。
  - `rubric` TR-6.2：权限与交互完整性；scale 1-5；1=写操作无反馈或页面崩溃；3=主要流程可用但角色状态/错误提示不完整；5=三种角色看到的操作、401/403 反馈、用户管理和表单状态一致且无明显布局破坏；阈值 >=4；证据为浏览器操作记录和截图。

## Task 7: 更新配置、启动、备份和数据口径文档
- **Status**: `completed`
- **Priority**: medium
- **Depends On**: Task 3, Task 5
- **Completion Evidence**: platform/使用说明.md 已覆盖授权、环境变量、建管理员、迁移、启动、角色、备份恢复、局域网和测试；Schema 增加 MySQL 5A；README/启动脚本/设置与果园文案同步。TR-7.1 自评 4/5；干净环境完整恢复演练仍需正式管理员凭据，未宣称正式库完成。
- **Description**:
  - 增加不含真实密码的环境变量示例和启动脚本支持；`启动平台.cmd` 从本机环境读取数据库配置，不把密码写死。
  - 更新 `platform/使用说明.md`、`源码/README.md`、数据模型 Schema 的存储说明、设置页文案和必要的 `PROJECT_MEMORY.md`。
  - 写明建库/最小权限授权、首个管理员、迁移、重复执行、测试、备份/恢复和局域网显式开启方式；保留正式 Word 不修改的说明。
  - 提供 `mysqldump` 逻辑备份命令和恢复校验，强调证据大文件另行备份及备份保密。
- **Acceptance Criteria Addressed**: AC-6
- **Test Requirements**:
  - `rubric` TR-7.1：交接可执行性；scale 1-5；1=无配置/迁移说明；3=有部分命令但缺少授权、备份或故障排查；5=新维护者可按步骤完成配置、初始化、迁移、启动、备份恢复和测试，示例无真实凭据且错误处理清晰；阈值 >=4；证据为按文档在干净环境变量下演练的记录。

## Task 8: 全量回归、真实 MySQL 验收与独立复核
- **Status**: `completed`
- **Priority**: high
- **Depends On**: Task 2, Task 3, Task 5, Task 6, Task 7
- **Completion Evidence**: 2026-12-12 16:33 最终报告：171 项离线测试通过（4 项旧 SQLite 用例 skip，已由 MySQL 场景测试替代），8/8 真实 MySQL 集成测试通过，overall_offline=PASS。R4 发现的主键假阴性已修复并回归；R5 全新上下文独立复核 Result=pass，CP-R1～R4 pass，CP-U1=4/5、CP-U2=4/5，无 actionable finding。正式库迁移/备份恢复仍因缺少管理员授权在 formal_db_blocked.md 保持 blocked，不计为已完成。
- **Description**:
  - 运行全量离线测试、真实 MySQL 集成测试、迁移核验、前端生产构建和浏览器端到端检查；保存不含密码的机器可读报告。
  - 核对运行代码中的 SQLite/JSON 写入已清除，旧文件哈希未变，历史证据和 4000 株结果未被误改。
  - 由独立上下文按 spec 逐项复核；修复 actionable finding 后重新复核。若缺少 MySQL 管理员凭据或目标库授权，将对应实际迁移标为 blocked，不冒充完成。
- **Acceptance Criteria Addressed**: AC-1, AC-2, AC-3, AC-4, AC-5, AC-6, AC-7, AC-8
- **Test Requirements**:
  - `rule` TR-8.1：所有可执行测试通过且无未说明跳过；真实 MySQL 8.0 集成证据覆盖认证、权限、迁移、并发、外键和重启持久化。
  - `rule` TR-8.2：现有 v1 事件与历史结果哈希不变，其他地块数据在场景重建前后保持不变；报告明确哪些是测试库证据、哪些是正式库迁移状态。
  - `rubric` TR-8.3：最终交付一致性；scale 1-5；1=文档/报告与实际数据源矛盾；3=主要功能可用但有明显口径或交接缺口；5=代码、数据库实际状态、报告、README 和界面口径一致，限制明确；阈值 >=4；证据为独立 Review 报告。

## Issue I-R1-1: 直接启动缺少项目依赖引导
- **Status**: `completed`
- **Completion Evidence**: server.py 在 MySQL 导入前加载 run.py/.pydeps；从 platform 目录直接 `python server.py --help` 退出码 0，启动 cmd 不再要求 PYTHONPATH。
- **Priority**: high
- **Depends On**: None
- **Discovered By**: Review R1
- **Description**: 从 `源码/platform` 直接运行 `python server.py` 时找不到 `.pydeps` 中的 PyMySQL 和源码根的 `webplatform`；启动 cmd 与文档命令会失败。
- **Acceptance Criteria Addressed**: AC-1, AC-6
- **Test Requirements**:
  - `rule` TR-I-R1-1.1：在 `源码/platform` 使用指定 Python 直接运行 `server.py --help` 成功；启动脚本与文档命令一致，不需要手工设置 PYTHONPATH。

## Issue I-R1-2: runtime 迁移缺少完整性核验
- **Status**: `completed`
- **Completion Evidence**: 五类 runtime 记录均登记 expected 并按 source_key 比较关键字段；缺 ID/非对象直接失败；非空样例和坏夹具测试通过；4000 株复跑 runtime differences=0。
- **Priority**: high
- **Depends On**: Task 3
- **Discovered By**: Review R1
- **Description**: 无 id 的设备等记录被静默跳过，runtime 没有源/目标主键和关键字段比较，却无条件 passed。
- **Acceptance Criteria Addressed**: AC-2
- **Test Requirements**:
  - `rule` TR-I-R1-2.1：非空设备/遥测/复核/任务/航线均输出 source/target/missing/changed；缺少必需 id 或字段差异时迁移失败且报告非 passed；合法样例重跑幂等。

## Issue I-R1-3: 登录失败限流检查与写入存在并发窗口
- **Status**: `completed`
- **Completion Evidence**: 检查、scrypt 校验、成功/失败计数与审计在同一 GET_LOCK 临界区；16 个并发错误请求实测前 8 个 401、后 8 个 429。
- **Priority**: high
- **Depends On**: Task 4
- **Discovered By**: Review R1
- **Description**: 命名锁只保护 SELECT，释放后才验证密码并插入失败记录，并发请求可能同时读到低于阈值的计数。
- **Acceptance Criteria Addressed**: AC-3
- **Test Requirements**:
  - `rule` TR-I-R1-3.1：并发错误登录达到阈值后出现 429 或等效拒绝；检查、计数写入和释放锁在同一临界区，成功登录不被错误计数误伤。

## Issue I-R1-4: Schema 检查未核对关键约束
- **Status**: `completed`
- **Completion Evidence**: verify_core_database 对照 16 个 FK 和 8 组关键唯一键，缺失时 ok=false；真实测试库报告 missing=[]、FK=16。
- **Priority**: high
- **Depends On**: Task 1
- **Discovered By**: Review R1
- **Description**: `verify_core_database` 只看表数/引擎/collation，缺少外键和唯一索引时仍可能 ok=true。
- **Acceptance Criteria Addressed**: AC-1, AC-8
- **Test Requirements**:
  - `rule` TR-I-R1-4.1：对照 Schema 检查全部 16 个外键及关键唯一键；缺失任一项时 ok=false 且列出缺失，初始化幂等不删除已有行。

## Issue I-R1-5: 首次 DDL 与运行 DML 权限文档冲突
- **Status**: `completed`
- **Completion Evidence**: 文档改为管理员 DDL 建表后切 mango_app；启动 cmd 不再隐式 --init-db；隔离账号实测 DML 时 CREATE denied、授权后成功、回收 DDL 后 check-db 可读。
- **Priority**: high
- **Depends On**: Task 7
- **Discovered By**: Review R1
- **Description**: 文档授予 mango_app 仅 DML，却要求直接用它执行 init-db；启动参数 --init-db 也可能在运行账号下失败。
- **Acceptance Criteria Addressed**: AC-6
- **Test Requirements**:
  - `rule` TR-I-R1-5.1：文档明确管理员 DDL 初始化与应用 DML 启动两套连接；启动默认不隐式 DDL，权限不足时错误提示可执行；在隔离环境按步骤完成演练。

## Issue I-R1-6: is_active 字符串可能被错误转为启用
- **Status**: `completed`
- **Completion Evidence**: 仅接受 bool 或 0/1；字符串 "false" 经真实 HTTP 管理员接口返回 400，单元测试同步覆盖。
- **Priority**: medium
- **Depends On**: Task 4
- **Discovered By**: Review R1
- **Description**: `bool("false")` 为 true，管理员 API 若传字符串 false 会与预期相反。
- **Acceptance Criteria Addressed**: AC-3
- **Test Requirements**:
  - `rule` TR-I-R1-6.1：严格接受 JSON 布尔值或 0/1；字符串 "false" 返回 400，不改变账号状态。

## Issue I-R1-7: 未知用户登录与退出审计不完整
- **Status**: `completed`
- **Completion Evidence**: 未知用户失败写 AUTH_LOGIN/FAILED（仅用户名/IP），成功退出写 AUTH_LOGOUT；审计 sanitize 保持密码和令牌脱敏。
- **Priority**: low
- **Depends On**: Task 4
- **Discovered By**: Review R1
- **Description**: 未知用户名失败仅写 login_attempt，不写 audit_log；退出没有 AUTH_LOGOUT。
- **Acceptance Criteria Addressed**: AC-3
- **Test Requirements**:
  - `rule` TR-I-R1-7.1：未知用户失败与成功退出均产生不泄露密码/令牌的审计记录，登录限流仍有效。

## Issue I-R1-8: 补齐重启持久化、历史哈希和独立浏览器证据
- **Status**: `completed`
- **Completion Evidence**: HTTP 测试真实关闭/重启服务后任务、设备、复核仍在且 created_by/reviewed_by 正确；30 组事件/3676 条校验通过，4000 株 197 资产哈希通过；独立浏览器复验 PASS（排序、保护盖、只读、会话、无请求循环、控制台无错误）。地块隔离由 SceneMySQLTests 覆盖；其他用户/设备/任务表无删除路径。
- **Priority**: high
- **Depends On**: Task 5, Task 8
- **Discovered By**: Review R1
- **Description**: R1 认为 AC-4/AC-5/AC-7 证据不足；需要实际重启 API 后查询、双用户归属、其他核心表不变、历史文件哈希及独立 UI 复验。
- **Acceptance Criteria Addressed**: AC-4, AC-5, AC-7
- **Test Requirements**:
  - `rule` TR-I-R1-8.1：重启 API 后任务/复核/设备仍存在，created_by/reviewed_by 正确；场景重建前后其他地块及用户/设备/任务表不变，v1 事件与历史结果 SHA-256 不变。
  - `rubric` TR-I-R1-8.2：独立浏览器复验登录/三种角色/用户管理/移动端；scale 1-5，阈值 >=4。

## Issue I-R2-1: 迁移重跑核验空转及复核复活/失败续跑缺陷
- **Status**: `completed`
- **Priority**: high
- **Depends On**: Issue I-R1-2
- **Discovered By**: Review R2
- **Completion Evidence**: 重跑始终登记 expected 并比较身份字段；已重开/删除复核不复活；RUNNING 指纹支持失败续跑；测试断言 source=1 且删除后第三次迁移仍为 0；首轮 4000 株报告 source=target=4000/3676、missing/changed=0。
- **Test Requirements**:
  - `rule` TR-I-R2-1.1：重跑报告不得 source=0；业务备注不被覆盖；用户删除的复核不复活；失败后续跑不被首次冲突拒绝。

## Issue I-R2-2: DML 账号迁移/场景入口隐式 DDL
- **Status**: `completed`
- **Priority**: high
- **Depends On**: Issue I-R1-5
- **Discovered By**: Review R2
- **Completion Evidence**: migrate/build/init_db 默认 create_schema=False 并校验约束，仅显式 --init-schema 执行 DDL；隔离 mango_dml 无 CREATE/INDEX/REFERENCES，runtime 迁移与 12 株场景生成均退出 0；文档同步。
- **Test Requirements**:
  - `rule` TR-I-R2-2.1：仅 DML 账号可在已初始化库执行迁移与场景写入，无 CREATE denied；未初始化库给出明确管理员初始化提示。

## Issue I-R2-3: 唯一键核验漏项与负向测试
- **Status**: `completed`
- **Priority**: medium
- **Depends On**: Issue I-R1-4
- **Discovered By**: Review R2
- **Completion Evidence**: REQUIRED_UNIQUE_KEYS 改为每表多组列，补入 event_review(source_key)；完整库检查通过。R3 已在真实 MySQL 删除 `event_review(source_key)` 索引并断言 `ok=false`，恢复后复检通过；同时补齐 21 组主键检查及 `event` 删主键负向测试。
- **Test Requirements**:
  - `rule` TR-I-R2-3.1：缺失 event_review source_key 唯一索引时 ok=false；清单覆盖 Schema 全部关键唯一键。

## Issue I-R2-4: 本地凭据忽略与启动模板提示错误
- **Status**: `completed`
- **Priority**: medium
- **Depends On**: None
- **Discovered By**: Review R2
- **Completion Evidence**: .gitignore 增加 mysql.env.local.cmd；启动提示改为 mysql.env.local.cmd.example。
- **Test Requirements**:
  - `rule` TR-I-R2-4.1：本地 cmd 凭据文件被忽略，启动提示指向实际存在的 cmd 示例。

## Issue I-R2-5: DawnUI 分发许可与构建声明
- **Status**: `completed`
- **Priority**: medium
- **Depends On**: Task 6
- **Discovered By**: Review R2
- **Completion Evidence**: 新增 THIRD_PARTY_NOTICES.md，保留 Required Notice、上游许可链接和作者授权记录；Vite 构建复制到 dist；README 与组件头注释指向许可。
- **Test Requirements**:
  - `rule` TR-I-R2-5.1：源码与 dist 均含第三方声明，不公开私信原文。

## Issue I-R2-6: 持久化/并发/首轮迁移证据不足
- **Status**: `completed`
- **Priority**: medium
- **Depends On**: Issue I-R1-8
- **Discovered By**: Review R2
- **Completion Evidence**: 重启后真实事件 API 读回复核备注；并发测试断言 latest.temperature；created_by/reviewed_by 非空；首轮报告 results/mysql_4000_initial_migration_20261212.json 证明 10 表差异 0。R3 后于 2026-12-12 重跑全量 171 项离线测试与 8 项 MySQL 集成测试，均通过，日志和 midterm_offline_status.json 已刷新。
- **Test Requirements**:
  - `rule` TR-I-R2-6.1：上述断言在真实 MySQL 测试中执行通过，报告可独立核对。

## Issue I-R3-1: allow_existing 后新增/回滚复核被误判为用户删除
- **Status**: `completed`
- **Priority**: high
- **Depends On**: Issue I-R2-1
- **Discovered By**: Review R3
- **Completion Evidence**: `migrate_runtime` 为五类 runtime 记录登记 `migration_item`，键含表名命名空间；仅“已登记且目标缺失”允许计入 `deleted_after_migration`，未登记记录必须插入。`verify_runtime` 额外检查 `ledger_missing`，并支持按 `review_key` 识别用户删除后重建的复核。真实 MySQL 用例依次验证删除不复活、用户新备注不覆盖、新增 E2 迁入、业务行/台账回滚后重跑补插、人为漏插且无台账时 `passed=false`。
- **Test Requirements**:
  - `rule` TR-I-R3-1.1：未登记的新复核和失败回滚后的复核不得被跳过；已登记后由用户删除的复核不复活，核验不把二者混为一谈。
  - `rule` TR-I-R3-1.2：台账缺失或目标漏插时核验失败；用户重建同键复核时旧 JSON 不覆盖新内容。

## Issue I-R3-2: 主键核验缺失、负向测试与最终证据过期
- **Status**: `completed`
- **Priority**: high
- **Depends On**: Issue I-R1-4, Issue I-R2-3
- **Discovered By**: Review R3
- **Completion Evidence**: `REQUIRED_PRIMARY_KEYS` 覆盖全部 21 表，`verify_core_database` 输出 `missing_primary_keys` 和要求计数；真实 MySQL 测试删除 `event` 主键及 `event_review(source_key)` 唯一索引，均断言 `ok=false`，随后恢复并复检通过。2026-12-12 16:17 重跑 `scripts/verify_offline.py --skip-smoke --mysql-integration`：171 项离线测试、8 项 MySQL 集成测试通过，`results/mysql_integration_unittest.log`、`results/mysql_integration_status.json` 和 `results/midterm_offline_status.json` 均由该次运行刷新。
- **Test Requirements**:
  - `rule` TR-I-R3-2.1：全部表主键和 Schema 关键唯一键均被核验；删除任一指定约束时返回失败，恢复后通过。
  - `rule` TR-I-R3-2.2：最终测试报告时间晚于修复代码，且日志包含新增负向测试和扩展迁移用例。

## Issue I-R4-1: 同列替代唯一索引掩盖真实主键缺失
- **Status**: `completed`
- **Priority**: high
- **Depends On**: Issue I-R3-2
- **Discovered By**: Review R4
- **Description**:
  - `verify_core_database` 将全部唯一索引混入主键匹配。真实复现：为 `event(plot_id,event_id)` 增加同列普通唯一索引并删除 `PRIMARY` 后，仍返回 `ok=true`、`missing_primary_keys=[]`。正确初始化的库当前无此数据损坏，但主键缺失检查存在假阴性。
- **Acceptance Criteria Addressed**: AC-1, AC-8
- **Test Requirements**:
  - `rule` TR-I-R4-1.1：主键只根据 `INDEX_NAME='PRIMARY'` 且列顺序/集合符合清单判定；同列替代 UK 不能顶替。
  - `rule` TR-I-R4-1.2：真实 MySQL 回归先增加 `uq_event_pk_substitute`、再删除 `event` 真主键，断言 `ok=false` 且列出 `event`；恢复原主键并删除替代索引后 `ok=true`。最终离线/MySQL 报告在最新修复后刷新。
- **Completion Evidence**: `actual_primary` 仅收集 `INDEX_NAME='PRIMARY'`，普通唯一索引只进入 `actual_unique`；扩展后的 `test_schema_required_constraints_detected` 在真实 MySQL 覆盖替代 UK 场景并通过，恢复后 `ok=true`。最终全量报告由 2026-12-12 16:20 后的运行刷新。
