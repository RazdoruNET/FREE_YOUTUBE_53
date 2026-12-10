# Общие материалы для всех приложений

`screenshots/` — один скриншот и один промо-тайл, общие для карточек всего набора:
браузерного расширения, приложения в трее и расширения VS Code.

| Файл | Размер | Куда |
| --- | --- | --- |
| `screenshots/01-all-1280x800.png` | 1280×800 | первая картинка в карточке любого приложения |
| `screenshots/02-promo-440x280.png` | 440×280 | общий промо-тайл |

Требования площадок: PNG или JPEG, не больше 2 МБ.

Отдельные материалы приложений: [`../browser-extension/store/`](../browser-extension/store/)
и [`../desktop/store/`](../desktop/store/).

## Как пересобрать

```bash
python3 tools/make-store-screenshots.py
```

Скрипт собирает заодно и скриншоты приложения в `desktop/store/screenshots/`.
Нужны Pillow и Chrome/Chromium (путь можно задать переменной `CHROME`). Попап
браузерного расширения берётся из готового
`browser-extension/store/screenshots/01-popup-1280x800.png`.
