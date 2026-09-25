"""全局配置：所有可调参数集中在此，便于赛后写 REPORT.md 时如实声明。

优先级：环境变量 / .env  >  代码默认值
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

# agent/agent/config.py -> parents[1] == <team_name>-agent/
PROJECT_ROOT = Path(__file__).resolve().parents[1]

load_dotenv(PROJECT_ROOT / ".env")

# 默认数据集：仓库内的 VerilogEval v2 (spec-to-rtl)
DEFAULT_DATASET_DIR = (
    PROJECT_ROOT.parent / "standard_data" / "verilog-eval" / "dataset_spec-to-rtl"
)
DEFAULT_OUTPUT_DIR = PROJECT_ROOT / "outputs"


def _get_bool(key: str, default: bool = False) -> bool:
    raw = os.getenv(key)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _get_float(key: str, default: float) -> float:
    raw = os.getenv(key)
    return float(raw) if raw not in (None, "") else default


def _get_int(key: str, default: int) -> int:
    raw = os.getenv(key)
    return int(raw) if raw not in (None, "") else default


def _split_list(raw: str | None) -> list[str]:
    """逗号分隔的环境变量解析为去空白非空列表。"""
    if not raw:
        return []
    return [x.strip() for x in raw.split(",") if x.strip()]


def _nonempty(values: list[str]) -> list[str]:
    return [v for v in values if v]


@dataclass
class LLMConfig:
    """大模型接入配置。base_url 兼容 OpenAI 协议即可，云端与本地 vLLM 通用。"""

    base_url: str = field(default_factory=lambda: os.getenv("LLM_BASE_URL", ""))
    api_key: str = field(default_factory=lambda: os.getenv("LLM_API_KEY", ""))
    # 密钥池：逗号分隔的多个 key。提供多个 key 时，并发请求会轮询分配，
    # 既提升吞吐也避免单 key 触发厂商限流。未设置 LLM_API_KEYS 时回退到单 api_key。
    api_keys: list[str] = field(
        default_factory=lambda: _split_list(os.getenv("LLM_API_KEYS")) or _nonempty([os.getenv("LLM_API_KEY", "")])
    )
    # 与 api_keys 配对的端点；长度不足时用 base_url 补齐（同一厂商多 key 场景）。
    base_urls: list[str] = field(
        default_factory=lambda: _split_list(os.getenv("LLM_BASE_URLS")) or _nonempty([os.getenv("LLM_BASE_URL", "")])
    )
    model: str = field(default_factory=lambda: os.getenv("LLM_MODEL", ""))

    temperature: float = field(default_factory=lambda: _get_float("LLM_TEMPERATURE", 0.2))
    top_p: float = field(default_factory=lambda: _get_float("LLM_TOP_P", 0.95))
    max_tokens: int = field(default_factory=lambda: _get_int("LLM_MAX_TOKENS", 4096))
    timeout: int = field(default_factory=lambda: _get_int("LLM_TIMEOUT", 120))

    # 上下文长度上限声明：赛题要求如实记录，此处为软性截断阈值（按字符粗估）
    max_prompt_chars: int = field(default_factory=lambda: _get_int("LLM_MAX_PROMPT_CHARS", 24000))

    dry_run: bool = field(default_factory=lambda: _get_bool("DRY_RUN", False))

    # 是否绕过系统代理。国内端点（如硅基流动）直连更快更稳；
    # 实测经本地代理时单次调用约 8s，直连约 2.7s，且代理偶发 502。
    disable_proxy: bool = field(default_factory=lambda: _get_bool("LLM_DISABLE_PROXY", True))

    def validate(self) -> None:
        """真实调用前的自检。dry-run 模式允许留空。"""
        if self.dry_run:
            return
        missing = [
            name
            for name, value in (
                ("LLM_BASE_URL", self.base_url),
                ("LLM_MODEL", self.model),
            )
            if not value
        ]
        if not any(self.api_keys):
            missing.append("LLM_API_KEY(S)")
        if missing:
            raise RuntimeError(
                "缺少大模型配置："
                + ", ".join(missing)
                + "。请在 .env 中填写（可从 .env.example 复制），或设置 DRY_RUN=1 先跑通流程。"
            )


@dataclass
class RunConfig:
    """批量运行参数。"""

    concurrency: int = field(default_factory=lambda: _get_int("CONCURRENCY", 4))
    dataset_dir: Path = field(default_factory=lambda: Path(os.getenv("DATASET_DIR", DEFAULT_DATASET_DIR)))
    output_dir: Path = field(default_factory=lambda: Path(os.getenv("OUTPUT_DIR", DEFAULT_OUTPUT_DIR)))
    # 单题最大修复轮次：接入 iverilog 校验后按需开启
    max_repair_rounds: int = field(default_factory=lambda: _get_int("MAX_REPAIR_ROUNDS", 0))
    # 评测标签：用于区分不同模型/配置的结果目录，默认与 mode 同名
    tag: str = field(default_factory=lambda: os.getenv("RUN_TAG", ""))
    # 写码提示词语言：zh（中文）| en（英文）
    spec_lang: str = field(default_factory=lambda: os.getenv("SPEC_LANG", "zh"))
    # 本地校验后端：iverilog（开发期快速近似，默认）| vivado（赛题正式判定）
    verify_backend: str = field(default_factory=lambda: os.getenv("VERIFY_BACKEND", "iverilog"))
    # Vivado 2026.1 的 bin 目录（verify_backend=vivado 时必需）
    vivado_bin_dir: str = field(default_factory=lambda: os.getenv("VIVADO_BIN_DIR", ""))
