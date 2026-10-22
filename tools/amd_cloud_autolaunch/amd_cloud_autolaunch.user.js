// ==UserScript==
// @name         AMD Radeon Cloud 算力自动抢占助手 (Auto Preemption Launcher)
// @namespace    https://developer.amd.com.cn/
// @version      1.3
// @description  失败自动关窗、刷新清除前端调度锁、重载后3秒自动发起下一次Launch，直至抢占成功 (支持油猴常驻与控制台单次运行)
// @author       VincentttWang
// @match        https://developer.amd.com.cn/radeon/profile*
// @match        https://developer.amd.com.cn/radeon/*
// @grant        none
// @run-at       document-idle
// ==/UserScript==

(function () {
  'use strict';

  // 避免重复注入
  if (window.__amd_auto_launcher__) {
    window.__amd_auto_launcher__.destroy(false);
  }

  const STORAGE_KEY_ACTIVE = '__amd_auto_launch__';
  const STORAGE_KEY_ATTEMPTS = '__amd_attempts__';

  let isAutoLaunch = sessionStorage.getItem(STORAGE_KEY_ACTIVE) === 'true';
  let attemptCount = parseInt(sessionStorage.getItem(STORAGE_KEY_ATTEMPTS) || '0', 10);

  let state = 'IDLE';
  let mainTimer = null;
  let schedulingSec = 0;
  let readyPolls = 0;
  let isMinimized = false;

  // 成功时播放庆祝提示音 (基于原生 Web Audio API，无需外部音频资源)
  function playSuccessSound() {
    try {
      const ctx = new (window.AudioContext || window.webkitAudioContext)();
      const freqs = [523.25, 659.25, 783.99, 1046.50, 1318.51, 1567.98];
      freqs.forEach((f, i) => {
        const osc = ctx.createOscillator();
        const gain = ctx.createGain();
        osc.type = 'triangle';
        osc.frequency.value = f;
        gain.gain.setValueAtTime(0.4, ctx.currentTime + i * 0.15);
        gain.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + i * 0.15 + 0.5);
        osc.connect(gain);
        gain.connect(ctx.destination);
        osc.start(ctx.currentTime + i * 0.15);
        osc.stop(ctx.currentTime + i * 0.15 + 0.55);
      });
    } catch (e) {
      console.warn('[AutoLauncher] AudioContext error:', e);
    }
  }

  // 构建右上角半透明悬浮面板
  const panel = document.createElement('div');
  panel.id = '__amd_launcher_panel__';
  panel.style.cssText = `
    position: fixed;
    top: 75px;
    right: 24px;
    z-index: 9999999;
    background: #14151a;
    color: #e5e7eb;
    border: 1px solid #ef4444;
    border-radius: 10px;
    box-shadow: 0 12px 36px rgba(0,0,0,0.75);
    padding: 14px 18px;
    width: 350px;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "PingFang SC", "Microsoft YaHei", sans-serif;
    font-size: 13px;
    line-height: 1.5;
  `;

  panel.innerHTML = `
    <div id="__amd_drag_header__" style="display:flex; justify-content:space-between; align-items:center; margin-bottom:12px; border-bottom:1px solid #2d3139; padding-bottom:8px; cursor:move;">
      <div style="display:flex; align-items:center; gap:6px;">
        <span style="font-size:16px;">⚡</span>
        <span style="font-weight:700; color:#ef4444; font-size:14px;">AMD 算力自动抢占助手</span>
      </div>
      <div style="display:flex; gap:8px; align-items:center;">
        <span id="__amd_min_btn__" style="cursor:pointer; color:#9ca3af; font-size:14px;" title="最小化">➖</span>
        <span id="__amd_close_btn__" style="cursor:pointer; color:#9ca3af; font-size:18px; line-height:1;" title="停止并关闭">&times;</span>
      </div>
    </div>
    <div id="__amd_panel_body__">
      <div style="margin-bottom:8px; display:flex; justify-content:space-between; align-items:center;">
        <span style="color:#9ca3af;">目标实例:</span>
        <span style="color:#60a5fa; font-weight:600; font-family:monospace;">FPGA_SocChina_vLLM</span>
      </div>
      <div style="margin-bottom:8px; display:flex; justify-content:space-between; align-items:center;">
        <span style="color:#9ca3af;">当前状态:</span>
        <span id="__amd_status__" style="color:#f59e0b; font-weight:600;">初始化...</span>
      </div>
      <div style="margin-bottom:8px; display:flex; justify-content:space-between; align-items:center;">
        <span style="color:#9ca3af;">累计尝试:</span>
        <span id="__amd_attempts__" style="color:#10b981; font-weight:700;">${attemptCount} 次</span>
      </div>
      <div style="margin-bottom:10px; display:flex; justify-content:space-between; align-items:center;">
        <span style="color:#9ca3af;">闭环模式:</span>
        <span style="color:#38bdf8; font-size:12px;">失败关窗 + 刷新缓存 + 3s自动Launch</span>
      </div>
      <div style="font-size:11px; color:#9ca3af; margin-bottom:4px; display:flex; justify-content:space-between;">
        <span>运行日志:</span>
        <span id="__amd_test_sound__" style="cursor:pointer; color:#60a5fa; text-decoration:underline;">测试提示音 🔔</span>
      </div>
      <div id="__amd_log__" style="background:#0c0d10; border:1px solid #272a33; border-radius:6px; padding:6px 10px; font-size:11px; color:#9ca3af; max-height:85px; overflow-y:auto; margin-bottom:12px; word-break:break-all; font-family:monospace; line-height:1.4;">
        助手加载就绪
      </div>
      <div style="display:flex; gap:8px;">
        <button id="__amd_toggle_btn__" style="flex:1; background:#ef4444; color:#fff; border:none; border-radius:6px; padding:8px 12px; font-weight:700; cursor:pointer; font-size:12px; transition:0.2s;">开始抢占</button>
        <button id="__amd_retry_now_btn__" style="background:#2b2f3a; color:#e5e7eb; border:1px solid #414756; border-radius:6px; padding:8px 12px; cursor:pointer; font-size:12px;">立即触发</button>
      </div>
    </div>
  `;

  document.body.appendChild(panel);

  // 支持面板拖拽
  const dragHeader = document.getElementById('__amd_drag_header__');
  let isDragging = false;
  let dragStartX, dragStartY, panelStartX, panelStartY;

  dragHeader.addEventListener('mousedown', (e) => {
    if (e.target.id === '__amd_min_btn__' || e.target.id === '__amd_close_btn__') return;
    isDragging = true;
    dragStartX = e.clientX;
    dragStartY = e.clientY;
    const rect = panel.getBoundingClientRect();
    panelStartX = rect.left;
    panelStartY = rect.top;
    e.preventDefault();
  });

  window.addEventListener('mousemove', (e) => {
    if (!isDragging) return;
    const dx = e.clientX - dragStartX;
    const dy = e.clientY - dragStartY;
    panel.style.left = `${panelStartX + dx}px`;
    panel.style.top = `${panelStartY + dy}px`;
    panel.style.right = 'auto';
  });

  window.addEventListener('mouseup', () => { isDragging = false; });

  const statusEl = document.getElementById('__amd_status__');
  const attemptsEl = document.getElementById('__amd_attempts__');
  const logEl = document.getElementById('__amd_log__');
  const toggleBtn = document.getElementById('__amd_toggle_btn__');
  const retryNowBtn = document.getElementById('__amd_retry_now_btn__');
  const minBtn = document.getElementById('__amd_min_btn__');
  const closeBtn = document.getElementById('__amd_close_btn__');
  const panelBody = document.getElementById('__amd_panel_body__');
  const testSoundBtn = document.getElementById('__amd_test_sound__');

  testSoundBtn.onclick = () => { playSuccessSound(); log('测试提示音已播放'); };

  minBtn.onclick = () => {
    isMinimized = !isMinimized;
    panelBody.style.display = isMinimized ? 'none' : 'block';
    minBtn.innerText = isMinimized ? '➕' : '➖';
    panel.style.width = isMinimized ? '240px' : '350px';
  };

  closeBtn.onclick = () => {
    if (confirm('是否停止自动抢占并清除自动恢复模式？')) {
      destroy(true);
    }
  };

  function log(msg) {
    console.log('[AutoLauncher]', msg);
    if (logEl) {
      const time = new Date().toLocaleTimeString();
      logEl.innerHTML = `<span style="color:#6b7280;">[${time}]</span> ${msg}<br/>` + logEl.innerHTML;
    }
  }

  function updateStatus(status, color = '#e5e7eb') {
    if (statusEl) {
      statusEl.innerText = status;
      statusEl.style.color = color;
    }
  }

  function getLaunchButton() {
    const buttons = Array.from(document.querySelectorAll('button')).filter(b => b.innerText.trim() === 'Launch' && !b.disabled);
    const target = buttons.find(b => {
      const row = b.closest('tr') || b.closest('.ant-table-row') || b.parentElement?.parentElement;
      return row && row.innerText.includes('FPGA_SocChina');
    });
    return target || buttons[0];
  }

  function checkModal() {
    const modalWraps = Array.from(document.querySelectorAll('.ant-modal-wrap, [role="dialog"], dialog[open]')).filter(w => {
      const style = window.getComputedStyle(w);
      return style.display !== 'none' && style.visibility !== 'hidden' && w.offsetHeight > 0;
    });

    if (modalWraps.length === 0) return { open: false };
    // Failure wins even when a second modal is overlaid on the launch dialog.
    const failure = /\bfailed\b|a China or Glo|could not check|no matching node|\berror\b|资源不足|没有资源|502|504|insufficient/i;
    const modalWrap = modalWraps.slice().reverse().find(w => failure.test(w.innerText)) || modalWraps[modalWraps.length - 1];
    const text = modalWrap.innerText;
    
    const isFailed = failure.test(text);
    // Dialog prose (including "already" or "ready to launch") is NOT proof
    // that an actual instance was allocated. Only the instance card confirms it.
    const isInProgress = /scheduling|waiting for resources|allocating resources|starting your workspace|排队|启动中/i.test(text) && !isFailed;

    const closeBtn = Array.from(modalWrap.querySelectorAll('button')).find(b => {
      const txt = b.innerText.trim();
      const label = b.getAttribute('aria-label') || '';
      return txt === 'Close' || txt === '关闭' || label.toLowerCase() === 'close' || b.classList.contains('ant-modal-close');
    });

    return { open: true, text, isFailed, isInProgress, closeBtn };
  }

  function instanceReadyFromText(text) {
    const lines = text.split('\n').map(line => line.trim()).filter(Boolean);
    const idx = lines.findIndex(line => /^Active Instance\s*:?$/i.test(line));
    if (idx < 0) return false;
    const scope = [];
    for (const line of lines.slice(idx + 1, idx + 25)) {
      if (/^(SSH Public Keys|My Templates|Model Usage|API Call Details)$/i.test(line)) break;
      scope.push(line);
    }
    if (scope.some(line => /no active instance|go to notebook and launch|^(failed|starting|creating|pending|stopped|terminated)$/i.test(line))) return false;
    return scope.some(line => /^(?:(?:instance\s+)?status\s*:\s*)?(running|ready)$/i.test(line));
  }

  function checkInstanceRunning() {
    const mainEl = document.querySelector('main');
    if (!mainEl) return false;
    let text = mainEl.innerText;
    // Neither this helper's own log nor a launch dialog is instance state.
    if (panel.innerText) text = text.replace(panel.innerText, '');
    for (const dialog of mainEl.querySelectorAll('.ant-modal-wrap, [role="dialog"], dialog[open]')) {
      if (dialog.innerText) text = text.replace(dialog.innerText, '');
    }
    return instanceReadyFromText(text);
  }

  function retryFailedModal(modal) {
    readyPolls = 0;
    log(`调度失败: ${modal.text.replace(/[\n\r]+/g, ' ').slice(0, 100)}`);
    if (modal.closeBtn) {
      modal.closeBtn.click();
      log('已自动点击 Close 关闭失败弹窗');
    } else {
      log('未找到关闭按钮，将刷新页面恢复');
    }
    reloadWithRecovery();
  }

  function finishSuccess() {
    sessionStorage.removeItem(STORAGE_KEY_ACTIVE);
    clearInterval(mainTimer);
    state = 'SUCCESS';
    toggleBtn.innerText = '开始抢占';
    toggleBtn.style.background = '#ef4444';
    updateStatus('实例已确认就绪，自动重试已停止', '#10b981');
    log('实际 Active Instance 状态连续确认就绪，停止重试');
    playSuccessSound();
  }

  function triggerLaunch() {
    const modal = checkModal();
    if (modal.isFailed) { retryFailedModal(modal); return; }
    if (modal.open) {
      state = 'SCHEDULING';
      schedulingSec = 0;
      updateStatus('等待启动弹窗与实际实例状态...', '#3b82f6');
      return;
    }
    if (checkInstanceRunning()) {
      state = 'SCHEDULING';
      readyPolls = 1;
      updateStatus('检测到就绪状态，正在复核...', '#10b981');
      return;
    }

    const launchBtn = getLaunchButton();
    if (!launchBtn) {
      log('等待 Launch 按钮渲染...');
      updateStatus('等待 Launch 按钮加载...', '#f59e0b');
      setTimeout(triggerLaunch, 1000);
      return;
    }

    attemptCount++;
    sessionStorage.setItem(STORAGE_KEY_ATTEMPTS, attemptCount.toString());
    sessionStorage.setItem(STORAGE_KEY_ACTIVE, 'true');
    if (attemptsEl) attemptsEl.innerText = `${attemptCount} 次`;
    log(`点击 Launch (第 ${attemptCount} 次尝试)`);
    updateStatus(`发起第 ${attemptCount} 次启动...`, '#f59e0b');
    launchBtn.click();

    state = 'LAUNCHING';
    schedulingSec = 0;
  }

  function reloadWithRecovery() {
    state = 'RELOADING';
    sessionStorage.setItem(STORAGE_KEY_ACTIVE, 'true');
    sessionStorage.setItem(STORAGE_KEY_ATTEMPTS, attemptCount.toString());
    updateStatus('检测到失败，准备刷新页面...', '#ef4444');
    log('已保存状态至 sessionStorage，2秒后刷新页面以清除前端缓存...');
    setTimeout(() => {
      if (state === 'RELOADING' && sessionStorage.getItem(STORAGE_KEY_ACTIVE) === 'true') location.reload();
    }, 2000);
  }

  function loopTick() {
    if (state === 'IDLE' || state === 'RELOADING' || state === 'SUCCESS') return;

    const modal = checkModal();
    if (modal.isFailed) { retryFailedModal(modal); return; }
    if (!modal.isInProgress && checkInstanceRunning()) {
      readyPolls++;
      if (readyPolls >= 2) finishSuccess();
      return;
    }
    readyPolls = 0;

    if (state === 'LAUNCHING') {
      schedulingSec++;
      if (modal.open) {
        if (modal.isInProgress) {
          state = 'SCHEDULING';
          schedulingSec = 0;
          updateStatus('云端调度排队中 (0s)...', '#3b82f6');
          log('已进入云端资源调度队列...');
          return;
        }
      }

      if (schedulingSec >= 8) {
        log('未检测到弹窗响应，刷新重试...');
        reloadWithRecovery();
      }
      return;
    }

    if (state === 'SCHEDULING') {
      schedulingSec++;
      updateStatus(`云端调度排队中 (${schedulingSec}s)...`, '#3b82f6');

      if (!modal.open) {
        log('调度弹窗关闭，刷新页面确认状态...');
        reloadWithRecovery();
        return;
      }

    }
  }

  function start() {
    readyPolls = 0;
    state = 'LAUNCHING';
    toggleBtn.innerText = '暂停抢占';
    toggleBtn.style.background = '#f59e0b';
    log('开始自动抢占流程...');
    triggerLaunch();
    clearInterval(mainTimer);
    mainTimer = setInterval(loopTick, 1000);
  }

  function stop() {
    state = 'IDLE';
    sessionStorage.removeItem(STORAGE_KEY_ACTIVE);
    clearInterval(mainTimer);
    toggleBtn.innerText = '开始抢占';
    toggleBtn.style.background = '#ef4444';
    updateStatus('已暂停', '#9ca3af');
    log('自动抢占已暂停并清除自动恢复');
  }

  toggleBtn.onclick = () => {
    if (state === 'IDLE' || state === 'SUCCESS') start();
    else stop();
  };

  retryNowBtn.onclick = () => { start(); };

  function destroy(clearSession = true) {
    if (clearSession) {
      sessionStorage.removeItem(STORAGE_KEY_ACTIVE);
      sessionStorage.removeItem(STORAGE_KEY_ATTEMPTS);
    }
    clearInterval(mainTimer);
    if (panel && panel.parentElement) {
      panel.parentElement.removeChild(panel);
    }
    delete window.__amd_auto_launcher__;
  }

  window.__amd_auto_launcher__ = {
    start,
    stop,
    destroy,
    triggerLaunch,
    reloadWithRecovery,
    getState: () => ({ state, attemptCount, isAutoLaunch })
  };

  // 页面加载时自动恢复
  if (isAutoLaunch) {
    state = 'AUTO_INIT';
    toggleBtn.innerText = '暂停抢占';
    toggleBtn.style.background = '#f59e0b';
    updateStatus('自动恢复中 (3秒后触发)...', '#38bdf8');
    log(`检测到已尝试 ${attemptCount} 次，等待 3 秒后发起下一次 Launch...`);
    
    let countdown = 3;
    const initTimer = setInterval(() => {
      countdown--;
      if (countdown > 0) {
        updateStatus(`自动恢复中 (${countdown}s)...`, '#38bdf8');
      } else {
        clearInterval(initTimer);
        start();
      }
    }, 1000);
  } else {
    updateStatus('就绪 (点击开始抢占)', '#9ca3af');
    log('就绪，可随时点击“开始抢占”启动。');
  }
})();
