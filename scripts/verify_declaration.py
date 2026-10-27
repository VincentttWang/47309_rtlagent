#!/usr/bin/env python3
"""声明一致性自检：manifest / runtime_profiles / 启动脚本 / 实际服务 四方对齐。

用途：提交前跑一次，任何不一致直接非零退出。
    python3 scripts/verify_declaration.py
"""
from __future__ import annotations

import json
import os
import re
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FAIL: list[str] = []
WARN: list[str] = []


def ok(msg: str) -> None:
    print(f"  [ OK ] {msg}")


def bad(msg: str) -> None:
    FAIL.append(msg)
    print(f"  [FAIL] {msg}")


def warn(msg: str) -> None:
    WARN.append(msg)
    print(f"  [WARN] {msg}")


def load(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        bad(f"缺少文件: {path}")
        return {}
    except json.JSONDecodeError as error:
        bad(f"JSON 非法: {path} ({error})")
        return {}


def check_declared_vs_profile(manifest: dict, profile: dict) -> None:
    m, p = manifest.get("model", {}), profile.get("model", {})
    if m.get("name") != p.get("served_name"):
        bad(f"模型名不一致: manifest={m.get('name')!r} profile={p.get('served_name')!r}")
    else:
        ok(f"模型名一致: {m.get('name')}")
    if m.get("quantization") != p.get("quantization"):
        warn(f"量化字段写法不同: manifest={m.get('quantization')!r} profile={p.get('quantization')!r}")
    if m.get("revision") != p.get("revision"):
        bad(f"权重校验和不一致: manifest={m.get('revision')!r} profile={p.get('revision')!r}")
    else:
        ok(f"权重校验和: {m.get('revision')}")

    ctx = manifest.get("context", {})
    svc = profile.get("service", {})
    if ctx.get("max_model_len") != svc.get("max_model_len"):
        bad(f"上下文不一致: manifest={ctx.get('max_model_len')} profile={svc.get('max_model_len')}")
    else:
        ok(f"上下文一致: {ctx.get('max_model_len')}")

    if not isinstance(m.get("measured_vram_gb"), (int, float)):
        bad("manifest.model.measured_vram_gb 未填实测值")
    elif m["measured_vram_gb"] >= 32:
        bad(f"显存声明 {m['measured_vram_gb']} GB 超过 32 GB 上限")
    else:
        ok(f"显存声明 {m['measured_vram_gb']} GB < 32 GB")

    if manifest.get("serving", {}).get("backend") != "llamacpp":
        warn(f"后端声明为 {manifest.get('serving', {}).get('backend')!r}")


def check_serve_script(manifest: dict, profile: dict) -> None:
    script = ROOT / "serve" / "serve_llamacpp.sh"
    if not script.is_file():
        bad(f"缺少启动脚本: {script}")
        return
    text = script.read_text(encoding="utf-8")
    ctx_total = re.search(r'CTX_SIZE:-(\d+)', text)
    parallel = re.search(r'PARALLEL:-(\d+)', text)
    alias = re.search(r'--alias "\$MODEL_NAME"', text)
    gguf = re.search(r'MODEL_GGUF:-([^}]+)', text)

    if not (ctx_total and parallel):
        bad("serve_llamacpp.sh 未用 CTX_SIZE/PARALLEL 参数化")
        return
    per_slot = int(ctx_total.group(1)) // int(parallel.group(1))
    expected = manifest.get("context", {}).get("max_model_len")
    if per_slot != expected:
        bad(f"每槽上下文 {per_slot} != manifest.max_model_len {expected}（-c {ctx_total.group(1)} / -np {parallel.group(1)}）")
    else:
        ok(f"每槽上下文 {per_slot} 与 manifest 一致")
    if int(parallel.group(1)) != profile.get("service", {}).get("max_num_seqs"):
        bad(f"-np {parallel.group(1)} != profile.max_num_seqs {profile.get('service', {}).get('max_num_seqs')}")
    else:
        ok(f"-np {parallel.group(1)} 与 runtime_profiles 一致")
    if not alias:
        bad("serve_llamacpp.sh 缺 --alias（/v1/models 会返回权重路径，健康检查必失败）")
    else:
        ok("--alias 已指向 MODEL_NAME")
    if gguf and "Qwen3.8-27B-Q6_K.gguf" not in gguf.group(1):
        bad(f"默认 GGUF 路径可疑: {gguf.group(1).strip()}")
    if "127.0.0.1" not in text:
        warn("推理服务未绑定 127.0.0.1")


def check_live_service(manifest: dict) -> None:
    base = os.environ.get("LLM_BASE_URL", "http://127.0.0.1:8000/v1").rstrip("/")
    want = manifest.get("model", {}).get("name")
    try:
        with urllib.request.urlopen(base + "/models", timeout=5) as response:
            data = json.load(response)
    except OSError as error:
        warn(f"服务未启动，跳过在线校验（{error}）")
        return
    ids = [row.get("id") for row in data.get("data", []) if isinstance(row, dict)]
    if want in ids:
        ok(f"/v1/models 报告 id={want}")
    else:
        bad(f"/v1/models 报告 {ids}，与声明的 {want!r} 不符")


def check_generation_uniform(manifest: dict) -> None:
    gen = manifest.get("generation")
    if not isinstance(gen, dict) or not gen:
        bad("manifest.generation 为空：基线与方案将无法同源")
    else:
        ok(f"generation 统一声明: {json.dumps(gen, ensure_ascii=False)}")


def main() -> int:
    print("== 声明一致性自检 ==")
    manifest = load(ROOT / "manifest.json")
    profile = load(ROOT / "model" / "runtime_profiles.json")
    if not manifest or not profile:
        return 1
    print("[1] manifest vs runtime_profiles")
    check_declared_vs_profile(manifest, profile)
    print("[2] 启动脚本")
    check_serve_script(manifest, profile)
    print("[3] 生成配置")
    check_generation_uniform(manifest)
    print("[4] 在线服务")
    check_live_service(manifest)

    print("== 结果 ==")
    if FAIL:
        print(f"FAIL {len(FAIL)} 项，WARN {len(WARN)} 项")
        for item in FAIL:
            print("  - " + item)
        return 1
    print(f"全部通过（WARN {len(WARN)} 项）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
