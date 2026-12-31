"""Приложение в меню-баре: включение и выключение прокси одним кликом.

Запуск из репозитория:

    python3 -m desktop.app

Собранный бандл macOS запускается обычным двойным кликом по
`dist/FREE YOUTUBE.app`; внутри него тот же код, а `proxy.py` работает
отдельным процессом на встроенном интерпретаторе.
"""

from __future__ import annotations

import hashlib
import logging
import os
import shlex
import signal
import ssl
import subprocess
import sys
import threading
import xml.sax.saxutils
from pathlib import Path

from . import backend, icons, systemproxy
from .mainthread import Dispatcher

log = logging.getLogger('desktop')

STATUS_OFF = 'off'
STATUS_ON = 'on'
STATUS_BUSY = 'busy'

AUTOSTART_LABEL = 'net.razdor.free-youtube-tray'


# --------------------------------------------------------------------------- #
# Вспомогательные функции ОС
# --------------------------------------------------------------------------- #

def notify(message: str, title: str = backend.DISPLAY_NAME) -> None:
    """Уведомление центра уведомлений (не критично, если не покажется)."""
    if sys.platform != 'darwin':
        return
    text = message.strip().replace('\n', ' ')
    if len(text) > 240:
        text = text[:237] + '…'
    script = 'display notification {} with title {}'.format(
        _applescript_string(text), _applescript_string(title))
    try:
        subprocess.run(['/usr/bin/osascript', '-e', script],
                       capture_output=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        log.debug('уведомление не показано', exc_info=True)


def _applescript_string(value: str) -> str:
    return '"{}"'.format(value.replace('\\', '\\\\').replace('"', '\\"'))


def autostart_path() -> Path:
    return Path.home() / 'Library' / 'LaunchAgents' / (AUTOSTART_LABEL + '.plist')


def autostart_enabled() -> bool:
    return autostart_path().exists()


def _autostart_command() -> list:
    if backend.FROZEN:
        return [sys.executable]
    return [sys.executable, str(Path(__file__).resolve())]


def set_autostart(enabled: bool) -> None:
    path = autostart_path()
    if not enabled:
        subprocess.run(['/bin/launchctl', 'unload', str(path)],
                       capture_output=True, timeout=30)
        path.unlink(missing_ok=True)
        return

    path.parent.mkdir(parents=True, exist_ok=True)
    arguments = ''.join(
        '        <string>{}</string>\n'.format(xml.sax.saxutils.escape(part))
        for part in _autostart_command()
    )
    path.write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
        '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
        '<plist version="1.0">\n'
        '<dict>\n'
        '    <key>Label</key>\n'
        '    <string>{}</string>\n'
        '    <key>ProgramArguments</key>\n'
        '    <array>\n'
        '{}'
        '    </array>\n'
        '    <key>RunAtLoad</key>\n'
        '    <true/>\n'
        '    <key>LimitLoadToSessionType</key>\n'
        '    <string>Aqua</string>\n'
        '</dict>\n'
        '</plist>\n'.format(AUTOSTART_LABEL, arguments)
    )
    subprocess.run(['/bin/launchctl', 'load', str(path)],
                   capture_output=True, timeout=30)


def cert_file() -> Path:
    return backend.certs_dir() / 'cert.pem'


def ca_file() -> Path:
    return backend.certs_dir() / 'ca.pem'


def cert_sha256(path: Path) -> str | None:
    """SHA-256 сертификата в hex — в том же виде, как его печатает security -Z."""
    try:
        der = ssl.PEM_cert_to_DER_cert(path.read_text(encoding='utf-8', errors='ignore'))
    except (OSError, ValueError, ssl.SSLError):
        return None
    return hashlib.sha256(der).hexdigest().upper()


def ca_trusted() -> bool:
    """Уже импортирован наш корневой сертификат в системное хранилище?"""
    if sys.platform != 'darwin':
        return False
    digest = cert_sha256(ca_file())
    if digest is None:
        return False
    proc = subprocess.run(
        ['/usr/bin/security', 'find-certificate', '-a', '-Z',
         '/Library/Keychains/System.keychain'],
        capture_output=True, text=True, timeout=30)
    if proc.returncode != 0:
        return False
    hashes = {
        line.split(':', 1)[1].strip().upper()
        for line in proc.stdout.splitlines()
        if 'SHA-256 HASH:' in line.upper()
    }
    return digest in hashes


def install_ca(path: Path) -> str:
    """Импортирует сертификат в системное хранилище. Возвращает 'installed'/'already'."""
    if sys.platform != 'darwin':
        raise RuntimeError(
            'автоматическая установка сертификата есть только в macOS. '
            'Импортируйте {} вручную — инструкция в README.'.format(path))
    if ca_trusted():
        return 'already'
    command = ' '.join(shlex.quote(part) for part in [
        '/usr/bin/security', 'add-trusted-cert', '-d', '-r', 'trustRoot',
        '-k', '/Library/Keychains/System.keychain', str(path),
    ])
    applescript = 'do shell script {} with administrator privileges'.format(
        _applescript_string(command))
    proc = subprocess.run(['/usr/bin/osascript', '-e', applescript],
                          capture_output=True, text=True, timeout=300)
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()
        if 'already exists' in detail.lower():
            return 'already'
        raise RuntimeError(detail or 'security add-trusted-cert завершился с ошибкой')
    return 'installed'


def open_path(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if os.name == 'nt':
        os.startfile(str(path))
        return
    command = ['/usr/bin/open', str(path)] if sys.platform == 'darwin' else ['xdg-open', str(path)]
    subprocess.run(command, check=False, timeout=30)


# --------------------------------------------------------------------------- #
# Само приложение
# --------------------------------------------------------------------------- #

class TrayApp:
    def __init__(self):
        self.runner = backend.ProxyRunner()
        # На Windows и Linux системного бэкенда пока нет, но приложение всё равно
        # полезно: оно запускает прокси и регистрирует native messaging host,
        # а маршрутизацию в браузере задаёт расширение.
        try:
            self.sysproxy = systemproxy.create()
        except systemproxy.SystemProxyError as exc:
            log.warning('системный прокси недоступен: %s', exc)
            self.sysproxy = None
        self.status = STATUS_OFF
        self.snapshot = None          # настройки системы до включения
        self.owns_system_proxy = False  # включили прокси именно мы
        self.started_proxy = False      # прокси-процесс запущен нами
        self.icon = None
        self.dispatcher = Dispatcher()
        self._lock = threading.Lock()

    # -- запуск ------------------------------------------------------------- #

    def run(self) -> None:
        # pystray выбирает бэкенд при импорте и на Linux без DISPLAY падает,
        # поэтому импорт локальный: модуль должен импортироваться и headless.
        import pystray

        options = {}
        if sys.platform == 'darwin':
            import AppKit
            nsapp = AppKit.NSApplication.sharedApplication()
            nsapp.setActivationPolicy_(
                AppKit.NSApplicationActivationPolicyAccessory)
            options['darwin_nsapplication'] = nsapp

        self.icon = pystray.Icon(
            'free-youtube', icons.tray_image(False), backend.DISPLAY_NAME,
            menu=self._menu(), **options)
        self.dispatcher.prepare()
        # Регистрация хоста для расширения: тихо, в фоне, каждый запуск —
        # так переезд приложения в другой каталог сам себя чинит.
        threading.Thread(target=self._register_browsers, kwargs={'silent': True},
                         daemon=True, name='native-register').start()
        self.icon.run(setup=self._setup)

    def _setup(self, icon) -> None:
        if self.sysproxy is not None:
            try:
                if self.sysproxy.is_enabled(*self.runner.endpoint):
                    self.status = STATUS_ON
                    log.info('системный прокси уже включён до запуска приложения')
            except systemproxy.SystemProxyError:
                log.exception('не удалось прочитать настройки прокси')
        elif self.runner.port_open():
            self.status = STATUS_ON
            log.info('прокси уже слушает %s:%s', *self.runner.endpoint)
        self.dispatcher.submit(self._show)

    # -- интерфейс ---------------------------------------------------------- #

    def _menu(self):
        from pystray import Menu, MenuItem

        items = [
            MenuItem(self._status_text, None, enabled=False, default=False),
            MenuItem(self._toggle_text, self.toggle, default=True,
                     enabled=lambda item: self.status != STATUS_BUSY),
            Menu.SEPARATOR,
            MenuItem('Открыть журнал', self.open_log),
            MenuItem('Проверить сертификаты', self.check_certs),
        ]
        if sys.platform == 'darwin':
            items.append(MenuItem('Установить корневой сертификат…', self.install_certificate))
        items += [
            MenuItem('Открыть папку сертификатов', self.open_certs_dir),
            Menu.SEPARATOR,
            MenuItem('Подключить расширения браузеров', self.register_browsers),
        ]
        if sys.platform == 'darwin':
            # Автозапуск реализован через launchd.
            items += [
                Menu.SEPARATOR,
                MenuItem('Запускать при входе', self.toggle_autostart,
                         checked=lambda item: autostart_enabled()),
            ]
        items += [Menu.SEPARATOR, MenuItem('Выход', self.quit)]
        return Menu(*items)

    def _status_text(self, item=None) -> str:
        if self.status == STATUS_BUSY:
            return 'Применяется…'
        if self.status == STATUS_ON:
            host, port = self.runner.endpoint
            suffix = '' if self.started_proxy else ' (внешний процесс)'
            return 'Прокси включён: {}:{}{}'.format(host, port, suffix)
        return 'Прокси выключен'

    def _toggle_text(self, item=None) -> str:
        return 'Выключить прокси' if self.status == STATUS_ON else 'Включить прокси'

    def _refresh(self) -> None:
        if self.icon is None:
            return
        self.icon.icon = icons.tray_image(self.status == STATUS_ON)
        self.icon.title = self._status_text()
        self.icon.update_menu()

    def _show(self) -> None:
        """Первый показ значка — выполняется в главном потоке."""
        if self.icon is not None:
            self.icon.visible = True
            log.info('значок в меню-баре показан: visible=%s', self.icon.visible)
        self._refresh()

    def _refresh_async(self) -> None:
        self.dispatcher.submit(self._refresh)

    # -- включение и выключение -------------------------------------------- #

    def toggle(self, icon=None, item=None) -> None:
        self.set_enabled(self.status != STATUS_ON)

    def set_enabled(self, wanted: bool) -> None:
        with self._lock:
            if self.status == STATUS_BUSY:
                return
            self.status = STATUS_BUSY
        self._refresh_async()
        threading.Thread(
            target=self._apply, args=(wanted,), daemon=True,
            name='proxy-toggle').start()

    def _apply(self, wanted: bool) -> None:
        try:
            if wanted:
                self._turn_on()
            else:
                self._turn_off()
        except Exception as exc:  # показываем причину в меню и уведомлении
            log.exception('не удалось переключить прокси')
            if self.started_proxy and not self.owns_system_proxy:
                self.runner.stop()
                self.started_proxy = False
            with self._lock:
                self.status = STATUS_ON if self.owns_system_proxy else STATUS_OFF
            notify(str(exc), 'Прокси: ошибка')
        finally:
            self._refresh_async()

    def _turn_on(self) -> None:
        host, port = self.runner.endpoint
        result = self.runner.start()
        self.started_proxy = result == 'started'
        log.info('прокси готов (%s) на %s:%s', result, host, port)

        if self.sysproxy is not None:
            snapshot = self.sysproxy.capture()
            try:
                self.sysproxy.enable(host, port)
            except Exception:
                self.sysproxy.restore(snapshot)
                raise
            self.snapshot = snapshot
            self.owns_system_proxy = True
            log.info('системный прокси включён через %s', self.sysproxy.name)

        with self._lock:
            self.status = STATUS_ON
        notify('YouTube, Telegram и соцсети идут через {}:{}'.format(host, port),
               'Прокси включён')

    def _turn_off(self) -> None:
        host, port = self.runner.endpoint
        if self.sysproxy is not None:
            snapshot = self.snapshot if self.owns_system_proxy else None
            self.sysproxy.disable(host, port, snapshot)
        self.snapshot = None
        self.owns_system_proxy = False

        if self.started_proxy:
            self.runner.stop()
            self.started_proxy = False

        with self._lock:
            self.status = STATUS_OFF
        log.info('прокси выключен')
        notify('Системные настройки прокси возвращены как были', 'Прокси выключен')

    def shutdown(self) -> None:
        """Возвращает сеть в исходное состояние — вызывается при выходе."""
        if self.sysproxy is not None and self.owns_system_proxy:
            try:
                self.sysproxy.disable(*self.runner.endpoint, self.snapshot)
                log.info('при выходе настройки прокси восстановлены')
            except Exception:
                log.exception('не удалось восстановить настройки прокси при выходе')
        self.snapshot = None
        self.owns_system_proxy = False
        if self.started_proxy:
            self.runner.stop()
            self.started_proxy = False

    # -- пункты меню -------------------------------------------------------- #

    def open_log(self, icon=None, item=None) -> None:
        path = backend.log_file()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch(exist_ok=True)
        open_path(path)

    def register_browsers(self, icon=None, item=None) -> None:
        threading.Thread(target=self._register_browsers, kwargs={'silent': False},
                         daemon=True, name='native-register').start()

    def _register_browsers(self, silent: bool) -> None:
        try:
            from . import native_messaging
            written = native_messaging.install(quiet=True)
        except Exception as exc:
            log.exception('не удалось зарегистрировать native messaging host')
            if not silent:
                notify(str(exc), 'Браузеры не подключены')
            return
        log.info('native messaging: записано манифестов %d', len(written))
        if not silent:
            labels = ', '.join(label for label, _ in written) or 'ни одного'
            notify('Перезапустите браузер. Подключено: ' + labels,
                   'Браузеры подключены')

    def open_certs_dir(self, icon=None, item=None) -> None:
        backend.certs_dir().mkdir(parents=True, exist_ok=True)
        open_path(backend.certs_dir())

    def check_certs(self, icon=None, item=None) -> None:
        threading.Thread(target=self._check_certs, daemon=True).start()

    def _check_certs(self) -> None:
        try:
            proc = self.runner.run_cli('--check-certs')
        except Exception as exc:
            notify(str(exc), 'Проверка сертификатов')
            return
        output = (proc.stdout + proc.stderr).strip()
        log.info('проверка сертификатов: %s', output.replace('\n', ' | '))
        last = output.splitlines()[-1] if output else 'нет вывода'
        notify(last, 'Сертификаты в порядке' if proc.returncode == 0 else 'Проблема с сертификатами')

    def install_certificate(self, icon=None, item=None) -> None:
        threading.Thread(target=self._install_certificate, daemon=True).start()

    def _install_certificate(self) -> None:
        try:
            path = ca_file()
            if not path.exists() or not cert_file().exists():
                proc = self.runner.run_cli('--regen-certs')
                if proc.returncode != 0:
                    raise RuntimeError(
                        (proc.stdout + proc.stderr).strip() or 'не удалось создать сертификат')
            result = install_ca(path)
        except Exception as exc:
            log.exception('установка сертификата не удалась')
            notify(str(exc), 'Сертификат не установлен')
            return
        if result == 'already':
            notify('Корневой сертификат уже установлен в системе', 'Сертификат')
        else:
            notify('Корневому сертификату выдано полное доверие', 'Сертификат установлен')

    def toggle_autostart(self, icon=None, item=None) -> None:
        try:
            set_autostart(not autostart_enabled())
        except Exception as exc:
            log.exception('автозапуск не изменён')
            notify(str(exc), 'Автозапуск')
        self._refresh_async()

    def quit(self, icon=None, item=None) -> None:
        log.info('выход из приложения')
        try:
            self.shutdown()
        finally:
            if self.icon is not None:
                self.icon.stop()


# --------------------------------------------------------------------------- #
# Точка входа
# --------------------------------------------------------------------------- #

def _setup_logging(debug: bool) -> None:
    path = backend.log_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    handlers = [logging.FileHandler(path, encoding='utf-8')]
    if debug:
        handlers.append(logging.StreamHandler(sys.stderr))
    logging.basicConfig(
        level=logging.DEBUG if debug else logging.INFO,
        format='%(asctime)s [%(levelname)s] %(message)s',
        handlers=handlers,
    )


def _acquire_instance_lock():
    """Не даёт открыть два значка в меню-баре."""
    path = backend.app_data_dir() / 'tray.pid'
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = open(path, 'w')
    try:
        if os.name == 'nt':
            import msvcrt
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        return None
    handle.write(str(os.getpid()))
    handle.flush()
    return handle


def _install_signal_handlers(app) -> None:
    """Корректное завершение по SIGTERM (киллер процессов, systemd, launchd)."""
    def handler(*_):
        log.info('получен SIGTERM — завершаемся')
        app.quit()

    if sys.platform == 'darwin':
        try:
            # В цикле NSApplication обычные signal-хендлеры не вызываются:
            # MachSignals доставляет сигнал через run loop.
            import PyObjCTools.MachSignals as mach_signals
            mach_signals.signal(signal.SIGTERM, handler)
            return
        except Exception:
            log.debug('MachSignals недоступны', exc_info=True)
    try:
        signal.signal(signal.SIGTERM, handler)
    except (ValueError, OSError):
        log.debug('обработчик SIGTERM не установлен', exc_info=True)


def main(argv=None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)

    if backend.WORKER_FLAG in arguments:
        return backend.run_proxy_worker(
            [arg for arg in arguments if arg != backend.WORKER_FLAG])

    debug = '--debug' in arguments
    _setup_logging(debug)
    log.info('запуск %s (%s)', backend.DISPLAY_NAME,
             'бандл' if backend.FROZEN else 'из репозитория')

    lock = _acquire_instance_lock()
    if lock is None:
        notify('Приложение уже запущено — ищите значок в меню-баре')
        return 0

    try:
        app = TrayApp()
    except systemproxy.SystemProxyError as exc:
        log.critical('%s', exc)
        notify(str(exc), 'Приложение не запущено')
        lock.close()
        return 1

    _install_signal_handlers(app)

    try:
        app.run()
    except KeyboardInterrupt:
        pass
    finally:
        app.shutdown()
        lock.close()
    return 0


if __name__ == '__main__':
    sys.exit(main())
