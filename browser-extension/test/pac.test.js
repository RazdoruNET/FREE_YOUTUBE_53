'use strict';

const test = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const FYT_DOMAINS = require('../src/domains.js');
const FYT_PAC = require('../src/pac.js');
const FYT_SETTINGS = require('../src/settings.js');

const PROXY_PY = path.join(__dirname, '..', '..', 'proxy.py');

function proxyList(name) {
  const source = fs.readFileSync(PROXY_PY, 'utf8');
  const match = source.match(new RegExp(`^${name} = \\[([\\s\\S]*?)^\\]`, 'm'));
  assert.ok(match, `в proxy.py нет списка ${name}`);
  return match[1]
    .split('\n')
    .map((line) => line.match(/'([^']+)'/))
    .filter(Boolean)
    .map((m) => m[1]);
}

function findProxy(pac, url) {
  const host = new URL(url).hostname;
  const context = { result: null };
  vm.createContext(context);
  vm.runInContext(`${pac}\nresult = FindProxyForURL(${JSON.stringify(url)}, ${JSON.stringify(host)});`, context);
  return context.result;
}

test('домены расширения совпадают со списками proxy.py', () => {
  const mapping = {
    youtube: 'YOUTUBE_DOMAINS',
    telegram: 'TELEGRAM_DOMAINS',
    instagram: 'INSTAGRAM_DOMAINS',
    facebook: 'FACEBOOK_DOMAINS',
    tiktok: 'TIKTOK_DOMAINS',
    gemini: 'GEMINI_DOMAINS'
  };

  for (const [groupId, listName] of Object.entries(mapping)) {
    const group = FYT_DOMAINS.groupById(groupId);
    assert.ok(group, `в расширении нет группы ${groupId}`);
    assert.deepStrictEqual(
      [...group.domains].sort(),
      [...proxyList(listName)].sort(),
      `группа ${groupId} разошлась с ${listName} в proxy.py`
    );
  }
});

test('PAC отправляет в прокси только выбранные домены по https', () => {
  const pac = FYT_PAC.buildPacScript({
    host: '127.0.0.1',
    port: 8443,
    domains: ['youtube.com', 'googlevideo.com'],
    exclude: []
  });

  assert.strictEqual(findProxy(pac, 'https://www.youtube.com/watch?v=1'), 'PROXY 127.0.0.1:8443');
  assert.strictEqual(findProxy(pac, 'https://youtube.com/'), 'PROXY 127.0.0.1:8443');
  assert.strictEqual(findProxy(pac, 'https://rr1---sn-abc.googlevideo.com/videoplayback'), 'PROXY 127.0.0.1:8443');
  assert.strictEqual(findProxy(pac, 'https://9xbuddy.youtube.com.evil.tld/'), 'DIRECT');
  assert.strictEqual(findProxy(pac, 'https://notyoutube.com/'), 'DIRECT');
  assert.strictEqual(findProxy(pac, 'https://example.org/'), 'DIRECT');
});

test('PAC не трогает http и уважает исключения', () => {
  const pac = FYT_PAC.buildPacScript({
    host: '127.0.0.1',
    port: 8443,
    domains: ['youtube.com', 'accounts.google.com'],
    exclude: ['accounts.google.com']
  });

  assert.strictEqual(findProxy(pac, 'http://youtube.com/'), 'DIRECT');
  assert.strictEqual(findProxy(pac, 'https://accounts.google.com/o/oauth2'), 'DIRECT');
  assert.strictEqual(findProxy(pac, 'https://m.youtube.com/'), 'PROXY 127.0.0.1:8443');
});

test('PAC: свой хост, порт и белый список', () => {
  const pac = FYT_PAC.buildPacScript({ host: '10.0.0.5', port: 3128, domains: ['t.me'], exclude: [] });
  assert.strictEqual(findProxy(pac, 'https://t.me/durov'), 'PROXY 10.0.0.5:3128');
  assert.strictEqual(findProxy(pac, 'wss://t.me/socket'), 'PROXY 10.0.0.5:3128');
});

test('нормализация доменов и сборка списка из настроек', () => {
  assert.deepStrictEqual(
    FYT_DOMAINS.normalizeDomainList('https://WWW.Example.com/path, *.foo.bar\nbaz.qux:8443'),
    ['www.example.com', 'foo.bar', 'baz.qux']
  );
  assert.deepStrictEqual(FYT_DOMAINS.normalizeDomainList('localhost'), []);

  const settings = FYT_SETTINGS.withDefaults({
    groups: { youtube: true, telegram: false, instagram: false, facebook: false, tiktok: false, gemini: false },
    extraDomains: 'example.com',
    excludeDomains: 'googlevideo.com'
  });

  const domains = FYT_SETTINGS.collectDomains(settings);
  assert.ok(domains.includes('youtube.com'));
  assert.ok(domains.includes('example.com'));
  assert.ok(!domains.includes('googlevideo.com'), 'исключённый домен не должен попасть в PAC');
  assert.ok(!domains.includes('telegram.org'), 'выключенная группа не должна попасть в PAC');
});

test('состояние дополняется значениями по умолчанию', () => {
  const state = FYT_SETTINGS.withDefaults({ enabled: false, proxyPort: '9999' });
  assert.strictEqual(state.enabled, false);
  assert.strictEqual(state.proxyPort, 9999);
  assert.strictEqual(state.proxyHost, '127.0.0.1');
  assert.strictEqual(state.groups.youtube, true);
  assert.strictEqual(state.excludeDomains, 'accounts.google.com');

  const broken = FYT_SETTINGS.withDefaults({ proxyPort: 'abc', groups: { youtube: false } });
  assert.strictEqual(broken.proxyPort, 8443);
  assert.strictEqual(broken.groups.youtube, false);
  assert.strictEqual(broken.groups.telegram, true);
});
