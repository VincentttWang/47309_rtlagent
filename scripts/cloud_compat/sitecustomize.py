"""Apply the explicitly enabled workaround in vLLM spawned workers too."""
import os
if os.environ.get("FPGA_AGENT_RDNA3_FP8_COMPAT") == "1":
    try:
        from rdna3_fp8 import install
        install()
    except Exception:
        import traceback
        traceback.print_exc()
        # Never silently run the known problematic native path after patch failure.
        os._exit(70)
