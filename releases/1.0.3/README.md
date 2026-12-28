# Собранные приложения 1.0.3

Готовые сборки Free YouTube 53 — по одному файлу на ОС. Внутри каждого —
значок в трее, `proxy.py` и native messaging host; Python и установка скриптов
не нужны.

Что нового в 1.0.3:

* видео YouTube снова грузится, когда провайдер блокирует TLS-рукопожатие к
  edge-IP `googlevideo.com` / `*.c.youtube.com`: прокси для YouTube-доменов
  отправляет первый record ClientHello с версией `0x0305`, которую ТСПУ
  пропускает, а Google принимает. Трафик идёт напрямую — релей и VPN для
  видео не нужны;
* кнопка «Проверить» в расширении отвечает сразу: запрос на порт самого прокси
  больше не зацикливает соединение.

| Файл | ОС | Как запустить |
| --- | --- | --- |
| `free-youtube-53-1.0.3-macos-arm64.dmg` | macOS, Apple Silicon | открыть образ, перетащить «FREE YOUTUBE» в «Программы», запустить |
| `free-youtube-53-1.0.3-macos-x86_64.dmg` | macOS, Intel | то же самое |
| `free-youtube-53-1.0.3-windows.zip` | Windows x86_64 | распаковать и запустить `FreeYouTube53.exe` |
| `free-youtube-53-1.0.3-linux.tar.gz` | Linux x86_64 | `tar -xzf …`, затем `./free-youtube-53` |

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
