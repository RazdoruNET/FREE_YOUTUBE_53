#!/usr/bin/env python3
"""Собирает скриншоты для карточек приложения и общие изображения набора.

Макет собирается из настоящих подписей меню и иконок в HTML/CSS: подписи берутся
из `desktop/app.py`, иконки — из `desktop/icons.py`. Chrome в headless-режиме
снимает страницу с `deviceScaleFactor: 2`, после чего картинка уменьшается до
нужного размера (1280×800 или 440×280).

Запуск из корня репозитория:

    python3 tools/make-store-screenshots.py

Нужны Pillow (есть в desktop/requirements.txt) и установленный Chrome/Chromium.
"""

from __future__ import annotations

import base64
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from string import Template

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
DESKTOP_OUT = ROOT / 'desktop' / 'store' / 'screenshots'
COMMON_OUT = ROOT / 'store' / 'screenshots'
EXTENSION_POPUP = ROOT / 'browser-extension' / 'store' / 'screenshots' / '01-popup-1280x800.png'

sys.path.insert(0, str(ROOT))
from desktop import icons  # noqa: E402


def chrome_path() -> str:
    candidates = [
        os.environ.get('CHROME'),
        shutil.which('google-chrome'),
        shutil.which('chromium'),
        shutil.which('chromium-browser'),
        '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
        '/Applications/Chromium.app/Contents/MacOS/Chromium',
        r'C:\Program Files\Google\Chrome\Application\chrome.exe',
        r'C:\Program Files (x86)\Google\Chrome\Application\chrome.exe',
    ]
    for candidate in candidates:
        if candidate and Path(candidate).exists():
            return str(candidate)
    raise SystemExit('Не найден Chrome/Chromium. Укажите путь в переменной CHROME.')


def data_uri(path: Path) -> str:
    return 'data:image/png;base64,' + base64.b64encode(path.read_bytes()).decode('ascii')


def screenshot(html: str, width: int, height: int, out: Path, tmp: Path) -> None:
    page = tmp / (out.stem + '.html')
    page.write_text(html, encoding='utf-8')
    raw = tmp / (out.stem + '-raw.png')
    subprocess.run(
        [
            chrome_path(),
            '--headless=new',
            '--disable-gpu',
            '--hide-scrollbars',
            '--no-first-run',
            '--no-default-browser-check',
            '--disable-background-networking',
            f'--window-size={width},{height}',
            '--force-device-scale-factor=2',
            f'--screenshot={raw}',
            page.as_uri(),
        ],
        check=True,
        capture_output=True,
    )
    image = Image.open(raw).convert('RGBA')
    image = image.resize((width, height), Image.LANCZOS)
    out.parent.mkdir(parents=True, exist_ok=True)
    image.save(out, optimize=True)
    print('✔', out.relative_to(ROOT))


BASE_CSS = r"""
* { box-sizing: border-box; margin: 0; padding: 0; }
html, body { width: 100%; height: 100%; overflow: hidden; }
body {
  font-family: -apple-system, BlinkMacSystemFont, "SF Pro Display", "Helvetica Neue", Arial, sans-serif;
  color: #fff;
  background:
    radial-gradient(900px 620px at 92% -12%, rgba(73, 98, 255, .38), transparent 60%),
    radial-gradient(760px 540px at 4% 112%, rgba(128, 48, 214, .28), transparent 64%),
    radial-gradient(540px 420px at 55% 50%, rgba(32, 74, 214, .10), transparent 70%),
    linear-gradient(155deg, #0c0d12 0%, #090a0e 55%, #07080b 100%);
  position: relative;
}
body::after {
  content: ""; position: absolute; inset: 0; pointer-events: none;
  background: radial-gradient(1200px 700px at 50% 50%, transparent 55%, rgba(0, 0, 0, .35) 100%);
}
.rail { position: absolute; left: 88px; top: 72px; width: 456px; z-index: 2; }
.brand { display: flex; align-items: center; gap: 20px; }
.brand img { width: 84px; height: 84px; border-radius: 19px; box-shadow: 0 14px 40px rgba(32, 74, 214, .42); }
.brand .name { font-size: 20px; font-weight: 700; letter-spacing: .2px; }
.brand .sub { margin-top: 5px; font-size: 15px; color: #9aa0ac; }
h1 { margin-top: 52px; font-size: 62px; line-height: 1.04; letter-spacing: -2px; font-weight: 800; }
h1 .dim { color: #c6c9d2; }
.lead { margin-top: 28px; max-width: 440px; font-size: 22px; line-height: 1.48; color: #b7bac4; }
.features { margin-top: 34px; list-style: none; display: grid; gap: 16px; }
.features li { display: flex; gap: 14px; align-items: flex-start; font-size: 18px; color: #d6d8df; }
.features li::before {
  content: ""; flex: none; width: 8px; height: 8px; margin-top: 8px; border-radius: 50%;
  background: #2ecc71; box-shadow: 0 0 14px rgba(46, 204, 113, .8);
}
.status-card {
  margin-top: 34px; display: inline-flex; flex-direction: column; gap: 8px;
  min-width: 338px; padding: 18px 22px; border-radius: 14px;
  background: rgba(255, 255, 255, .045); border: 1px solid rgba(255, 255, 255, .09);
}
.status-card .row { display: flex; align-items: center; gap: 10px; font-size: 15px; color: #a9afba; }
.status-card .dot { width: 9px; height: 9px; border-radius: 50%; background: #2ecc71; box-shadow: 0 0 12px rgba(46, 204, 113, .9); }
.status-card .mono { font-family: "SF Mono", Menlo, Consolas, monospace; font-size: 24px; letter-spacing: -.4px; color: #fff; }
"""

MAC_CSS = r"""
.shot {
  position: absolute; left: 612px; top: 116px; width: 588px; height: 566px;
  border-radius: 18px; overflow: hidden; z-index: 2;
  border: 1px solid rgba(255, 255, 255, .14);
  box-shadow: 0 50px 110px rgba(0, 0, 0, .62), 0 0 0 1px rgba(0, 0, 0, .3);
  background: #0d101b;
}
.wall {
  position: absolute; inset: 0;
  background:
    radial-gradient(480px 400px at 76% 12%, rgba(96, 128, 255, .48), transparent 62%),
    radial-gradient(520px 430px at 16% 92%, rgba(142, 62, 222, .38), transparent 66%),
    radial-gradient(420px 360px at 96% 86%, rgba(48, 198, 170, .16), transparent 62%),
    linear-gradient(155deg, #1a2442 0%, #101528 52%, #090b12 100%);
}
.wall::before, .wall::after { content: ""; position: absolute; border-radius: 50%; filter: blur(2px); }
.wall::before { width: 300px; height: 300px; left: 90px; top: 120px; background: radial-gradient(circle, rgba(120, 150, 255, .20), transparent 68%); }
.wall::after { width: 260px; height: 260px; right: 40px; bottom: 60px; background: radial-gradient(circle, rgba(180, 90, 240, .16), transparent 68%); }
.menubar {
  position: absolute; left: 0; right: 0; top: 0; height: 30px; z-index: 3;
  display: flex; align-items: center; justify-content: space-between; padding: 0 14px;
  background: rgba(10, 12, 20, .46); border-bottom: 1px solid rgba(255, 255, 255, .07);
  font-size: 13px; color: rgba(255, 255, 255, .93);
  backdrop-filter: blur(22px);
}
.mb-side { display: flex; align-items: center; gap: 15px; }
.mb-side.left { gap: 15px; }
.apple { font-size: 15px; line-height: 1; opacity: .95; }
.mb-side b { font-weight: 600; }
.mb-side .tray { width: 19px; height: 19px; opacity: .95; }
.mb-side svg { width: 16px; height: 16px; opacity: .9; }
.menu {
  position: absolute; top: 37px; right: 15px; z-index: 4; width: 306px; padding: 6px;
  border-radius: 11px; border: 1px solid rgba(255, 255, 255, .14);
  background: rgba(39, 40, 46, .95);
  box-shadow: 0 26px 64px rgba(0, 0, 0, .62), inset 0 1px 0 rgba(255, 255, 255, .06);
  font-size: 14.5px; color: #f2f3f5;
}
.mi { height: 28px; display: flex; align-items: center; padding: 0 10px; border-radius: 6px; white-space: nowrap; }
.mi.disabled { color: rgba(255, 255, 255, .45); }
.mi.selected { background: #0a64ff; color: #fff; }
.mi.check { position: relative; padding-left: 29px; }
.mi.check .mark { position: absolute; left: 9px; font-size: 13px; }
.sep { height: 1px; margin: 5px 8px; background: rgba(255, 255, 255, .13); }
"""


def menu_items(enabled: bool, selected: str) -> str:
    status = ('Прокси включён: 127.0.0.1:8443' if enabled else 'Прокси выключен')
    toggle = 'Выключить прокси' if enabled else 'Включить прокси'
    items = [
        ('mi disabled', status),
        ('mi selected' if selected == toggle else 'mi', toggle),
        ('sep', ''),
        ('mi', 'Открыть журнал'),
        ('mi', 'Проверить сертификаты'),
        ('mi', 'Установить корневой сертификат…'),
        ('mi', 'Открыть папку сертификатов'),
        ('sep', ''),
        ('mi', 'Подключить расширения браузеров'),
        ('sep', ''),
        ('mi check', 'Запускать при входе'),
        ('sep', ''),
        ('mi', 'Выход'),
    ]
    out = []
    for cls, text in items:
        if cls == 'sep':
            out.append('<div class="sep"></div>')
        elif cls == 'mi check':
            out.append('<div class="mi check"><span class="mark">✓</span>{}</div>'.format(text))
        else:
            out.append('<div class="{}">{}</div>'.format(cls, text))
    return ''.join(out)


def menu_markup(enabled: bool, selected: str) -> str:
    return '<div class="menu">' + menu_items(enabled, selected) + '</div>'


def mac_desktop(enabled: bool, selected: str) -> str:
    return r"""
<div class="shot">
  <div class="wall"></div>
  <div class="menubar">
    <div class="mb-side left">
      <span class="apple">&#63743;</span><b>Finder</b><span>Файл</span><span>Правка</span><span>Вид</span><span>Окно</span><span>Справка</span>
    </div>
    <div class="mb-side right">
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M2 8.5a15 15 0 0 1 20 0M5.5 12a10 10 0 0 1 13 0M9 15.5a5 5 0 0 1 6 0"/><circle cx="12" cy="19" r="1.4" fill="currentColor" stroke="none"/></svg>
      <svg viewBox="0 0 28 16" fill="none" stroke="currentColor" stroke-width="1.4"><rect x="1" y="3" width="22" height="10" rx="3"/><rect x="3" y="5" width="16" height="6" rx="1.5" fill="currentColor" stroke="none"/><path d="M25 6v4"/></svg>
      <img class="tray" src="$tray" alt="">
      <span>10:24</span>
    </div>
  </div>
  $menu
</div>
""".replace('$menu', menu_markup(enabled, selected))


def desktop_page(kicker: str, title: str, lead: str, body_right: str, enabled: bool, extra_left: str = '') -> str:
    body_right = body_right.replace(
        '$tray', data_uri(TRAY_WHITE_ON_PATH if enabled else TRAY_WHITE_OFF_PATH))
    return Template(r"""<!doctype html>
<html lang="ru"><meta charset="utf-8"><style>
$base
$mac
</style>
<div class="rail">
  <div class="brand">
    <img src="$icon" alt="">
    <div><div class="name">FREE YOUTUBE</div><div class="sub">$kicker</div></div>
  </div>
  <h1>$title</h1>
  <p class="lead">$lead</p>
  $extra
</div>
$right
</html>""").substitute(
        base=BASE_CSS, mac=MAC_CSS, icon=data_uri(ICON_PATH),
        kicker=kicker, title=title, lead=lead, extra=extra_left, right=body_right,
    )


def render_desktop(tmp: Path) -> None:
    screen1 = desktop_page(
        'приложение для macOS, Windows и Linux',
        'Весь прокси —<br><span class="dim">в одном значке</span>',
        'Включение и выключение, журнал, сертификаты и подключение расширений — из меню-бара.',
        mac_desktop(False, 'Включить прокси'),
        False,
        r"""<ul class="features">
  <li>Один файл: без Python и терминала</li>
  <li>Расширения подключаются автоматически</li>
  <li>Chrome, Яндекс Браузер, Edge и Firefox</li>
</ul>""",
    )
    screenshot(screen1, 1280, 800, DESKTOP_OUT / '01-menu-1280x800.png', tmp)

    screen2 = desktop_page(
        'приложение для macOS, Windows и Linux',
        'Включение —<br><span class="dim">один клик</span>',
        'Приложение поднимает proxy.py и системный прокси. Выключение — там же, в меню-баре.',
        mac_desktop(True, 'Выключить прокси'),
        True,
        r"""<div class="status-card">
  <div class="row"><span class="dot"></span><span>Прокси включён</span></div>
  <div class="mono">127.0.0.1:8443</div>
</div>
<ul class="features">
  <li>Автозапуск при входе</li>
  <li>Журнал и проверка сертификатов</li>
  <li>Системный прокси на macOS</li>
</ul>""",
    )
    screenshot(screen2, 1280, 800, DESKTOP_OUT / '02-enabled-1280x800.png', tmp)


PROMO_CSS = r"""
body { font-family: -apple-system, BlinkMacSystemFont, "SF Pro Display", "Helvetica Neue", Arial, sans-serif; color: #fff; background:
  radial-gradient(320px 260px at 96% 4%, rgba(73, 98, 255, .42), transparent 64%),
  radial-gradient(300px 240px at 0% 104%, rgba(128, 48, 214, .30), transparent 66%),
  linear-gradient(155deg, #0c0d12 0%, #090a0e 58%, #07080b 100%);
}
.icon { position: absolute; left: 34px; top: 30px; width: 72px; height: 72px; border-radius: 17px; box-shadow: 0 12px 30px rgba(32, 74, 214, .42); }
.name { position: absolute; left: 34px; top: 122px; font-size: 29px; font-weight: 800; letter-spacing: -.7px; }
.tag { position: absolute; left: 34px; top: 164px; font-size: 16px; color: #a9adb8; }
.os { position: absolute; left: 34px; bottom: 26px; font-size: 13px; color: #7f8491; letter-spacing: .3px; }
.watermark { position: absolute; right: 26px; bottom: 18px; width: 120px; height: 120px; opacity: .07; }
"""


def render_promo(tmp: Path, out: Path, title: str, tag: str, os_line: str) -> None:
    html = Template(r"""<!doctype html>
<html lang="ru"><meta charset="utf-8"><style>$css</style>
<img class="icon" src="$icon" alt="">
<div class="name">$title</div>
<div class="tag">$tag</div>
<div class="os">$os</div>
<img class="watermark" src="$tray" alt="">
</html>""").substitute(
        css=PROMO_CSS, icon=data_uri(ICON_PATH), title=title, tag=tag, os=os_line,
        tray=data_uri(TRAY_WHITE_ON_PATH),
    )
    screenshot(html, 440, 280, out, tmp)


COMMON_CSS = r"""
.rail { top: 58px; width: 720px; }
h1 { margin-top: 40px; font-size: 52px; letter-spacing: -1.6px; }
.lead { margin-top: 24px; max-width: 620px; }
.cards { position: absolute; left: 80px; right: 80px; top: 372px; display: flex; gap: 24px; z-index: 2; }
.card {
  flex: 1; height: 376px; padding: 20px 22px; border-radius: 18px; overflow: hidden;
  background: rgba(255, 255, 255, .035); border: 1px solid rgba(255, 255, 255, .085);
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, .04);
  display: flex; flex-direction: column;
}
.card h3 { font-size: 12px; font-weight: 600; letter-spacing: 1.7px; text-transform: uppercase; color: #8d93a0; margin-bottom: 16px; }
.popup { height: 300px; align-self: center; border-radius: 12px; box-shadow: 0 18px 46px rgba(0, 0, 0, .5); }
.panel-menu {
  width: 100%; margin-top: 2px; padding: 6px; border-radius: 11px;
  border: 1px solid rgba(255, 255, 255, .14); background: rgba(39, 40, 46, .96);
  box-shadow: 0 18px 46px rgba(0, 0, 0, .5); font-size: 12.5px; color: #f2f3f5;
}
.panel-menu .mi { height: 24px; padding: 0 8px; }
.panel-menu .mi.check { padding-left: 24px; }
.panel-menu .mi.check .mark { left: 7px; }
.panel-menu .sep { margin: 3px 6px; }
.vscode {
  flex: 1; margin-top: 2px; border-radius: 11px; overflow: hidden; background: #1f1f1f;
  border: 1px solid rgba(255, 255, 255, .10); box-shadow: 0 18px 46px rgba(0, 0, 0, .5);
  font-size: 13px; color: #ccc;
}
.vscode .titlebar { height: 30px; display: flex; align-items: center; gap: 7px; padding: 0 12px; background: #323233; color: #c8c8c8; font-size: 11px; }
.vscode .light { width: 10px; height: 10px; border-radius: 50%; }
.vscode .title { margin-left: 8px; white-space: nowrap; overflow: hidden; }
.vscode .body { padding: 14px; }
.vscode .models { border-radius: 8px; border: 1px solid #3c3c3c; overflow: hidden; }
.vscode .model-head { display: flex; justify-content: space-between; padding: 9px 11px; background: #252526; color: #e6e6e6; }
.vscode .model { padding: 8px 11px; border-top: 1px solid #333; color: #bdbdbd; }
.vscode .model.current { background: #04395e; color: #fff; }
.vscode .model .tick { color: #4ec9b0; margin-right: 7px; }
.vscode .hint { margin-top: 12px; color: #8a8a8a; font-size: 11.5px; line-height: 1.45; }
"""


def vs_code_markup() -> str:
    return r"""
<div class="vscode">
  <div class="titlebar">
    <span class="light" style="background:#ff5f57"></span><span class="light" style="background:#febc2e"></span><span class="light" style="background:#28c840"></span>
    <span class="title">FREE_YOUTUBE_53 — Visual Studio Code</span>
  </div>
  <div class="body">
    <div class="models">
      <div class="model-head"><span>Gemini (Cloudflare)</span><span>⌄</span></div>
      <div class="model current"><span class="tick">✓</span>gemini-2.5-flash</div>
      <div class="model">gemini-2.5-pro</div>
      <div class="model">gemini-2.5-flash-lite</div>
    </div>
    <div class="hint">Модели Worker появляются в списке моделей Copilot Chat.</div>
  </div>
</div>
"""


def render_common(tmp: Path) -> None:
    popup = Image.open(EXTENSION_POPUP).crop((768, 40, 1185, 620))
    popup_path = tmp / 'popup-top.png'
    popup.save(popup_path)

    html = Template(r"""<!doctype html>
<html lang="ru"><meta charset="utf-8"><style>
$base
$mac
$common
</style>
<div class="rail">
  <div class="brand">
    <img src="$icon" alt="">
    <div><div class="name">FREE YOUTUBE</div><div class="sub">весь набор</div></div>
  </div>
  <h1>Браузер, меню-бар<br><span class="dim">и VS Code</span></h1>
  <p class="lead">Одно приложение поднимает прокси — расширения и Copilot Chat пользуются им без ручной настройки.</p>
</div>
<div class="cards">
  <div class="card"><h3>Браузер</h3><img class="popup" src="$popup" alt=""></div>
  <div class="card"><h3>Меню-бар</h3><div class="panel-menu">$menu</div></div>
  <div class="card"><h3>VS Code</h3>$vscode</div>
</div>
</html>""").substitute(
        base=BASE_CSS, mac=MAC_CSS, common=COMMON_CSS, icon=data_uri(ICON_PATH),
        popup=data_uri(popup_path), menu=menu_items(True, 'Выключить прокси'),
        vscode=vs_code_markup(),
    )
    screenshot(html, 1280, 800, COMMON_OUT / '01-all-1280x800.png', tmp)


def main() -> None:
    DESKTOP_OUT.mkdir(parents=True, exist_ok=True)
    COMMON_OUT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='free-youtube-shots-') as raw:
        tmp = Path(raw)
        render_desktop(tmp)
        render_promo(
            tmp, DESKTOP_OUT / '03-promo-440x280.png',
            'Free 53', 'прокси в меню-баре', 'macOS · Windows · Linux',
        )
        render_common(tmp)
        render_promo(
            tmp, COMMON_OUT / '02-promo-440x280.png',
            'Free 53', 'браузер · меню-бар · VS Code', 'один прокси для всех приложений',
        )


ICON_PATH = Path(tempfile.mkdtemp(prefix='free-youtube-icons-')) / 'app-512.png'
TRAY_WHITE_ON_PATH = ICON_PATH.with_name('tray-white-on.png')
TRAY_WHITE_OFF_PATH = ICON_PATH.with_name('tray-white-off.png')


def white_tray(enabled: bool) -> Image.Image:
    """Белая версия template-иконки: на тёмном меню-баре macOS рисует её так же."""
    image = icons.tray_image(enabled, 44)
    white = Image.new('RGBA', image.size, (255, 255, 255, 255))
    white.putalpha(image.getchannel('A'))
    return white


def prepare_icons() -> None:
    icons.app_icon(512).save(ICON_PATH)
    white_tray(True).save(TRAY_WHITE_ON_PATH)
    white_tray(False).save(TRAY_WHITE_OFF_PATH)


if __name__ == '__main__':
    try:
        prepare_icons()
        main()
    finally:
        shutil.rmtree(ICON_PATH.parent, ignore_errors=True)
