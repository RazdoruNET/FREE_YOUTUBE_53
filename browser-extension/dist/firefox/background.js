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
  // Имя должно совпадать с HOST_NAME в desktop/native_messaging.py.
  var NATIVE_HOST = 'com.razdor.free_youtube_53';
  var LOOPBACK = ['127.0.0.1', 'localhost', '::1', '[::1]'];

  var action = api.action || api.browserAction;
  var state = null;
  // Состояние самого прокси: idle|starting|running|external|stopping|stopped|unavailable|error.
  var proxyService = { state: 'idle', detail: '' };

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

  /**
   * Вызов native messaging host (см. desktop/native_host.py). Возвращает
   * {ok:true,...} от хоста либо {ok:false, unavailable:true}, если хост не
   * установлен или не ответил.
   */
  function callNative(payload, timeoutMs) {
    return new Promise(function (resolve) {
      var settled = false;
      var timer = setTimeout(function () {
        finish({ ok: false, error: 'приложение Free YouTube 53 не ответило за ' + Math.round(timeoutMs / 1000) + ' с' });
      }, timeoutMs);

      function finish(result) {
        if (settled) return;
        settled = true;
        clearTimeout(timer);
        resolve(result);
      }

      function fromCallback(response) {
        var error = null;
        try {
          error = api.runtime.lastError;
        } catch (e) {
          error = e;
        }
        if (error) {
          finish({ ok: false, unavailable: true, error: error.message || String(error) });
          return;
        }
        finish(response || { ok: false, error: 'пустой ответ приложения' });
      }

      try {
        if (!api.runtime.sendNativeMessage) {
          finish({ ok: false, unavailable: true, error: 'runtime.sendNativeMessage недоступен' });
          return;
        }
        var maybe = api.runtime.sendNativeMessage(NATIVE_HOST, payload, fromCallback);
        if (maybe && typeof maybe.then === 'function') {
          maybe.then(fromCallback, function (e) {
            finish({ ok: false, unavailable: true, error: (e && e.message) || String(e) });
          });
        }
      } catch (e) {
        finish({ ok: false, unavailable: true, error: (e && e.message) || String(e) });
      }
    });
  }

  function relayOf(source) {
    source = source || {};
    // Настройки хранят relayUrl/relayAuth, а сообщение проверки — url/auth.
    var url = source.relayUrl !== undefined ? source.relayUrl : source.url;
    var auth = source.relayAuth !== undefined ? source.relayAuth : source.auth;
    return {
      url: String(url || '').trim(),
      auth: String(auth || '').trim()
    };
  }

  function setService(nextState, detail) {
    proxyService = { state: nextState, detail: detail || '' };
    log('прокси:', nextState, detail || '');
  }

  function connectError(result) {
    if (result && result.unavailable) {
      setService('unavailable', result.error || 'приложение Free YouTube 53 не запущено');
    } else {
      setService('error', (result && result.error) || 'неизвестная ошибка');
    }
  }

  /** Включает или выключает сам прокси вместе с настройкой браузера. */
  function syncProxy(next) {
    if (!next.enabled) {
      setService('stopping');
      return callNative({ cmd: 'stop', relay: relayOf(next) }, 15000).then(function (result) {
        if (!result || !result.ok) {
          connectError(result);
          return;
        }
        if (result.running) {
          // Остановить чужой процесс нельзя: им управляет трей или терминал.
          setService(result.external ? 'external' : 'running', 'процесс запущен не расширением');
          return;
        }
        setService('stopped');
      });
    }

    if (LOOPBACK.indexOf(String(next.proxyHost || '').toLowerCase()) === -1) {
      setService('external', 'прокси на удалённом хосте');
      return Promise.resolve();
    }

    setService('starting');
    return callNative({
      cmd: 'start',
      host: next.proxyHost,
      port: next.proxyPort,
      relay: relayOf(next)
    }, 45000)
      .then(function (result) {
        if (!result || !result.ok) {
          connectError(result);
          return;
        }
        if (result.skipped === 'remote') {
          setService('external', 'прокси на удалённом хосте');
          return;
        }
        setService(result.external ? 'external' : 'running');
      });
  }

  // Очередь не даёт двум вызовам (например, из storage.onChanged и fyt:save)
  // одновременно поднимать прокси на один порт.
  var syncQueue = Promise.resolve();
  function queueSync(next) {
    syncQueue = syncQueue.then(function () {
      return syncProxy(next);
    }, function () {
      return syncProxy(next);
    });
    return syncQueue;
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
      queueSync(state);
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
    // Запуск/остановка прокси не задерживает ответ UI: старт может занять секунды.
    queueSync(state);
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

  // Сообщения из UI: сохранить настройки или отдать текущее состояние.
  api.runtime.onMessage.addListener(function (message, sender, sendResponse) {
    if (!message || !message.type) return;
    if (message.type === 'fyt:get') {
      readSettings().then(function (next) {
        sendResponse({
          settings: next,
          domains: next.enabled ? FYT_SETTINGS.collectDomains(next) : [],
          proxy: proxyService
        });
      });
      return true;
    }
    if (message.type === 'fyt:proxy') {
      sendResponse(proxyService);
      return;
    }
    if (message.type === 'fyt:check-relay') {
      var relay = relayOf(message.relay || {});
      if (!relay.url) {
        sendResponse({ ok: false, error: 'укажите адрес релея' });
        return;
      }
      callNative({ cmd: 'check-relay', relay: relay }, 30000).then(function (result) {
        sendResponse(result || { ok: false, error: 'нет ответа от приложения' });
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
          domains: next.enabled ? FYT_SETTINGS.collectDomains(next) : [],
          proxy: proxyService
        });
      });
      return true;
    }
  });

  // После перезапуска service worker (Chromium) настройки прокси живут в браузере,
  // но бейдж и кэш авторизации нужно восстановить.
  refresh();
})();
