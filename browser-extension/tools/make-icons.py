#!/usr/bin/env python3
"""Генерирует иконки расширения (16/32/48/128) без сторонних библиотек."""
import os
import struct
import zlib

OUT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'src', 'icons')
SIZES = (16, 32, 48, 128)
SS = 4  # суперсэмплинг для сглаживания

BG = (196, 48, 43)      # #c4302b
FG = (255, 255, 255)


def rounded_alpha(x, y, size, radius):
    """1.0 внутри скруглённого квадрата, 0.0 снаружи (координаты в пикселях)."""
    r = radius
    cx = min(max(x, r), size - r)
    cy = min(max(y, r), size - r)
    dx = x - cx
    dy = y - cy
    return 1.0 if dx * dx + dy * dy <= r * r else 0.0


def inside_triangle(x, y, size):
    """Равнобедренный треугольник «play» справа от центра."""
    left = size * 0.34
    right = size * 0.74
    top = size * 0.26
    bottom = size * 0.74
    if x < left or x > right:
        return False
    # на каждом x допустимый вертикальный отрезок сужается к правому краю
    t = (x - left) / (right - left)
    half = (bottom - top) / 2 * (1 - t)
    mid = (top + bottom) / 2
    return mid - half <= y <= mid + half


def render(size):
    pixels = []
    for py in range(size):
        row = []
        for px in range(size):
            bg_hits = 0
            fg_hits = 0
            for sy in range(SS):
                for sx in range(SS):
                    x = px + (sx + 0.5) / SS
                    y = py + (sy + 0.5) / SS
                    if rounded_alpha(x, y, size, size * 0.22) == 0:
                        continue
                    bg_hits += 1
                    if inside_triangle(x, y, size):
                        fg_hits += 1
            total = SS * SS
            if bg_hits == 0:
                row.append((0, 0, 0, 0))
                continue
            alpha = int(round(255 * bg_hits / total))
            color = FG if fg_hits * 2 > bg_hits else BG
            row.append((color[0], color[1], color[2], alpha))
        pixels.append(row)
    return pixels


def write_png(path, pixels):
    height = len(pixels)
    width = len(pixels[0])
    raw = bytearray()
    for row in pixels:
        raw.append(0)
        for r, g, b, a in row:
            raw.extend((r, g, b, a))

    def chunk(tag, data):
        body = tag + data
        return struct.pack('>I', len(data)) + body + struct.pack('>I', zlib.crc32(body) & 0xFFFFFFFF)

    ihdr = struct.pack('>IIBBBBB', width, height, 8, 6, 0, 0, 0)
    with open(path, 'wb') as fh:
        fh.write(b'\x89PNG\r\n\x1a\n')
        fh.write(chunk(b'IHDR', ihdr))
        fh.write(chunk(b'IDAT', zlib.compress(bytes(raw), 9)))
        fh.write(chunk(b'IEND', b''))


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    for size in SIZES:
        write_png(os.path.join(OUT_DIR, f'icon-{size}.png'), render(size))
        print(f'icon-{size}.png')


if __name__ == '__main__':
    main()
