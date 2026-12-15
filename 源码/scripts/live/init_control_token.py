#!/usr/bin/env python3
"""创建本机控制 Token；只写 platform/runtime，不打印密钥。"""
from pathlib import Path
import secrets

runtime = Path(__file__).resolve().parents[2] / "platform" / "runtime"
runtime.mkdir(parents=True, exist_ok=True)
token_path = runtime / "control_token"
if token_path.exists():
    print(f"control token already exists: {token_path}")
else:
    token = secrets.token_urlsafe(32)
    token_path.write_text(token, encoding="utf-8")
    try:
        token_path.chmod(0o600)
    except OSError:
        pass
    print(f"created control token: {token_path}")

gitignore = runtime / ".gitignore"
if not gitignore.exists():
    gitignore.write_text("*\n!.gitignore\n", encoding="utf-8")
print("runtime initialized; token value was not printed")
