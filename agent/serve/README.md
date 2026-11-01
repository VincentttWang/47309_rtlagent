# 早期推理服务脚本（已归档）

这里的 ollama / vLLM 启动脚本来自云端 API 阶段，最终提交不使用。
正式推理栈在仓库根的 `serve/`：`serve_llamacpp.sh` 起 llama.cpp，`start.sh` 起服务，`run_api.sh` 托管投题接口。
两者都是 OpenAI 兼容协议，切换只改 `LLM_BASE_URL`。

```
serve/
├── vllm/     # 高吞吐推理后端（AMD ROCm 下部署本地模型）
│             #   - start.sh：服务启动脚本与参数（显存占用 / 上下文长度 / 量化方式）
│             #   - 端点形如 http://localhost:8000/v1
└── ollama/   # 轻量级备选后端
              #   - Modelfile：模型来源与量化配置
              #   - 端点形如 http://localhost:11434/v1
```

## 约束提醒

- 模型须能在**单张 32 GB 卡**上完整容纳，不允许跨卡
- 上下文长度自定，但须在 `model/MODEL.md` 与 `REPORT.md` 中如实声明
- 评测容器为断网沙箱，模型权重与推理栈必须随镜像打包、启动脚本必须可离线执行
