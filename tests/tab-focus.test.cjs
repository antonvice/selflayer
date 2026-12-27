const test = require('node:test');
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const vm = require('node:vm');

async function focus({ permission = true, changed = {}, active = true, focused = true } = {}) {
  let receive, ack, reads = 0, activations = 0;
  const event = { addListener() {} };
  const port = {
    onMessage: { addListener(fn) { receive = fn; } },
    onDisconnect: event,
    postMessage(msg) { ack = msg; },
  };
  const tab = { id: 9, windowId: 1, url: 'https://example.org/page?q=test' };
  const chrome = {
    runtime: { connectNative: () => port, onStartup: event, onInstalled: event, onMessage: event },
    permissions: { getAll: async () => ({ origins: ['https://example.org/*'] }),
      contains: async () => permission, onAdded: event, onRemoved: event },
    alarms: { onAlarm: event },
    tabs: {
      onUpdated: event, onRemoved: event, onReplaced: event, query: async () => [],
      get: async () => ++reads === 1 ? tab : { ...tab, active, ...changed },
      update: async () => { activations++; return { ...tab, active: true }; },
    },
    windows: { update: async () => ({ focused }) },
  };
  vm.runInNewContext(readFileSync('integrations/chrome-tabs/background.js', 'utf8'), { chrome, URL });
  await new Promise(resolve => setImmediate(resolve));
  await receive({ op: 'focus', tab: 9, request: 'a', url: 'https://example.org/page' });
  return [ack.ok, activations];
}

test('confirm Chrome focus only if the selected tab and window both became active', async () => {
  assert.deepEqual(await focus(), [true, 1]);
  assert.deepEqual(await focus({ active: false }), [false, 1]);
  assert.deepEqual(await focus({ focused: false }), [false, 1]);
});

test('do not activate a changed, private or no-longer-permitted tab', async () => {
  for (const changed of [{ url: 'https://example.org/page?q=new' }, { incognito: true },
    { pendingUrl: 'https://example.org/other' }, { discarded: true }, { windowId: 2 }]) {
    assert.deepEqual(await focus({ changed }), [false, 0]);
  }
  assert.deepEqual(await focus({ permission: false }), [false, 0]);
});
