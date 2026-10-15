"""Opt-in RDNA3 workaround for vLLM's block FP8 Triton GEMM.

FP8 weights and activation quantization remain unchanged. Only dot operands
are promoted to BF16 inside each tile; scales are applied per original block.
Adapted from vLLM fp8_utils.py (Apache-2.0), not a model-weight conversion.
"""
import os


def install():
    if os.environ.get("FPGA_AGENT_RDNA3_FP8_COMPAT") != "1":
        return False
    import torch
    if not torch.cuda.is_available():
        return False
    arch = torch.cuda.get_device_properties(0).gcnArchName.split(":")[0]
    if arch not in {"gfx1100", "gfx1101", "gfx1102"}:
        return False
    import triton
    import triton.language as tl
    from vllm.model_executor.layers.quantization.utils import fp8_utils

    # The platform image can contain flash_attn's Python files without its
    # compiled extension. vLLM's optional RoPE import checks only find_spec.
    try:
        from flash_attn.ops.triton.rotary import apply_rotary  # noqa: F401
    except ModuleNotFoundError as error:
        if error.name not in {"flash_attn", "flash_attn_2_cuda", "flash_attn_2_hip"}:
            raise
        from vllm.model_executor.layers.rotary_embedding import common
        original_find_spec = common.find_spec
        common.find_spec = lambda name, *args, **kwargs: (
            None if name == "flash_attn" else original_find_spec(name, *args, **kwargs)
        )
        print("[FPGA-Agent] Incomplete optional flash_attn: use vLLM RoPE fallback", flush=True)

    @triton.jit
    def block_dot_bf16(
        A, B, C, As, Bs, M, N, K, group_n, group_k,
        stride_am, stride_ak, stride_bk, stride_bn, stride_cm, stride_cn,
        stride_As_m, stride_As_k, stride_Bs_k, stride_Bs_n,
        BLOCK_SIZE_M: tl.constexpr, BLOCK_SIZE_N: tl.constexpr,
        BLOCK_SIZE_K: tl.constexpr, GROUP_SIZE_M: tl.constexpr,
    ):
        pid = tl.program_id(axis=0)
        num_pid_m = tl.cdiv(M, BLOCK_SIZE_M)
        num_pid_n = tl.cdiv(N, BLOCK_SIZE_N)
        num_pid_in_group = GROUP_SIZE_M * num_pid_n
        group_id = pid // num_pid_in_group
        first_pid_m = group_id * GROUP_SIZE_M
        group_size_m = min(num_pid_m - first_pid_m, GROUP_SIZE_M)
        pid_m = first_pid_m + (pid % group_size_m)
        pid_n = (pid % num_pid_in_group) // group_size_m
        offs_am = (pid_m * BLOCK_SIZE_M + tl.arange(0, BLOCK_SIZE_M)) % M
        offs_bn = (pid_n * BLOCK_SIZE_N + tl.arange(0, BLOCK_SIZE_N)) % N
        offs_k = tl.arange(0, BLOCK_SIZE_K)
        a_ptrs = A + offs_am[:, None] * stride_am + offs_k[None, :] * stride_ak
        b_ptrs = B + offs_k[:, None] * stride_bk + offs_bn[None, :] * stride_bn
        As_ptrs = As + offs_am * stride_As_m
        Bs_ptrs = Bs + (offs_bn // group_n) * stride_Bs_n
        accumulator = tl.zeros((BLOCK_SIZE_M, BLOCK_SIZE_N), dtype=tl.float32)
        for k in range(0, tl.cdiv(K, BLOCK_SIZE_K)):
            a = tl.load(a_ptrs, mask=offs_k[None, :] < K-k*BLOCK_SIZE_K, other=0.0)
            b = tl.load(b_ptrs, mask=offs_k[:, None] < K-k*BLOCK_SIZE_K, other=0.0)
            a_s = tl.load(As_ptrs + (k*BLOCK_SIZE_K//group_k)*stride_As_k)
            b_s = tl.load(Bs_ptrs + (k*BLOCK_SIZE_K//group_k)*stride_Bs_k)
            accumulator += tl.dot(a.to(tl.bfloat16), b.to(tl.bfloat16)) * a_s[:, None] * b_s[None, :]
            a_ptrs += BLOCK_SIZE_K * stride_ak
            b_ptrs += BLOCK_SIZE_K * stride_bk
        offs_cm = pid_m * BLOCK_SIZE_M + tl.arange(0, BLOCK_SIZE_M)
        offs_cn = pid_n * BLOCK_SIZE_N + tl.arange(0, BLOCK_SIZE_N)
        tl.store(C + stride_cm*offs_cm[:, None] + stride_cn*offs_cn[None, :],
                 accumulator.to(C.dtype.element_ty),
                 mask=(offs_cm[:, None] < M) & (offs_cn[None, :] < N))

    @triton.jit
    def block_gemv(A, B, C, As, Bs, N: tl.constexpr, K: tl.constexpr,
                   BK: tl.constexpr, BN: tl.constexpr, SK: tl.constexpr,
                   BLOCK_N: tl.constexpr, STRIDE_B: tl.constexpr):
        # Decode usually has one token. Avoid padding it to 64 identical rows
        # and recomputing a full GEMM tile. FP8 values convert exactly to FP32.
        row = tl.program_id(1)
        cols = tl.program_id(0)*BLOCK_N + tl.arange(0, BLOCK_N)
        kk = tl.arange(0, BK)
        acc = tl.zeros((BLOCK_N,), tl.float32)
        for j in range(tl.cdiv(K, BK)):
            offsets = j*BK + kk
            a = tl.load(A+row*K+offsets, offsets < K, other=0.0).to(tl.float32)
            b = tl.load(B+cols[:, None]*STRIDE_B+offsets[None, :],
                        (cols[:, None] < N) & (offsets[None, :] < K), other=0.0).to(tl.float32)
            sa = tl.load(As+row*SK+j)
            sb = tl.load(Bs+(cols//BN)*SK+j, cols < N, other=0)
            acc += tl.sum(b*a[None, :], 1)*sa*sb
        tl.store(C+row*N+cols, acc, cols < N)

    original_scaled_mm = fp8_utils.w8a8_triton_block_scaled_mm

    def scaled_mm(a, b, sa, sb, block_size, output_dtype=torch.float16):
        m = a.numel()//a.shape[-1]
        if (m <= 8 and a.is_contiguous() and b.stride(-1) == 1
                and sa.is_contiguous() and sb.is_contiguous()
                and a.ndim >= 2 and b.ndim == 2 and len(block_size) == 2
                and block_size == [128, 128]):
            n, k = b.shape
            output = torch.empty((*a.shape[:-1], n), device=a.device, dtype=output_dtype)
            block_gemv[(triton.cdiv(n, 16), m)](
                a, b, output, sa, sb, n, k, 128, 128, triton.cdiv(k, 128), 16, b.stride(0),
                num_warps=4,
            )
            return output
        return original_scaled_mm(a, b, sa, sb, block_size, output_dtype)

    fp8_utils._w8a8_triton_block_scaled_mm = block_dot_bf16
    fp8_utils.w8a8_triton_block_scaled_mm = scaled_mm
    print("[FPGA-Agent] RDNA3 FP8 block GEMM: BF16 tile-dot compatibility enabled", flush=True)
    return True
