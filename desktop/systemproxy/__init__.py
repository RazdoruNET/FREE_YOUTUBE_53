"""Выбор платформенной реализации системного прокси."""

from __future__ import annotations

import os
import sys

from .base import ProxyConfig, SystemProxy, SystemProxyError

__all__ = ['ProxyConfig', 'SystemProxy', 'SystemProxyError', 'create']


def create() -> SystemProxy:
    """Бэкенд для текущей ОС."""
    if sys.platform == 'darwin':
        from .macos import MacOSSystemProxy
        return MacOSSystemProxy()
    if os.name == 'nt':
        raise SystemProxyError('Windows-бэкенд ещё не собран в этой версии')
    if sys.platform.startswith('linux'):
        raise SystemProxyError('Linux-бэкенд ещё не собран в этой версии')
    raise SystemProxyError('неизвестная платформа: {}'.format(sys.platform))
