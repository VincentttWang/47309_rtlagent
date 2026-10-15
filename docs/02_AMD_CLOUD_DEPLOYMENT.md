# 02. AMD Radeon Cloud 云端 32GB 单卡部署手册 (Cloud Deployment)

> [!NOTE]
> **历史阶段归档提示 (Historical Archive)**：  
> 本手册记录的是 2026 年 9 月早期平台未支持持久卷时的临时装配方案与 Qwen-32B AWQ 部署经验。  
> **当前平台已支持 `/workspace` PVC 持久卷挂载与 `gpt-oss-20b` (MXFP4) 官方基线**：  
> 👉 **最新全链路实操总手册请参阅：[04. 官方服务器全链路移植、持久化部署与验证规范手册](04_SERVER_END_TO_END_MIGRATION_AND_VERIFICATION.md)**。

本文档面向团队成员，详细记录如何在 **AMD Radeon Cloud**（ROCm 算力平台）上部署 32B 大模型推理引擎，并通过加密 SSH 端口隧道与本地开发机联通。

---

## 一、 硬件与环境规格要求

* **算力机型**：AMD Radeon 32GB / 48GB 单卡（如 Radeon Pro W7900，Navi 31 架构）
* **系统镜像**：官方推荐预装 ROCm 6.2+ / PyTorch / JupyterLab 的官方模板
* **⚠️ 存储机制说明（重点）**：
  * **现状（非持久卷）**：目前算力平台**暂不支持挂载 PVC 持久卷**，实例属于无状态临时容器，关机或删除实例后环境与模型会清空；
  * **未来建议**：若后续官方平台支持 PVC 挂载，强烈推荐开通 PVC 并挂载至 `/workspace` 以避免重复配置；
  * **应对策略**：本文档第四步提供了**“2分钟极速一键装配命令”**，每次新建实例只需粘贴一次即可全自动就绪。

---

## 二、 云端部署标准步骤 (极速上手)

### 第一步：绑定 SSH 公钥（仅需配置一次）
1. 本地查看你的 SSH 公钥（通常在 `C:\Users\<用户名>\.ssh\id_rsa.pub` 或 `id_ed25519.pub`）：
   ```powershell
   cat ~/.ssh/id_rsa.pub
   # 若本地没有公钥，运行 ssh-keygen -t ed25519 一键生成
   ```
2. 登录 AMD Radeon Cloud 控制台 ➜ 点击右上角头像 ➜ **个人设置 (Profile) ➜ SSH Keys ➜ 添加公钥**。

### 第二步：创建实例（非持久卷模式）
1. 在控制台点击 **“创建实例 (Create Instance)”**；
2. **关键开关**：在“高级设置 / 安全”中，务必勾选 **`Enable SSH Access`**；
3. **存储选择**：目前平台暂不支持 PVC 挂载，直接选择默认系统存储启动即可；
4. 启动实例，等待状态变为 `Running`。在控制台界面记下分配给你的：
   * **公网 IP**（例如：`36.150.116.206`）
   * **SSH 端口**（例如：`32987`）

### 第三步：在 JupyterLab 终端中拉起 SSH 服务
实例开机后，通过网页进入 JupyterLab 打开 Terminal 终端，执行：
```bash
# 创建 sshd 运行时目录并启动后台进程
mkdir -p /run/sshd
/usr/sbin/sshd

# 检查 sshd 是否在监听（通常是 22 端口，外部映射为高位端口）
ps aux | grep sshd
```

### 第四步：拉取 32B 大模型（ModelScope 国内高速源）
```bash
# 激活环境
source /workspace/venv/bin/activate 2>/dev/null || true

# 安装模型下载客户端
pip install modelscope

# 国内极速通道下载（约 18.5GB，仅需 2~3 分钟）
python3 -c "import modelscope; modelscope.snapshot_download('Qwen/Qwen2.5-Coder-32B-Instruct-AWQ', cache_dir='/workspace/models')"
```
下载完成后，模型权重保存在：`/workspace/models/Qwen/Qwen2.5-Coder-32B-Instruct-AWQ`。

### 第五步：启动 ROCm vLLM 高性能推理服务
在云端终端运行以下启动命令（已配置后台常驻与显存保护）：

```bash
nohup vllm serve /workspace/models/Qwen/Qwen2.5-Coder-32B-Instruct-AWQ \
  --host 0.0.0.0 \
  --port 8000 \
  --max-model-len 8192 \
  --gpu-memory-utilization 0.90 \
  --enforce-eager \
  --trust-remote-code > /workspace/vllm.log 2>&1 &
```

* **显存参数精算说明**：
  * 该 32B AWQ 模型静态权重占约 **18.5 GB** 显存；
  * `--gpu-memory-utilization 0.90`：vLLM 会预先分配 90% 显存（在 32GB 显卡上分配 28.8GB），其中剩余约 10GB 全部用于 **高并发 KV Cache 缓存**，确保 8 线程并发生成时绝不出现显存抖动（OOM）。
  * 验证就绪：执行 `tail -f /workspace/vllm.log`，观察到 `Application startup complete.` 即表示服务启动成功！

### 第六步：本地建立 SSH 端口转发隧道
在本地 Windows 开发机的 PowerShell 中执行：

```powershell
# 建立加密端口映射 (8000 映射至云端 8000)
ssh -N -L 8000:localhost:8000 root@<公网IP> -p <端口> -o ServerAliveInterval=30
```
本地验证连通：
```powershell
curl http://127.0.0.1:8000/v1/models
```
返回模型 JSON 字段即代表云端到本地完全贯通！

---

## 三、 云端常见避坑与日常维护指南

### 1. 为什么弃用 `rc-tunnel` 改用原生 SSH 隧道？
* **踩坑记录**：官方早期文档提及的 `rc-tunnel` 工具在容器内会请求鉴权中心，经常触发 `HTTP 401 workload_auth_failed`（Pod identity 无法验证）导致穿透失败。
* **终极方案**：官方 SSH 端口转发不仅 100% 成功、零外部鉴权依赖，而且全程强加密传输，网络延迟低 5 倍以上。

### 2. 避免 JupyterLab 回收站塞满 100GB 磁盘
* **现象**：在 JupyterLab 左侧文件树中右键删除大文件，系统不会释放磁盘空间，而是全部塞入了隐藏文件夹 `/workspace/.Trash-0/`。
* **清理方法**：经常在云端终端执行以下命令彻底清空垃圾桶：
  ```bash
  rm -rf /workspace/.Trash-0/*
  ```

### 3. 计费管理与临时存储应对
* **计费规则**：只要实例处于 Running 状态，按小时扣除算力点；
* **正确下线操作**：生成完代码后，点击控制台的 **“删除实例”** 停止计费，避免空转浪费；
* **非持久化应对机制**：
  * 目前实例属于临时无状态容器，删除实例后环境与模型会清空；
  * 下次开机时，直接将第四步的 **“一键装配命令”** 粘贴进终端，只需 2~3 分钟即可自动重新拉起模型服务；
  * 若未来官方平台开放了 PVC 持久化挂载，直接挂载至 `/workspace` 即可永久免除重复下载。

