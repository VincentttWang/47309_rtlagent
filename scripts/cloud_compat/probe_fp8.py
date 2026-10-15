"""GPU-only numerical smoke test; run through timeout, never on import."""
import time
import torch
from vllm.model_executor.layers.quantization.utils.fp8_utils import w8a8_triton_block_scaled_mm


def main():
    torch.manual_seed(42)
    for m, n, k in [(1, 256, 256), (16, 256, 256), (3, 384, 256), (1, 512, 512)]:
        x = torch.randn(m, k, device="cuda", dtype=torch.bfloat16).to(torch.float8_e4m3fn)
        w = torch.randn(n, k, device="cuda", dtype=torch.bfloat16).to(torch.float8_e4m3fn)
        if k == 512:
            # vLLM's ROCm loader pads rows then slices them back: not contiguous.
            w = torch.nn.functional.pad(w, (0, 256))[..., :k]
        sx = torch.rand(m, k//128, device="cuda", dtype=torch.float32)
        sw = torch.rand(n//128, k//128, device="cuda", dtype=torch.float32)
        started = time.monotonic()
        y = w8a8_triton_block_scaled_mm(x, w, sx, sw, [128, 128], torch.bfloat16)
        ref = torch.zeros(m, n, device="cuda", dtype=torch.float32)
        for j in range(k//128):
            dot = x[:, j*128:(j+1)*128].float() @ w[:, j*128:(j+1)*128].float().T
            ref += dot*sx[:, j:j+1]*sw[:, j].repeat_interleave(128)[None, :]
        torch.cuda.synchronize()
        assert torch.isfinite(y).all()
        torch.testing.assert_close(y.float(), ref.to(torch.bfloat16).float(), rtol=0.02, atol=0.125)
        print(f"PASS {m=} {n=} {k=} elapsed={time.monotonic()-started:.2f}s", flush=True)


if __name__ == "__main__":
    main()
