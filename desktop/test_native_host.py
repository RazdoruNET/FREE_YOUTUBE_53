"""Тесты native messaging host и установщика манифестов."""

from __future__ import annotations

import base64
import hashlib
import io
import os
import json
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from desktop import native_host, native_messaging


class FakeProc:
    def __init__(self, pid: int = 4242):
        self.pid = pid
        self.returncode = None
        self.terminated = False

    def poll(self):
        return self.returncode

    def terminate(self):
        self.terminated = True


class ExtensionIdTest(unittest.TestCase):
    def test_embedded_key_matches_extension_file(self):
        # Ключ вшит в код для бандла, где файла репозитория нет: он должен
        # совпадать с тем, из которого собирается manifest.json расширения.
        key_file = native_messaging.KEY_FILE
        if key_file.exists():
            self.assertEqual(key_file.read_text(encoding='utf-8').strip(),
                             native_messaging.EXTENSION_PUBLIC_KEY)

    def test_id_is_sha256_prefix_mapped_to_letters(self):
        digest = hashlib.sha256(
            base64.b64decode(native_messaging.EXTENSION_PUBLIC_KEY)).hexdigest()[:32]
        expected = ''.join(chr(ord('a') + int(char, 16)) for char in digest)
        self.assertEqual(native_messaging.extension_id(), expected)
        self.assertRegex(expected, r'^[a-p]{32}$')

    def test_extra_ids_extend_allowed_origins(self):
        with mock.patch.dict('os.environ', {'FYT_EXTENSION_ID': 'aaa, bbb'}):
            origins = native_messaging.chromium_origins()
        self.assertEqual(origins[0],
                         'chrome-extension://{}/'.format(native_messaging.extension_id()))
        self.assertIn('chrome-extension://aaa/', origins)
        self.assertIn('chrome-extension://bbb/', origins)

    def test_manifests_differ_for_chromium_and_firefox(self):
        origins = ['chrome-extension://abc/']
        chromium = native_messaging.manifest('chromium', '/opt/app', origins)
        firefox = native_messaging.manifest('firefox', '/opt/app', origins)

        self.assertEqual(chromium['name'], native_messaging.HOST_NAME)
        self.assertEqual(chromium['type'], 'stdio')
        self.assertEqual(chromium['path'], '/opt/app')
        self.assertEqual(chromium['allowed_origins'], origins)
        self.assertNotIn('allowed_extensions', chromium)

        self.assertEqual(firefox['allowed_extensions'], [native_messaging.GECKO_ID])
        self.assertNotIn('allowed_origins', firefox)


class InstallTest(unittest.TestCase):
    def test_install_writes_manifest_pointing_at_host(self):
        with tempfile.TemporaryDirectory() as tmp, \
             mock.patch.object(native_messaging.backend, 'app_data_dir', return_value=Path(tmp)), \
             mock.patch.object(native_messaging, 'host_executable', return_value='/opt/FREE YOUTUBE'), \
             mock.patch.object(native_messaging, 'browser_targets', return_value=[
                 ('Chrome', 'chromium', Path(tmp) / 'chrome'),
                 ('Firefox', 'firefox', Path(tmp) / 'firefox'),
             ]):
            written = native_messaging.install(quiet=True)
            chrome = json.loads((Path(tmp) / 'chrome' / '{}.json'.format(
                native_messaging.HOST_NAME)).read_text(encoding='utf-8'))
            firefox = json.loads((Path(tmp) / 'firefox' / '{}.json'.format(
                native_messaging.HOST_NAME)).read_text(encoding='utf-8'))

        self.assertEqual([label for label, _ in written], ['Chrome', 'Firefox'])
        self.assertEqual(chrome['path'], '/opt/FREE YOUTUBE')
        self.assertEqual(chrome['allowed_origins'],
                         ['chrome-extension://{}/'.format(native_messaging.extension_id())])
        self.assertEqual(firefox['allowed_extensions'], [native_messaging.GECKO_ID])

    def test_install_with_unknown_filter_fails(self):
        with self.assertRaises(native_messaging.InstallError):
            native_messaging.install(only='opera', quiet=True)


class NativeInvocationTest(unittest.TestCase):
    def test_chrome_origin_is_recognised(self):
        self.assertTrue(native_messaging.is_native_invocation(
            ['chrome-extension://gjbgkpglnfdpflfchanmdfnlenfjfngh/', '--parent-window=0']))

    def test_firefox_arguments_are_recognised(self):
        self.assertTrue(native_messaging.is_native_invocation([
            '/home/u/.mozilla/native-messaging-hosts/com.razdor.free_youtube_53.json',
            'free-youtube-53@razdorunet']))

    def test_plain_launch_is_not_native(self):
        self.assertFalse(native_messaging.is_native_invocation([]))
        self.assertFalse(native_messaging.is_native_invocation(['--debug']))


@unittest.skipIf(os.name == 'nt', 'лаунчер *.sh существует только на POSIX')
class LauncherTest(unittest.TestCase):
    def test_launcher_runs_host_as_module_from_repo_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(native_messaging.backend, 'app_data_dir',
                                   return_value=Path(tmp)), \
                 mock.patch.object(native_messaging, 'python_executable',
                                   return_value='/usr/bin/python3'):
                path = native_messaging.write_launcher()
                text = path.read_text(encoding='utf-8')

        self.assertTrue(text.startswith('#!/bin/sh\n'))
        self.assertIn('cd {}'.format(
            native_messaging.shlex.quote(str(native_messaging.backend.REPO_ROOT))), text)
        self.assertIn('/usr/bin/python3 -m desktop.native_host', text)

    def test_generated_launcher_speaks_native_protocol(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(native_messaging.backend, 'app_data_dir',
                                   return_value=Path(tmp)), \
                 mock.patch.object(native_messaging, 'python_executable',
                                   return_value=sys.executable):
                launcher = native_messaging.write_launcher()

            payload = json.dumps({'cmd': 'status'}).encode('utf-8')
            proc = subprocess.run(
                [str(launcher)],
                input=struct.pack('<I', len(payload)) + payload,
                capture_output=True, timeout=60,
            )

        self.assertEqual(proc.returncode, 0, proc.stderr.decode('utf-8', 'replace'))
        (length,) = struct.unpack('<I', proc.stdout[:4])
        response = json.loads(proc.stdout[4:4 + length])
        # Прокси может быть не запущен: важен корректный ответ хоста, а не его состояние.
        self.assertTrue(response['ok'])
        self.assertIn('running', response)


class ControllerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state_dir = Path(self.tmp.name)

    def controller(self, probe, spawn=None):
        return native_host.ProxyController(state_dir=self.state_dir, probe=probe, spawn=spawn)

    def test_start_does_not_spawn_when_port_is_busy(self):
        def spawn(host, port):
            raise AssertionError('второй прокси запускать нельзя')

        result = self.controller(lambda host, port: True, spawn).start('127.0.0.1', 8443)

        self.assertTrue(result['ok'])
        self.assertTrue(result['running'])
        self.assertTrue(result['external'])
        self.assertFalse(result['managed'])
        self.assertFalse(self.controller(lambda host, port: True).pid_file.exists())

    def test_start_spawns_proxy_and_remembers_pid(self):
        opened = {'value': False}

        def probe(host, port):
            return opened['value']

        def spawn(host, port):
            opened['value'] = True
            return FakeProc(pid=4242)

        with mock.patch.object(native_host, 'pid_alive', return_value=True), \
             mock.patch.object(native_host, 'looks_like_proxy', return_value=True):
            result = self.controller(probe, spawn).start('127.0.0.1', 18443)
            self.assertTrue(result['ok'])
            self.assertTrue(result['managed'])
            self.assertEqual(result['pid'], 4242)

            record = json.loads((self.state_dir / 'proxy.pid.json').read_text())
            self.assertEqual(record['pid'], 4242)
            self.assertEqual(record['port'], 18443)

            status = self.controller(probe).status()
            self.assertTrue(status['running'])
            self.assertTrue(status['managed'])
            self.assertFalse(status['external'])

    def test_start_restarts_proxy_when_port_changes(self):
        (self.state_dir / 'proxy.pid.json').write_text(json.dumps({
            'pid': 4242, 'host': '127.0.0.1', 'port': 8443
        }))
        spawns = []
        opened = {'value': False}

        def probe(host, port):
            return opened['value']

        def spawn(host, port):
            spawns.append((host, port))
            opened['value'] = True
            return FakeProc(pid=777)

        with mock.patch.object(native_host, 'pid_alive', side_effect=[True, True, False, True]), \
             mock.patch.object(native_host, 'looks_like_proxy', return_value=True), \
             mock.patch.object(native_host.os, 'kill') as kill:
            controller = self.controller(probe, spawn)
            result = controller.start('127.0.0.1', 9000)

        self.assertTrue(result['ok'])
        self.assertEqual(spawns, [('127.0.0.1', 9000)])
        kill.assert_called_once_with(4242, native_host.signal.SIGTERM)

    def test_stop_terminates_only_managed_proxy(self):
        (self.state_dir / 'proxy.pid.json').write_text(json.dumps({
            'pid': 4242, 'host': '127.0.0.1', 'port': 8443
        }))

        with mock.patch.object(native_host, 'pid_alive', side_effect=[True, True, False]), \
             mock.patch.object(native_host, 'looks_like_proxy', return_value=True), \
             mock.patch.object(native_host.os, 'kill') as kill:
            result = self.controller(lambda host, port: False).stop()

        self.assertTrue(result['ok'])
        self.assertTrue(result['stopped'])
        self.assertFalse(result['running'])
        kill.assert_called_once_with(4242, native_host.signal.SIGTERM)
        self.assertFalse((self.state_dir / 'proxy.pid.json').exists())

    def test_stop_leaves_external_process_alone(self):
        result = self.controller(lambda host, port: True).stop()

        self.assertTrue(result['ok'])
        self.assertFalse(result['stopped'])
        self.assertTrue(result['running'])
        self.assertTrue(result['external'])


class SpawnTest(unittest.TestCase):
    def test_spawn_creates_missing_working_directory(self):
        # В свежем бандле каталога приложения ещё нет: Popen с таким cwd падает.
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / 'Application Support' / 'FREE_YOUTUBE_53'
            captured = {}

            def fake_popen(command, **kwargs):
                captured.update(kwargs)
                return FakeProc(pid=1)

            with mock.patch.object(native_host.backend, 'FROZEN', True), \
                 mock.patch.object(native_host.backend, 'app_data_dir', return_value=missing), \
                 mock.patch.object(native_host.backend, 'log_file',
                                   return_value=Path(tmp) / 'logs' / 'proxy.log'), \
                 mock.patch.object(native_host.backend, 'proxy_env', return_value={}), \
                 mock.patch.object(native_host.backend, 'worker_command', return_value=['app']), \
                 mock.patch.object(native_host.subprocess, 'Popen', side_effect=fake_popen), \
                 mock.patch.object(native_host, 'log'):
                native_host.ProxyController(state_dir=Path(tmp))._spawn_proxy('127.0.0.1', 8443)

            self.assertTrue(missing.is_dir())
            self.assertEqual(captured['cwd'], str(missing))


class ProtocolTest(unittest.TestCase):
    def test_roundtrip(self):
        stream = io.BytesIO()
        native_host.write_message({'cmd': 'status', 'текст': 'прокси'}, stream)
        stream.seek(0)
        self.assertEqual(native_host.read_message(stream), {'cmd': 'status', 'текст': 'прокси'})
        self.assertIsNone(native_host.read_message(stream))

    def test_handle_message_validates_input(self):
        controller = mock.Mock()
        with mock.patch.object(native_host, 'log'):
            self.assertFalse(native_host.handle_message({'cmd': 'nope'}, controller)['ok'])
            self.assertFalse(native_host.handle_message({'cmd': 'start', 'port': 0}, controller)['ok'])
        controller.start.assert_not_called()

    def test_handle_message_dispatches_start_and_stop(self):
        controller = mock.Mock()
        controller.managed.return_value = None
        controller.start.return_value = {'ok': True}
        controller.stop.return_value = {'ok': True}

        native_host.handle_message({'cmd': 'start', 'host': '127.0.0.1', 'port': 9000}, controller)
        native_host.handle_message({'cmd': 'stop'}, controller)

        controller.start.assert_called_once_with('127.0.0.1', 9000, restart=False)
        controller.stop.assert_called_once_with()


class RelayConfigTest(unittest.TestCase):
    """Настройки релея: relay.json, окружение прокси, перезапуск и проверка."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patcher = mock.patch.object(native_host.backend, 'app_data_dir',
                                    return_value=Path(self.tmp.name))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_save_relay_sets_env_for_proxy(self):
        saved = native_host.backend.save_relay({
            'url': 'https://relay.example', 'auth': 'u:p'})
        self.assertEqual(saved['url'], 'https://relay.example')
        # Windows не хранит POSIX-права: chmod там всегда даёт 0o666.
        if os.name != 'nt':
            self.assertEqual(oct(Path(self.tmp.name, 'relay.json').stat().st_mode & 0o777), '0o600')

        env = native_host.backend.proxy_env('127.0.0.1', 8443)
        self.assertEqual(env['YT_PROXY_RELAY'], 'https://relay.example')
        self.assertEqual(env['YT_PROXY_RELAY_AUTH'], 'u:p')

    def test_empty_relay_removes_config_and_env(self):
        native_host.backend.save_relay({'url': 'https://relay.example', 'auth': 'u:p'})
        self.assertIsNone(native_host.backend.save_relay({'url': ''}))
        self.assertFalse(Path(self.tmp.name, 'relay.json').exists())
        self.assertNotIn('YT_PROXY_RELAY', native_host.backend.proxy_env('127.0.0.1', 8443))

    def test_relay_signature_changes_with_url_and_auth(self):
        native_host.backend.save_relay({'url': 'https://a.example', 'auth': 'u:1'})
        first = native_host.backend.relay_signature()
        native_host.backend.save_relay({'url': 'https://a.example', 'auth': 'u:2'})
        self.assertNotEqual(first, native_host.backend.relay_signature())

    def test_start_saves_relay_and_may_restart_on_change(self):
        controller = mock.Mock()
        controller.managed.return_value = {'host': '127.0.0.1', 'port': 8443, 'relay': 'old'}
        controller.start.return_value = {'ok': True}

        native_host.handle_message({
            'cmd': 'start', 'host': '127.0.0.1', 'port': 8443,
            'relay': {'url': 'https://relay.example', 'auth': ''},
        }, controller)

        self.assertEqual(native_host.backend.load_relay()['url'], 'https://relay.example')
        controller.start.assert_called_once_with('127.0.0.1', 8443, restart=True)

    def test_relay_command_without_running_proxy_only_saves(self):
        controller = mock.Mock()
        controller.managed.return_value = None

        result = native_host.handle_message({
            'cmd': 'relay', 'relay': {'url': 'relay.example:8443', 'auth': ''}}, controller)

        self.assertTrue(result['ok'])
        controller.start.assert_not_called()
        self.assertEqual(native_host.backend.load_relay()['url'], 'relay.example:8443')

    def test_check_relay_runs_worker_with_auth_in_env(self):
        captured = {}

        def fake_run(command, **kwargs):
            captured['command'] = command
            captured['env'] = kwargs.get('env')
            return subprocess.CompletedProcess(command, 0, '', '✅ Релей открывает туннель')

        def fake_worker(*args):
            return ['python', 'proxy.py', *args]

        with mock.patch.object(native_host.subprocess, 'run', side_effect=fake_run), \
             mock.patch.object(native_host.backend, 'worker_command', side_effect=fake_worker):
            result = native_host.check_relay({'url': 'https://relay.example', 'auth': 'u:p'})

        self.assertTrue(result['ok'])
        self.assertIn('--check-relay', captured['command'])
        self.assertIn('https://relay.example', captured['command'])
        self.assertEqual(captured['env']['YT_PROXY_RELAY_AUTH'], 'u:p')

    def test_check_relay_without_url_fails(self):
        self.assertFalse(native_host.check_relay({'url': ''})['ok'])

    def test_check_relay_reports_worker_error(self):
        failed = subprocess.CompletedProcess(['x'], 1, '', '❌ Релей недоступен: refused')
        with mock.patch.object(native_host.subprocess, 'run', return_value=failed), \
             mock.patch.object(native_host.backend, 'worker_command',
                               side_effect=lambda *args: ['python', 'proxy.py', *args]):
            result = native_host.check_relay({'url': 'https://relay.example'})
        self.assertFalse(result['ok'])
        self.assertIn('недоступен', result['error'])

    def test_start_restarts_managed_proxy_when_relay_changed(self):
        state_dir = Path(self.tmp.name)
        (state_dir / 'proxy.pid.json').write_text(json.dumps({
            'pid': 4242, 'host': '127.0.0.1', 'port': 8443, 'relay': 'old'}))
        spawns = []
        opened = {'value': True}

        def probe(host, port):
            return opened['value']

        def spawn(host, port):
            spawns.append((host, port))
            opened['value'] = True
            return FakeProc(pid=777)

        def fake_kill(pid, sig):
            opened['value'] = False

        controller = native_host.ProxyController(state_dir=state_dir, probe=probe, spawn=spawn)
        with mock.patch.object(native_host, 'pid_alive', side_effect=[True, True, False, True]), \
             mock.patch.object(native_host, 'looks_like_proxy', return_value=True), \
             mock.patch.object(native_host.os, 'kill', side_effect=fake_kill) as kill:
            result = controller.start('127.0.0.1', 8443, restart=True)

        self.assertTrue(result['ok'])
        self.assertEqual(spawns, [('127.0.0.1', 8443)])
        kill.assert_called_once_with(4242, native_host.signal.SIGTERM)


if __name__ == '__main__':
    unittest.main()
