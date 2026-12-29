"""Native messaging host: запускает и останавливает `proxy.py` по команде расширения.

Браузер не даёт расширению запускать процессы, поэтому расширение говорит с
этим хостом по протоколу native messaging (4 байта длины + JSON на stdin/stdout).
Хост поднимает прокси отдельным процессом в новой сессии и запоминает его pid:
прокси переживает закрытие хоста, а следующая команда `stop` находит процесс по
pid-файлу.

Управляется только прокси, запущенный этим хостом. Если порт слушает чужой
процесс (трей, запуск из терминала), хост ничего не останавливает и сообщает
`external: true` — иначе можно погасить прокси, которым управляет трей, и
оставить систему без сети.
"""

from __future__ import annotations

import json
import os
import signal
import socket
import struct
import subprocess
import sys
import time
from pathlib import Path

from . import backend

HOST_NAME = 'com.razdor.free_youtube_53'
START_TIMEOUT = 40.0
STOP_TIMEOUT = 6.0
LOOPBACK_HOSTS = {'127.0.0.1', 'localhost', '::1', '::ffff:127.0.0.1'}
MAX_MESSAGE = 1024 * 1024


# --------------------------------------------------------------------------- #
# Журнал
# --------------------------------------------------------------------------- #

def log_path() -> Path:
    return backend.log_dir() / 'native-host.log'


def log(message: str, error: bool = False) -> None:
    try:
        path = log_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open('a', encoding='utf-8') as handle:
            handle.write('{} {}{}\n'.format(
                time.strftime('%Y-%m-%d %H:%M:%S'),
                'ОШИБКА: ' if error else '',
                message,
            ))
    except OSError:
        pass


# --------------------------------------------------------------------------- #
# Состояние процесса
# --------------------------------------------------------------------------- #

def pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def command_line(pid: int) -> str:
    """Командная строка процесса — чтобы не убить чужой pid после переиспользования."""
    if os.name == 'nt':
        return ''
    try:
        result = subprocess.run(
            ['ps', '-p', str(pid), '-o', 'command='],
            capture_output=True, text=True, timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return ''
    return result.stdout.strip()


def looks_like_proxy(pid: int) -> bool:
    line = command_line(pid)
    if not line:
        # ps может отсутствовать (минимальные окружения) — доверяем pid-файлу.
        return True
    return 'proxy.py' in line or '--proxy-worker' in line


def is_loopback(host: str) -> bool:
    return (host or '').strip().lower() in LOOPBACK_HOSTS


class ProxyController:
    """Жизненный цикл прокси, запущенного расширением."""

    def __init__(self, state_dir=None, probe=None, spawn=None):
        self.state_dir = Path(state_dir) if state_dir else backend.app_data_dir()
        self._probe = probe or self._tcp_open
        self._spawn = spawn or self._spawn_proxy

    # -- служебное ---------------------------------------------------------- #

    @property
    def pid_file(self) -> Path:
        return self.state_dir / 'proxy.pid.json'

    @staticmethod
    def _tcp_open(host: str, port: int, timeout: float = 0.8) -> bool:
        try:
            with socket.create_connection((host, port), timeout=timeout):
                return True
        except OSError:
            return False

    def _read_pid_file(self) -> dict | None:
        try:
            data = json.loads(self.pid_file.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return None
        if not isinstance(data, dict) or not isinstance(data.get('pid'), int):
            return None
        return data

    def _write_pid_file(self, pid: int, host: str, port: int) -> None:
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.pid_file.write_text(
            json.dumps({'pid': pid, 'host': host, 'port': port,
                        'relay': backend.relay_signature(),
                        'started': time.strftime('%Y-%m-%dT%H:%M:%S')}),
            encoding='utf-8',
        )

    def _clear_pid_file(self) -> None:
        try:
            self.pid_file.unlink()
        except OSError:
            pass

    def managed(self) -> dict | None:
        """Запись о живом прокси, который запустили мы, иначе None."""
        record = self._read_pid_file()
        if record is None:
            return None
        if pid_alive(record['pid']) and looks_like_proxy(record['pid']):
            return record
        self._clear_pid_file()
        return None

    def _stop_managed(self) -> bool:
        record = self._read_pid_file()
        if record is None:
            return False
        pid = record['pid']
        self._clear_pid_file()
        if not pid_alive(pid) or not looks_like_proxy(pid):
            return False
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            return False
        deadline = time.monotonic() + STOP_TIMEOUT
        while time.monotonic() < deadline:
            if not pid_alive(pid):
                return True
            time.sleep(0.1)
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass
        log('прокси не завершился за {:.0f} с, отправлен SIGKILL'.format(STOP_TIMEOUT))
        return True

    # -- команды ------------------------------------------------------------ #

    def status(self) -> dict:
        record = self.managed()
        host = record['host'] if record else backend.PROXY_HOST
        port = record['port'] if record else backend.PROXY_PORT
        running = self._probe(host, port)
        return {
            'ok': True,
            'running': running,
            'managed': record is not None,
            'external': record is None and running,
            'host': host,
            'port': port,
        }

    def start(self, host: str, port: int, restart: bool = False) -> dict:
        if not is_loopback(host):
            # Прокси снаружи: локальный процесс поднимать не нужно.
            return {'ok': True, 'running': None, 'skipped': 'remote', 'host': host, 'port': port}

        managed = self.managed()
        if self._probe(host, port):
            if managed is not None and managed['host'] == host and managed['port'] == port:
                if not restart:
                    return {'ok': True, 'running': True, 'managed': True,
                            'host': host, 'port': port}
                # Сменились настройки релея: перезапускаем свой процесс.
                log('настройки релея изменились — перезапуск прокси')
                self._stop_managed()
                deadline = time.monotonic() + STOP_TIMEOUT
                while time.monotonic() < deadline and self._probe(host, port):
                    time.sleep(0.1)
            else:
                return {'ok': True, 'running': True, 'managed': False, 'external': True,
                        'host': host, 'port': port}

        # Порт свободен. Если наш прежний прокси слушает другой порт — гасим его.
        if managed is not None and (managed['host'], managed['port']) != (host, port):
            log('перезапуск прокси: {}:{} -> {}:{}'.format(
                managed['host'], managed['port'], host, port))
            self._stop_managed()

        proc = self._spawn(host, port)
        deadline = time.monotonic() + START_TIMEOUT
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                self._clear_pid_file()
                return {'ok': False, 'host': host, 'port': port, 'error': self._startup_error(
                    'прокси завершился при запуске (код {})'.format(proc.returncode))}
            if self._probe(host, port):
                self._write_pid_file(proc.pid, host, port)
                return {'ok': True, 'running': True, 'managed': True, 'pid': proc.pid,
                        'host': host, 'port': port}
            time.sleep(0.2)

        try:
            proc.terminate()
        except OSError:
            pass
        return {'ok': False, 'host': host, 'port': port, 'error': self._startup_error(
            'прокси не открыл {}:{} за {:.0f} с'.format(host, port, START_TIMEOUT))}

    def stop(self) -> dict:
        record = self.managed()
        stopped = self._stop_managed()
        if record is not None:
            host, port = record['host'], record['port']
        else:
            host, port = backend.PROXY_HOST, backend.PROXY_PORT
        running = self._probe(host, port)
        return {
            'ok': True,
            'stopped': stopped,
            'running': running,
            'external': record is None and running,
            'host': host,
            'port': port,
        }

    # -- запуск процесса ---------------------------------------------------- #

    def _spawn_proxy(self, host: str, port: int):
        log_file = backend.log_file()
        log_file.parent.mkdir(parents=True, exist_ok=True)
        handle = open(log_file, 'ab', buffering=0)
        handle.write('\n===== {} запуск прокси из расширения =====\n'.format(
            time.strftime('%Y-%m-%d %H:%M:%S')).encode())
        cwd = backend.work_dir()
        try:
            proc = subprocess.Popen(
                backend.worker_command(),
                stdin=subprocess.DEVNULL,
                stdout=handle,
                stderr=handle,
                env=backend.proxy_env(host, port),
                cwd=str(cwd),
                start_new_session=True,
            )
        except OSError:
            handle.close()
            raise
        # Ребёнок уже получил свои дескрипторы; родителю журнал больше не нужен.
        handle.close()
        log('прокси запущен: pid {}, {}:{}'.format(proc.pid, host, port))
        return proc

    @staticmethod
    def _startup_error(message: str) -> str:
        try:
            data = backend.log_file().read_bytes()[-1500:]
        except OSError:
            return message
        lines = [line for line in data.decode('utf-8', 'replace').splitlines() if line.strip()]
        detail = ' / '.join(lines[-2:])
        return '{}: {}'.format(message, detail) if detail else message


# --------------------------------------------------------------------------- #
# Протокол native messaging
# --------------------------------------------------------------------------- #

def _stdin_binary():
    """Поток ввода, даже если интерфейс собран без консоли (sys.stdin = None)."""
    stream = sys.stdin
    if stream is not None and hasattr(stream, 'buffer'):
        return stream.buffer
    return os.fdopen(0, 'rb', buffering=0)


def _stdout_binary():
    stream = sys.stdout
    if stream is not None and hasattr(stream, 'buffer'):
        return stream.buffer
    return os.fdopen(1, 'wb', buffering=0)


def read_message(stream=None) -> dict | None:
    stream = stream if stream is not None else _stdin_binary()
    header = stream.read(4)
    if len(header) < 4:
        return None
    (length,) = struct.unpack('<I', header)
    if length == 0 or length > MAX_MESSAGE:
        raise ValueError('недопустимая длина сообщения: {}'.format(length))
    payload = stream.read(length)
    if len(payload) != length:
        raise ValueError('сообщение оборвано')
    return json.loads(payload.decode('utf-8'))


def write_message(message: dict, stream=None) -> None:
    stream = stream if stream is not None else _stdout_binary()
    data = json.dumps(message, ensure_ascii=False).encode('utf-8')
    stream.write(struct.pack('<I', len(data)))
    stream.write(data)
    stream.flush()


def _save_relay_from_message(message: dict) -> None:
    if 'relay' in message:
        backend.save_relay(message.get('relay'))


def _relay_changed(controller: ProxyController) -> bool:
    record = controller.managed()
    if record is None:
        return False
    return record.get('relay', '') != backend.relay_signature()


def check_relay(relay) -> dict:
    """Проверяет релей отдельным процессом (`proxy.py --check-relay`)."""
    normalized = backend.normalize_relay(relay)
    if normalized is None:
        return {'ok': False, 'error': 'укажите адрес релея'}
    env = os.environ.copy()
    if normalized.get('auth'):
        env['YT_PROXY_RELAY_AUTH'] = normalized['auth']
    else:
        env.pop('YT_PROXY_RELAY_AUTH', None)
    try:
        result = subprocess.run(
            backend.worker_command('--check-relay', normalized['url']),
            capture_output=True, text=True, timeout=25, env=env,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return {'ok': False, 'error': 'проверка не запустилась: {}'.format(exc)}
    output = (result.stderr or result.stdout or '').strip().splitlines()
    detail = output[-1] if output else ''
    if result.returncode == 0:
        return {'ok': True, 'detail': detail}
    return {'ok': False, 'error': detail or 'релей не ответил'}


def handle_message(message: dict, controller: ProxyController) -> dict:
    if not isinstance(message, dict):
        return {'ok': False, 'error': 'ожидался JSON-объект'}
    command = message.get('cmd')
    try:
        if command == 'status':
            return controller.status()
        if command == 'start':
            host = str(message.get('host') or backend.PROXY_HOST).strip()
            raw_port = message.get('port')
            port = int(raw_port) if raw_port is not None else backend.PROXY_PORT
            if not 1 <= port <= 65535:
                return {'ok': False, 'error': 'недопустимый порт: {}'.format(port)}
            _save_relay_from_message(message)
            restart = _relay_changed(controller)
            return controller.start(host, port, restart=restart)
        if command == 'stop':
            _save_relay_from_message(message)
            return controller.stop()
        if command == 'relay':
            _save_relay_from_message(message)
            record = controller.managed()
            changed = record is not None and record.get('relay', '') != backend.relay_signature()
            if changed:
                return controller.start(record['host'], record['port'], restart=True)
            return {'ok': True, 'saved': True}
        if command == 'check-relay':
            return check_relay(message.get('relay'))
        return {'ok': False, 'error': 'неизвестная команда: {}'.format(command)}
    except Exception as exc:  # хост должен ответить даже на неожиданную ошибку
        log('команда {} не выполнена: {}'.format(command, exc), error=True)
        return {'ok': False, 'error': str(exc)}


def main(argv=None) -> int:
    controller = ProxyController()
    log('хост запущен, браузер: {}'.format(os.environ.get('FYT_BROWSER', 'неизвестно')))
    while True:
        try:
            message = read_message()
        except (OSError, ValueError) as exc:
            log('не удалось прочитать сообщение: {}'.format(exc), error=True)
            return 1
        if message is None:
            return 0
        try:
            write_message(handle_message(message, controller))
        except OSError as exc:
            log('не удалось отправить ответ: {}'.format(exc), error=True)
            return 1


if __name__ == '__main__':
    sys.exit(main())
