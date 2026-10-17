"""Offline GPT-OSS/default or retained AWQ service, with local asset checks."""
from __future__ import annotations

import json
import hashlib
import os
from pathlib import Path

from fpga_agent.provenance import selected_service_profile


def memory_utilization(environ, total_bytes: int) -> str:
    budget = float(environ.get("VRAM_BUDGET_GB", "30"))
    if not 0 < budget <= 32 or total_bytes <= 0:
        raise ValueError("VRAM_BUDGET_GB must be positive and at most 32")
    total_gib = total_bytes / 2**30
    explicit = environ.get("GPU_MEMORY_UTILIZATION")
    fraction = float(explicit) if explicit else min(0.90, budget / total_gib)
    if not 0 < fraction < 1 or fraction * total_gib > budget + 0.001:
        raise ValueError("GPU_MEMORY_UTILIZATION exceeds the VRAM budget; unset it to derive from card size")
    # Round down to avoid exceeding the declared budget through formatting.
    return str(int(fraction * 10000) / 10000)


def service_command(environ, *, total_bytes: int | None = None) -> list[str]:
    profile = selected_service_profile(environ)
    service = profile["service"]
    context_length=int(environ.get("MAX_MODEL_LEN",str(service['max_model_len'])))
    manifest=json.loads((Path(__file__).resolve().parents[2]/'manifest.json').read_text(encoding='utf-8'))
    context=manifest['context']
    required=context['baseline_max_output_tokens']+context['prompt_reserve_tokens']
    if context_length<required:
        raise ValueError(f'Model context {context_length} cannot fit baseline output plus prompt reserve ({required})')
    model_dir = environ.get("MODEL_DIR", "/workspace/models/" + profile["model"]["served_name"])
    memory = memory_utilization(environ, total_bytes) if total_bytes is not None else environ.get("GPU_MEMORY_UTILIZATION")
    if not model_dir or not memory:
        raise ValueError("Set MODEL_DIR and measured GPU_MEMORY_UTILIZATION explicitly")
    if not 0 < float(memory) < 1:
        raise ValueError("GPU_MEMORY_UTILIZATION must be between 0 and 1")
    config_file = Path(model_dir) / "config.json"
    model_config = json.loads(config_file.read_text(encoding="utf-8"))
    quantization = model_config.get("quantization_config", {}).get("quant_method", "").lower()
    if quantization != service["quantization"]:
        raise ValueError(f"Weights declare {quantization!r}, but selected profile requires {service['quantization']!r}")
    command = ["vllm", "serve", model_dir, "--served-model-name", environ.get("MODEL_NAME", profile["model"]["served_name"]),
            "--host", "127.0.0.1", "--port", environ.get("PORT", "8000"),
            "--dtype", service["dtype"], "--quantization", service["quantization"],
            "--reasoning-parser", service["reasoning_parser"],
            "--max-model-len", str(context_length),
            "--max-num-seqs", str(service["max_num_seqs"]), "--gpu-memory-utilization", memory,
            "--enforce-eager"]
    if "enable_thinking" in service:
        command += ["--default-chat-template-kwargs", json.dumps({"enable_thinking": service["enable_thinking"]})]
    return command


def local_service_environment(environ) -> dict:
    env = dict(environ)
    model = selected_service_profile(env)["model"]["served_name"]
    if model == "gpt-oss-20b":
        bundled = Path(__file__).resolve().parents[2] / "serve" / "tiktoken"
        manifest = json.loads((bundled / "sources.json").read_text(encoding="utf-8"))["files"]
        table_dir = Path(env.get("TIKTOKEN_ENCODINGS_BASE", str(bundled)))
        cache_dir = Path(env.get("TIKTOKEN_RS_CACHE_DIR", str(table_dir)))
        for folder in (table_dir, cache_dir):
            for name in ("o200k_base.tiktoken", "cl100k_base.tiktoken"):
                file = folder / name
                if not file.is_file() or file.stat().st_size == 0:
                    raise ValueError(f"Missing local Harmony vocabulary: {file}; prepare before offline startup")
                if hashlib.sha256(file.read_bytes()).hexdigest() != manifest[name]["sha256"]:
                    raise ValueError(f"Harmony vocabulary checksum mismatch: {file}")
        env["TIKTOKEN_ENCODINGS_BASE"] = str(table_dir)
        env["TIKTOKEN_RS_CACHE_DIR"] = str(cache_dir)
    env["HF_HUB_OFFLINE"] = "1"
    env["TRANSFORMERS_OFFLINE"] = "1"
    return env


if __name__ == "__main__":
    os.environ.setdefault("HIP_VISIBLE_DEVICES", "0")
    os.environ.update(local_service_environment(os.environ))
    import torch
    command = service_command(os.environ, total_bytes=torch.cuda.get_device_properties(0).total_memory)
    print(json.dumps({"offline_service_command": command, "weight_revision": "unverified"}), flush=True)
    os.execvp(command[0], command)
