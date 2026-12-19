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

## 示例结果如何导入平台展示

当前平台尚未实现实验导入 API（本次不改服务器）。推荐流程：

1. **校验**：在本地/Colab 导出后用 `validate_experiment.py` 校验，输出 `validation_report.json`。
2. **归档**：把通过校验的目录放到 `源码/results/experiments/<task_id>/<run_id>/`，作为只读文件证据。
3. **写入 `metric_result`（可选，当前页面尚未读取）**：把 `metrics.json` 中代码为 `COV/DEP/SEP/DLY/TIM` 的指标，按 `项目设计文档/芒飞有序_数据模型Schema.md` 5A 节的 `metric_result(run_id, metric_code, value, target, unit, pass, evidence_path)` 结构写入 MySQL；其余指标保留在 `metrics.json`。
4. **页面展示（后续迭代）**：在 `源码/platform/server.py` 增加只读 `/api/experiments` 并在 `/evaluation` 的“对照实验”页签渲染结果摘要；展示时必须读取 `manifest.display_label` 与 `execution_mode`，历史回放显示“历史回放（非实时/只读）”。

完整说明、三节点数据交换流程与成本口径见仓库根目录《低成本混合云部署与弹性算力实施方案.md》。
