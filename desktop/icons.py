"""Иконки приложения: монохромная для меню-бара и цветная для бандла.

Иконка в меню-баре рисуется как template image: macOS игнорирует цвет пикселей
и берёт только альфу, поэтому одна и та же картинка корректно смотрится и в
светлой, и в тёмной теме.
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw

SUPERSAMPLE = 4


def _shield_mask(size: int) -> Image.Image:
    mask = Image.new('L', (size, size), 0)
    draw = ImageDraw.Draw(mask)
    margin = size * 0.09
    left, right = margin, size - margin
    top = size * 0.06
    shoulder = size * 0.58
    radius = int(size * 0.14)
    draw.rounded_rectangle([left, top, right, shoulder], radius=radius, fill=255)
    draw.polygon(
        [(left, shoulder - radius * 0.6),
         (right, shoulder - radius * 0.6),
         (size / 2, size * 0.95)],
        fill=255,
    )
    return mask


def _play_mask(size: int) -> Image.Image:
    mask = Image.new('L', (size, size), 0)
    draw = ImageDraw.Draw(mask)
    cx, cy = size * 0.53, size * 0.47
    half_w, half_h = size * 0.145, size * 0.185
    draw.polygon(
        [(cx - half_w, cy - half_h), (cx - half_w, cy + half_h), (cx + half_w * 1.15, cy)],
        fill=255,
    )
    return mask


def _slash_mask(size: int) -> Image.Image:
    mask = Image.new('L', (size, size), 0)
    draw = ImageDraw.Draw(mask)
    width = int(size * 0.115)
    draw.line([(size * 0.20, size * 0.80), (size * 0.80, size * 0.20)], fill=255, width=width)
    for x, y in ((size * 0.20, size * 0.80), (size * 0.80, size * 0.20)):
        draw.ellipse([x - width / 2, y - width / 2, x + width / 2, y + width / 2], fill=255)
    return mask


def tray_image(enabled: bool, size: int = 22) -> Image.Image:
    """Иконка меню-бара: включённый прокси — чёрный щит со play, выключенный — серый со слэшем."""
    canvas = size * SUPERSAMPLE
    mask = _shield_mask(canvas)
    mask = ImageChops.subtract(mask, _play_mask(canvas) if enabled else _slash_mask(canvas))
    mask = mask.resize((size, size), Image.LANCZOS)

    if not enabled:
        mask = mask.point(lambda value: value * 105 // 255)

    image = Image.new('RGBA', (size, size), (0, 0, 0, 0))
    image.putalpha(mask)
    return image


def app_icon(size: int = 1024) -> Image.Image:
    """Цветная иконка бандла: щит с play на градиентном фоне."""
    top_color, bottom_color = (32, 74, 214), (112, 44, 196)
    background = Image.new('RGBA', (size, size), (0, 0, 0, 0))
    for y in range(size):
        ratio = y / max(size - 1, 1)
        color = tuple(
            int(top + (bottom - top) * ratio)
            for top, bottom in zip(top_color, bottom_color)
        )
        ImageDraw.Draw(background).line([(0, y), (size, y)], fill=color + (255,))

    rounded = Image.new('L', (size, size), 0)
    ImageDraw.Draw(rounded).rounded_rectangle(
        [0, 0, size - 1, size - 1], radius=int(size * 0.225), fill=255)
    background.putalpha(rounded)

    inner = int(size * 0.58)
    offset = (size - inner) // 2
    shield = _shield_mask(inner * SUPERSAMPLE // 1).resize((inner, inner), Image.LANCZOS)
    shape = Image.new('RGBA', (size, size), (255, 255, 255, 0))
    shape.paste((255, 255, 255, 255), (offset, offset), shield)

    play = _play_mask(inner * SUPERSAMPLE).resize((inner, inner), Image.LANCZOS)
    hole = Image.new('L', (size, size), 0)
    hole.paste(play, (offset, offset))

    play_layer = Image.new('RGBA', (size, size), (0, 0, 0, 0))
    play_layer.paste((46, 204, 113, 255), (0, 0), hole)

    icon = Image.alpha_composite(background, shape)
    return Image.alpha_composite(icon, play_layer)


def write_icns(path: Path, size: int = 1024) -> Path:
    """Собирает .icns через iconutil (только macOS)."""
    if sys.platform != 'darwin':
        raise RuntimeError('iconutil есть только в macOS')

    path.parent.mkdir(parents=True, exist_ok=True)
    image = app_icon(size)
    with tempfile.TemporaryDirectory() as tmp:
        iconset = Path(tmp) / 'icon.iconset'
        iconset.mkdir()
        for base in (16, 32, 128, 256, 512):
            for scale, suffix in ((1, ''), (2, '@2x')):
                edge = base * scale
                name = 'icon_{}x{}{}.png'.format(base, base, suffix)
                image.resize((edge, edge), Image.LANCZOS).save(iconset / name)
        subprocess.run(
            ['iconutil', '-c', 'icns', str(iconset), '-o', str(path)], check=True)
    return path


if __name__ == '__main__':
    target = Path(sys.argv[1] if len(sys.argv) > 1 else 'icon.icns')
    write_icns(target)
    print(target)
