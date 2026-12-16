#!/usr/bin/env python3
"""WSL 内部使用：从 stdin 读 JSON、从本机 Token 文件读密钥并请求 8790。

由 Windows live_control.py 通过 wsl.exe 调用。Token 不进入 argv，也不打印。
输出固定 envelope：{"http_status": n, "body": ...} 或 transport_error。
"""
from __future__ import annotations

import json
from pathlib import Path
import sys
import urllib.error
import urllib.request

TOKEN_PATH = Path("/mnt/d/ExperimentTRAE/芒飞有序/源码/platform/runtime/control_token")


def main() -> int:
    method = sys.argv[1]
    path = sys.argv[2]
    # 可选端口只由 Windows 网关根据已验证的 run 注册表传入；默认保留单机 8790。
    port = int(sys.argv[3]) if len(sys.argv) > 3 else 8790
    if not 1 <= port <= 65535:
        raise ValueError("invalid control port")
    payload = None
    if method == "POST":
        payload = sys.stdin.read().encode("utf-8")
    try:
        token = TOKEN_PATH.read_text(encoding="utf-8").strip()
        request = urllib.request.Request(
            f"http://127.0.0.1:{port}{path}", data=payload, method=method,
            headers={"X-Control-Token": token, "Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=8) as response:
            raw = response.read()
            status = response.status
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        status = exc.code
    except Exception as exc:
        print(json.dumps({"transport_error": type(exc).__name__,
                          "message": "control gateway unavailable"}))
        return 0
    try:
        body = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        body = {"error": "invalid JSON from control gateway"}
    print(json.dumps({"http_status": status, "body": body}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
