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


class YoutubeMediaRelayTest(unittest.TestCase):
    """Видео-хосты YouTube должны уходить в релей, чтобы обойти блокировку IP."""

    def setUp(self):
        env = {k: v for k, v in os.environ.items()
               if not k.startswith('YT_PROXY_')}
        patcher = mock.patch.dict(os.environ, env, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_media_hosts_detected(self):
        for host in ('rr8---sn-gvnuxaxjvh-axq6.googlevideo.com',
                     'rr1---sn-aj5goc-5x.c.youtube.com',
                     'googlevideo.com'):
            self.assertTrue(proxy.is_youtube_media_host(host), host)
        for host in ('www.youtube.com', 'i.ytimg.com', 'example.org'):
            self.assertFalse(proxy.is_youtube_media_host(host), host)

    def test_relay_target_routes_media_even_if_not_in_domain_list(self):
        with mock.patch.dict(os.environ, {
                'YT_PROXY_RELAY': '127.0.0.1:18443',
                'YT_PROXY_RELAY_DOMAINS': 'instagram.com'}):
            target = proxy.relay_target('rr8---sn-x.googlevideo.com')

        self.assertEqual(target, ('http', '127.0.0.1', 18443, ''))

    def test_relay_target_skips_media_without_relay(self):
        self.assertIsNone(proxy.relay_target('rr8---sn-x.googlevideo.com'))

    def test_relay_target_does_not_relay_site_by_default(self):
        with mock.patch.dict(os.environ, {
                'YT_PROXY_RELAY': '127.0.0.1:18443',
                'YT_PROXY_RELAY_DOMAINS': 'instagram.com'}):
            self.assertIsNone(proxy.relay_target('www.youtube.com'))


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


if __name__ == '__main__':
    unittest.main()
