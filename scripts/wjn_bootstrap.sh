#!/usr/bin/env bash
# WJN 重建后的一键恢复：令牌从持久盘读取，不写进脚本、不进仓库。
set -u
ROOT="${1:-/workspace/wyh_route}"
if [ -f /workspace/env.sh ]; then . /workspace/env.sh >/dev/null 2>&1; fi
: "${FPGACHINA_TOKEN:?FPGACHINA_TOKEN 未设置：请先写入 /workspace/env.sh}"
echo "[1/5] 授权检查"; [ -n "${XILINXD_LICENSE_FILE:-}" ] || echo "  [!] XILINXD_LICENSE_FILE 未设置"
echo "[2/5] 启动推理服务"; bash "$ROOT/serve/start.sh"
echo "[3/5] 启动投题服务"; bash "$ROOT/serve/run_api.sh" start
echo "[4/5] 建立隧道"
export FRP_BROKER_URL=$(strings /proc/1/environ 2>/dev/null | sed -n 's/^FRP_BROKER_URL=//p' | head -1)
export FRP_BROKER_TLS_SERVER_NAME=$(strings /proc/1/environ 2>/dev/null | sed -n 's/^FRP_BROKER_TLS_SERVER_NAME=//p' | head -1)
[ -x "$HOME/.local/bin/rc-tunnel" ] || TMPDIR=/var/tmp /var/run/secrets/frp-self-service/install
env -u http_proxy -u https_proxy -u HTTP_PROXY -u HTTPS_PROXY "$HOME/.local/bin/rc-tunnel" expose --port 7860
echo "[5/5] 自检"; bash "$ROOT/scripts/drill_restore.sh" --check
