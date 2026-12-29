/*
 * Настройки расширения: значения по умолчанию и сборка списка доменов.
 * Используется и в фоне, и в UI, поэтому обычный скрипт без import/export.
 */
(function (root) {
  'use strict';

  var DEFAULTS = {
    enabled: true,
    proxyHost: '127.0.0.1',
    proxyPort: 8443,
    groups: {
      youtube: true,
      telegram: true,
      instagram: true,
      facebook: true,
      tiktok: true,
      gemini: true
    },
    // accounts.google.com по умолчанию напрямую: через чужой IP Google может
    // потребовать подтверждение аккаунта (см. README).
    extraDomains: '',
    excludeDomains: 'accounts.google.com',
    // Необязательный релей для сервисов, которые провайдер блокирует по IP
    // (Telegram и др.). Пусто — трафик идёт напрямую.
    relayUrl: '',
    relayAuth: ''
  };

  var domainApi = root.FYT_DOMAINS || (typeof require === 'function' ? require('./domains.js') : null);

  function clone(value) {
    return JSON.parse(JSON.stringify(value));
  }

  /** Дополняет сохранённое состояние значениями по умолчанию. */
  function withDefaults(stored) {
    var state = clone(DEFAULTS);
    if (!stored || typeof stored !== 'object') return state;
    Object.keys(DEFAULTS).forEach(function (key) {
      if (stored[key] === undefined || stored[key] === null) return;
      if (key === 'groups') {
        state.groups = Object.assign(state.groups, stored.groups || {});
      } else {
        state[key] = stored[key];
      }
    });
    state.enabled = !!state.enabled;
    state.proxyPort = parseInt(state.proxyPort, 10) || DEFAULTS.proxyPort;
    return state;
  }

  /** Домены выбранных групп + свои домены, минус исключения. */
  function collectDomains(state) {
    if (!domainApi) return [];
    var groups = state.groups || {};
    var domains = [];
    var exclude = domainApi.normalizeDomainList(state.excludeDomains);

    domainApi.GROUPS.forEach(function (group) {
      if (!groups[group.id]) return;
      group.domains.forEach(function (domain) {
        if (domains.indexOf(domain) === -1) domains.push(domain);
      });
    });

    domainApi.normalizeDomainList(state.extraDomains).forEach(function (domain) {
      if (domains.indexOf(domain) === -1) domains.push(domain);
    });

    return domains.filter(function (domain) {
      return exclude.indexOf(domain) === -1;
    });
  }

  var api = { DEFAULTS: DEFAULTS, withDefaults: withDefaults, collectDomains: collectDomains };

  root.FYT_SETTINGS = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof self !== 'undefined' ? self : globalThis);
