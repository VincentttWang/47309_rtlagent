"""最小连通性测试：给定 base_url / key / model（环境变量传入），发一次极短对话，打印耗时与首 token。

用法：
  LLM_BASE_URL=... LLM_API_KEY=... LLM_MODEL=... python tools/test_conn.py
"""
from __future__ import annotations

import os
import time

from openai import OpenAI

# 直连：清掉系统代理（与 LLMClient 的 disable_proxy 行为一致）
for k in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
    os.environ.pop(k, None)

base_url = os.environ.get("LLM_BASE_URL", "")
api_key = os.environ.get("LLM_API_KEY", "")
model = os.environ.get("LLM_MODEL", "")

assert base_url and api_key and model, "请提供 LLM_BASE_URL / LLM_API_KEY / LLM_MODEL"

client = OpenAI(base_url=base_url, api_key=api_key, timeout=60)

t0 = time.perf_counter()
resp = client.chat.completions.create(
    model=model,
    messages=[{"role": "user", "content": "回复两个字：连通"}],
    max_tokens=16,
    temperature=0,
)
dt = time.perf_counter() - t0
text = resp.choices[0].message.content or ""
usage = resp.usage
print(f"[OK] model={model} base={base_url}")
print(f"     耗时={dt:.2f}s 回复={text!r}")
print(f"     prompt_tokens={usage.prompt_tokens} completion_tokens={usage.completion_tokens}")
