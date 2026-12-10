"""Сборка настольного приложения одним пакетом под macOS, Windows и Linux.

Собирать нужно на целевой ОС: PyInstaller не умеет кросс-компиляцию. Скрипт
создаёт в `desktop/build/dist/`:

    macOS    FREE YOUTUBE.app + free-youtube-53-<версия>-macos-<архитектура>.dmg
    Windows  FreeYouTube53.exe + free-youtube-53-<версия>-windows.zip
    Linux    free-youtube-53 + free-youtube-53-<версия>-linux.tar.gz

Внутри бандла — приложение в меню-баре, прокси и native messaging host, поэтому
пользователю не нужны ни Python, ни скрипты: достаточно запустить приложение, и
оно само подключит браузеры.
"""

from __future__ import annotations

import argparse
import json
import platform
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from desktop import backend  # noqa: E402  (после настройки sys.path)

ROOT = Path(__file__).resolve().parent.parent
BUILD = ROOT / 'desktop' / 'build'
DIST = BUILD / 'dist'
WORK = BUILD / 'work'
SPEC = BUILD / 'spec'

BUNDLE_ID = 'net.razdor.free-youtube'
VERSION = json.loads((ROOT / 'browser-extension' / 'package.json').read_text(encoding='utf-8'))['version']

# Импорты, которые PyInstaller не видит: они спрятаны в функциях и в фабриках.
HIDDEN_IMPORTS = [
    'proxy',
    'desktop.app',
    'desktop.backend',
    'desktop.icons',
    'desktop.mainthread',
    'desktop.native_host',
    'desktop.native_messaging',
    'desktop.systemproxy',
    'desktop.systemproxy.base',
    'desktop.systemproxy.macos',
    'PIL.Image',
    'pystray._darwin',
    'pystray._win32',
    'pystray._xorg',
    'pystray._appindicator',
    'pystray._gtk',
]


def host_os() -> str:
    if sys.platform == 'darwin':
        return 'macos'
    if sys.platform.startswith('win'):
        return 'windows'
    return 'linux'


def app_name(target: str) -> str:
    return 'FREE YOUTUBE' if target == 'macos' else 'FreeYouTube53'


def pyinstaller_args(target: str) -> list[str]:
    args = [
        sys.executable, '-m', 'PyInstaller',
        '--noconfirm', '--clean', '--log-level', 'WARN',
        '--name', app_name(target),
        '--distpath', str(DIST),
        '--workpath', str(WORK),
        '--specpath', str(SPEC),
        '--paths', str(ROOT),
    ]
    for module in HIDDEN_IMPORTS:
        args += ['--hidden-import', module]
    args += ['--collect-submodules', 'pystray']

    if target == 'macos':
        # Каталог .app: Chrome запускает Contents/MacOS/... как native host.
        args += ['--windowed', '--osx-bundle-identifier', BUNDLE_ID]
    elif target == 'windows':
        args += ['--onefile', '--noconsole']
    else:
        args += ['--onefile']

    args.append(str(ROOT / 'desktop_entry.py'))
    return args


def build_pyinstaller(target: str) -> None:
    if target != host_os():
        raise SystemExit(
            'PyInstaller собирает только под текущую ОС ({}), а запрошено: {}.\n'
            'Соберите на нужной ОС или запустите CI: .github/workflows/build-app.yml'.format(
                host_os(), target))
    DIST.mkdir(parents=True, exist_ok=True)
    subprocess.run(pyinstaller_args(target), check=True, cwd=str(ROOT))


def macos_arch() -> str:
    machine = platform.machine().lower()
    return 'arm64' if machine in ('arm64', 'aarch64') else 'x86_64'


def package_macos() -> list[Path]:
    app = DIST / '{}.app'.format(app_name('macos'))
    if not app.exists():
        raise SystemExit('не найден {}'.format(app))
    # Архитектура в имени: Apple Silicon и Intel не взаимозаменяемы.
    dmg = DIST / 'free-youtube-53-{}-macos-{}.dmg'.format(VERSION, macos_arch())
    if dmg.exists():
        dmg.unlink()
    subprocess.run([
        'hdiutil', 'create', '-volname', app_name('macos'),
        '-srcfolder', str(app), '-ov', '-format', 'UDZO', str(dmg),
    ], check=True, capture_output=True)
    return [app, dmg]


def package_windows() -> list[Path]:
    exe = DIST / '{}.exe'.format(app_name('windows'))
    if not exe.exists():
        raise SystemExit('не найден {}'.format(exe))
    archive = shutil.make_archive(
        str(DIST / 'free-youtube-53-{}-windows'.format(VERSION)), 'zip', str(DIST), exe.name)
    return [exe, Path(archive)]


def package_linux() -> list[Path]:
    binary = DIST / app_name('linux')
    if not binary.exists():
        raise SystemExit('не найден {}'.format(binary))
    archive = DIST / 'free-youtube-53-{}-linux.tar.gz'.format(VERSION)
    with tarfile.open(archive, 'w:gz') as tar:
        tar.add(binary, arcname='free-youtube-53')
    return [binary, archive]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description='Собрать приложение Free YouTube 53.')
    parser.add_argument('--target', choices=['macos', 'windows', 'linux'],
                        default=host_os(), help='целевая ОС (по умолчанию текущая)')
    parser.add_argument('--no-package', action='store_true',
                        help='только PyInstaller, без dmg/zip/tar.gz')
    args = parser.parse_args(argv)
    backend.enable_utf8_stdio()

    build_pyinstaller(args.target)
    artifacts = []
    if not args.no_package:
        packagers = {'macos': package_macos, 'windows': package_windows, 'linux': package_linux}
        artifacts = packagers[args.target]()

    print('\nГотово:')
    for path in artifacts or [DIST]:
        print('  ' + str(path))
    return 0


if __name__ == '__main__':
    sys.exit(main())
