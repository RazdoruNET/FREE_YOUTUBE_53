"""Установка native messaging host для браузеров.

Расширение не может запускать процессы само, поэтому Chrome/Яндекс/Edge и
Firefox общаются с `desktop/native_host.py` через native messaging. Браузер
ищет описание хоста в своём каталоге, а запускает файл из поля `path`; этот
модуль создаёт лаунчер, манифесты и (на Windows) записи реестра.

Запуск:

    python3 -m desktop.native_messaging install
    python3 -m desktop.native_messaging status
    python3 -m desktop.native_messaging uninstall

ID Chromium-расширения вычисляется из публичного ключа
`browser-extension/extension-key.b64` — того же, что попадает в manifest.json
при сборке. Поэтому ID не зависит от пути, по которому лежит распакованная
сборка. Для версии из Chrome Web Store передайте её ID:

    python3 -m desktop.native_messaging install --extension-id <id>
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

REPO_ROOT = backend.REPO_ROOT
KEY_FILE = REPO_ROOT / 'browser-extension' / 'extension-key.b64'
HOST_SCRIPT = REPO_ROOT / 'desktop' / 'native_host.py'


class InstallError(RuntimeError):
    pass


# --------------------------------------------------------------------------- #
# ID расширения
# --------------------------------------------------------------------------- #

def extension_key() -> str:
    try:
        key = KEY_FILE.read_text(encoding='utf-8').strip()
    except OSError as exc:
        raise InstallError(
            'не найден публичный ключ расширения {}: {}'.format(KEY_FILE, exc))
    if not key:
        raise InstallError('пустой файл {}'.format(KEY_FILE))
    return key


def extension_id(key: str | None = None) -> str:
    """ID Chromium-расширения: первые 128 бит SHA-256 ключа, цифры → a-p."""
    der = base64.b64decode(key or extension_key())
    digest = hashlib.sha256(der).hexdigest()[:32]
    return ''.join(chr(ord('a') + int(char, 16)) for char in digest)


# --------------------------------------------------------------------------- #
# Лаунчер
# --------------------------------------------------------------------------- #

def python_executable() -> str:
    override = os.environ.get('FREE_YOUTUBE_PYTHON')
    if override:
        return os.path.abspath(os.path.expanduser(override))
    venv = REPO_ROOT / '.venv' / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
    if venv.exists():
        # Именно путь venv, а не его цель: resolve() увёл бы мимо окружения.
        return str(venv)
    return sys.executable


def launcher_path() -> Path:
    name = 'native-host.cmd' if os.name == 'nt' else 'native-host.sh'
    return backend.app_data_dir() / name


def write_launcher() -> Path:
    """Скрипт, который браузер запускает как native messaging host."""
    if not HOST_SCRIPT.exists():
        raise InstallError(
            'не найден {} — установка из собранного бандла не поддерживается'.format(HOST_SCRIPT))
    path = launcher_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    if os.name == 'nt':
        raise InstallError(
            'автозапуск прокси через расширение пока не поддерживается на Windows: '
            'native messaging требует исполняемый файл-лаунчер. '
            'Запускайте прокси из приложения в трее или вручную.')
    python = shlex.quote(python_executable())
    root = shlex.quote(str(REPO_ROOT))
    path.write_text(
        '#!/bin/sh\n'
        '# Создан установщиком Free YouTube 53. После переноса репозитория\n'
        '# перезапустите: python3 -m desktop.native_messaging install\n'
        'cd {} || exit 1\n'
        'exec {} -m desktop.native_host\n'.format(root, python),
        encoding='utf-8',
    )
    path.chmod(0o755)
    return path


# --------------------------------------------------------------------------- #
# Куда складывать манифесты
# --------------------------------------------------------------------------- #

def browser_targets() -> list[tuple[str, Path, str]]:
    """(подпись, каталог манифестов, вид) для установленных браузеров."""
    if os.name == 'nt':
        # Chrome/Edge/Firefox на Windows принимают только .exe-лаунчер и ключи
        # реестра; это отдельная работа, пока автозапуск там не поддерживается.
        return []

    home = Path.home()
    if sys.platform == 'darwin':
        support = home / 'Library' / 'Application Support'
        return [
            ('Chrome', support / 'Google' / 'Chrome' / 'NativeMessagingHosts', 'chromium'),
            ('Chromium', support / 'Chromium' / 'NativeMessagingHosts', 'chromium'),
            ('Яндекс Браузер', support / 'Yandex' / 'YandexBrowser' / 'NativeMessagingHosts', 'chromium'),
            ('Microsoft Edge', support / 'Microsoft Edge' / 'NativeMessagingHosts', 'chromium'),
            ('Firefox', support / 'Mozilla' / 'NativeMessagingHosts', 'firefox'),
        ]

    config = Path(os.environ.get('XDG_CONFIG_HOME') or home / '.config')
    return [
        ('Chrome', config / 'google-chrome' / 'NativeMessagingHosts', 'chromium'),
        ('Chromium', config / 'chromium' / 'NativeMessagingHosts', 'chromium'),
        ('Яндекс Браузер', config / 'yandex-browser' / 'NativeMessagingHosts', 'chromium'),
        ('Microsoft Edge', config / 'microsoft-edge' / 'NativeMessagingHosts', 'chromium'),
        ('Firefox', home / '.mozilla' / 'native-messaging-hosts', 'firefox'),
    ]


def manifest(kind: str, launcher: Path, chromium_id: str) -> dict:
    data = {
        'name': HOST_NAME,
        'description': DESCRIPTION,
        'path': str(launcher.resolve()),
        'type': 'stdio',
    }
    if kind == 'firefox':
        data['allowed_extensions'] = [GECKO_ID]
    else:
        data['allowed_origins'] = ['chrome-extension://{}/'.format(chromium_id)]
    return data


def _manifest_file(directory: Path) -> Path:
    return directory / '{}.json'.format(HOST_NAME)


# --------------------------------------------------------------------------- #
# Установка
# --------------------------------------------------------------------------- #

def _select(targets, only):
    if not only:
        return targets
    wanted = [item.strip().lower() for item in only.split(',') if item.strip()]
    chosen = [t for t in targets if any(w in t[0].lower() for w in wanted)]
    if not chosen:
        raise InstallError('не найдено браузеров по фильтру: {}'.format(only))
    return chosen


def install(only: str | None = None, chromium_id: str | None = None, verbose: bool = True) -> list:
    if os.name == 'nt':
        raise InstallError(
            'автозапуск прокси через расширение пока не поддерживается на Windows: '
            'native messaging требует исполняемый файл-лаунчер. '
            'Запускайте прокси из приложения в трее или вручную.')
    identifier = chromium_id or extension_id()
    launcher = write_launcher()
    written = []
    for label, location, kind in _select(browser_targets(), only):
        location.mkdir(parents=True, exist_ok=True)
        path = _manifest_file(location)
        path.write_text(_json_dump(manifest(kind, launcher, identifier)), encoding='utf-8')
        written.append((label, path))
        if verbose:
            print('✔ {}: {}'.format(label, path))
    if verbose:
        print('\nID Chromium-расширения: {}'.format(identifier))
        print('Лаунчер: {}'.format(launcher))
        print('Если браузер уже открыт, перезапустите его и включите прокси в попапе.')
    return written


def uninstall(verbose: bool = True) -> list:
    removed = []
    if os.name != 'nt':
        for label, location, _ in browser_targets():
            path = _manifest_file(location)
            try:
                path.unlink()
                removed.append((label, path))
                if verbose:
                    print('− {}: {}'.format(label, path))
            except FileNotFoundError:
                pass
    try:
        launcher_path().unlink()
    except FileNotFoundError:
        pass
    return removed


def status() -> int:
    if os.name == 'nt':
        print('Автозапуск прокси через расширение на Windows не поддерживается.')
        return 1
    launcher = launcher_path()
    print('Лаунчер: {} ({})'.format(launcher, 'есть' if launcher.exists() else 'нет'))
    if launcher.exists():
        print('Интерпретатор: {}'.format(python_executable()))
    try:
        print('ID Chromium-расширения: {}'.format(extension_id()))
    except InstallError as exc:
        print('ID Chromium-расширения: {}'.format(exc))
    ok = launcher.exists()
    any_manifest = False
    for label, location, _ in browser_targets():
        path = _manifest_file(location)
        exists = path.exists()
        any_manifest = any_manifest or exists
        print('{} {}: {}'.format('✔' if exists else '·', label, path))
    ready = ok and any_manifest
    print('\nАвтозапуск прокси: {}'.format('готов' if ready else 'не установлен'))
    return 0 if ready else 1


def _json_dump(data: dict) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2) + '\n'


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog='python3 -m desktop.native_messaging',
        description='Регистрация native messaging host для автозапуска прокси из расширения.')
    sub = parser.add_subparsers(dest='command')
    install_parser = sub.add_parser('install', help='установить манифесты для браузеров')
    install_parser.add_argument('--only', metavar='chrome,firefox',
                                help='только эти браузеры (подстрока названия)')
    install_parser.add_argument('--extension-id', metavar='ID',
                                help='ID расширения из Chrome Web Store')
    sub.add_parser('uninstall', help='удалить манифесты и лаунчер')
    sub.add_parser('status', help='показать состояние установки')

    args = parser.parse_args(argv)
    try:
        if args.command == 'install':
            install(only=args.only, chromium_id=args.extension_id)
            return 0
        if args.command == 'uninstall':
            uninstall()
            return 0
        return status()
    except InstallError as exc:
        print('Ошибка: {}'.format(exc), file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
