# “芒”飞有序 —— 数据模型 Schema

> 版本 1.0 ｜ 2026-11-15 ｜ 依据《芒飞有序_项目申报书.docx》当前版、技术方案 V2.0、项目规划书
> 范围：孪生场景、事件库、航路网、任务集、调度方案、仿真批次与五类指标的全部结构化数据。
> 约定：字段名 `snake_case`；坐标为 UTM 47N（EPSG:32647），单位 m；时间除标注 `_wall` 外均为**仿真时间**（sim time，秒）；枚举值用大写英文。

---

## 1 数据域与数据流

```
公开 DEM/影像/文献参数 ──► 场景域(plot / tree / obstacle / scene)
                                    │
事件库(手工/随机) ──────────────► 事件域(event) ──► 巡检报告(inspection_report)
                                    │
坡度·冠层·障碍物 ──────────────► 航路域(node / edge / route_graph)
                                    │
巡检·飞防·运输需求 ────────────► 任务域(task)
                                    │
                 航路图 + 任务 + 事件 ──► 调度域(schedule / assignment / occupancy / reschedule)
                                    │
                    Gazebo+PX4 SITL/HITL ──► 执行域(run：bag / config / 日志)
                                    │
                        五类指标计算 ──► 评价域(metric_result / report)
                                    └────────────► 指标回流修正航路图与调度参数
```

数据落盘形态（2026-12-12 起）：**MySQL 8.0**（株级属性表、事件表、任务与调度结果、Web 用户/设备/复核/草稿/审计）+ **JSON**（事件归档、航路图、调度方案、指标汇总与只读证据）+ **bag**（位姿/图像/状态）+ **YAML**（参数）。SQLite 仅用于读取旧版场景归档和一次性迁移，不再是运行数据库。

---

## 2 实体关系总览

| 关系 | 基数 | 说明 |
|---|---|---|
| plot → tree | 1 : N | 一个地块含全部单株，株级属性表主键 `tree_id` |
| plot → obstacle | 1 : N | 电杆、拉线、索道、灌溉管等净空障碍 |
| scene → plot | 1 : 1 | 一个场景版本对应一个地块的 world 文件 |
| tree → event | 1 : N | 事件按株锚定，也可只给坐标 |
| event → inspection_report | N : 1 | 一次巡检生成一份报告，汇总本批次事件 |
| route_graph → node | 1 : N | 航路图由航路点与航段构成 |
| route_graph → edge | 1 : N | 航段带容量、最小间隔、高度层 |
| task → assignment | 1 : N | 一个任务可被拆成多段执行（一般不跨机） |
| schedule → assignment | 1 : N | 一个调度方案含全部任务分配 |
| assignment → occupancy | 1 : N | 执行时逐航段登记占用切片 |
| schedule → reschedule | 1 : N | 一次方案可被多次重调度 |
| run → schedule / scene / graph | N : 1 | 一次仿真批次固定一套场景+航路图+方案 |
| run → metric_result | 1 : N | 五类指标逐项落表 |
| run → report | 1 : 1 | 一次批次一份评价报告 |

---

## 3 实体定义

### 3.1 场景域

**plot（地块）**

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| plot_id | TEXT PK | 是 | `P01`、`P02` |
| name | TEXT | 是 | 如“攀西样地 A 块” |
| area_mu | REAL | 是 | 亩，本项目 ≥100 |
| dem_source | TEXT | 是 | `Copernicus GLO-30` / `SRTM 1arc` 等 |
| lon / lat | REAL | 是 | 中心点经纬度（WGS84） |
| slope_mean_deg / slope_max_deg | REAL | 是 | 由 DEM 计算，样地 15~35° |
| row_spacing_m / tree_spacing_m | REAL | 是 | 3×4 m 或 4×5 m |
| tree_count | INTEGER | 是 | 约 4000 株/100 亩量级 |
| block_size | INTEGER | 是 | 视觉合并块边长，固定 8（8×8 株/块） |

**tree（单株，株级属性表核心）**

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| tree_id | TEXT PK | 是 | 规则 `R{行号}-T{株号}`，如 `R12-T07`；**单株唯一、可单独寻址** |
| plot_id | TEXT FK | 是 | 所属地块 |
| row_no / col_no | INTEGER | 是 | 行、株序号 |
| x / y / z | REAL | 是 | UTM 47N 平面坐标与高程（AMSL） |
| height_m | REAL | 是 | 树高 3~4 m |
| crown_diam_m | REAL | 是 | 冠幅 |
| crown_volume_m3 | REAL | 否 | 凸包/体素法反演值，误差 ≤15% |
| canopy_density | REAL | 否 | 0~1，用于雾滴拦截 |
| health_class | INTEGER | 是 | 0 健康 / 1 轻度 / 2 中度 / 3 重度 |
| block_id | TEXT | 是 | `B{行块}-{列块}`，对应 8×8 合并网格 |
| mesh_lod | INTEGER | 是 | 0 低模 / 1 中 / 2 高（近景） |
| updated_at | TEXT | 是 | ISO8601 |

**obstacle（障碍物）**

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| obstacle_id | TEXT PK | 是 | `O-001` |
| plot_id | TEXT FK | 是 | |
| type | TEXT | 是 | `POLE` 电杆 / `GUY` 拉线 / `CABLEWAY` 索道 / `PIPE` 水管 / `TREE_LINE` 行道树 |
| x / y / z_top | REAL | 是 | 底部坐标与顶高 |
| radius_m | REAL | 是 | 水平影响半径 |
| clearance_m | REAL | 是 | 要求净空（与航段安全距离联动） |
| source | TEXT | 是 | `IMAGE` 影像判读 / `MANUAL` 人工标注 / `LITERATURE` |

**scene（场景版本）**

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| scene_id | TEXT PK | 是 | `SCN-20270110-01` |
| plot_id | TEXT FK | 是 | |
| world_file | TEXT | 是 | `.sdf`/`.world` 路径 |
| block_count / entity_count | INTEGER | 是 | 实体数控制在 60~80 块 |
| asset_hash | TEXT | 是 | 资产包 sha256，保证可复现 |
| load_time_s | REAL | 是 | 冷启动 ≤60 s |
| created_at | TEXT | 是 | |

### 3.2 事件域

**event（事件库，附录 A 的落库形态）**

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| event_id | TEXT PK | 是 | `EV-{yyyymmdd}-{序号}` |
| plot_id | TEXT FK | 是 | |
| tree_id | TEXT FK | 否 | 可为空（只给坐标的异物/火点） |
| x / y / z | REAL | 是 | 事件位置 |
| category | TEXT | 是 | `PEST` 虫害 / `DISEASE` 病害 / `GROWTH` 长势 / `FOREIGN` 异物 / `FIRE` 火点 / `OBSTACLE` 障碍 / `SHORT_SUPPLY` 缺药 |
| severity | INTEGER | 是 | 1~5 |
| truth_label | TEXT | 是 | `REAL` 真事件 / `DECOY` 诱饵（反光膜、挂果袋、枯叶、水渍、地膜） |
| evidence_img | TEXT | 否 | 实拍证据图相对路径；报告中须标“实物参考图” |
| trigger_radius_m | REAL | 是 | 触发半径 |
| trigger_window | TEXT | 是 | 触发时间窗（ISO 区间或仿真秒区间） |
| disposal | TEXT | 是 | `CONFIRMED` 确证 / `SUSPECTED` 疑似 / `UNKNOWN` 未知 |
| action | TEXT | 是 | `SPRAY_UP` 增量 / `STOP` 停喷 / `RECHECK` 标记复核 / `NONE` |
| status | TEXT | 是 | `PENDING` → `TRIGGERED` → `DISPOSED` → `ARCHIVED` |
| seed / lib_version | INTEGER / TEXT | 是 | 随机种子与事件库版本，复现三件套之一 |

**inspection_report（巡检报告，异步通道）**

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| report_id | TEXT PK | 是 | `RPT-{run_id}` |
| run_id | TEXT FK | 是 | 关联仿真批次 |
| event_count / confirmed_count | INTEGER | 是 | 命中与确证数 |
| coverage_grid | TEXT | 是 | 覆盖栅格文件路径（0.5~1 m） |
| latency_s | REAL | 是 | 报告生成时延，目标 ≤10 min |
| generated_at | TEXT | 是 | |

### 3.3 航路域

**node（航路点）**

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| node_id | TEXT PK | 是 | `ND-001` |
| plot_id | TEXT FK | 是 | |
| type | TEXT | 是 | `TAKEOFF` 起降 / `RELOAD` 换药 / `PICKUP` 装卸 / `HOVER` 避让等待 |
| x / y | REAL | 是 | 平面坐标 |
| z_agl_m | REAL | 是 | 离地高度 |
| layer | TEXT | 是 | `WORK` 作业层（冠层顶 +2~4 m）/ `TRANSIT` 过境层（10~14 m）/ `WAIT` 等待层（≈16 m） |
| capacity | INTEGER | 是 | 可同时停靠架数（起降点 1） |
| service_time_s | REAL | 是 | 换药/装卸/起降耗时 |

**edge（航段）**

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| edge_id | TEXT PK | 是 | `EG-0001` |
| graph_id | TEXT FK | 是 | 所属航路图 |
| from_node / to_node | TEXT FK | 是 | |
| length_m / heading_deg | REAL | 是 | |
| layer | TEXT | 是 | 同 node.layer |
| direction | TEXT | 是 | `ONEWAY` 单向（过境层环线）/ `BIDIR` 双向 |
| capacity | INTEGER | 是 | **同时在途 1 架** |
| min_interval_s | REAL | 是 | **5 s** |
| alt_min_m / alt_max_m | REAL | 是 | 该航段允许的高度带（AGL） |
| geometry | TEXT | 否 | 折线 JSON（拐点坐标） |
| status | TEXT | 是 | `OPEN` / `CLOSED`（禁飞、施工） |

**route_graph（航路图版本）**

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| graph_id | TEXT PK | 是 | `RG-20270301-01` |
| plot_id | TEXT FK | 是 | |
| node_count / edge_count | INTEGER | 是 | 节点 ≤30 个 |
| layer_def | TEXT | 是 | 三层高度定义（JSON） |
| checksum | TEXT | 是 | 图文件哈希，保证调度结果可复算 |
| created_at | TEXT | 是 | |

### 3.4 任务域

**task（任务）**

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| task_id | TEXT PK | 是 | `TK-INS-001` / `TK-SPR-007` / `TK-TRA-003` |
| type | TEXT | 是 | `INSPECTION` 巡检 / `SPRAY` 飞防 / `TRANSPORT` 运输 |
| plot_id | TEXT FK | 是 | |
| target_ref | TEXT | 是 | 巡检=地块块号；飞防=株簇/株列表；运输=`from_node→to_node` |
| window_start / window_end | REAL | 是 | 时间窗（仿真秒） |
| priority | INTEGER | 是 | 1 最高（火点、缺药）~5 |
| demand_battery_pct | REAL | 是 | 预计耗电 |
| demand_payload_l | REAL | 是 | 药量/载物（升或 kg，按 type 解释） |
| service_time_s | REAL | 是 | 作业时长 |
| required_layer | TEXT | 是 | 主要作业高度层 |
| status | TEXT | 是 | `NEW` / `ASSIGNED` / `DONE` / `ABORTED` |

### 3.5 调度域

**schedule（调度方案）**

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| schedule_id | TEXT PK | 是 | `SCH-20270401-01` |
| graph_id | TEXT FK | 是 | 本方案所用航路图 |
| solver | TEXT | 是 | `GA` 改进遗传 / `CPSAT` / `RULE` 规则修补 |
| seed | INTEGER | 是 | 求解随机种子 |
| objective | TEXT | 是 | 加权完成时间 + 任务时延（JSON 权重） |
| makespan_s / total_delay_s | REAL | 是 | 方案级结果 |
| status | TEXT | 是 | `DRAFT` / `FEASIBLE` / `EXECUTED` / `ABORTED` |
| created_at | TEXT | 是 | |

**assignment（任务分配）**

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| schedule_id | TEXT FK | 是 | 联合主键 |
| task_id | TEXT FK | 是 | 联合主键 |
| uav_id | TEXT | 是 | `UAV-1..3` |
| seq | INTEGER | 是 | 该机执行序号 |
| planned_start / planned_end | REAL | 是 | 仿真秒 |
| route_edges | TEXT | 是 | 航段序列（JSON 数组） |
| status | TEXT | 是 | `PLANNED` / `EXECUTING` / `DONE` / `ABORTED` |

**occupancy（航段占用切片）**

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| schedule_id | TEXT FK | 是 | |
| edge_id | TEXT FK | 是 | |
| slice_index | INTEGER | 是 | 5 s 切片编号 |
| t_start / t_end | REAL | 是 | 切片起止（仿真秒） |
| uav_id | TEXT | 是 | |
| 约束 | — | — | 同一 `edge_id + slice_index` 至多 1 架；相邻占用间隔 ≥ `min_interval_s` |

**reschedule（重调度记录）**

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| reschedule_id | TEXT PK | 是 | `RS-{schedule_id}-{n}` |
| schedule_id | TEXT FK | 是 | 触发的原方案 |
| trigger | TEXT | 是 | `FIRE` / `SHORT_SUPPLY` / `TIMEOUT` / `LOW_BATTERY` |
| t_trigger | REAL | 是 | 触发时刻 |
| affected_tasks | TEXT | 是 | 受影响任务列表（JSON） |
| response_s | REAL | 是 | 重调度响应，目标**分钟级**（仿真时间） |
| diff_summary | TEXT | 是 | 前后方案差异（改派/换层/绕行条数） |

### 3.6 执行域

**run（仿真批次）**

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| run_id | TEXT PK | 是 | `RUN-20270510-01`，bag 命名同源 |
| scene_id / graph_id / schedule_id | TEXT FK | 是 | 固定三件套 |
| baseline | TEXT | 是 | `MANUAL` 人工排班 / `FIXED_ALT` 单机定高 / `OURS` 本方案 |
| event_lib / seed / config_path | TEXT | 是 | 复现三件套：事件库 JSON、种子、参数 YAML |
| rtf_mean | REAL | 是 | 平均实时率，目标 ≥0.9 |
| wall_time_s | REAL | 是 | 实际耗时 |
| bag_path | TEXT | 是 | `yyMMdd_任务_航线版本_run编号` |
| status | TEXT | 是 | `RUNNING` / `DONE` / `FAILED` |

### 3.7 评价域

**metric_result（指标结果）**

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| run_id | TEXT FK | 是 | 联合主键 |
| metric_code | TEXT | 是 | 联合主键，见 §4.3 |
| value / target / unit | REAL / REAL / TEXT | 是 | 实测值、目标值、单位 |
| pass | INTEGER | 是 | 0/1 |
| evidence_path | TEXT | 否 | 图表或统计脚本输出路径 |

**report（评价报告）**

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| report_id | TEXT PK | 是 | `REP-{run_id}` |
| run_id | TEXT FK | 是 | |
| metric_summary | TEXT | 是 | 五类指标汇总 JSON |
| figures | TEXT | 是 | 图集路径列表（Rerun 出图） |
| generated_at | TEXT | 是 | |

---

## 4 枚举与编码规则

### 4.1 ID 编码

| 实体 | 规则 | 示例 |
|---|---|---|
| 地块 | `P{两位}` | `P01` |
| 单株 | `R{行}-T{株}` | `R12-T07` |
| 视觉块 | `B{行块}-{列块}` | `B02-03` |
| 障碍物 | `O-{三位}` | `O-014` |
| 事件 | `EV-{yyyymmdd}-{四位}` | `EV-20270315-0007` |
| 航路点 | `ND-{三位}` | `ND-006` |
| 航段 | `EG-{四位}` | `EG-0023` |
| 任务 | `TK-{INS/SPR/TRA}-{三位}` | `TK-SPR-007` |
| 方案 | `SCH-{yyyymmdd}-{两位}` | `SCH-20270401-01` |
| 批次 | `RUN-{yyyymmdd}-{两位}` | `RUN-20270510-01` |

### 4.2 关键枚举

| 枚举 | 取值 |
|---|---|
| 任务类型 | `INSPECTION` / `SPRAY` / `TRANSPORT` |
| 高度层 | `WORK`（冠层顶 +2~4 m）/ `TRANSIT`（10~14 m）/ `WAIT`（≈16 m） |
| 事件处置 | `CONFIRMED` / `SUSPECTED` / `UNKNOWN` |
| 事件真伪 | `REAL` / `DECOY` |
| 对照组 | `MANUAL` / `FIXED_ALT` / `OURS` |
| 在环层级 | `SITL`（主线）/ `HITL`（本期）/ `REAL`（不做） |

### 4.3 五类指标代码

| 代码 | 指标 | 目标值 |
|---|---|---|
| `COV` | 覆盖（覆盖率增益） | 相对定高基线 ≥10% |
| `DEP` | 沉积（株级着药率 / 漏喷 / 重喷） | ≥90% / ≤5% / ≤5% |
| `SEP` | 最小间隔（机间距离、冲突次数） | ≥5 m / 0 次 |
| `DLY` | 任务时延（平均时延、完成率） | ≤5 min / ≥95% |
| `TIM` | 作业时间（单架次/全园） | 相对定高基线缩短 ≥15% |

---

## 5 旧版 SQLite 建表（仅用于历史归档读取与迁移）

> 2026-12-12 起运行库使用第 5A 节 MySQL DDL。以下块保留旧版字段设计，不再用于初始化新场景。

```sql
PRAGMA foreign_keys = ON;

CREATE TABLE plot (
  plot_id       TEXT PRIMARY KEY,
  name          TEXT NOT NULL,
  area_mu       REAL NOT NULL CHECK (area_mu >= 100),
  dem_source    TEXT NOT NULL,
  lon REAL, lat REAL,
  slope_mean_deg REAL, slope_max_deg REAL,
  row_spacing_m REAL, tree_spacing_m REAL,
  tree_count    INTEGER,
  block_size    INTEGER NOT NULL DEFAULT 8
);

CREATE TABLE tree (
  tree_id       TEXT PRIMARY KEY,
  plot_id       TEXT NOT NULL REFERENCES plot(plot_id),
  row_no        INTEGER NOT NULL,
  col_no        INTEGER NOT NULL,
  x REAL NOT NULL, y REAL NOT NULL, z REAL NOT NULL,
  height_m      REAL NOT NULL,
  crown_diam_m  REAL,
  crown_volume_m3 REAL,
  canopy_density REAL CHECK (canopy_density BETWEEN 0 AND 1),
  health_class  INTEGER NOT NULL CHECK (health_class BETWEEN 0 AND 3),
  block_id      TEXT NOT NULL,
  mesh_lod      INTEGER NOT NULL DEFAULT 0,
  updated_at    TEXT NOT NULL
);
CREATE INDEX idx_tree_plot_block ON tree(plot_id, block_id);

CREATE TABLE obstacle (
  obstacle_id TEXT PRIMARY KEY,
  plot_id     TEXT NOT NULL REFERENCES plot(plot_id),
  type        TEXT NOT NULL CHECK (type IN ('POLE','GUY','CABLEWAY','PIPE','TREE_LINE')),
  x REAL, y REAL, z_top REAL,
  radius_m    REAL,
  clearance_m REAL,
  source      TEXT CHECK (source IN ('IMAGE','MANUAL','LITERATURE'))
);

CREATE TABLE event (
  event_id      TEXT PRIMARY KEY,
  plot_id       TEXT NOT NULL REFERENCES plot(plot_id),
  tree_id       TEXT REFERENCES tree(tree_id),
  x REAL, y REAL, z REAL,
  category      TEXT NOT NULL CHECK (category IN ('PEST','DISEASE','GROWTH','FOREIGN','FIRE','OBSTACLE','SHORT_SUPPLY')),
  severity      INTEGER CHECK (severity BETWEEN 1 AND 5),
  truth_label   TEXT NOT NULL CHECK (truth_label IN ('REAL','DECOY')),
  evidence_img  TEXT,
  trigger_radius_m REAL,
  trigger_window   TEXT,
  disposal      TEXT CHECK (disposal IN ('CONFIRMED','SUSPECTED','UNKNOWN')),
  action        TEXT CHECK (action IN ('SPRAY_UP','STOP','RECHECK','NONE')),
  status        TEXT NOT NULL DEFAULT 'PENDING',
  seed          INTEGER,
  lib_version   TEXT
);
CREATE INDEX idx_event_plot_status ON event(plot_id, status);

CREATE TABLE node (
  node_id   TEXT PRIMARY KEY,
  plot_id   TEXT NOT NULL REFERENCES plot(plot_id),
  type      TEXT NOT NULL CHECK (type IN ('TAKEOFF','RELOAD','PICKUP','HOVER')),
  x REAL, y REAL, z_agl_m REAL,
  layer     TEXT CHECK (layer IN ('WORK','TRANSIT','WAIT')),
  capacity  INTEGER NOT NULL DEFAULT 1,
  service_time_s REAL
);

CREATE TABLE edge (
  edge_id    TEXT PRIMARY KEY,
  graph_id   TEXT NOT NULL,
  from_node  TEXT NOT NULL REFERENCES node(node_id),
  to_node    TEXT NOT NULL REFERENCES node(node_id),
  length_m   REAL, heading_deg REAL,
  layer      TEXT CHECK (layer IN ('WORK','TRANSIT','WAIT')),
  direction  TEXT CHECK (direction IN ('ONEWAY','BIDIR')),
  capacity   INTEGER NOT NULL DEFAULT 1,
  min_interval_s REAL NOT NULL DEFAULT 5,
  alt_min_m  REAL, alt_max_m REAL,
  geometry   TEXT,
  status     TEXT NOT NULL DEFAULT 'OPEN'
);
CREATE INDEX idx_edge_graph ON edge(graph_id);

CREATE TABLE task (
  task_id   TEXT PRIMARY KEY,
  type      TEXT NOT NULL CHECK (type IN ('INSPECTION','SPRAY','TRANSPORT')),
  plot_id   TEXT NOT NULL REFERENCES plot(plot_id),
  target_ref TEXT NOT NULL,
  window_start REAL, window_end REAL,
  priority  INTEGER CHECK (priority BETWEEN 1 AND 5),
  demand_battery_pct REAL,
  demand_payload_l   REAL,
  service_time_s     REAL,
  required_layer     TEXT,
  status    TEXT NOT NULL DEFAULT 'NEW'
);

CREATE TABLE assignment (
  schedule_id TEXT NOT NULL,
  task_id     TEXT NOT NULL REFERENCES task(task_id),
  uav_id      TEXT NOT NULL,
  seq         INTEGER NOT NULL,
  planned_start REAL, planned_end REAL,
  route_edges TEXT,
  status      TEXT NOT NULL DEFAULT 'PLANNED',
  PRIMARY KEY (schedule_id, task_id)
);

CREATE TABLE occupancy (
  schedule_id TEXT NOT NULL,
  edge_id     TEXT NOT NULL REFERENCES edge(edge_id),
  slice_index INTEGER NOT NULL,
  t_start REAL, t_end REAL,
  uav_id      TEXT NOT NULL,
  PRIMARY KEY (schedule_id, edge_id, slice_index)
);

CREATE TABLE metric_result (
  run_id        TEXT NOT NULL,
  metric_code   TEXT NOT NULL CHECK (metric_code IN ('COV','DEP','SEP','DLY','TIM')),
  value REAL, target REAL, unit TEXT,
  pass          INTEGER CHECK (pass IN (0,1)),
  evidence_path TEXT,
  PRIMARY KEY (run_id, metric_code)
);
```

---

## 5A MySQL 8.0 运行建表（核心 10 表 + 平台表）

> 由 `python run.py webplatform.manage init-db` 幂等执行。字符集统一 `utf8mb4`，
> 存储引擎为 InnoDB。多地块的树、障碍和事件以 `(plot_id, 业务ID)` 复合定位；
> 平台 JSON 文本保留原始业务结构，便于旧数据迁移与前端兼容。

```sql
CREATE TABLE IF NOT EXISTS plot (
  plot_id VARCHAR(64) PRIMARY KEY,
  name VARCHAR(120) NOT NULL,
  area_mu DOUBLE NOT NULL,
  CONSTRAINT chk_plot_area_mu CHECK (area_mu >= 100),
  dem_source VARCHAR(255) NOT NULL,
  lon DOUBLE NULL, lat DOUBLE NULL,
  slope_mean_deg DOUBLE NULL, slope_max_deg DOUBLE NULL,
  row_spacing_m DOUBLE NULL, tree_spacing_m DOUBLE NULL,
  tree_count INT NULL, block_size INT NOT NULL DEFAULT 8,
  data_origin VARCHAR(64) NULL,
  scene_key VARCHAR(255) NULL,
  updated_at VARCHAR(40) NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS tree (
  plot_id VARCHAR(64) NOT NULL REFERENCES plot(plot_id),
  tree_id VARCHAR(64) NOT NULL,
  row_no INT NOT NULL, col_no INT NOT NULL,
  x DOUBLE NOT NULL, y DOUBLE NOT NULL, z DOUBLE NOT NULL,
  height_m DOUBLE NOT NULL,
  crown_diam_m DOUBLE NULL, crown_volume_m3 DOUBLE NULL,
  canopy_density DOUBLE NULL CHECK (canopy_density BETWEEN 0 AND 1),
  health_class INT NOT NULL CHECK (health_class BETWEEN 0 AND 3),
  block_id VARCHAR(64) NOT NULL,
  mesh_lod INT NOT NULL DEFAULT 0,
  updated_at VARCHAR(40) NOT NULL,
  PRIMARY KEY (plot_id, tree_id),
  INDEX idx_tree_plot_block (plot_id, block_id),
  CONSTRAINT fk_tree_plot FOREIGN KEY (plot_id) REFERENCES plot(plot_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS obstacle (
  plot_id VARCHAR(64) NOT NULL,
  obstacle_id VARCHAR(64) NOT NULL,
  type VARCHAR(32) NOT NULL CHECK (type IN ('POLE','GUY','CABLEWAY','PIPE','TREE_LINE')),
  x DOUBLE NULL, y DOUBLE NULL, z_top DOUBLE NULL,
  radius_m DOUBLE NULL, clearance_m DOUBLE NULL,
  source VARCHAR(32) CHECK (source IN ('IMAGE','MANUAL','LITERATURE')),
  PRIMARY KEY (plot_id, obstacle_id),
  CONSTRAINT fk_obstacle_plot FOREIGN KEY (plot_id) REFERENCES plot(plot_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS event (
  event_id VARCHAR(96) NOT NULL,
  plot_id VARCHAR(64) NOT NULL,
  tree_id VARCHAR(64) NULL,
  x DOUBLE NULL, y DOUBLE NULL, z DOUBLE NULL,
  category VARCHAR(32) NOT NULL CHECK (category IN ('PEST','DISEASE','GROWTH','FOREIGN','FIRE','OBSTACLE','SHORT_SUPPLY')),
  severity INT NULL CHECK (severity BETWEEN 1 AND 5),
  truth_label VARCHAR(16) NOT NULL CHECK (truth_label IN ('REAL','DECOY')),
  evidence_img TEXT NULL,
  trigger_radius_m DOUBLE NULL,
  trigger_window TEXT NULL,
  disposal VARCHAR(16) CHECK (disposal IN ('CONFIRMED','SUSPECTED','UNKNOWN')),
  action VARCHAR(16) CHECK (action IN ('SPRAY_UP','STOP','RECHECK','NONE')),
  status VARCHAR(24) NOT NULL DEFAULT 'PENDING',
  seed BIGINT NULL,
  lib_version VARCHAR(64) NULL,
  source_group VARCHAR(128) NULL,
  PRIMARY KEY (plot_id, event_id),
  INDEX idx_event_plot_status (plot_id, status),
  INDEX idx_event_tree (plot_id, tree_id),
  CONSTRAINT fk_event_plot FOREIGN KEY (plot_id) REFERENCES plot(plot_id),
  CONSTRAINT fk_event_tree FOREIGN KEY (plot_id, tree_id)
    REFERENCES tree(plot_id, tree_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS node (
  node_id VARCHAR(64) PRIMARY KEY,
  plot_id VARCHAR(64) NOT NULL,
  type VARCHAR(24) NOT NULL CHECK (type IN ('TAKEOFF','RELOAD','PICKUP','HOVER')),
  x DOUBLE NULL, y DOUBLE NULL, z_agl_m DOUBLE NULL,
  layer VARCHAR(16) CHECK (layer IN ('WORK','TRANSIT','WAIT')),
  capacity INT NOT NULL DEFAULT 1,
  service_time_s DOUBLE NULL,
  CONSTRAINT fk_node_plot FOREIGN KEY (plot_id) REFERENCES plot(plot_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS edge (
  edge_id VARCHAR(64) PRIMARY KEY,
  graph_id VARCHAR(64) NOT NULL,
  from_node VARCHAR(64) NOT NULL,
  to_node VARCHAR(64) NOT NULL,
  length_m DOUBLE NULL, heading_deg DOUBLE NULL,
  layer VARCHAR(16) CHECK (layer IN ('WORK','TRANSIT','WAIT')),
  direction VARCHAR(16) CHECK (direction IN ('ONEWAY','BIDIR')),
  capacity INT NOT NULL DEFAULT 1,
  min_interval_s DOUBLE NOT NULL DEFAULT 5,
  alt_min_m DOUBLE NULL, alt_max_m DOUBLE NULL,
  geometry LONGTEXT NULL,
  status VARCHAR(24) NOT NULL DEFAULT 'OPEN',
  INDEX idx_edge_graph (graph_id),
  CONSTRAINT fk_edge_from FOREIGN KEY (from_node) REFERENCES node(node_id),
  CONSTRAINT fk_edge_to FOREIGN KEY (to_node) REFERENCES node(node_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS task (
  task_id VARCHAR(64) PRIMARY KEY,
  type VARCHAR(24) NOT NULL CHECK (type IN ('INSPECTION','SPRAY','TRANSPORT')),
  plot_id VARCHAR(64) NOT NULL,
  target_ref VARCHAR(128) NOT NULL,
  window_start DOUBLE NULL, window_end DOUBLE NULL,
  priority INT NULL CHECK (priority BETWEEN 1 AND 5),
  demand_battery_pct DOUBLE NULL,
  demand_payload_l DOUBLE NULL,
  service_time_s DOUBLE NULL,
  required_layer VARCHAR(24) NULL,
  status VARCHAR(24) NOT NULL DEFAULT 'NEW',
  CONSTRAINT fk_task_plot FOREIGN KEY (plot_id) REFERENCES plot(plot_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS assignment (
  schedule_id VARCHAR(64) NOT NULL,
  task_id VARCHAR(64) NOT NULL,
  uav_id VARCHAR(64) NOT NULL,
  seq INT NOT NULL,
  planned_start DOUBLE NULL, planned_end DOUBLE NULL,
  route_edges LONGTEXT NULL,
  status VARCHAR(24) NOT NULL DEFAULT 'PLANNED',
  PRIMARY KEY (schedule_id, task_id),
  CONSTRAINT fk_assignment_task FOREIGN KEY (task_id) REFERENCES task(task_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS occupancy (
  schedule_id VARCHAR(64) NOT NULL,
  edge_id VARCHAR(64) NOT NULL,
  slice_index INT NOT NULL,
  t_start DOUBLE NULL, t_end DOUBLE NULL,
  uav_id VARCHAR(64) NOT NULL,
  PRIMARY KEY (schedule_id, edge_id, slice_index),
  CONSTRAINT fk_occupancy_edge FOREIGN KEY (edge_id) REFERENCES edge(edge_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS metric_result (
  run_id VARCHAR(96) NOT NULL,
  metric_code VARCHAR(16) NOT NULL CHECK (metric_code IN ('COV','DEP','SEP','DLY','TIM')),
  value DOUBLE NULL, target DOUBLE NULL, unit VARCHAR(32) NULL,
  pass TINYINT NULL CHECK (pass IN (0,1)),
  evidence_path TEXT NULL,
  PRIMARY KEY (run_id, metric_code)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS app_user (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
  username VARCHAR(64) NOT NULL UNIQUE,
  display_name VARCHAR(80) NOT NULL,
  role VARCHAR(16) NOT NULL CHECK (role IN ('VIEWER','EDITOR','ADMIN')),
  password_hash VARCHAR(255) NOT NULL,
  is_active TINYINT NOT NULL DEFAULT 1,
  created_at VARCHAR(40) NOT NULL,
  updated_at VARCHAR(40) NOT NULL,
  last_login_at VARCHAR(40) NULL,
  password_changed_at VARCHAR(40) NULL,
  INDEX idx_user_role_active (role, is_active)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS user_session (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
  user_id BIGINT UNSIGNED NOT NULL,
  token_hash CHAR(64) NOT NULL UNIQUE,
  csrf_token VARCHAR(128) NOT NULL,
  created_at VARCHAR(40) NOT NULL,
  expires_at VARCHAR(40) NOT NULL,
  last_seen_at VARCHAR(40) NULL,
  revoked_at VARCHAR(40) NULL,
  ip VARCHAR(64) NULL,
  user_agent VARCHAR(255) NULL,
  INDEX idx_session_user (user_id),
  INDEX idx_session_expiry (expires_at),
  CONSTRAINT fk_session_user FOREIGN KEY (user_id) REFERENCES app_user(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS login_attempt (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
  username VARCHAR(64) NOT NULL,
  ip VARCHAR(64) NOT NULL,
  attempted_at_epoch DOUBLE NOT NULL,
  success TINYINT NOT NULL DEFAULT 0,
  INDEX idx_login_lookup (username, ip, attempted_at_epoch)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS audit_log (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
  at VARCHAR(40) NOT NULL,
  user_id BIGINT UNSIGNED NULL,
  username VARCHAR(64) NULL,
  action VARCHAR(64) NOT NULL,
  object_type VARCHAR(48) NULL,
  object_id VARCHAR(128) NULL,
  result VARCHAR(16) NOT NULL,
  ip VARCHAR(64) NULL,
  detail LONGTEXT NULL,
  INDEX idx_audit_time (id),
  INDEX idx_audit_object (object_type, object_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS device (
  id VARCHAR(64) PRIMARY KEY,
  name VARCHAR(80) NOT NULL,
  dtype VARCHAR(16) NOT NULL,
  model VARCHAR(120) NULL,
  protocol VARCHAR(16) NOT NULL,
  location VARCHAR(160) NULL,
  created_at VARCHAR(40) NOT NULL,
  token_hash CHAR(64) NOT NULL,
  token_prefix VARCHAR(20) NULL,
  last_seen_at VARCHAR(40) NULL,
  telemetry_count BIGINT NOT NULL DEFAULT 0,
  latest_json LONGTEXT NULL,
  ingest_enabled TINYINT NOT NULL DEFAULT 1,
  adapter_status VARCHAR(64) NULL,
  created_by BIGINT UNSIGNED NULL,
  source VARCHAR(24) NOT NULL DEFAULT 'WEB',
  source_key VARCHAR(255) NULL,
  UNIQUE KEY uq_device_source (source, source_key),
  CONSTRAINT fk_device_creator FOREIGN KEY (created_by) REFERENCES app_user(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS telemetry (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
  device_id VARCHAR(64) NOT NULL,
  received_at VARCHAR(40) NOT NULL,
  remote VARCHAR(64) NULL,
  payload_json LONGTEXT NOT NULL,
  source_key VARCHAR(255) NULL,
  UNIQUE KEY uq_telemetry_source (device_id, source_key),
  INDEX idx_telemetry_device_time (device_id, id),
  CONSTRAINT fk_telemetry_device FOREIGN KEY (device_id) REFERENCES device(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS event_review (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
  review_key VARCHAR(160) NOT NULL UNIQUE,
  group_no INT NOT NULL,
  event_id VARCHAR(96) NOT NULL,
  status VARCHAR(24) NOT NULL,
  note TEXT NULL,
  reviewed_at VARCHAR(40) NOT NULL,
  reviewer_name VARCHAR(80) NOT NULL,
  reviewed_by BIGINT UNSIGNED NULL,
  source_key VARCHAR(255) NULL,
  UNIQUE KEY uq_review_source (source_key),
  CONSTRAINT fk_review_user FOREIGN KEY (reviewed_by) REFERENCES app_user(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS mission_draft (
  id VARCHAR(96) PRIMARY KEY,
  name VARCHAR(120) NOT NULL,
  mission_type VARCHAR(32) NULL,
  device_id VARCHAR(64) NULL,
  route_id VARCHAR(96) NULL,
  scheduled_at VARCHAR(64) NULL,
  notes TEXT NULL,
  status VARCHAR(32) NOT NULL DEFAULT 'DRAFT_LOCAL',
  status_label VARCHAR(80) NULL,
  origin VARCHAR(32) NOT NULL DEFAULT 'MYSQL_DRAFT',
  created_at VARCHAR(40) NOT NULL,
  created_by BIGINT UNSIGNED NULL,
  payload_json LONGTEXT NOT NULL,
  source_key VARCHAR(255) NULL,
  UNIQUE KEY uq_mission_source (source_key),
  CONSTRAINT fk_mission_user FOREIGN KEY (created_by) REFERENCES app_user(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS route_draft (
  id VARCHAR(96) PRIMARY KEY,
  name VARCHAR(120) NOT NULL,
  frame VARCHAR(64) NULL,
  altitude_m DOUBLE NULL,
  waypoints_json LONGTEXT NOT NULL,
  notice TEXT NULL,
  editable TINYINT NOT NULL DEFAULT 1,
  dispatch_enabled TINYINT NOT NULL DEFAULT 0,
  created_at VARCHAR(40) NOT NULL,
  created_by BIGINT UNSIGNED NULL,
  source_key VARCHAR(255) NULL,
  UNIQUE KEY uq_route_source (source_key),
  CONSTRAINT fk_route_user FOREIGN KEY (created_by) REFERENCES app_user(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS migration_item (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
  source_kind VARCHAR(32) NOT NULL,
  source_key VARCHAR(255) NOT NULL,
  target_table VARCHAR(64) NOT NULL,
  first_migrated_at VARCHAR(40) NOT NULL,
  last_seen_at VARCHAR(40) NOT NULL,
  UNIQUE KEY uq_migration_item (source_kind, source_key)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;

CREATE TABLE IF NOT EXISTS migration_run (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
  source_kind VARCHAR(32) NOT NULL,
  source_path VARCHAR(512) NOT NULL,
  source_sha256 CHAR(64) NOT NULL,
  status VARCHAR(24) NOT NULL,
  started_at VARCHAR(40) NOT NULL,
  finished_at VARCHAR(40) NULL,
  report_json LONGTEXT NULL,
  UNIQUE KEY uq_migration_source_hash (source_kind, source_sha256)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

---

## 6 JSON 结构

### 6.1 事件库 `events_v{版本}_{种子}.json`

```json
{
  "schema_version": "1.0",
  "lib_version": "v3",
  "seed": 20270315,
  "plot_id": "P01",
  "events": [
    {
      "event_id": "EV-20270315-0007",
      "tree_id": "R12-T07",
      "x": 512345.2, "y": 2934567.8, "z": 1420.5,
      "category": "DISEASE",
      "severity": 3,
      "truth_label": "REAL",
      "evidence_img": "evidence/20270315/R12-T07_pest.jpg",
      "trigger_radius_m": 8.0,
      "trigger_window": "0-3600",
      "disposal": "CONFIRMED",
      "action": "SPRAY_UP",
      "status": "PENDING"
    }
  ]
}
```

### 6.2 航路图 `route_graph_{graph_id}.json`

```json
{
  "schema_version": "1.0",
  "graph_id": "RG-20270301-01",
  "plot_id": "P01",
  "layers": {
    "WORK":    { "alt_agl": "crown+2~4" },
    "TRANSIT": { "alt_agl_min": 10, "alt_agl_max": 14, "direction": "ONEWAY" },
    "WAIT":    { "alt_agl": 16 }
  },
  "nodes": [
    { "node_id": "ND-001", "type": "TAKEOFF", "x": 512300, "y": 2934500, "z_agl_m": 0, "layer": "WORK", "capacity": 1 }
  ],
  "edges": [
    { "edge_id": "EG-0001", "from_node": "ND-001", "to_node": "ND-002", "layer": "TRANSIT",
      "direction": "ONEWAY", "capacity": 1, "min_interval_s": 5, "length_m": 320,
      "alt_min_m": 10, "alt_max_m": 14, "status": "OPEN" }
  ]
}
```

### 6.3 调度方案 `schedule_{schedule_id}.json`

```json
{
  "schema_version": "1.0",
  "schedule_id": "SCH-20270401-01",
  "graph_id": "RG-20270301-01",
  "solver": "GA",
  "seed": 42,
  "objective": { "makespan": 0.5, "delay": 0.5 },
  "makespan_s": 5400,
  "total_delay_s": 120,
  "assignments": [
    {
      "task_id": "TK-SPR-007", "uav_id": "UAV-1", "seq": 1,
      "planned_start": 0, "planned_end": 420,
      "route_edges": ["EG-0001", "EG-0002", "EG-0007"]
    }
  ],
  "occupancy": [
    { "edge_id": "EG-0001", "slice_index": 0, "t_start": 0, "t_end": 5, "uav_id": "UAV-1" }
  ]
}
```

---

## 7 与申报书/技术方案的映射

| 申报书研究内容 | 对应实体 | 技术方案章节 |
|---|---|---|
| （1）孪生场景 | plot / tree / obstacle / scene | §3 场景构建 |
| （2）航路网 | node / edge / route_graph | §6.1 低空航路网建模 |
| （3）多机调度 | task / schedule / assignment / occupancy / reschedule | §6.2、6.3 |
| （4）孪生在环 | run（bag / config） | §4 仿真平台、§4.6 HITL |
| （5）评价与平台 | metric_result / report | §7 评价与验证 |

---

## 8 版本与复现约定

1. **复现三件套**：`events_v{ver}_{seed}.json` + `*.bag` + `config/*.yaml`，缺一不可复算。
2. **哈希锁定**：`scene.asset_hash`、`route_graph.checksum`、事件库版本号，三者任一变化即视为新批次。
3. **时间基准**：所有 `_s` 字段均为仿真秒；实际耗时单列 `wall_time_s`，禁止混用。
4. **扩展规则**：新增字段一律可空并给默认值；枚举新增值需同步本文件 §4.2 与三份文档。
