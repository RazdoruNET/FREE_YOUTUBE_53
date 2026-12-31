"""Тесты локальных соединений через прокси."""

from __future__ import annotations

import asyncio
import os
import shutil
import ssl
import subprocess
import tempfile
import unittest
from unittest import mock

import proxy


class IsLocalHostTest(unittest.TestCase):
    def test_local_and_private_hosts(self):
        for host in ('localhost', 'foo.local', '192.168.0.216', '10.0.0.5',
                     '172.16.0.1', '127.0.0.1', '::1', 'nas'):
            self.assertTrue(proxy.is_local_host(host), host)

    def test_public_hosts(self):
        for host in ('youtube.com', '8.8.8.8', '172.15.0.1', 'example.org'):
            self.assertFalse(proxy.is_local_host(host), host)


class ProxyLocalForwardingTest(unittest.TestCase):
    def setUp(self):
        env = {k: v for k, v in os.environ.items()
               if k not in ('YT_PROXY_AUTH', 'YT_PROXY_CONNECT_ALLOW')}
        patcher = mock.patch.dict(os.environ, env, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_plain_http_request_to_local_host_is_forwarded(self):
        asyncio.run(self._run_plain_http())

    async def _run_plain_http(self):
        seen = {}

        async def origin(reader, writer):
            head = await reader.readuntil(b'\r\n\r\n')
            seen['request'] = head.decode('latin-1')
            writer.write(
                b'HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nok')
            await writer.drain()
            writer.close()

        origin_server = await asyncio.start_server(origin, '127.0.0.1', 0)
        origin_port = origin_server.sockets[0].getsockname()[1]
        proxy_server = await asyncio.start_server(
            proxy.handle_connect_request, '127.0.0.1', 0)
        proxy_port = proxy_server.sockets[0].getsockname()[1]
        try:
            reader, writer = await asyncio.open_connection('127.0.0.1', proxy_port)
            writer.write((
                'GET http://127.0.0.1:{}/hello?x=1 HTTP/1.1\r\n'
                'Host: 127.0.0.1:{}\r\n'
                'Proxy-Connection: keep-alive\r\n\r\n'
            ).format(origin_port, origin_port).encode('latin-1'))
            await writer.drain()
            response = await asyncio.wait_for(reader.read(), timeout=5)
            writer.close()
            await writer.wait_closed()
        finally:
            proxy_server.close()
            origin_server.close()
            await proxy_server.wait_closed()
            await origin_server.wait_closed()

        self.assertIn(b'200 OK', response)
        self.assertTrue(response.endswith(b'ok'))
        self.assertTrue(seen['request'].startswith('GET /hello?x=1 HTTP/1.1'))
        self.assertNotIn('Proxy-Connection', seen['request'])

    def test_connect_to_local_host_tunnels_directly(self):
        asyncio.run(self._run_connect())

    async def _run_connect(self):
        async def echo(reader, writer):
            while True:
                data = await reader.read(1024)
                if not data:
                    break
                writer.write(data)
                await writer.drain()
            writer.close()

        echo_server = await asyncio.start_server(echo, '127.0.0.1', 0)
        echo_port = echo_server.sockets[0].getsockname()[1]
        proxy_server = await asyncio.start_server(
            proxy.handle_connect_request, '127.0.0.1', 0)
        proxy_port = proxy_server.sockets[0].getsockname()[1]
        try:
            reader, writer = await asyncio.open_connection('127.0.0.1', proxy_port)
            writer.write(
                'CONNECT 127.0.0.1:{} HTTP/1.1\r\n\r\n'.format(echo_port).encode('latin-1'))
            await writer.drain()
            head = await asyncio.wait_for(reader.readuntil(b'\r\n\r\n'), timeout=5)
            self.assertIn(b'200', head.split(b'\r\n')[0])
            writer.write(b'ping')
            await writer.drain()
            self.assertEqual(await asyncio.wait_for(reader.readexactly(4), timeout=5), b'ping')
            writer.close()
            await writer.wait_closed()
        finally:
            proxy_server.close()
            echo_server.close()
            await proxy_server.wait_closed()
            await echo_server.wait_closed()


class DpiBypassTlsTest(unittest.TestCase):
    """ClientHello для YouTube должен обходить DPI-блокировку версии record."""

    def test_client_hello_record_version_patched(self):
        client_hello = b'\x16\x03\x01\x00\x04abcd'
        next_record = b'\x17\x03\x03\x00\x02xy'
        patched = proxy._patch_client_hello_version(client_hello + next_record)

        self.assertEqual(patched[:3], b'\x16\x03\x05')
        self.assertEqual(patched[5:5 + len(client_hello) - 5], client_hello[5:])
        self.assertEqual(patched[len(client_hello):], next_record)

    def test_non_handshake_data_untouched(self):
        data = b'\x17\x03\x03\x00\x02hi'
        self.assertEqual(proxy._patch_client_hello_version(data), data)

    def test_relay_not_forced_for_youtube_media(self):
        with mock.patch.dict(os.environ, {
                'YT_PROXY_RELAY': '127.0.0.1:18443',
                'YT_PROXY_RELAY_DOMAINS': 'instagram.com'}):
            self.assertIsNone(proxy.relay_target('rr8---sn-x.googlevideo.com'))


class ProxySelfTest(unittest.TestCase):
    """Проверка порта из расширения не должна зацикливать прокси."""

    def test_self_detection(self):
        with mock.patch.object(proxy, 'PROXY_PORT', 8443), \
             mock.patch.object(proxy, 'LISTEN_HOST', '127.0.0.1'):
            self.assertTrue(proxy.is_proxy_self('127.0.0.1', 8443))
            self.assertTrue(proxy.is_proxy_self('localhost', 8443))
            self.assertTrue(proxy.is_proxy_self('::1', 8443))
            self.assertFalse(proxy.is_proxy_self('127.0.0.1', 9000))
            self.assertFalse(proxy.is_proxy_self('example.com', 8443))

    def test_self_probe_returns_200_immediately(self):
        asyncio.run(self._run_probe())

    async def _run_probe(self):
        proxy_server = await asyncio.start_server(
            proxy.handle_connect_request, '127.0.0.1', 0)
        proxy_port = proxy_server.sockets[0].getsockname()[1]
        try:
            with mock.patch.object(proxy, 'PROXY_PORT', proxy_port), \
                 mock.patch.object(proxy, 'LISTEN_HOST', '127.0.0.1'):
                reader, writer = await asyncio.open_connection('127.0.0.1', proxy_port)
                writer.write((
                    'GET http://127.0.0.1:{}/ HTTP/1.1\r\n'
                    'Host: 127.0.0.1:{}\r\n\r\n'
                ).format(proxy_port, proxy_port).encode('latin-1'))
                await writer.drain()
                response = await asyncio.wait_for(reader.read(), timeout=3)
                writer.close()
                await writer.wait_closed()
        finally:
            proxy_server.close()
            await proxy_server.wait_closed()

        self.assertIn(b'200 OK', response)
        self.assertIn(b'proxy is running', response)


class RelayTlsAndPolicyTest(unittest.TestCase):
    """HTTPS-релей, порт-ACL, лимиты по IP и запрет приватных адресов."""

    def setUp(self):
        env = {k: v for k, v in os.environ.items()
               if not k.startswith('YT_PROXY_')}
        patcher = mock.patch.dict(os.environ, env, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        proxy._dns_cache.clear()
        proxy._conn_per_ip.clear()
        proxy._total_conn = 0

    def tearDown(self):
        proxy._dns_cache.clear()
        proxy._conn_per_ip.clear()
        proxy._total_conn = 0

    def test_parse_https_relay(self):
        self.assertEqual(proxy.parse_relay('https://relay.example'),
                         ('https', 'relay.example', 443))
        self.assertEqual(proxy.parse_relay('relay.example'),
                         ('http', 'relay.example', 8443))

    def test_connect_ports_acl(self):
        with mock.patch.dict(os.environ, {'YT_PROXY_CONNECT_PORTS': '443'}):
            self.assertTrue(proxy.connect_port_allowed(443))
            self.assertFalse(proxy.connect_port_allowed(8443))
        self.assertTrue(proxy.connect_port_allowed(22))

    def test_private_addresses_filtered(self):
        ips = ['127.0.0.1', '10.0.0.5', '192.168.1.10', '172.16.5.1',
               '169.254.169.254', 'fd00::1', '8.8.8.8', '1.1.1.1']
        self.assertEqual(proxy._usable_ips(ips), ['8.8.8.8', '1.1.1.1'])

    def test_resolve_ips_drops_host_with_only_private_answers(self):
        with mock.patch.object(proxy, '_system_resolve',
                               return_value=['192.168.0.1']), \
             mock.patch.object(proxy, '_doh_resolve', return_value=['10.0.0.1']), \
             mock.patch.object(proxy, 'env_flag', return_value=True):
            self.assertEqual(asyncio.run(proxy.resolve_ips('internal.example')), [])

    def test_open_direct_rejects_no_candidates(self):
        async def fake_resolve(host):
            return []

        with mock.patch.object(proxy, 'resolve_ips', side_effect=fake_resolve):
            with self.assertRaises(ConnectionError):
                asyncio.run(proxy.open_direct('internal.example', 443))

    def test_https_relay_uses_tls(self):
        asyncio.run(self._run_https_relay())

    async def _run_https_relay(self):
        tmp = tempfile.mkdtemp()
        subprocess.run([
            'openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes',
            '-keyout', os.path.join(tmp, 'key.pem'), '-out', os.path.join(tmp, 'cert.pem'),
            '-days', '1', '-subj', '/CN=127.0.0.1',
        ], check=True, capture_output=True)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(os.path.join(tmp, 'cert.pem'), os.path.join(tmp, 'key.pem'))
        seen = {}

        async def relay(reader, writer):
            try:
                head = await reader.readuntil(b'\r\n\r\n')
                seen['request'] = head.decode('latin-1')
                writer.write(b'HTTP/1.1 200 Connection Established\r\n\r\n')
                await writer.drain()
            finally:
                writer.close()

        server = await asyncio.start_server(relay, '127.0.0.1', 0, ssl=ctx)
        port = server.sockets[0].getsockname()[1]
        unverified = ssl._create_unverified_context()
        try:
            with mock.patch.object(proxy, 'relay_tls_context', return_value=unverified):
                _, writer = await proxy.open_via_relay(
                    ('https', '127.0.0.1', port), 'web.telegram.org', 443, 'user:pass')
                writer.close()
        finally:
            server.close()
            await server.wait_closed()

        self.assertIn('CONNECT web.telegram.org:443', seen['request'])
        self.assertIn('Proxy-Authorization: Basic ', seen['request'])

    def test_per_ip_connection_limit(self):
        asyncio.run(self._run_per_ip_limit())

    async def _run_per_ip_limit(self):
        async def echo(reader, writer):
            try:
                while True:
                    data = await reader.read(1024)
                    if not data:
                        break
                    writer.write(data)
                    await writer.drain()
            finally:
                writer.close()

        echo_server = await asyncio.start_server(echo, '127.0.0.1', 0)
        echo_port = echo_server.sockets[0].getsockname()[1]
        proxy_server = await asyncio.start_server(
            proxy.handle_connect_request, '127.0.0.1', 0)
        proxy_port = proxy_server.sockets[0].getsockname()[1]
        try:
            with mock.patch.dict(os.environ, {'YT_PROXY_MAX_CONN_PER_IP': '1'}):
                r1, w1 = await asyncio.open_connection('127.0.0.1', proxy_port)
                w1.write(('CONNECT 127.0.0.1:{} HTTP/1.1\r\n\r\n').format(echo_port).encode())
                await w1.drain()
                head1 = await asyncio.wait_for(r1.readuntil(b'\r\n\r\n'), timeout=5)
                self.assertIn(b'200', head1.split(b'\r\n')[0])

                r2, w2 = await asyncio.open_connection('127.0.0.1', proxy_port)
                w2.write(('CONNECT 127.0.0.1:{} HTTP/1.1\r\n\r\n').format(echo_port).encode())
                await w2.drain()
                head2 = await asyncio.wait_for(r2.readuntil(b'\r\n\r\n'), timeout=5)
                self.assertIn(b'429', head2.split(b'\r\n')[0])

                w1.close()
                w2.close()
                await w1.wait_closed()
                await w2.wait_closed()
        finally:
            proxy_server.close()
            echo_server.close()
            await proxy_server.wait_closed()
            await echo_server.wait_closed()

    def test_check_relay_cli_success(self):
        asyncio.run(self._run_check_relay())

    async def _run_check_relay(self):
        async def relay(reader, writer):
            try:
                await reader.readuntil(b'\r\n\r\n')
                writer.write(b'HTTP/1.1 200 Connection Established\r\n\r\n')
                await writer.drain()
            except Exception:
                pass
            finally:
                writer.close()

        server = await asyncio.start_server(relay, '127.0.0.1', 0)
        port = server.sockets[0].getsockname()[1]
        try:
            # cli_check_relay запускает свой event loop — уводим в отдельный поток.
            code = await asyncio.to_thread(
                proxy.cli_check_relay, ['--check-relay', f'http://127.0.0.1:{port}'])
        finally:
            server.close()
            await server.wait_closed()

        self.assertEqual(code, 0)

    def test_check_relay_cli_requires_address(self):
        self.assertEqual(proxy.cli_check_relay(['--check-relay']), 1)

    def test_proxy_protocol_source_parsing(self):
        self.assertEqual(
            proxy._proxy_protocol_source(b'PROXY TCP4 203.0.113.5 10.0.0.1 5555 443\r\n'),
            '203.0.113.5')
        self.assertEqual(proxy._proxy_protocol_source(b'PROXY UNKNOWN\r\n'), '')

    def test_per_ip_limit_uses_proxy_protocol_source(self):
        asyncio.run(self._run_proxy_protocol_limit())

    async def _run_proxy_protocol_limit(self):
        async def echo(reader, writer):
            try:
                while True:
                    data = await reader.read(1024)
                    if not data:
                        break
                    writer.write(data)
                    await writer.drain()
            finally:
                writer.close()

        echo_server = await asyncio.start_server(echo, '127.0.0.1', 0)
        echo_port = echo_server.sockets[0].getsockname()[1]
        proxy_server = await asyncio.start_server(
            proxy.handle_connect_request, '127.0.0.1', 0)
        proxy_port = proxy_server.sockets[0].getsockname()[1]
        env = {'YT_PROXY_MAX_CONN_PER_IP': '1', 'YT_PROXY_PROXY_PROTOCOL': '1'}
        proxy_line = b'PROXY TCP4 203.0.113.5 10.0.0.1 5555 443\r\n'
        connect = ('CONNECT 127.0.0.1:{} HTTP/1.1\r\n\r\n').format(echo_port).encode()
        try:
            with mock.patch.dict(os.environ, env):
                r1, w1 = await asyncio.open_connection('127.0.0.1', proxy_port)
                w1.write(proxy_line + connect)
                await w1.drain()
                head1 = await asyncio.wait_for(r1.readuntil(b'\r\n\r\n'), timeout=5)
                self.assertIn(b'200', head1.split(b'\r\n')[0])

                r2, w2 = await asyncio.open_connection('127.0.0.1', proxy_port)
                w2.write(proxy_line + connect)
                await w2.drain()
                head2 = await asyncio.wait_for(r2.readuntil(b'\r\n\r\n'), timeout=5)
                self.assertIn(b'429', head2.split(b'\r\n')[0])

                # Другой IP за тем же nginx-фронтом получает свой лимит.
                r3, w3 = await asyncio.open_connection('127.0.0.1', proxy_port)
                w3.write(b'PROXY TCP4 203.0.113.6 10.0.0.1 5556 443\r\n' + connect)
                await w3.drain()
                head3 = await asyncio.wait_for(r3.readuntil(b'\r\n\r\n'), timeout=5)
                self.assertIn(b'200', head3.split(b'\r\n')[0])

                for w in (w1, w2, w3):
                    w.close()
        finally:
            proxy_server.close()
            echo_server.close()
            await proxy_server.wait_closed()
            await echo_server.wait_closed()

    def test_allowlist_host_is_not_resolved_by_system_dns(self):
        with mock.patch.object(proxy, '_system_resolve', return_value=['93.184.216.34']), \
             mock.patch.object(proxy, '_doh_resolve', return_value=[]), \
             mock.patch.object(proxy, 'connect_allowlist', return_value=['allowed.example']):
            self.assertEqual(asyncio.run(proxy.resolve_ips('allowed.example')), [])

    def test_allowlist_host_uses_doh_answer(self):
        with mock.patch.object(proxy, '_system_resolve', return_value=['8.8.8.8']), \
             mock.patch.object(proxy, '_doh_resolve', return_value=['1.1.1.1']), \
             mock.patch.object(proxy, 'connect_allowlist', return_value=['allowed.example']):
            self.assertEqual(
                asyncio.run(proxy.resolve_ips('allowed.example')), ['1.1.1.1'])

    def test_total_connection_limit(self):
        asyncio.run(self._run_total_limit())

    async def _run_total_limit(self):
        async def echo(reader, writer):
            try:
                while True:
                    data = await reader.read(1024)
                    if not data:
                        break
                    writer.write(data)
                    await writer.drain()
            finally:
                writer.close()

        echo_server = await asyncio.start_server(echo, '127.0.0.1', 0)
        echo_port = echo_server.sockets[0].getsockname()[1]
        proxy_server = await asyncio.start_server(
            proxy.handle_connect_request, '127.0.0.1', 0)
        proxy_port = proxy_server.sockets[0].getsockname()[1]
        connect = ('CONNECT 127.0.0.1:{} HTTP/1.1\r\n\r\n').format(echo_port).encode()
        try:
            with mock.patch.dict(os.environ, {'YT_PROXY_MAX_CONN': '1'}):
                r1, w1 = await asyncio.open_connection('127.0.0.1', proxy_port)
                w1.write(connect)
                await w1.drain()
                head1 = await asyncio.wait_for(r1.readuntil(b'\r\n\r\n'), timeout=5)
                self.assertIn(b'200', head1.split(b'\r\n')[0])

                r2, w2 = await asyncio.open_connection('127.0.0.1', proxy_port)
                w2.write(connect)
                await w2.drain()
                head2 = await asyncio.wait_for(r2.readuntil(b'\r\n\r\n'), timeout=5)
                self.assertIn(b'429', head2.split(b'\r\n')[0])

                w1.close()
                w2.close()
                await w1.wait_closed()
                await w2.wait_closed()
        finally:
            proxy_server.close()
            echo_server.close()
            await proxy_server.wait_closed()
            await echo_server.wait_closed()

    def test_head_timeout_closes_silent_client(self):
        asyncio.run(self._run_head_timeout())

    async def _run_head_timeout(self):
        proxy_server = await asyncio.start_server(
            proxy.handle_connect_request, '127.0.0.1', 0)
        proxy_port = proxy_server.sockets[0].getsockname()[1]
        try:
            with mock.patch.dict(os.environ, {'YT_PROXY_HEAD_TIMEOUT': '0.3'}):
                reader, writer = await asyncio.open_connection('127.0.0.1', proxy_port)
                try:
                    self.assertEqual(
                        await asyncio.wait_for(reader.read(1), timeout=3), b'')
                finally:
                    writer.close()
                    await writer.wait_closed()
        finally:
            proxy_server.close()
            await proxy_server.wait_closed()

    def test_patched_tls_upstream_checks_hostname(self):
        asyncio.run(self._run_patched_tls_hostname())

    async def _run_patched_tls_hostname(self):
        tmp = tempfile.mkdtemp()
        subprocess.run([
            'openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes',
            '-keyout', os.path.join(tmp, 'key.pem'), '-out', os.path.join(tmp, 'cert.pem'),
            '-days', '1', '-subj', '/CN=localhost',
            '-addext', 'subjectAltName=DNS:localhost',
        ], check=True, capture_output=True)
        server_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        server_ctx.load_cert_chain(os.path.join(tmp, 'cert.pem'), os.path.join(tmp, 'key.pem'))

        async def sink(reader, writer):
            try:
                await reader.read(16)
            except Exception:
                pass
            finally:
                writer.close()

        server = await asyncio.start_server(sink, '127.0.0.1', 0, ssl=server_ctx)
        port = server.sockets[0].getsockname()[1]
        client_ctx = ssl.create_default_context(cafile=os.path.join(tmp, 'cert.pem'))
        try:
            with mock.patch.object(ssl, 'create_default_context', return_value=client_ctx):
                _, writer = await proxy._open_tls_patched('127.0.0.1', port, 'localhost')
                writer.close()
                with self.assertRaises(ssl.SSLCertVerificationError):
                    await proxy._open_tls_patched('127.0.0.1', port, 'other.example')
        finally:
            server.close()
            await server.wait_closed()

    def test_patched_tls_accepts_cert_for_original_host(self):
        """При SNI=google.com медиа-хост отдаёт сертификат на *.googlevideo.com."""
        asyncio.run(self._run_patched_tls_original_host())

    async def _run_patched_tls_original_host(self):
        tmp = tempfile.mkdtemp()
        subprocess.run([
            'openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes',
            '-keyout', os.path.join(tmp, 'key.pem'), '-out', os.path.join(tmp, 'cert.pem'),
            '-days', '1', '-subj', '/CN=*.googlevideo.com',
            '-addext', 'subjectAltName=DNS:*.googlevideo.com',
        ], check=True, capture_output=True)
        server_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        server_ctx.load_cert_chain(os.path.join(tmp, 'cert.pem'), os.path.join(tmp, 'key.pem'))

        async def sink(reader, writer):
            try:
                await reader.read(16)
            except Exception:
                pass
            finally:
                writer.close()

        server = await asyncio.start_server(sink, '127.0.0.1', 0, ssl=server_ctx)
        port = server.sockets[0].getsockname()[1]
        client_ctx = ssl.create_default_context(cafile=os.path.join(tmp, 'cert.pem'))
        try:
            with mock.patch.object(ssl, 'create_default_context', return_value=client_ctx):
                _, writer = await proxy._open_tls_patched(
                    '127.0.0.1', port, 'google.com', verify_host='rr2.googlevideo.com')
                writer.close()
                with self.assertRaises(ssl.SSLCertVerificationError):
                    await proxy._open_tls_patched(
                        '127.0.0.1', port, 'google.com', verify_host='www.youtube.com')
        finally:
            server.close()
            await server.wait_closed()

    def test_dnsname_match_wildcard_rules(self):
        self.assertTrue(proxy._dnsname_match('*.googlevideo.com', 'rr2.googlevideo.com'))
        self.assertTrue(proxy._dnsname_match('google.com', 'google.com'))
        self.assertFalse(proxy._dnsname_match('*.googlevideo.com', 'a.b.googlevideo.com'))
        self.assertFalse(proxy._dnsname_match('*.googlevideo.com', 'googlevideo.com'))
        self.assertFalse(proxy._dnsname_match('googlevideo.com', 'rr2.googlevideo.com'))

    def test_insecure_relay_credentials_detected(self):
        with mock.patch.dict(os.environ, {
                'YT_PROXY_RELAY': 'http://relay.example',
                'YT_PROXY_RELAY_AUTH': 'user:pass'}):
            self.assertEqual(proxy.relay_insecure_credentials(), 'relay.example:8443')
        with mock.patch.dict(os.environ, {
                'YT_PROXY_RELAY': 'https://relay.example',
                'YT_PROXY_RELAY_AUTH': 'user:pass'}):
            self.assertEqual(proxy.relay_insecure_credentials(), '')
        with mock.patch.dict(os.environ, {
                'YT_PROXY_RELAY': 'http://127.0.0.1:18443',
                'YT_PROXY_RELAY_AUTH': 'user:pass'}):
            self.assertEqual(proxy.relay_insecure_credentials(), '')
        with mock.patch.dict(os.environ, {'YT_PROXY_RELAY': 'http://relay.example'}):
            self.assertEqual(proxy.relay_insecure_credentials(), '')

    def test_broken_tls_cert_stops_relay(self):
        with mock.patch.object(proxy, 'mitm_enabled', return_value=False), \
             mock.patch.dict(os.environ, {
                 'YT_PROXY_TLS_CERT': '/nonexistent/cert.pem',
                 'YT_PROXY_TLS_KEY': '/nonexistent/key.pem'}):
            self.assertEqual(asyncio.run(proxy.main()), 1)


class CertsGenerationTest(unittest.TestCase):
    """Выпуск локального УЦ: LibreSSL (системный openssl на macOS) игнорирует -subj."""

    def setUp(self):
        self.certs = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.certs, ignore_errors=True)

    def test_openssl_config_sets_cn(self):
        self.assertIn('CN = YT-Proxy-CA', proxy._openssl_config('YT-Proxy-CA'))
        self.assertIn('CN = YT-Proxy\n', proxy._openssl_config())

    def test_generated_leaf_is_issued_by_ca(self):
        with mock.patch.object(proxy, 'CERTS_DIR', self.certs):
            proxy.generate_certs()
            errors, _ = proxy.inspect_certs()

        self.assertEqual(errors, [])
        leaf_subject = proxy._cert_dn(os.path.join(self.certs, 'cert.pem'), '-subject')
        leaf_issuer = proxy._cert_dn(os.path.join(self.certs, 'cert.pem'), '-issuer')
        ca_subject = proxy._cert_dn(os.path.join(self.certs, 'ca.pem'), '-subject')
        self.assertIn('CN=YT-Proxy', leaf_subject)
        self.assertIn('CN=YT-Proxy-CA', leaf_issuer)
        self.assertEqual(ca_subject, leaf_issuer)
        self.assertNotEqual(leaf_subject, leaf_issuer)

    def test_inspect_reports_self_issued_leaf(self):
        subprocess.run([
            'openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes',
            '-keyout', os.path.join(self.certs, 'key.pem'),
            '-out', os.path.join(self.certs, 'cert.pem'),
            '-days', '365', '-subj', '/CN=YT-Proxy',
        ], check=True, capture_output=True)
        with mock.patch.object(proxy, 'CERTS_DIR', self.certs):
            errors, _ = proxy.inspect_certs()
        self.assertTrue(any('самоподписан' in error for error in errors), errors)

    def test_libressl_gets_distinct_ca_name(self):
        """Системный LibreSSL (macOS) берёт CN из конфига и игнорирует -subj."""
        openssl = shutil.which('openssl', path='/usr/bin:/bin')
        if not openssl:
            self.skipTest('системный openssl не найден')
        version = subprocess.run([openssl, 'version'], capture_output=True, text=True).stdout
        if 'LibreSSL' not in version:
            self.skipTest('системный openssl не LibreSSL')
        with mock.patch.object(proxy, 'CERTS_DIR', self.certs), \
             mock.patch.dict(os.environ, {'PATH': '/usr/bin:/bin'}):
            proxy.generate_certs()
            errors, _ = proxy.inspect_certs()
            subject = proxy._cert_dn(os.path.join(self.certs, 'ca.pem'), '-subject')
        self.assertEqual(errors, [])
        self.assertEqual(subject, '/CN=YT-Proxy-CA')


if __name__ == '__main__':
    unittest.main()
