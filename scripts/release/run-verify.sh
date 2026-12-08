#!/usr/bin/env bash
# 运行发布缓存契约的端到端核验（需要 /opt/fe29-browser 中的 Playwright 与系统 Chromium）。
set -euo pipefail
PY="${PLAYWRIGHT_PY:-/opt/fe29-browser/bin/python}"
if [ ! -x "$PY" ]; then
  echo "未找到 Playwright Python: $PY（可设置 PLAYWRIGHT_PY 覆盖）" >&2
  exit 2
fi
exec "$PY" /workspace/scripts/release/verify_e2e.py "$@"
