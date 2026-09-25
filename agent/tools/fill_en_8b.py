"""补齐 8B-en 缺失的 3 题（002/004/006），并合并回 summary_8b-en.json。

根因修复：8B 思考链 read 步 150-300s > 默认 LLM_TIMEOUT=120s，导致请求在读到一半就被客户端超时丢弃。
此处把 LLM_TIMEOUT 提到 600s，concurrency=1（单 key 串行），避免再触发 ReadTimeout。
"""
import json
import os
import sys
from pathlib import Path

# 必须在构造 config 之前设置环境变量
os.environ["LLM_BASE_URL"] = "https://api.siliconflow.cn/v1"
# LLM_API_KEY 仅从 .env 读取（import agent.config 时自动 load_dotenv），不在源码硬编码密钥
os.environ["LLM_MODEL"] = "Qwen/Qwen3-8B"
os.environ["LLM_TEMPERATURE"] = "0"
os.environ["LLM_MAX_TOKENS"] = "8192"
os.environ["LLM_TIMEOUT"] = "600"          # 关键：思考链 read 步很长，必须放宽
os.environ["LLM_DISABLE_PROXY"] = "1"

AGENT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(AGENT_DIR))

from agent.config import RunConfig, LLMConfig, DEFAULT_OUTPUT_DIR  # noqa: E402
from agent.runner import run_batch  # noqa: E402

FILL = ["Prob002_m2014_q4i", "Prob004_vector2", "Prob006_vectorr"]
TAG_OLD = "8b-en"
TAG_FILL = "8b-en-fill"

run_cfg = RunConfig()
run_cfg.concurrency = 1
run_cfg.tag = TAG_FILL
run_cfg.spec_lang = "en"
llm_cfg = LLMConfig()  # 读取上面设置的环境变量

print(f"开始补跑 en 缺失 {len(FILL)} 题（timeout=600, concurrency=1）...")
results = run_batch(
    FILL, run_cfg=run_cfg, llm_cfg=llm_cfg, mode="agent", do_verify=True, spec_lang="en"
)
for r in results:
    st = r.verify.get("stage", "-") if not r.error else "ERROR"
    print(f"  {r.problem}: {st}" + (f" ({r.error})" if r.error else ""))

# ---- 合并回 summary_8b-en.json ----
out = DEFAULT_OUTPUT_DIR
old_path = out / f"summary_{TAG_OLD}.json"
fill_path = out / f"summary_{TAG_FILL}.json"
old = json.loads(old_path.read_text(encoding="utf-8"))
fill = json.loads(fill_path.read_text(encoding="utf-8"))

by_name = {r["problem"]: r for r in old["results"]}
for r in fill["results"]:
    by_name[r["problem"]] = r
merged_results = [by_name[n] for n in sorted(by_name)]  # Prob001..Prob006 升序


def verify_stats(results):
    verified = [r for r in results if r.get("verify", {}).get("stage")]
    if not verified:
        return {}
    total = len(verified)
    compiled = sum(1 for r in verified if r["verify"].get("compiled"))
    passed = sum(1 for r in verified if r["verify"].get("stage") == "pass")
    return {
        "verified": total,
        "compiled": compiled,
        "passed": passed,
        "compile_rate": round(compiled / total, 4),
        "pass_rate": round(passed / total, 4),
        "total_repair_rounds": sum(r.get("repair_rounds", 0) for r in results),
    }


ok = [r for r in merged_results if not r.get("error") and r.get("code_path")]
merged = {
    "mode": old.get("mode", "agent"),
    "model": old.get("model") or fill.get("model"),
    "generated_at": fill.get("generated_at"),
    "total": len(merged_results),
    "succeeded": len(ok),
    "failed": len(merged_results) - len(ok),
    "total_elapsed_sec": round(sum(r.get("total_elapsed_sec", 0) for r in merged_results), 3),
    "total_tokens": sum(r.get("total_tokens", 0) for r in merged_results),
    "verify": verify_stats(merged_results),
    "results": merged_results,
}
out.joinpath(f"summary_{TAG_OLD}.json").write_text(
    json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8"
)
print(f"\n合并完成：{merged['verify']}  失败题={merged['failed']}")
print(f"已写回 {out / f'summary_{TAG_OLD}.json'}")
