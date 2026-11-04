# FPGA RTL Agent —— 提交镜像
#
# BASE_IMAGE 默认取赛方 2026-10-29 通知公布的镜像（固定 digest，可复现）；
# 如需替换，用 --build-arg 覆盖。原注释：必须是赛方公布的 ROCm + Vivado 2026.1 基础镜像（离线内置工具链）。
# 构建期与运行期均不访问外网：权重、知识库、EDA 全部来自基础镜像或挂载的持久卷。
#
#   docker build --build-arg BASE_IMAGE=<赛方基础镜像> -t rtl-agent .
#   docker run --device=/dev/kfd --device=/dev/dri -p 7860:7860 \
#              -v /workspace/model:/workspace/model rtl-agent
#
ARG BASE_IMAGE=fpgachina-rtlhls@sha256:a7cf627e11708e8a6dcd9de689ff934f7b450b79369ebc7bb0217e8b54d81e56
FROM ${BASE_IMAGE}

# 基础镜像里的 Python 与 ROCm 运行库不在默认搜索路径上，必须显式注入。
# 缺 PATH 会导致 serve/start.sh 调用到系统 python3（无 torch），
# 缺 LD_LIBRARY_PATH 会导致 libamd_smi.so 解析失败。
ENV PATH=/opt/python/bin:${PATH} \
    LD_LIBRARY_PATH=/opt/python/lib/python3.14/site-packages/_rocm_sdk_devel/lib:${LD_LIBRARY_PATH} \
    PYTHONPATH=/opt/agent/agent \
    MODEL_NAME=qwen3.8-27b \
    MODEL_PROFILE=gptoss \
    SERVE_BACKEND=llamacpp \
    MODEL_GGUF=/workspace/model/Qwen3.8-27B-GGUF/Qwen3.8-27B-Q6_K.gguf \
    LLM_BASE_URL=http://127.0.0.1:8000/v1 \
    HIP_VISIBLE_DEVICES=0 \
    HSA_OVERRIDE_GFX_VERSION=11.0.0 \
    EDA_TMP=/var/tmp/eda \
    AGENT_TMP=/var/tmp \
    SELFTEST_TMP=/var/tmp \
    OMP_NUM_THREADS=16 \
    FPGA_DEADLINE_S=900 \
    XILINXD_LICENSE_FILE=/workspace/Xilinx.lic \
    FLEXLM_TIMEOUT=300000000

WORKDIR /opt/agent

COPY agent/ agent/
COPY skill/ skill/
COPY knowledge/ knowledge/
COPY serve/ serve/
COPY model/ model/
COPY scripts/ scripts/
COPY tools/ tools/
COPY env.sh ./
COPY run.sh run_baseline.sh baseline.py manifest.json ./
COPY submission/ submission/

RUN chmod +x run.sh run_baseline.sh serve/*.sh

# 模型权重不打进镜像（22 GB），运行时挂载到 /workspace/model。
VOLUME ["/workspace/model"]

EXPOSE 8000 7860

# 常驻进程（推理服务 + 投题 HTTP 接口）由 serve/start.sh 拉起，等待就绪后返回。
CMD ["/bin/bash", "-lc", "bash serve/start.sh && exec bash"]
