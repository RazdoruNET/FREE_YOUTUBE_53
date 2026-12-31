"""Тесты единой точки входа собранного приложения."""

from __future__ import annotations

import base64
import hashlib
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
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


class CaTrustTest(unittest.TestCase):
    def setUp(self):
        certs = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, certs, ignore_errors=True)
        raw = bytes(range(64))
        (certs / 'ca.pem').write_text(
            '-----BEGIN CERTIFICATE-----\n'
            + base64.b64encode(raw).decode()
            + '\n-----END CERTIFICATE-----\n',
            encoding='utf-8')
        self.digest = hashlib.sha256(raw).hexdigest().upper()
        for patcher in (mock.patch.object(desktop_app.backend, 'certs_dir', return_value=certs),
                        mock.patch.object(desktop_app.sys, 'platform', 'darwin')):
            patcher.start()
            self.addCleanup(patcher.stop)

    def _keychain_output(self, digest: str) -> subprocess.CompletedProcess:
        return subprocess.CompletedProcess(
            args=[], returncode=0, stdout='SHA-256 hash: {}\n'.format(digest), stderr='')

    def test_trusted_when_same_certificate_in_keychain(self):
        with mock.patch.object(desktop_app.subprocess, 'run',
                               return_value=self._keychain_output(self.digest)):
            self.assertTrue(desktop_app.ca_trusted())

    def test_not_trusted_for_other_yt_proxy_certificate(self):
        other = desktop_app.subprocess.CompletedProcess(
            args=[], returncode=0,
            stdout='SHA-256 hash: {}\n'.format('00' * 32), stderr='')
        with mock.patch.object(desktop_app.subprocess, 'run', return_value=other):
            self.assertFalse(desktop_app.ca_trusted())


if __name__ == '__main__':
    unittest.main()
