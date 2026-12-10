"""Регистрация native messaging host для браузеров на macOS, Windows и Linux.

Браузер не даёт расширению запускать процессы, поэтому Chrome/Яндекс/Edge и
Firefox общаются с приложением по протоколу native messaging. Браузер ищет
описание хоста в своём каталоге (POSIX) или в реестре (Windows), а запускает
файл из поля `path`.

Приложение регистрирует хост само при каждом запуске, поэтому пользователю не
нужно ничего набирать в терминале. Вручную:

    python3 -m desktop.native_messaging install|status|uninstall

ID Chromium-расширения считается из публичного ключа. Он вшит в код, потому что
в собранном приложении файла `browser-extension/extension-key.b64` нет. Для
версии из Chrome Web Store добавьте её ID через переменную окружения
`FYT_EXTENSION_ID` (можно несколько через запятую) или флаг `--extension-id`.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import shlex
import sys
from pathlib import Path

from . import backend

HOST_NAME = 'com.razdor.free_youtube_53'
GECKO_ID = 'free-youtube-53@razdorunet'
DESCRIPTION = 'Free YouTube 53: запуск и остановка локального прокси'
EXTENSION_ID_ENV = 'FYT_EXTENSION_ID'

# Публичный ключ расширения. Приватная часть не нужна и в репозитории не лежит.
EXTENSION_PUBLIC_KEY = (
    'MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEAsjaQTP36y0WGYQMW9+XRBbn+YsBXDxxmKefI'
    'ZetpPTIbWy6BTqL7XVIcUR7BHQGlVoivz2DrUH7d9v/AzbiJpxsqCuSJEGaE2NoBA2F09SdPuMLInqw'
    '+tcRWk7A1U+h06ADhJjnXN8kMRUDxXgGlDzysvhr7LpTMEarrPwt0/EZiJ67am9vxVaUxKXbceouLiL7'
    '0f9fAL3/9iFLijuyRPBYYyr8uzkA8Y5rNzBdCQgAlkMXWi6hFcNi8WywfzgFBx3NlkUOBJsKPhlCYqX'
    'EjaYW1R/Qcxp0gXJEdZ0w77O0oKvOgz08MrjDoqRTsrfVprInN4PIoGZTlS2Ef+sT5pwIDAQAB'
)

KEY_FILE = backend.REPO_ROOT / 'browser-extension' / 'extension-key.b64'
HOST_SCRIPT = backend.REPO_ROOT / 'desktop' / 'native_host.py'

WINDOWS = os.name == 'nt'
MACOS = sys.platform == 'darwin'


class InstallError(RuntimeError):
    pass


def _warn(message: str) -> None:
    print(message, file=sys.stderr)


# --------------------------------------------------------------------------- #
# ID расширения
# --------------------------------------------------------------------------- #

def extension_id(key: str | None = None) -> str:
    """ID Chromium-расширения: первые 128 бит SHA-256 ключа, цифры → буквы a-p."""
    der = base64.b64decode(key or EXTENSION_PUBLIC_KEY)
    digest = hashlib.sha256(der).hexdigest()[:32]
    return ''.join(chr(ord('a') + int(char, 16)) for char in digest)


def extra_extension_ids() -> list[str]:
    raw = os.environ.get(EXTENSION_ID_ENV, '')
    return [item.strip() for item in raw.replace(';', ',').split(',') if item.strip()]


def chromium_origins(extra_ids=None) -> list[str]:
    ids = [extension_id(), *(extra_ids if extra_ids is not None else extra_extension_ids())]
    seen = []
    for item in ids:
        if item and item not in seen:
            seen.append(item)
    return ['chrome-extension://{}/'.format(item) for item in seen]


# --------------------------------------------------------------------------- #
# Исполняемый файл хоста
# --------------------------------------------------------------------------- #

def launcher_path() -> Path:
    return backend.app_data_dir() / 'native-host.sh'


def python_executable() -> str:
    override = os.environ.get('FREE_YOUTUBE_PYTHON')
    if override:
        return os.path.abspath(os.path.expanduser(override))
    venv = backend.REPO_ROOT / '.venv' / ('Scripts/python.exe' if WINDOWS else 'bin/python')
    if venv.exists():
        # Именно путь venv, а не его цель: resolve() увёл бы мимо окружения.
        return str(venv)
    return sys.executable


def write_launcher() -> Path:
    """Скрипт-лаунчер для запуска из репозитория (в бандле не нужен)."""
    if WINDOWS:
        raise InstallError('лаунчер *.sh на Windows не используется')
    if not HOST_SCRIPT.exists():
        raise InstallError('не найден {}'.format(HOST_SCRIPT))
    path = launcher_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        '#!/bin/sh\n'
        '# Создан приложением Free YouTube 53. После переноса репозитория\n'
        '# запустите приложение заново — оно перезапишет этот файл.\n'
        'cd {} || exit 1\n'
        'exec {} -m desktop.native_host\n'.format(
            shlex.quote(str(backend.REPO_ROOT)), shlex.quote(python_executable())),
        encoding='utf-8',
    )
    path.chmod(0o755)
    return path


def host_executable() -> str:
    """Что браузер запустит как хост.

    В собранном приложении — само приложение: оно распознаёт вызов native
    messaging по origin в аргументах. AppImage при каждом запуске монтируется в
    новый каталог, поэтому берём путь самого файла из APPIMAGE.
    """
    if backend.FROZEN:
        appimage = os.environ.get('APPIMAGE')
        return os.path.abspath(appimage or sys.executable)
    return str(write_launcher())


# --------------------------------------------------------------------------- #
# Куда класть манифесты
# --------------------------------------------------------------------------- #

def browser_targets() -> list[tuple[str, str, object]]:
    """(подпись, вид, каталог Path или ключ реестра str)."""
    if WINDOWS:
        return [
            ('Chrome', 'chromium', r'Software\Google\Chrome\NativeMessagingHosts'),
            ('Chromium', 'chromium', r'Software\Chromium\NativeMessagingHosts'),
            ('Microsoft Edge', 'chromium', r'Software\Microsoft\Edge\NativeMessagingHosts'),
            ('Яндекс Браузер', 'chromium', r'Software\Yandex\YandexBrowser\NativeMessagingHosts'),
            ('Firefox', 'firefox', r'Software\Mozilla\NativeMessagingHosts'),
        ]

    home = Path.home()
    if MACOS:
        support = home / 'Library' / 'Application Support'
        return [
            ('Chrome', 'chromium', support / 'Google' / 'Chrome' / 'NativeMessagingHosts'),
            ('Chrome for Testing', 'chromium',
             support / 'Google' / 'ChromeForTesting' / 'NativeMessagingHosts'),
            ('Chromium', 'chromium', support / 'Chromium' / 'NativeMessagingHosts'),
            ('Яндекс Браузер', 'chromium',
             support / 'Yandex' / 'YandexBrowser' / 'NativeMessagingHosts'),
            ('Microsoft Edge', 'chromium', support / 'Microsoft Edge' / 'NativeMessagingHosts'),
            ('Firefox', 'firefox', support / 'Mozilla' / 'NativeMessagingHosts'),
        ]

    config = Path(os.environ.get('XDG_CONFIG_HOME') or home / '.config')
    return [
        ('Chrome', 'chromium', config / 'google-chrome' / 'NativeMessagingHosts'),
        ('Chrome for Testing', 'chromium',
         config / 'google-chrome-for-testing' / 'NativeMessagingHosts'),
        ('Chromium', 'chromium', config / 'chromium' / 'NativeMessagingHosts'),
        ('Яндекс Браузер', 'chromium', config / 'yandex-browser' / 'NativeMessagingHosts'),
        ('Microsoft Edge', 'chromium', config / 'microsoft-edge' / 'NativeMessagingHosts'),
        ('Firefox', 'firefox', home / '.mozilla' / 'native-messaging-hosts'),
    ]


def manifest_path(location) -> Path:
    if isinstance(location, Path):
        return location / '{}.json'.format(HOST_NAME)
    return backend.app_data_dir() / '{}.json'.format(HOST_NAME)


def manifest(kind: str, host: str, origins: list[str]) -> dict:
    data = {
        'name': HOST_NAME,
        'description': DESCRIPTION,
        'path': host,
        'type': 'stdio',
    }
    if kind == 'firefox':
        data['allowed_extensions'] = [GECKO_ID]
    else:
        data['allowed_origins'] = list(origins)
    return data


# --------------------------------------------------------------------------- #
# Windows: реестр
# --------------------------------------------------------------------------- #

def _winreg_set(location: str, path: Path) -> None:
    import winreg
    key = winreg.CreateKey(winreg.HKEY_CURRENT_USER, '{}\\{}'.format(location, HOST_NAME))
    try:
        winreg.SetValueEx(key, '', 0, winreg.REG_SZ, str(path))
    finally:
        key.Close()


def _winreg_delete(location: str) -> bool:
    import winreg
    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, '{}\\{}'.format(location, HOST_NAME))
        return True
    except FileNotFoundError:
        return False
    except OSError:
        return False


def _winreg_get(location: str) -> str | None:
    import winreg
    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, '{}\\{}'.format(location, HOST_NAME))
    except OSError:
        return None
    try:
        value, _ = winreg.QueryValueEx(key, '')
        return value
    except OSError:
        return None
    finally:
        key.Close()


# --------------------------------------------------------------------------- #
# Установка
# --------------------------------------------------------------------------- #

def _select(targets, only):
    if not only:
        return targets
    wanted = [item.strip().lower() for item in only.replace(';', ',').split(',') if item.strip()]
    chosen = [t for t in targets if any(w in t[0].lower() for w in wanted)]
    if not chosen:
        raise InstallError('не найдено браузеров по фильтру: {}'.format(only))
    return chosen


def install(only: str | None = None, extension_ids=None, quiet: bool = False) -> list:
    """Пишет манифесты для всех браузеров; возвращает [(подпись, где)]."""
    host = host_executable()
    origins = chromium_origins(extension_ids)
    written = []
    for label, kind, location in _select(browser_targets(), only):
        try:
            path = manifest_path(location)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(
                json.dumps(manifest(kind, host, origins), ensure_ascii=False, indent=2) + '\n',
                encoding='utf-8')
            if WINDOWS:
                _winreg_set(location, path)
            written.append((label, str(path)))
            if not quiet:
                print('✔ {}: {}'.format(label, path))
        except OSError as exc:
            _warn('{}: {}'.format(label, exc))
    if not quiet:
        print('\nID Chromium-расширения: {}'.format(extension_id()))
        print('Хост: {}'.format(host))
        print('Перезапустите браузер и включите прокси в попапе расширения.')
    return written


def ensure_installed(quiet: bool = True) -> list:
    """Тихо вызывается приложением при старте: ошибки не должны его ронять."""
    try:
        return install(quiet=quiet)
    except Exception as exc:  # noqa: BLE001 - регистрация не критична для работы
        if not quiet:
            _warn('не удалось зарегистрировать native messaging host: {}'.format(exc))
        return []


def uninstall(quiet: bool = False) -> list:
    removed = []
    for label, _kind, location in browser_targets():
        path = manifest_path(location)
        try:
            path.unlink()
            removed.append((label, str(path)))
            if not quiet:
                print('− {}: {}'.format(label, path))
        except FileNotFoundError:
            pass
        except OSError as exc:
            _warn('{}: {}'.format(label, exc))
        if WINDOWS:
            _winreg_delete(location)
    try:
        launcher_path().unlink()
    except OSError:
        pass
    return removed


def status() -> int:
    host = None
    try:
        host = host_executable()
    except InstallError as exc:
        _warn(str(exc))
    print('Хост: {}'.format(host or 'нет'))
    print('ID Chromium-расширения: {}'.format(extension_id()))
    extra = extra_extension_ids()
    if extra:
        print('Дополнительные ID: {}'.format(', '.join(extra)))

    total = 0
    for label, _kind, location in browser_targets():
        path = manifest_path(location)
        exists = path.exists()
        if WINDOWS and not exists:
            exists = bool(_winreg_get(location))
        total += 1 if exists else 0
        print('{} {}: {}'.format('✔' if exists else '·', label, path))
    print('\nАвтозапуск прокси: {}'.format(
        'готов' if host and total else 'не установлен'))
    return 0 if host and total else 1


# --------------------------------------------------------------------------- #
# Распознавание вызова из браузера
# --------------------------------------------------------------------------- #

def is_native_invocation(args) -> bool:
    """Браузер передаёт origin расширения аргументом, Firefox — ещё и ID.

    Chrome: `chrome-extension://<id>/` (+ `--parent-window=...` на Windows).
    Firefox: путь к манифесту и ID расширения.
    """
    for arg in args:
        if arg.startswith(('chrome-extension://', 'moz-extension://')):
            return True
        if arg == GECKO_ID or arg.endswith('{}.json'.format(HOST_NAME)):
            return True
    return False


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog='python3 -m desktop.native_messaging',
        description='Регистрация native messaging host для автозапуска прокси из расширения.')
    sub = parser.add_subparsers(dest='command')
    install_parser = sub.add_parser('install', help='записать манифесты для браузеров')
    install_parser.add_argument('--only', metavar='chrome,firefox',
                                help='только эти браузеры (подстрока названия)')
    install_parser.add_argument('--extension-id', metavar='ID', action='append',
                                help='дополнительный ID расширения (например, из Chrome Web Store)')
    sub.add_parser('uninstall', help='удалить манифесты и лаунчер')
    sub.add_parser('status', help='показать состояние установки')

    args = parser.parse_args(argv)
    try:
        if args.command == 'install':
            install(only=args.only, extension_ids=args.extension_id or None)
            return 0
        if args.command == 'uninstall':
            uninstall()
            return 0
        return status()
    except InstallError as exc:
        _warn('Ошибка: {}'.format(exc))
        return 1


if __name__ == '__main__':
    sys.exit(main())
