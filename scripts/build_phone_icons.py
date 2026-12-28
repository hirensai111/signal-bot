"""Draw the phone app's PNG icons from the logo (dark tile, two yellow candles, a mouth).

    python scripts/build_phone_icons.py

Writes into signal_bot/phone/static/: icon-192.png, icon-512.png (rounded tile),
icon-maskable-512.png (full bleed, logo inside Android's safe zone) and
apple-touch-icon.png (180 px, full bleed: iOS rounds the corners itself).
The shapes match icon.svg, drawn on a 64-unit grid.
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parents[1] / "signal_bot" / "phone" / "static"
TILE, EDGE, ACC = (20, 24, 31, 255), (38, 45, 56, 255), (255, 212, 0, 255)
SS = 4  # supersampling for smooth edges


def draw(size: int, rounded: bool, scale: float = 1.0) -> Image.Image:
    big = size * SS
    img = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    u = big / 64  # one logo unit in pixels
    if rounded:
        d.rounded_rectangle(
            [1 * u, 1 * u, 63 * u, 63 * u],
            radius=15 * u,
            fill=TILE,
            outline=EDGE,
            width=round(2 * u),
        )
    else:
        d.rectangle([0, 0, big, big], fill=TILE)
    c = 32 * u

    def p(x: float, y: float) -> tuple[float, float]:
        return (c + (x - 32) * u * scale, c + (y - 32) * u * scale)

    def wick(x: float, y0: float, y1: float) -> None:
        w = 3.4 * u * scale
        (ax, ay), (_, by) = p(x, y0), p(x, y1)
        d.rounded_rectangle(
            [ax - w / 2, ay - w / 2, ax + w / 2, by + w / 2], radius=w / 2, fill=ACC
        )

    def box(x: float, y: float, w: float, h: float, r: float) -> None:
        (ax, ay), (bx, by) = p(x, y), p(x + w, y + h)
        d.rounded_rectangle([ax, ay, bx, by], radius=r * u * scale, fill=ACC)

    wick(23, 21, 46)
    wick(41, 13, 41)
    box(17, 27, 12, 14, 3.2)
    box(35, 18, 12, 17, 3.2)
    box(23, 50, 18, 3.6, 1.8)
    return img.resize((size, size), Image.LANCZOS)


def main() -> None:
    draw(192, True).save(OUT / "icon-192.png")
    draw(512, True).save(OUT / "icon-512.png")
    draw(512, False, scale=0.78).save(OUT / "icon-maskable-512.png")
    draw(180, False, scale=0.86).save(OUT / "apple-touch-icon.png")
    # the iPhone app's icon (ios/SignalBot): full bleed and opaque, iOS rounds the corners
    ios = OUT.parents[2] / "ios" / "SignalBot" / "Resources"
    ios.mkdir(parents=True, exist_ok=True)
    draw(1024, False, scale=0.86).convert("RGB").save(ios / "AppIcon.png")
    print("wrote icons to", OUT, "and", ios)


if __name__ == "__main__":
    main()
