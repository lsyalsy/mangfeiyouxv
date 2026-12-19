# ezbooking 与微农园基线逐项对比

对比时间：改造前 2026-12-20 00:26:50 → 改造后 2026-12-20 00:58:22 CST。

## ezbookkeeping

| 项 | 改造前 | 改造后 | 结论 |
|---|---|---|---|
| nginx.conf sha256 | `4869cddce1030ceffb99bf88b1a64a0ec2b5d51c0c2377958f48533bae320522` | 同左 | 未变 |
| sites-available/ezbookkeeping | `6d112f4dcb5ad4653981c41277d6a890c68f1d140c43d482403ebff8010fc706` | 同左 | 未变 |
| sites-enabled/ezbookkeeping | `6d112f4d…0fc706` | 同左 | 未变 |
| mime.types | `632f37cafbdce8ebfba27f7d8264da1ea462880c4961c32354455c8ab722f7c3` | 同左 | 未变 |
| 主 nginx master | pid 910 | pid 910（未 reload、未重启） | 未触碰 |
| 主 nginx 配置是否含 mango | 否 | 否（`nginx -T \| grep -c mango-orchard` = 0） | 未改主配置 |
| 8080 / 8081 / 8090 / 8095 | 200 / 200 / 401 / 404 | 200 / 200 / 401 / 404 | 一致 |
| Docker 容器 | `ff76db3f1aa3… mayswind/ezbookkeeping:latest Up 23h 127.0.0.1:8081->8080` | 同 ID/镜像/端口，Up 24h | 未重启/未改 |
| SQLite `/opt/ezbookkeeping/data/ezbookkeeping.db` | `4c1631a692a7452b725ed306b622f41755c515f61d9c67b350bc0b3c462f43ff`（7,892,992 B） | 同左（哈希、大小一致） | 未变 |
| 进程 | pid 100316 / 100357 / 104495 | 同 PID，所有时间增加 | 未重启 |
| 8090 AI pid 106853 | 存活 | 同 PID 存活 | 未重启 |
| 8095 网关 pid 106848 | 存活 | 同 PID 存活 | 未重启 |

## 微农园遗留

| 项 | 改造前 | 改造后 | 结论 |
|---|---|---|---|
| 5002 gunicorn pid 64696/64701 | 存活 | 同 PID 存活 | 未触碰 |
| 5003 nginx-lab pid 64826/64828 | 200 | 200，同 PID | 未触碰 |
| 8101 live_server pid 41404 | 404 | 404，同 PID | 未触碰 |
| 15080 gateway pid 62876 | 200 | 200，同 PID | 未触碰 |
| 7000 frps pid 2611 | 存活 | 同 PID 存活 | 未触碰 |
| SQLite `/opt/microfarm/data/microfarm.db` | `bb287be87a3bab8401112138aacc4490f5c36743a0b010f41ebe870c36432381`（40,910,848 B） | 同左（哈希、大小一致） | 未变 |
| 8080 入口 | 200 | 200 | 未变 |

## 说明

- 本次新增的 80 端口由独立 nginx 实例 `mango-nginx.service` 监听，使用独立配置 `/etc/mango-orchard/nginx-standalone.conf`、独立 pid 与日志；未向主 nginx 配置目录写入文件，也未执行 `nginx -s reload`。
- 8080 仍由原主 nginx（pid 910）提供 ezbookkeeping 服务，配置与数据均未发生变化。
