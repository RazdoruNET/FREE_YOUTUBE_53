Вот видео подтверждение работоспособности... наслаждайтесь. https://www.youtube.com/watch?v=FQREHZC-gNk

# Знаешь почему это так просто?

80% бюджета осело еще до того как дошло до исполнителей на их руках осело еще 15-18% по итогу нужно было что то делать.
DPI? Ебанулся какой нахуй DPI это килотонны бабала на железо... знаешь скока щас стоит нужно для такой системы железо?
А бабаки выделяли и делать что-то надо... 

забанить айпи нельзя гугл ляжет. 
Забанить днс тоже смысла нет.

А давай пакастить отслеживать SNI и если они идут к youtube ломать рукопожатие... дешево и сердито...

Хуй там изи обойти... где бабки зина?

------------------------------

Завтра дополню обработчиком маршрутов что бы он не ломал трафик на других сайтах.
А пока вот вам рабочий болд наслаждайся:

## SNI-Swap Forward Proxy (YouTube + Telegram + Instagram/Facebook/TikTok + Gemini API)
Высокопроизводительный асинхронный Forward-прокси на Python для обхода глубокого анализа пакетов (DPI) и ограничений доступа к YouTube и Telegram методом SNI-Swap (подмены заголовка Server Name Indication на google.com). Instagram, Facebook и TikTok прокси тоже обслуживает, но без подмены SNI — для них включены DNS по HTTPS, перебор адресов и необязательный релей (см. раздел ниже). Gemini API — отдельная история: Google отказывает по стране IP, поэтому там нужен релей в поддерживаемой стране (раздел «Gemini API и Gemini CLI»).

------------------------------

## 🛠 Принцип работы (Архитектура)
Прокси-сервер выступает в роли посредника (MitmProxy) между вашим браузером и удалёнными серверами (Google Edge для YouTube, Telegram Edge для telegram.org). Весь процесс обхода ограничений разделен на 4 ключевых этапа:

[Браузер] --- (1) HTTP CONNECT ---> [Прокси (8443)] ---> (2) OK 200 Established
[Браузер] <===(3) TLS Handshake ===> [Внутренний TLS (8444)]
[Браузер] --- (4) Расшифрованный HTTP Запрос (Host: youtube.com) ---> [Внутренний TLS (8444)]
                                                                                      | (5) SNI-SWAP
                                                                                      v
                                                                             [Google Edge Server]
                                                                             (SNI: google.com)
                                                                             (Host: youtube.com)


   1. Перехват соединения (HTTP CONNECT): Браузер, настроенный на работу с прокси, отправляет на порт 8443 текстовую команду CONNECT youtube.com:443 HTTP/1.1. Прокси мгновенно отвечает кодом 200 Connection Established, создавая сквозной туннель.
   2. Безопасный хендшейк на Python 3.14+: Вместо нестабильного низкоуровневого апгрейда сокета на одном порту, поток данных прозрачно перенаправляется на внутренний TLS-порт 8444. Здесь поднимается полноценный TLS-сервер, который терминирует (принимает на себя) шифрование браузера с использованием доверенного самоподписанного SSL-сертификата.
   3. Фильтрация ALPN протоколов: На этапе рукопожатия прокси принудительно сообщает браузеру о поддержке исключительно HTTP/1.1. Это заставляет браузер отказаться от мультиплексирования HTTP/2 в рамках одной сессии, что позволяет прокси легко читать, разбирать и модифицировать заголовки каждого индивидуального запроса.
   4. Магия SNI-Swap: Прокси извлекает из дешифрованного запроса оригинальный заголовок Host (например, googlevideo.com или web.telegram.org), определяет IP апстрима (для Telegram-доменов — адрес релея из YT_PROXY_TELEGRAM_RELAY) и открывает новое TLS-соединение к целевому серверу.
   * Главная хитрость: В параметрах этого исходящего TLS-соединения принудительно выставляется server_hostname = 'google.com'. ТСП/DPI провайдера видит легитимный запрос к разрешенному сервису Google и пропускает трафик. Сервера Google Edge полностью игнорируют SNI и маршрутизируют запрос по заголовку Host (youtube.com → youtube, googlevideo.com → видео). Видео отдают edge-хосты `googlevideo.com` и `*.c.youtube.com`, к IP которых провайдер (ТСПУ) дропает TLS-рукопожатие: первая запись ClientHello с обычной версией `0x0301`–`0x0304` до сервера не доходит. Прокси для YouTube-доменов отправляет первый record ClientHello с версией `0x0305` — ТСПУ его пропускает, Google принимает, а последующие записи идут как обычно. Трафик остаётся прямым, релей и VPN для видео не нужны. Для Telegram аналогично, но нужен свой релей: нативные A-записи telegram.org (149.154.167.99) блэкхолятся провайдером по IP, поэтому все Telegram-домены уходят на nginx-релей, который отдаёт нужный vhost по Host и принимает SNI=telegram.org. Адрес релея задаётся только явно — переменной окружения YT_PROXY_TELEGRAM_RELAY=ip1,ip2 (проверка доступности — python3 proxy.py --check-telegram). Без неё Telegram разрешается обычным путём: встроенного адреса по умолчанию больше нет, потому что прежний хост отдавал постороннюю страницу вместо Telegram.
   
------------------------------

## 🚀 Инструкция по развертыванию на любой ОС## 1. Требования к системе

* Python версии 3.11, 3.12, 3.13 или 3.14+.
* OpenSSL установленный в системе (используется скриптом для автоматической генерации ключей шифрования при первом старте).

## 2. Установка и запуск скрипта

   1. Клонируйте репозиторий или перенесите код скрипта proxy.py на целевую машину.
   2. Создайте виртуальное окружение и запустите прокси:
   
   python3 -m venv .venv
   source .venv/bin/activate  # Для Linux/macOS# .venv\Scripts\activate   # Для Windows (PowerShell)
   
   python3 proxy.py
   
   3. При первом запуске скрипт автоматически создаст директорию certs/, локальный УЦ и SSL-сертификат со всеми необходимыми альтернативными именами субъектов (SAN), собранными из списков доменов, которые прокси расшифровывает: youtube.com, googlevideo.com, ytimg.com, ggpht.com, youtu.be, youtube-nocookie.com, youtubeeducation.com, yt.be, youtube.googleapis.com, telegram.org, td.ru, t.me, t.gd, tdesktop.com, relay-chat.adw.team, panel.adw.team (каждый домен + wildcard на поддомены).

   Сертификаты проверяются при каждом старте: наличие файлов, срок действия и соответствие key.pem ↔ cert.pem. Битые или отсутствующие файлы пересоздаются автоматически. Отдельные команды:

   python3 proxy.py --check-certs     # только проверка сертификатов, без запуска
   python3 proxy.py --regen-certs     # принудительный перевыпуск (нужно заново импортировать cert.pem!)
   python3 proxy.py --check-telegram  # проверить доступность релея и DC Telegram
   python3 proxy.py --check-gemini    # пускает ли Gemini текущая сеть и релей
   python3 proxy.py --scan-telegram   # найти хоть один незаблокированный адрес DC Telegram

   Директория certs/ добавлена в .gitignore: приватные ключи не попадают в репозиторий.

## 2a. Запуск в Docker

Прокси можно поднять контейнером — удобно на сервере, в NAS или чтобы не ставить Python.

    docker compose up -d --build     # соберёт образ и запустит прокси
    docker compose logs -f           # журнал
    docker compose down              # остановить

Прокси слушает `127.0.0.1:8443` на хосте (порт опубликован только на loopback — из локальной сети прокси недоступен). Сертификаты создаются при первом старте и лежат в томе `proxy-certs`. Чтобы браузер доверял вскрытому TLS, импортируйте корневой ЦС из тома:

    docker compose cp proxy:/data/certs/ca.pem ./ca.pem
    # затем импортируйте ca.pem по инструкции из раздела 3

Без compose:

    docker build -t free-youtube-53-proxy .
    docker run -d --name free-youtube-53 -p 127.0.0.1:8443:8443 \
        -v fyt-certs:/data free-youtube-53-proxy

Переменные окружения (см. `docker-compose.yml`):

| Переменная | Назначение |
| --- | --- |
| `YT_PROXY_AUTH` | логин и пароль прокси, если он смотрит в сеть (`user:password`) |
| `YT_PROXY_TELEGRAM_RELAY` | IP релея Telegram, если DC недоступны напрямую |
| `YT_PROXY_NO_MITM=1` | отключить вскрытие TLS, оставить только туннели |
| `YT_PROXY_INTERNAL_HOST` | адрес внутреннего TLS-порта; в контейнере `127.0.0.1` |

Важно: `YT_PROXY_INTERNAL_PORT` (8444) в контейнере слушает только loopback и наружу не публикуется — в него ходит лишь сам прокси. Расширение при этом указывает на `127.0.0.1:8443`, то есть на опубликованный порт.

## 3. Настройка доверия сертификату (Критически важный этап)
Чтобы избежать системных ошибок защиты (NET::ERR_CERT_AUTHORITY_INVALID и HSTS), операционная система должна доверять сгенерированному локальному файлу certs/cert.pem.
##  Инструкция для macOS:

   1. Откройте приложение Связка ключей (Keychain Access).
   2. Перейдите в раздел Система -> Сертификаты.
   3. Перетащите туда файл certs/cert.pem.
   4. Кликните по нему дважды, откройте вкладку Доверие (Trust) и в поле «При использовании этого сертификата» выберите Всегда доверять (Always Trust).

## 🐧 Инструкция для Linux (Ubuntu/Debian):

sudo cp certs/cert.pem /usr/local/share/ca-certificates/yt-proxy.crt
sudo update-ca-certificates

## 🪟 Инструкция для Windows:

   1. Нажмите Win + R, введите certlm.msc (Сертификаты локального компьютера).
   2. Перейдите в папки Доверенные корневые центры сертификации -> Сертификаты.
   3. Нажмите правой кнопкой мыши -> Все задачи -> Импорт.
   4. Укажите путь к файлу certs/cert.pem и завершите импорт, согласившись с предупреждением безопасности.

------------------------------
## 🌐 Интеграция с браузером## Вариант А: Готовое расширение (Chrome, Яндекс Браузер, Firefox)
Расширение из `browser-extension/` само направляет через прокси только нужные домены, остальное пускает напрямую — SwitchyOmega и ручные правила не нужны. Готовые сборки уже лежат в `browser-extension/dist/`; пересобрать после правок в `src/`:

    cd browser-extension
    npm run build

На выходе три архива и три распакованные папки в `browser-extension/dist/`:

   * `free-youtube-53-chrome-1.1.0.zip` — Chrome/Chromium/Edge: `chrome://extensions` → «Режим разработчика» → «Загрузить распакованное расширение» → папка `dist/chrome`;
   * `free-youtube-53-yandex-1.1.0.zip` — Яндекс Браузер: `browser://extensions` → «Режим разработчика» → «Загрузить распакованное расширение» → папка `dist/yandex`;
   * `free-youtube-53-firefox-1.1.0.zip` — Firefox 140+: `about:debugging#/runtime/this-firefox` → «Загрузить временное дополнение…» → `dist/firefox/manifest.json` (временное живёт до перезапуска; для постоянной установки подпишите архив на addons.mozilla.org).

Включение в попапе поднимает и сам `proxy.py`, выключение — останавливает его. Расширению браузер запрещает запускать процессы, поэтому рядом нужно приложение Free YouTube 53: одно на macOS, Windows и Linux, без Python и без скриптов в терминале.

## Приложение: прокси + связь с расширением

Приложение — это значок в трее, прокси и native messaging host в одном файле. При первом запуске оно само подключает браузеры (Chrome, Chromium, Яндекс Браузер, Edge, Firefox), так что расширение сразу может включать и выключать прокси.

Собрать под текущую ОС (нужен Python 3.11+):

    pip install -r desktop/requirements.txt
    python3 desktop/build_app.py

Результат в `desktop/build/dist/`:

| ОС | Файл | Запуск |
| --- | --- | --- |
| macOS (Apple Silicon) | `FREE YOUTUBE.app`, `free-youtube-53-1.1.0-macos-arm64.dmg` | перетащить в «Программы» и открыть |
| macOS (Intel) | `FREE YOUTUBE.app`, `free-youtube-53-1.1.0-macos-x86_64.dmg` | то же самое |
| Windows | `FreeYouTube53.exe`, `free-youtube-53-1.1.0-windows.zip` | запустить `.exe` |
| Linux | `free-youtube-53`, `free-youtube-53-1.1.0-linux.tar.gz` | распаковать и запустить |

PyInstaller не кросс-компилирует: собирайте на целевой ОС. Готовые сборки для всех трёх ОС лежат в репозитории — `releases/<версия>/`; при пуше тега `v*` CI (`.github/workflows/build-app.yml`) пересобирает их и прикрепляет к GitHub Release.

Что делает приложение:

* значок в меню-баре/трее: включить и выключить прокси, открыть журнал, проверить сертификаты, «Подключить расширения браузеров»;
* при каждом запуске перезаписывает манифесты native messaging — переезд приложения в другой каталог ничего не ломает;
* на macOS дополнительно ставит системный прокси (как раньше). В список исключений при этом добавляются локальные адреса (`localhost`, `*.local`, частные сети `10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`, `169.254.0.0/16`), поэтому локальные сервисы и домашняя сеть работают напрямую; при выключении исключения возвращаются как были. На Windows и Linux системный прокси не трогается: маршрутизацию нужных доменов задаёт само расширение.

Пользователю достаточно один раз запустить приложение и загрузить расширение в браузер — больше ничего устанавливать не нужно.

В попапе расширения: адрес прокси (по умолчанию `127.0.0.1:8443`), галочки по сервисам (YouTube, Telegram, Instagram, Facebook, TikTok, Gemini), свои домены, исключения, поля «Релей» (адрес и логин/пароль) с кнопкой «Проверить релей» и кнопка «Проверить». Пароль прокси (`YT_PROXY_AUTH`) в Chromium подставляется автоматически.

Сертификат: Chrome и Яндекс Браузер доверяют `certs/ca.pem` через системное хранилище (раздел про настройку доверия ниже), Firefox — только через собственное хранилище (Настройки → Приватность и защита → Сертификаты → Просмотр сертификатов → Центры сертификации → Импорт).

Подробности, устройство и тесты — в [browser-extension/README.md](browser-extension/README.md).

## Вариант Б: Использование расширения SwitchyOmega
Этот метод изолирует прокси внутри браузера, предотвращая перехват стороннего системного трафика (Telegram, СУБД, игры).

   1. Установите расширение Proxy SwitchyOmega в ваш браузер (Chrome, Firefox, Edge).
   2. Создайте профиль типа Proxy, назовите его YouTube-Proxy.
   3. Установите параметры: Protocol — HTTP, Server — 127.0.0.1, Port — 8443. Примените изменения.
   4. Перейдите в профиль auto switch (Автопереключение).
   5. Добавьте правила маршрутизации типа Host wildcard:
   * *.youtube.com ➔ YouTube-Proxy
      * *.googlevideo.com ➔ YouTube-Proxy
      * *.ytimg.com ➔ YouTube-Proxy
      * *.ggpht.com ➔ YouTube-Proxy
      * *.telegram.org ➔ YouTube-Proxy
      * *.td.ru ➔ YouTube-Proxy
      * *.t.me ➔ YouTube-Proxy
      * *.t.gd ➔ YouTube-Proxy
      * *.tdesktop.com ➔ YouTube-Proxy
   6. Правило по умолчанию An unmatched rule оставьте в режиме Direct (Напрямую).
   7. Нажмите Apply changes, кликните по иконке расширения в панели браузера и активируйте режим auto switch.

## Вариант В: Глобальная настройка на уровне ОС

   1. Перейдите в сетевые настройки вашей операционной системы (Параметры Сети / Свойства Wi-Fi).
   2. Включите HTTPS / Secure Web Proxy.
   3. Введите адрес 127.0.0.1 и порт 8443.
   4. В поле исключений (Bypass/Игнорировать прокси для доменов) обязательно введите *, *.*, localhost, 127.0.0.1, *.local, 10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16, 169.254.0.0/16, чтобы прокси обрабатывал только прямые запросы из белого списка, не нарушая работу остальных сайтов и локальной сети.

------------------------------
## 🧪 Верификация работы
Для проверки корректности сборки туннеля и подмены заголовков из терминала, выполните следующую команду:

curl -k --proxy-insecure -I -x http://127.0.0.1:8443 https://youtube.com

Ожидаемый ответ:

HTTP/1.1 200 Connection Established
HTTP/1.1 301 Moved Permanently
Location: https://youtube.com
Server: ESF
...

Проверка Telegram:

curl -k --proxy-insecure -I -x http://127.0.0.1:8443 https://web.telegram.org

Ожидаемый ответ:

HTTP/1.1 200 Connection Established
HTTP/1.1 200 OK
Server: nginx/1.21.1
...

Если в логах запущенного Python-скрипта отображается запись 🔀 SNI-Swap Tunnel: youtube.com / web.telegram.org, а команды возвращают ожидаемые заголовки (Server: ESF / Server: nginx/1.21.1) — система полностью готова к работе.

Если Telegram не открывается, а в логах видны строки ⚠️ Апстрим <ip>:443 недоступен, запустите диагностику.
Быстрый вариант — проверка известных адресов; полный вариант — скан всех подсетей DC (около 20–30 секунд):

python3 proxy.py --check-telegram
python3 proxy.py --scan-telegram

Она проверяет доступность релея из YT_PROXY_TELEGRAM_RELAY (если он задан), DC-адресов Telegram и DC по IPv6. Если все адреса недоступны, провайдер блэкхолит их по IP — поднимите релей на доступном сервере и укажите его: YT_PROXY_TELEGRAM_RELAY=ip1,ip2 python3 proxy.py

### Telegram без своего сервера: IPv6
Провайдеры блэкхолят IPv4-адреса DC Telegram (149.154.167.99, 149.154.175.50, 91.108.56.130 и т.д.), но IPv6-адреса тех же DC (2001:67c:4e8:f00x::a) обычно открыты. Прокси умеет туннелировать CONNECT [IPv6]:443, а список IPv4-адресов в апстриме теперь разрешается по обеим семьям (IPv4 первым, IPv6 как запасной путь).

Проверка и включение:
   1. На роутере включите IPv6 (режим SLAAC/DHCPv6, у провайдера он должен быть в тарифе).
   2. Убедитесь, что машина получила глобальный адрес: ifconfig | grep "inet6 2" и есть маршрут default.
   3. python3 proxy.py --check-telegram — строка ✅ Telegram DC по IPv6 доступны означает, что Telegram Desktop заработает напрямую (в нём уже включено «Try connecting through IPv6»).
Инструкция полностью оформлена и готова к добавлению в ваш проект. Рад, что прокси завелся и отлично справляется со своей задачью!
Если планируете разворачивать его на удаленном сервере или на домашнем роутере, дайте знать: я подскажу, как правильно изменить параметры привязки адреса (LISTEN_HOST) и настроить защиту прокси авторизацией (логин/пароль), чтобы им не могли воспользоваться посторонние.

### Instagram, Facebook и TikTok
Эти домены **не** подменяют SNI: их фронты (Meta Edge, Akamai/TikTok) выбирают сайт по SNI и, в отличие от Google Edge, его не игнорируют — с SNI `google.com` такой сайт там просто не обслуживается. Поэтому Instagram, Facebook и TikTok идут обычным туннелем (TLS остаётся сквозным, HTTP/2 не ломается), а их реальные проблемы прокси решает так:

- **DNS по HTTPS.** Провайдеры подменяют A-записи `instagram.com` и `facebook.com` на `127.0.0.1` — на живом домашнем подключении это воспроизводится. Прокси отбрасывает петлевые адреса и переспрашивает Cloudflare/Google по HTTPS. `YT_PROXY_DOH=0` выключает, `YT_PROXY_DOH_FIRST=1` — всегда начинать с DoH.
- **Перебор адресов.** Если часть IP заблэкхолена, прокси пробует все адреса (IPv4, затем IPv6) одновременно и повторяет круг: блокировка «дырявая», повтор часто проходит.
- **Резервные адреса.** Когда DNS-ответ заблэкхолен, а другой edge того же сервиса открыт (у Meta это обычная картина), укажите его явно:

      YT_PROXY_EXTRA_IPS='instagram.com,cdninstagram.com,facebook.com,fbcdn.net=157.240.205.174' python3 proxy.py

  Адрес ищется вручную: `--check-instagram` / `--check-facebook` показывают, какие адреса получились из DNS и какие из них ответили; рабочий edge можно взять и с другого сервера, где сервис открыт. Один edge Meta обслуживает по SNI и API, и CDN, поэтому хватает одного адреса на все домены.

- **Релей.** Когда недоступны и адреса — укажите HTTP-прокси на хосте, которому сервис открыт (например, второй сервер за WireGuard):

      YT_PROXY_RELAY=10.88.0.1:8443 YT_PROXY_RELAY_AUTH=user:pass python3 proxy.py

  Через релей идут домены из `YT_PROXY_RELAY_DOMAINS` (по умолчанию Instagram, Facebook, TikTok и их CDN), остальной трафик — напрямую. Список стоит сузить, если через релей сервис недоступен, а напрямую — работает: например, TikTok блокирует IP релея, но пускает узел. Если релей не ответил, прокси пробует прямое подключение.

  Для Facebook в релей по умолчанию входят `facebook.com`, `fb.com`, `facebook.net`, `messenger.com`, `fbcdn.net`, а также `fbsbx.com` и `arkoselabs.com` — без последних двух страница двухшаговой проверки открывается, но поле капчи Arkose Labs остаётся пустым.

  Для целей релея и белого списка прокси верит только DoH: провайдеры и хостеры подменяют системный DNS (`web.telegram.org` временами указывал на чужой сервер). Если DoH недоступен, остаётся системный DNS.

  В `YT_PROXY_RELAY_DOMAINS` можно указывать IP и подсети (`149.154.160.0/20`): Telegram ходит не только на имена, но и на адреса дата-центров. Домен, отданный релею, не перехватывается MITM — SNI-swap нужен только на заблокированном пути клиента.

  Релей можно запереть с его стороны: `YT_PROXY_AUTH=user:pass` требует `Proxy-Authorization` (без него — 407), `YT_PROXY_CONNECT_ALLOW=instagram.com,...` разрешает туннели только к перечисленным доменам (иначе — 403), а `YT_PROXY_NO_MITM=1` полностью выключает перехват TLS — релею он не нужен. Пара к `YT_PROXY_AUTH` на клиенте — `YT_PROXY_RELAY_AUTH`.

### Релей из приложения и расширения

В попапе расширения есть поля **«Релей»**: адрес и (необязательно) логин/пароль. Если поле пустое, прокси ходит напрямую. Релей нужен для сервисов, которые провайдер блокирует по IP — прежде всего Telegram (YouTube работает напрямую через локальный обход DPI и релея не требует).

* Адрес указывается со схемой: `https://relay.dedbox.pro` (TLS-релей на 443), `http://host:8443` или `socks5://host:1080`. Для `https://` сертификат релея проверяется.
* Настройки сохраняются в `relay.json` в каталоге приложения и передаются прокси как `YT_PROXY_RELAY`, `YT_PROXY_RELAY_AUTH`; при смене релея запущенный прокси перезапускается.
* Кнопка «Проверить релей» запускает `proxy.py --check-relay` и показывает результат: 200 — релей открывает туннель, 403 — цель не в белом списке, 407 — нужен логин/пароль.
* Публичный релей проекта: `https://relay.dedbox.pro` — без логина и пароля, но пускает только домены из белого списка и только на 443, с лимитами по IP. Для своих нужд его можно указать в поле «Релей».
* Свой релей можно поднять из `relay/docker-compose.yml` (см. ниже) или указать чужой HTTP/SOCKS-прокси.

Диагностика из терминала:

    python3 proxy.py --check-relay https://relay.dedbox.pro
    YT_PROXY_RELAY='https://relay.dedbox.pro' python3 proxy.py

### Безопасный релей на своём сервере

Готовый `relay/docker-compose.yml` поднимает релей в закрытом виде: TLS не вскрывается (`YT_PROXY_NO_MITM=1`), без белого списка не стартует, а контейнер работает от непривилегированного пользователя с `read_only`, `cap_drop: ALL`, `no-new-privileges`, лимитами памяти/CPU/процессов.

    export YT_PROXY_CONNECT_ALLOW='telegram.org,149.154.160.0/20,91.108.56.0/22'
    export YT_RELAY_BIND='10.88.0.1'        # адрес WireGuard/приватной сети (или 127.0.0.1 за nginx)
    export YT_PROXY_AUTH='user:длинный-пароль'   # необязательно для приватного релея
    docker compose -f relay/docker-compose.yml up -d --build

Переменные релея:

| Переменная | Назначение |
| --- | --- |
| `YT_PROXY_CONNECT_ALLOW` | белый список доменов, IP и подсетей; остальное — 403 (обязателен для публичного релея) |
| `YT_PROXY_CONNECT_PORTS` | разрешённые порты CONNECT, например `443`; остальные — 403 |
| `YT_PROXY_MAX_CONN_PER_IP` | лимит одновременных соединений с одного IP (например, `64`) |
| `YT_PROXY_MAX_CONN` | общий предел одновременных CONNECT на весь релей (например, `512`): спасает, когда атакуют с многих IP |
| `YT_PROXY_HEAD_TIMEOUT` | сколько секунд ждать строку запроса и заголовки (по умолчанию `15`): защита от slowloris |
| `YT_PROXY_NO_MITM=1` | только CONNECT-туннели, TLS не вскрывается |
| `YT_PROXY_TLS_CERT` / `YT_PROXY_TLS_KEY` | релей сам слушает TLS (сертификат и ключ) |
| `YT_PROXY_PROXY_PROTOCOL=1` | принимать PROXY-строку от nginx stream и считать лимиты по реальному IP |
| `YT_PROXY_AUTH` | требует `Proxy-Authorization` (без него — 407); для открытого релея не задаётся |

Правила, без которых релей становится уязвимостью:

* порт публикуется только через TLS-фронт (nginx stream на 443) либо на внутренний адрес (`YT_RELAY_BIND`), не голым HTTP на `0.0.0.0`;
* `YT_PROXY_CONNECT_ALLOW` — только нужные домены и подсети (для публичного релея — домены групп и подсети DC Telegram), `YT_PROXY_CONNECT_PORTS=443`;
* лимиты: `YT_PROXY_MAX_CONN_PER_IP`, `YT_PROXY_MAX_CONN`, `YT_PROXY_HEAD_TIMEOUT`, ограничение скорости на nginx и по числу соединений с IP;
* `YT_PROXY_NO_MITM=1` — релей видит только `CONNECT host:443` и не хранит сертификаты;
* при наличии пароля — только по TLS (`https://`) или через туннель, не открытым `http://` по публичному IP.

Диагностика показывает, что вернул системный DNS и DoH и какой адрес отдал HTTP:

    python3 proxy.py --check-instagram
    python3 proxy.py --check-facebook
    python3 proxy.py --check-tiktok

Если молчат все адреса — нужен релей или VPN: подмена SNI здесь не поможет.


------------------------------
## 🤖 Gemini API и Gemini CLI

Google отказывает не по SNI, а по **стране IP**: с российского адреса `generativelanguage.googleapis.com` отвечает `403 ACCESS_DENIED` («Permission denied on the service»), а с ключом — `400 FAILED_PRECONDITION` / «User location is not supported for the API use». Ни подмена SNI, ни DNS по HTTPS здесь не помогают: запрос должен физически выйти из поддерживаемой страны. Поэтому домены Gemini прокси отправляет в релей, отдельный от Instagram/Telegram:

    YT_PROXY_GEMINI_RELAY=vps.example.com:8443   # HTTP-прокси на хосте за границей
    YT_PROXY_GEMINI_RELAY_AUTH=user:pass         # если релей просит пароль

Релеем может быть и SOCKS5 — так подойдёт Tor, VPN-клиент или `ssh -D` до зарубежного хоста:

    YT_PROXY_GEMINI_RELAY=socks5://127.0.0.1:1080   # порт по умолчанию для socks5 — 1080
    YT_PROXY_GEMINI_RELAY_AUTH=user:pass            # если SOCKS требует логин и пароль

Схему `socks5://` понимает и общий релей: `YT_PROXY_RELAY=socks5://host:1080`.

Если `YT_PROXY_GEMINI_RELAY` не задан, домены Gemini идут через общий `YT_PROXY_RELAY` — они входят в его список по умолчанию. TLS для Gemini остаётся сквозным: прокси не расшифровывает этот трафик, клиент видит настоящий сертификат Google, поэтому импортировать `certs/cert.pem` для Gemini не нужно.

В релей уходят домены из списка `GEMINI_DOMAINS` в `proxy.py`: `generativelanguage.googleapis.com`, `cloudcode-pa.googleapis.com`, `aiplatform.googleapis.com`, `oauth2.googleapis.com`, `accounts.google.com`, `www.googleapis.com`, `play.googleapis.com`, `cloudresourcemanager.googleapis.com`, `iamcredentials.googleapis.com`, `monitoring.googleapis.com`. Переменная `YT_PROXY_RELAY_DOMAINS` по-прежнему перекрывает список общего релея целиком, но на отдельный релей Gemini она не влияет.

### Диагностика

    python3 proxy.py --check-gemini

Скрипт делает по одному запросу к `/v1beta/models` напрямую и через релей и выносит вердикт: «регион поддерживается», «отказ по региону» или «ключ не принят». Вердикт по региону возможен только с ключом: без него Google одинаково отвечает «Permission denied on the service» и из поддерживаемой страны, и из заблокированной — это отказ анонимному клиенту, а не проверка местоположения. Полноценная проверка:

    GEMINI_API_KEY=AIza... python3 proxy.py --check-gemini

### Куда взять релей, если своего сервера нет

**Вариант 1 — Cloudflare Worker (бесплатно, без карты).** Worker исполняется в дата-центре Cloudflare за пределами РФ и ходит в Google уже оттуда:

   1. dash.cloudflare.com → Workers & Pages → Create → Worker.
   2. Вставить содержимое `cloudflare/gemini-gateway.js`, нажать Deploy. Адрес будет вида `https://gemini-gw.<аккаунт>.workers.dev`.
   3. По желанию: Settings → Variables → секрет `API_KEY` с вашим Gemini-ключом — тогда Worker обслужит только запросы с этим ключом.

Проверить Worker можно до деплоя — тест поднимает локальный апстрим и гоняет запросы через обработчик:

    node cloudflare/gemini-gateway.test.mjs

После деплоя видно, откуда Worker выходит в интернет (именно эту страну видит Google):

    curl -s https://gemini-gw.<аккаунт>.workers.dev/health   # colo — дата-центр Cloudflare
    curl -s https://gemini-gw.<аккаунт>.workers.dev/egress   # ip и country выхода

Если `country` показывает `RU`, включите Smart Placement (`placement = { mode = "smart" }` в `wrangler.toml`) — Worker начнёт исполняться ближе к апстриму, а не к вам.

Gemini CLI через Worker:

    export GOOGLE_GEMINI_BASE_URL=https://gemini-gw.<аккаунт>.workers.dev
    export GEMINI_API_KEY=AIza...
    gemini

**Вариант 2 — свой VPS.** На сервере за границей тот же `proxy.py` работает релеем (без MITM, с паролем и на внешнем адресе):

    YT_PROXY_LISTEN_HOST=0.0.0.0 YT_PROXY_AUTH=user:pass YT_PROXY_NO_MITM=1 python3 proxy.py

На своей машине:

    YT_PROXY_GEMINI_RELAY=<ip-vps>:8443 YT_PROXY_GEMINI_RELAY_AUTH=user:pass python3 proxy.py

Адрес и порты самого прокси настраиваются переменными `YT_PROXY_LISTEN_HOST`, `YT_PROXY_PORT` (по умолчанию 8443) и `YT_PROXY_INTERNAL_PORT` (8444).

### Gemini в браузере

`gemini.google.com` и `aistudio.google.com` проверяют регион так же, как API: со страницы «Gemini пока не поддерживается в вашей стране» прокси сам по себе не выведет — нужен выход из поддерживаемой страны. Если он есть (свой VPS, VPN с SOCKS), прокси умеет отправлять туда браузерный трафик Gemini: `gemini.google.com`, `aistudio.google.com`, `alkalimakersuite-pa.clients6.google.com`, `waa-pa.clients6.google.com` (список `GEMINI_DOMAINS`). TLS остаётся сквозным, сертификат импортировать не нужно.

Настройка браузера (SwitchyOmega, профиль auto switch — правила для Gemini):

    gemini.google.com                          → YouTube-Proxy
    *.gemini.google.com                        → YouTube-Proxy
    aistudio.google.com                        → YouTube-Proxy
    alkalimakersuite-pa.clients6.google.com    → YouTube-Proxy
    waa-pa.clients6.google.com                 → YouTube-Proxy

В готовом расширении (`browser-extension/`) эти хосты входят в группу «Gemini» — отдельные правила не нужны.

`accounts.google.com` добавляйте, только если вход не проходит напрямую: через чужой IP Google может запросить подтверждение аккаунта. Остальное (gstatic, картинки) оставьте напрямую — этих хостов хватает, чтобы чат открылся и работал.

Если выход только через SOCKS (Tor, VPN-клиент, `ssh -D`), правило можно поставить прямо на SOCKS, без локального прокси: Protocol — SOCKS5, Server — 127.0.0.1, Port — 1080 (или порт клиента).

⚠️ С релеем, который стоит в России, браузер всё равно покажет «Gemini пока не поддерживается»: Google смотрит страну IP, а не домен. Перед настройкой браузера проверьте выход:

    curl -s --proxy socks5h://127.0.0.1:1080 https://ipinfo.io/json   # country должен быть из списка поддерживаемых

### Gemini CLI

Через локальный прокси (нужен релей из варианта 2):

    HTTPS_PROXY=http://127.0.0.1:8443 GEMINI_API_KEY=AIza... gemini

`HTTP_PROXY`/`HTTPS_PROXY` Gemini CLI понимает, а `NO_PROXY=localhost,127.0.0.1` избавит локальные запросы от лишнего круга.

### VS Code, Copilot Chat (BYOK)

Модели Google добавляются в чат через «Manage Models…» в списке моделей. Два пути.

**Через Worker — без локального прокси и без релея.** В «Manage Models…» выберите *Custom Endpoint* (в старых сборках — *OpenAI Compatible*), введите Gemini API key и добавьте модель:

   * id и name: имя модели из ответа API, например `gemini-2.5-flash`;
   * URL: `https://gemini-gw.<аккаунт>.workers.dev/v1beta/openai/chat/completions`;
   * tool calling и vision — включить, `maxInputTokens` — 1048576, `maxOutputTokens` — 65536.

Список доступных моделей и заодно проверка Worker:

    curl -s -H "x-goog-api-key: $GEMINI_API_KEY" \
      https://gemini-gw.<аккаунт>.workers.dev/v1beta/models | head -40

Worker отдаёт OpenAI-совместимый слой Gemini, поэтому VS Code видит обычный Chat Completions-эндпоинт, а модель появляется в списке выбора.

**Через локальный прокси — нужен релей из варианта 2.** В «Manage Models…» выберите *Google* (Gemini) и вставьте ключ, а трафик Copilot направьте в прокси настройками:

    "http.proxy": "http://127.0.0.1:8443",
    "http.proxySupport": "on",
    "http.noProxy": ["localhost", "127.0.0.1"]

Затем `Developer: Reload Window`. Учтите: `http.proxy` действует на весь сетевой слой расширений (включая запросы к GitHub), поэтому прокси должен быть запущен — без него чат не ответит.

**Расширение: модели Gemini прямо в списке чата.** В репозитории лежит маленькое расширение `vscode-extension/` — оно регистрирует свой LanguageModelChatProvider и показывает модели Gemini из вашего Worker в списке моделей, без ручной сборки Custom Endpoint:

    cd vscode-extension && ./install.sh

Затем Command Palette → «Developer: Reload Window» → список моделей → «Gemini (Cloudflare)». Ключ хранится в SecretStorage: Command Palette → «Gemini (Worker): задать API-ключ». Адрес шлюза — настройка `geminiWorker.baseUrl`, состояние и ошибки — команда «Gemini (Worker): статус». Тесты расширения идут без VS Code: `node vscode-extension/test/extension.test.js`.

**Свои приложения** работают с обычным ключом:

    export HTTPS_PROXY=http://127.0.0.1:8443
    export GEMINI_API_KEY=AIza...

Для OpenAI-совместимых клиентов base URL — `https://generativelanguage.googleapis.com/v1beta/openai` (напрямую либо через Worker).
