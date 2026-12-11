"""Gera o ícone multi-resolução static/nortepdv.ico com a bússola oficial do NortePDV."""

from __future__ import annotations

from pathlib import Path
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
OUT_ICO = ROOT / "static" / "nortepdv.ico"


def render_compass(size: int = 512) -> Image.Image:
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    pad = int(size * 0.05)
    radius = int(size * 0.22)
    # Fundo Esmeralda Profundo (#003B2F) com borda sutil menta (#C8F2E4)
    draw.rounded_rectangle(
        [pad, pad, size - pad, size - pad],
        radius=radius,
        fill=(0, 59, 47, 255),
        outline=(200, 242, 228, 220),
        width=max(2, int(size * 0.025)),
    )

    # Seta/bússola apontando para o Norte (mesmo polígono do icon.svg: 12,2 -> 19,21 -> 12,17 -> 5,21)
    def pt(x24: float, y24: float) -> tuple[float, float]:
        margin = size * 0.16
        span = size - 2 * margin
        return (margin + (x24 / 24.0) * span, margin + (y24 / 24.0) * span)

    top = pt(12, 2.2)
    right = pt(19.2, 21.0)
    mid = pt(12, 16.8)
    left = pt(4.8, 21.0)

    # Metade esquerda branco puro, metade direita menta suave para efeito tridimensional limpo
    draw.polygon([top, mid, left], fill=(255, 255, 255, 255))
    draw.polygon([top, right, mid], fill=(200, 242, 228, 255))
    draw.line([top, right, mid, left, top], fill=(255, 255, 255, 255), width=max(2, int(size * 0.02)))
    return img


def main() -> None:
    base = render_compass(512)
    OUT_ICO.parent.mkdir(parents=True, exist_ok=True)
    base.save(
        OUT_ICO,
        format="ICO",
        sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )
    print(f"ICO_OK: {OUT_ICO} ({OUT_ICO.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
