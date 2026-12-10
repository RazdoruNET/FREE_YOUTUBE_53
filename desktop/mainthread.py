"""Выполнение обновлений интерфейса в главном потоке.

AppKit (меню-бар macOS) требует, чтобы NSMenu и NSStatusItem менялись только из
главного потока, а действия меню запускаются на нём же. Рабочие потоки —
запуск прокси, проверка сертификатов — поэтому не трогают интерфейс напрямую,
а отправляют колбэк через этот диспетчер.
"""

from __future__ import annotations

import logging
import sys
import threading

log = logging.getLogger('desktop')


class Dispatcher:
    def __init__(self):
        self._queue = []
        self._lock = threading.Lock()
        self._scheduled = False
        self._pump = None
        self._main_thread = None

    def prepare(self) -> None:
        """Вызывается из главного потока до запуска цикла событий."""
        self._main_thread = threading.get_ident()
        if sys.platform != 'darwin':
            return
        try:
            self._pump = _create_pump(self)
        except Exception:  # pragma: no cover - без pyobjc интерфейс тоже работает
            log.exception('не удалось подготовить диспетчер главного потока')
            self._pump = None

    def submit(self, callback) -> None:
        if self._pump is None or threading.get_ident() == self._main_thread:
            callback()
            return

        with self._lock:
            self._queue.append(callback)
            needs_schedule = not self._scheduled
            self._scheduled = True
        if needs_schedule:
            self._pump.performSelectorOnMainThread_withObject_waitUntilDone_(
                b'drain:', None, False)

    def _drain(self) -> None:
        while True:
            with self._lock:
                if not self._queue:
                    self._scheduled = False
                    return
                callback = self._queue.pop(0)
            try:
                callback()
            except Exception:
                log.exception('ошибка при обновлении интерфейса')


def _create_pump(dispatcher):
    import objc
    from Foundation import NSObject

    class _Pump(NSObject):
        dispatcher = objc.ivar('dispatcher')

        @objc.namedSelector(b'drain:')
        def drain_(self, sender):
            self.dispatcher._drain()

    pump = _Pump.alloc().init()
    pump.dispatcher = dispatcher
    return pump
