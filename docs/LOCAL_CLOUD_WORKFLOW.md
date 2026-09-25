# 本地-云端联动实操手册 (Local & Cloud Real-time EDA Workflow)

> **核心架构理念**：
> * **云端（AMD Radeon Cloud 32G 显卡）**：充当“超强大脑”，托管 **Qwen2.5-Coder-32B-Instruct-AWQ** 运行高精度契约理解与 RTL 代码生成。
> * **本地（Windows 工作站）**：充当“指挥官与验证官”，原生调用 **Vivado 2026.1** 运行 **语法编译 (xvlog) → 逐拍仿真 (xsim) → 逻辑综合 (synth_design)**。
> * **零文件拷贝，全自动闭环**：本地 Agent 调云端模型出代码，本地 Vivado 毫秒级验证，若有报错自动抓取错误日志回传云端进行二次修复（Self-Repair Loop）。

---

## 🚀 三步极简使用流程

### 第一步：云端启动 32B 推理与端口穿透（2 条命令）

在 AMD Radeon Cloud 网页控制台的 JupyterLab 终端中执行：

```bash
# 1. 启动 ROCm vLLM 32B 模型服务（后台常驻）
cd /workspace/agent
./serve/vllm.sh

# 2. 映射 8000 端口为公网隧道（官方工具）
rc-tunnel --port 8000
```
> 执行 `rc-tunnel` 后，控制台会输出一个专属公网 URL（例如：`https://xxxx.radeoncloud.com`）。复制该 URL。

---

### 第二步：本地配置端点（仅需修改一次）

打开本地项目中的 `agent/.env` 文件，将 `LLM_BASE_URL` 改为云端地址：

```ini
# ---- 大模型服务 ----
LLM_BASE_URL=https://xxxx.radeoncloud.com/v1   # 替换为你的 rc-tunnel 域名 + /v1
LLM_API_KEY=EMPTY                             # 本地 vLLM 无需 key，填 EMPTY 即可
LLM_MODEL=/workspace/models/Qwen2.5-Coder-32B-Instruct-AWQ

# ---- 本地 Vivado 校验（已自动配置）----
VERIFY_BACKEND=vivado
VIVADO_BIN_DIR=D:/Application/Xilinx/2026.1/Vivado/bin
```

---

### 第三步：本地一键运行与实时查看结果

在本地项目根目录下，直接双击或在 PowerShell/CMD 中运行 `run_local_vivado.bat`：

#### 1. 环境自检
```cmd
run_local_vivado.bat --check
```
> 自动检查本地 Vivado 4 件套（`xvlog`, `xelab`, `xsim`, `vivado`）及与云端模型的连通性。

#### 2. 单题深度测试（实时编译 + 仿真 + 综合 + 自动修复）
```cmd
run_local_vivado.bat Prob001_zero
```

#### 3. 批量跑题（如跑前 5 题看通过率）
```cmd
run_local_vivado.bat --limit 5
```

#### 4. 全量跑完整个数据集（156 道题）
```cmd
run_local_vivado.bat --all
```

---

## 📊 输出结果与阶段解读

运行过程中，本地终端会实时打印当前题目的验证阶段：

| 阶段显示 (`阶段=...`) | 含义 | 对应赛题等级 | 说明 |
| :--- | :--- | :--- | :--- |
| `阶段=none` | 编译未通过 | Level 0 | 语法错误（如缺少分号、端口类型不兼容）。 |
| `阶段=compile` | 编译通过 | Level 1 | `xvlog` 语法分析和 `xelab` 设计细化成功。 |
| `阶段=sim` | 仿真完成（有失配） | Level 1+ | `xsim` 跑了官方测试台，但输出波形与参考模型有 mismatch。 |
| `阶段=synth` | 逐拍仿真完全匹配 | Level 2 | `xsim` 逐拍比对 0 失配（功能完全正确），但综合未通过。 |
| `阶段=pass` | **全部通过（满分）** | **Level 3** | **逐拍仿真 0 失配 + Vivado synth_design 综合成功（5ns 时钟收敛）**。 |

> [!TIP]
> **自动自修复机制（Self-Repair Loop）**：
> 当指定 `--repair 2` 时，如果 Vivado 在 `compile`、`sim` 或 `synth` 阶段报错，Agent 会自动抓取 Vivado 的第一手 Error 信息，自动反馈给云端模型进行代码重构，通常能将原本 `compile` 失败的代码直接自愈为 `pass`！

---

## ⚠️ 避坑与省钱指南（必读）

### 1. 算力分管理（停止扣费）
- AMD Radeon Cloud 按小时扣费（1 算力分/小时/卡）。
- 每次调试或测试完后，在云端控制台点击 **“删除实例”**（Delete Instance）。
- **不用担心数据丢失**：因为模型和代码都保存在 `/workspace` 持久化卷（PVC）中，下次创建实例重新挂载该卷，一切都在！

### 2. 避免 JupyterLab 垃圾桶爆盘
- 在云端 JupyterLab 左侧文件树中右键删除文件时，文件会静默进入 `/workspace/.Trash-0/`，占用你宝贵的 100GB 磁盘！
- 经常在云端终端运行以下命令彻底清空回收站：
  ```bash
  rm -rf /workspace/.Trash-0/*
  ```

### 3. 一键重连云端
- 下次重新创建实例后，只需在终端运行我们写好的快捷脚本：
  ```bash
  cd /workspace/agent
  ./serve/start_all.sh
  ```
  该脚本会自动检查 vLLM 进程并拉起所有后台服务。

### 4. pip 依赖永久保存法（再也不用每次开机重新 pip install）
- **根因**：默认 `pip install` 会装在系统盘，实例销毁重开后系统盘重置，只有 `/workspace` 挂载卷会保留。
- **永久解决**：在云端直接把虚拟环境建在 `/workspace` 下：
  ```bash
  python3 -m venv --system-site-packages /workspace/venv
  source /workspace/venv/bin/activate
  pip install -r /workspace/agent/requirements.txt
  ```
  以后每次创建新实例，直接 `source /workspace/venv/bin/activate`，所有第三方库全都在，零等待！

### 5. 为什么创建实例几分钟自动销毁报 403 Forbidden？
- **根因**：1. 算力分耗尽被平台看门狗下线；2. 网页长时间闲置导致 WebSocket Token 过期；3. 未选 `Persistent (PVC)` 模式被当成临时闲置容器回收。
- **解决**：开机务必勾选 **「自定义」** 并选择 **`Persistent (PVC)`**，如果页面报 403，刷新平台主站控制台重新进入即可。

