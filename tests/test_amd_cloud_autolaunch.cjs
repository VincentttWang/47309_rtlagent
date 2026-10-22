const test = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');
const path = require('node:path');
const source = fs.readFileSync(path.join(__dirname, '../tools/amd_cloud_autolaunch/amd_cloud_autolaunch.user.js'), 'utf8');

// Execute the production functions, not a separate implementation of the rules.
function load(names, values = {}) {
  const context = vm.createContext(values);
  for (const name of names) {
    const start = source.indexOf(`  function ${name}(`);
    assert.notEqual(start, -1);
    const next = source.indexOf('\n  function ', start + 1);
    vm.runInContext(source.slice(start, next), context);
  }
  return context;
}

test('only an actual instance status confirms readiness; prose/actions do not', () => {
  const c = load(['instanceReadyFromText']);
  for (const text of [
    'Active Instance\nAlready saved\nOpen Notebook',
    'Active Instance\nReady to launch\nDestroy',
    'Active Instance\nStarting\nOpen Notebook',
    'Active Instance\nNo active instance\nReady',
    'Active Instance\nMy Templates\nReady',
    'Starting your workspace\nReady',
  ]) assert.equal(c.instanceReadyFromText(text), false, text);
  for (const status of ['Ready', 'Running', 'Status: Ready']) {
    assert.equal(c.instanceReadyFromText(`Active Instance\nfpga-agent\n${status}\nOpen Notebook`), true);
  }
});

function modal(text, button) {
  return { innerText: text, offsetHeight: 100, querySelectorAll: () => button ? [button] : [] };
}

test('visible resource failure wins over a second modal and finds Close', () => {
  const button = { innerText: 'Close', getAttribute: () => '', classList: { contains: () => false } };
  const c = load(['checkModal'], {
    document: { querySelectorAll: () => [modal('Failed\nNo matching Node has enough free CPU, memory, and GPUs for this launch', button), modal('Ready to launch')] },
    window: { getComputedStyle: () => ({ display: 'block', visibility: 'visible' }) },
  });
  const result = c.checkModal();
  assert.equal(result.isFailed, true);
  assert.equal(result.closeBtn, button);
  assert.equal(result.isSuccess, undefined);
});

function loopContext() {
  const c = load(['loopTick'], {
    state: 'LAUNCHING', readyPolls: 0, schedulingSec: 0,
    checkModal: () => ({ open: false }), checkInstanceRunning: () => true,
    updateStatus: () => {}, log: () => {}, reloadWithRecovery: () => {},
  });
  c.finishSuccess = () => { c.state = 'SUCCESS'; c.successes = (c.successes || 0) + 1; };
  return c;
}

test('failure is processed before even a ready instance; no success stop', () => {
  const c = loopContext();
  c.checkModal = () => ({ open: true, isFailed: true });
  c.retryFailedModal = () => { c.retried = true; c.state = 'RELOADING'; };
  c.loopTick();
  assert.equal(c.retried, true);
  assert.equal(c.successes, undefined);
});

test('requires two consecutive ready polls and does not accept scheduling text', () => {
  const c = loopContext();
  c.loopTick();
  assert.equal(c.successes, undefined);
  c.checkInstanceRunning = () => false;
  c.checkModal = () => ({ open: true, isInProgress: true });
  c.loopTick();
  assert.equal(c.readyPolls, 0);
  assert.equal(c.state, 'SCHEDULING');
  c.checkInstanceRunning = () => true;
  c.checkModal = () => ({ open: false });
  c.loopTick();
  assert.equal(c.successes, undefined);
  c.loopTick();
  assert.equal(c.successes, 1);
});

test('failure clicks Close then schedules recovery; missing button still recovers', () => {
  for (const hasButton of [true, false]) {
    const order = [];
    const c = load(['retryFailedModal'], {
      readyPolls: 1, log: () => {}, reloadWithRecovery: () => order.push('recover'),
    });
    c.retryFailedModal({ text: 'Failed', closeBtn: hasButton ? { click: () => order.push('close') } : null });
    assert.deepEqual(order, hasButton ? ['close', 'recover'] : ['recover']);
    assert.equal(c.readyPolls, 0);
  }
});

test('confirmed success preserves success status instead of calling pause', () => {
  const removed = [];
  const c = load(['finishSuccess'], {
    state: 'SCHEDULING', mainTimer: 1, STORAGE_KEY_ACTIVE: 'active',
    sessionStorage: { removeItem: key => removed.push(key) }, clearInterval: () => {},
    toggleBtn: { style: {} }, updateStatus: () => {}, log: () => {}, playSuccessSound: () => {},
  });
  c.finishSuccess();
  assert.equal(c.state, 'SUCCESS');
  assert.deepEqual(removed, ['active']);
});
