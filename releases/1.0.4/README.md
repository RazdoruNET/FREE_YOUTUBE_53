# Собранные приложения 1.0.4

Готовые сборки Free YouTube 53 — по одному файлу на ОС. Внутри каждого —
значок в трее, `proxy.py` и native messaging host; Python и установка скриптов
не нужны.

Что нового в 1.0.4:

* добавлен безопасный релей для своего сервера (`relay/docker-compose.yml`):
  порт публикуется только на внутренний адрес (WireGuard/приватная сеть),
  без `YT_PROXY_AUTH` и `YT_PROXY_CONNECT_ALLOW` релей не стартует,
  `YT_PROXY_NO_MITM=1` — TLS остаётся сквозным (релей видит только
  `CONNECT host:443`);
* контейнеры релея и локального прокси запускаются в усиленном режиме:
  `read_only`, `tmpfs /tmp`, `cap_drop: ALL`, `no-new-privileges`, лимиты
  памяти, CPU и числа процессов;
* в README добавлен раздел «Безопасный релей на своём сервере» с правилами
  публикации порта, файрвола и подключения по шифрованному каналу.

| Файл | ОС | Как запустить |
| --- | --- | --- |
| `free-youtube-53-1.0.4-macos-arm64.dmg` | macOS, Apple Silicon | открыть образ, перетащить «FREE YOUTUBE» в «Программы», запустить |
| `free-youtube-53-1.0.4-macos-x86_64.dmg` | macOS, Intel | то же самое |
| `free-youtube-53-1.0.4-windows.zip` | Windows x86_64 | распаковать и запустить `FreeYouTube53.exe` |
| `free-youtube-53-1.0.4-linux.tar.gz` | Linux x86_64 | `tar -xzf …`, затем `./free-youtube-53` |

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
`.github/workflows/build-app.yml` (запуск по тегу `v*` или вручную).

Проверки суммы:

    shasum -a 256 -c SHA256SUMS     # macOS/Linux
