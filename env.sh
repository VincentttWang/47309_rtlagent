#!/usr/bin/env bash
# FPGA_SocChina_2026 - 全局环境与契约配置
# 严格遵守官方 rtlagent2026 最新技术契约与规范

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# ==============================================================================
# 0. 载入持久盘环境变量 (跨开机保留官方令牌与持久化配置)
# ==============================================================================
if [ -d "/opt/python/bin" ]; then
    export PATH="/opt/python/bin:$PATH"
fi

if [ -f "/workspace/env.sh" ]; then
    # shellcheck disable=SC1091
    source "/workspace/env.sh"
fi

# ==============================================================================
# 1. Vivado 2026.1 Linux 官方工具链配置 (2026.1 版本在前，工具在后)
# ==============================================================================
export XILINX_ROOT="/tools/Xilinx"
export XILINX_VIVADO="/tools/Xilinx/2026.1/Vivado"

# 优先将 Vivado 2026.1 bin 直接加入 PATH（避免全局 settings 脚本扫描未安装的 PDM 报错）
export PATH="$XILINX_VIVADO/bin:$PATH"

# 如果存在 Vivado 专属的 settings 脚本，单独加载并忽略未安装组件的非致命警告
if [ -f "$XILINX_VIVADO/.settings64-Vivado.sh" ]; then
    # shellcheck disable=SC1090
    source "$XILINX_VIVADO/.settings64-Vivado.sh" 2>/dev/null || true
elif [ -f "$XILINX_VIVADO/settings64.sh" ]; then
    # shellcheck disable=SC1090
    source "$XILINX_VIVADO/settings64.sh" 2>/dev/null || true
fi

# ==============================================================================
# 2. 本地 Scratch 盘配置 (严禁在 /workspace NFS 盘上直接运行 Vivado)
# ==============================================================================
export EDA_TMP="${EDA_TMP:-/var/tmp/eda}"
export AGENT_TMP="${AGENT_TMP:-/var/tmp}"
export SELFTEST_TMP="${SELFTEST_TMP:-/var/tmp}"
export OMP_NUM_THREADS="${OMP_NUM_THREADS:-16}"
mkdir -p "$EDA_TMP"
chmod 777 "$EDA_TMP" 2>/dev/null || true

# ==============================================================================
# 3. 内部推理服务契约 (绑定 127.0.0.1:8000，严禁通过 rc-tunnel 对外暴露)
# ==============================================================================
export LLM_BASE_URL="http://127.0.0.1:8000/v1"
export MODEL_PROFILE="${MODEL_PROFILE:-gptoss}"
if [ "$MODEL_PROFILE" = awq ]; then
    export MODEL_NAME="${MODEL_NAME:-qwen3-14b-awq}"
    export MODEL_DIR="${MODEL_DIR:-/workspace/models/qwen3-14b-awq}"
else
    export MODEL_NAME="${MODEL_NAME:-qwen3.8-27b}"
    export MODEL_DIR="${MODEL_DIR:-/workspace/model/Qwen3.8-27B-GGUF}"
    export MODEL_GGUF="${MODEL_GGUF:-$MODEL_DIR/Qwen3.8-27B-Q6_K.gguf}"
fi
export LOCAL_LLM_API_KEY="none"

# 持久化存储上的模型主目录 (挂载于 /workspace/models，开机免重复下载)
export PERSISTENT_MODEL_DIR="/workspace/models"

# ==============================================================================
# 4. 赛事评测与投题接口契约 (暴露 127.0.0.1:7860，经 rc-tunnel 对外)
# ==============================================================================
# 官方发放的 Token，自测时可设为默认值
export FPGACHINA_TOKEN="${FPGACHINA_TOKEN:-}"   # 令牌由持续盘 /workspace/env.sh 提供，不设默认值
export TRACK="rtl"
export FPGA_DEADLINE_S="${FPGA_DEADLINE_S:-900}"

# ==============================================================================
# 5. Agent 控制流与 Python 路径
# ==============================================================================
export PYTHONPATH="$ROOT/agent:${PYTHONPATH:-}"
export AGENT_MAX_ROUNDS="4"
# 输出上限：官方 baseline.py 硬编码 MAX_TOKENS=16384，而 agent 此前实际只拿到 4096
# （下一行原来的 ${LLM_MAX_TOKENS:-4096} 覆盖了 official_entry.py 里 6144 的默认值，
#   所以"6144"从未生效过）。实测生成 token 分布 p50=851 / p90=2535 / p99=6804，
# 4096 会截掉约 1~2% 的长输出。
# 取 8192：覆盖 p99(6804) 并留 1388 token 余量。
# 注意这是"申报上限"，llm.py 会再按 headroom = 每槽(18432) − prompt − 512 裁剪，
# 实际取 min(申报值, headroom)。所以抬高申报值对长 prompt 无害（仍被 headroom 截到同一值），
# 只对小 prompt 生效：prompt ≤ 9728 时才能真拿到 8192。
# 服务当前为 -c 36864 -np 2（18432/槽），145 题跑批中 finish_reason=length 出现 0 次。
export LLM_MAX_TOKENS="${LLM_MAX_TOKENS:-8192}"
export AGENT_MAX_TOKENS="${AGENT_MAX_TOKENS:-${LLM_MAX_TOKENS}}"
# 读题/规划此前固定 4096，实测有 2 次 finish_reason=length（Prob144 planning、Prob154 reading）。
# 两段都改为跟随 LLM_MAX_TOKENS，并保留独立覆盖口子。
export READING_MAX_TOKENS="${READING_MAX_TOKENS:-${LLM_MAX_TOKENS}}"
export READING_OUTPUT_FORMAT="${READING_OUTPUT_FORMAT:-json_schema}"
export PLANNING_MAX_TOKENS="${PLANNING_MAX_TOKENS:-${LLM_MAX_TOKENS}}"

# 默认关闭 Agent 内部完整综合；独立最终评分仍正常综合。
# 仅在开发诊断时显式设置 AGENT_SYNTHESIS=1。
export AGENT_SYNTHESIS="${AGENT_SYNTHESIS:-0}"

# Vivado License 许可文件配置
# Vivado 授权走赛事方 license server；文件授权在部分实例上签不出 Simulator 特性。
export XILINXD_LICENSE_FILE="${XILINXD_LICENSE_FILE:-2100@vivado-lic.fpgachina.svc.cluster.local}"
export FLEXLM_TIMEOUT="${FLEXLM_TIMEOUT:-300000000}"
export FLEXLM_TIMEOUT="${FLEXLM_TIMEOUT:-300000000}"

echo "[*] 环境加载完毕: Vivado=$(which vivado 2>/dev/null || echo '未检测到，请确认镜像路径'), 模型后端=$LLM_BASE_URL, 临时盘=$EDA_TMP"

# 波形表题（VerilogEval 的 circuit*.v）：让模型读表并写模块，而不是脚本合成。
# 实测 5 道原 L1 的 circuit 题，3 道转为 L3，trace 中无 *_synth。
export VC_WAVE_HANDOFF=1
