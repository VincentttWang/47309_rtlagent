# AMD Radeon Cloud 算力自动抢占助手 (Auto Preemption Launcher)

针对 AMD Radeon Cloud (ROCm) 平台资源紧张、抢占竞争激烈的自动化抢占助手。通过用户脚本（Userscript / 油猴脚本）或浏览器控制台常驻运行，实现“失败自动关窗、自动刷新避开前端调度锁、页面重载后 3 秒自动发起 Launch”的无人值守抢占闭环。

---

## 1. 为什么需要自动抢占助手？

在全国 FPGA / 异构计算大赛期间，AMD Radeon 32GB 算力资源极其抢手。开发者经常遇到以下痛点：
1. **资源竞争激烈**：点击 `Launch` 后频繁提示 `“No available GPU resources in China or Global cluster”` 或 `“暂无空闲资源”`。
2. **前端调度锁死**：AMD 控制台前端在触发一次资源不足报错后，内部的 `window.oneclickCaptcha` 及调度状态机可能被锁定，如果不**刷新页面**，后续点击只会重复读取前端缓存报错，无法真正向后端集群请求最新释放的算力。
3. **人工点击耗时耗力**：必须长时间守在屏幕前重复点击、关闭弹窗、刷新、再次点击。

**本助手核心机制**：
- 自动定位指定卡片（默认针对 `FPGA_SocChina_vLLM` 容器）。
- 自动点击 `Launch` 并确认协议与启动参数。
- 监听调度状态：若返回资源不足或调度错误，**自动关闭报错弹窗**、记录尝试次数到 `sessionStorage`，并执行 `location.reload()` 彻底清空前端调度锁。
- **页面刷新后 3 秒自动续接**：利用 `sessionStorage` 保持抢占状态，DOM 加载完成后 3 秒自动发起下一次抢占，形成全自动流水线。
- **确认成功后停止并响铃**：实际 `Active Instance` 区域连续两次显示明确的 `Running`／`Ready` 状态才停止。`Creating`、启动弹窗中的 `ready`／`Open Notebook` 等文字不算成功；失败弹窗优先处理，避免提前暂停后遗漏失败。

---

## 2. 悬浮面板功能

脚本注入后会在网页右上角呈现半透明控制面板：
- **目标实例**：显示当前监控的容器名称（如 `FPGA_SocChina_vLLM`）。
- **当前状态**：实时显示“待机”、“已启动抢占”、“正在调度...”或“抢占成功”。
- **累计尝试**：实时统计重试轮数（刷新后计数不丢失）。
- **交互控制**：
  - `⚡ 立即启动自动抢占`：开始抢占流程。
  - `⏹ 停止抢占`：随时暂停。
  - `➖ 最小化`：收起为紧凑小胶囊，不遮挡操作。
  - 可任意拖拽面板至屏幕任意位置。

---

## 3. 安装与使用方法

### 方式一：Tampermonkey（油猴）常驻运行（强烈推荐）

使用油猴扩展可实现浏览器打开即用，随时保持抢占：

1. **安装扩展**：在 Chrome / Edge / Firefox 扩展商店安装 **Tampermonkey**（或 Violentmonkey / 暴力猴）。
2. **开启开发者模式与“允许用户脚本”权限（Chrome / Edge 必选）**：
   - 打开浏览器扩展管理页面：`chrome://extensions/`
   - 右上角打开 **“开发者模式” (Developer mode)** 开关。
   - **关键步骤**：找到 **Tampermonkey** 卡片，点击 **“详细信息” (Details)**。
   - 向下滚动找到 **“允许用户脚本” (Allow User Scripts)** 选项，将其**开启（Toggle ON）**。  
     > [!IMPORTANT]
     > 在最新版 Chrome (Manifest V3) 中，若未勾选 **“允许用户脚本 (Allow User Scripts)”**，扩展会被浏览器安全策略拦截，导致刷新页面后无法自动注入抢占悬浮窗！
3. **添加脚本**：
   - 点击浏览器工具栏的 Tampermonkey 图标 -> **“添加新脚本”**。
   - 删除编辑器中的默认模板代码。
   - 将 [`amd_cloud_autolaunch.user.js`](amd_cloud_autolaunch.user.js) 的完整代码复制并粘贴进去。
   - 按 `Ctrl + S` 保存。
4. **开始使用**：
   - 访问 [AMD Radeon Cloud 实例列表页](https://developer.amd.com.cn/radeon/profile)。
   - 页面加载完毕后，右上角会自动出现 **【AMD 算力自动抢占助手】** 悬浮窗。
   - 点击 **【⚡ 立即启动自动抢占】** 即可让脚本全自动工作，用户可切换标签页或忙其他工作。

---

### 方式二：浏览器 DevTools 控制台单次运行（免安装扩展）

如果未安装油猴扩展，也可以在控制台一次性注入运行：

1. 使用 Chrome / Edge 打开 [AMD Radeon Cloud 实例列表页](https://developer.amd.com.cn/radeon/profile)。
2. 按 `F12` 或右键选择 **“检查” (Inspect)** 打开开发者工具。
3. 切换到 **Console（控制台）** 标签页。
4. 将 [`amd_cloud_autolaunch.user.js`](amd_cloud_autolaunch.user.js) 中的代码全文复制并粘贴到控制台中，按回车 `Enter`。
5. 页面右上角将立即渲染悬浮窗，点击 **【⚡ 立即启动自动抢占】** 即可。

---

## 4. 关键注意事项

**1.3 更新**：修正失败之前误报成功的问题；支持常见 dialog 容器，资源失败优先关闭再刷新。成功状态不再被“已暂停”覆盖；手动暂停后，已安排的失败刷新不会继续恢复。Launch 目标选择逻辑未改。更新已有油猴脚本时，需用新版完整代码替换编辑器内容、保存，再刷新平台页面；修改本地文件不会自动更新已安装脚本。此版经过语法检查及 6 项模拟页面／状态回归，尚未在实际平台页面完成验证；无法识别实际就绪状态时不会据弹窗文字宣布成功。

1. **单账号配额限制**：AMD Radeon 平台每个参赛账号同一时间通常只允许保有一个运行中的实例（`Ready` / `Starting`）。当已有实例在线时，请勿继续抢占。
2. **提示音权限**：现代浏览器要求用户在网页上有过至少一次点击交互后才允许播放声音。首次打开页面后，请在页面任意空白处点一下或在悬浮窗上点击启动，以确保抢占成功时提示音正常响铃。
3. **抢占成功后的下一步**：
   - 实例状态变更为 `Ready` 后，页面将显示外网映射 IP 和 SSH 端口（例如 `36.150.116.206:33167`）。
   - 打开终端通过 SSH 登录云端，并参照项目根目录 [`README.md`](../../README.md) 或 [`docs/04_SERVER_END_TO_END_MIGRATION_AND_VERIFICATION.md`](../../docs/04_SERVER_END_TO_END_MIGRATION_AND_VERIFICATION.md) 启动全栈流水线。
