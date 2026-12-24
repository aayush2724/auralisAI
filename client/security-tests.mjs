import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import test from 'node:test';
import vm from 'node:vm';
import ts from 'typescript';

const require = createRequire(import.meta.url);
function loadClient() {
  const values = new Map([['auralis_token', 'alice']]);
  let clears = 0;
  const source = readFileSync(new URL('./src/api/client.ts', import.meta.url), 'utf8')
    .replaceAll('import.meta.env.DEV', 'true')
    .replaceAll('import.meta.env.VITE_API_URL', 'undefined');
  const js = ts.transpileModule(source, {
    compilerOptions: { module: ts.ModuleKind.CommonJS, esModuleInterop: true },
  }).outputText;
  const exports = {};
  const store = { useAuthStore: { getState: () => ({ clearToken: () => { clears++; } }) } };
  vm.runInNewContext(js, {
    exports, require: (name) => name === '../store/authStore' ? store : require(name),
    window: { addEventListener() {} },
    sessionStorage: { getItem: (key) => values.get(key) ?? null },
  });
  return { ...exports, values, clears: () => clears };
}
function pendingRequest(client) {
  let release, started;
  const ready = new Promise((resolve) => { started = resolve; });
  client.defaults.adapter = (config) => {
    started();
    return new Promise((resolve, reject) => { release = { resolve, reject, config }; });
  };
  const request = client.get('/chat/history/mine');
  return { ready, request, release: () => release };
}
test('a response from the previous account is discarded', async () => {
  const { default: client, values } = loadClient();
  const pending = pendingRequest(client);
  await pending.ready;
  values.set('auralis_token', 'bob');
  const { resolve, config } = pending.release();
  resolve({ data: 'private Alice history', status: 200, headers: {}, config });
  await assert.rejects(pending.request, (error) => error.code === 'ERR_CANCELED');
});
test('a late 401 cannot log out the next account', async () => {
  const state = loadClient();
  const pending = pendingRequest(state.default);
  await pending.ready;
  state.values.set('auralis_token', 'bob');
  const { reject, config } = pending.release();
  reject({ response: { status: 401 }, config });
  await assert.rejects(pending.request, (error) => error.code === 'ERR_CANCELED');
  assert.equal(state.clears(), 0);
});
test('chat POST is sent once when its response times out', async () => {
  const { chatClient, chatRequest } = loadClient();
  let calls = 0;
  chatClient.defaults.adapter = async (config) => {
    calls++;
    throw Object.assign(new Error('timeout'), { config });
  };
  await assert.rejects(chatRequest({ session_id: 'mine', message: 'hello' }), /timeout/);
  assert.equal(calls, 1);
});
