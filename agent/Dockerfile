# TODO: 基于赛事方官方基础镜像构建（镜像地址待官方公布后填写）
# 赛事方固定：基础镜像与 EDA 工具链（只提供 Vivado / Vitis，不含第三方工具）
# 队伍自主：模型选择与量化、推理后端与服务参数、智能体全部设计、技能包与提示词
#
# 基线镜像占位，正式版结构预计如下：
#
# FROM <official-base-image>
#
# # 1. 系统依赖（由基础镜像提供时删除本段）
# RUN apt-get update && apt-get install -y --no-install-recommends \
#     python3 python3-pip \
#     && rm -rf /var/lib/apt/lists/*
#
# # 2. Python 依赖
# WORKDIR /workspace
# COPY requirements.txt ./
# RUN pip install --no-cache-dir -r requirements.txt
#
# # 3. 方案代码与技能包
# COPY agent/   ./agent/
# COPY skill/   ./skill/
# COPY serve/   ./serve/
# COPY model/   ./model/
# COPY run.sh run_baseline.sh REPORT.md ./
#
# # 4. 入口
# #    单题入口  ./run.sh <problem>
# #    基线入口  ./run_baseline.sh <problem>
# #    容器内为断网沙箱，禁止任何外部网络访问
# CMD ["/bin/bash"]
