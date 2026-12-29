"""Пути приложения и управление процессом прокси.

Модуль не зависит от платформы: он только запускает и останавливает
`proxy.py`, поэтому одинаково работает в обычном запуске из репозитория и
внутри собранного бандла (PyInstaller), где исходников рядом нет.
"""

from __future__ import annotations

import hashlib
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

APP_ID = 'FREE_YOUTUBE_53'
DISPLAY_NAME = 'FREE YOUTUBE'
PROXY_HOST = '127.0.0.1'
PROXY_PORT = int(os.environ.get('YT_PROXY_PORT', '8443'))

REPO_ROOT = Path(__file__).resolve().parent.parent
FROZEN = bool(getattr(sys, 'frozen', False))
WORKER_FLAG = '--proxy-worker'


class ProxyError(RuntimeError):
    """Прокси не поднялся или упал при старте."""


def app_data_dir() -> Path:
    """Записываемый каталог приложения (сертификаты, состояние)."""
    if sys.platform == 'darwin':
        base = Path.home() / 'Library' / 'Application Support'
    elif os.name == 'nt':
        base = Path(os.environ.get('APPDATA') or Path.home() / 'AppData' / 'Roaming')
    else:
        base = Path(os.environ.get('XDG_DATA_HOME') or Path.home() / '.local' / 'share')
    return base / APP_ID


def log_dir() -> Path:
    if sys.platform == 'darwin':
        return Path.home() / 'Library' / 'Logs' / APP_ID
    return app_data_dir() / 'logs'


def log_file() -> Path:
    return log_dir() / 'proxy.log'


def certs_dir() -> Path:
    """Запуск из репозитория использует его certs/, бандл — свой каталог."""
    if not FROZEN and (REPO_ROOT / 'proxy.py').exists():
        return REPO_ROOT / 'certs'
    return app_data_dir() / 'certs'


def state_file() -> Path:
    return app_data_dir() / 'state.json'


def relay_file() -> Path:
    return app_data_dir() / 'relay.json'


def normalize_relay(relay) -> dict:
    """Адрес релея и учётные данные из настроек расширения или None."""
    if not isinstance(relay, dict):
        return None
    url = str(relay.get('url') or '').strip()
    auth = str(relay.get('auth') or '').strip()
    if not url:
        return None
    if '://' not in url:
        # host:port без схемы — обычный HTTP-релей.
        host = url.split('/', 1)[0]
        if not host or any(ch.isspace() for ch in url):
            return None
    return {'url': url, 'auth': auth}


def load_relay() -> dict | None:
    try:
        data = json.loads(relay_file().read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    return normalize_relay(data)


def save_relay(relay) -> dict | None:
    """Сохраняет настройки релея в relay.json (права 600); пустой адрес удаляет."""
    normalized = normalize_relay(relay)
    path = relay_file()
    if normalized is None:
        try:
            path.unlink()
        except OSError:
            pass
        return None
    path.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(normalized, ensure_ascii=False) + '\n'
    # Создаём файл сразу с 0600 и подменяем атомарно: между write и chmod
    # пароль успел бы полежать читаемым для других пользователей.
    tmp = path.with_name(path.name + '.tmp')
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as fh:
            fh.write(data)
        os.replace(tmp, path)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return normalized


def relay_signature() -> str:
    """Короткий отпечаток настроек релея: по нему видно, нужен ли перезапуск прокси."""
    relay = load_relay()
    if relay is None:
        return ''
    raw = '{}\n{}'.format(relay['url'], relay.get('auth', ''))
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()[:16]


def work_dir() -> Path:
    """Рабочий каталог процесса прокси; в бандле его может ещё не быть."""
    path = app_data_dir() if FROZEN else REPO_ROOT
    path.mkdir(parents=True, exist_ok=True)
    return path


def proxy_env(host: str = None, port: int = None) -> dict:
    env = os.environ.copy()
    env['YT_PROXY_CERTS_DIR'] = str(certs_dir())
    env['PYTHONUNBUFFERED'] = '1'
    if host:
        env['YT_PROXY_LISTEN_HOST'] = host
    if port:
        env['YT_PROXY_PORT'] = str(port)
    relay = load_relay()
    if relay is not None:
        env['YT_PROXY_RELAY'] = relay['url']
        if relay.get('auth'):
            env['YT_PROXY_RELAY_AUTH'] = relay['auth']
        else:
            env.pop('YT_PROXY_RELAY_AUTH', None)
    return env


def worker_command(*args: str) -> list:
    """Команда запуска прокси: тем же Python, что и у приложения."""
    if FROZEN:
        return [sys.executable, WORKER_FLAG, *args]
    return [sys.executable, str(REPO_ROOT / 'proxy.py'), *args]


def enable_utf8_stdio() -> None:
    """UTF-8 в консоли: на Windows cp1252 роняет print с русским текстом."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding='utf-8', errors='replace')
        except (AttributeError, ValueError, OSError):
            pass


def _ensure_standard_streams() -> None:
    """В сборке без консоли sys.stdout/stderr бывают None — logging падает."""
    if sys.stdout is None:
        sys.stdout = open(os.devnull, 'w', encoding='utf-8')
    if sys.stderr is None:
        sys.stderr = open(os.devnull, 'w', encoding='utf-8')


def run_proxy_worker(args=None) -> int:
    """Режим воркера: выполняет CLI прокси внутри процесса приложения."""
    _ensure_standard_streams()
    argv = list(sys.argv[1:] if args is None else args)
    os.environ['YT_PROXY_CERTS_DIR'] = str(certs_dir())
    if not FROZEN and str(REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(REPO_ROOT))
    import proxy
    return proxy.cli(argv)


class ProxyRunner:
    """Держит процесс прокси и отличает «уже запущен кем-то другим»."""

    def __init__(self, host: str = PROXY_HOST, port: int = PROXY_PORT):
        self.host = host
        self.port = port
        self._proc = None
        self._log_handle = None

    @property
    def endpoint(self) -> tuple:
        return self.host, self.port

    def port_open(self, timeout: float = 0.8) -> bool:
        try:
            with socket.create_connection((self.host, self.port), timeout=timeout):
                return True
        except OSError:
            return False

    def running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def start(self, timeout: float = 40.0) -> str:
        """Поднимает прокси. Возвращает 'started' или 'external'.

        'external' — порт уже слушает другой процесс (прокси запущен вручную),
        второй поднимать не нужно.
        """
        if self.port_open():
            return 'external'

        log_path = log_file()
        log_path.parent.mkdir(parents=True, exist_ok=True)
        self._log_handle = open(log_path, 'ab', buffering=0)
        self._log_handle.write(
            '\n===== {} запуск прокси =====\n'.format(
                time.strftime('%Y-%m-%d %H:%M:%S')).encode()
        )
        self._proc = subprocess.Popen(
            worker_command(),
            stdin=subprocess.DEVNULL,
            stdout=self._log_handle,
            stderr=self._log_handle,
            env=proxy_env(self.host, self.port),
            cwd=str(work_dir()),
            start_new_session=True,
        )

        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self._proc.poll() is not None:
                raise self._startup_error(
                    'прокси завершился при запуске (код {})'.format(self._proc.returncode))
            if self.port_open(timeout=0.4):
                return 'started'
            time.sleep(0.2)
        self.stop()
        raise self._startup_error(
            'прокси не открыл порт {}:{} за {:.0f} с'.format(self.host, self.port, timeout))

    def _startup_error(self, message: str) -> 'ProxyError':
        """Добавляет к ошибке хвост журнала — там причина вроде «address in use»."""
        lines = [line for line in self.log_tail(1500).splitlines() if line.strip()]
        detail = ' / '.join(lines[-2:])
        return ProxyError('{}: {}'.format(message, detail) if detail else message)

    def stop(self, timeout: float = 6.0) -> None:
        proc, self._proc = self._proc, None
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=timeout)
        if self._log_handle is not None:
            try:
                self._log_handle.close()
            except OSError:
                pass
            self._log_handle = None

    def run_cli(self, *args: str, timeout: float = 90.0) -> subprocess.CompletedProcess:
        """Одноразовый запуск CLI прокси (--check-certs, --regen-certs и т.п.)."""
        return subprocess.run(
            worker_command(*args),
            capture_output=True,
            text=True,
            env=proxy_env(),  # CLI проверок не слушает порт
            cwd=str(work_dir()),
            timeout=timeout,
        )

    def log_tail(self, limit: int = 4000) -> str:
        try:
            data = log_file().read_bytes()[-limit:]
        except OSError:
            return ''
        return data.decode('utf-8', 'replace')
