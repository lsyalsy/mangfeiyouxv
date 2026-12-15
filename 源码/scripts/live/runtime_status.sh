#!/usr/bin/env bash
# 只读列出本功能相关进程；不发送任何命令。
pgrep -af 'bin/px4|MicroXRCEAgent|flight_control_node|parameter_bridge' | head -30 || true
ss -ltn 2>/dev/null | grep -E ':(8790|8787|18830) ' || true
