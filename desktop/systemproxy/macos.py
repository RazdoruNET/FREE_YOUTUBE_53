"""Системные настройки прокси в macOS через `networksetup`.

Настройки хранятся отдельно для каждого сетевого сервиса («Wi-Fi», «USB
10/100 LAN», …), поэтому включение затрагивает все активные сервисы сразу —
так прокси продолжает работать при переключении с Wi-Fi на кабель.

Перед включением сохраняется полный снимок: при выключении настройки
возвращаются ровно в исходное состояние, включая PAC и список исключений.
"""

from __future__ import annotations

import shlex
import subprocess
import tempfile
import os

from .base import ProxyConfig, SystemProxy, SystemProxyError

NETWORKSETUP = '/usr/sbin/networksetup'
OSASCRIPT = '/usr/bin/osascript'

# Список сервисов, которым можно менять настройки без запроса пароля, не
# гарантирован: на части систем networksetup требует администратора. Поэтому
# при отказе пакет команд повторяется одним вызовом через osascript.
_PERMISSION_MARKERS = ('administrator', 'permission', 'not permitted', 'operation not permitted')

# Локальные и частные адреса не должны идти через прокси: иначе браузер шлёт
# запросы вроде http://192.168.0.10:3000 на прокси и получает ошибку вместо
# ответа локального сервера. Записи добавляются к уже существующим исключениям
# пользователя и возвращаются как были при выключении.
LOCAL_BYPASS = (
    'localhost',
    '127.0.0.1',
    '127.0.0.0/8',
    '::1',
    '*.local',
    '169.254.0.0/16',
    '10.0.0.0/8',
    '172.16.0.0/12',
    '192.168.0.0/16',
)


class MacOSSystemProxy(SystemProxy):
    name = 'macOS (networksetup)'

    def services(self) -> list:
        """Включённые сетевые сервисы; отключённые помечены звёздочкой."""
        out = self._run('-listallnetworkservices')
        return [
            line.strip() for line in out.splitlines()[1:]
            if line.strip() and not line.lstrip().startswith('*')
        ]

    def capture(self) -> list:
        snapshot = []
        for service in self.services():
            pac_url, pac_enabled = self._read_pac(service)
            snapshot.append(ProxyConfig(
                service=service,
                http=self._read_proxy(service, 'webproxy'),
                https=self._read_proxy(service, 'securewebproxy'),
                pac_url=pac_url,
                pac_enabled=pac_enabled,
                bypass=self._read_bypass(service),
            ))
        return snapshot

    def enable(self, host: str, port: int) -> None:
        commands = []
        for service in self.services():
            commands += [
                ('-setwebproxy', service, host, str(port)),
                ('-setsecurewebproxy', service, host, str(port)),
                ('-setwebproxystate', service, 'on'),
                ('-setsecurewebproxystate', service, 'on'),
                # PAC перекрывает ручные настройки — на время работы выключаем.
                ('-setautoproxystate', service, 'off'),
            ]
            bypass = self._with_local_bypass(self._read_bypass(service))
            commands.append(('-setproxybypassdomains', service, *bypass))
        self._apply(commands)

    @staticmethod
    def _with_local_bypass(domains: list) -> list:
        """Дополняет исключения пользователя локальными адресами без дублей."""
        merged = list(domains)
        known = {item.lower() for item in merged}
        for item in LOCAL_BYPASS:
            if item.lower() not in known:
                merged.append(item)
                known.add(item.lower())
        return merged

    def restore(self, snapshot: list) -> None:
        """Возвращает настройки из снимка, трогая только отличающиеся поля."""
        commands = []
        for cfg in snapshot:
            current_url, current_pac = self._read_pac(cfg.service)
            if cfg.pac_url and current_url != cfg.pac_url:
                commands.append(('-setautoproxyurl', cfg.service, cfg.pac_url))
            if current_pac != cfg.pac_enabled:
                commands.append((
                    '-setautoproxystate', cfg.service,
                    'on' if cfg.pac_enabled else 'off',
                ))
            for kind, saved in (('webproxy', cfg.http), ('securewebproxy', cfg.https)):
                current = self._read_proxy(cfg.service, kind)
                server = saved.get('Server', '')
                if server == '(null)':
                    server = ''
                port = saved.get('Port', '0')
                if (current.get('Server', ''), current.get('Port', '')) != (server, port):
                    commands.append(('-set' + kind, cfg.service, server, port))
                if (current.get('Enabled') == 'Yes') != (saved.get('Enabled') == 'Yes'):
                    commands.append((
                        '-set{}state'.format(kind), cfg.service,
                        'on' if saved.get('Enabled') == 'Yes' else 'off',
                    ))
            if self._read_bypass(cfg.service) != cfg.bypass:
                domains = cfg.bypass or ['Empty']
                commands.append(('-setproxybypassdomains', cfg.service, *domains))
        self._apply(commands)

    def disable(self, host: str, port: int, snapshot: list = None) -> None:
        if snapshot:
            self.restore(snapshot)
            return

        commands = []
        for service in self.services():
            for kind in ('webproxy', 'securewebproxy'):
                state = self._read_proxy(service, kind)
                if self._matches(state, host, port):
                    commands.append(('-set{}state'.format(kind), service, 'off'))
        self._apply(commands)

    def is_enabled(self, host: str, port: int) -> bool:
        """Быстрая проверка через `scutil --proxy` (эффективные настройки)."""
        effective = self._effective_proxy()
        if effective is not None:
            return self._matches(effective, host, port)
        for service in self.services():
            for kind in ('webproxy', 'securewebproxy'):
                if self._matches(self._read_proxy(service, kind), host, port):
                    return True
        return False

    def _effective_proxy(self) -> dict:
        """HTTP/HTTPS-прокси основного подключения или None, если scutil недоступен."""
        try:
            proc = subprocess.run(
                ['/usr/sbin/scutil', '--proxy'], capture_output=True, text=True, timeout=15)
        except (OSError, subprocess.TimeoutExpired):
            return None
        if proc.returncode != 0:
            return None
        values = {}
        for line in proc.stdout.splitlines():
            key, _, value = line.partition(':')
            if value:
                values[key.strip()] = value.strip()
        for prefix in ('HTTPS', 'HTTP'):
            if values.get(prefix + 'Enable') == '1':
                return {
                    'Enabled': 'Yes',
                    'Server': values.get(prefix + 'Proxy', ''),
                    'Port': values.get(prefix + 'Port', ''),
                }
        return {'Enabled': 'No'}

    @staticmethod
    def _matches(state: dict, host: str, port: int) -> bool:
        return (
            state.get('Enabled') == 'Yes'
            and state.get('Server') == host
            and str(state.get('Port')) == str(port)
        )

    def _read_proxy(self, service: str, kind: str) -> dict:
        data = {}
        for line in self._run('-get' + kind, service).splitlines():
            key, _, value = line.partition(':')
            if value:
                data[key.strip()] = value.strip()
        return data

    def _read_pac(self, service: str) -> tuple:
        data = self._read_proxy(service, 'autoproxyurl')
        url = data.get('URL', '')
        if url in ('(null)', ''):
            return '', False
        return url, data.get('Enabled') == 'Yes'

    def _read_bypass(self, service: str) -> list:
        # networksetup печатает список через пробел в одной строке, а при пустом
        # списке — фразу «There aren't any bypass domains set on …».
        domains = []
        for line in self._run('-getproxybypassdomains', service).splitlines():
            value = line.strip()
            if not value or value.lower().startswith("there aren't"):
                continue
            domains.extend(value.split())
        return domains

    def _run(self, *args: str) -> str:
        try:
            proc = subprocess.run(
                [NETWORKSETUP, *args], capture_output=True, text=True, timeout=30)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise SystemProxyError('networksetup {}: {}'.format(args[0], exc)) from exc
        if proc.returncode != 0:
            message = (proc.stderr or proc.stdout).strip() or 'код {}'.format(proc.returncode)
            raise SystemProxyError('networksetup {}: {}'.format(args[0], message))
        return proc.stdout

    def _apply(self, commands: list) -> None:
        """Выполняет пакет команд, при нехватке прав — через запрос пароля."""
        for index, command in enumerate(commands):
            try:
                self._run(*command)
            except SystemProxyError as exc:
                if any(marker in str(exc).lower() for marker in _PERMISSION_MARKERS):
                    self._run_privileged(commands[index:])
                    return
                raise

    def _run_privileged(self, commands: list) -> None:
        """Один запрос пароля на весь пакет команд через osascript."""
        script = '#!/bin/sh\nset -e\n' + '\n'.join(
            ' '.join(shlex.quote(part) for part in command) for command in commands
        ) + '\n'
        handle, path = tempfile.mkstemp(prefix='yt-proxy-', suffix='.sh')
        try:
            with os.fdopen(handle, 'w') as stream:
                stream.write(script)
            os.chmod(path, 0o755)
            applescript = 'do shell script "{}" with administrator privileges'.format(
                '/bin/sh ' + path)
            proc = subprocess.run(
                [OSASCRIPT, '-e', applescript], capture_output=True, text=True, timeout=300)
            if proc.returncode != 0:
                raise SystemProxyError(
                    'не удалось применить настройки прокси: '
                    + (proc.stderr or proc.stdout).strip())
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass
