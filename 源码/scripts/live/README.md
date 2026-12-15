# 实时 SITL / MQTT 本机端口与密钥

- 平台：`127.0.0.1:8787`（已有服务，勿占用 8765）
- 飞行控制网关：WSL `127.0.0.1:8790`，仅回环；Windows 后端通过 `wsl.exe` 访问。
- MQTT Broker：`127.0.0.1:18830`，仅回环。
- 控制密钥：`源码/platform/runtime/control_token`，由 `init_control_token.py` 随机生成；不要提交、贴日志或发给前端。
- MQTT 模拟设备密钥与注册表由 MQTT 初始化流程单独生成，只存哈希；模拟节点从本机文件读取。
- 运行证据：`源码/results/live_control/<run_id>/`；历史 `sitl_runs/` 不改写。

本轮只允许空场景 PX4 SITL。禁止向真实 Pixhawk、局域网或公网端点发送 Arm、起飞、RTL、改航点指令。
