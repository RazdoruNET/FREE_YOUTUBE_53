/*
 * Генератор PAC-скрипта. Тот же текст уходит в Chrome (mode: pac_script) и в
 * Firefox (proxyType: pacScript), поэтому здесь только чистые функции.
 */
(function (root) {
  'use strict';

  function normalizePort(port) {
    var n = parseInt(port, 10);
    if (!n || n < 1 || n > 65535) n = 8443;
    return n;
  }

  /**
   * Собирает PAC: в прокси уходят только https/wss к доменам из списка,
   * всё остальное — DIRECT, чтобы чужой трафик не проходил через прокси.
   */
  function buildPacScript(options) {
    var opts = options || {};
    var host = String(opts.host || '127.0.0.1').trim() || '127.0.0.1';
    var port = normalizePort(opts.port);
    var domains = [];
    var exclude = [];

    (opts.domains || []).forEach(function (d) {
      var name = String(d).trim().toLowerCase();
      if (name && domains.indexOf(name) === -1) domains.push(name);
    });
    (opts.exclude || []).forEach(function (d) {
      var name = String(d).trim().toLowerCase();
      if (name && exclude.indexOf(name) === -1) exclude.push(name);
    });

    // JSON-литерал в PAC: экранируем "</", чтобы скрипт нельзя было закрыть снаружи.
    var data = JSON.stringify({ d: domains, x: exclude }).replace(/<\//g, '<\\/');
    var proxy = 'PROXY ' + host + ':' + port;

    return [
      'var FYT = ' + data + ';',
      'function fytInList(host, list) {',
      '  for (var i = 0; i < list.length; i++) {',
      '    var d = list[i];',
      '    if (host === d) return true;',
      '    if (host.length > d.length && host.slice(-d.length - 1) === "." + d) return true;',
      '  }',
      '  return false;',
      '}',
      'function FindProxyForURL(url, host) {',
      '  var scheme = String(url).substring(0, 6).toLowerCase();',
      '  if (scheme !== "https:" && scheme !== "wss://") return "DIRECT";',
      '  host = String(host).toLowerCase();',
      '  if (host.charAt(host.length - 1) === ".") host = host.slice(0, -1);',
      '  if (FYT.x.length && fytInList(host, FYT.x)) return "DIRECT";',
      '  if (!fytInList(host, FYT.d)) return "DIRECT";',
      '  return "' + proxy + '";',
      '}',
      ''
    ].join('\n');
  }

  var api = { buildPacScript: buildPacScript, normalizePort: normalizePort };

  root.FYT_PAC = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof self !== 'undefined' ? self : globalThis);
