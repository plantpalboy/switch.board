"""The tray icon: a brass jack on walnut with a lamp in the middle, coloured by who holds the GPU."""
from __future__ import annotations

from PIL import Image, ImageDraw, ImageFilter

from . import theme


def make_icon(color: str = "green", size: int = 64) -> Image.Image:
    lamp = theme.HOLDER_COLORS.get(color, theme.HOLDER_COLORS["grey"])
    s = size * 4  # draw big, shrink for smooth edges
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    pad = s // 16
    d.rounded_rectangle([pad, pad, s - pad, s - pad], radius=s // 6, fill=theme.WALNUT, outline=theme.WALNUT_DARK,
                        width=s // 32)
    for i in range(5):  # a little wood grain
        y = pad + (i + 1) * (s - 2 * pad) // 6
        d.arc([pad - s // 3, y - s // 10, s + s // 3, y + s // 10], 200, 340, fill=theme.WALNUT_GRAIN, width=s // 64)
    c = s // 2
    r_ring = int(s * 0.34)
    d.ellipse([c - r_ring, c - r_ring, c + r_ring, c + r_ring], fill=theme.BRASS, outline=theme.BRASS_DARK,
              width=s // 24)
    r_in = int(s * 0.24)
    d.ellipse([c - r_in, c - r_in, c + r_in, c + r_in], fill=theme.JACK_HOLE)
    glow = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    r_glow = int(s * 0.22)
    gd.ellipse([c - r_glow, c - r_glow, c + r_glow, c + r_glow], fill=lamp)
    glow = glow.filter(ImageFilter.GaussianBlur(s // 24))
    img.alpha_composite(glow)
    r_lamp = int(s * 0.15)
    d = ImageDraw.Draw(img)
    d.ellipse([c - r_lamp, c - r_lamp, c + r_lamp, c + r_lamp], fill=lamp)
    hl = r_lamp // 2
    d.ellipse([c - hl - s // 40, c - hl - s // 40, c - s // 40, c - s // 40], fill=(255, 255, 255, 120))
    return img.resize((size, size), Image.LANCZOS)
