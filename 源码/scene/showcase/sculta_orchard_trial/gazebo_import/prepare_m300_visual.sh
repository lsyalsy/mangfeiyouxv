#!/usr/bin/env bash
# 为项目级 x500 视觉覆盖准备用户 M300 GLB。只复制到 Gazebo 网格目录，
# 不修改 public/3D资源；已存在且 SHA256 正确时保持幂等。
set -euo pipefail
IMPORT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TRIAL_DIR="$(cd "$IMPORT_DIR/.." && pwd)"
SOURCE_ROOT="$(cd "$TRIAL_DIR/../../.." && pwd)"
EXPECTED_SHA256="53eedbc71c8651ecfdf2fde4c2dba9901549ae028021f8473150673a6214b1d1"
SRC="$SOURCE_ROOT/platform/public/live-orchard/m300_animated.glb"
DST="$IMPORT_DIR/orchard_live/meshes/m300_animated.glb"

if [ ! -f "$SRC" ]; then
  echo "缺少 M300 源资产：$SRC" >&2
  exit 2
fi
src_sha="$(sha256sum "$SRC" | awk '{print $1}')"
if [ "$src_sha" != "$EXPECTED_SHA256" ]; then
  echo "M300 源资产 SHA256 不符：$src_sha != $EXPECTED_SHA256" >&2
  exit 2
fi
if [ -e "$DST" ] || [ -L "$DST" ]; then
  dst_sha="$(sha256sum "$DST" | awk '{print $1}')"
  if [ "$dst_sha" != "$EXPECTED_SHA256" ]; then
    echo "Gazebo M300 资产已存在但哈希不符，拒绝覆盖：$DST" >&2
    exit 3
  fi
else
  cp -p "$SRC" "$DST"
fi
printf 'M300_GLB_READY sha256=%s\n' "$EXPECTED_SHA256"
