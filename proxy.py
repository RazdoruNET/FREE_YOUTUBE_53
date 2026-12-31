"""
YouTube SNI-swap Forward HTTP/HTTPS Proxy for Browsers.
Compatible with Python 3.11 - 3.14+.
Listens on 127.0.0.1:8443, routes through internal TLS on 127.0.0.1:8444.
"""

import asyncio
import base64
import hmac
import ipaddress
import json
import ssl
import os
import re
import logging
import struct
import sys
import socket
import subprocess
import time
import urllib.parse
import urllib.request

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [%(levelname)s] %(message)s',
    stream=sys.stderr,
)
log = logging.getLogger('yt-proxy')

# Каталог сертификатов можно вынести наружу: приложению в трее нужен
# записываемый путь, потому что код внутри .app-бандла менять нельзя.
CERTS_DIR = os.environ.get('YT_PROXY_CERTS_DIR') or os.path.join(
    os.path.dirname(os.path.abspath(__file__)), 'certs'
)
# Адрес и порты можно переопределить: на VPS релей должен слушать 0.0.0.0.
LISTEN_HOST = os.environ.get('YT_PROXY_LISTEN_HOST', '127.0.0.1')
# Внутренний TLS-порт нужен только самому прокси. В контейнере его можно
# оставить на loopback, хотя наружу открыт 0.0.0.0.
INTERNAL_HOST = os.environ.get('YT_PROXY_INTERNAL_HOST', '127.0.0.1')
PROXY_PORT = int(os.environ.get('YT_PROXY_PORT', '8443'))        # Порт для настроек браузера/curl
INTERNAL_TLS_PORT = int(os.environ.get('YT_PROXY_INTERNAL_PORT', '8444')) # Внутренний порт для безопасного хендшейка
UPSTREAM_SNI = 'google.com'
CONNECT_TIMEOUT = 10
# Предел на одну попытку подключения к конкретному адресу: блокированные IP
# просто не отвечают, и ждать полный CONNECT_TIMEOUT на каждом — слишком долго.
CONNECT_ATTEMPT_TIMEOUT = 4
# Сколько раз перебираем список адресов. Блокировка у российских провайдеров
# «дырявая»: часть SYN проходит, часть теряется, поэтому вторая попытка
# заметно повышает шансы.
CONNECT_ROUNDS = 2
# Сколько адресов пробуем одновременно. У Instagram и TikTok их несколько, и
# гонка убирает ожидание таймаута на каждом заблэкхоленном адресе.
CONNECT_RACE_LIMIT = 4

# DNS по HTTPS. Провайдеры подменяют A-записи Instagram на 127.0.0.1 (на живом
# домашнем подключении это воспроизводится), и тогда CONNECT уходит в локальный
# порт вместо Meta. Системный DNS даёт непригодные адреса — переспрашиваем у DoH.
DOH_ENDPOINTS = (
    'https://cloudflare-dns.com/dns-query',
    'https://dns.google/resolve',
)
DOH_TIMEOUT = 6
DNS_CACHE_TTL = 120

# Релей — обычный HTTP-прокси на хосте, которому сервис доступен (например,
# второй сервер за WireGuard). Через него идут только домены из списка ниже,
# поэтому весь остальной трафик релею не доверяется.
RELAY_ENV = 'YT_PROXY_RELAY'
RELAY_DOMAINS_ENV = 'YT_PROXY_RELAY_DOMAINS'
RELAY_AUTH_ENV = 'YT_PROXY_RELAY_AUTH'

# Релей для Gemini API. Google отказывает по региону IP («User location is not
# supported», без ключа — 403 ACCESS_DENIED), а это не DPI: подмена SNI здесь
# бесполезна, запрос должен выйти из поддерживаемой страны. Поэтому домены
# Gemini уходят в отдельный релей, если он задан: страна, где живёт релей для
# Instagram, и страна, которую пускает Gemini, — разные вещи.
GEMINI_RELAY_ENV = 'YT_PROXY_GEMINI_RELAY'
GEMINI_RELAY_AUTH_ENV = 'YT_PROXY_GEMINI_RELAY_AUTH'

# Настройки самого релея (серверная сторона). Если YT_PROXY_AUTH задан,
# CONNECT без верного Proxy-Authorization отклоняется (407). Если задан
# YT_PROXY_CONNECT_ALLOW — прокси открывает туннели только к этим доменам,
# остальное получает 403. Нужно, чтобы выставленный в туннель прокси нельзя
# было использовать как общий выход в интернет.
AUTH_ENV = 'YT_PROXY_AUTH'
CONNECT_ALLOW_ENV = 'YT_PROXY_CONNECT_ALLOW'
NO_MITM_ENV = 'YT_PROXY_NO_MITM'
# Публичный релей: разрешённые порты CONNECT (например, «443»), лимит
# одновременных соединений с одного IP и TLS-сертификат/ключ для входного
# TLS-фронта (nginx пропускает TLS по SNI как есть).
CONNECT_PORTS_ENV = 'YT_PROXY_CONNECT_PORTS'
MAX_CONN_PER_IP_ENV = 'YT_PROXY_MAX_CONN_PER_IP'
# Общий предел одновременных CONNECT на весь прокси: без него публичный релей
# можно положить числом соединений с разных адресов (лимит на IP от этого не
# спасает).
MAX_TOTAL_CONN_ENV = 'YT_PROXY_MAX_CONN'
# Сколько ждём строку запроса и его заголовки: иначе клиент, открывший сокет и
# не приславший ни байта, держит слоты до бесконечности (slowloris).
HEAD_TIMEOUT_ENV = 'YT_PROXY_HEAD_TIMEOUT'
DEFAULT_HEAD_TIMEOUT = 15.0
TLS_CERT_ENV = 'YT_PROXY_TLS_CERT'
TLS_KEY_ENV = 'YT_PROXY_TLS_KEY'
# nginx stream перед релеем шлёт PROXY-строку с настоящим IP клиента: без неё
# лимит соединений считался бы по адресу nginx.
PROXY_PROTOCOL_ENV = 'YT_PROXY_PROXY_PROTOCOL'

# Резервные адреса для доменов, у которых провайдер блэкхолит DNS-ответ, но
# другие адреса того же сервиса открыты (у Meta это обычная картина: 31.13.x
# не проходит, а, например, 157.240.x отвечает). Формат:
#   YT_PROXY_EXTRA_IPS=instagram.com,cdninstagram.com,fbcdn.net=157.240.205.174
EXTRA_IPS_ENV = 'YT_PROXY_EXTRA_IPS'

CA_KEY_FILE = 'ca.key'
CA_CERT_FILE = 'ca.pem'
SERVER_KEY_FILE = 'key.pem'
SERVER_CERT_FILE = 'cert.pem'
CSR_FILE = 'leaf.csr'
OPENSSL_CONF_FILE = 'openssl.cnf'
CERT_VALID_DAYS = 3650
EXPIRY_WARN_SECONDS = 30 * 24 * 60 * 60
OPENSSL_TIMEOUT = 60

class HeaderParser:
    def __init__(self):
        self.reset()

    def reset(self):
        self.headers_done = False
        self.headers = {}
        self.buf = b''

    def feed(self, data: bytes) -> bool:
        self.buf += data
        end = self.buf.find(b'\r\n\r\n')
        if end == -1:
            return False
        header_block = self.buf[:end].decode('latin-1')
        self.buf = self.buf[end+4:]
        lines = header_block.split('\r\n')
        for line in lines:
            if ':' in line:
                k, v = line.split(':', 1)
                self.headers[k.strip().lower()] = v.strip()
        self.headers_done = True
        return True

    @property
    def body(self) -> bytes:
        return self.buf


# Релей для Telegram-доменов: их нативные A-записи (149.154.167.99) ISP
# блэкхолит по IP, поэтому *.telegram.org / t.me / td.ru идут на свой nginx,
# который отдаёт нужный vhost по заголовку Host.
# ВАЖНО: релей принимает только SNI telegram.org / google.com — SNI вида
# web.telegram.org рвёт TLS-хендшейк.
# Адрес релея задаётся только явно:
#   YT_PROXY_TELEGRAM_RELAY=10.0.0.1,10.0.0.2 python3 proxy.py
# Раньше здесь стоял 81.200.113.186, но тот хост давно отдаёт чужой сайт
# (парковку Beget), из-за чего браузер показывал постороннюю страницу вместо
# Telegram. Пустой список = обычное разрешение имён через DoH.
DEFAULT_TELEGRAM_RELAYS = []
TELEGRAM_RELAY_ENV = 'YT_PROXY_TELEGRAM_RELAY'


def telegram_relay_ips() -> list:
    """Список IP релея Telegram из YT_PROXY_TELEGRAM_RELAY (или дефолт)."""
    raw = os.environ.get(TELEGRAM_RELAY_ENV, '')
    ips = [item.strip() for item in raw.replace(';', ',').split(',') if item.strip()]
    return ips or list(DEFAULT_TELEGRAM_RELAYS)

# DC-relay: карта "заблокированный DC IP -> список альтернативных IP того же DC".
# TG-кешка (Desktop) подключается к MTProto по "сырому" IP:443 — у неё нет SNI,
# нет HTTP-заголовков — просто TCP/TLS-туннель. Сервер принимает MTProto-сессию
# с ЛЮБОГО IP данного DC (сессия хранится на стороне DC, а не привязана к IP).
# Поэтому если ISP блэкхолит 194.221.250.50 (DC-2), мы прозрачно рутаим на
# соседний IP того же DC (194.221.250.51) — клиент не заметит разницы.
DC_RELAY = {
    # DC-2 (194.221.250.x)
    '194.221.250.50': ['194.221.250.51', '194.221.250.52'],
}

# Подсети дата-центров Telegram: именно их провайдеры блэкхолят целиком.
TELEGRAM_DC_NETS = [
    '149.154.160.0/20',   # DC1-DC4
    '91.108.56.0/22',     # DC5
    '194.221.250.0/24',   # дополнительные адреса DC из help.getConfig
    '194.221.252.0/24',
    '91.108.4.0/22',      # тестовые DC
]
SCAN_CONCURRENCY = 400
SCAN_CONNECT_TIMEOUT = 1.2

# IPv6-адреса дата-центров Telegram. Их провайдеры обычно не блэкхолят,
# поэтому при наличии IPv6 Telegram Desktop ходит напрямую (CONNECT [v6]:443).
TELEGRAM_DC_V6 = [
    '2001:67c:4e8:f001::a',
    '2001:67c:4e8:f002::a',
    '2001:67c:4e8:f003::a',
    '2001:67c:4e8:f004::a',
    '2001:b28:f23f:f005::a',
]


def relay_candidates(target_host: str, target_port: int) -> list:
    """Возвращает список candidate (ip, port) для попытки соединения.

    Если target_host из DC_RELAY — возвращает альтернативные IP того же DC
    (в порядке списка из DC_RELAY). Иначе — просто один original host.
    """
    host = target_host.lower()
    if host in DC_RELAY:
        # Порт берём из запроса (обычно 443 для MTProto).
        # Альтернативные IP того же DC обслуживают тот же порт.
        return [(ip, target_port) for ip in DC_RELAY[host]]
    return [(target_host, target_port)]


def is_telegram_host(host: str) -> bool:
    host = host.lower()
    return any(host == d or host.endswith('.' + d) for d in TELEGRAM_DOMAINS)


def sni_for_host(host: str) -> str:
    """Возвращает SNI-хост для апстрим-подключения исходя из целевого домена.
    Telegram: nginx выбирает vhost по SNI, поэтому нужно прислать telegram.org.
    YouTube: Google Edge игнорирует SNI и роутит по Host — гуглим google.com.
    Всё остальное (если попадёт в MITM) требует настоящего SNI: фронты вроде
    Meta Edge выбирают сайт именно по нему."""
    if is_telegram_host(host):
        return 'telegram.org'

    if host_in(host, YOUTUBE_DOMAINS):
        return UPSTREAM_SNI

    return host


_dns_cache = {}


def _is_ip_literal(host: str) -> bool:
    try:
        ipaddress.ip_address(host.strip('[]'))
        return True
    except ValueError:
        return False


def _usable_ips(ips: list) -> list:
    """Оставляет адреса, по которым действительно можно идти к чужому сервису."""
    usable = []

    for raw in ips:
        try:
            addr = ipaddress.ip_address(raw)
        except ValueError:
            continue

        # Петля, «некуда» и link-local — это не апстрим, а наша же машина.
        # Отравленная DNS-запись (127.0.0.1) иначе превратила бы прокси
        # в мост к локальным службам.
        if (addr.is_loopback or addr.is_unspecified or addr.is_link_local
                or addr.is_multicast or addr.is_private or addr.is_reserved):
            continue

        if raw not in usable:
            usable.append(raw)

    return usable


def _system_resolve(host: str) -> list:
    try:
        infos = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    except Exception:
        return []

    v4, v6 = [], []

    for family, _, _, _, sockaddr in infos:
        addr = sockaddr[0]
        if addr.startswith('::ffff:'):      # IPv4-mapped IPv6 — это тот же IPv4
            addr = addr[7:]
        bucket = v4 if family == socket.AF_INET or ':' not in addr else v6
        if addr not in bucket:
            bucket.append(addr)

    return v4 + v6


def _doh_query(endpoint: str, host: str, rtype: str) -> list:
    query = urllib.parse.urlencode({'name': host, 'type': rtype})
    request = urllib.request.Request(
        f'{endpoint}?{query}',
        headers={'Accept': 'application/dns-json'},
    )

    with urllib.request.urlopen(request, timeout=DOH_TIMEOUT) as response:
        payload = json.loads(response.read().decode('utf-8'))

    return [
        str(answer.get('data', '')).strip()
        for answer in payload.get('Answer') or []
        if answer.get('type') in (1, 28) and answer.get('data')
    ]


def _doh_resolve(host: str) -> list:
    """Спрашивает A/AAAA у DoH-резолверов, пока один из них не ответит."""
    for endpoint in DOH_ENDPOINTS:
        try:
            ips = _doh_query(endpoint, host, 'A') + _doh_query(endpoint, host, 'AAAA')
        except Exception as exc:
            log.debug(f'DoH {endpoint} не ответил для {host}: {exc!r}')
            continue

        if ips:
            return ips

    return []


def _cache_get(host: str):
    item = _dns_cache.get(host)

    if not item:
        return None

    stamp, ips = item

    if time.time() - stamp > DNS_CACHE_TTL:
        _dns_cache.pop(host, None)
        return None

    return list(ips)


def _cache_put(host: str, ips: list) -> None:
    if len(_dns_cache) > 512:
        _dns_cache.clear()

    _dns_cache[host] = (time.time(), list(ips))


async def resolve_ips(host: str) -> list:
    """Возвращает адреса апстрима в порядке попыток.

    Telegram-домены идут на релей (их собственные A-записи заблэкхолены).
    Остальные разрешаются штатно (IPv4, затем IPv6 — нужен, когда IPv4
    заблэкхолен). Если системный DNS отдал только петлю или пустоту,
    переспрашиваем по HTTPS: так обходится подмена записей Instagram у
    провайдера. YT_PROXY_DOH_FIRST=1 — всегда начинать с DoH.
    """
    if _is_ip_literal(host):
        return _usable_ips([host.strip('[]')])

    # Для целей релея и белого списка системному DNS не верим: провайдер и
    # хостер подменяют ответы (у Beget web.telegram.org временами указывал на
    # старый релей, который теперь отдаёт чужой сайт). Там доверяем только DoH,
    # а если он недоступен — остаётся системный DNS.
    trusted_target = host_in(host, relay_domains()) or host_in(host, connect_allowlist())

    # Старый путь Telegram — SNI-swap на внешний relay-nginx. Он включается
    # только явно (YT_PROXY_TELEGRAM_RELAY): дефолтный хост давно отдаёт чужую
    # страницу, и молчаливая подмена контента хуже честной ошибки.
    legacy_relay = telegram_relay_ips()

    if is_telegram_host(host) and not trusted_target and legacy_relay:
        return legacy_relay

    cached = _cache_get(host)

    if cached is not None:
        return cached

    force_doh = env_flag('YT_PROXY_DOH_FIRST', False)
    extras = _usable_ips(extra_ips(host))
    system = _usable_ips(_system_resolve(host))
    doh = []

    if env_flag('YT_PROXY_DOH', True) and (force_doh or trusted_target or not system):
        doh = _usable_ips(await asyncio.to_thread(_doh_resolve, host))

        if doh:
            log.info(f'🌐 DNS по HTTPS для {host}: {", ".join(doh)}')

    # Allowlist и релей проверяют имя, а не итоговый адрес: подменённый
    # системный DNS иначе увёл бы туннель на произвольный IP. Для них — только
    # DoH; если DoH недоступен, адресов нет (fail closed), а не откат на
    # системный DNS. Для обычных целей оставляем system+doh (разные резолверы
    # Meta дают разные рабочие edge-адреса).
    strict_target = bool(connect_allowlist()) or (
        relay_endpoint() is not None and host_in(host, relay_domains())
    )

    if strict_target:
        resolved = doh

        if not resolved:
            log.warning(
                f'⛔ Нет адресов по DoH для {host}: allowlist не резолвим через '
                f'системный DNS (проверьте сеть и YT_PROXY_DOH)'
            )
    elif force_doh and doh:
        resolved = doh
    else:
        # Instagram и остальное: берём оба ответа. Гоночный CONNECT выберет
        # тот адрес, который действительно отвечает, — разные резолверы Meta
        # возвращают разные edge-адреса, и часть из них заблэкхолена.
        resolved = system + [ip for ip in doh if ip not in system]

    # Резервные адреса идут первыми: они появились не просто так — обычно это
    # единственный доступный edge сервиса, когда DNS-ответ заблэкхолен.
    ips = extras + [ip for ip in resolved if ip not in extras]

    # Пустой ответ не кешируем: иначе временная недоступность DoH залипла бы
    # на весь TTL и релей отказывал бы в разрешённых целях.
    if ips:
        _cache_put(host, ips)

    if extras:
        log.info(f'➕ Резервные адреса {host}: {", ".join(extras)}')

    return ips


def parse_host_port(target: str, default_port: int = 443) -> tuple:
    """Разбирает "host:port" из строки CONNECT, включая "[IPv6]:port"."""
    target = target.strip()
    if target.startswith('['):
        end = target.find(']')
        if end == -1:
            return target.strip('[]'), default_port
        host = target[1:end]
        port_part = target[end + 1:]
        if port_part.startswith(':') and port_part[1:].isdigit():
            return host, int(port_part[1:])
        return host, default_port
    if target.count(':') > 1:          # голый IPv6 без порта
        return target, default_port
    if ':' in target:
        host, _, port_part = target.rpartition(':')
        if port_part.isdigit():
            return host, int(port_part)
        return host, default_port
    return target, default_port


async def pipe(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
    """Связывает два стрима сквозным пайпом."""
    try:
        while True:
            chunk = await reader.read(16384)
            if not chunk:
                break
            writer.write(chunk)
            await writer.drain()
    except Exception:
        pass
    finally:
        writer.close()
YOUTUBE_DOMAINS = [
    'youtube.com',
    'googlevideo.com',
    'ytimg.com',
    'ggpht.com',
    'youtu.be',
    'youtube-nocookie.com',
    'youtubeeducation.com',
    'yt.be',
    'youtube.googleapis.com',
]
# Telegram: основной сайт живёт на том же nginx-хосте td.ru
# (81.200.113.186), SNI DPI резал именно telegram.org.
TELEGRAM_DOMAINS = [
    'telegram.org',
    'td.ru',
    't.me',
    't.gd',
    'tdesktop.com',
    'relay-chat.adw.team',
    'panel.adw.team',
]
# Instagram, Facebook и TikTok: их фронты (Meta Edge, Akamai/TikTok) выбирают
# сайт по SNI и, в отличие от Google Edge, его не игнорируют. Подменить SNI на
# google.com нельзя — такой сайт на этом фронте не обслуживается. Поэтому
# домены идут обычным туннелем, а их настоящие проблемы решаются иначе:
#   • DNS по HTTPS — провайдер подменяет instagram.com/facebook.com на 127.0.0.1;
#   • перебор всех адресов — часть IP Meta заблэкхолена;
#   • релей (YT_PROXY_RELAY) — когда недоступны сами адреса.
INSTAGRAM_DOMAINS = [
    'instagram.com',
    'cdninstagram.com',   # scontent*.cdninstagram.com — фото и видео
    'fbcdn.net',          # CNAME медиа Instagram и Facebook
]
FACEBOOK_DOMAINS = [
    'facebook.com',
    'fb.com',
    'facebook.net',       # статика и служебные поддомены
    'messenger.com',      # веб-мессенджер
    'fbsbx.com',          # www.fbsbx.com — двухшаговая проверка входа
    'arkoselabs.com',     # капча Arkose Labs внутри проверки Facebook
]
TIKTOK_DOMAINS = [
    'tiktok.com',
    'tiktokv.com',        # api*.tiktokv.com — API приложения
    'tiktokcdn.com',      # медиа
    'tiktokcdn-us.com',
    'tiktokv.us',
    'ttwstatic.com',      # статика веб-клиента
    'ibytedtos.com',
    'byteoversea.com',
]
SOCIAL_DOMAINS = INSTAGRAM_DOMAINS + FACEBOOK_DOMAINS + TIKTOK_DOMAINS
# Gemini: Google блокирует по стране IP, поэтому TLS остаётся сквозным (MITM тут
# вреден — клиент должен видеть настоящий сертификат Google), а маршрутизация
# решается релеем в поддерживаемой стране (YT_PROXY_GEMINI_RELAY).
GEMINI_DOMAINS = [
    'generativelanguage.googleapis.com',   # Gemini API и OpenAI-совместимый слой
    'cloudcode-pa.googleapis.com',         # Code Assist — сюда ходит Gemini CLI после входа в Google
    'aiplatform.googleapis.com',           # Vertex AI
    'oauth2.googleapis.com',               # обновление OAuth-токенов CLI
    'accounts.google.com',                 # экран входа в Google
    'www.googleapis.com',                  # discovery-документы и userinfo
    'play.googleapis.com',                 # эксперименты и квоты CLI
    'cloudresourcemanager.googleapis.com', # выбор проекта в CLI
    'iamcredentials.googleapis.com',
    'monitoring.googleapis.com',           # телеметрия Gemini CLI
    # Веб-клиент Gemini и AI Studio в браузере: те же проверки региона по IP.
    'gemini.google.com',
    'aistudio.google.com',
    'alkalimakersuite-pa.clients6.google.com',  # бэкенд чата gemini.google.com
    'waa-pa.clients6.google.com',               # эксперименты веб-клиента
]
MITM_DOMAINS = YOUTUBE_DOMAINS + TELEGRAM_DOMAINS

# Apex-домены CDN, к которым браузер не обращается напрямую (только поддомены):
# их отсутствие в SAN не считается проблемой.
APEX_SAN_EXEMPT = {'ytimg.com', 'ggpht.com'}


def is_mitm_host(host: str) -> bool:
    """Проверяет, относится ли хост к доменам MITM (YouTube/Telegram и т.д.)."""
    host = host.lower()
    for domain in MITM_DOMAINS:
        if host == domain or host.endswith('.' + domain):
            return True
    return False


LOCAL_HOST_SUFFIXES = ('.local', '.localhost', '.lan', '.home.arpa')


def is_local_host(host: str) -> bool:
    """Хост указывает на этот компьютер или локальную сеть."""
    host = host.strip().strip('[]').lower().rstrip('.')
    if not host:
        return False
    if host == 'localhost' or host.endswith(LOCAL_HOST_SUFFIXES):
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        # Односоставные имена (nas, printer) резолвятся только локально.
        return '.' not in host
    return (
        address.is_loopback
        or address.is_private
        or address.is_link_local
        or address.is_unspecified
    )


def is_proxy_self(host: str, port: int) -> bool:
    """Запрос адресован самому прокси (например, проверка порта из расширения)."""
    if port != PROXY_PORT:
        return False
    host = host.strip().strip('[]').lower().rstrip('.')
    if host == 'localhost' or host == LISTEN_HOST.lower().rstrip('.'):
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    return address.is_loopback or address.is_unspecified


def env_flag(name: str, default: bool) -> bool:
    """Флаг из окружения: пусто — default, иначе 0/1, true/false, yes/no, on/off."""
    raw = os.environ.get(name, '').strip().lower()

    if not raw:
        return default

    return raw in ('1', 'true', 'yes', 'on', 'да')


def host_in(host: str, domains) -> bool:
    """Хост совпадает с записью списка: домен/поддомен, IP или IP-подсеть.

    Подсети нужны для сервисов вроде Telegram: клиент ходит не только на
    имена, но и на IP дата-центров, и без CIDR такой CONNECT не попал бы
    в релей.
    """
    host = host.lower().rstrip('.')

    try:
        address = ipaddress.ip_address(host.strip('[]'))
    except ValueError:
        address = None

    for domain in domains:
        if address is not None:
            try:
                if '/' in domain:
                    if address in ipaddress.ip_network(domain, strict=False):
                        return True
                elif address == ipaddress.ip_address(domain):
                    return True
            except ValueError:
                continue

            continue

        # Запись-адрес к имени не применима: пропускаем.
        if _is_ip_literal(domain):
            continue

        if host == domain or host.endswith('.' + domain):
            return True

    return False


RELAY_KINDS = {
    'http': 'http',
    'https': 'https',
    'socks': 'socks5',
    'socks5': 'socks5',
    'socks5h': 'socks5',
}
# Порт по умолчанию: HTTP-прокси у нас слушает 8443, HTTPS-релей — 443,
# SOCKS5 (Tor, ssh -D) — 1080.
RELAY_DEFAULT_PORTS = {'http': 8443, 'https': 443, 'socks5': 1080}


def parse_relay(raw: str) -> tuple:
    """Разбирает адрес релея: `host:port`, `http://host:port`, `socks5://host:port`.

    Возвращает (kind, host, port), где kind — 'http' (CONNECT) или 'socks5'.
    SOCKS5 нужен, когда выход даёт VPN-клиент или Tor, а не HTTP-прокси.
    """
    text = raw.strip()
    kind = 'http'

    if '://' in text:
        scheme, text = text.split('://', 1)
        kind = RELAY_KINDS.get(scheme.strip().lower(), 'http')

    host, port = parse_host_port(text, RELAY_DEFAULT_PORTS[kind])

    return kind, host, port


def relay_spec(env_name: str):
    """(kind, host, port) релея из переменной окружения или None."""
    raw = os.environ.get(env_name, '').strip()

    if not raw:
        return None

    return parse_relay(raw)


def relay_endpoint() -> tuple:
    """Адрес релея (host, port) из YT_PROXY_RELAY или None."""
    spec = relay_spec(RELAY_ENV)

    return (spec[1], spec[2]) if spec else None


def relay_domains() -> list:
    """Домены, которые уходят через общий релей: YT_PROXY_RELAY_DOMAINS или Telegram + соцсети + Gemini."""
    raw = os.environ.get(RELAY_DOMAINS_ENV, '').strip()

    if not raw:
        return list(TELEGRAM_DOMAINS + TELEGRAM_DC_NETS + SOCIAL_DOMAINS + GEMINI_DOMAINS)

    return [item.strip().lower() for item in raw.replace(';', ',').split(',') if item.strip()]


def relay_credentials(env_name: str) -> str:
    """Логин:пароль релея сырым текстом: HTTP-путь кодирует его сам, SOCKS5 передаёт как есть."""
    return os.environ.get(env_name, '').strip()


def relay_insecure_credentials() -> str:
    """Адрес релея, куда пароль ушёл бы открытым HTTP (или пустая строка).

    Пароль релея по `http://` виден любому на пути до узла: для чужих сетей
    допустимы только `https://`, SOCKS5 через туннель или локальный релей.
    """
    pairs = (
        (RELAY_ENV, RELAY_AUTH_ENV),
        (GEMINI_RELAY_ENV, GEMINI_RELAY_AUTH_ENV),
    )

    for endpoint_env, auth_env in pairs:
        spec = relay_spec(endpoint_env)
        if spec is None or not relay_credentials(auth_env):
            continue

        kind, host, port = spec
        if kind == 'http' and not is_local_host(host):
            return f'{host}:{port}'

    return ''


def basic_auth_header(credentials: str) -> str:
    value = base64.b64encode(credentials.encode('utf-8')).decode('ascii')
    return f'Basic {value}'


def is_gemini_host(host: str) -> bool:
    """Хост относится к Gemini / Gemini CLI."""
    return host_in(host, GEMINI_DOMAINS)


def gemini_relay_endpoint() -> tuple:
    """Адрес релея для Gemini из YT_PROXY_GEMINI_RELAY или None."""
    spec = relay_spec(GEMINI_RELAY_ENV)

    return (spec[1], spec[2]) if spec else None


def gemini_relay_credentials() -> str:
    """Пароль релея Gemini: YT_PROXY_GEMINI_RELAY_AUTH, а для того же адреса, что и общий релей, — YT_PROXY_RELAY_AUTH."""
    raw = relay_credentials(GEMINI_RELAY_AUTH_ENV)

    if raw:
        return raw

    if gemini_relay_endpoint() == relay_endpoint():
        return relay_credentials(RELAY_AUTH_ENV)

    return ''


def relay_target(host: str):
    """(kind, host, port, credentials) релея для хоста или None.

    Сначала отдельный релей Gemini, затем общий — но только для доменов из его
    списка. Так трафик Gemini можно вывести в другую страну, не трогая
    маршрутизацию Instagram/Telegram.
    """
    if is_gemini_host(host):
        spec = relay_spec(GEMINI_RELAY_ENV)

        if spec:
            return (*spec, gemini_relay_credentials())

    spec = relay_spec(RELAY_ENV)

    if spec and host_in(host, relay_domains()):
        return (*spec, relay_credentials(RELAY_AUTH_ENV))

    return None


def mitm_enabled() -> bool:
    """MITM можно выключить (YT_PROXY_NO_MITM=1): релею он не нужен вовсе."""
    return not env_flag(NO_MITM_ENV, False)


def connect_authorized(header: str) -> bool:
    """Проверяет Proxy-Authorization, если на этом прокси задан YT_PROXY_AUTH."""
    expected = os.environ.get(AUTH_ENV, '').strip()

    if not expected:
        return True

    return hmac.compare_digest(header.strip(), basic_auth_header(expected))


def connect_allowlist() -> list:
    """Белый список целей CONNECT из YT_PROXY_CONNECT_ALLOW (пусто — не задан)."""
    raw = os.environ.get(CONNECT_ALLOW_ENV, '').strip()

    if not raw:
        return []

    return [item.strip().lower() for item in raw.replace(';', ',').split(',') if item.strip()]


def connect_target_allowed(host: str) -> bool:
    """Можно ли открыть туннель к хосту (пустой белый список — можно везде)."""
    domains = connect_allowlist()

    return not domains or host_in(host, domains)


def connect_ports() -> set:
    """Разрешённые порты CONNECT из YT_PROXY_CONNECT_PORTS (пусто — любые)."""
    raw = os.environ.get(CONNECT_PORTS_ENV, '').strip()

    if not raw:
        return set()

    ports = set()
    for item in raw.replace(';', ',').split(','):
        item = item.strip()
        if item.isdigit():
            ports.add(int(item))

    return ports


def connect_port_allowed(port: int) -> bool:
    """Можно ли туннелировать на этот порт (для публичного релея — только 443)."""
    ports = connect_ports()

    return not ports or port in ports


def max_conn_per_ip() -> int:
    """Лимит одновременных CONNECT с одного IP из YT_PROXY_MAX_CONN_PER_IP (0 — нет)."""
    raw = os.environ.get(MAX_CONN_PER_IP_ENV, '').strip()

    try:
        return max(0, int(raw))
    except ValueError:
        return 0


def max_total_conn() -> int:
    """Общий лимит одновременных CONNECT из YT_PROXY_MAX_CONN (0 — нет)."""
    raw = os.environ.get(MAX_TOTAL_CONN_ENV, '').strip()

    try:
        return max(0, int(raw))
    except ValueError:
        return 0


def head_timeout() -> float:
    """Сколько ждём строку запроса и заголовки (YT_PROXY_HEAD_TIMEOUT)."""
    raw = os.environ.get(HEAD_TIMEOUT_ENV, '').strip()

    try:
        value = float(raw)
    except ValueError:
        return DEFAULT_HEAD_TIMEOUT

    return value if value > 0 else DEFAULT_HEAD_TIMEOUT


_conn_per_ip = {}
_total_conn = 0


def proxy_protocol_enabled() -> bool:
    return env_flag(PROXY_PROTOCOL_ENV, False)


def _proxy_protocol_source(line: bytes) -> str:
    """IP клиента из строки PROXY protocol v1 («PROXY TCP4 ip dst sport dport»)."""
    parts = line.decode('latin-1').strip().split()
    if len(parts) >= 6 and parts[0] == 'PROXY' and parts[1] in ('TCP4', 'TCP6'):
        return parts[2]
    return ''


def _client_ip(writer) -> str:
    try:
        peer = writer.get_extra_info('peername')
        return str(peer[0]) if peer else ''
    except Exception:
        return ''


def extra_ips(host: str) -> list:
    """Резервные адреса для хоста из YT_PROXY_EXTRA_IPS.

    Запись: `domain[,domain]=ip[,ip]`, записи разделяются `;` или переводом строки.
    Нужны, когда DNS отдаёт заблэкхоленный адрес, а соседний адрес сервиса жив:
    так Instagram работает через доступный edge Meta.
    """
    raw = os.environ.get(EXTRA_IPS_ENV, '').strip()

    if not raw:
        return []

    host = host.lower().rstrip('.')
    result = []

    for entry in raw.replace('\n', ';').split(';'):
        entry = entry.strip()

        if not entry or '=' not in entry:
            continue

        domains_part, ips_part = entry.split('=', 1)
        domains = [item.strip().lower() for item in domains_part.split(',') if item.strip()]

        if not host_in(host, domains):
            continue

        for ip in ips_part.replace(' ', '').split(','):
            if ip and ip not in result:
                result.append(ip)

    return result


def relay_tls_context() -> ssl.SSLContext:
    """Контекст для TLS-соединения с релеем (сертификат проверяется)."""
    return ssl.create_default_context()


async def _open_relay_connection(kind: str, host: str, port: int):
    if kind == 'https':
        return await asyncio.wait_for(
            asyncio.open_connection(
                host, port, ssl=relay_tls_context(), server_hostname=host
            ),
            timeout=CONNECT_TIMEOUT,
        )
    return await asyncio.wait_for(
        asyncio.open_connection(host, port), timeout=CONNECT_TIMEOUT
    )


async def open_via_relay(relay: tuple, host: str, port: int, credentials: str = ''):
    """Открывает туннель к цели через релей: HTTP/HTTPS CONNECT или SOCKS5."""
    kind, relay_host, relay_port = relay

    if kind == 'socks5':
        return await open_via_socks5((relay_host, relay_port), host, port, credentials)

    reader, writer = await _open_relay_connection(kind, relay_host, relay_port)

    try:
        lines = [f'CONNECT {host}:{port} HTTP/1.1', f'Host: {host}:{port}']

        if credentials:
            lines.append(f'Proxy-Authorization: {basic_auth_header(credentials)}')

        writer.write(('\r\n'.join(lines) + '\r\n\r\n').encode('latin-1'))
        await writer.drain()

        # Читаем весь блок заголовков: если оставить хвост в буфере, он уйдёт
        # клиенту как начало ответа целевого сайта и сломает поток.
        response = await asyncio.wait_for(reader.readuntil(b'\r\n\r\n'), timeout=CONNECT_TIMEOUT)
        status = response.split(b'\r\n', 1)[0].decode('latin-1')

        if not status.startswith('HTTP/1.') or b' 200' not in response.split(b'\r\n', 1)[0] + b' ':
            raise ConnectionError(f'релей ответил: {status}')

        return reader, writer
    except Exception:
        writer.close()
        raise


async def open_via_socks5(relay: tuple, host: str, port: int, credentials: str = ''):
    """Туннель через SOCKS5: Tor, VPN-клиент, `ssh -D` — любой локальный SOCKS."""
    reader, writer = await asyncio.wait_for(
        asyncio.open_connection(relay[0], relay[1]), timeout=CONNECT_TIMEOUT
    )

    try:
        writer.write(b'\x05\x02\x00\x02' if credentials else b'\x05\x01\x00')
        await writer.drain()

        version, method = await asyncio.wait_for(reader.readexactly(2), timeout=CONNECT_TIMEOUT)

        if version != 5:
            raise ConnectionError('релей ответил не по SOCKS5')

        if method == 2:
            user, _, password = credentials.partition(':')
            user_bytes, password_bytes = user.encode('utf-8'), password.encode('utf-8')
            writer.write(
                b'\x01' + bytes([len(user_bytes)]) + user_bytes
                + bytes([len(password_bytes)]) + password_bytes
            )
            await writer.drain()
            _, status = await asyncio.wait_for(reader.readexactly(2), timeout=CONNECT_TIMEOUT)

            if status != 0:
                raise ConnectionError('SOCKS5: неверный логин или пароль')
        elif method != 0:
            raise ConnectionError(f'SOCKS5: метод авторизации {method} не поддержан')

        try:
            address = ipaddress.ip_address(host)
            atyp = b'\x01' if address.version == 4 else b'\x04'
            raw_address = address.packed
        except ValueError:
            # Имя передаём как есть: резолвит релей, а не мы (важно для Tor).
            name = host.encode('idna')
            atyp = b'\x03'
            raw_address = bytes([len(name)]) + name

        writer.write(b'\x05\x01\x00' + atyp + raw_address + struct.pack('>H', port))
        await writer.drain()

        _, reply, _, bound_type = await asyncio.wait_for(reader.readexactly(4), timeout=CONNECT_TIMEOUT)

        if bound_type == 1:
            await reader.readexactly(4)
        elif bound_type == 4:
            await reader.readexactly(16)
        elif bound_type == 3:
            (length,) = await reader.readexactly(1)
            await reader.readexactly(length)

        await reader.readexactly(2)

        if reply != 0:
            raise ConnectionError(f'SOCKS5: CONNECT отклонён (код {reply})')

        return reader, writer
    except Exception:
        writer.close()
        raise


def _patch_client_hello_version(data: bytes, version: bytes = b'\x03\x05') -> bytes:
    """Подменяет версию первого TLS-record ClientHello.

    ТСПУ дропает рукопожатие к заблокированным адресам googlevideo, если первая
    запись имеет привычную версию 0x0301-0x0304. Google же принимает ClientHello
    с версией 0x0305, а последующие записи остаются стандартными.
    """
    if len(data) < 5 or data[0] != 22:
        return data
    record_len = 5 + int.from_bytes(data[3:5], 'big')
    record = bytearray(data[:record_len])
    record[1:3] = version
    return bytes(record) + data[record_len:]


class PatchedTLSStream:
    """TLS поверх asyncio-потоков с пробитием DPI-блокировки ClientHello."""

    def __init__(self, reader, writer, sslobj, in_bio, out_bio):
        self._reader = reader
        self._writer = writer
        self._sslobj = sslobj
        self._in_bio = in_bio
        self._out_bio = out_bio
        self._first_flush = True

    def _flush(self):
        data = self._out_bio.read()
        if not data:
            return
        if self._first_flush:
            self._first_flush = False
            data = _patch_client_hello_version(data)
        self._writer.write(data)

    async def handshake(self):
        while True:
            try:
                self._sslobj.do_handshake()
                self._flush()
                await self._writer.drain()
                return
            except ssl.SSLWantReadError:
                self._flush()
                await self._writer.drain()
                data = await self._reader.read(65536)
                if not data:
                    raise ConnectionError('TLS: соединение закрыто во время рукопожатия')
                self._in_bio.write(data)
            except ssl.SSLWantWriteError:
                self._flush()
                await self._writer.drain()

    async def read(self, n=-1):
        while True:
            try:
                return self._sslobj.read(n)
            except ssl.SSLWantReadError:
                data = await self._reader.read(65536)
                if not data:
                    return b''
                self._in_bio.write(data)
            except (ssl.SSLZeroReturnError, ssl.SSLEOFError):
                return b''

    def write(self, data):
        view = memoryview(data)
        while view:
            try:
                written = self._sslobj.write(view)
            except ssl.SSLWantWriteError:
                self._flush()
                continue
            self._flush()
            if written == 0:
                break
            view = view[written:]

    async def drain(self):
        await self._writer.drain()

    def close(self):
        try:
            self._writer.close()
        except Exception:
            pass

    async def wait_closed(self):
        try:
            await self._writer.wait_closed()
        except Exception:
            pass


def _dnsname_match(pattern: str, hostname: str) -> bool:
    """Совпадает ли имя из сертификата (возможен `*.example.com`) с хостом."""
    pattern = pattern.lower().rstrip('.')
    hostname = hostname.lower().rstrip('.')

    if not pattern or not hostname:
        return False

    if pattern == hostname:
        return True

    if not pattern.startswith('*.'):
        return False

    suffix = pattern[1:]  # .example.com
    if not hostname.endswith(suffix):
        return False

    label = hostname[:-len(suffix)]
    return bool(label) and '.' not in label


def verify_peer_hostname(tls_obj, hosts) -> None:
    """Проверяет имя в сертификате апстрима по списку допустимых имён.

    Нужна ручная проверка, когда SNI подменён: при SNI=google.com Google
    отдаёт сертификат google.com для youtube/ytimg, но `*.googlevideo.com`
    для медиа-хостов. Цепочка уже проверена контекстом (CERT_REQUIRED), здесь
    только имя — иначе on-path атакующий подменил бы медиа и JS.
    """
    cert = tls_obj.getpeercert()

    if not cert:
        raise ssl.SSLCertVerificationError('апстрим не предъявил сертификат')

    names = [value for kind, value in cert.get('subjectAltName', ()) if kind == 'DNS']

    for host in hosts:
        if host and any(_dnsname_match(pattern, host) for pattern in names):
            return

    raise ssl.SSLCertVerificationError(
        "Hostname mismatch: certificate is not valid for '"
        + "', '".join(host for host in hosts if host) + "'")


async def _open_tls_patched(ip: str, port: int, sni: str, verify_host: str = ''):
    """TLS-соединение с подменённой версией первого record ClientHello."""
    ctx = ssl.create_default_context()
    # Цепочку проверяет контекст; имя — вручную после хендшейка, потому что
    # при подменённом SNI сертификат может быть выписан на исходный хост.
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_REQUIRED
    reader, writer = await asyncio.open_connection(ip, port)
    try:
        in_bio = ssl.MemoryBIO()
        out_bio = ssl.MemoryBIO()
        sslobj = ctx.wrap_bio(in_bio, out_bio, server_hostname=sni)
        stream = PatchedTLSStream(reader, writer, sslobj, in_bio, out_bio)
        await stream.handshake()
        verify_peer_hostname(sslobj, (verify_host, sni))
        return stream, stream
    except BaseException:
        writer.close()
        raise


async def _race_connect(candidates: list, ssl_ctx=None, server_hostname=None,
                        patch_client_hello=False, verify_host=''):
    """Пробует адреса одновременно: побеждает первый, кто ответил.

    Часть SYN провайдер просто теряет, поэтому последовательный перебор
    упирался в таймаут на каждом заблэкхоленном адресе. Гонка убирает эту
    задержку: успевает тот адрес, где пакет всё-таки прошёл.

    С ssl_ctx соединение поднимает TLS сразу — так гонка работает и для
    MITM-апстрима (SNI-Swap), где нужен ещё и рукопожатый TLS.
    """
    def connect(ip, port):
        if ssl_ctx is not None and patch_client_hello:
            return _open_tls_patched(ip, port, server_hostname, verify_host)
        return asyncio.open_connection(
            ip, port, ssl=ssl_ctx, server_hostname=server_hostname
        )

    tasks = {
        asyncio.create_task(
            asyncio.wait_for(connect(ip, port), timeout=CONNECT_ATTEMPT_TIMEOUT)
        ): (ip, port)
        for ip, port in candidates[:CONNECT_RACE_LIMIT]
    }
    pending = set(tasks)

    try:
        while pending:
            done, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)

            for task in done:
                if task.cancelled():
                    continue

                error = task.exception()

                if error is None:
                    reader, writer = task.result()

                    # Одновременно могли успеть несколько адресов — лишние
                    # соединения закрываем, чтобы не копить сокеты.
                    for other in done:
                        if other is not task and not other.cancelled() and other.exception() is None:
                            try:
                                other.result()[1].close()
                            except Exception:
                                pass

                    for rest in pending:
                        rest.cancel()
                    await asyncio.gather(*pending, return_exceptions=True)

                    return reader, writer

                ip, port = tasks[task]
                log.warning(f'⚠️ Апстрим {ip}:{port} недоступен: {error!r}')

        return None
    finally:
        for task in tasks:
            if not task.done():
                task.cancel()


async def open_direct(host: str, port: int):
    """Открывает TCP к цели, перебирая адреса и повторяя заход при обрыве."""
    if host.lower() in DC_RELAY:
        candidates = relay_candidates(host, port)
    else:
        candidates = [(ip, port) for ip in await resolve_ips(host)]

    if not candidates:
        raise ConnectionError(f'нет допустимых адресов для {host}:{port}')

    for round_no in range(1, CONNECT_ROUNDS + 1):
        connection = await _race_connect(candidates)

        if connection is not None:
            if len(candidates) > 1 or round_no > 1:
                log.info(f'✅ Соединение установлено: {host} (круг {round_no})')
            return connection

        if round_no < CONNECT_ROUNDS:
            # Со второго круга начинаем с другого адреса: тот, что только что
            # не ответил, повторять бессмысленно.
            if len(candidates) > 1:
                candidates = candidates[1:] + candidates[:1]

            # Пауза между кругами: блокировка «дырявая», повтор часто проходит.
            await asyncio.sleep(0.5)

    raise ConnectionError(f'все адреса {host}:{port} недоступны')


async def open_tunnel(host: str, port: int):
    """Туннель к цели: через релей, если он настроен для этого домена, иначе напрямую."""
    target = relay_target(host)

    if target is not None:
        kind, relay_host, relay_port, credentials = target
        try:
            log.info(f'🛰️ Через релей {relay_host}:{relay_port} ({kind}): {host}:{port}')
            return await open_via_relay((kind, relay_host, relay_port), host, port, credentials)
        except Exception as exc:
            log.warning(f'⚠️ Релей не открыл {host}:{port}: {exc!r}')
            log.info('↩️ Пробуем напрямую')

    return await open_direct(host, port)


async def _open_local(host: str, port: int):
    """Прямое соединение с локальным хостом без DoH, релея и MITM."""
    return await asyncio.wait_for(
        asyncio.open_connection(host, port), timeout=CONNECT_TIMEOUT)


async def handle_http_request(initial_line: bytes, reader: asyncio.StreamReader,
                              writer: asyncio.StreamWriter):
    """Пробрасывает обычный HTTP-запрос (без CONNECT) напрямую в цель.

    Браузер шлёт так все http://-адреса, в том числе локальные. Расшифровывать
    и гонять их через релей нечего: запрос передаётся как есть.
    """
    upstream_writer = None
    try:
        line = initial_line.decode('latin-1').strip()
        parts = line.split()
        if len(parts) < 3:
            writer.write(b"HTTP/1.1 400 Bad Request\r\nContent-Length: 0\r\n\r\n")
            await writer.drain()
            return
        method, target, version = parts[0], parts[1], parts[2]

        headers = []
        host_header = ''
        proxy_auth = ''
        while True:
            header_line = await asyncio.wait_for(
                reader.readuntil(b'\r\n'), timeout=head_timeout())
            if header_line == b'\r\n':
                break
            name, _, value = header_line.decode('latin-1').partition(':')
            lower = name.strip().lower()
            if lower == 'proxy-authorization':
                proxy_auth = value.strip()
                continue
            if lower in ('proxy-connection', 'connection'):
                continue
            if lower == 'host':
                host_header = value.strip()
            headers.append(header_line)

        parsed = urllib.parse.urlsplit(target)
        if parsed.scheme or parsed.netloc:
            if parsed.scheme.lower() != 'http' or not parsed.hostname:
                writer.write(b"HTTP/1.1 400 Bad Request\r\nContent-Length: 0\r\n\r\n")
                await writer.drain()
                return
            host = parsed.hostname
            try:
                port = parsed.port or 80
            except ValueError:
                writer.write(b"HTTP/1.1 400 Bad Request\r\nContent-Length: 0\r\n\r\n")
                await writer.drain()
                return
            path = urllib.parse.urlunsplit(('', '', parsed.path or '/', parsed.query, ''))
        else:
            if not host_header:
                writer.write(b"HTTP/1.1 400 Bad Request\r\nContent-Length: 0\r\n\r\n")
                await writer.drain()
                return
            host, port = parse_host_port(host_header, default_port=80)
            path = target if target.startswith('/') else '/' + target

        if not connect_authorized(proxy_auth):
            log.warning(f"🔒 HTTP без верного пароля: {host}:{port}")
            writer.write(
                b"HTTP/1.1 407 Proxy Authentication Required\r\n"
                b'Proxy-Authenticate: Basic realm="yt-proxy"\r\n'
                b"Content-Length: 0\r\n\r\n"
            )
            await writer.drain()
            return

        if not connect_target_allowed(host):
            log.warning(f"🚫 HTTP в обход белого списка: {host}:{port}")
            writer.write(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n")
            await writer.drain()
            return

        if not connect_port_allowed(port):
            log.warning(f"🚫 HTTP на запрещённый порт: {host}:{port}")
            writer.write(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n")
            await writer.drain()
            return

        if is_proxy_self(host, port):
            # Иначе прокси соединился бы сам с собой и зациклил запрос.
            body = b'Free YouTube 53 proxy is running\n'
            writer.write(
                b"HTTP/1.1 200 OK\r\nContent-Type: text/plain; charset=utf-8\r\n"
                b"Content-Length: " + str(len(body)).encode() + b"\r\n"
                b"Connection: close\r\n\r\n" + body
            )
            await writer.drain()
            return

        try:
            if is_local_host(host):
                upstream_reader, upstream_writer = await _open_local(host, port)
            else:
                upstream_reader, upstream_writer = await open_direct(host, port)
        except Exception as exc:
            log.error(f"❌ HTTP {host}:{port}: {exc}")
            writer.write(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\n\r\n")
            await writer.drain()
            return

        head = [f'{method} {path} {version}\r\n'.encode('latin-1')]
        if not host_header:
            formatted_host = f'[{host}]:{port}' if ':' in host else f'{host}:{port}'
            head.append(f'Host: {formatted_host}\r\n'.encode('latin-1'))
        head.extend(headers)
        head.append(b'Connection: close\r\n\r\n')
        upstream_writer.write(b''.join(head))
        await upstream_writer.drain()

        await asyncio.gather(
            pipe(reader, upstream_writer),
            pipe(upstream_reader, writer),
            return_exceptions=True,
        )
    except Exception as exc:
        log.debug(f"HTTP handler error: {exc}")
    finally:
        if upstream_writer is not None:
            try:
                upstream_writer.close()
            except Exception:
                pass
        writer.close()


async def handle_connect_request(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
    """Принимает CONNECT от браузера. Если запрос идет к YouTube, перенаправляет поток на внутренний TLS лисенер (MITM). Иначе идет напрямую к хосту."""
    global _total_conn
    peer_ip = _client_ip(writer)
    counted = False
    total_counted = False

    try:
        timeout = head_timeout()
        initial_line = await asyncio.wait_for(
            reader.readuntil(b'\r\n'), timeout=timeout)
        if proxy_protocol_enabled() and initial_line.startswith(b'PROXY '):
            source = _proxy_protocol_source(initial_line)
            if source:
                peer_ip = source
            initial_line = await asyncio.wait_for(
                reader.readuntil(b'\r\n'), timeout=timeout)

        limit = max_conn_per_ip()
        if limit and peer_ip:
            current = _conn_per_ip.get(peer_ip, 0)
            if current >= limit:
                log.warning(f"⛔ Лимит соединений с {peer_ip}: {limit}")
                writer.write(b"HTTP/1.1 429 Too Many Requests\r\nContent-Length: 0\r\n\r\n")
                await writer.drain()
                writer.close()
                return
            _conn_per_ip[peer_ip] = current + 1
            counted = True

        total_limit = max_total_conn()
        if total_limit and _total_conn >= total_limit:
            log.warning(f"⛔ Общий лимит соединений: {total_limit}")
            writer.write(b"HTTP/1.1 429 Too Many Requests\r\nContent-Length: 0\r\n\r\n")
            await writer.drain()
            writer.close()
            return
        _total_conn += 1
        total_counted = True

        line = initial_line.decode('latin-1').strip()
        
        if not line.startswith('CONNECT'):
            await handle_http_request(initial_line, reader, writer)
            return

        parts = line.split()
        if len(parts) < 2:
            writer.write(b"HTTP/1.1 400 Bad Request\r\n\r\n")
            await writer.drain()
            return

        target_host, target_port = parse_host_port(parts[1])

        # Вычитываем заголовки CONNECT: нужен Proxy-Authorization для релея.
        proxy_auth = ''
        while True:
            header_line = await asyncio.wait_for(
                reader.readuntil(b'\r\n'), timeout=timeout)
            if header_line == b'\r\n':
                break
            name, _, value = header_line.decode('latin-1').partition(':')
            if name.strip().lower() == 'proxy-authorization':
                proxy_auth = value.strip()

        if not connect_authorized(proxy_auth):
            log.warning(f"🔒 CONNECT без верного пароля: {target_host}:{target_port}")
            writer.write(
                b"HTTP/1.1 407 Proxy Authentication Required\r\n"
                b'Proxy-Authenticate: Basic realm="yt-proxy"\r\n'
                b"Content-Length: 0\r\n\r\n"
            )
            await writer.drain()
            return

        if not connect_target_allowed(target_host):
            log.warning(f"🚫 CONNECT в обход белого списка: {target_host}:{target_port}")
            writer.write(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n")
            await writer.drain()
            return

        if not connect_port_allowed(target_port):
            log.warning(f"🚫 CONNECT на запрещённый порт: {target_host}:{target_port}")
            writer.write(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n")
            await writer.drain()
            return

        # Локальные адреса обслуживаем напрямую: ни MITM, ни релей им не нужны.
        local = is_local_host(target_host)

        # Домен, отданный релею, не перехватываем: SNI-swap нужен был для
        # обхода DPI по пути клиента, а релей ставит соединение со своей сети,
        # где имена резолвятся нормально. Перехват здесь только сломал бы TLS.
        relayed = not local and relay_target(target_host) is not None
        is_mitm = (
            not local and mitm_enabled() and is_mitm_host(target_host) and not relayed
        )

        if is_mitm:
            log.info(f"🎯 Направление трафика на MITM (внутренний TLS): {target_host}:{target_port}")
            try:
                upstream_reader, upstream_writer = await asyncio.open_connection(INTERNAL_HOST, INTERNAL_TLS_PORT)
            except Exception as e:
                log.error(f"❌ Не удалось связаться с внутренним TLS сервером: {e}")
                writer.write(b"HTTP/1.1 502 Bad Gateway\r\n\r\n")
                await writer.drain()
                return
        else:
            if local:
                log.info(f"🏠 Локальный туннель напрямую: {target_host}:{target_port}")
            else:
                log.info(f"🟢 Туннель (без MITM): {target_host}:{target_port}")
            try:
                if local:
                    upstream_reader, upstream_writer = await _open_local(target_host, target_port)
                else:
                    upstream_reader, upstream_writer = await open_tunnel(target_host, target_port)
            except Exception as e:
                if not local and mitm_enabled() and is_mitm_host(target_host):
                    log.warning(
                        f"⚠️ Туннель не поднял {target_host}:{target_port}: {e}; пробуем MITM")
                    try:
                        upstream_reader, upstream_writer = await asyncio.open_connection(
                            INTERNAL_HOST, INTERNAL_TLS_PORT)
                    except Exception as exc:
                        log.error(f"❌ Не удалось связаться с внутренним TLS сервером: {exc}")
                        writer.write(b"HTTP/1.1 502 Bad Gateway\r\n\r\n")
                        await writer.drain()
                        return
                else:
                    log.error(f"❌ {target_host}:{target_port}: {e}")
                    writer.write(b"HTTP/1.1 502 Bad Gateway\r\n\r\n")
                    await writer.drain()
                    return

        # Сообщаем браузеру, что туннель построен
        writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
        await writer.drain()

        # Запускаем мост между браузером и апстримом (или внутренним TLS)
        await asyncio.gather(
            pipe(reader, upstream_writer),
            pipe(upstream_reader, writer),
            return_exceptions=True
        )

    except Exception as e:
        log.debug(f"Connect handler error: {e}")
    finally:
        if total_counted:
            _total_conn = max(0, _total_conn - 1)
        if counted:
            left = _conn_per_ip.get(peer_ip, 1) - 1
            if left > 0:
                _conn_per_ip[peer_ip] = left
            else:
                _conn_per_ip.pop(peer_ip, None)
        writer.close()


async def handle_tls_client(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
    """Принимает уже расшифрованный поток данных, делает SNI-swap к Google Edge."""
    buffer = b''
    request_line = None
    parser = HeaderParser()

    try:
        while True:
            chunk = await reader.read(4096)
            if not chunk:
                return
            buffer += chunk
            if b'\r\n\r\n' in buffer:
                header_part, body_part = buffer.split(b'\r\n\r\n', 1)
                lines = header_part.split(b'\r\n')
                if lines:
                    request_line = lines[0].decode('latin-1')
                parser.feed(buffer)
                break

        if not request_line or not parser.headers_done:
            writer.close()
            return

        parts = request_line.split(' ')
        if len(parts) < 2:
            writer.close()
            return
        method, path = parts[0], parts[1]

        raw_host = parser.headers.get('host', 'unknown')
        clean_host, _ = parse_host_port(raw_host)
        sni = sni_for_host(clean_host)

        # Подключаемся к апстриму с корректным SNI для vhost-подбора nginx
        ctx = ssl.create_default_context()
        # Имя сверяем с SNI (google.com/telegram.org/исходный хост): одной
        # проверки цепочки мало — иначе годится любой валидный сертификат и
        # on-path атакующий подменит медиа и JS.
        ctx.check_hostname = True
        ctx.verify_mode = ssl.CERT_REQUIRED

        upstream_reader = upstream_writer = None
        last_error = None
        ips = await resolve_ips(clean_host)
        candidates = [(ip, 443) for ip in ips]
        patch_client_hello = host_in(clean_host, YOUTUBE_DOMAINS)
        for round_no in range(1, CONNECT_ROUNDS + 1):
            log.info(
                f'🔀 SNI-Swap Tunnel: {clean_host} -> '
                f'{", ".join(ip for ip, _ in candidates[:CONNECT_RACE_LIMIT])} (SNI={sni})'
            )
            try:
                raced = await _race_connect(
                    candidates, ctx, sni, patch_client_hello=patch_client_hello,
                    verify_host=clean_host)
                if raced is None:
                    raise ConnectionError('все адреса недоступны')
                upstream_reader, upstream_writer = raced
            except Exception as exc:
                last_error = exc
                upstream_reader = upstream_writer = None
            if upstream_writer is not None:
                break
            if round_no < CONNECT_ROUNDS and len(candidates) > 1:
                candidates = candidates[1:] + candidates[:1]
                await asyncio.sleep(0.5)
        if upstream_writer is None:
            log.error(f"❌ Ошибка соединения с апстримом (handle_tls_client): {last_error!r}")
            writer.close()
            return
    except Exception as e:
        log.error(f"❌ Ошибка соединения с апстримом (handle_tls_client): {e!r}")
        writer.close()
        return

    # Пересобираем запрос
    req = f'{method} {path} HTTP/1.1\r\n'
    for k, v in parser.headers.items():
        if k.lower() == 'host':
            req += f'Host: {raw_host}\r\n'
        elif k.lower() in ('proxy-connection', 'proxy-authorization', 'connection'):
            continue
        else:
            req += f'{k}: {v}\r\n'
    req += 'Connection: close\r\n\r\n'

    try:
        upstream_writer.write(req.encode('latin-1'))
        if parser.body:
            upstream_writer.write(parser.body)
        await upstream_writer.drain()

        # Транслируем данные туда-обратно между Google и браузером
        await asyncio.gather(
            pipe(upstream_reader, writer),
            pipe(reader, upstream_writer),
            return_exceptions=True
        )
    except Exception as e:
        log.debug(f"Data transfer tunnel closed: {e}")
    finally:
        upstream_writer.close()


class CertError(RuntimeError):
    """Ошибка генерации/проверки локальных сертификатов."""


def cert_path(name: str) -> str:
    return os.path.join(CERTS_DIR, name)


def san_names() -> list:
    """SAN для сертификата прокси: каждый домен MITM + wildcard на поддомены."""
    names = []
    for domain in MITM_DOMAINS:
        for name in (domain, '*.' + domain):
            if name not in names:
                names.append(name)
    return names


def _openssl_config(cn: str = 'YT-Proxy') -> str:
    alt_names = '\n'.join(
        f'DNS.{i} = {name}' for i, name in enumerate(san_names(), 1)
    )
    # LibreSSL (системный /usr/bin/openssl на macOS) игнорирует -subj, если в
    # конфиге заданы prompt = no и [dn] — CN берётся только отсюда.
    return f"""\
[ req ]
distinguished_name = dn
prompt             = no

[ dn ]
CN = {cn}

[ v3_req ]
basicConstraints = critical, CA:FALSE
keyUsage         = critical, digitalSignature, keyEncipherment
extendedKeyUsage = serverAuth
subjectAltName   = @alt_names

[ alt_names ]
{alt_names}

[ v3_ca ]
basicConstraints     = critical, CA:TRUE
keyUsage             = critical, keyCertSign, cRLSign
subjectKeyIdentifier = hash
"""


def _openssl(args: list, check: bool = True) -> subprocess.CompletedProcess:
    try:
        res = subprocess.run(
            ['openssl', *args],
            capture_output=True,
            text=True,
            timeout=OPENSSL_TIMEOUT,
        )
    except FileNotFoundError:
        raise CertError("openssl не найден в PATH — установите OpenSSL и повторите запуск")
    except subprocess.TimeoutExpired:
        raise CertError(f"openssl не ответил за {OPENSSL_TIMEOUT} с")
    if check and res.returncode != 0:
        details = (res.stderr or res.stdout or '').strip().splitlines()
        reason = details[-1] if details else 'неизвестная ошибка'
        raise CertError(f"openssl {args[0]}: {reason}")
    return res


def _openssl_text(args: list) -> str:
    return _openssl(args).stdout


def _cert_not_after(cert_file: str) -> str:
    raw = _openssl_text(['x509', '-in', cert_file, '-noout', '-enddate']).strip()
    return raw.split('=', 1)[1] if '=' in raw else raw


def _cert_dn(cert_file: str, flag: str) -> str:
    """DN сертификата (subject/issuer) в каноническом виде — LibreSSL добавляет пробелы."""
    raw = _openssl_text(['x509', '-in', cert_file, '-noout', flag]).strip()
    value = raw.split('=', 1)[1] if '=' in raw else raw
    return ''.join(value.split())


def _cert_sans(cert_file: str) -> list:
    text = _openssl_text(['x509', '-in', cert_file, '-noout', '-text'])
    marker = 'Subject Alternative Name'
    start = text.find(marker)
    if start == -1:
        return []
    block = text[start + len(marker):]
    end = block.find('X509v3')
    if end != -1:
        block = block[:end]
    return re.findall(r'DNS:([^,\s]+)', block)


def _san_covered(name: str, sans: list) -> bool:
    if name in sans:
        return True
    parts = name.split('.')
    return any('*.' + '.'.join(parts[i:]) in sans for i in range(1, len(parts)))


def generate_certs() -> None:
    """Создаёт локальный CA и листовой сертификат со всеми SAN доменов MITM."""
    os.makedirs(CERTS_DIR, exist_ok=True)
    conf_file = cert_path(OPENSSL_CONF_FILE)

    def write_config(cn: str) -> None:
        with open(conf_file, 'w', encoding='utf-8') as fh:
            fh.write(_openssl_config(cn))

    ca_key, ca_cert = cert_path(CA_KEY_FILE), cert_path(CA_CERT_FILE)
    srv_key = cert_path(SERVER_KEY_FILE)
    srv_csr, srv_cert = cert_path(CSR_FILE), cert_path(SERVER_CERT_FILE)
    days = str(CERT_VALID_DAYS)

    log.info("🔐 Генерация локального УЦ (certs/ca.pem)...")
    write_config('YT-Proxy-CA')
    _openssl(['genrsa', '-out', ca_key, '2048'])
    _openssl([
        'req', '-x509', '-new', '-key', ca_key, '-sha256', '-days', days,
        '-out', ca_cert, '-subj', '/CN=YT-Proxy-CA',
        '-config', conf_file, '-extensions', 'v3_ca',
    ])

    log.info("🔐 Генерация сертификата прокси (certs/cert.pem)...")
    write_config('YT-Proxy')
    _openssl([
        'req', '-new', '-nodes', '-newkey', 'rsa:2048',
        '-keyout', srv_key, '-out', srv_csr, '-subj', '/CN=YT-Proxy',
        '-config', conf_file,
    ])
    _openssl([
        'x509', '-req', '-in', srv_csr, '-CA', ca_cert, '-CAkey', ca_key,
        '-CAcreateserial', '-sha256', '-days', days, '-out', srv_cert,
        '-extfile', conf_file, '-extensions', 'v3_req',
    ])

    for path in (ca_key, srv_key):
        os.chmod(path, 0o600)
    log.info(f"✅ Сертификаты созданы в {CERTS_DIR}")


def inspect_certs() -> tuple:
    """Проверяет сертификаты. Возвращает (ошибки, предупреждения)."""
    errors, warnings = [], []
    srv_cert, srv_key = cert_path(SERVER_CERT_FILE), cert_path(SERVER_KEY_FILE)
    ca_cert, ca_key = cert_path(CA_CERT_FILE), cert_path(CA_KEY_FILE)

    for path in (srv_cert, srv_key):
        if not os.path.exists(path):
            errors.append(f"нет файла {os.path.basename(path)}")
    if errors:
        return errors, warnings

    try:
        if _openssl(['x509', '-in', srv_cert, '-noout', '-checkend', '0'], check=False).returncode != 0:
            errors.append("срок действия cert.pem истёк")
        elif _openssl(
            ['x509', '-in', srv_cert, '-noout', '-checkend', str(EXPIRY_WARN_SECONDS)],
            check=False,
        ).returncode != 0:
            warnings.append(f"cert.pem истекает {_cert_not_after(srv_cert)}")

        cert_pub = _openssl_text(['x509', '-in', srv_cert, '-noout', '-pubkey']).strip()
        key_pub = _openssl_text(['rsa', '-in', srv_key, '-pubout']).strip()
        if cert_pub != key_pub:
            errors.append("key.pem не соответствует cert.pem")

        sans = _cert_sans(srv_cert)
        missing = [
            name for name in san_names()
            if name not in APEX_SAN_EXEMPT and not _san_covered(name, sans)
        ]
        if missing:
            shown = ', '.join(missing[:5]) + (' ...' if len(missing) > 5 else '')
            warnings.append(f"в cert.pem нет SAN: {shown} (пересоздайте: --regen-certs)")

        subject = _cert_dn(srv_cert, '-subject')
        issuer = _cert_dn(srv_cert, '-issuer')
        if subject and subject == issuer:
            errors.append(
                "cert.pem самоподписан (subject совпадает с issuer) — "
                "macOS не строит цепочку, пересоздайте: --regen-certs"
            )
        elif os.path.exists(ca_cert):
            ca_subject = _cert_dn(ca_cert, '-subject')
            if ca_subject and issuer != ca_subject:
                errors.append("cert.pem выпущен не этим ca.pem — пересоздайте: --regen-certs")
    except CertError as exc:
        errors.append(str(exc))
        return errors, warnings

    if not (os.path.exists(ca_cert) and os.path.exists(ca_key)):
        warnings.append("нет ca.pem/ca.key — сертификат нельзя продлить без перевыпуска")

    return errors, warnings


def ensure_certs(force: bool = False) -> None:
    """Проверяет сертификаты и создаёт их, если файлов нет или они невалидны."""
    if not force:
        errors, warnings = inspect_certs()
        for warning in warnings:
            log.warning(f"⚠️ Сертификаты: {warning}")
        if not errors:
            log.info(
                f"🔐 Сертификаты в порядке, действуют до {_cert_not_after(cert_path(SERVER_CERT_FILE))}"
            )
            return
        log.warning("⚠️ Проблемы с сертификатами: " + '; '.join(errors))
    else:
        log.info("🔐 Принудительный перевыпуск сертификатов (--regen-certs)")

    generate_certs()
    errors, warnings = inspect_certs()
    for warning in warnings:
        log.warning(f"⚠️ Сертификаты: {warning}")
    if errors:
        raise CertError("сертификаты не прошли проверку после генерации: " + '; '.join(errors))


async def main():
    tls_server = None

    if mitm_enabled():
        try:
            ensure_certs()
        except CertError as exc:
            log.critical(f"❌ {exc}")
            return 1

        cert_file = cert_path(SERVER_CERT_FILE)
        key_file = cert_path(SERVER_KEY_FILE)

        # 1. Настраиваем официальный стабильный TLS контекст для внутреннего порта
        ssl_ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
        ssl_ctx.load_cert_chain(certfile=cert_file, keyfile=key_file)
        ssl_ctx.set_alpn_protocols(['http/1.1'])

        # 2. Запускаем внутренний TLS сервер
        tls_server = await asyncio.start_server(
            handle_tls_client, INTERNAL_HOST, INTERNAL_TLS_PORT, ssl=ssl_ctx
        )

    # 3. Входной TLS для публичного релея (nginx пропускает TLS по SNI как есть)
    server_tls = None
    tls_cert = os.environ.get(TLS_CERT_ENV, '').strip()
    tls_key = os.environ.get(TLS_KEY_ENV, '').strip()
    if tls_cert or tls_key:
        if not (tls_cert and tls_key):
            log.critical(f"❌ Нужны обе переменные: {TLS_CERT_ENV} и {TLS_KEY_ENV}")
            return 1
        try:
            server_tls = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
            server_tls.load_cert_chain(certfile=tls_cert, keyfile=tls_key)
        except Exception as exc:
            log.critical(f"❌ Не удалось загрузить сертификат релея: {exc}")
            return 1

    # 4. Запускаем внешний CONNECT прокси сервер
    proxy_server = await asyncio.start_server(
        handle_connect_request, LISTEN_HOST, PROXY_PORT, ssl=server_tls
    )

    insecure = relay_insecure_credentials()
    if insecure:
        log.warning(
            f"⚠️ Пароль релея уходит открытым HTTP до {insecure}: "
            f"используйте https:// или туннель — пароль видит любой на пути"
        )

    log.info(f"🚀 Прокси успешно запущен!")
    log.info(f"   -> Внешний порт для браузера: {LISTEN_HOST}:{PROXY_PORT}")
    if server_tls is not None:
        log.info("   -> Входной TLS включён (релей за nginx stream)")

    if tls_server is None:
        log.info("   -> MITM выключен (YT_PROXY_NO_MITM=1): только CONNECT-туннели")
        async with proxy_server:
            await proxy_server.serve_forever()
        return 0

    log.info(f"   -> Внутренний TLS обработчик: {INTERNAL_HOST}:{INTERNAL_TLS_PORT}")

    async with tls_server, proxy_server:
        await asyncio.gather(
            tls_server.serve_forever(),
            proxy_server.serve_forever()
        )

    return 0


def probe_tcp(host: str, port: int, timeout: float = 3.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


async def _scan_open(hosts: list, open_ips: list) -> None:
    sem = asyncio.Semaphore(SCAN_CONCURRENCY)

    async def probe(ip):
        async with sem:
            try:
                _, writer = await asyncio.wait_for(
                    asyncio.open_connection(ip, 443), timeout=SCAN_CONNECT_TIMEOUT
                )
                writer.close()
                open_ips.append(ip)
            except Exception:
                pass

    await asyncio.gather(*(probe(ip) for ip in hosts))


async def _is_mtproto(ip: str, timeout: float = 3.0) -> bool:
    """Проверяет, отвечает ли адрес как MTProto-DC (resPQ на req_pq_multi)."""
    try:
        reader, writer = await asyncio.wait_for(asyncio.open_connection(ip, 443), timeout=timeout)
    except Exception:
        return False
    try:
        body = struct.pack('<I', 0xbe7e8ef1) + os.urandom(16)
        msg_id = int(time.time() * (2 ** 32)) & ~3
        writer.write(b'\x00' * 8 + struct.pack('<Q', msg_id) + struct.pack('<I', len(body)) + body)
        await writer.drain()
        data = await asyncio.wait_for(reader.read(32), timeout=timeout)
        return len(data) >= 24 and struct.unpack('<I', data[20:24])[0] == 0x05162463
    except Exception:
        return False
    finally:
        writer.close()


async def _serves_telegram_web(ip: str, timeout: float = 4.0) -> bool:
    """Проверяет, отдаёт ли адрес веб-клиент web.telegram.org."""
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(ip, 443, ssl=ctx, server_hostname='telegram.org'), timeout=timeout
        )
    except Exception:
        return False
    try:
        writer.write(
            b'GET /k/ HTTP/1.1\r\nHost: web.telegram.org\r\n'
            b'User-Agent: yt-proxy\r\nConnection: close\r\n\r\n'
        )
        await writer.drain()
        head = await asyncio.wait_for(reader.readuntil(b'\r\n'), timeout=timeout)
        return head.startswith(b'HTTP/1.1 200')
    except Exception:
        return False
    finally:
        writer.close()


def cli_scan_telegram() -> int:
    """`--scan-telegram`: ищет хоть один незаблокированный адрес DC Telegram."""
    hosts = [str(ip) for net in TELEGRAM_DC_NETS for ip in ipaddress.ip_network(net).hosts()]
    log.info(f"Сканирую {len(hosts)} адресов подсетей DC Telegram, порт 443...")
    open_ips = []
    started = time.time()
    asyncio.run(_scan_open(hosts, open_ips))
    log.info(f"Открыто {len(open_ips)} из {len(hosts)} (за {time.time() - started:.1f} с)")

    if not open_ips:
        log.error("❌ Ни один адрес DC Telegram не отвечает — провайдер блэкхолит")
        log.error("   подсети 149.154.160.0/20, 91.108.56.0/22 и 194.221.25x.0/24 целиком.")
        log.info("💡 Пробить это можно только промежуточным узлом (релей/VPN) или IPv6:"
                 " IPv6-адреса DC обычно не блокируются, прокси их уже умеет.")
        return 1

    mtproto = [ip for ip in open_ips if asyncio.run(_is_mtproto(ip))]
    web = [ip for ip in open_ips if asyncio.run(_serves_telegram_web(ip))]

    if mtproto:
        log.info("✅ MTProto-DC доступны: " + ', '.join(mtproto))
    if web:
        log.info("✅ Отдают web.telegram.org: " + ', '.join(web))
        log.info(f"💡 Пропишите релей: {TELEGRAM_RELAY_ENV}={','.join(web)} python3 proxy.py")
    if not web:
        log.warning("⚠️ Открытые адреса не отдают web.telegram.org — для веб-клиента нужен релей или IPv6")
    return 0 if web else 1


def cli_check_telegram() -> int:
    """`--check-telegram`: проверяет доступность релея и DC Telegram."""
    ok = True
    relays = telegram_relay_ips()
    log.info(f"Релей Telegram ({TELEGRAM_RELAY_ENV}): {', '.join(relays)}")
    for ip in relays:
        if probe_tcp(ip, 443):
            log.info(f"✅ релей {ip}:443 доступен")
        else:
            ok = False
            log.error(f"❌ релей {ip}:443 недоступен — Telegram-домены работать не будут")
    for ip in sorted(DC_RELAY):
        if probe_tcp(ip, 443):
            log.info(f"✅ DC {ip}:443 доступен")
        else:
            log.warning(f"⚠️ DC {ip}:443 заблэкхолен — нужен рабочий IP того же DC")

    reachable_v6 = [ip for ip in TELEGRAM_DC_V6 if probe_tcp(ip, 443, timeout=2.0)]
    if reachable_v6:
        log.info("✅ Telegram DC по IPv6 доступны: " + ', '.join(reachable_v6))
        ok = True
    else:
        log.warning(
            "⚠️ Telegram DC по IPv6 недоступны — включите IPv6 у провайдера/на роутере, "
            "это самый надёжный путь без своего сервера"
        )

    if not ok:
        log.info(f"💡 Альтернатива — доступный релей: {TELEGRAM_RELAY_ENV}=ip1,ip2 python3 proxy.py")
    return 0 if ok else 1


SOCIAL_CHECKS = {
    'instagram': (
        ('www.instagram.com', '/'),
        ('scontent.cdninstagram.com', '/'),
    ),
    'facebook': (
        ('www.facebook.com', '/'),
        ('www.fbsbx.com', '/'),
    ),
    'tiktok': (
        ('www.tiktok.com', '/'),
    ),
}


async def _probe_https(host: str, path: str = '/') -> list:
    """Пробует HTTPS к каждому адресу хоста. Возвращает (адрес, успех, ответ)."""
    results = []
    ctx = ssl.create_default_context()

    for ip in await resolve_ips(host):
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(ip, 443, ssl=ctx, server_hostname=host),
                timeout=CONNECT_ATTEMPT_TIMEOUT,
            )
        except Exception as exc:
            results.append((ip, False, f'нет TLS: {exc!r}'))
            continue

        try:
            writer.write((
                f'GET {path} HTTP/1.1\r\nHost: {host}\r\n'
                'User-Agent: yt-proxy-check\r\nAccept: */*\r\nConnection: close\r\n\r\n'
            ).encode('latin-1'))
            await writer.drain()
            head = await asyncio.wait_for(reader.readuntil(b'\r\n'), timeout=CONNECT_ATTEMPT_TIMEOUT)
            status = head.decode('latin-1').strip()
            parts = status.split(' ')
            ok = (
                len(parts) > 1
                and parts[0].startswith('HTTP/1.')
                and parts[1][:1] in ('2', '3')
            )
            results.append((ip, ok, status))
        except Exception as exc:
            results.append((ip, False, f'нет HTTP-ответа: {exc!r}'))
        finally:
            writer.close()

    return results


def cli_check_social(name: str) -> int:
    """`--check-instagram` / `--check-facebook` / `--check-tiktok`: DNS, TLS и ответ сервиса по каждому адресу."""
    relay = relay_endpoint()
    log.info(
        f"Проверка {name}: DoH="
        f"{'вкл' if env_flag('YT_PROXY_DOH', True) else 'выкл'}, "
        f"релей={relay[0] + ':' + str(relay[1]) if relay else 'нет'}"
    )

    ok = False

    for host, path in SOCIAL_CHECKS[name]:
        log.info(f"-- {host}")

        for ip, address_ok, detail in asyncio.run(_probe_https(host, path)):
            log.info(f"   {ip}: {'✅' if address_ok else '❌'} {detail}")
            ok = ok or address_ok

    if not ok:
        log.error(f"❌ {name}: ни один адрес не ответил по HTTPS")
        log.info(
            "💡 DNS отдаёт 127.0.0.1 — значит, провайдер подменяет записи; "
            f"DoH включён по умолчанию. IP не отвечают — нужен релей: {RELAY_ENV}=host:port"
        )
        return 1

    log.info(f"✅ {name}: рабочий адрес найден")
    return 0


def _gemini_verdict(status: int, body: str) -> str:
    """Классифицирует ответ Gemini API: ok / geo / key / nokey / other.

    Регион проверяется только у авторизованного запроса, поэтому вердикт даёт
    лишь запрос с валидным ключом. Без ключа Google отвечает одинаково и из
    поддерживаемой страны, и из заблокированной («Permission denied on the
    service»), — это отказ анонимному клиенту, а не вердикт по региону.
    """
    text = (body or '').lower()

    if 'location is not supported' in text:
        return 'geo'

    if 200 <= status < 300:
        return 'ok'

    if 'api key' in text or 'api_key_invalid' in text:
        return 'key'

    if 'permission denied on the service' in text:
        return 'nokey'

    return 'other'


GEMINI_VERDICT_TEXT = {
    'ok': '✅ регион поддерживается',
    'geo': '❌ отказ по региону: запрос должен выходить из поддерживаемой страны',
    'key': '⚠️ ключ не принят',
    'nokey': '• Google не пускает без ключа — о регионе это ничего не говорит',
    'other': '❓ неожиданный ответ',
}


def _gemini_exchange(sock, host: str, path: str, key: str) -> tuple:
    """GET к Gemini через уже открытый TLS-сокет: (код ответа, начало тела)."""
    lines = [
        f'GET {path} HTTP/1.1',
        f'Host: {host}',
        'Accept: application/json',
        'User-Agent: yt-proxy-check',
        'Connection: close',
    ]

    if key:
        lines.append(f'x-goog-api-key: {key}')

    sock.sendall(('\r\n'.join(lines) + '\r\n\r\n').encode('latin-1'))

    raw = b''

    while len(raw) < 65536:
        chunk = sock.recv(65536)

        if not chunk:
            break

        raw += chunk

    head, _, body = raw.partition(b'\r\n\r\n')
    status_line = head.split(b'\r\n', 1)[0].decode('latin-1')

    try:
        status = int(status_line.split(' ')[1])
    except (IndexError, ValueError):
        status = 0

    return status, body.decode('utf-8', errors='replace')


def _gemini_probe_direct(ips: list, host: str, path: str, key: str) -> tuple:
    """Пробует HTTPS напрямую по каждому адресу: (адрес, код, тело)."""
    last_error = None

    for ip in ips:
        sock = None
        try:
            sock = socket.create_connection((ip, 443), timeout=CONNECT_ATTEMPT_TIMEOUT)
        except OSError as exc:
            last_error = exc
            continue

        try:
            with ssl.create_default_context().wrap_socket(sock, server_hostname=host) as tls:
                return ip, *_gemini_exchange(tls, host, path, key)
        except Exception as exc:
            last_error = exc
        finally:
            sock.close()

    raise ConnectionError(f'нет TLS ни к одному адресу {host}: {last_error!r}')


def _recv_exact(sock, size: int) -> bytes:
    """Дочитывает ровно size байт из блокирующего сокета."""
    data = b''

    while len(data) < size:
        chunk = sock.recv(size - len(data))

        if not chunk:
            raise ConnectionError('релей закрыл соединение')

        data += chunk

    return data


def _socks5_connect(sock, host: str, port: int, credentials: str) -> None:
    """SOCKS5-рукопожатие на блокирующем сокете — для диагностики."""
    sock.sendall(b'\x05\x02\x00\x02' if credentials else b'\x05\x01\x00')
    version, method = _recv_exact(sock, 2)

    if version != 5:
        raise ConnectionError('релей ответил не по SOCKS5')

    if method == 2:
        user, _, password = credentials.partition(':')
        user_bytes, password_bytes = user.encode('utf-8'), password.encode('utf-8')
        sock.sendall(
            b'\x01' + bytes([len(user_bytes)]) + user_bytes
            + bytes([len(password_bytes)]) + password_bytes
        )

        if _recv_exact(sock, 2)[1] != 0:
            raise ConnectionError('SOCKS5: неверный логин или пароль')
    elif method != 0:
        raise ConnectionError(f'SOCKS5: метод авторизации {method} не поддержан')

    try:
        address = ipaddress.ip_address(host)
        atyp = b'\x01' if address.version == 4 else b'\x04'
        raw_address = address.packed
    except ValueError:
        name = host.encode('idna')
        atyp = b'\x03'
        raw_address = bytes([len(name)]) + name

    sock.sendall(b'\x05\x01\x00' + atyp + raw_address + struct.pack('>H', port))
    _, reply, _, bound_type = _recv_exact(sock, 4)

    if bound_type == 1:
        _recv_exact(sock, 4)
    elif bound_type == 4:
        _recv_exact(sock, 16)
    elif bound_type == 3:
        _recv_exact(sock, _recv_exact(sock, 1)[0])

    _recv_exact(sock, 2)

    if reply != 0:
        raise ConnectionError(f'SOCKS5: CONNECT отклонён (код {reply})')


def _gemini_probe_relay(relay: tuple, credentials: str, host: str, path: str, key: str) -> tuple:
    """То же, но через релей (HTTP/HTTPS CONNECT или SOCKS5), затем TLS и запрос."""
    kind, relay_host, relay_port = relay
    if kind == 'https':
        raise ConnectionError('HTTPS-релей проверяется командой --check-relay')
    sock = socket.create_connection((relay_host, relay_port), timeout=CONNECT_TIMEOUT)

    try:
        if kind == 'socks5':
            _socks5_connect(sock, host, 443, credentials)
        else:
            lines = [f'CONNECT {host}:443 HTTP/1.1', f'Host: {host}:443']

            if credentials:
                lines.append(f'Proxy-Authorization: {basic_auth_header(credentials)}')

            sock.sendall(('\r\n'.join(lines) + '\r\n\r\n').encode('latin-1'))
            head = b''

            while b'\r\n\r\n' not in head:
                chunk = sock.recv(4096)

                if not chunk:
                    raise ConnectionError('релей закрыл соединение')

                head += chunk

            status_line = head.split(b'\r\n', 1)[0].decode('latin-1')

            if b' 200' not in status_line.encode('latin-1'):
                raise ConnectionError(f'релей ответил: {status_line}')

        with ssl.create_default_context().wrap_socket(sock, server_hostname=host) as tls:
            return relay_host, *_gemini_exchange(tls, host, path, key)
    finally:
        sock.close()


def cli_check_gemini() -> int:
    """`--check-gemini`: пускает ли Gemini текущая сеть и релей YT_PROXY_GEMINI_RELAY."""
    host = 'generativelanguage.googleapis.com'
    path = '/v1beta/models'
    key = os.environ.get('GEMINI_API_KEY', '').strip()
    target = relay_target(host)

    log.info(
        f"Проверка Gemini API: ключ={'есть' if key else 'нет — вердикт будет приблизительным'}, "
        f"релей={f'{target[0]} {target[1]}:{target[2]}' if target else 'нет'}"
    )

    results = []

    log.info(f'-- напрямую ({host})')
    try:
        address, status, body = _gemini_probe_direct(
            asyncio.run(resolve_ips(host)), host, path, key
        )
        verdict = _gemini_verdict(status, body)
        log.info(f'   {address}: HTTP {status} — {GEMINI_VERDICT_TEXT[verdict]}')
        results.append(verdict)
    except Exception as exc:
        log.error(f'   нет соединения: {exc!r}')

    if target:
        kind, relay_host, relay_port, credentials = target
        log.info(f'-- через релей ({kind} {relay_host}:{relay_port})')
        try:
            address, status, body = _gemini_probe_relay(
                (kind, relay_host, relay_port), credentials, host, path, key
            )
            verdict = _gemini_verdict(status, body)
            log.info(f'   {address}: HTTP {status} — {GEMINI_VERDICT_TEXT[verdict]}')
            results.append(verdict)
        except Exception as exc:
            log.error(f'   релей не сработал: {exc!r}')

    if 'ok' in results:
        log.info('✅ Gemini API доступен: регион поддерживается')
        return 0

    if 'geo' in results:
        log.error('❌ Gemini отвечает отказом по региону — подмена SNI тут не поможет')
        log.info(
            '💡 Нужен выход из поддерживаемой страны: '
            f'{GEMINI_RELAY_ENV}=host:port (HTTP-прокси на VPS за границей) '
            'или бесплатный Cloudflare Worker, см. раздел Gemini в README'
        )
        return 1

    if 'key' in results:
        log.error('❌ Google не принял ключ: вердикт по региону без валидного ключа невозможен')
        log.info('💡 Задайте рабочий ключ: GEMINI_API_KEY=AIza... python3 proxy.py --check-gemini')
        return 1

    if 'nokey' in results:
        log.error('❌ Без ключа регион не проверить: Google отказывает анонимным запросам одинаково везде')
        log.info('💡 Задайте ключ: GEMINI_API_KEY=AIza... python3 proxy.py --check-gemini')
        return 1

    log.error('❌ Gemini API недоступен: ни напрямую, ни через релей проверка не прошла')
    log.info(f'💡 Задайте релей: {GEMINI_RELAY_ENV}=host:port, при пароле — {GEMINI_RELAY_AUTH_ENV}=user:pass')
    return 1


async def _check_relay_connection(relay: tuple, credentials: str,
                                 target: str = 'web.telegram.org',
                                 target_port: int = 443):
    reader, writer = await open_via_relay(relay, target, target_port, credentials)
    writer.close()
    return reader


def cli_check_relay(args: list) -> int:
    """`--check-relay URL [--relay-auth user:pass]`: проверяет релей CONNECT-запросом."""
    raw = ''
    auth = os.environ.get(RELAY_AUTH_ENV, '').strip()
    i = 0
    while i < len(args):
        item = args[i]
        if item == '--check-relay' and i + 1 < len(args):
            raw = args[i + 1]
            i += 2
            continue
        if item == '--relay-auth' and i + 1 < len(args):
            auth = args[i + 1]
            i += 2
            continue
        if not raw and item and not item.startswith('-'):
            raw = item
        i += 1

    if not raw:
        log.error('❌ Укажите адрес релея: python3 proxy.py --check-relay https://relay.dedbox.pro')
        return 1

    kind, host, port = parse_relay(raw)

    if auth and kind == 'http' and not is_local_host(host):
        log.warning(
            '⚠️ Пароль релея уходит открытым HTTP: используйте https:// или туннель'
        )

    log.info(f'Проверка релея ({kind} {host}:{port})...')
    try:
        asyncio.run(_check_relay_connection((kind, host, port), auth))
    except Exception as exc:
        log.error(f'❌ Релей недоступен: {exc}')
        return 1
    log.info('✅ Релей открывает туннель (CONNECT web.telegram.org:443 → 200)')
    return 0


def cli_check_certs() -> int:
    """`--check-certs`: только проверка сертификатов, без запуска прокси."""
    errors, warnings = inspect_certs()
    for warning in warnings:
        log.warning(f"⚠️ Сертификаты: {warning}")
    if errors:
        for error in errors:
            log.error(f"❌ {error}")
        return 1
    log.info(f"✅ Сертификаты в порядке, действуют до {_cert_not_after(cert_path(SERVER_CERT_FILE))}")
    return 0


def cli(argv=None) -> int:
    """Точка входа CLI. Возвращает код выхода; используется и приложением в трее."""
    args = list(sys.argv[1:] if argv is None else argv)
    if '--check-certs' in args:
        return cli_check_certs()
    if '--check-telegram' in args:
        return cli_check_telegram()
    if '--check-instagram' in args:
        return cli_check_social('instagram')
    if '--check-facebook' in args:
        return cli_check_social('facebook')
    if '--check-tiktok' in args:
        return cli_check_social('tiktok')
    if '--check-gemini' in args:
        return cli_check_gemini()
    if '--check-relay' in args:
        return cli_check_relay(args)
    if '--scan-telegram' in args:
        return cli_scan_telegram()
    if '--regen-certs' in args:
        try:
            ensure_certs(force=True)
        except CertError as exc:
            log.critical(f"❌ {exc}")
            return 1
        return 0

    try:
        exit_code = asyncio.run(main())
    except KeyboardInterrupt:
        log.info("Прокси остановлен.")
        exit_code = 0
    return exit_code or 0


if __name__ == '__main__':
    sys.exit(cli())
