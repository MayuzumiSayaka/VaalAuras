"""Render animated fill textures for resource bars."""

from functools import lru_cache

import numpy as np
from PIL import Image, ImageColor, ImageDraw, ImageFilter
from va_config import GLOBE_FLOW_MATERIALS, MANA_ENERGY_TEXTURE, RESOURCE_MATERIALS


OVERFLOW_FLOW_FRAMES = 60
GLOBE_FLOW_FRAMES = 4 * OVERFLOW_FLOW_FRAMES


@lru_cache(maxsize=16)
def _flow_coordinates(height):
    # Supersampling keeps the narrow reflections readable on short HUD bars.
    scale = 2
    width = max(144, height * 5)
    x = (np.arange(width * scale, dtype=np.float32)[None, :] + 0.5) * (2 * np.pi / (width * scale))
    y = (np.arange(height * scale, dtype=np.float32)[:, None] + 0.5) / (height * scale)
    return width, x, y


@lru_cache(maxsize=160)
def _flow_tile(height, color, frame, resource):
    width, x, y = _flow_coordinates(height)
    phase = (frame or 0) * (2 * np.pi / OVERFLOW_FLOW_FRAMES)
    x = x + phase
    depth = y - .045 - .016 * np.sin(2 * x)
    tile = Image.fromarray(_liquid_pixels(x, depth, phase, color, resource))
    return tile.resize((width, height), Image.Resampling.LANCZOS)


def _tinted_liquid(body, sheen, color, *, reflection_tint=0, saturation=0):
    rgb = np.asarray(ImageColor.getrgb(color), dtype=np.float32)
    if saturation and (peak := rgb.max()):
        floor = saturation * rgb.min()
        rgb = (rgb - floor) * (peak / (peak - floor))
    pigment = body[..., None] * rgb
    reflection = 255 - reflection_tint * (255 - rgb)
    pigment += (reflection - pigment) * np.clip(sheen, 0, .86)[..., None]
    return np.clip(pigment + .5, 0, 255).astype(np.uint8)


def _mana_energy_pixels(x, depth, phase, color):
    rim = np.exp(-((depth - .012) / .032) ** 2)
    bend = .9 * np.sin(2 * x + 3 * depth) + .45 * np.sin(3 * x - 5 * depth + phase)
    cloud = (.5 + .5 * np.cos(2 * x - 5 * depth + 1.4 * bend)) ** 1.6
    path = 3 * x + 8 * depth + 1.8 * bend
    light = np.exp(-(np.sin(path) / .19) ** 2) * (.22 + .78 * cloud)
    sparks = np.maximum(0, np.cos(13 * x - 23 * depth + phase)) ** 16
    sparks *= np.maximum(0, np.cos(7 * x + 29 * depth)) ** 12
    body = .27 + .66 * cloud + .21 * np.exp(-(np.sin(path) / .53) ** 2)
    sheen = .14 * rim + .15 * cloud ** 2 + .54 * light + .57 * sparks
    return _tinted_liquid(body, sheen, color)


def _blood_pixels(x, depth, phase, color):
    # Reflections flash along folded facets while the pigment pools between them.
    u = x + .32 * np.sin(2 * x - 5 * depth) + .21 * np.sin(5 * x + 9 * depth - phase)
    v = depth + .12 * np.sin(3 * x - 4 * depth + phase) + .08 * np.sin(5 * x + 5 * depth)
    broad = 3 * u - 11 * v + 1.15 * np.sin(2 * u + 8 * v)
    fine = 7 * u + 18 * v + .95 * np.sin(4 * u - 12 * v)
    slope = .68 * np.cos(broad) + .35 * np.cos(fine) + .16 * np.cos(13 * u - 28 * v)
    cross = .64 * np.sin(4 * u + 13 * v) + .32 * np.sin(fine - 2 * u)
    folds = .5 + .5 * np.sin(broad)
    ridges = np.exp(-((slope - .53) / .23) ** 2 - ((cross - .18) / .57) ** 2)
    gleam = np.exp(-((slope + .22) / .36) ** 2 - ((cross + .46) / .42) ** 2)
    body = .29 + .61 * folds + .18 * (.5 + .5 * np.sin(fine))
    rim = np.exp(-((depth - .012) / .032) ** 2)
    sheen = .60 * ridges + .28 * gleam * folds + .15 * folds * rim
    return _tinted_liquid(body, sheen, color, reflection_tint=.68, saturation=.85)


@lru_cache(maxsize=24)
def _ward_engraving(width, height):
    # Original angular marks with shared stems and split chisel ends.
    glyphs = (
        (((-.33, -.29), (0, -.45), (.33, -.29), (.33, .05), (0, .39), (-.33, .05), (-.33, -.29)),
         ((0, -.29), (0, .49)), ((-.21, .03), (0, -.13), (.21, .03)), ((-.19, .40), (0, .23), (.19, .40))),
        (((0, -.46), (0, .44)), ((-.31, -.32), (0, -.07), (.29, -.36)),
         ((-.34, .23), (0, -.04), (.33, .23)), ((-.18, .41), (0, .25), (.18, .41))),
        (((-.34, -.22), (0, -.45), (.28, -.21), (0, .03), (-.34, -.22)),
         ((0, -.45), (0, .44)), ((0, .16), (.31, .12), (.31, .34), (.13, .46))),
        (((-.25, -.44), (-.25, .26), (0, .47), (.25, .26), (.25, -.44)),
         ((-.25, -.17), (0, .04), (.25, -.17)), ((0, .04), (0, .29))),
    )
    count = max(1, round(width / (1.14 * height)))
    cell = width / count
    size = min(cell * .86, height * .86)
    scale = 2
    mask = Image.new("L", (width * scale, height * scale))
    draw = ImageDraw.Draw(mask)
    for column in range(count):
        center = (column + .5) * cell
        for stroke in glyphs[column % len(glyphs)]:
            points = [((center + size * px) * scale, (.55 * height + size * py) * scale) for px, py in stroke]
            draw.line(points, fill=255, width=max(1, round(size * .065 * scale)), joint="curve")
    mask = mask.resize((width, height), Image.Resampling.LANCZOS)
    glow = mask.filter(ImageFilter.GaussianBlur(max(.7, size * .065)))
    return np.asarray(mask, dtype=np.float32) / 255, np.asarray(glow, dtype=np.float32) / 255


def _ward_pixels(x, y, phase, color):
    rune, halo = _ward_engraving(x.shape[1], y.shape[0])
    # The cuts and pitting stay fixed while light travels through the inlay.
    grain = np.sin(77 * x + 43 * y) * np.sin(49 * y - 58 * x)
    hammered = (.5 + .5 * np.sin(11 * x + 25 * y + 1.8 * np.cos(7 * x - 19 * y))) ** 2
    scoring = np.maximum(0, np.cos(26 * x + 16 * y + 1.3 * np.sin(4 * x))) ** 15
    bevel = np.maximum(0, np.roll(rune, (1, 1), axis=(0, 1)) - rune)
    band = np.exp(-((y - .12) / .018) ** 2) + np.exp(-((y - .91) / .018) ** 2)
    glint = (.5 + .5 * np.cos(3 * x + 5.3 * y - phase)) ** 4
    charge = (.5 + .5 * np.cos(2 * x - 3.3 * y - phase)) ** 3
    body = .20 + .22 * hammered + .09 * grain + .17 * band - .16 * rune - .08 * scoring
    sheen = .13 * bevel + .09 * band + .10 * glint * hammered + .28 * halo * charge
    sheen += rune * (.42 + .42 * charge)
    return _tinted_liquid(body, sheen, color, reflection_tint=.35, saturation=.56)


def _resource_material_pixels(x, y, phase, color, material):
    if material == RESOURCE_MATERIALS["shield"]:
        # Locked crystal plates catch a moving reflection along the beveled edges.
        u, v = 7 * x / (2 * np.pi), 2.4 * y + .24
        row = np.sqrt(3)
        ax, ay = (u + .5) % 1 - .5, (v + .5 * row) % row - .5 * row
        bx, by = u % 1 - .5, v % row - .5 * row
        first = ax ** 2 + ay ** 2 < bx ** 2 + by ** 2
        px, py = np.where(first, ax, bx), np.where(first, ay, by)
        edge = np.maximum(abs(px), .5 * abs(px) + .866 * abs(py))
        seam = np.clip((.50 - edge) / .025, 0, 1)
        bevel = np.exp(-((edge - .444) / .026) ** 2)
        sweep = (.5 + .5 * np.cos(2 * x - 5 * y - phase)) ** 4
        facet = .5 + .5 * np.tanh((px - .74 * py) * 11)
        body = .16 + seam * (.30 + .29 * facet + .14 * sweep)
        sheen = bevel * (.11 + .55 * sweep) * np.clip(.64 + px - py, .24, 1)
    elif material == RESOURCE_MATERIALS["ward"]:
        return _ward_pixels(x, y, phase, color)
    elif material == RESOURCE_MATERIALS["spirit"]:
        # Pale strands rise through soft, translucent fog.
        curl = 1.15 * np.sin(2 * x - 5 * y + phase) + .75 * np.sin(8 * y + phase)
        path = 3 * x + 5.2 * y + curl
        fog = (.5 + .5 * np.cos(path)) ** 1.7
        ribbons = np.exp(-(np.sin(path + .8 * np.sin(y * 10 + phase)) / .24) ** 2) * fog
        trails = np.exp(-(np.sin(path + .23 + .9 * np.sin(y * 10 + phase)) / .14) ** 2) * fog
        flecks = np.maximum(0, np.cos(15 * x - 10 * y + phase)) ** 21
        flecks *= np.maximum(0, np.cos(7 * x + 24 * y + phase + curl)) ** 16
        body = .24 + .46 * fog + .16 * np.sin(2 * x - 5 * y - phase) ** 2
        sheen = .29 * ribbons + .22 * trails + .12 * fog ** 2 + .57 * flecks
    elif material == RESOURCE_MATERIALS["rage"]:
        # Flames rise from a hot bed while small embers race ahead of them.
        draft = 1.08 * np.sin(3 * x + 8 * y + 2 * phase) + .47 * np.sin(9 * x - 11 * y)
        tongues = (.5 + .5 * np.sin(6 * x + 8 * y + draft + phase)) ** 2
        gust = .72 + .28 * np.sin(2 * x - 4 * y + phase)
        heat = np.clip((y - .62 + .76 * tongues * gust) * 1.40, 0, 1)
        coals = np.maximum(0, np.cos(15 * x - 8 * y + 1.5 * draft)) ** 7
        sparks = np.maximum(0, np.cos(11 * x + 4 * y + draft)) ** 18
        sparks *= np.maximum(0, np.cos(9 * x + 19 * y + 2 * phase)) ** 18
        body = .16 + .87 * heat + .17 * coals * heat
        sheen = .34 * heat ** 3 + .64 * sparks
        return _tinted_liquid(body, sheen, color, reflection_tint=.55, saturation=.70)
    else:
        # Dense ink folds swallow the light. Thin purple edges trace the eddies.
        swirl = x + .32 * np.sin(2 * x - 6 * y + phase)
        curl = 1.65 * np.sin(2 * swirl + 5 * y + phase) + .88 * np.sin(3 * swirl - 8 * y - phase)
        path = 3 * swirl - 5 * y + curl
        pools = (.5 + .5 * np.cos(path)) ** 2.7
        folds = np.exp(-(np.sin(path + .42 * np.sin(4 * x + 6 * y)) / .21) ** 2)
        glint = (.5 + .5 * np.sin(x - 7 * y - phase)) ** 2
        body = .12 + .66 * (1 - pools) + .11 * np.sin(7 * x - 9 * y + curl) ** 2
        sheen = .43 * folds * (1 - pools) * (.28 + .72 * glint)
        return _tinted_liquid(body, sheen, color, reflection_tint=.82, saturation=.72)
    return _tinted_liquid(body, sheen, color, reflection_tint=.48)


def _liquid_pixels(x, depth, phase, color, resource):
    rim = np.exp(-((depth - .012) / .032) ** 2)
    if resource == "mana":
        cloud = (.5 + .5 * np.cos(2 * x - 5 * depth + .85 * np.sin(3 * x + 3 * depth))) ** 1.5
        glow = np.exp(-((depth - .23 - .09 * np.sin(2 * x - phase)) / .33) ** 2)
        return _tinted_liquid(.44 + .53 * cloud + .24 * glow, .38 * rim + .20 * cloud * glow, color)

    # A lit surface feeds bands of red light and small motes moving up through the surplus.
    bend = .70 * np.sin(2 * x + 4 * depth) + .31 * np.sin(5 * x - 7 * depth + phase)
    current = (.5 + .5 * np.cos(2 * x + 7 * depth + bend)) ** 1.35
    band = .26 + .11 * np.sin(x + .5 * bend)
    bloom = np.exp(-((depth - band) / .21) ** 2)
    motes = np.maximum(0, np.cos(8 * x + 2 * depth + bend)) ** 11
    motes *= np.maximum(0, np.cos(17 * depth + 3 * x + 2 * phase)) ** 9
    body = .44 + .58 * current + .21 * bloom
    sheen = (.38 + .32 * current) * rim + .28 * bloom * current + .46 * motes
    return _tinted_liquid(body, sheen, color, reflection_tint=.67)


@lru_cache(maxsize=96)
def _fill_mask(width, height, radius):
    scale = 3
    size = (width * scale, height * scale)
    mask = Image.new("L", size)
    radius = min(radius, width / 2, height / 2)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, size[0] - 1, size[1] - 1), radius * scale, fill=255)
    return mask.resize((width, height), Image.Resampling.LANCZOS)


@lru_cache(maxsize=512)
def _orb_tile(height, color, frame, material):
    width, x, y = _flow_coordinates(height)
    phase = (frame % OVERFLOW_FLOW_FRAMES) * (2 * np.pi / OVERFLOW_FLOW_FRAMES)
    if material in RESOURCE_MATERIALS.values():
        tile = Image.fromarray(_resource_material_pixels(x, y, phase, color, material))
        return tile.resize((width, height), Image.Resampling.LANCZOS)
    x = x - phase
    if material == MANA_ENERGY_TEXTURE:
        depth = y - .045 - .016 * np.sin(2 * x)
        tile = Image.fromarray(_mana_energy_pixels(x, depth, -phase, color))
        return tile.resize((width, height), Image.Resampling.LANCZOS)
    shear = 0.68 * np.sin(2 * x + 4.1 * y + phase) + 0.27 * np.sin(5 * x - 7 * y)
    stream = np.sin(3 * x + 5.8 * y + shear * 1.9)
    grain = np.sin(11 * x - 17 * y + 2.8 * shear) * np.sin(7 * x + 21 * y)
    rgb = np.asarray(ImageColor.getrgb(color), dtype=np.float32)
    if material == "Currents":
        folds = (0.5 + 0.5 * stream) ** 1.8
        rim = 0.24 * np.exp(-((y - 0.14 - 0.09 * shear) / 0.13) ** 2)
        ember = np.maximum(0, np.sin(13 * x + 21 * y + 3 * shear)) ** 10
        light = (0.35 + 0.53 * folds + rim + 0.11 * grain) * (1 - 0.35 * y)
        pigment = rgb - 0.68 * rgb.min()
        pixels = pigment * light[..., None] + rgb * (0.32 * ember * folds)[..., None]
    elif material == "Nebula":
        # Broad blue clouds curl into one another, with fine grain suspended in the light.
        cloud = 0.5 + 0.5 * np.sin(2 * x + 5 * y + 1.6 * shear)
        undertow = 0.5 + 0.5 * np.sin(3 * x - 6 * y + shear + phase)
        light = np.clip(0.60 * cloud + 0.31 * undertow + 0.10 * grain, 0, 1)
        depth = 0.48 + 0.52 * np.exp(-((y - 0.39 - 0.09 * shear) / 0.43) ** 2)
        shadow = rgb * 0.29
        highlight = np.minimum(255, (rgb - 0.68 * rgb.min()) * 1.40)
        pixels = (shadow + (highlight - shadow) * light[..., None]) * depth[..., None]
    else:
        drift = 0.5 + 0.5 * stream
        filaments = np.exp(-((np.sin(6 * x - 9 * y + 3.5 * shear)) / 0.105) ** 2)
        filaments *= 0.3 + 0.7 * np.maximum(0, np.sin(2 * x + 6 * y))
        crown = np.exp(-((y - 0.12 - 0.09 * shear) / 0.11) ** 2)
        light = 0.51 + 0.42 * drift + 0.27 * crown + 0.08 * grain
        pixels = (rgb - 0.24 * rgb.min()) * light[..., None]
        pixels += (255 - pixels) * (0.60 * filaments + 0.21 * drift ** 3)[..., None]

    tile = Image.fromarray(np.clip(pixels + 0.5, 0, 255).astype(np.uint8))
    return tile.resize((width, height), Image.Resampling.LANCZOS)


@lru_cache(maxsize=480)
def resource_texture_image(width, height, radius, offset, fill_width, color, frame=None, *, orb=None, resource=None):
    """Clip one animation frame to the current visible fill.

    The frame loop is built once for each bar size, color, and fill width, then reused.
    """
    tile = _orb_tile(height, color, frame, orb) if orb else _flow_tile(height, color, frame, resource)
    fill = Image.new("RGBA", (fill_width, height))
    for x in range(-(offset % tile.width), fill_width, tile.width):
        fill.paste(tile, (x, 0))
    if radius:
        fill.putalpha(_fill_mask(fill_width, height, radius))
    image = Image.new("RGBA", (width, height))
    image.paste(fill, (offset, 0))
    return image


@lru_cache(maxsize=24)
def _globe_flow_coordinates(width, height):
    x = np.linspace(-1, 1, width, dtype=np.float32)[None, :]
    y = np.linspace(-1, 1, height, dtype=np.float32)[:, None]
    return x, y


@lru_cache(maxsize=512)
def globe_fill_texture(width, height, top, color, frame, material):
    x, y = _globe_flow_coordinates(width, height)
    phase = (frame % OVERFLOW_FLOW_FRAMES) * (2 * np.pi / OVERFLOW_FLOW_FRAMES)
    depth = ((y + 1) * (height - 1) / 2 + .5 - top) / height
    if material == MANA_ENERGY_TEXTURE:
        pixels = _mana_energy_pixels(-np.pi * x + phase, depth * 1.45, phase, color)
    elif material == GLOBE_FLOW_MATERIALS["life"]:
        pixels = _blood_pixels(np.pi * x + phase, depth * 1.45, phase, color)
    else:
        aspect = width / height
        span = np.pi if material == RESOURCE_MATERIALS["ward"] else np.pi * min(1.0, max(.48, aspect))
        pixels = _resource_material_pixels(span * x, (y + 1) / 2, phase, color, material)
    return Image.fromarray(pixels)


@lru_cache(maxsize=160)
def globe_overflow_liquid(width, height, top, color, frame, resource, *, surging):
    x, y = _globe_flow_coordinates(width, height)
    phase = frame * (2 * np.pi / OVERFLOW_FLOW_FRAMES)
    x = np.pi * x * (-1 if resource == "mana" else 1) + phase
    level = top / height
    swell = min(.8 * level, max(0, 1 - level - 1 / height), .022 if surging else .008)
    surface = level + swell * (.8 * np.sin(x) + .2 * np.sin(2 * x - phase))
    depth = ((y + 1) * (height - 1) / 2 + .5) / height - surface
    pixels = _liquid_pixels(x, depth * 1.45, phase, color, resource)
    alpha = np.clip(depth * height + .5, 0, 1)
    return Image.fromarray(np.dstack((pixels, np.rint(255 * alpha).astype(np.uint8))))
