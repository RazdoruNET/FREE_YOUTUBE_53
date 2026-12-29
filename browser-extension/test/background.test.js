'use strict';

const test = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const SRC = path.join(__dirname, '..', 'src');
const SCRIPTS = ['domains.js', 'pac.js', 'settings.js', 'background.js'];

const flush = (ms = 30) => new Promise((resolve) => setTimeout(resolve, ms));

/** Минимальная заглушка chrome.* — ровно те API, которые использует фон. */
function makeChrome(options = {}) {
  const listeners = { changed: [], installed: [], startup: [], message: [] };
  const store = {};
  const proxySets = [];
  const proxyListeners = [];
  const nativeCalls = [];
  const badge = { text: '', title: '' };

  const runtime = {
    onInstalled: { addListener: (fn) => listeners.installed.push(fn) },
    onStartup: { addListener: (fn) => listeners.startup.push(fn) },
    onMessage: { addListener: (fn) => listeners.message.push(fn) },
    lastError: null,
    sendNativeMessage: (host, message, callback) => {
      nativeCalls.push({ host, message: JSON.parse(JSON.stringify(message)) });
      Promise.resolve().then(() => {
        if (options.nativeError) {
          runtime.lastError = { message: options.nativeError };
          callback(undefined);
          runtime.lastError = null;
          return;
        }
        callback({
          ok: true,
          running: message.cmd === 'start',
          managed: message.cmd === 'start',
          stopped: message.cmd === 'stop'
        });
      });
      return undefined;
    }
  };

  const chrome = {
    storage: {
      sync: {
        get: (key) => Promise.resolve(key in store ? { [key]: store[key] } : {}),
        set: (items) => {
          const changes = {};
          for (const [key, value] of Object.entries(items)) {
            changes[key] = { oldValue: store[key], newValue: value };
            store[key] = value;
          }
          Promise.resolve().then(() => listeners.changed.forEach((fn) => fn(changes, 'sync')));
          return Promise.resolve();
        }
      },
      onChanged: { addListener: (fn) => listeners.changed.push(fn) }
    },
    proxy: {
      settings: {
        set: (value) => {
          proxySets.push(value);
          return Promise.resolve();
        }
      },
      onRequest: {
        addListener: (listener, filter) => {
          proxyListeners.push({ listener, filter });
        },
        removeListener: (listener) => {
          const index = proxyListeners.findIndex((item) => item.listener === listener);
          if (index !== -1) proxyListeners.splice(index, 1);
        }
      }
    },
    action: {
      setBadgeText: (v) => { badge.text = v.text; },
      setBadgeBackgroundColor: () => {},
      setTitle: (v) => { badge.title = v.title; }
    },
    runtime
  };

  return { chrome, listeners, store, proxySets, proxyListeners, nativeCalls, badge };
}

function loadBackground(platform = 'chromium', options = {}) {
  const fake = makeChrome(options);
  const sandbox = {
    chrome: fake.chrome,
    console: { log() {}, warn() {}, error() {} },
    URL,
    setTimeout,
    clearTimeout
  };
  vm.createContext(sandbox);
  sandbox.self = sandbox;
  sandbox.FYT_PLATFORM = platform;

  for (const file of SCRIPTS) {
    const code = fs.readFileSync(path.join(SRC, file), 'utf8');
    vm.runInContext(code, sandbox, { filename: file });
  }

  return fake;
}

function nativeCommands(fake) {
  return fake.nativeCalls.map((call) => call.message.cmd);
}

async function proxyState(fake) {
  let response = null;
  fake.listeners.message.forEach((fn) => fn({ type: 'fyt:proxy' }, {}, (value) => { response = value; }));
  return response;
}

function pacOf(setCall) {
  return setCall.value.pacScript.data;
}

test('фон ставит PAC-скрипт с доменами и бейджем ON', async () => {
  const fake = loadBackground();
  await flush();

  assert.strictEqual(fake.proxySets.length, 1);
  const value = fake.proxySets[0].value;
  assert.strictEqual(value.mode, 'pac_script');
  const pac = pacOf(fake.proxySets[0]);
  assert.match(pac, /PROXY 127\.0\.0\.1:8443/);
  assert.match(pac, /youtube\.com/);
  assert.match(pac, /accounts\.google\.com/);
  // accounts.google.com по умолчанию в исключениях
  assert.match(pac, /"x":\["accounts\.google\.com"\]/);
  assert.strictEqual(fake.badge.text, 'ON');
});

test('выключение возвращает системные настройки прокси', async () => {
  const fake = loadBackground();
  await flush();

  fake.listeners.changed.forEach((fn) =>
    fn({ settings: { oldValue: undefined, newValue: { enabled: false } } }, 'sync')
  );
  await flush();

  const last = fake.proxySets.at(-1).value;
  assert.strictEqual(last.mode, 'system');
  assert.strictEqual(fake.badge.text, 'OFF');
});

test('сообщение fyt:save применяет порт и группы из UI', async () => {
  const fake = loadBackground();
  await flush();

  let response = null;
  fake.listeners.message.forEach((fn) =>
    fn(
      {
        type: 'fyt:save',
        settings: {
          enabled: true,
          proxyPort: 9000,
          groups: { youtube: true, telegram: false, instagram: false, facebook: false, tiktok: false, gemini: false },
          excludeDomains: ''
        }
      },
      {},
      (value) => { response = value; }
    )
  );
  await flush();

  assert.ok(response && response.ok);
  assert.ok(response.domains.includes('youtube.com'));
  assert.ok(!response.domains.includes('telegram.org'));
  const pac = pacOf(fake.proxySets.at(-1));
  assert.match(pac, /PROXY 127\.0\.0\.1:9000/);
});

test('сообщение fyt:get отдаёт текущее состояние', async () => {
  const fake = loadBackground();
  await flush();

  let response = null;
  fake.listeners.message.forEach((fn) => fn({ type: 'fyt:get' }, {}, (value) => { response = value; }));
  await flush();

  assert.ok(response && response.settings);
  assert.strictEqual(response.settings.proxyPort, 8443);
  assert.ok(response.domains.length > 10);
});

test('Firefox-сборка маршрутизирует через proxy.onRequest', async () => {
  const fake = loadBackground('firefox');
  await flush();

  assert.strictEqual(fake.proxySets.length, 0, 'proxy.settings в Firefox не используется');
  assert.strictEqual(fake.proxyListeners.length, 1);
  const { listener, filter } = fake.proxyListeners[0];
  assert.ok(filter.urls.includes('*://youtube.com/*'));
  assert.ok(filter.urls.includes('*://*.youtube.com/*'));

  assert.deepStrictEqual(JSON.parse(JSON.stringify(listener({ url: 'https://www.youtube.com/watch?v=1' }))), {
    type: 'http',
    host: '127.0.0.1',
    port: 8443,
    proxyDNS: false
  });
  assert.strictEqual(listener({ url: 'https://example.org/' }), null);
  assert.strictEqual(listener({ url: 'https://accounts.google.com/o/oauth2' }), null);
  assert.strictEqual(listener({ url: 'http://youtube.com/' }), null);

  fake.listeners.changed.forEach((fn) =>
    fn({ settings: { oldValue: undefined, newValue: { enabled: false } } }, 'sync')
  );
  await flush();
  assert.strictEqual(fake.proxyListeners.length, 0, 'выключение снимает слушатель');
});

test('включение запускает сам прокси через native host', async () => {
  const fake = loadBackground();
  await flush();

  assert.strictEqual(fake.nativeCalls.length, 1);
  assert.strictEqual(fake.nativeCalls[0].host, 'com.razdor.free_youtube_53');
  assert.deepStrictEqual(fake.nativeCalls[0].message, {
    cmd: 'start',
    host: '127.0.0.1',
    port: 8443,
    relay: { url: '', auth: '' }
  });

  const proxy = await proxyState(fake);
  assert.strictEqual(proxy.state, 'running');
});

test('выключение останавливает прокси', async () => {
  const fake = loadBackground();
  await flush();

  fake.listeners.changed.forEach((fn) =>
    fn({ settings: { oldValue: undefined, newValue: { enabled: false } } }, 'sync')
  );
  await flush();

  assert.ok(nativeCommands(fake).includes('stop'));
  const proxy = await proxyState(fake);
  assert.strictEqual(proxy.state, 'stopped');
});

test('новый порт передаётся в native host', async () => {
  const fake = loadBackground();
  await flush();

  fake.listeners.message.forEach((fn) =>
    fn(
      { type: 'fyt:save', settings: { enabled: true, proxyPort: 9000 } },
      {},
      () => {}
    )
  );
  await flush();

  const last = fake.nativeCalls.at(-1).message;
  assert.strictEqual(last.cmd, 'start');
  assert.strictEqual(last.port, 9000);
});

test('без native host состояние unavailable', async () => {
  const fake = loadBackground('chromium', {
    nativeError: 'Specified native messaging host not found.'
  });
  await flush();

  const proxy = await proxyState(fake);
  assert.strictEqual(proxy.state, 'unavailable');
  assert.match(proxy.detail, /native messaging host/);
});

test('удалённый прокси не запускает локальный процесс', async () => {
  const fake = loadBackground();
  await flush();
  fake.nativeCalls.length = 0;

  fake.listeners.message.forEach((fn) =>
    fn(
      { type: 'fyt:save', settings: { enabled: true, proxyHost: '10.0.0.5' } },
      {},
      () => {}
    )
  );
  await flush();

  assert.ok(!nativeCommands(fake).includes('start'));
  const proxy = await proxyState(fake);
  assert.strictEqual(proxy.state, 'external');
});

test('настройки релея уходят в native host при сохранении', async () => {
  const fake = loadBackground();
  await flush();

  fake.listeners.message.forEach((fn) =>
    fn(
      {
        type: 'fyt:save',
        settings: {
          enabled: true,
          relayUrl: 'https://relay.dedbox.pro',
          relayAuth: 'user:pass'
        }
      },
      {},
      () => {}
    )
  );
  await flush();

  const last = fake.nativeCalls.at(-1).message;
  assert.strictEqual(last.cmd, 'start');
  assert.deepStrictEqual(last.relay, { url: 'https://relay.dedbox.pro', auth: 'user:pass' });
});

test('fyt:check-relay проверяет релей через приложение', async () => {
  const fake = loadBackground();
  await flush();
  fake.nativeCalls.length = 0;

  let response = null;
  fake.listeners.message.forEach((fn) =>
    fn(
      { type: 'fyt:check-relay', relay: { url: ' https://relay.dedbox.pro ', auth: 'u:p' } },
      {},
      (value) => { response = value; }
    )
  );
  await flush(50);

  assert.strictEqual(fake.nativeCalls.length, 1);
  assert.deepStrictEqual(fake.nativeCalls[0].message, {
    cmd: 'check-relay',
    relay: { url: 'https://relay.dedbox.pro', auth: 'u:p' }
  });
  assert.ok(response && response.ok);
});

test('fyt:check-relay без адреса не вызывает приложение', async () => {
  const fake = loadBackground();
  await flush();
  fake.nativeCalls.length = 0;

  let response = null;
  fake.listeners.message.forEach((fn) =>
    fn({ type: 'fyt:check-relay', relay: { url: '' } }, {}, (value) => { response = value; })
  );
  await flush();

  assert.strictEqual(fake.nativeCalls.length, 0);
  assert.ok(response && !response.ok);
});
