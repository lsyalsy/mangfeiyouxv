#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""启动仅绑定 127.0.0.1 的 amqtt Broker（默认 18830）。"""
from __future__ import annotations

import argparse
import asyncio
from pathlib import Path
import sys

SOURCE = Path(__file__).resolve().parents[2]
DEPS = SOURCE / ".pydeps" / f"win-cp{sys.version_info.major}{sys.version_info.minor}"
if DEPS.is_dir():
    sys.path.insert(0, str(DEPS))

from amqtt.broker import Broker  # noqa: E402


async def main_async(host: str, port: int):
    config = {
        "listeners": {"default": {"type": "tcp", "bind": f"{host}:{port}"}},
        "plugins": {
            "amqtt.plugins.authentication.AnonymousAuthPlugin": {"allow_anonymous": True},
            "amqtt.plugins.sys.broker.BrokerSysPlugin": {"sys_interval": 10},
        },
    }
    broker = Broker(config)
    await broker.start()
    print(f"MQTT broker listening on {host}:{port}; anonymous loopback only", flush=True)
    try:
        await asyncio.Event().wait()
    finally:
        await broker.shutdown()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=18830)
    args = parser.parse_args()
    if args.host not in {"127.0.0.1", "localhost"}:
        parser.error("仅允许回环监听")
    try:
        asyncio.run(main_async(args.host, args.port))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
