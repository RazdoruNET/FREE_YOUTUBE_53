/*
 * Фон расширения (service worker в Chromium, background page в Firefox).
 * Подключается после domains.js, pac.js и settings.js.
 */
(function () {
  'use strict';

  // В новых Chromium есть глобальный browser (набор API без поддержки режима
  // Firefox), поэтому платформу берём из platform.js, который пишет сборка.
  var PLATFORM =
    (typeof self !== 'undefined' && self.FYT_PLATFORM) ||
    (typeof navigator !== 'undefined' && /Firefox\//.test(navigator.userAgent) ? 'firefox' : 'chromium');
  var IS_FIREFOX = PLATFORM === 'firefox';
  var api = IS_FIREFOX && typeof browser !== 'undefined' ? browser : chrome;
  var STORAGE_KEY = 'settings';

  var action = api.action || api.browserAction;
  var state = null;
  var authCache = { host: '', port: 0, user: '', pass: '' };

  function log() {
    var args = Array.prototype.slice.call(arguments);
    console.log.apply(console, ['[free-youtube-53]'].concat(args));
  }

  function readSettings() {
    return Promise.resolve(api.storage.sync.get(STORAGE_KEY)).then(function (items) {
      return FYT_SETTINGS.withDefaults(items && items[STORAGE_KEY]);
    });
  }

  function writeSettings(next) {
    var payload = {};
    payload[STORAGE_KEY] = next;
    return Promise.resolve(api.storage.sync.set(payload));
  }

  function setBadge(on) {
    if (!action) return;
    try {
      if (action.setBadgeText) {
        action.setBadgeText({ text: on ? 'ON' : 'OFF' });
      }
      if (action.setBadgeBackgroundColor) {
        action.setBadgeBackgroundColor({ color: on ? '#c4302b' : '#6b7280' });
      }
      if (action.setTitle) {
        action.setTitle({
          title: on ? 'Free YouTube 53: прокси включён' : 'Free YouTube 53: прокси выключен'
        });
      }
    } catch (e) {
      log('badge:', e && e.message);
    }
  }

  function applyPac(pacData) {
    return Promise.resolve(
      api.proxy.settings.set({
        value: { mode: 'pac_script', pacScript: { data: pacData } }
      })
    );
  }

  function clearPac() {
    return Promise.resolve(api.proxy.settings.set({ value: { mode: 'system' } }));
  }

  var proxyListener = null;

  function removeFirefoxListener() {
    if (!proxyListener) return;
    try {
      api.proxy.onRequest.removeListener(proxyListener);
    } catch (e) {
      log('не удалось снять proxy.onRequest:', e && e.message);
    }
    proxyListener = null;
  }

  /**
   * Firefox: proxy.settings требует доступа к приватным окнам, которого у обычной
   * установки нет, поэтому маршрутизируем через proxy.onRequest. Фильтр события
   * строится по тем же доменам, что и PAC в Chromium.
   */
  function applyFirefox(state) {
    removeFirefoxListener();
    if (!state.enabled) return;

    var domains = FYT_SETTINGS.collectDomains(state);
    if (!domains.length) return;

    var exclude = FYT_DOMAINS.normalizeDomainList(state.excludeDomains);
    var host = state.proxyHost;
    var port = state.proxyPort;

    proxyListener = function (request) {
      var target;
      try {
        target = new URL(request.url);
      } catch (e) {
        return null;
      }
      if (target.protocol !== 'https:' && target.protocol !== 'wss:') return null;
      var name = target.hostname;
      if (FYT_DOMAINS.matchesAny(name, exclude)) return null;
      if (!FYT_DOMAINS.matchesAny(name, domains)) return null;
      return { type: 'http', host: host, port: port, proxyDNS: false };
    };

    var urls = [];
    domains.forEach(function (domain) {
      urls.push('*://' + domain + '/*', '*://*.' + domain + '/*');
    });

    api.proxy.onRequest.addListener(proxyListener, { urls: urls });
  }

  /**
   * @param {boolean} force перезаписывать настройки прокси, даже если PAC не изменился
   */
  function apply(next, force) {
    state = next;

    authCache = {
      host: String(state.proxyHost || '').toLowerCase(),
      port: parseInt(state.proxyPort, 10) || 8443,
      user: state.authEnabled ? String(state.authUser || '') : '',
      pass: state.authEnabled ? String(state.authPass || '') : ''
    };

    setBadge(state.enabled);

    var domains = state.enabled ? FYT_SETTINGS.collectDomains(state) : [];

    if (IS_FIREFOX) {
      try {
        applyFirefox(state);
        if (force) log('proxy.onRequest обновлён, доменов:', domains.length);
      } catch (e) {
        log('не удалось применить proxy.onRequest:', e && e.message);
        setBadge(false);
      }
      return Promise.resolve();
    }

    var pac = '';
    if (state.enabled) {
      pac = FYT_PAC.buildPacScript({
        host: state.proxyHost,
        port: state.proxyPort,
        domains: domains,
        exclude: FYT_DOMAINS.normalizeDomainList(state.excludeDomains)
      });
    }

    var job = state.enabled ? applyPac(pac) : clearPac();
    return job
      .then(function () {
        if (force) log('прокси перезаписан, доменов:', domains.length);
      })
      .catch(function (e) {
        log('не удалось применить настройки прокси:', e && e.message);
        setBadge(false);
      });
  }

  function refresh() {
    return readSettings().then(function (next) {
      return apply(next, false);
    });
  }

  // 407 от нашего прокси: подставляем логин/пароль из настроек. В Firefox
  // ввод учётных данных делает сам браузер, поэтому слушатель только для Chromium.
  function registerAuthHandler() {
    if (IS_FIREFOX || !api.webRequest || !api.webRequest.onAuthRequired) return;
    var listener = function (details, callback) {
      var wantsAuth =
        details &&
        details.isProxy &&
        authCache.user &&
        String(details.challenger && details.challenger.host || '').toLowerCase() === authCache.host;
      if (!wantsAuth) {
        callback({});
        return;
      }
      callback({ authCredentials: { username: authCache.user, password: authCache.pass } });
    };
    try {
      api.webRequest.onAuthRequired.addListener(listener, { urls: ['<all_urls>'] }, ['asyncBlocking']);
    } catch (e) {
      log('onAuthRequired недоступен:', e && e.message);
    }
  }

  api.storage.onChanged.addListener(function (changes, area) {
    if (area !== 'sync' || !changes[STORAGE_KEY]) return;
    apply(FYT_SETTINGS.withDefaults(changes[STORAGE_KEY].newValue), true);
  });

  api.runtime.onInstalled.addListener(function () {
    readSettings().then(function (next) {
      return writeSettings(next).then(function () {
        return apply(next, true);
      });
    });
  });

  if (api.runtime.onStartup) {
    api.runtime.onStartup.addListener(refresh);
  }

  registerAuthHandler();

  // Сообщения из UI: сохранить настройки или отдать текущее состояние.
  api.runtime.onMessage.addListener(function (message, sender, sendResponse) {
    if (!message || !message.type) return;
    if (message.type === 'fyt:get') {
      readSettings().then(function (next) {
        sendResponse({
          settings: next,
          domains: next.enabled ? FYT_SETTINGS.collectDomains(next) : []
        });
      });
      return true;
    }
    if (message.type === 'fyt:save') {
      var next = FYT_SETTINGS.withDefaults(message.settings);
      writeSettings(next).then(function () {
        return apply(next, true);
      }).then(function () {
        sendResponse({
          ok: true,
          settings: next,
          domains: next.enabled ? FYT_SETTINGS.collectDomains(next) : []
        });
      });
      return true;
    }
  });

  // После перезапуска service worker (Chromium) настройки прокси живут в браузере,
  // но бейдж и кэш авторизации нужно восстановить.
  refresh();
})();
