# Собранные приложения 1.1.0

![Free YouTube 53 — релиз 1.1.0](./cover.png)

Готовые сборки Free YouTube 53 — по одному файлу на ОС. Внутри каждого —
значок в трее, `proxy.py` и native messaging host; Python и установка скриптов
не нужны.

Что нового в 1.1.0:

* публичный TLS-релей `https://relay.dedbox.pro` (порт 443): без пароля, но
  только домены из белого списка (Telegram, Instagram/Facebook/TikTok,
  Gemini), только порт 443, лимиты на IP и общий лимит соединений; TLS
  остаётся сквозным — релей видит только `CONNECT host:443`;
* в приложении и расширении появились поля «Релей» (адрес и логин/пароль) и
  кнопка «Проверить релей»: адрес релея хранится в `relay.json`, прокси сам
  перезапускается при его смене, есть CLI `proxy.py --check-relay`;
* клиент умеет `https://`-релей с проверкой сертификата (TLS на 443 через
  nginx stream с SNI-мультиплексом), `http://` и `socks5://`;
* защита релея: `YT_PROXY_CONNECT_ALLOW` (белый список целей),
  `YT_PROXY_CONNECT_PORTS` (разрешённые порты), `YT_PROXY_MAX_CONN_PER_IP` и
  `YT_PROXY_MAX_CONN` (лимиты соединений), `YT_PROXY_HEAD_TIMEOUT` (slowloris),
  PROXY-протокол от nginx для реального IP клиента, fail-closed DoH-резолв
  для целей из белого списка и релея;
* проверка имени в сертификате апстрима при SNI-Swap (защита от подмены медиа
  и JS по пути), включая медиа-хосты `googlevideo.com`;
* YouTube по-прежнему идёт напрямую через локальный DPI-байпас; релей нужен
  только сервисам, заблокированным по IP.

| Файл | ОС | Как запустить |
| --- | --- | --- |
| `free-youtube-53-1.1.0-macos-arm64.dmg` | macOS, Apple Silicon | открыть образ, перетащить «FREE YOUTUBE» в «Программы», запустить |
| `free-youtube-53-1.1.0-macos-x86_64.dmg` | macOS, Intel | то же самое |
| `free-youtube-53-1.1.0-windows.zip` | Windows x86_64 | распаковать и запустить `FreeYouTube53.exe` |
| `free-youtube-53-1.1.0-linux.tar.gz` | Linux x86_64 | `tar -xzf …`, затем `./free-youtube-53` |

Две сборки macOS отличаются только архитектурой: Apple Silicon не запускает
x86_64-сборку без Rosetta, а Intel-сборка arm64 не понимает вовсе.

После первого запуска приложение само прописывает native messaging host для
Chrome, Chromium, Яндекс Браузера, Edge и Firefox — расширение сразу может
включать и выключать прокси. Расширение ставится в браузер отдельно:
`browser-extension/dist/chrome` (или соответствующий архив).

Сборка на целевой ОС:

    pip install -r desktop/requirements.txt
    python3 desktop/build_app.py

PyInstaller не кросс-компилирует, поэтому все артефакты также собирает CI:
https://github.com/RazdoruNET/FREE_YOUTUBE_53/actions/workflows/build-app.yml

Проверка целостности файлов:

    shasum -a 256 -c SHA256SUMS
