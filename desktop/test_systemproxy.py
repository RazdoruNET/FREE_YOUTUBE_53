"""Тесты macOS-бэкенда системного прокси: исключения и восстановление."""

from __future__ import annotations

import unittest

from desktop.systemproxy import macos


class FakeMacOSProxy(macos.MacOSSystemProxy):
    """Подменяет networksetup состоянием в памяти."""

    def __init__(self):
        self.state = {
            'Wi-Fi': {
                'http': {'Enabled': 'No', 'Server': '', 'Port': '0'},
                'https': {'Enabled': 'No', 'Server': '', 'Port': '0'},
                'pac_url': '',
                'pac_enabled': False,
                'bypass': ['localhost', 'example.org'],
            },
            'USB LAN': {
                'http': {'Enabled': 'No', 'Server': '', 'Port': '0'},
                'https': {'Enabled': 'No', 'Server': '', 'Port': '0'},
                'pac_url': 'http://example.org/proxy.pac',
                'pac_enabled': True,
                'bypass': ['192.168.0.0/16'],
            },
        }

    def services(self):
        return list(self.state)

    def _apply(self, commands):
        for command in commands:
            self._run(*command)

    def _run(self, *args):
        command, service = args[0], args[1]
        config = self.state[service]

        if command in ('-getwebproxy', '-getsecurewebproxy'):
            kind = 'http' if command == '-getwebproxy' else 'https'
            data = config[kind]
            return 'Enabled: {}\nServer: {}\nPort: {}\n'.format(
                data['Enabled'], data['Server'], data['Port'])
        if command == '-getautoproxyurl':
            url = config['pac_url'] or '(null)'
            return 'URL: {}\nEnabled: {}\n'.format(
                url, 'Yes' if config['pac_enabled'] else 'No')
        if command == '-getproxybypassdomains':
            if not config['bypass']:
                return "There aren't any bypass domains set on {}.\n".format(service)
            return '\n'.join(config['bypass']) + '\n'
        if command == '-setproxybypassdomains':
            domains = list(args[2:])
            config['bypass'] = [] if domains == ['Empty'] else domains
            return ''
        if command in ('-setwebproxy', '-setsecurewebproxy'):
            kind = 'http' if command == '-setwebproxy' else 'https'
            config[kind]['Server'] = args[2]
            config[kind]['Port'] = args[3]
            return ''
        if command in ('-setwebproxystate', '-setsecurewebproxystate'):
            kind = 'http' if command == '-setwebproxystate' else 'https'
            config[kind]['Enabled'] = 'Yes' if args[2] == 'on' else 'No'
            return ''
        if command == '-setautoproxystate':
            config['pac_enabled'] = args[2] == 'on'
            return ''
        if command == '-setautoproxyurl':
            config['pac_url'] = args[2]
            return ''
        raise AssertionError('неожиданная команда: {!r}'.format(args))


class LocalBypassTest(unittest.TestCase):
    def test_enable_merges_local_networks_into_bypass(self):
        proxy = FakeMacOSProxy()
        snapshot = proxy.capture()

        proxy.enable('127.0.0.1', 8443)

        wifi = proxy.state['Wi-Fi']['bypass']
        self.assertEqual(wifi[:2], ['localhost', 'example.org'])
        for entry in ('127.0.0.1', '*.local', '192.168.0.0/16', '10.0.0.0/8',
                      '172.16.0.0/12', '169.254.0.0/16'):
            self.assertIn(entry, wifi)
        self.assertEqual(wifi.count('localhost'), 1)

        # Уже присутствующая запись не дублируется.
        usb = proxy.state['USB LAN']['bypass']
        self.assertEqual(usb.count('192.168.0.0/16'), 1)
        self.assertIn('127.0.0.1', usb)

        proxy.restore(snapshot)
        self.assertEqual(proxy.state['Wi-Fi']['bypass'], ['localhost', 'example.org'])
        self.assertEqual(proxy.state['USB LAN']['bypass'], ['192.168.0.0/16'])
        self.assertEqual(proxy.state['Wi-Fi']['http']['Enabled'], 'No')
        self.assertTrue(proxy.state['USB LAN']['pac_enabled'])


if __name__ == '__main__':
    unittest.main()
