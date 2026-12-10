/*
 * Списки доменов должны совпадать с proxy.py (YOUTUBE_DOMAINS, TELEGRAM_DOMAINS,
 * INSTAGRAM_DOMAINS, FACEBOOK_DOMAINS, TIKTOK_DOMAINS, GEMINI_DOMAINS).
 * Рассинхрон ловит тест test/domains.test.js.
 *
 * Файл подключается как обычный скрипт (importScripts в service worker и
 * background.scripts в Firefox), поэтому никаких import/export.
 */
(function (root) {
  'use strict';

  var GROUPS = [
    {
      id: 'youtube',
      label: 'YouTube',
      note: 'SNI-Swap через прокси (нужен сертификат certs/ca.pem)',
      domains: [
        'youtube.com',
        'googlevideo.com',
        'ytimg.com',
        'ggpht.com',
        'youtu.be',
        'youtube-nocookie.com',
        'youtubeeducation.com',
        'yt.be',
        'youtube.googleapis.com'
      ]
    },
    {
      id: 'telegram',
      label: 'Telegram',
      note: 'SNI-Swap через прокси или релей Telegram',
      domains: [
        'telegram.org',
        'td.ru',
        't.me',
        't.gd',
        'tdesktop.com',
        'relay-chat.adw.team',
        'panel.adw.team'
      ]
    },
    {
      id: 'instagram',
      label: 'Instagram',
      note: 'Обычный туннель, TLS не вскрывается',
      domains: ['instagram.com', 'cdninstagram.com', 'fbcdn.net']
    },
    {
      id: 'facebook',
      label: 'Facebook',
      domains: ['facebook.com', 'fb.com', 'facebook.net', 'messenger.com', 'fbsbx.com', 'arkoselabs.com']
    },
    {
      id: 'tiktok',
      label: 'TikTok',
      domains: [
        'tiktok.com',
        'tiktokv.com',
        'tiktokcdn.com',
        'tiktokcdn-us.com',
        'tiktokv.us',
        'ttwstatic.com',
        'ibytedtos.com',
        'byteoversea.com'
      ]
    },
    {
      id: 'gemini',
      label: 'Gemini',
      note: 'Нужен релей в поддерживаемой стране (YT_PROXY_GEMINI_RELAY)',
      domains: [
        'generativelanguage.googleapis.com',
        'cloudcode-pa.googleapis.com',
        'aiplatform.googleapis.com',
        'oauth2.googleapis.com',
        'accounts.google.com',
        'www.googleapis.com',
        'play.googleapis.com',
        'cloudresourcemanager.googleapis.com',
        'iamcredentials.googleapis.com',
        'monitoring.googleapis.com',
        'gemini.google.com',
        'aistudio.google.com',
        'alkalimakersuite-pa.clients6.google.com',
        'waa-pa.clients6.google.com'
      ]
    }
  ];

  /**
   * Приводит ввод пользователя к домену: убирает схему, путь, порт и "*.".
   * Несколько доменов можно разделять запятой, точкой с запятой или переносом.
   */
  function normalizeDomainList(text) {
    var out = [];
    if (!text) return out;
    var parts = String(text).split(/[\s,;]+/);
    for (var i = 0; i < parts.length; i++) {
      var raw = parts[i].trim().toLowerCase();
      if (!raw) continue;
      raw = raw.replace(/^[a-z][a-z0-9+.-]*:\/\//, '');
      raw = raw.split('/')[0].split('?')[0].split('#')[0];
      raw = raw.replace(/:\d+$/, '');
      raw = raw.replace(/^\*\./, '').replace(/^\./, '').replace(/\.$/, '');
      if (!raw || raw.indexOf('.') === -1) continue;
      if (out.indexOf(raw) === -1) out.push(raw);
    }
    return out;
  }

  /** Гость принадлежит домену из списка: сам домен или его поддомен. */
  function matchesHost(host, domain) {
    var name = String(host || '').toLowerCase().replace(/\.$/, '');
    var base = String(domain || '').toLowerCase();
    return name === base || name.slice(-base.length - 1) === '.' + base;
  }

  function matchesAny(host, domains) {
    for (var i = 0; i < domains.length; i++) {
      if (matchesHost(host, domains[i])) return true;
    }
    return false;
  }

  var api = {
    GROUPS: GROUPS,
    normalizeDomainList: normalizeDomainList,
    matchesHost: matchesHost,
    matchesAny: matchesAny,
    groupById: function (id) {
      for (var i = 0; i < GROUPS.length; i++) {
        if (GROUPS[i].id === id) return GROUPS[i];
      }
      return null;
    }
  };

  root.FYT_DOMAINS = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof self !== 'undefined' ? self : globalThis);
