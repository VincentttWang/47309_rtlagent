"""大模型接入层 —— 全项目唯一的模型调用出口。

设计要点：
1. 统一走 OpenAI 兼容协议。云端厂商（DeepSeek / 硅基流动 / 百炼 / 智谱 …）
   与本地 vLLM 都提供该协议，切换时只改 .env，不动业务代码。
2. 内置 tenacity 重试与指数退避，吸收 429 / 5xx / 网络抖动。
3. dry_run 模式返回桩输出，用于在拿到 API Key 之前验证整条链路。
4. 每次调用返回结构化 Usage，供后续统计墙钟时间与 token 成本（评分项之一）。
"""

from __future__ import annotations

import logging
import os
import threading
import time
from dataclasses import dataclass, field
from typing import Any

from tenacity import (
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from .config import LLMConfig

logger = logging.getLogger(__name__)


@dataclass
class Usage:
    """单次调用的计量信息。"""

    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    elapsed_sec: float = 0.0

    def as_dict(self) -> dict[str, Any]:
        return {
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "total_tokens": self.total_tokens,
            "elapsed_sec": round(self.elapsed_sec, 3),
        }


@dataclass
class LLMResponse:
    text: str
    model: str
    usage: Usage = field(default_factory=Usage)
    raw: Any = None
    # 思考链（reasoning_content）。硅基流动 Qwen3 放独立字段，content 仅含答案。
    # 为空表示模型未返回思考链（非思考模型、或厂商未透传）。
    reasoning: str = ""


class LLMError(RuntimeError):
    """调用不可恢复时抛出。"""


_PROXY_KEYS = (
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "ALL_PROXY",
    "http_proxy",
    "https_proxy",
    "all_proxy",
)


def _clear_proxy_env() -> None:
    """移除代理环境变量，使 httpx 直连。

    必须在创建 OpenAI 客户端之前调用——httpx 在构造时读取这些变量。
    """
    removed = [k for k in _PROXY_KEYS if os.environ.pop(k, None)]
    if removed:
        logger.info("已绕过系统代理直连：%s", ", ".join(removed))


class LLMClient:
    """OpenAI 兼容协议的聊天补全封装。"""

    def __init__(self, cfg: LLMConfig) -> None:
        self.cfg = cfg
        self.cfg.validate()
        self._clients: list[Any] = []
        self._idx = 0
        self._lock = threading.Lock()
        if not cfg.dry_run:
            if cfg.disable_proxy:
                _clear_proxy_env()

            from openai import OpenAI  # 延迟导入，dry-run 下无需安装

            keys = [k for k in cfg.api_keys if k]
            urls = cfg.base_urls or [cfg.base_url]
            if len(urls) < len(keys):
                # 同一厂商多 key：用 base_url 补齐端点
                urls = urls + [urls[0]] * (len(keys) - len(urls))
            for key, url in zip(keys, urls):
                self._clients.append(
                    OpenAI(base_url=url, api_key=key, timeout=cfg.timeout)
                )
            logger.info("已初始化 %d 个 API 客户端（密钥池轮询）", len(self._clients))

    # ------------------------------------------------------------------ #
    # 主入口
    # ------------------------------------------------------------------ #
    def chat(
        self,
        system: str,
        user: str,
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
        tag: str = "",
    ) -> LLMResponse:
        """发起一次对话。tag 仅用于日志与 dry-run 桩输出区分阶段。"""
        self._check_prompt_budget(system, user)

        if self.cfg.dry_run:
            return self._dry_run_chat(tag)

        started = time.perf_counter()
        resp = self._real_chat(system, user, temperature, max_tokens, tag)
        # 覆盖为重试全过程的总耗时，而不是最后一次尝试的耗时——
        # 墙钟时间是评分项，必须如实计量。
        resp.usage.elapsed_sec = time.perf_counter() - started
        return resp

    # ------------------------------------------------------------------ #
    # 内部实现
    # ------------------------------------------------------------------ #
    def _check_prompt_budget(self, system: str, user: str) -> None:
        total = len(system) + len(user)
        if total > self.cfg.max_prompt_chars:
            logger.warning(
                "prompt 长度 %d 超过软阈值 %d，可能触发截断",
                total,
                self.cfg.max_prompt_chars,
            )

    @retry(
        reraise=True,
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=2, max=20),
        retry=retry_if_exception_type(Exception),
    )
    def _real_chat(
        self,
        system: str,
        user: str,
        temperature: float | None,
        max_tokens: int | None,
        tag: str,
    ) -> LLMResponse:
        started = time.perf_counter()
        try:
            with self._lock:
                client = self._clients[self._idx % len(self._clients)]
                self._idx += 1
            completion = client.chat.completions.create(
                model=self.cfg.model,
                messages=[
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                temperature=self.cfg.temperature if temperature is None else temperature,
                top_p=self.cfg.top_p,
                max_tokens=self.cfg.max_tokens if max_tokens is None else max_tokens,
            )
        except Exception as exc:  # noqa: BLE001 - 交给 tenacity 统一重试
            logger.warning("[%s] 调用失败（key#%d），将重试：%s", tag or "llm", self._idx, exc)
            raise

        elapsed = time.perf_counter() - started
        msg = completion.choices[0].message
        text = msg.content or ""
        # 思考链：优先 reasoning_content（硅基流动 / 部分 OpenAI 兼容实现），
        # 退而取 reasoning（DeepSeek / 标准字段），都没有则空串。
        reasoning = getattr(msg, "reasoning_content", None) or getattr(
            msg, "reasoning", None
        ) or ""
        usage = Usage(elapsed_sec=elapsed)
        if getattr(completion, "usage", None):
            usage.prompt_tokens = completion.usage.prompt_tokens or 0
            usage.completion_tokens = completion.usage.completion_tokens or 0
            usage.total_tokens = completion.usage.total_tokens or 0

        logger.info(
            "[%s] 完成 tokens=%d 耗时=%.2fs",
            tag or "llm",
            usage.total_tokens,
            elapsed,
        )
        return LLMResponse(
            text=text,
            model=self.cfg.model,
            usage=usage,
            raw=completion,
            reasoning=reasoning,
        )

    def _dry_run_chat(self, tag: str) -> LLMResponse:
        """无 Key 时的桩输出。阶段不同返回不同形态，用于打通链路。"""
        logger.info("[%s] dry-run 模式，返回桩输出", tag or "llm")
        if tag == "code":
            text = (
                "```verilog\n"
                "module TopModule();\n"
                "    // TODO(dry-run): 真实模型输出占位\n"
                "endmodule\n"
                "```"
            )
        else:
            text = (
                "## 需求规格（dry-run 占位）\n"
                "- 目标：实现模块 TopModule\n"
                "- 端口：以题目描述为准\n"
                "- 功能：见题目原文\n"
            )
        return LLMResponse(text=text, model="dry-run", usage=Usage())
