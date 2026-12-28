# Расширение для браузеров (Chrome, Яндекс Браузер, Firefox)

Маршрутизирует через локальный прокси `proxy.py` только нужные домены (YouTube, Telegram,
Instagram, Facebook, TikTok, Gemini), остальной трафик идёт напрямую. Заменяет ручную
настройку SwitchyOmega.

## Сборка

```bash
cd browser-extension
npm run build      # node build.mjs
```

Результат — в `browser-extension/dist/`:

| Каталог | Файл | Куда |
| --- | --- | --- |
| `dist/chrome/` | `free-youtube-53-chrome-1.0.3.zip` | Chrome, Chromium, Edge, Opera |
| `dist/yandex/` | `free-youtube-53-yandex-1.0.3.zip` | Яндекс Браузер |
| `dist/firefox/` | `free-youtube-53-firefox-1.0.3.zip` | Firefox 140+ |

Готовые сборки закоммичены в `dist/` (распакованные каталоги и zip-архивы) — расширение
можно установить без Node.js. `npm run build` нужен только чтобы обновить их после правок
в `src/`.

Сборка не требует зависимостей из npm: только Node.js и `zip`. Иконки генерируются
скриптом `python3 tools/make-icons.py` (уже закоммичены в `src/icons/`).

## Автозапуск прокси

Переключатель в попапе не только ставит настройки прокси в браузере, но и поднимает
сам `proxy.py`; при выключении процесс останавливается. Браузер не даёт расширению
запускать процессы, поэтому используется native messaging: расширение отправляет
`start`/`stop` приложению Free YouTube 53 (`desktop/`), которое держит и прокси, и
хост протокола.

Отдельно ставить ничего не нужно: приложение регистрирует хост само при каждом
запуске. Соберите и запустите его один раз:

```bash
pip install -r desktop/requirements.txt   # из корня репозитория
python3 desktop/build_app.py              # desktop/build/dist/
```

Дальше — обычный запуск приложения: `FREE YOUTUBE.app` (macOS), `FreeYouTube53.exe`
(Windows) или `free-youtube-53` (Linux). В меню значка есть пункт «Подключить
расширения браузеров» — он делает то же самое вручную.

Для запуска из репозитория без сборки (только разработка) есть CLI:

```bash
python3 -m desktop.native_messaging install    # или --only chrome,firefox
python3 -m desktop.native_messaging status
python3 -m desktop.native_messaging uninstall
```

Как это работает:

* приложение запускает прокси отдельным процессом и запоминает pid в `proxy.pid.json`;
  следующая команда `stop` гасит именно этот процесс;
* если порт уже слушает чужой процесс (трей или `python3 proxy.py` из терминала),
  ничего не запускается и не останавливается — в попапе будет «Прокси запущен
  другим процессом»;
* журналы — `proxy.log` и `native-host.log` в каталоге приложения
  (`~/Library/Logs/FREE_YOUTUBE_53` на macOS);
* ID Chromium-расширения фиксируется публичным ключом `extension-key.b64`, поэтому не
  зависит от пути распаковки. Он же вшит в приложение. Для версии из Chrome Web Store
  добавьте её ID: `FYT_EXTENSION_ID=<id> python3 -m desktop.native_messaging install`;
* на Windows приложение пишет ключи в `HKCU\Software\...\NativeMessagingHosts`, на
  Linux — манифесты в `~/.config/<браузер>/NativeMessagingHosts`, на macOS — в
  `~/Library/Application Support/<браузер>/NativeMessagingHosts`.

## Установка

**Chrome / Chromium / Edge**

1. `chrome://extensions` → включить «Режим разработчика».
2. «Загрузить распакованное расширение» → выбрать `dist/chrome`.
3. Или распаковать `free-youtube-53-chrome-1.0.3.zip` и указать эту папку.

**Яндекс Браузер**

1. `browser://extensions` (или меню → Дополнения) → «Режим разработчика».
2. «Загрузить распакованное расширение» → `dist/yandex`.

**Firefox**

1. `about:debugging#/runtime/this-firefox` → «Загрузить временное дополнение…».
2. Выбрать `dist/firefox/manifest.json`.

Временное дополнение живёт до перезапуска браузера. Чтобы поставить насовсем, соберите
`free-youtube-53-firefox-1.0.3.zip`, подпишите его на
[addons.mozilla.org](https://addons.mozilla.org/developers/) (бесплатно, без публикации —
«On your own site») и установите полученный `.xpi`. В Firefox Developer Edition/Nightly
подпись не нужна, если выключен `xpinstall.signatures.required`.

## Как это работает

* **Chromium (Chrome, Яндекс).** Расширение ставит PAC-скрипт через `chrome.proxy.settings`
  с `pac_script`. PAC возвращает `PROXY 127.0.0.1:8443` только для `https`/`wss` доменов из
  списка, для остального — `DIRECT`.
* **Firefox.** `proxy.settings` в Firefox требует доступа к приватным окнам, которого у
  обычной установки нет, поэтому маршрутизация идёт через `proxy.onRequest`: слушатель
  возвращает прокси для нужных доменов и `null` для всех остальных. Список доменов тот же.
* Списки доменов в `src/domains.js` повторяют константы из `proxy.py`
  (`YOUTUBE_DOMAINS`, `TELEGRAM_DOMAINS`, …). Рассинхрон ловит тест — правьте оба файла
  вместе.

В попапе расширения:

* переключатель «включено/выключено» — снимает настройки прокси, не удаляя сохранённые;
* сервер и порт — по умолчанию `127.0.0.1:8443` (совпадает с `proxy.py`);
* галочки по сервисам — какие группы доменов пускать через прокси;
* «Свои домены» и «Исключить» — дополнительные адреса и адреса, которые всегда идут
  напрямую (`accounts.google.com` исключён по умолчанию: через чужой IP Google может
  потребовать подтверждение аккаунта);
* «Проверить» — TCP-проверка, что прокси слушает указанный порт;
* пароль прокси (`YT_PROXY_AUTH`) подставляется автоматически в Chromium; в Firefox
  учётные данные вводит сам браузер при ответе 407.

## Сертификат

YouTube и Telegram прокси вскрывает по TLS (SNI-Swap), поэтому браузер должен доверять
`certs/ca.pem`:

* Chrome и Яндекс Браузер берут сертификаты из системного хранилища — импорт по
  инструкции из корневого README (macOS «Связка ключей», Windows `certlm.msc`);
* Firefox использует собственное хранилище: Настройки → Приватность и защита →
  Сертификаты → Просмотр сертификатов → Центры сертификации → Импорт → `certs/ca.pem`,
  затем «Доверять при идентификации веб-сайтов».

Instagram, Facebook и TikTok идут обычным туннелем (TLS не вскрывается) — для них
сертификат не нужен.

## Проверка

```bash
npm test                                   # node --test: PAC, списки доменов, фон
python3 -m unittest desktop.test_native_host desktop.test_entry desktop.test_systemproxy test_proxy_local   # native host, установщик, системный прокси, локальные соединения
```

Проверено вживую: Chrome/Chromium (PAC применяется, `youtube.com` уходит в
`proxy.py` с SNI-Swap, `example.org` — напрямую) и Firefox Nightly (расширение
устанавливается, трафик `youtube.com` и `googlevideo.com` идёт через прокси).

## Структура

```
src/domains.js    списки доменов по сервисам + сопоставление хоста
src/pac.js        генератор PAC-скрипта
src/settings.js   настройки по умолчанию, сборка списка доменов
src/background.js фон: применяет PAC (Chromium) или proxy.onRequest (Firefox),
                  запускает и останавливает прокси через native messaging
src/ui.html|js|css попап и страница настроек (один файл на оба случая)
src/icons/        иконки 16/32/48/128
extension-key.b64 публичный ключ: фиксирует ID расширения для native messaging
build.mjs         собирает dist/chrome, dist/yandex, dist/firefox и zip-архивы
test/             node --test
```

`platform.js` пишется сборкой: определять платформу по наличию `window.browser` нельзя —
в новых Chromium этот объект тоже есть.
