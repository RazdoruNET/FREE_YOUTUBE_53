(function () {
  'use strict';

  var PLATFORM =
    (typeof self !== 'undefined' && self.FYT_PLATFORM) ||
    (/Firefox\//.test(navigator.userAgent) ? 'firefox' : 'chromium');
  var IS_FIREFOX = PLATFORM === 'firefox';
  var api = IS_FIREFOX && typeof browser !== 'undefined' ? browser : chrome;
  var el = function (id) { return document.getElementById(id); };
  var saved = null;

  if (location.search.indexOf('options=1') !== -1) {
    document.body.classList.add('standalone');
  }

  function send(message, timeoutMs) {
    return new Promise(function (resolve) {
      var done = false;
      var reply = function (response) {
        if (done) return;
        done = true;
        resolve(response);
      };
      try {
        var maybe = api.runtime.sendMessage(message, reply);
        if (maybe && typeof maybe.then === 'function') {
          maybe.then(reply).catch(function () { reply(null); });
        }
      } catch (e) {
        reply(null);
      }
      setTimeout(function () { reply(null); }, timeoutMs || 3000);
    });
  }

  function setStatus(text, kind) {
    var node = el('status');
    node.textContent = text || '';
    node.className = 'status' + (kind ? ' ' + kind : '');
  }

  var proxyTimer = null;

  function describeProxy(proxy) {
    var state = proxy && proxy.state;
    if (state === 'running') return 'Прокси запущен';
    if (state === 'external') return 'Прокси запущен другим процессом';
    if (state === 'stopped') return 'Прокси остановлен';
    if (state === 'starting') return 'Включаю прокси…';
    if (state === 'stopping') return 'Останавливаю прокси…';
    if (state === 'unavailable') {
      return 'Прокси не запущен: откройте приложение Free YouTube 53';
    }
    if (state === 'error') {
      return 'Прокси не запустился' + (proxy.detail ? ': ' + proxy.detail : '');
    }
    return '';
  }

  var PROXY_PENDING = { idle: true, starting: true, stopping: true };

  /** Опрашивает фон, пока прокси стартует или останавливается. */
  function trackProxy(enabled, domains) {
    clearTimeout(proxyTimer);
    var attempts = 0;

    function finish(proxy) {
      var text = describeProxy(proxy);
      var kind = 'ok';
      if (!text) {
        text = enabled ? 'Доменов: ' + domains : 'Выключено';
      } else if (proxy.state === 'unavailable' || proxy.state === 'error') {
        kind = 'bad';
      } else if (enabled && proxy.state === 'running') {
        text += ' · доменов ' + domains;
      }
      setStatus(text, kind);
    }

    function tick() {
      send({ type: 'fyt:proxy' }).then(function (proxy) {
        var pending = !proxy || PROXY_PENDING[proxy.state] === true;
        if (pending && attempts++ < 40) {
          setStatus(enabled ? 'Включаю прокси…' : 'Останавливаю прокси…');
          proxyTimer = setTimeout(tick, 700);
          return;
        }
        if (!proxy) {
          setStatus('Нет ответа от фона', 'bad');
          return;
        }
        finish(proxy);
      });
    }

    tick();
  }

  function buildGroups(settings) {
    var box = el('groups');
    box.textContent = '';
    FYT_DOMAINS.GROUPS.forEach(function (group) {
      var wrap = document.createElement('label');
      wrap.className = 'group';

      var input = document.createElement('input');
      input.type = 'checkbox';
      input.dataset.group = group.id;
      input.checked = !!(settings.groups && settings.groups[group.id]);

      var text = document.createElement('span');
      var label = document.createElement('span');
      label.className = 'label';
      label.textContent = group.label;
      text.appendChild(label);
      if (group.note) {
        var note = document.createElement('span');
        note.className = 'note';
        note.textContent = group.note;
        text.appendChild(note);
      }

      wrap.appendChild(input);
      wrap.appendChild(text);
      box.appendChild(wrap);
    });
  }

  function render(state) {
    saved = state;
    el('enabled').checked = !!state.enabled;
    el('proxyHost').value = state.proxyHost || '';
    el('proxyPort').value = state.proxyPort || '';
    el('extraDomains').value = state.extraDomains || '';
    el('excludeDomains').value = state.excludeDomains || '';
    if (el('relayUrl')) el('relayUrl').value = state.relayUrl || '';
    if (el('relayAuth')) el('relayAuth').value = state.relayAuth || '';
    buildGroups(state);
    updateMode();
  }

  function readForm() {
    var groups = {};
    Array.prototype.forEach.call(
      document.querySelectorAll('#groups input[data-group]'),
      function (input) { groups[input.dataset.group] = input.checked; }
    );

    return {
      enabled: el('enabled').checked,
      proxyHost: el('proxyHost').value.trim() || '127.0.0.1',
      proxyPort: parseInt(el('proxyPort').value, 10) || 8443,
      groups: groups,
      extraDomains: el('extraDomains').value.trim(),
      excludeDomains: el('excludeDomains').value.trim(),
      relayUrl: el('relayUrl') ? el('relayUrl').value.trim() : '',
      relayAuth: el('relayAuth') ? el('relayAuth').value.trim() : ''
    };
  }

  function updateMode() {
    var state = readForm();
    el('mode').textContent = state.enabled
      ? 'прокси ' + state.proxyHost + ':' + state.proxyPort
      : 'выключен — трафик напрямую';
  }

  function save() {
    var state = readForm();
    setStatus('Применяю…');
    return send({ type: 'fyt:save', settings: state }).then(function (response) {
      if (!response || !response.ok) {
        setStatus('Не удалось сохранить', 'bad');
        return;
      }
      saved = response.settings;
      updateMode();
      trackProxy(response.settings.enabled, response.domains.length);
    });
  }

  function probe() {
    var state = readForm();
    var url = 'http://' + state.proxyHost + ':' + state.proxyPort + '/';
    var controller = typeof AbortController !== 'undefined' ? new AbortController() : null;
    var timer = setTimeout(function () { if (controller) controller.abort(); }, 2500);

    setStatus('Проверяю…');
    fetch(url, { mode: 'no-cors', cache: 'no-store', signal: controller ? controller.signal : undefined })
      .then(function () {
        setStatus('Порт отвечает', 'ok');
      })
      .catch(function (e) {
        // no-cors + ответ 400 от прокси всё равно дают opaque-ответ; ошибка
        // означает, что порт закрыт или прокси не запущен.
        setStatus(e && e.name === 'AbortError' ? 'Нет ответа за 2.5 с' : 'Прокси не отвечает', 'bad');
      })
      .then(function () { clearTimeout(timer); });
  }

  function probeRelay() {
    var relay = {
      url: el('relayUrl') ? el('relayUrl').value.trim() : '',
      auth: el('relayAuth') ? el('relayAuth').value.trim() : ''
    };
    if (!relay.url) {
      setStatus('Укажите адрес релея', 'bad');
      return;
    }
    setStatus('Проверяю релей…');
    send({ type: 'fyt:check-relay', relay: relay }, 30000).then(function (response) {
      if (response && response.ok) {
        setStatus('Релей отвечает', 'ok');
      } else {
        setStatus((response && (response.error || response.detail)) || 'Релей не отвечает', 'bad');
      }
    });
  }

  function load() {
    return send({ type: 'fyt:get' }).then(function (response) {
      if (response && response.settings) {
        render(response.settings);
        trackProxy(response.settings.enabled, response.domains.length);
        return;
      }
      // Фон мог ещё не проснуться — читаем настройки напрямую.
      return Promise.resolve(api.storage.sync.get('settings')).then(function (items) {
        render(FYT_SETTINGS.withDefaults(items && items.settings));
      });
    });
  }

  el('save').addEventListener('click', save);
  el('test').addEventListener('click', probe);
  if (el('testRelay')) el('testRelay').addEventListener('click', probeRelay);
  el('enabled').addEventListener('change', function () { updateMode(); save(); });
  ['proxyHost', 'proxyPort'].forEach(function (id) {
    el(id).addEventListener('input', updateMode);
    el(id).addEventListener('change', save);
  });

  load();
})();
