"""Тесты единой точки входа собранного приложения."""

from __future__ import annotations

import unittest
from unittest import mock

import desktop_entry
from desktop import app as desktop_app
from desktop import native_host, native_messaging


class EntryDispatchTest(unittest.TestCase):
    def test_worker_flag_runs_proxy_worker(self):
        with mock.patch.object(desktop_entry.backend, 'run_proxy_worker',
                               return_value=7) as worker:
            code = desktop_entry.main(['--proxy-worker', '--check-certs'])

        self.assertEqual(code, 7)
        worker.assert_called_once_with(['--check-certs'])

    def test_chrome_origin_starts_native_host(self):
        with mock.patch.object(native_host, 'main', return_value=0) as host, \
             mock.patch.object(desktop_app, 'main') as app_main:
            code = desktop_entry.main(['chrome-extension://abcdef/'])

        self.assertEqual(code, 0)
        host.assert_called_once()
        app_main.assert_not_called()

    def test_register_flag_installs_manifests(self):
        with mock.patch.object(native_messaging, 'install', return_value=[('Chrome', 'x')]) as install:
            code = desktop_entry.main(['--register-browsers'])

        self.assertEqual(code, 0)
        install.assert_called_once_with(quiet=False)

    def test_register_failure_reports_error(self):
        with mock.patch.object(native_messaging, 'install', return_value=[]):
            self.assertEqual(desktop_entry.main(['--register-browsers']), 1)

    def test_plain_launch_opens_tray_app(self):
        with mock.patch.object(desktop_app, 'main', return_value=3) as app_main, \
             mock.patch.object(native_host, 'main') as host:
            code = desktop_entry.main([])

        self.assertEqual(code, 3)
        app_main.assert_called_once_with([])
        host.assert_not_called()


if __name__ == '__main__':
    unittest.main()
