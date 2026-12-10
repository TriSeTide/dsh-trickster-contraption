#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHON="${PYTHON:-python3}"
VENV="${AYLA_VENV:-$ROOT/.venv}"
PREFIX="${PREFIX:-$HOME/.local}"
BIN_DIR="$PREFIX/bin"

if ! command -v "$PYTHON" >/dev/null 2>&1; then
  echo "找不到 Python：$PYTHON" >&2
  echo "请先安装 Python 3.11+，或设置 PYTHON=/path/to/python3" >&2
  exit 1
fi

VERSION="$("$PYTHON" -c 'import sys; print("%d.%d" % sys.version_info[:2])')"
case "$VERSION" in
  3.11|3.12|3.13|3.14|3.15) ;;
  *)
    echo "需要 Python 3.11+，当前是 $VERSION" >&2
    exit 1
    ;;
esac

if command -v pipx >/dev/null 2>&1; then
  echo "使用 pipx 安装..."
  pipx install --force "$ROOT"
  BIN_DIR="${PIPX_BIN_DIR:-$HOME/.local/bin}"
else
  echo "创建 venv：$VENV"
  if ! "$PYTHON" -m venv "$VENV"; then
    echo "创建 venv 失败。" >&2
    echo "Ubuntu/Debian 请先安装：sudo apt install python3-venv python3-pip" >&2
    echo "或者安装 pipx 后重试：sudo apt install pipx" >&2
    exit 1
  fi
  "$VENV/bin/python" -m pip install --upgrade pip
  "$VENV/bin/python" -m pip install -e "$ROOT"
  mkdir -p "$BIN_DIR"
  ln -sfn "$VENV/bin/ayla" "$BIN_DIR/ayla"
fi

if ! printf '%s' ":$PATH:" | grep -q ":$BIN_DIR:"; then
  echo
  echo "请把 $BIN_DIR 加入 PATH："
  echo "  export PATH=\"$BIN_DIR:\$PATH\""
  echo "然后重新打开 shell，或者执行：ayla --help"
else
  echo
  echo "安装完成：$(command -v ayla || echo "$BIN_DIR/ayla")"
fi

echo "首次使用：ayla login --base-url https://<server>/api/v1"
