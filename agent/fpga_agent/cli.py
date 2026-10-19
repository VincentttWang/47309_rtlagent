from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from fpga_agent.agent import run_agent
from fpga_agent.benchmark import BenchmarkConfig, run_benchmark
from fpga_agent.config import resolve_vivado_tools, vivado_tool_metadata
from fpga_agent.candidate import CandidateLedger
from fpga_agent.controller import ControllerConfig, run_controller
from fpga_agent.evaluation import score_candidate_with_private_oracle
from fpga_agent.generation import GenerationConfig, run_baseline
from fpga_agent.llm import OpenAICompatibleClient
from fpga_agent.knowledge import VivadoKnowledgeBase
from fpga_agent.rtl_checks import check_candidate
from fpga_agent.repair import LLMRepairProvider, RepairModelConfig
from fpga_agent.verilog_eval import VerilogEvalDataset
from fpga_agent.vivado import verify_rtl


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="fpga-agent")
    subparsers = parser.add_subparsers(dest="command", required=True)

    verify = subparsers.add_parser("verify", help="Compile, simulate, and synthesize RTL")
    verify.add_argument("--rtl", type=Path, required=True)
    verify.add_argument("--tb", type=Path, required=True)
    verify.add_argument(
        "--support",
        type=Path,
        action="append",
        default=[],
        help="Additional design file used only for compilation/simulation",
    )
    verify.add_argument("--top", required=True, help="Design top module")
    verify.add_argument("--tb-top", required=True, help="Testbench top module")
    verify.add_argument("--out", type=Path, required=True)
    verify.add_argument("--task-id", default="manual")
    verify.add_argument("--vivado-bin-dir", type=Path)
    verify.add_argument("--part", default="xczu3eg-sbva484-1-e")
    verify.add_argument(
        "--clock",
        default="auto",
        help="Clock port name, 'auto' for common-name detection, or an empty string for none",
    )
    verify.add_argument("--clock-period-ns", type=float, default=5.0)
    verify.add_argument(
        "--timescale",
        default="auto",
        help="xelab default timescale, 'auto' reads the testbench, empty disables",
    )
    verify.add_argument("--pass-marker")
    verify.add_argument(
        "--sim-fail-regex",
        action="append",
        help="Override simulation failure detection with one or more regexes",
    )
    verify.add_argument("--compile-timeout", type=float, default=120.0)
    verify.add_argument("--simulation-timeout", type=float, default=120.0)
    verify.add_argument("--synthesis-timeout", type=float, default=600.0)
    verify.add_argument("--total-timeout", type=float)

    smoke = subparsers.add_parser(
        "verilog-eval-smoke",
        help="Validate the harness with a known-correct VerilogEval reference",
    )
    smoke.add_argument("--dataset-dir", type=Path, required=True)
    smoke.add_argument("--task-id", default="Prob001_zero")
    smoke.add_argument("--out", type=Path, required=True)
    smoke.add_argument("--vivado-bin-dir", type=Path)
    smoke.add_argument("--part", default="xczu3eg-sbva484-1-e")
    smoke.add_argument("--synthesis-timeout", type=float, default=600.0)

    baseline = subparsers.add_parser(
        "baseline",
        help="Generate once from the original task without verification or retry",
    )
    baseline.add_argument("--dataset-dir", type=Path, required=True)
    baseline.add_argument("--task-id", required=True)
    baseline.add_argument("--out", type=Path, required=True)
    baseline.add_argument("--model", required=True)
    baseline.add_argument("--base-url", default="http://127.0.0.1:11434/v1")
    baseline.add_argument("--api-key-env", default="LOCAL_LLM_API_KEY")
    baseline.add_argument("--temperature", type=float, default=0.0)
    baseline.add_argument("--top-p", type=float, default=0.01)
    baseline.add_argument("--max-tokens", type=int, default=4096)
    baseline.add_argument("--seed", type=int, default=0)
    baseline.add_argument(
        "--reasoning-effort",
        choices=("none", "low", "medium", "high"),
    )
    baseline.add_argument("--model-timeout", type=float, default=300.0)

    check = subparsers.add_parser(
        "check-candidate",
        help="Run deterministic interface and structure checks without Vivado",
    )
    check.add_argument("--dataset-dir", type=Path, required=True)
    check.add_argument("--task-id", required=True)
    check.add_argument("--candidate", type=Path, required=True)
    check.add_argument("--out", type=Path)

    evaluate = subparsers.add_parser(
        "verilog-eval-verify",
        help="Check and fully verify one candidate against a private VerilogEval bundle",
    )
    evaluate.add_argument("--dataset-dir", type=Path, required=True)
    evaluate.add_argument("--task-id", required=True)
    evaluate.add_argument("--candidate", type=Path, required=True)
    evaluate.add_argument("--out", type=Path, required=True)
    evaluate.add_argument("--vivado-bin-dir", type=Path)
    evaluate.add_argument("--part", default="xczu3eg-sbva484-1-e")
    evaluate.add_argument("--clock-period-ns", type=float, default=5.0)
    evaluate.add_argument("--compile-timeout", type=float, default=120.0)
    evaluate.add_argument("--simulation-timeout", type=float, default=120.0)
    evaluate.add_argument("--synthesis-timeout", type=float, default=600.0)
    evaluate.add_argument("--total-timeout", type=float)

    controller = subparsers.add_parser(
        "run-candidate",
        help="Run the bounded controller from an externally supplied candidate",
    )
    controller.add_argument("--dataset-dir", type=Path, required=True)
    controller.add_argument("--task-id", required=True)
    controller.add_argument("--candidate", type=Path, required=True)
    controller.add_argument("--out", type=Path, required=True)
    controller.add_argument("--vivado-bin-dir", type=Path)
    controller.add_argument(
        "--knowledge-base",
        type=Path,
        default=Path(__file__).parents[2] / "knowledge" / "vivado_errors.json",
    )
    controller.add_argument("--part", default="xczu3eg-sbva484-1-e")
    controller.add_argument("--clock-period-ns", type=float, default=5.0)
    controller.add_argument("--max-rounds", type=int, default=3)
    controller.add_argument("--max-duplicate-retries", type=int, default=2)
    controller.add_argument("--total-timeout", type=float, default=900.0)
    controller.add_argument("--compile-timeout", type=float, default=120.0)
    controller.add_argument("--simulation-timeout", type=float, default=120.0)
    controller.add_argument("--synthesis-timeout", type=float, default=600.0)
    controller.add_argument("--agent-synthesis", action="store_true",
                            help="Opt in to Agent delivery synthesis; final independent grading is unchanged.")
    controller.add_argument(
        "--repair-model",
        help="Enable model repair with this OpenAI-compatible model name",
    )
    controller.add_argument("--base-url", default="http://127.0.0.1:11434/v1")
    controller.add_argument("--api-key-env", default="LOCAL_LLM_API_KEY")
    controller.add_argument("--repair-temperature", type=float, default=0.0)
    controller.add_argument("--repair-top-p", type=float, default=0.01)
    controller.add_argument("--repair-max-tokens", type=int, default=2048)
    controller.add_argument("--repair-seed", type=int, default=0)
    controller.add_argument(
        "--repair-reasoning-effort",
        choices=("none", "low", "medium", "high"),
        default="none",
    )
    controller.add_argument(
        "--repair-reasoning-mode",
        choices=("off", "adaptive", "always"),
        default="off",
    )
    controller.add_argument(
        "--repair-planning-effort",
        choices=("none", "low", "medium", "high"),
        default="none",
    )
    controller.add_argument("--repair-planning-max-tokens", type=int, default=192)
    controller.add_argument("--repair-planning-timeout", type=float, default=75.0)
    controller.add_argument("--repair-complexity-threshold", type=int, default=2)
    controller.add_argument("--model-timeout", type=float, default=300.0)

    agent = subparsers.add_parser(
        "agent",
        help="Generate, verify, repair, and return the best RTL under one time budget",
    )
    agent.add_argument("--dataset-dir", type=Path, required=True)
    agent.add_argument("--task-id", required=True)
    agent.add_argument("--out", type=Path, required=True)
    agent.add_argument("--model", required=True)
    agent.add_argument("--base-url", default="http://127.0.0.1:11434/v1")
    agent.add_argument("--api-key-env", default="LOCAL_LLM_API_KEY")
    agent.add_argument("--vivado-bin-dir", type=Path)
    agent.add_argument(
        "--knowledge-base",
        type=Path,
        default=Path(__file__).parents[2] / "knowledge" / "vivado_errors.json",
    )
    agent.add_argument("--part", default="xczu3eg-sbva484-1-e")
    agent.add_argument("--clock-period-ns", type=float, default=5.0)
    agent.add_argument("--max-rounds", type=int, default=3)
    agent.add_argument("--max-duplicate-retries", type=int, default=2)
    agent.add_argument("--total-timeout", type=float, default=900.0)
    agent.add_argument("--compile-timeout", type=float, default=120.0)
    agent.add_argument("--simulation-timeout", type=float, default=120.0)
    agent.add_argument("--synthesis-timeout", type=float, default=600.0)
    agent.add_argument("--agent-synthesis", action="store_true",
                       help="Opt in to Agent delivery synthesis (default: disabled).")
    agent.add_argument("--temperature", type=float, default=0.0)
    agent.add_argument("--top-p", type=float, default=0.01)
    agent.add_argument("--max-tokens", type=int, default=2048)
    agent.add_argument("--seed", type=int, default=0)
    agent.add_argument(
        "--reasoning-effort",
        choices=("none", "low", "medium", "high"),
        default="none",
    )
    agent.add_argument(
        "--reasoning-mode",
        choices=("off", "adaptive", "always"),
        default="off",
    )
    agent.add_argument(
        "--planning-effort",
        choices=("none", "low", "medium", "high"),
        default="none",
    )
    agent.add_argument("--planning-max-tokens", type=int, default=192)
    agent.add_argument("--planning-timeout", type=float, default=75.0)
    agent.add_argument("--complexity-threshold", type=int, default=2)
    agent.add_argument("--read-routing", choices=("hybrid", "script"), default="hybrid")
    agent.add_argument("--reading-max-tokens", type=int, default=4096)
    agent.add_argument("--disable-self-test", action="store_true")
    agent.add_argument("--enable-model-self-test", action="store_true", help="Experimental model-generated self-tests (default: deterministic public checks only)")
    agent.add_argument("--self-test-max-tokens", type=int, default=4096)
    agent.add_argument("--self-test-timeout", type=float, default=300.0)
    agent.add_argument("--model-timeout", type=float, default=300.0)

    benchmark = subparsers.add_parser(
        "benchmark",
        help="Run resumable baseline/agent batches with ETA and live summaries",
    )
    benchmark.add_argument("--dataset-dir", type=Path, required=True)
    benchmark.add_argument("--out", type=Path, required=True)
    benchmark.add_argument("--model", required=True)
    benchmark.add_argument(
        "--mode", choices=("baseline", "agent", "both"), default="both"
    )
    benchmark.add_argument(
        "--tasks",
        type=int,
        default=10,
        help="Number of dataset tasks to run; 0 means all tasks",
    )
    benchmark.add_argument(
        "--task-id",
        action="append",
        help="Run an explicit task; repeat this option for multiple tasks",
    )
    benchmark.add_argument(
        "--rerun-failed",
        action="store_true",
        help="Rerun completed failures/errors while preserving old attempt directories",
    )
    benchmark.add_argument("--base-url", default="http://127.0.0.1:11434/v1")
    benchmark.add_argument("--api-key-env", default="LOCAL_LLM_API_KEY")
    benchmark.add_argument("--vivado-bin-dir", type=Path)
    benchmark.add_argument(
        "--knowledge-base",
        type=Path,
        default=Path(__file__).parents[2] / "knowledge" / "vivado_errors.json",
    )
    benchmark.add_argument("--part", default="xczu3eg-sbva484-1-e")
    benchmark.add_argument("--clock-period-ns", type=float, default=5.0)
    benchmark.add_argument("--max-rounds", type=int, default=3)
    benchmark.add_argument("--max-duplicate-retries", type=int, default=2)
    benchmark.add_argument("--total-timeout", type=float, default=900.0)
    benchmark.add_argument("--compile-timeout", type=float, default=120.0)
    benchmark.add_argument("--simulation-timeout", type=float, default=120.0)
    benchmark.add_argument("--synthesis-timeout", type=float, default=600.0)
    benchmark.add_argument("--agent-synthesis", action="store_true",
                           help="Enable Agent delivery synthesis, not the independent grading stage.")
    benchmark.add_argument("--temperature", type=float, default=0.0)
    benchmark.add_argument("--top-p", type=float, default=0.01)
    benchmark.add_argument("--max-tokens", type=int, default=2048)
    benchmark.add_argument("--seed", type=int, default=0)
    benchmark.add_argument(
        "--reasoning-effort",
        choices=("none", "low", "medium", "high"),
        default="none",
    )
    benchmark.add_argument(
        "--reasoning-mode",
        choices=("off", "adaptive", "always"),
        default="off",
    )
    benchmark.add_argument(
        "--planning-effort",
        choices=("none", "low", "medium", "high"),
        default="none",
    )
    benchmark.add_argument("--planning-max-tokens", type=int, default=192)
    benchmark.add_argument("--planning-timeout", type=float, default=75.0)
    benchmark.add_argument("--complexity-threshold", type=int, default=2)
    benchmark.add_argument("--read-routing", choices=("hybrid", "script"), default="hybrid")
    benchmark.add_argument("--reading-max-tokens", type=int, default=4096)
    benchmark.add_argument("--disable-self-test", action="store_true")
    benchmark.add_argument("--enable-model-self-test", action="store_true", help="Experimental model-generated self-tests")
    benchmark.add_argument("--self-test-max-tokens", type=int, default=4096)
    benchmark.add_argument("--self-test-timeout", type=float, default=300.0)
    benchmark.add_argument("--model-timeout", type=float, default=300.0)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "verify":
        tools = resolve_vivado_tools(args.vivado_bin_dir)
        result = verify_rtl(
            tools=tools,
            rtl_file=args.rtl,
            testbench_file=args.tb,
            support_files=args.support,
            design_top=args.top,
            testbench_top=args.tb_top,
            run_dir=args.out.resolve(),
            task_id=args.task_id,
            part=args.part,
            clock_name=args.clock or None,
            clock_period_ns=args.clock_period_ns,
            simulation_timescale=args.timescale or None,
            pass_marker=args.pass_marker,
            **(
                {"simulation_fail_patterns": tuple(args.sim_fail_regex)}
                if args.sim_fail_regex
                else {}
            ),
            compile_timeout=args.compile_timeout,
            simulation_timeout=args.simulation_timeout,
            synthesis_timeout=args.synthesis_timeout,
            total_timeout=args.total_timeout,
        )
        print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
        return 0 if result.passed else 1
    if args.command == "verilog-eval-smoke":
        dataset = VerilogEvalDataset(args.dataset_dir)
        bundle = dataset.load(args.task_id)
        run_dir = args.out.resolve()
        candidate = bundle.materialize_reference_candidate(run_dir / "candidate.sv")
        testbench = bundle.materialize_vivado_testbench(run_dir / "testbench_vivado.sv")
        bundle.public.write_json(run_dir / "public_task.json")
        tools = resolve_vivado_tools(args.vivado_bin_dir)
        result = verify_rtl(
            tools=tools,
            rtl_file=candidate,
            testbench_file=testbench,
            support_files=[bundle.reference_rtl],
            design_top=bundle.public.design_top,
            testbench_top=bundle.testbench_top,
            run_dir=run_dir,
            task_id=bundle.public.task_id,
            part=args.part,
            clock_name="auto",
            pass_marker="Mismatches: 0 in",
            simulation_fail_patterns=(
                r"(?mi)^Mismatches:\s*[1-9]\d*\s+in\s+\d+\s+samples",
                r"(?m)^TIMEOUT\s*$",
                r"\$fatal",
            ),
            synthesis_timeout=args.synthesis_timeout,
        )
        print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
        return 0 if result.passed else 1
    if args.command == "baseline":
        task = VerilogEvalDataset(args.dataset_dir).load(args.task_id).public
        client = OpenAICompatibleClient(
            base_url=args.base_url,
            api_key=os.environ.get(args.api_key_env),
            timeout_seconds=args.model_timeout,
        )
        candidate = run_baseline(
            task=task,
            client=client,
            config=GenerationConfig(
                model=args.model,
                temperature=args.temperature,
                top_p=args.top_p,
                max_tokens=args.max_tokens,
                seed=args.seed,
                reasoning_effort=args.reasoning_effort,
            ),
            run_dir=args.out.resolve(),
        )
        print(json.dumps({"candidate_file": str(candidate)}, ensure_ascii=False))
        return 0
    if args.command == "check-candidate":
        task = VerilogEvalDataset(args.dataset_dir).load(args.task_id).public
        source = args.candidate.read_text(encoding="utf-8", errors="replace")
        result = check_candidate(source, task.prompt, task.design_top)
        if args.out:
            result.write_json(args.out.resolve())
        print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
        return 0 if result.passed else 1
    if args.command == "verilog-eval-verify":
        bundle = VerilogEvalDataset(args.dataset_dir).load(args.task_id)
        tools = resolve_vivado_tools(args.vivado_bin_dir)
        result = score_candidate_with_private_oracle(
            bundle=bundle,
            candidate_file=args.candidate,
            run_dir=args.out.resolve(),
            tools=tools,
            part=args.part,
            clock_period_ns=args.clock_period_ns,
            compile_timeout=args.compile_timeout,
            simulation_timeout=args.simulation_timeout,
            synthesis_timeout=args.synthesis_timeout,
            total_timeout=args.total_timeout,
        )
        CandidateLedger(args.out.resolve()).record(
            round_index=0,
            origin="external_candidate",
            candidate_file=args.out.resolve() / "candidate.sv",
            evaluation=result,
        )
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result["passed"] else 1
    if args.command == "run-candidate":
        bundle = VerilogEvalDataset(args.dataset_dir).load(args.task_id)
        tools = resolve_vivado_tools(args.vivado_bin_dir)
        repair_provider = None
        if args.repair_model:
            repair_provider = LLMRepairProvider(
                client=OpenAICompatibleClient(
                    base_url=args.base_url,
                    api_key=os.environ.get(args.api_key_env),
                    timeout_seconds=args.model_timeout,
                ),
                config=RepairModelConfig(
                    model=args.repair_model,
                    temperature=args.repair_temperature,
                    top_p=args.repair_top_p,
                    max_tokens=args.repair_max_tokens,
                    seed=args.repair_seed,
                    reasoning_effort=args.repair_reasoning_effort,
                    reasoning_mode=args.repair_reasoning_mode,
                    planning_effort=args.repair_planning_effort,
                    planning_max_tokens=args.repair_planning_max_tokens,
                    planning_timeout_seconds=args.repair_planning_timeout,
                    complexity_threshold=args.repair_complexity_threshold,
                ),
                artifact_dir=args.out.resolve() / "model_repairs",
            )
        result = run_controller(
            task=bundle.public,
            initial_candidate_file=args.candidate,
            run_dir=args.out.resolve(),
            tools=tools,
            config=ControllerConfig(
                max_rounds=args.max_rounds,
                max_duplicate_retries=args.max_duplicate_retries,
                total_timeout_seconds=args.total_timeout,
                compile_timeout_seconds=args.compile_timeout,
                simulation_timeout_seconds=args.simulation_timeout,
                synthesis_timeout_seconds=args.synthesis_timeout,
                synthesize_on_delivery=args.agent_synthesis,
                part=args.part,
                clock_period_ns=args.clock_period_ns,
            ),
            knowledge_base=VivadoKnowledgeBase.from_json(args.knowledge_base),
            repair_provider=repair_provider,
        )
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result["passed"] else 1
    if args.command == "agent":
        bundle = VerilogEvalDataset(args.dataset_dir).load(args.task_id)
        tools = resolve_vivado_tools(args.vivado_bin_dir)
        result = run_agent(
            task=bundle.public,
            run_dir=args.out.resolve(),
            tools=tools,
            client=OpenAICompatibleClient(
                base_url=args.base_url,
                api_key=os.environ.get(args.api_key_env),
                timeout_seconds=args.model_timeout,
            ),
            generation_config=GenerationConfig(
                model=args.model,
                temperature=args.temperature,
                top_p=args.top_p,
                max_tokens=args.max_tokens,
                seed=args.seed,
                reasoning_effort=args.reasoning_effort,
                reasoning_mode=args.reasoning_mode,
                planning_effort=args.planning_effort,
                planning_max_tokens=args.planning_max_tokens,
                planning_timeout_seconds=args.planning_timeout,
                complexity_threshold=args.complexity_threshold,
                read_routing=args.read_routing,
                reading_max_tokens=args.reading_max_tokens,
                self_test_enabled=not args.disable_self_test,
                model_self_test_enabled=args.enable_model_self_test,
                self_test_max_tokens=args.self_test_max_tokens,
                self_test_timeout_seconds=args.self_test_timeout,
            ),
            controller_config=ControllerConfig(
                max_rounds=args.max_rounds,
                max_duplicate_retries=args.max_duplicate_retries,
                total_timeout_seconds=args.total_timeout,
                compile_timeout_seconds=args.compile_timeout,
                simulation_timeout_seconds=args.simulation_timeout,
                synthesis_timeout_seconds=args.synthesis_timeout,
                synthesize_on_delivery=args.agent_synthesis,
                part=args.part,
                clock_period_ns=args.clock_period_ns,
            ),
            knowledge_base=VivadoKnowledgeBase.from_json(args.knowledge_base),
        )
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result["passed"] else 1
    if args.command == "benchmark":
        if args.tasks < 0:
            raise ValueError("--tasks must be zero or positive")
        dataset = VerilogEvalDataset(args.dataset_dir)
        available = dataset.task_ids()
        if args.task_id:
            unknown = sorted(set(args.task_id) - set(available))
            if unknown:
                raise ValueError("Unknown task id(s): " + ", ".join(unknown))
            task_ids = list(dict.fromkeys(args.task_id))
        else:
            task_ids = available if args.tasks == 0 else available[: args.tasks]
        modes = ("baseline", "agent") if args.mode == "both" else (args.mode,)
        tools = resolve_vivado_tools(args.vivado_bin_dir)
        client = OpenAICompatibleClient(
            base_url=args.base_url,
            api_key=os.environ.get(args.api_key_env),
            timeout_seconds=args.model_timeout,
        )
        generation_config = GenerationConfig(
            model=args.model,
            temperature=args.temperature,
            top_p=args.top_p,
            max_tokens=args.max_tokens,
            seed=args.seed,
            reasoning_effort=args.reasoning_effort,
            reasoning_mode=args.reasoning_mode,
            planning_effort=args.planning_effort,
            planning_max_tokens=args.planning_max_tokens,
            planning_timeout_seconds=args.planning_timeout,
            complexity_threshold=args.complexity_threshold,
            read_routing=args.read_routing,
            reading_max_tokens=args.reading_max_tokens,
            self_test_enabled=not args.disable_self_test,
            model_self_test_enabled=args.enable_model_self_test,
            self_test_max_tokens=args.self_test_max_tokens,
            self_test_timeout_seconds=args.self_test_timeout,
        )
        controller_config = ControllerConfig(
            max_rounds=args.max_rounds,
            max_duplicate_retries=args.max_duplicate_retries,
            total_timeout_seconds=args.total_timeout,
            compile_timeout_seconds=args.compile_timeout,
            simulation_timeout_seconds=args.simulation_timeout,
            synthesis_timeout_seconds=args.synthesis_timeout,
            synthesize_on_delivery=args.agent_synthesis,
            part=args.part,
            clock_period_ns=args.clock_period_ns,
        )
        knowledge_base = VivadoKnowledgeBase.from_json(args.knowledge_base)

        def run_job(task_id: str, mode: str, attempt_dir: Path) -> dict:
            bundle = dataset.load(task_id)
            if mode == "agent":
                result = run_agent(
                    task=bundle.public,
                    run_dir=attempt_dir,
                    tools=tools,
                    client=client,
                    generation_config=generation_config,
                    controller_config=controller_config,
                    knowledge_base=knowledge_base,
                )
                final_rtl = result.get("final_rtl_file")
                if not final_rtl:
                    return {
                        "passed": False,
                        "termination_reason": result["termination_reason"],
                        "result_file": str(
                            (attempt_dir / "agent_result.json").resolve()
                        ),
                        "agent": result,
                    }
                scoring_dir = attempt_dir / "final_private_score"
                final_score = score_candidate_with_private_oracle(
                    bundle=bundle,
                    candidate_file=Path(final_rtl),
                    run_dir=scoring_dir,
                    tools=tools,
                    part=args.part,
                    clock_period_ns=args.clock_period_ns,
                    compile_timeout=args.compile_timeout,
                    simulation_timeout=args.simulation_timeout,
                    synthesis_timeout=args.synthesis_timeout,
                    total_timeout=args.total_timeout,
                )
                return {
                    "passed": final_score["passed"],
                    "termination_reason": final_score["stop_reason"],
                    "result_file": str(
                        (scoring_dir / "evaluation.json").resolve()
                    ),
                    "agent": result,
                    "final_private_score": final_score,
                }

            generation_dir = attempt_dir / "generation"
            candidate = run_baseline(
                task=bundle.public,
                client=client,
                config=generation_config,
                run_dir=generation_dir,
            )
            evaluation_dir = attempt_dir / "evaluation"
            evaluation = score_candidate_with_private_oracle(
                bundle=bundle,
                candidate_file=candidate,
                run_dir=evaluation_dir,
                tools=tools,
                part=args.part,
                clock_period_ns=args.clock_period_ns,
                compile_timeout=args.compile_timeout,
                simulation_timeout=args.simulation_timeout,
                synthesis_timeout=args.synthesis_timeout,
                total_timeout=args.total_timeout,
            )
            return {
                "passed": evaluation["passed"],
                "termination_reason": evaluation["stop_reason"],
                "result_file": str((evaluation_dir / "evaluation.json").resolve()),
                "evaluation": evaluation,
            }

        run_metadata = {
            "model": args.model,
            "base_url": args.base_url,
            "temperature": args.temperature,
            "top_p": args.top_p,
            "max_tokens": args.max_tokens,
            "seed": args.seed,
            "reasoning_effort": args.reasoning_effort,
            "reasoning_mode": args.reasoning_mode,
            "read_routing": args.read_routing,
            "reading_max_tokens": args.reading_max_tokens,
            "planning_effort": args.planning_effort,
            "planning_max_tokens": args.planning_max_tokens,
            "planning_timeout": args.planning_timeout,
            "complexity_threshold": args.complexity_threshold,
            "self_test_enabled": not args.disable_self_test,
            "model_self_test_enabled": args.enable_model_self_test,
            "self_test_max_tokens": args.self_test_max_tokens,
            "self_test_timeout": args.self_test_timeout,
            "model_timeout": args.model_timeout,
            "vivado_bin_dir": str(tools.vivado.parent.resolve()),
            "toolchain": vivado_tool_metadata(tools),
            "part": args.part,
            "clock_period_ns": args.clock_period_ns,
            "max_rounds": args.max_rounds,
            "max_duplicate_retries": args.max_duplicate_retries,
            "total_timeout": args.total_timeout,
            "compile_timeout": args.compile_timeout,
            "simulation_timeout": args.simulation_timeout,
            "synthesis_timeout": args.synthesis_timeout,
            "agent_synthesis": args.agent_synthesis,
        }
        summary = run_benchmark(
            config=BenchmarkConfig(
                task_ids=tuple(task_ids),
                modes=modes,
                run_dir=args.out,
                run_metadata=run_metadata,
                rerun_failed=args.rerun_failed,
            ),
            runner=run_job,
        )
        print(json.dumps({
            "summary_file": str((args.out.resolve() / "benchmark_summary.json")),
            "finished_jobs": summary["finished_jobs"],
            "passed": summary["passed"],
            "failed": summary["failed"],
            "errors": summary["errors"],
            "level_counts": summary["level_counts"],
            "ungraded_jobs": summary["ungraded_jobs"],
            "score": summary["score"],
            "per_mode_scores": {
                mode: details["score"]
                for mode, details in summary["per_mode"].items()
            },
        }, ensure_ascii=False, indent=2))
        return 0 if summary["errors"] == 0 else 1
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
