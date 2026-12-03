"""Gera os ícones da PWA sem depender de nenhuma biblioteca de imagem.

Executar da raiz do repositorio:

    python scripts/make_icons.py

Desenho: cesta de supermercado em cima de um quadrado arredondado verde-garrafa,
com uma faixa tangerina -- as mesmas cores da interface. Renderiza em 4x e
reduz por media (supersampling), que e o que da a borda suave sem precisar de
PIL/Pillow instalado.
"""

from __future__ import annotations

import math
import struct
import zlib
from pathlib import Path

OUT_DIR = Path(__file__).resolve().parents[1] / "frontend" / "icons"
SIZES = {"icon-180.png": 180, "icon-192.png": 192, "icon-512.png": 512}

GREEN = (11, 107, 79)
PAPER = (244, 241, 234)
TANGERINE = (194, 65, 12)

SS = 4  # fator de supersampling


def rounded_rect(x: float, y: float, w: float, h: float, r: float) -> bool:
    """True se (x, y) esta dentro do retangulo arredondado de origem (0,0)."""
    if x < 0 or y < 0 or x > w or y > h:
        return False
    cx = min(max(x, r), w - r)
    cy = min(max(y, r), h - r)
    return (x - cx) ** 2 + (y - cy) ** 2 <= r * r


def draw(size: int) -> bytes:
    n = size * SS
    # Acumuladores em float para a media do downsample.
    canvas = [[(0, 0, 0, 0)] * n for _ in range(n)]

    radius = n * 0.22

    # Geometria da cesta, em fracoes do lado.
    cx = n * 0.5
    handle_cy = n * 0.44
    handle_r = n * 0.145
    handle_t = n * 0.052

    body_top = n * 0.455
    body_bottom = n * 0.745
    body_half_top = n * 0.255
    body_half_bottom = n * 0.165

    stripe_top = n * 0.56
    stripe_bottom = n * 0.625

    for py in range(n):
        y = py + 0.5
        row = canvas[py]
        for px in range(n):
            x = px + 0.5

            if not rounded_rect(x, y, n, n, radius):
                continue

            color = GREEN

            # Alca: metade superior de um anel.
            if y <= handle_cy:
                d = math.hypot(x - cx, y - handle_cy)
                if handle_r - handle_t / 2 <= d <= handle_r + handle_t / 2:
                    color = PAPER

            # Corpo: trapezio invertido.
            if body_top <= y <= body_bottom:
                t = (y - body_top) / (body_bottom - body_top)
                half = body_half_top + (body_half_bottom - body_half_top) * t
                if abs(x - cx) <= half:
                    color = TANGERINE if stripe_top <= y <= stripe_bottom else PAPER

            row[px] = (color[0], color[1], color[2], 255)

    # Downsample por media simples.
    out = bytearray()
    for oy in range(size):
        out.append(0)  # filtro "None" da linha
        for ox in range(size):
            r = g = b = a = 0
            for dy in range(SS):
                row = canvas[oy * SS + dy]
                for dx in range(SS):
                    pixel = row[ox * SS + dx]
                    r += pixel[0] * pixel[3]
                    g += pixel[1] * pixel[3]
                    b += pixel[2] * pixel[3]
                    a += pixel[3]
            total = SS * SS
            if a == 0:
                out.extend((0, 0, 0, 0))
            else:
                out.extend((r // a, g // a, b // a, a // total))
    return bytes(out)


def chunk(tag: bytes, data: bytes) -> bytes:
    return (
        struct.pack(">I", len(data))
        + tag
        + data
        + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    )


def write_png(path: Path, size: int, raw: bytes) -> None:
    header = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)  # RGBA, 8 bits
    png = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(raw, 9))
        + chunk(b"IEND", b"")
    )
    path.write_bytes(png)


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for name, size in SIZES.items():
        write_png(OUT_DIR / name, size, draw(size))
        print(f"{name}: {size}x{size}")


if __name__ == "__main__":
    main()
