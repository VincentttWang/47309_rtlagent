# 官方投题服务与公网隧道配置测通手册 (队号: 47309)

> **当前状态**：**已通过全链路实测验证** (`ready: true, track: rtl, model: qwen3.8-27b`)  
> **适用队伍**：47309 队  
> **赛道分类**：FPGA 赛道 AMD 3.1 RTL Track (`"track": "rtl"`)  
> **队伍专用令牌 (Token)**：`<FPGACHINA_TOKEN>`  
> **官方技术契约**：严格对齐 [API_CONTRACT.md](rtlagent2026_official/docs/API_CONTRACT.md) 第六节与第七节

---

## 一、 快速总览与网络架构

评测当天，赛事方采用**远程异步投题**：队伍在云端实例守住 `127.0.0.1:7860` 端口，对外经平台的 `rc-tunnel` 暴露，赛事方从外部通过 HTTP POST 下发考题并定时轮询提取 Verilog 产物。

```
[外部测试机/赛事评测端] 
       │
       │ HTTP / HTTPS (携带 Bearer Token)
       ▼
[公网入口: https://rc-xxxx.radeon.firstdg.ai]
       │
       │ (rc-tunnel 反向穿透)
       ▼
[AMD 云端实例 127.0.0.1:7860] (fpga_agent.official_api / 投题接收服务)
       │
       ├── 本地调用 ──► run.sh / run_baseline.sh ──► Vivado 2026.1 (L1/L2/L3)
       └── 内部调用 ──► 127.0.0.1:8000 (llama-server 推理后端, 严禁对外暴露)
```

### 关键网络拓扑红线
1. **7860 端口（投题服务）**：绑定 `127.0.0.1:7860`，通过平台的 `rc-tunnel` 唯一暴露到公网。
2. **8000 端口（推理服务）**：绑定 `127.0.0.1:8000`，仅供智能体内部回环调用，**绝对禁止暴露到公网**（避免占用唯一隧道名额且泄露推理后端）。
3. **顺序不可颠倒**：**必须先启动 7860 投题服务，确认本地可访问后，再执行隧道暴露**。

---

## 二、 标准初次部署流程（官方标准步骤）

### 步骤 1：写入环境文件（持久化令牌）
在 **AMD Radeon 云端实例终端** 执行（`/workspace` 是持久盘，实例重启后令牌仍在）：

```bash
echo 'export FPGACHINA_TOKEN=<FPGACHINA_TOKEN>' >> /workspace/env.sh
source /workspace/env.sh
```

---

### 步骤 2：先启动投题服务，再暴露端口（顺序不能反）

#### 1. 启动推理服务和投题服务（监听 127.0.0.1:7860）
使用托管脚本启动：底层 `llama-server` 监听 8000，`official_api` 监听 7860（由 supervisor 托管，异常退出后 2 秒自动重启）：

```bash
cd /workspace/rtlagent
source /workspace/env.sh
source env.sh
chmod +x serve/*.sh run.sh run_baseline.sh env.sh

# 启动底层推理服务 (8000)
START_API=0 ./serve/start.sh

# 启动投题托管服务 (7860)
rm -f /tmp/fpga-agent-serve/api.*.pid
bash serve/run_api.sh start
```

启动后确认本地能访问（官方指定检查项，无 Authorization 头必须拦截）：
```bash
curl -s -o /dev/null -w "%{http_code}\n" --noproxy '*' http://127.0.0.1:7860/v1/health
```
* **应返回**：`401`

#### 2. 安装隧道工具并暴露端口（官方原生命令）
每次 AMD Radeon 云端实例重启后都要重新安装：

```bash
/var/run/secrets/frp-self-service/install

env -u http_proxy -u https_proxy -u HTTP_PROXY -u HTTPS_PROXY \
  "$HOME/.local/bin/rc-tunnel" expose --port 7860

sleep 15; "$HOME/.local/bin/rc-tunnel" status
```

* **核验点**：
  - `Status:` **应为 `active`**。
  - `URL:` 一行即为你们队伍的公网网址（例如 `https://rc-xxxxxxxx.radeon.firstdg.ai`）。

---

### 步骤 3：从外部验证

> [!IMPORTANT]
> **请用自己的电脑（不是 AMD Radeon 云端实例）访问**。

#### Windows PowerShell 环境（必须使用 `curl.exe`）：
```powershell
curl.exe -H "Authorization: Bearer <FPGACHINA_TOKEN>" <你们的公网网址>/v1/health
```

*(Linux / macOS 终端直接使用 `curl` 即可)*

#### 判定标准：
返回包含 `"ready": true`，并且 `track` 为 `"rtl"`，说明整条链路已彻底测通：
```json
{"ready": true, "track": "rtl", "model": "qwen3.8-27b", "vram_gb": 26.7}
```

---

## 三、 异常场景应对与恢复 SOP

### 场景一：更换云端实例 / 实例重启（Reboot / Migration）

#### 现状分析：
1. `/workspace` 上的模型权重、代码以及 `/workspace/env.sh` 中的 Token 均**持久保存**，不会丢失。
2. 但是**内存中的所有进程全部退出**，且系统临时目录下的隧道客户端 `/root/.local/bin/rc-tunnel` **被全部清空**。

#### 恢复恢复操作流程（逐行执行即可）：
```bash
# 1. 重新载入持久盘配置并赋权
source /workspace/env.sh
cd /workspace/rtlagent
source env.sh
chmod +x serve/*.sh run.sh run_baseline.sh env.sh

# 2. 启动推理引擎与投题服务
START_API=0 ./serve/start.sh
rm -f /tmp/fpga-agent-serve/api.*.pid
bash serve/run_api.sh start

# 3. 验证本地 7860 端口健康 (必须返回 401)
curl -s -o /dev/null -w "%{http_code}\n" --noproxy '*' http://127.0.0.1:7860/v1/health

# 4. 重新安装隧道工具并暴露 7860 端口
/var/run/secrets/frp-self-service/install
env -u http_proxy -u https_proxy -u HTTP_PROXY -u HTTPS_PROXY \
  "$HOME/.local/bin/rc-tunnel" expose --port 7860
sleep 15; "$HOME/.local/bin/rc-tunnel" status
```

> [!WARNING]
> 实例重启并重新 `expose` 后，平台**可能会分配一个全新的公网网址**！评测当天如果更换过实例，务必将重新生成的有效 URL 记下。

---

### 场景二：投题服务中断 / 隧道被收回（URL 失效）

#### 规则说明：
- 投题服务中断约 **1 分钟**，平台就会收回反向隧道，原公网网址随之失效；
- **服务恢复后也不会自动连回**，只能重新执行 `expose` 拿到一个新网址。
- **预防关键**：务必使用后台方式启动服务（`serve/run_api.sh start` 内置 supervisor 守护进程托管），切勿在会被关闭的 SSH 交互终端里前台运行。

#### 应急恢复操作流程：
若发现外部访问公网网址出现 404 或 Connection Refused：

```bash
# 1. 检查 8000 推理服务是否仍在运行 (正常情况下模型还在内存中)
curl -fsS http://127.0.0.1:8000/v1/models >/dev/null 2>&1 && echo "推理服务存活" || echo "需拉起推理服务"

# 2. 重启 7860 投题服务
source /workspace/env.sh
cd /workspace/rtlagent && source env.sh
bash serve/run_api.sh restart

# 3. 检查本地服务是否已恢复 (返回 401 说明已正常守候 7860)
curl -s -o /dev/null -w "%{http_code}\n" --noproxy '*' http://127.0.0.1:7860/v1/health

# 4. 重新执行 expose 获取新网址
env -u http_proxy -u https_proxy -u HTTP_PROXY -u HTTPS_PROXY \
  "$HOME/.local/bin/rc-tunnel" expose --port 7860
sleep 15; "$HOME/.local/bin/rc-tunnel" status
```
拿到终端打印的最新 `URL:` 后，再次用外部个人电脑 `curl.exe` 验证即可。

---

### 场景三：Windows 本地电脑使用 PowerShell 踩坑

- **现象**：执行 `curl -H ...` 报错 `Cannot bind parameter 'Headers'. Cannot convert ...`。
- **原因**：Windows PowerShell 默认把 `curl` 别名映射为 `Invoke-WebRequest`，不支持 Linux 风格的 `-H` 字符串参数。
- **解法**：在 Windows PowerShell 下必须显式运行 **`curl.exe`**，或使用原生命令：
  ```powershell
  Invoke-RestMethod -Uri "<你们的公网网址>/v1/health" -Headers @{ Authorization = "Bearer <FPGACHINA_TOKEN>" }
  ```

---

## 四、 官方核心注意事项

1. **令牌保密**：
   - 令牌 `<FPGACHINA_TOKEN>` 只供本队使用，不要提交进公开仓库。
2. **状态判定**：
   - 健康探针必须返回 `{"ready": true, "track": "rtl", ...}`，否则官方判题脚本将直接标记无法连通。
