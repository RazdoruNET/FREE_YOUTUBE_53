"""Общий интерфейс управления системными настройками прокси."""

from __future__ import annotations

from dataclasses import dataclass, field


class SystemProxyError(RuntimeError):
    """Не удалось прочитать или изменить системные настройки прокси."""


@dataclass
class ProxyConfig:
    """Настройки прокси одного сетевого подключения.

    `http`/`https` хранят поля Enabled/Server/Port/… в том виде, в каком их
    возвращает система, чтобы «выключить» можно было вернуть всё как было.
    """

    service: str
    http: dict = field(default_factory=dict)
    https: dict = field(default_factory=dict)
    pac_url: str = ''
    pac_enabled: bool = False
    bypass: list = field(default_factory=list)


class SystemProxy:
    """Платформенный бэкенд. Наследники реализуют четыре операции."""

    #: Понятное имя бэкенда для журнала и сообщений.
    name = 'unknown'

    def capture(self) -> list:
        """Снимок текущих настроек по всем активным подключениям."""
        raise NotImplementedError

    def restore(self, snapshot: list) -> None:
        """Возвращает настройки из снимка `capture()`."""
        raise NotImplementedError

    def enable(self, host: str, port: int) -> None:
        """Включает HTTP и HTTPS прокси на всех активных подключениях."""
        raise NotImplementedError

    def disable(self, host: str, port: int, snapshot: list = None) -> None:
        """Выключает прокси.

        Если есть снимок, сделанный до включения, восстанавливает его целиком;
        иначе снимает прокси только там, где он указывает на `host:port`, и не
        трогает чужие настройки.
        """
        raise NotImplementedError

    def is_enabled(self, host: str, port: int) -> bool:
        """Включён ли прокси на `host:port` хотя бы на одном подключении."""
        raise NotImplementedError
