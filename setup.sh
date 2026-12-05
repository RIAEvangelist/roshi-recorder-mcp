#!/usr/bin/env bash
# Zero-friction setup helper for Roshi's Recorder MCP (Linux / macOS).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
INSTALL_PLUGIN=0
INSTALL_CHROMIUM=0

for arg in "$@"; do
  case "$arg" in
    --install-plugin) INSTALL_PLUGIN=1 ;;
    --install-chromium) INSTALL_CHROMIUM=1 ;;
  esac
done

echo "==> Checking Python..."
PYTHON_BIN="$(command -v python3 || command -v python)"
echo "    Found: $PYTHON_BIN"

if [ "$INSTALL_PLUGIN" -eq 1 ]; then
  TARGET="$HOME/.gemini/config/plugins/roshi-recorder-mcp"
  echo "==> Installing plugin to $TARGET ..."
  mkdir -p "$TARGET"
  for item in plugin.json mcp_config.json pyproject.toml README.md LICENSE bootstrap_mcp.py run_mcp.py setup.ps1 setup.sh recorder-tool.ps1 assets rules skills recorder_mcp; do
    if [ -e "$REPO_ROOT/$item" ]; then
      rm -rf "$TARGET/$item"
      cp -R "$REPO_ROOT/$item" "$TARGET/$item"
    fi
  done
  find "$TARGET" -type d -name "__pycache__" -exec rm -rf {} + 2>/dev/null || true
fi

echo "==> Pre-warming Python venv (mcp, httpx, playwright, imageio-ffmpeg)..."
VENV_DIR="$HOME/.cache/roshi-recorder-mcp/venv"
if [ ! -x "$VENV_DIR/bin/python" ]; then
  "$PYTHON_BIN" -m venv "$VENV_DIR"
fi
"$VENV_DIR/bin/python" -m pip install --quiet --upgrade pip
"$VENV_DIR/bin/python" -m pip install --quiet "mcp>=2.0.0" "httpx>=0.27.0" "playwright>=1.48.0" "imageio-ffmpeg>=0.5.1"
printf "ok\n" > "$VENV_DIR/.deps_ready_v1"

if [ "$INSTALL_CHROMIUM" -eq 1 ]; then
  echo "==> Installing Playwright Chromium..."
  "$VENV_DIR/bin/python" -m playwright install chromium
fi

echo "All set!"
