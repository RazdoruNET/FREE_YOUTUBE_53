# Собранные приложения 1.0.0

Готовые сборки Free YouTube 53 — по одному файлу на ОС. Внутри каждого —
значок в трее, `proxy.py` и native messaging host; Python и установка скриптов
не нужны.

| Файл | ОС | Как запустить |
| --- | --- | --- |
| `free-youtube-53-1.0.0.dmg` | macOS | открыть образ, перетащить «FREE YOUTUBE» в «Программы», запустить |
| `free-youtube-53-1.0.0-linux.tar.gz` | Linux x86_64 | `tar -xzf …`, затем `./free-youtube-53` |
| `free-youtube-53-1.0.0-windows.zip` | Windows x86_64 | распаковать и запустить `FreeYouTube53.exe` |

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
