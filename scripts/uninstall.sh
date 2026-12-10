#!/usr/bin/env bash
set -euo pipefail
PREFIX="${PREFIX:-$HOME/.local}"
BIN_DIR="$PREFIX/bin"
rm -f "$BIN_DIR/ayla"
echo "已移除 $BIN_DIR/ayla"
echo "venv/配置未删除：$HOME/.ayla-cli"
