#!/usr/bin/env bash
# WJN 实例重建后的一键恢复。用法：bash wjn_bootstrap.sh <仓库根目录>
set -u
ROOT="${1:-/workspace/wyh_route}"
TOKEN="fc26_45f3ecb17e1cf7b65e3d2feafbffdd0e"
ok(){ echo "  [OK] $*"; }; bad(){ echo "  [FAIL] $*"; }

echo "== 1. 令牌写入持久盘 =="
grep -q FPGACHINA_TOKEN /workspace/env.sh 2>/dev/null \
  && ok "/workspace/env.sh 已有令牌" \
  || { echo "export FPGACHINA_TOKEN=$TOKEN" >> /workspace/env.sh; ok "已写入令牌"; }
. /workspace/env.sh

echo "== 2. 环境 =="
cd "$ROOT" || { bad "仓库目录不存在：$ROOT"; exit 1; }
. ./env.sh >/dev/null 2>&1 || true
export PATH="/opt/python/bin:/tools/Xilinx/2026.1/Vivado/bin:$PATH"
[ -n "${XILINXD_LICENSE_FILE:-}" ] && ok "license=$XILINXD_LICENSE_FILE" || bad "XILINXD_LICENSE_FILE 未设置"

echo "== 3. 启动推理服务（等待就绪）=="
setsid nohup bash serve/start.sh </dev/null >/tmp/bootstrap_serve.log 2>&1 &
for i in $(seq 1 60); do sleep 5
  curl -s -m 3 http://127.0.0.1:8000/health 2>/dev/null | grep -q ok && { ok "模型服务就绪（$((i*5))s）"; break; }
done
curl -s -m 60 -X POST http://127.0.0.1:8000/v1/chat/completions -H "Content-Type: application/json" \
  -d '{"model":"qwen3.8-27b","messages":[{"role":"user","content":"hi"}],"max_tokens":4}' 2>/dev/null | grep -q choices \
  && ok "模型能出 token" || bad "模型不能生成（检查 llama-server）"

echo "== 4. 启动投题服务 =="
bash serve/run_api.sh start
curl -s -o /dev/null -w "  本地 health: %{http_code}\n" --noproxy '*' -m 5 http://127.0.0.1:7860/v1/health

echo "== 5. 安装并建立隧道 =="
[ -x "$HOME/.local/bin/rc-tunnel" ] || /var/run/secrets/frp-self-service/install >/dev/null 2>&1
export FRP_BROKER_URL=$(strings /proc/1/environ 2>/dev/null | sed -n 's/^FRP_BROKER_URL=//p' | head -1)
export FRP_BROKER_TLS_SERVER_NAME=$(strings /proc/1/environ 2>/dev/null | sed -n 's/^FRP_BROKER_TLS_SERVER_NAME=//p' | head -1)
"$HOME/.local/bin/rc-tunnel" stop >/dev/null 2>&1
env -u http_proxy -u https_proxy -u HTTP_PROXY -u HTTPS_PROXY "$HOME/.local/bin/rc-tunnel" expose --port 7860 2>&1 | tail -3
sleep 12; "$HOME/.local/bin/rc-tunnel" status 2>&1 | head -3

echo "== 6. 外部验证（请在你自己电脑上执行）=="
URL=$("$HOME/.local/bin/rc-tunnel" status 2>/dev/null | sed -n 's/^URL: *//p')
echo "  curl -H \"Authorization: Bearer $TOKEN\" $URL/v1/health"
echo "  期望：{\"ready\": true, \"track\": \"rtl\", ...}"
