#!/usr/bin/env bash
# 封存/重启后的恢复与自检。用法：scripts/drill_restore.sh [--restore|--check]
#   --check   只体检，不动服务（默认）
#   --restore 按顺序拉起推理服务、投题服务、隧道
set -u
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
MODE="${1:---check}"
PASS=0; FAIL=0
ok(){ echo "  [PASS] $*"; PASS=$((PASS+1)); }
bad(){ echo "  [FAIL] $*"; FAIL=$((FAIL+1)); }

echo "== 0. 环境 =="
. "$ROOT/env.sh" >/dev/null 2>&1 || { bad "env.sh 加载失败"; exit 1; }
export PATH="/opt/python/bin:/tools/Xilinx/2026.1/Vivado/bin:${PATH}"
[ -n "${XILINXD_LICENSE_FILE:-}" ] && ok "XILINXD_LICENSE_FILE=$XILINXD_LICENSE_FILE" || bad "XILINXD_LICENSE_FILE 未设置"
[ "${XILINXD_LICENSE_FILE:-}" = "/workspace/Xilinx.lic" ] && bad "仍在用文件授权（xsim 会签不出）"
[ -n "${FPGACHINA_TOKEN:-}" ] && ok "FPGACHINA_TOKEN 已设置" || bad "FPGACHINA_TOKEN 未设置"
[ -d /workspace/model ] && ok "/workspace 可访问（持久卷）" || bad "/workspace 缺失"
python3 -c "import sys" 2>/dev/null && ok "python3 可用" || bad "python3 不可用"
command -v xvlog >/dev/null && ok "Vivado xvlog 可用" || bad "Vivado 不在 PATH"

if [ "$MODE" = "--restore" ]; then
  echo "== 1. 拉起推理 + 投题服务 =="
  bash "$ROOT/serve/start.sh" >/tmp/drill_start.log 2>&1 && ok "serve/start.sh 返回成功" || bad "serve/start.sh 失败（见 /tmp/drill_start.log）"
  bash "$ROOT/serve/run_api.sh" start || true
fi

echo "== 2. 本地健康 =="
code=$(curl -s -o /dev/null -w "%{http_code}" --noproxy '*' -m 5 "http://127.0.0.1:${FPGA_API_PORT:-7860}/v1/health" 2>/dev/null)
[ "$code" = "401" ] && ok "投题服务在线（无 token 返回 401）" || bad "投题服务异常（返回 $code）"
curl -s --noproxy '*' -m 5 -H "Authorization: Bearer ${FPGACHINA_TOKEN}" "http://127.0.0.1:${FPGA_API_PORT:-7860}/v1/health" | grep -q '"ready": *true' \
  && ok "/v1/health 返回 ready=true" || bad "/v1/health 未就绪"

echo "== 2b. 推理服务真能出 token（/health 通过不代表能生成）=="
_gen=$(curl -s -m 60 --noproxy "*" -X POST "http://127.0.0.1:8000/v1/chat/completions" \
  -H "Content-Type: application/json" \
  -d '{"model":"'"${MODEL_NAME:-qwen3.8-27b}"'","messages":[{"role":"user","content":"hi"}],"max_tokens":4}' 2>/dev/null)
if printf '%s' "$_gen" | grep -q '"choices"'; then
  ok "模型可生成（$(printf '%s' "$_gen" | wc -c) 字节响应）"
else
  bad "模型不能生成：/health 可能假活，检查 llama-server 是否 defunct"
fi

if [ "$MODE" = "--restore" ]; then
  echo "== 3. 隧道 =="
  if [ ! -x "$HOME/.local/bin/rc-tunnel" ]; then
    export TMPDIR=/var/tmp
    export FRP_BROKER_URL=$(tr '\0' '\n' </proc/1/environ 2>/dev/null | sed -n 's/^FRP_BROKER_URL=//p')
    export FRP_BROKER_TLS_SERVER_NAME=$(tr '\0' '\n' </proc/1/environ 2>/dev/null | sed -n 's/^FRP_BROKER_TLS_SERVER_NAME=//p')
    /var/run/secrets/frp-self-service/install >/dev/null 2>&1 && ok "rc-tunnel 已安装" || bad "rc-tunnel 安装失败"
  fi
  env -u http_proxy -u https_proxy -u HTTP_PROXY -u HTTPS_PROXY "$HOME/.local/bin/rc-tunnel" expose --port "${FPGA_API_PORT:-7860}" 2>&1 | tail -3
fi

echo "== 4. 隧道状态 =="
# rc-tunnel status 需要 broker 变量；实例内它们只在 PID 1 的环境里
export FRP_BROKER_URL=$(strings /proc/1/environ 2>/dev/null | sed -n "s/^FRP_BROKER_URL=//p" | head -1)
export FRP_BROKER_TLS_SERVER_NAME=$(strings /proc/1/environ 2>/dev/null | sed -n "s/^FRP_BROKER_TLS_SERVER_NAME=//p" | head -1)
STATUS=$("$HOME/.local/bin/rc-tunnel" status 2>/dev/null | sed -n 's/^Status: *//p')
URL=$("$HOME/.local/bin/rc-tunnel" status 2>/dev/null | sed -n 's/^URL: *//p')
[ "$STATUS" = "active" ] && ok "隧道 active：$URL" || bad "隧道不是 active（当前：${STATUS:-无}）"

echo
echo "===== 自检结果：$PASS 通过 / $FAIL 失败 ====="
[ "$FAIL" = "0" ] || { echo "存在失败项，封存/评测前必须修复。"; exit 1; }
echo "下一步（必须在【外部机器】执行，不能在实例内）："
echo "  curl -H \"Authorization: Bearer \$TOKEN\" $URL/v1/health   # 期望 {\"ready\": true, ...}"
