"""Единая точка входа собранного приложения.

PyInstaller запускает этот файл и как приложение в меню-баре, и как рабочий
процесс прокси, и как native messaging host. Режим выбирается по аргументам до
импорта интерфейса: хост и воркер не должны поднимать ни окно, ни меню-бар.

Сборка: `python3 desktop/build_app.py`.
"""

from __future__ import annotations

import sys

from desktop import backend, native_messaging

REGISTER_FLAG = '--register-browsers'
UNREGISTER_FLAG = '--unregister-browsers'


def main(argv=None) -> int:
    backend.enable_utf8_stdio()
    args = list(sys.argv[1:] if argv is None else argv)

    if backend.WORKER_FLAG in args:
        return backend.run_proxy_worker([arg for arg in args if arg != backend.WORKER_FLAG])

    if native_messaging.is_native_invocation(args):
        from desktop import native_host
        return native_host.main([])

    if REGISTER_FLAG in args:
        return 0 if native_messaging.install(quiet=False) else 1

    if UNREGISTER_FLAG in args:
        native_messaging.uninstall()
        return 0

    from desktop import app
    return app.main(args)


if __name__ == '__main__':
    sys.exit(main())
