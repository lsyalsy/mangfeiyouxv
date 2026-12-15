#!/usr/bin/env bash
# 性能基线批跑脚本（阶段一交付物）
#
# 用法：
#   export START_CMD='PX4_GZ_WORLD=mango_orchard make px4_sitl gz_x500'   # {tier} 会被替换
#   export STOP_CMD='pkill -f "px4|gz sim" || true'
#   bash run_baseline.sh
#
# 说明：
# - 默认依次执行 S0/S1/S2；场景组装（株数/相机/风场/事件）在阶段二接入，
#   本脚本负责启停、等待稳定、逐级采集与汇总；START_CMD 里用 {tier} 占位；
# - 每级输出 results/<tier>_<时间>.csv、_summary.json、.log 和 .exit；
# - recorder：0=PASS、1=实测 FAIL、2=INVALID；其他异常退出也按 INVALID 处理；
# - 默认遇到 INVALID 停止后续 tier（保留日志），FAIL 可继续；
#   设置 STOP_ON_INVALID=0 可继续，但最终汇总与绘图会明确列出 INVALID；
# - 结束自动调用 plot_envelope.py 出包络曲线，并传播 0/1/2 判定。

set -uo pipefail

TIERS="${TIERS:-S0 S1 S2}"
DURATION="${DURATION:-300}"
WARMUP="${WARMUP:-20}"
RESULTS="${RESULTS:-results}"
START_CMD="${START_CMD:-}"
STOP_CMD="${STOP_CMD:-}"
STOP_ON_INVALID="${STOP_ON_INVALID:-1}"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if [[ -z "$START_CMD" ]]; then
  cat <<'EOF'
未设置 START_CMD。

示例：
  export START_CMD='PX4_GZ_WORLD=mango_orchard make px4_sitl gz_x500'
  export STOP_CMD='pkill -f "px4|gz sim" || true'
  bash run_baseline.sh

若场景启动需要单独脚本，把 START_CMD 指向它并用 {tier} 传参。
EOF
  exit 2
fi

mkdir -p "$RESULTS"

fail_tiers=""
invalid_tiers=""
run_records=""
stopped_on_invalid=0
continue_on_invalid=0
case "${STOP_ON_INVALID,,}" in
  0|false|no) continue_on_invalid=1 ;;
esac

for tier in $TIERS; do
  stamp="$(date +%Y%m%d_%H%M%S)"
  prefix="$RESULTS/${tier}_${stamp}"
  log_path="${prefix}.log"
  exit_path="${prefix}.exit"

  echo "============================================================"
  echo "[$tier] 启动：$START_CMD"
  start_cmd="${START_CMD//\{tier\}/$tier}"
  bash -c "$start_cmd" &
  launcher_pid=$!

  echo "[$tier] 等待 ${WARMUP}s 稳定..."
  sleep "$WARMUP"

  # tee 保留终端输出和每级日志；PIPESTATUS[0] 取 recorder 而非 tee 的退出码。
  python3 "$SCRIPT_DIR/bench_recorder.py" \
    --tier "$tier" --duration "$DURATION" --warmup 0 \
    --out "$prefix" 2>&1 | tee "$log_path"
  recorder_rc="${PIPESTATUS[0]}"
  printf '%s\n' "$recorder_rc" > "$exit_path"
  summary_path="${prefix}_summary.json"
  summary_status=""
  if [[ -s "$summary_path" ]]; then
    summary_status="$(python3 -c 'import json, sys; print(str(json.load(open(sys.argv[1], encoding="utf-8")).get("status", "")).upper())' \
      "$summary_path" 2>/dev/null || true)"
  fi

  # 0/1 只有在机器可读 summary 证实 PASS/FAIL 时才作为性能结论；
  # 缺 summary、JSON 损坏或状态不一致时按 INVALID，避免“无结果”冒充 FAIL/PASS。
  effective_rc="$recorder_rc"
  if [[ "$recorder_rc" -eq 0 && "$summary_status" != "PASS" ]]; then
    effective_rc=2
    echo "[$tier] recorder 虽返回 0，但 summary 状态为 '${summary_status:-缺失}'，改按 INVALID"
  elif [[ "$recorder_rc" -eq 1 && "$summary_status" != "FAIL" ]]; then
    effective_rc=2
    echo "[$tier] recorder 虽返回 1，但没有实测 FAIL summary（'${summary_status:-缺失}'），改按 INVALID"
  fi
  run_records+=" $tier=$recorder_rc${summary_status:+/$summary_status}"

  case "$effective_rc" in
    0)
      echo "[$tier] recorder PASS(0)，退出码已记录：$exit_path"
      ;;
    1)
      fail_tiers+=" $tier"
      echo "[$tier] recorder 实测 FAIL(1)，保留结果并继续后续 tier"
      ;;
    2)
      invalid_tiers+=" $tier"
      echo "[$tier] recorder INVALID(2)，原始 CSV/日志已保留：$log_path"
      if [[ "$continue_on_invalid" -eq 0 ]]; then
        stopped_on_invalid=1
      fi
      ;;
    *)
      invalid_tiers+=" $tier"
      echo "[$tier] recorder 异常退出($recorder_rc)，按 INVALID 处理"
      if [[ "$continue_on_invalid" -eq 0 ]]; then
        stopped_on_invalid=1
      fi
      ;;
  esac

  if [[ -n "$STOP_CMD" ]]; then
    bash -c "$STOP_CMD" || true
  else
    kill "$launcher_pid" 2>/dev/null || true
  fi
  wait "$launcher_pid" 2>/dev/null || true
  sleep 5

  if [[ "$stopped_on_invalid" -eq 1 ]]; then
    echo "[$tier] 默认遇 INVALID 停止；设置 STOP_ON_INVALID=0 可显式继续。"
    break
  fi
done

batch_rc=0
if [[ -n "$fail_tiers" ]]; then
  batch_rc=1
elif [[ -n "$invalid_tiers" ]]; then
  batch_rc=2
fi

echo "============================================================"
echo "recorder 退出码汇总：${run_records# }"
echo "实测 FAIL tiers：${fail_tiers# }"
echo "INVALID tiers：${invalid_tiers# }"
echo "批跑聚合退出码：$batch_rc（FAIL 优先于 INVALID）"
if [[ "$stopped_on_invalid" -eq 1 ]]; then
  echo "批跑因 INVALID 提前停止；未执行的 tier 没有性能结论，也不会被补写为 PASS。"
fi

# plot 从各 summary 的 status/exit_code 判定：0=全 PASS、1=有 FAIL、2=仅 INVALID/无结果。
# batch_rc 来自实际 recorder 进程，防止该级 summary 缺失时被目录中的旧结果掩盖；
# 不向未运行 tier 填充 RTF=0。
python3 "$SCRIPT_DIR/plot_envelope.py" "$RESULTS" --batch-exit-code "$batch_rc"
plot_rc=$?

if [[ "$plot_rc" -eq 1 || "$batch_rc" -eq 1 ]]; then
  exit 1
fi
if [[ "$plot_rc" -ne 0 || "$batch_rc" -eq 2 ]]; then
  exit 2
fi
exit 0
