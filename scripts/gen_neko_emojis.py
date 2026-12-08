#!/usr/bin/env python3
"""Generate 160x160 main Neko GIFs (16 activities/emotions) and 52x52 multi-color mini kitten GIFs."""

import colorsys
import json
import math
import os
from pathlib import Path
from PIL import Image, ImageDraw

ASSETS_ROOT = Path(
    os.environ.get(
        "NEKO_ASSETS_DIR",
        str(Path.home() / ".gemini" / "config" / "plugins" / "gemini-neko-cockpit" / "assets"),
    )
)
SRC_DIR = ASSETS_ROOT / "frames"
SKIN_HETERO_DIR = ASSETS_ROOT / "skins" / "heterochromia"
OUT_DIR = Path(__file__).resolve().parents[1] / "main" / "boards" / "bread-compact-wifi-lcd" / "neko_emojis"

CANVAS_SIZE = 160
SPRITE_BASE_SIZE = 140
ANCHOR_Y = 158

MINI_CANVAS_SIZE = 52
MINI_SPRITE_SIZE = 44
MINI_ANCHOR_Y = 51

TRANS_INDEX = 255


def load_sprites():
    sprites = {}
    for name in ("idle", "eat", "grin", "wait", "xd"):
        p = SRC_DIR / f"{name}.webp"
        if not p.exists():
            raise FileNotFoundError(f"Missing sprite: {p}")
        sprites[name] = Image.open(p).convert("RGBA")

    for name in ("idle", "grin"):
        hp = SKIN_HETERO_DIR / f"{name}.webp"
        if hp.exists():
            sprites[f"hetero_{name}"] = Image.open(hp).convert("RGBA")
        else:
            sprites[f"hetero_{name}"] = sprites[name]
    return sprites


def render_sprite_frame(
    sprite: Image.Image,
    sx: float = 1.0,
    sy: float = 1.0,
    dx: float = 0.0,
    dy: float = 0.0,
    angle_deg: float = 0.0,
    overlay_fn=None,
    canvas_size: int = CANVAS_SIZE,
    base_size: int = SPRITE_BASE_SIZE,
    anchor_y: int = ANCHOR_Y,
) -> Image.Image:
    """Render one RGBA frame with squash/stretch anchored at bottom-center."""
    w = max(8, int(round(base_size * sx)))
    h = max(8, int(round(base_size * sy)))
    resized = sprite.resize((w, h), Image.Resampling.LANCZOS)
    if abs(angle_deg) > 0.05:
        resized = resized.rotate(
            angle_deg,
            resample=Image.Resampling.BICUBIC,
            expand=True,
        )

    canvas = Image.new("RGBA", (canvas_size, canvas_size), (0, 0, 0, 0))
    px = int(round((canvas_size - resized.width) / 2.0 + dx))
    py = int(round(anchor_y - resized.height + dy))
    canvas.alpha_composite(resized, (px, py))

    if overlay_fn is not None:
        overlay_fn(canvas)

    return canvas


def draw_four_point_star(draw: ImageDraw.ImageDraw, cx: float, cy: float, r: float, color):
    r_in = r * 0.34
    pts = [
        (cx, cy - r),
        (cx + r_in, cy - r_in),
        (cx + r, cy),
        (cx + r_in, cy + r_in),
        (cx, cy + r),
        (cx - r_in, cy + r_in),
        (cx - r, cy),
        (cx - r_in, cy - r_in),
    ]
    draw.polygon(pts, fill=color)


def draw_heart(draw: ImageDraw.ImageDraw, cx: float, cy: float, s: float, color):
    r = s * 0.45
    draw.ellipse((cx - s * 0.72, cy - r, cx - s * 0.72 + 2 * r, cy + r), fill=color)
    draw.ellipse((cx + s * 0.72 - 2 * r, cy - r, cx + s * 0.72, cy + r), fill=color)
    draw.polygon(
        [
            (cx - s * 0.72, cy + r * 0.15),
            (cx + s * 0.72, cy + r * 0.15),
            (cx, cy + s * 1.15),
        ],
        fill=color,
    )


def draw_z(draw: ImageDraw.ImageDraw, x: float, y: float, size: float, color):
    t = max(2, int(round(size * 0.22)))
    draw.line([(x, y), (x + size, y), (x, y + size), (x + size, y + size)], fill=color, width=t)


def draw_fish_prop(draw: ImageDraw.ImageDraw, cx: float, cy: float, scale: float = 1.0):
    s = scale
    # Tail fin
    draw.polygon(
        [(cx + 10 * s, cy), (cx + 19 * s, cy - 7 * s), (cx + 19 * s, cy + 7 * s)],
        fill=(96, 165, 250, 245),
        outline=(30, 58, 138, 255),
    )
    # Body
    draw.ellipse(
        (cx - 14 * s, cy - 7 * s, cx + 12 * s, cy + 7 * s),
        fill=(147, 197, 253, 255),
        outline=(30, 64, 175, 255),
    )
    # Belly highlight & grill stripes
    draw.ellipse((cx - 10 * s, cy, cx + 8 * s, cy + 5 * s), fill=(224, 242, 254, 230))
    for gx in (-4, 1, 6):
        draw.line([(cx + gx * s, cy - 4 * s), (cx + gx * s, cy + 2 * s)], fill=(59, 130, 246, 220), width=2)
    # Eye
    draw.ellipse((cx - 10 * s, cy - 3 * s, cx - 6 * s, cy + 1 * s), fill=(15, 23, 42, 255))


def draw_cake_prop(draw: ImageDraw.ImageDraw, cx: float, cy: float, bounce: float = 0.0):
    y = cy + bounce
    # Plate
    draw.ellipse((cx - 19, y + 6, cx + 19, y + 14), fill=(248, 250, 252, 245), outline=(203, 213, 225, 255))
    # Sponge & cream layers
    draw.rounded_rectangle((cx - 14, y - 8, cx + 14, y + 9), radius=4, fill=(253, 224, 171, 255))
    draw.rectangle((cx - 14, y - 2, cx + 14, y + 3), fill=(249, 168, 212, 255))
    # Icing top
    draw.rounded_rectangle((cx - 15, y - 10, cx + 15, y - 3), radius=3, fill=(255, 241, 242, 255))
    # Strawberry on top
    draw.ellipse((cx - 5, y - 17, cx + 5, y - 8), fill=(244, 63, 94, 255))
    draw.polygon([(cx - 3, y - 18), (cx + 3, y - 18), (cx, y - 15)], fill=(74, 222, 128, 255))


def draw_milktea_prop(draw: ImageDraw.ImageDraw, cx: float, cy: float, tilt: float = 0.0):
    # Cup body
    draw.polygon(
        [(cx - 11, cy - 14), (cx + 11, cy - 14), (cx + 8, cy + 14), (cx - 8, cy + 14)],
        fill=(245, 208, 169, 245),
        outline=(146, 64, 14, 255),
    )
    # Cream cap
    draw.rounded_rectangle((cx - 12, cy - 17, cx + 12, cy - 11), radius=3, fill=(255, 251, 235, 255))
    # Straw
    draw.line([(cx + 2, cy - 14), (cx + 8 + tilt, cy - 28)], fill=(244, 114, 182, 255), width=4)
    # Tapioca boba pearls at bottom
    for bx, by in [(-5, 9), (-1, 10), (4, 9), (-3, 5), (2, 6)]:
        draw.ellipse((cx + bx - 2, cy + by - 2, cx + bx + 2, cy + by + 2), fill=(69, 26, 3, 255))


def draw_dumbbell_prop(draw: ImageDraw.ImageDraw, cx: float, cy: float):
    draw.rectangle((cx - 9, cy - 2, cx + 9, cy + 2), fill=(148, 163, 184, 255))
    draw.rounded_rectangle((cx - 14, cy - 7, cx - 7, cy + 7), radius=2, fill=(56, 189, 248, 255), outline=(14, 116, 144, 255))
    draw.rounded_rectangle((cx + 7, cy - 7, cx + 14, cy + 7), radius=2, fill=(56, 189, 248, 255), outline=(14, 116, 144, 255))


def draw_tablet_prop(draw: ImageDraw.ImageDraw, cx: float, cy: float, frame_idx: int):
    # Tablet bezel
    draw.rounded_rectangle((cx - 21, cy - 14, cx + 21, cy + 14), radius=4, fill=(30, 27, 75, 255), outline=(167, 139, 250, 255))
    # Screen cycling bright anime colors
    palette = [
        ((244, 114, 182, 255), (253, 224, 71, 255)),
        ((56, 189, 248, 255), (192, 132, 252, 255)),
        ((167, 139, 250, 255), (248, 113, 113, 255)),
        ((52, 211, 153, 255), (250, 204, 21, 255)),
    ]
    c1, c2 = palette[frame_idx % len(palette)]
    draw.rounded_rectangle((cx - 17, cy - 10, cx + 17, cy + 10), radius=2, fill=c1)
    draw_four_point_star(draw, cx - 5 + (frame_idx % 3) * 4, cy, 5.5, c2)


def draw_popcorn_prop(draw: ImageDraw.ImageDraw, cx: float, cy: float):
    draw.polygon([(cx - 10, cy - 4), (cx + 10, cy - 4), (cx + 8, cy + 12), (cx - 8, cy + 12)], fill=(239, 68, 68, 255))
    for sx in (-4, 2):
        draw.rectangle((cx + sx, cy - 4, cx + sx + 3, cy + 12), fill=(255, 255, 255, 245))
    for px, py in [(-6, -6), (0, -8), (6, -6), (-2, -4), (4, -4)]:
        draw.ellipse((cx + px - 4, cy + py - 4, cx + px + 4, cy + py + 4), fill=(254, 240, 138, 255))


def draw_gamepad_prop(draw: ImageDraw.ImageDraw, cx: float, cy: float, idx: int):
    # Grips & body
    draw.ellipse((cx - 24, cy - 6, cx - 6, cy + 12), fill=(49, 46, 129, 255), outline=(167, 139, 250, 255))
    draw.ellipse((cx + 6, cy - 6, cx + 24, cy + 12), fill=(49, 46, 129, 255), outline=(167, 139, 250, 255))
    draw.rounded_rectangle((cx - 18, cy - 9, cx + 18, cy + 7), radius=6, fill=(67, 56, 202, 255), outline=(196, 181, 253, 255))
    # D-pad
    draw.rectangle((cx - 14, cy - 3, cx - 8, cy + 1), fill=(226, 232, 240, 255))
    draw.rectangle((cx - 12, cy - 5, cx - 10, cy + 3), fill=(226, 232, 240, 255))
    # ABXY glowing buttons
    b1 = (244, 114, 182, 255) if idx % 2 == 0 else (253, 224, 71, 255)
    b2 = (56, 189, 248, 255) if idx % 2 == 1 else (74, 222, 128, 255)
    draw.ellipse((cx + 8, cy - 5, cx + 12, cy - 1), fill=b1)
    draw.ellipse((cx + 13, cy - 2, cx + 17, cy + 2), fill=b2)
    draw.ellipse((cx + 8, cy + 1, cx + 12, cy + 5), fill=(192, 132, 252, 255))


def draw_music_note(draw: ImageDraw.ImageDraw, cx: float, cy: float, s: float, color):
    draw.ellipse((cx - s * 0.7, cy, cx + s * 0.2, cy + s * 0.7), fill=color)
    draw.line([(cx + s * 0.1, cy + s * 0.35), (cx + s * 0.1, cy - s * 1.1)], fill=color, width=max(2, int(round(s * 0.24))))
    draw.line([(cx + s * 0.1, cy - s * 1.1), (cx + s * 0.85, cy - s * 0.7)], fill=color, width=max(2, int(round(s * 0.24))))


def recolor_kitten_sprite(im: Image.Image, mode: str) -> Image.Image:
    """Recolor purple/violet hair & ears while preserving face skin, eyes, and white highlights."""
    if mode == "hetero":
        return im.copy()
    out = im.convert("RGBA")
    px = out.load()
    w, h = out.size
    for y in range(h):
        for x in range(w):
            r, g, b, a = px[x, y]
            if a < 32:
                continue
            hue, sat, val = colorsys.rgb_to_hsv(r / 255.0, g / 255.0, b / 255.0)
            # Original hair/ear hue cluster sits around 205deg..315deg (0.569..0.875)
            if 0.56 <= hue <= 0.88 and sat > 0.14 and val > 0.12:
                if mode == "sakura":
                    nh, ns, nv = 0.94, min(1.0, sat * 0.92), min(1.0, val * 1.10)
                elif mode == "mint":
                    nh, ns, nv = 0.45, min(1.0, sat * 0.90), min(1.0, val * 1.08)
                elif mode == "orange":
                    nh, ns, nv = 0.08, min(1.0, sat * 1.04), min(1.0, val * 1.14)
                elif mode == "sky":
                    nh, ns, nv = 0.56, min(1.0, sat * 0.96), min(1.0, val * 1.08)
                elif mode == "cream":
                    nh, ns, nv = hue, sat * 0.14, min(1.0, val * 1.15 + 0.14)
                else:
                    continue
                nr, ng, nb = colorsys.hsv_to_rgb(nh, ns, nv)
                px[x, y] = (int(nr * 255), int(ng * 255), int(nb * 255), a)
    return out


def rgba_to_gif_palette_frame(rgba: Image.Image) -> Image.Image:
    """Quantize RGBA frame to 255 colors + index 255 transparent for gifdec.c."""
    rgba = rgba.convert("RGBA")
    alpha = rgba.getchannel("A")
    bg = Image.new("RGBA", rgba.size, (32, 24, 52, 255))
    comp = Image.alpha_composite(bg, rgba).convert("RGB")

    q = comp.quantize(colors=255, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.FLOYDSTEINBERG)
    pal = q.getpalette() or []
    if len(pal) < 768:
        pal = pal + [0] * (768 - len(pal))
    pal[TRANS_INDEX * 3 : TRANS_INDEX * 3 + 3] = [0, 0, 0]

    idx_bytes = bytearray(q.tobytes())
    a_bytes = alpha.tobytes()
    for i, a in enumerate(a_bytes):
        if a < 110:
            idx_bytes[i] = TRANS_INDEX

    out = Image.frombytes("P", rgba.size, bytes(idx_bytes))
    out.putpalette(pal[:768])
    out.info["transparency"] = TRANS_INDEX
    return out


def save_gif(path: Path, rgba_frames: list[Image.Image], duration_ms: int):
    p_frames = [rgba_to_gif_palette_frame(f) for f in rgba_frames]
    p_frames[0].save(
        path,
        format="GIF",
        save_all=True,
        append_images=p_frames[1:],
        duration=duration_ms,
        loop=0,
        disposal=2,
        transparency=TRANS_INDEX,
        background=TRANS_INDEX,
        optimize=False,
    )


def build_animations(sprites: dict[str, Image.Image]):
    anims = {}

    # 1. neko_idle.gif
    frames = []
    n = 14
    for i in range(n):
        t = 2.0 * math.pi * i / n
        s = math.sin(t)
        frames.append(
            render_sprite_frame(
                sprites["idle"],
                sx=1.0 - 0.015 * s,
                sy=1.0 + 0.025 * s,
                dy=-2.5 * (0.5 - 0.5 * math.cos(t)),
            )
        )
    anims["neko_idle.gif"] = (frames, 100)

    # 2. neko_eat.gif
    frames = []
    n = 10
    for i in range(n):
        t = 2.0 * math.pi * i / n
        use_eat = (i % 4) in (0, 1)
        spr = sprites["eat"] if use_eat else sprites["idle"]
        bounce = abs(math.sin(t))
        frames.append(
            render_sprite_frame(
                spr,
                sx=1.0 + (0.03 if use_eat else -0.02),
                sy=1.0 - (0.035 if use_eat else -0.025),
                dy=-3.5 * bounce,
                angle_deg=2.5 * math.sin(t),
            )
        )
    anims["neko_eat.gif"] = (frames, 110)

    # 3. neko_grin.gif
    frames = []
    n = 10
    for i in range(n):
        t = 2.0 * math.pi * i / n
        bounce = abs(math.sin(t))

        def overlay_grin(img, idx=i):
            d = ImageDraw.Draw(img)
            r1 = 5.0 + 4.5 * abs(math.sin(idx * 0.7))
            r2 = 4.0 + 4.0 * abs(math.cos(idx * 0.7))
            draw_four_point_star(d, 22, 26 - (idx % 3), r1, (253, 224, 71, 245))
            draw_four_point_star(d, 138, 34 - ((idx + 1) % 3), r2, (192, 132, 252, 245))

        frames.append(
            render_sprite_frame(
                sprites["grin"],
                sx=1.0 + 0.035 * (1.0 - bounce) - 0.02 * bounce,
                sy=1.0 - 0.045 * (1.0 - bounce) + 0.03 * bounce,
                dy=-6.0 * bounce,
                overlay_fn=overlay_grin,
            )
        )
    anims["neko_grin.gif"] = (frames, 90)

    # 4. neko_love.gif
    frames = []
    n = 12
    for i in range(n):
        t = 2.0 * math.pi * i / n
        spr = sprites["xd"] if i in (3, 4, 9, 10) else sprites["grin"]
        lift = (i % 6) * 4.5

        def overlay_love(img, idx=i, l=lift):
            d = ImageDraw.Draw(img)
            draw_heart(d, 24, 34 - l * 0.8, 7.0, (244, 114, 182, 245))
            draw_heart(d, 136, 40 - ((idx + 3) % 6) * 4.0, 6.0, (251, 113, 133, 240))

        frames.append(
            render_sprite_frame(
                spr,
                sx=1.0 - 0.02 * math.sin(t),
                sy=1.0 + 0.03 * math.sin(t),
                dy=-4.0 * abs(math.sin(t)),
                overlay_fn=overlay_love,
            )
        )
    anims["neko_love.gif"] = (frames, 95)

    # 5. neko_xd.gif
    xd_curve = [
        (1.08, 0.90, 0.0, 0.0),
        (1.06, 0.92, 0.0, 0.0),
        (0.95, 1.06, -6.5, -2.0),
        (0.97, 1.04, -5.0, 2.0),
        (1.03, 0.96, -1.0, 0.0),
        (0.99, 1.02, -3.0, -1.0),
        (1.01, 0.99, -0.5, 0.0),
        (1.00, 1.00, 0.0, 0.0),
        (1.00, 1.00, 0.0, 0.0),
        (1.02, 0.98, 0.0, 0.0),
    ]
    frames = []
    for i, (sx, sy, dy, ang) in enumerate(xd_curve):
        def overlay_xd(img, idx=i):
            if idx < 7:
                d = ImageDraw.Draw(img)
                spread = idx * 2.2
                draw_heart(d, 22, 28 - spread, 6.5, (244, 114, 182, 245))
                draw_four_point_star(d, 138, 30 - spread * 0.8, 7.0, (250, 204, 21, 245))

        frames.append(
            render_sprite_frame(
                sprites["xd"],
                sx=sx,
                sy=sy,
                dy=dy,
                angle_deg=ang,
                overlay_fn=overlay_xd,
            )
        )
    anims["neko_xd.gif"] = (frames, 80)

    # 6. neko_wait.gif
    frames = []
    n = 12
    for i in range(n):
        t = 2.0 * math.pi * i / n

        def overlay_wait(img, phase=t):
            d = ImageDraw.Draw(img)
            r = 5.5 + 3.5 * abs(math.sin(phase))
            draw_four_point_star(d, 136, 24, r, (245, 158, 11, 245))

        frames.append(
            render_sprite_frame(
                sprites["wait"],
                sx=1.0 - 0.015 * math.sin(t),
                sy=1.0 + 0.02 * math.sin(t),
                dy=-3.0 * abs(math.sin(t)),
                angle_deg=3.5 * math.sin(t),
                overlay_fn=overlay_wait,
            )
        )
    anims["neko_wait.gif"] = (frames, 100)

    # 7. neko_pout.gif
    frames = []
    dx_seq = [-3.0, 3.0, -2.5, 2.5, -1.5, 1.5, 0.0, 0.0, -1.5, 1.5]
    for i, dx in enumerate(dx_seq):
        spr = sprites["xd"] if i < 4 else sprites["wait"]

        def overlay_pout(img, idx=i):
            d = ImageDraw.Draw(img)
            drop_y = 20 + (idx % 5) * 3.0
            d.polygon([(136, drop_y - 7), (130, drop_y + 3), (142, drop_y + 3)], fill=(96, 165, 250, 240))
            d.ellipse((130, drop_y - 1, 142, drop_y + 9), fill=(96, 165, 250, 240))

        frames.append(
            render_sprite_frame(
                spr,
                sx=1.03,
                sy=0.96,
                dx=dx,
                dy=0.0,
                overlay_fn=overlay_pout,
            )
        )
    anims["neko_pout.gif"] = (frames, 85)

    # 8. neko_sleepy.gif
    frames = []
    n = 14
    for i in range(n):
        t = 2.0 * math.pi * i / n

        def overlay_sleep(img, idx=i):
            d = ImageDraw.Draw(img)
            shift = (idx % 7) * 2.5
            draw_z(d, 122, 34 - shift, 9, (196, 181, 253, 240))
            draw_z(d, 134, 20 - shift, 12, (167, 139, 250, 245))

        frames.append(
            render_sprite_frame(
                sprites["idle"],
                sx=1.02 - 0.015 * math.cos(t),
                sy=0.96 + 0.025 * math.cos(t),
                dy=2.0 + 1.5 * math.sin(t),
                angle_deg=-2.0 + 1.5 * math.sin(t),
                overlay_fn=overlay_sleep,
            )
        )
    anims["neko_sleepy.gif"] = (frames, 130)

    # --- 8 NEW DAILY ACTIVITY ANIMATIONS ---

    # 9. neko_eat_fish.gif: munching grilled fish + golden sparkles
    frames = []
    n = 10
    for i in range(n):
        t = 2.0 * math.pi * i / n
        use_eat = (i % 3) in (0, 1)
        spr = sprites["eat"] if use_eat else sprites["grin"]
        bounce = abs(math.sin(t))

        def overlay_fish(img, idx=i, b=bounce):
            d = ImageDraw.Draw(img)
            draw_fish_prop(d, 125 - (idx % 2) * 2, 126 - b * 4, scale=1.0 - 0.08 * (idx % 3))
            draw_four_point_star(d, 25, 32 - (idx % 4) * 2, 5.5 + 2.5 * b, (253, 224, 71, 245))

        frames.append(
            render_sprite_frame(
                spr,
                sx=1.0 + (0.03 if use_eat else -0.02),
                sy=1.0 - (0.035 if use_eat else -0.025),
                dy=-3.5 * bounce,
                angle_deg=2.2 * math.sin(t),
                overlay_fn=overlay_fish,
            )
        )
    anims["neko_eat_fish.gif"] = (frames, 105)

    # 10. neko_eat_cake.gif: strawberry cake + floating pink hearts
    frames = []
    n = 10
    for i in range(n):
        t = 2.0 * math.pi * i / n
        use_eat = (i % 2 == 0)
        spr = sprites["eat"] if use_eat else sprites["grin"]
        bounce = abs(math.sin(t))

        def overlay_cake(img, idx=i, b=bounce):
            d = ImageDraw.Draw(img)
            draw_cake_prop(d, 127, 131, bounce=-3.0 * b)
            draw_heart(d, 24, 38 - (idx % 5) * 3.5, 6.5, (244, 114, 182, 245))

        frames.append(
            render_sprite_frame(
                spr,
                sx=1.0 + 0.025 * math.cos(t),
                sy=1.0 - 0.03 * math.cos(t),
                dy=-4.0 * bounce,
                angle_deg=2.0 * math.sin(t),
                overlay_fn=overlay_cake,
            )
        )
    anims["neko_eat_cake.gif"] = (frames, 105)

    # 11. neko_milktea.gif: boba milk tea slurp + cute bubbles
    frames = []
    n = 10
    for i in range(n):
        t = 2.0 * math.pi * i / n
        spr = sprites["eat"] if (i % 4) in (0, 1) else sprites["grin"]
        bounce = abs(math.sin(t))

        def overlay_tea(img, idx=i, phase=t):
            d = ImageDraw.Draw(img)
            draw_milktea_prop(d, 130, 128 - 3.0 * abs(math.sin(phase)), tilt=1.5 * math.sin(phase))
            by = 42 - (idx % 5) * 4
            d.ellipse((20, by, 28, by + 8), fill=(249, 168, 212, 220))
            d.ellipse((32, by - 10, 38, by - 4), fill=(253, 224, 71, 225))

        frames.append(
            render_sprite_frame(
                spr,
                sx=1.0 - 0.02 * math.sin(t),
                sy=1.0 + 0.025 * math.sin(t),
                dy=-3.0 * bounce,
                angle_deg=3.0 * math.sin(t),
                overlay_fn=overlay_tea,
            )
        )
    anims["neko_milktea.gif"] = (frames, 105)

    # 12. neko_workout.gif: dumbbells pumping + energetic jump + sweatdrop
    frames = []
    n = 10
    for i in range(n):
        t = 2.0 * math.pi * i / n
        jump = abs(math.sin(t))
        spr = sprites["xd"] if jump > 0.72 else sprites["grin"]

        def overlay_workout(img, idx=i, j=jump):
            d = ImageDraw.Draw(img)
            pump = 18.0 * j
            draw_dumbbell_prop(d, 22, 120 - pump)
            draw_dumbbell_prop(d, 138, 120 - pump)
            drop_y = 22 + (idx % 4) * 3.0
            d.polygon([(136, drop_y - 6), (131, drop_y + 2), (141, drop_y + 2)], fill=(56, 189, 248, 240))
            d.ellipse((131, drop_y - 1, 141, drop_y + 7), fill=(56, 189, 248, 240))

        frames.append(
            render_sprite_frame(
                spr,
                sx=1.06 - 0.12 * jump,
                sy=0.93 + 0.12 * jump,
                dy=-11.0 * jump,
                angle_deg=3.5 * math.sin(t),
                overlay_fn=overlay_workout,
            )
        )
    anims["neko_workout.gif"] = (frames, 90)

    # 13. neko_anime.gif: watching anime tablet + popcorn bucket
    frames = []
    n = 12
    for i in range(n):
        t = 2.0 * math.pi * i / n
        spr = sprites["grin"] if (i % 6) < 4 else sprites["wait"]

        def overlay_anime(img, idx=i):
            d = ImageDraw.Draw(img)
            draw_tablet_prop(d, 30, 134, idx)
            draw_popcorn_prop(d, 134, 136 - (idx % 2) * 2)
            draw_four_point_star(d, 26, 28, 4.5 + 3.0 * (idx % 2), (192, 132, 252, 240))

        frames.append(
            render_sprite_frame(
                spr,
                sx=1.0 - 0.015 * math.sin(t),
                sy=1.0 + 0.02 * math.sin(t),
                dy=-2.5 * abs(math.sin(t)),
                angle_deg=2.0 * math.sin(t),
                overlay_fn=overlay_anime,
            )
        )
    anims["neko_anime.gif"] = (frames, 115)

    # 14. neko_gaming.gif: excited game controller mashing + sparks
    frames = []
    n = 10
    for i in range(n):
        t = 2.0 * math.pi * i / n
        spr = sprites["xd"] if (i % 3) == 0 else sprites["grin"]
        shake = 3.5 * math.sin(t * 2.0)

        def overlay_gaming(img, idx=i, sh=shake):
            d = ImageDraw.Draw(img)
            draw_gamepad_prop(d, 80 + sh * 0.6, 139 - (idx % 2) * 2, idx)
            draw_four_point_star(d, 22, 32 - (idx % 3) * 2, 5.5 + (idx % 2) * 2.5, (250, 204, 21, 245))
            draw_four_point_star(d, 138, 28 - ((idx + 1) % 3) * 2, 5.0 + ((idx + 1) % 2) * 2.5, (56, 189, 248, 245))

        frames.append(
            render_sprite_frame(
                spr,
                sx=1.0 + 0.03 * math.sin(t * 2.0),
                sy=1.0 - 0.03 * math.sin(t * 2.0),
                dx=shake,
                dy=-4.5 * abs(math.sin(t)),
                angle_deg=3.5 * math.cos(t * 2.0),
                overlay_fn=overlay_gaming,
            )
        )
    anims["neko_gaming.gif"] = (frames, 90)

    # 15. neko_music.gif: rhythmic groove + floating music notes
    frames = []
    n = 12
    for i in range(n):
        t = 2.0 * math.pi * i / n
        spr = sprites["grin"] if (i % 4) != 3 else sprites["idle"]

        def overlay_music(img, idx=i):
            d = ImageDraw.Draw(img)
            l1 = (idx % 6) * 4.0
            l2 = ((idx + 3) % 6) * 4.0
            draw_music_note(d, 22, 46 - l1, 8.5, (244, 114, 182, 245))
            draw_music_note(d, 134, 48 - l2, 9.0, (167, 139, 250, 245))

        frames.append(
            render_sprite_frame(
                spr,
                sx=1.0 - 0.025 * math.cos(t),
                sy=1.0 + 0.03 * math.cos(t),
                dy=-4.0 * abs(math.sin(t)),
                angle_deg=5.0 * math.sin(t),
                overlay_fn=overlay_music,
            )
        )
    anims["neko_music.gif"] = (frames, 100)

    # 16. neko_stretch.gif: big cozy cat stretch
    stretch_curve = [
        (1.00, 1.00, 0.0, 0.0, "idle"),
        (0.96, 1.05, -2.0, -1.5, "idle"),
        (0.92, 1.10, -4.5, -2.0, "xd"),
        (0.90, 1.12, -5.5, 0.0, "xd"),
        (0.90, 1.12, -5.5, 1.5, "xd"),
        (0.93, 1.08, -4.0, 0.0, "xd"),
        (1.04, 0.95, 1.0, 0.0, "grin"),
        (1.02, 0.98, 0.0, 0.0, "grin"),
        (1.00, 1.00, 0.0, 0.0, "idle"),
        (1.00, 1.00, 0.0, 0.0, "idle"),
    ]
    frames = []
    for i, (sx, sy, dy, ang, spr_key) in enumerate(stretch_curve):
        def overlay_stretch(img, idx=i):
            if 2 <= idx <= 6:
                d = ImageDraw.Draw(img)
                draw_four_point_star(d, 24, 24, 5.5 + (idx % 2) * 2.0, (196, 181, 253, 240))
                draw_four_point_star(d, 136, 28, 4.5 + ((idx + 1) % 2) * 2.0, (253, 224, 71, 240))

        frames.append(
            render_sprite_frame(
                sprites[spr_key],
                sx=sx,
                sy=sy,
                dy=dy,
                angle_deg=ang,
                overlay_fn=overlay_stretch,
            )
        )
    anims["neko_stretch.gif"] = (frames, 115)

    # --- 6 MINI KITTEN 52x52 ANIMATED SPRITES ---
    kitten_modes = ("sakura", "mint", "orange", "sky", "cream", "hetero")
    for mode in kitten_modes:
        if mode == "hetero":
            k_idle = sprites["hetero_idle"]
            k_grin = sprites["hetero_grin"]
        else:
            k_idle = recolor_kitten_sprite(sprites["idle"], mode)
            k_grin = recolor_kitten_sprite(sprites["grin"], mode)

        k_frames = []
        kn = 8
        for i in range(kn):
            t = 2.0 * math.pi * i / kn
            hop = abs(math.sin(t))
            spr = k_grin if (i % 4) in (1, 2) else k_idle
            k_frames.append(
                render_sprite_frame(
                    spr,
                    sx=1.05 - 0.08 * hop,
                    sy=0.94 + 0.09 * hop,
                    dy=-4.5 * hop,
                    angle_deg=4.0 * math.sin(t),
                    canvas_size=MINI_CANVAS_SIZE,
                    base_size=MINI_SPRITE_SIZE,
                    anchor_y=MINI_ANCHOR_Y,
                )
            )
        anims[f"mini_{mode}.gif"] = (k_frames, 115)

    return anims


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    sprites = load_sprites()
    anims = build_animations(sprites)

    total_bytes = 0
    for filename, (frames, duration_ms) in anims.items():
        out_path = OUT_DIR / filename
        save_gif(out_path, frames, duration_ms)
        sz = out_path.stat().st_size
        total_bytes += sz
        expected_size = (MINI_CANVAS_SIZE, MINI_CANVAS_SIZE) if filename.startswith("mini_") else (CANVAS_SIZE, CANVAS_SIZE)
        with Image.open(out_path) as check:
            assert check.size == expected_size
            n_saved = getattr(check, "n_frames", 1)
            assert n_saved >= 4
        print(f"Generated {filename}: {n_saved} frames @ {duration_ms}ms, {sz / 1024:.1f} KB")

    aliases = {
        "neutral": "neko_idle.gif",
        "relaxed": "neko_idle.gif",
        "cool": "neko_idle.gif",
        "confident": "neko_idle.gif",
        "robot_2": "neko_idle.gif",
        "thinking": "neko_eat.gif",
        "delicious": "neko_eat.gif",
        "happy": "neko_grin.gif",
        "funny": "neko_grin.gif",
        "winking": "neko_grin.gif",
        "loving": "neko_love.gif",
        "kissy": "neko_love.gif",
        "laughing": "neko_xd.gif",
        "silly": "neko_xd.gif",
        "embarrassed": "neko_xd.gif",
        "surprised": "neko_wait.gif",
        "shocked": "neko_wait.gif",
        "confused": "neko_wait.gif",
        "sad": "neko_pout.gif",
        "crying": "neko_pout.gif",
        "angry": "neko_pout.gif",
        "sleepy": "neko_sleepy.gif",
        # Rich daily activity GIFs
        "eat_fish": "neko_eat_fish.gif",
        "eat_cake": "neko_eat_cake.gif",
        "milktea": "neko_milktea.gif",
        "workout": "neko_workout.gif",
        "anime": "neko_anime.gif",
        "gaming": "neko_gaming.gif",
        "music": "neko_music.gif",
        "stretch": "neko_stretch.gif",
        # Multi-color mini kittens packed into generated_assets.bin
        "mini_sakura": "mini_sakura.gif",
        "mini_mint": "mini_mint.gif",
        "mini_orange": "mini_orange.gif",
        "mini_sky": "mini_sky.gif",
        "mini_cream": "mini_cream.gif",
        "mini_hetero": "mini_hetero.gif",
    }
    aliases_path = OUT_DIR / "aliases.json"
    aliases_path.write_text(json.dumps(aliases, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Total GIF size: {total_bytes / 1024:.1f} KB ({total_bytes / (1024 * 1024):.2f} MB), aliases: {len(aliases)}")


if __name__ == "__main__":
    main()
