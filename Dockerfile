# Build the exported package, not the Windows development tree.
# Supply the organiser-announced ROCm/Vivado/vLLM base image explicitly.
ARG BASE_IMAGE
FROM ${BASE_IMAGE}
WORKDIR /opt/agent
COPY agent/ agent/
RUN python3 -m pip install --no-cache-dir -r agent/frontend-requirements.txt \
    && python3 -c "import pyslang; assert pyslang.__version__ == '12.0.0'"
COPY skill/ skill/
COPY knowledge/ knowledge/
COPY serve/ serve/
COPY model/ model/
COPY run.sh run_baseline.sh baseline.py manifest.json REPORT.md ./
ENV PYTHONPATH=/opt/agent/agent \
    MODEL_NAME=gpt-oss-20b \
    LLM_BASE_URL=http://127.0.0.1:8000/v1 \
    EDA_TMP=/var/tmp/eda \
    AGENT_TMP=/var/tmp \
    SELFTEST_TMP=/var/tmp \
    OMP_NUM_THREADS=16
RUN chmod +x run.sh run_baseline.sh serve/*.sh
# Mount pre-downloaded weights and tokenizer tables before offline execution.
# No package installation, model download, or online knowledge search at startup.
# The official base must supply a validated inference stack and AMD toolchain.
EXPOSE 7860 8000
CMD ["/bin/bash"]
