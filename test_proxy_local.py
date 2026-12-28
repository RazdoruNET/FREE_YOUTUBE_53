"""Тесты локальных соединений через прокси."""

from __future__ import annotations

import asyncio
import os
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


class YouTubeFallbackTest(unittest.TestCase):
    """YouTube-хосты должны иметь запасные адреса Google Edge."""

    def setUp(self):
        patcher = mock.patch.object(proxy, '_google_edge_cache', (0.0, []))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_google_edge_ips_collected_from_stable_hosts(self):
        resolved = {
            'www.youtube.com': ['142.251.152.4'],
            'youtube.com': ['142.251.154.4'],
            'www.google.com': ['142.251.151.119'],
            'i.ytimg.com': ['142.251.148.6'],
        }
        with mock.patch.object(proxy, '_system_resolve', side_effect=resolved.get):
            ips = asyncio.run(proxy.google_edge_ips())

        self.assertEqual(
            ips, ['142.251.152.4', '142.251.154.4', '142.251.151.119', '142.251.148.6'])

    def test_youtube_upstream_adds_edge_when_own_ip_is_not_edge(self):
        own = ['173.194.31.104']

        async def fake_resolve(host):
            return own

        with mock.patch.object(proxy, 'resolve_ips', side_effect=fake_resolve), \
             mock.patch.object(proxy, 'google_edge_ips',
                               new=mock.AsyncMock(return_value=['142.251.152.4'])):
            ips = asyncio.run(proxy.youtube_upstream_ips(
                'rr3---sn-ab5l6ny7.googlevideo.com'))

        self.assertEqual(ips, ['173.194.31.104', '142.251.152.4'])

    def test_youtube_upstream_keeps_own_ips_when_already_edge(self):
        own = ['142.251.152.4', '142.251.154.4']

        async def fake_resolve(host):
            return own

        with mock.patch.object(proxy, 'resolve_ips', side_effect=fake_resolve), \
             mock.patch.object(proxy, 'google_edge_ips',
                               new=mock.AsyncMock(return_value=['142.251.152.4'])):
            ips = asyncio.run(proxy.youtube_upstream_ips('www.youtube.com'))

        self.assertEqual(ips, own)


if __name__ == '__main__':
    unittest.main()
