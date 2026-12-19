# S0–S2 性能基线派生说明

- 生成时间：2026-12-19T08:45:03+08:00
- 数据源：`源码/results/midterm_offline_status.json` → `runtime_evidence.benchmark`（该 JSON `generated_at` = `2026-12-13T03:45:47+00:00`）
- 派生文件：`源码/results/sitl_benchmark/summary_table.csv`（3 行：S0、S1、S2）
- 目的：让 `源码/platform/server.py` 的 `load_benchmark()` 直接读取 CSV，评价页/总览页使用 `source=源码/results/sitl_benchmark/summary_table.csv`，不再走 `midterm_offline_status.json` 降级路径。
- 原则：只搬运源 JSON 中已有的字段值；不补任何没有来源的数值。

## 字段映射

| CSV 列 | 源字段（`runtime_evidence.benchmark.<tier>`） | 说明 |
|---|---|---|
| `tier` | 字典键 `S0` / `S1` / `S2` | 场景档位 |
| `status` | `status` | 源值均为 `PASS` |
| `rtf_mean` | `rtf_mean` | S0/S1/S2 均为 `1.0` |
| `rtf_p10` | `rtf_p10` | S0=0.9998、S1=0.9998、S2=0.9997 |
| `rtf_min` | 无 | 源 JSON 未提供，**留空** |
| `duration_s` | `duration_s` | 均为 300.0 |
| `elapsed_s` | `elapsed_s` | 均为 300.0 |
| `measured_samples` | `measured_samples` | 均为 280 |
| `cpu_mean_pct` | 无 | 源 JSON 未提供，**留空**（不采用 README 或记忆值补齐） |
| `mem_peak_mb` | 无 | 源 JSON 未提供，**留空**（不采用 README 或记忆值补齐） |
| `scope` | `scope` | `STATIC_NO_ARM_COMMAND_HEADLESS_SITL; NOT_FLIGHT_OR_FULL_MISSION_PERFORMANCE` |
| `arm_requests_sent_by_driver` | `arm_requests_sent_by_driver` | 均为 `false` |
| `arming_state_evidence` | `arming_state_evidence` | 保留源字符串 |

## 未纳入 CSV 的源字段

- `valid`：布尔校验位，CSV 读取层不使用；源值均为 `true`。
- `summary`：指向本机 Windows 路径 `results\sitl_benchmark\S*_20261211_*_summary.json`，这些文件未随仓库分发，不写入 CSV 以免伪造可访问路径。

## 缺失字段与页面表现

- `rtf_min`、`cpu_mean_pct`、`mem_peak_mb` 在 CSV 中留空，`load_benchmark()` 将空值规范化为 `null`；
- 评价页显示 `—`，资源占用面板显示“资源明细缺失”空态，不编造 CPU/内存数值；
- `rtf_mean` / `rtf_p10` / `duration_s` / `measured_samples` 与 `midterm_offline_status.json` 原值逐项一致。
