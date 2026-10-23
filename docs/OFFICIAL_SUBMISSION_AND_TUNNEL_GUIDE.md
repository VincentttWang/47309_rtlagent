# 官方投题服务与公网隧道配置测通手册 (队号: 47309)

> **当前状态**：**已通过全链路实测验证** (`ready: true, track: rtl, model: gpt-oss-20b`)  
> **适用队伍**：47309 队  
> **赛道分类**：FPGA 赛道 AMD 3.1 RTL Track (`"track": "rtl"`)  
> **队伍专用令牌 (Token)**：`fc26_45f3ecb17e1cf7b65e3d2feafbffdd0e`  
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
       └── 内部调用 ──► 127.0.0.1:8000 (vLLM 推理后端, 严禁对外暴露)
```

### 关键网络拓扑红线
1. **7860 端口（投题服务）**：绑定 `127.0.0.1:7860`，通过平台的 `rc-tunnel` 唯一暴露到公网。
2. **8000 端口（vLLM 推理服务）**：绑定 `127.0.0.1:8000`，仅供智能体内部回环调用，**绝对禁止暴露到公网**（避免占用唯一隧道名额且泄露推理后端）。
3. **顺序不可颠倒**：**必须先启动 7860 投题服务，确认本地可访问后，再执行隧道暴露**。

---

## 二、 标准初次部署流程（官方标准步骤）

### 步骤 1：写入环境文件（持久化令牌）
在 **AMD Radeon 云端实例终端** 执行（`/workspace` 是持久盘，实例重启后令牌仍在）：

```bash
echo 'export FPGACHINA_TOKEN=fc26_45f3ecb17e1cf7b65e3d2feafbffdd0e' >> /workspace/env.sh
source /workspace/env.sh
```

---

### 步骤 2：先启动投题服务，再暴露端口（顺序不能反）

#### 1. 启动推理服务和投题服务（监听 127.0.0.1:7860）
为防止进程随终端关闭退出，必须使用后台方式启动（`setsid ... &`，`serve/start.sh` 内部已封装）：

```bash
cd /workspace/FPGA_SocChina_2026
source /workspace/env.sh
source env.sh
chmod +x serve/*.sh run.sh run_baseline.sh env.sh
./serve/start.sh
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
curl.exe -H "Authorization: Bearer fc26_45f3ecb17e1cf7b65e3d2feafbffdd0e" <你们的公网网址>/v1/health
```

*(Linux / macOS 终端直接使用 `curl` 即可)*

#### 判定标准：
返回包含 `"ready": true`，并且 `track` 为 `"rtl"`，就说明整条链路已彻底测通：
```json
{"ready": true, "track": "rtl", "model": "gpt-oss-20b", "vram_gb": 40.18}
```

---

## 三、 异常场景应对与恢复 SOP (重要必读)

### 场景一：更换云端实例 / 实例重启（Reboot / Migration）

#### 现状分析：
1. `/workspace` 上的模型权重、代码以及 `/workspace/env.sh` 中的 Token 均**持久保存**，不会丢失。
2. 但是**内存中的所有进程（vLLM、7860 API）全部退出**，且系统临时目录下的隧道客户端 `/root/.local/bin/rc-tunnel` **被全部清空**。

#### 恢复恢复操作流程（逐行执行即可）：
```bash
# 1. 重新载入持久盘配置并赋权
source /workspace/env.sh
cd /workspace/FPGA_SocChina_2026
source env.sh
chmod +x serve/*.sh run.sh run_baseline.sh env.sh

# 2. 后台启动推理引擎与投题服务
./serve/start.sh

# 3. 验证本地 7860 端口健康 (必须返回 401)
curl -s -o /dev/null -w "%{http_code}\n" --noproxy '*' http://127.0.0.1:7860/v1/health

# 4. 重新安装隧道工具并暴露 7860 端口
/var/run/secrets/frp-self-service/install
env -u http_proxy -u https_proxy -u HTTP_PROXY -u HTTPS_PROXY \
  "$HOME/.local/bin/rc-tunnel" expose --port 7860
sleep 15; "$HOME/.local/bin/rc-tunnel" status
```

> [!WARNING]
> 实例重启并重新 `expose` 后，平台**一定会分配一个全新的公网网址**（旧网址已永久失效）！评测当天如果更换过实例，务必将重新生成的有效 URL 记下。

---

### 场景二：投题服务中断约 1 分钟 / 隧道被收回（URL 失效）

#### 规则说明：
- 投题服务中断约 **1 分钟**，平台就会收回反向隧道，原公网网址随之失效；
- **服务恢复后也不会自动连回**，只能重新执行 `expose` 拿到一个新网址。
- **预防关键**：务必使用后台方式启动服务（`setsid nohup ... &`），切勿在会被关闭的 SSH 交互终端或 Jupyter Notebook 单元格里前台运行。

#### 应急恢复操作流程：
若发现外部访问公网网址出现 404 或 Connection Refused：

```bash
# 1. 检查 8000 推理服务是否仍在运行 (正常情况下模型还在内存中，无需重启 vLLM)
curl -fsS http://127.0.0.1:8000/v1/models >/dev/null 2>&1 && echo "vLLM 模型存活" || echo "vLLM 需拉起"

# 2. 重新拉起 7860 投题服务 (使用 setsid 独立后台会话)
source /workspace/env.sh
source /workspace/FPGA_SocChina_2026/env.sh
pkill -f "fpga_agent.official_api" || true
setsid python3 -m fpga_agent.official_api > /tmp/fpga-agent-serve/api.log 2>&1 </dev/null &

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
- **原因**：Windows PowerShell 默认把 `curl` 映射为 `Invoke-WebRequest`，不支持 Linux 风格的 `-H` 字符串参数。
- **解法**：在 Windows PowerShell 下必须显式运行 **`curl.exe`**，或使用原生命令：
  ```powershell
  Invoke-RestMethod -Uri "<你们的公网网址>/v1/health" -Headers @{ Authorization = "Bearer fc26_45f3ecb17e1cf7b65e3d2feafbffdd0e" }
  ```

---

## 四、 官方核心注意事项

1. **令牌保密**：
   - 令牌 `fc26_45f3ecb17e1cf7b65e3d2feafbffdd0e` 只供本队使用，不要提交进代码仓库，也不要发到群里。
   - 疑似泄露的，请 QQ 私信 `864371945` 申请更换。
2. **报送通知**：
   - 网址的报送方式官方下周另行通知，**现在不用报送**。
3. **技术支持**：
   - 测试中遇到问题，请 QQ 私信 `864371945`，或回复官方邮件，并附上 `rc-tunnel status` 的输出和报错信息。
