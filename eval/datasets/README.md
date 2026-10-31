# CVDP 50 题集

自建 CVDP 风格题集，50 道，按目录组织：

```
tasks_cvdp/
  cvdp_manifest.json            # 50 条：index / task_id / name / difficulty / category
  cvdp_XX_<name>/
    prompt.txt                  # 题面
    ref.sv                      # 参考实现
    tb.sv                       # 测试台
    top.txt                     # 顶层模块名
    task.json                   # 元数据
    reference/solution.sv       # 参考解
```

## 使用

`eval/run_cvdp_50_benchmark.py` 期望数据位于 `DATA_ROOT/tasks_cvdp/`，其中
`DATA_ROOT = /workspace/FPGA_SocChina_2026`（见脚本第 31 行）。恢复方式：

```bash
mkdir -p /workspace/FPGA_SocChina_2026
tar xzf tasks_cvdp.tar.gz -C /workspace/FPGA_SocChina_2026
ls /workspace/FPGA_SocChina_2026/tasks_cvdp | wc -l    # 应为 51（50 题 + manifest）
```

## 说明

本目录只保留压缩包，不展开 300 个文件入库，避免仓库体积与 diff 噪音。
压缩包内为 301 个文件、约 65 KB。
