# 统一实验格式（任务配置 + 标准结果集）

本目录定义“芒”飞有序在本地电脑、Google Colab 与阿里云 ECS 之间交换实验数据的统一格式。格式只依赖 JSON 与 UTF-8 文本，校验脚本只依赖 Python 3.9+ 标准库。

## 目录

```text
源码/experiments/
├─ schema/                     JSON Schema（draft 2020-12）
│  ├─ task.schema.json         任务配置 task.json
│  ├─ manifest.schema.json     结果清单 manifest.json
│  ├─ metrics.schema.json      指标 metrics.json
│  ├─ trajectories.schema.json 轨迹 trajectories.json
│  ├─ events.schema.json       事件 events.json
│  └─ checkpoint.schema.json   可选 checkpoint/checkpoint.json
├─ validate_experiment.py      校验脚本（CLI + 可导入函数）
└─ examples/
   ├─ sample_task.json         示例任务
   └─ sample_result/           示例结果（含可选 checkpoint）
```

## 任务配置 `task.json`

必填 8 个字段：`task_id`、`task_type`、`scene_version`、`tree_count`、`uav_count`、`algorithm`、`random_seed`、`execution_mode`。

- `execution_mode` 取值：`realtime_simulation`（实时仿真）/ `historical_replay`（历史回放）/ `offline_experiment`（离线实验）。
- 可选字段：`schema_version`、`created_at`、`notes`、`parameters`。
- 详细类型、枚举与约束见 `schema/task.schema.json`。

## 结果集

结果目录必须包含 `manifest.json`、`metrics.json`、`trajectories.json`、`events.json`、`experiment.log`；可选 `checkpoint/` 目录（内含 `checkpoint.json` + 负载文件）。

- `manifest.json`：`task_id`、`run_id`、`execution_mode`、`is_historical_replay`、`display_label`、`status`、`created_at`、`environment`（`platform`、`python_version`、`device`、`gpu_available`、`degraded_to_cpu`）、`files`（路径、字节数、SHA-256），以及可选 `task_type`、`data_scope`、`result_summary`、`replay_source`、`replay_notice`、`notes`。
- `metrics.json`：`device`、`degraded_to_cpu`、`metrics[]`（`code`、`name`、`value`、`unit`、`scope`，可选 `target`、`pass`、`note`）。`COV/DEP/SEP/DLY/TIM` 与平台 MySQL `metric_result` 表兼容；其他代码保留在结果文件中。
- `trajectories.json`：`coordinate_frame`、`unit`、`trajectories[]`（`uav_id`、`points[]`，点含 `t/x/y/z` 与可选 `yaw/vx/vy/vz/phase`）。非轨迹任务允许空数组并写 `note`。
- `events.json`：`events[]`（`event_id`、`t`、`type` 与可选 `severity/uav_id/x/y/z/message/data`）。
- `experiment.log`：非空 UTF-8 文本日志。
- `checkpoint/checkpoint.json`：`checkpoint_id`、`created_at`、`framework`、`files[]`（相对 checkpoint 目录的路径、字节数、SHA-256）等；`checkpoint/` 不存在时视为未使用可选 checkpoint。

历史回放强制标注：`execution_mode = historical_replay` 时，`manifest.json` 必须设置 `is_historical_replay: true`、`display_label` 含“历史回放”、`replay_notice` 同时说明“非实时”和“只读”，并提供 `replay_source`。校验脚本会拒绝缺失或不一致的标注。

## 校验

在仓库根目录执行：

```bash
# 校验任务 + 结果（退出码 0=PASS，1=校验失败，2=参数/路径错误）
python3 源码/experiments/validate_experiment.py \
  源码/experiments/examples/sample_task.json \
  源码/experiments/examples/sample_result

# 只校验任务配置
python3 源码/experiments/validate_experiment.py --task-only \
  源码/experiments/examples/sample_task.json

# 输出 JSON 报告
python3 源码/experiments/validate_experiment.py TASK_JSON RESULT_DIR \
  --json-report /tmp/validation_report.json
```

校验内容：schema 类型/必填/枚举；`manifest` 与 `task`/`metrics`/`trajectories`/`events` 的 `task_id`、`run_id`、`execution_mode` 一致性；必需文件齐全；`experiment.log` 非空；`manifest.files` 与 checkpoint 文件的字节数和 SHA-256；指标代码唯一；历史回放标注；`result_summary` 计数一致。

单元测试：`python3 -m unittest discover -s 源码/tests -p 'test_experiment_format.py'`（在仓库根目录；或在 `源码/` 下运行 `python3 -m unittest tests.test_experiment_format`）。

## 结果如何导入平台展示

平台（`源码/platform/`）已实现实验导入与只读回放，入口为侧边栏“实验与回放”（`/experiments`）：

1. **实验包布局**：目录或 zip 根目录包含 `task.json` 与结果文件（`manifest.json`、`metrics.json`、`trajectories.json`、`events.json`、`experiment.log`，可选 `checkpoint/`）；也支持 `task.json` + `result/` 子目录。`/evaluation`“对照实验”页签提供跳转入口。
2. **导入方式**：页面填写服务器目录，或上传 `.zip` 压缩包；对应 `POST /api/experiments/import`（JSON `{"source_path": "..."}` 或 `multipart/form-data` 的 `file` 字段），需要编辑成员/管理员权限与 CSRF。
3. **服务端校验与落盘**：复用 `validate_experiment.py` 校验；失败返回具体 `errors` 且不写入归档；通过后归档到 `源码/results/experiments/<task_id>/<run_id>/`，附 `validation_report.json` 与 `import_meta.json`（来源、导入时间、导入用户、清单哈希）。
4. **只读接口**：`GET /api/experiments`、`GET /api/experiments/<task_id>/<run_id>`、`GET /api/experiments/<task_id>/<run_id>/download/<相对路径>`、`GET /api/runtime-mode`。列表展示 `task_id`、`algorithm`、`random_seed`、`scene_version`、`uav_count` 等任务参数、指标、校验状态与来源；详情提供轨迹回放、时间轴、事件标记与日志。
5. **运行模式与历史回放标注**：全站顶部模式栏区分“实时仿真 / 历史回放 / 离线实验”。`execution_mode = historical_replay` 的结果强制显示“历史回放（非实时/只读）”及 `replay_notice` / `replay_source`；计算节点不可达时显示降级说明，不生成假遥测。
6. **MySQL `metric_result`（可选）**：`COV/DEP/SEP/DLY/TIM` 仍保留在 `metrics.json`，页面按“标准指标”标记；当前导入不自动写入 MySQL 表，如需入表可按《低成本混合云部署与弹性算力实施方案.md》§10.2 的参数化 SQL 另行执行。

完整说明、三节点数据交换流程与成本口径见仓库根目录《低成本混合云部署与弹性算力实施方案.md》。
