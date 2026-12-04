"""Render animated fill textures for resource bars."""

from functools import lru_cache

import numpy as np
from PIL import Image, ImageColor, ImageDraw
from va_config import MANA_ENERGY_TEXTURE


OVERFLOW_FLOW_FRAMES = 120
GLOBE_FLOW_FRAMES = 4 * OVERFLOW_FLOW_FRAMES


@lru_cache(maxsize=16)
def _flow_coordinates(height):
    # Supersampling keeps the narrow reflections readable on short HUD bars.
    scale = 2
    width = max(144, height * 5)
    x = (np.arange(width * scale, dtype=np.float32)[None, :] + 0.5) * (2 * np.pi / (width * scale))
    y = (np.arange(height * scale, dtype=np.float32)[:, None] + 0.5) / (height * scale)
    return width, x, y


@lru_cache(maxsize=192)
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


@lru_cache(maxsize=384)
def _orb_tile(height, color, frame, material):
    width, x, y = _flow_coordinates(height)
    phase = frame * (2 * np.pi / OVERFLOW_FLOW_FRAMES)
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


def resource_texture_image(width, height, radius, offset, fill_width, color, frame=None, *, orb=None, resource=None):
    """Clip the animated material to the current visible fill."""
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


@lru_cache(maxsize=96)
def globe_fill_texture(width, height, top, color, frame, material):
    x, y = _globe_flow_coordinates(width, height)
    phase = frame * (2 * np.pi / OVERFLOW_FLOW_FRAMES)
    depth = ((y + 1) * (height - 1) / 2 + .5 - top) / height
    if material == MANA_ENERGY_TEXTURE:
        pixels = _mana_energy_pixels(-np.pi * x + phase, depth * 1.45, phase, color)
    else:
        pixels = _blood_pixels(np.pi * x + phase, depth * 1.45, phase, color)
    return Image.fromarray(pixels)


@lru_cache(maxsize=96)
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


@lru_cache(maxsize=168)
def resource_globe_flow(width, height, resource, frame):
    """Shade a stable, resource-specific pattern with a slow moving current."""
    relief = _globe_flow_relief(width, height, resource)
    x, y = _globe_flow_coordinates(width, height)
    phase = frame * (2 * np.pi / GLOBE_FLOW_FRAMES)
    current = (1 + np.sin(3.2 * x + 5.2 * y + .42 * np.sin(6 * x) - phase)) / 2
    return Image.fromarray(np.rint(242 - 90 * relief + 12 * current).astype(np.uint8))


def _crystal_facets(x, y):
    sites = ((-.88, -.82), (-.18, -.88), (.52, -.75), (1.07, -.46), (-1.10, -.25),
             (-.42, -.14), (.24, -.35), (.72, .12), (-.91, .51), (-.17, .46),
             (.27, .33), (.78, .82), (-.55, .91), (.16, 1.02))
    distance = np.stack([(x - px) ** 2 + (y - py) ** 2 for px, py in sites])
    lower = np.partition(distance, 1, axis=0)
    seams = np.exp(-(np.sqrt(lower[1]) - np.sqrt(lower[0])) ** 2 / .009)
    facets = .5 + .5 * np.sin(distance.argmin(axis=0) * 2.85)
    return seams, facets


@lru_cache(maxsize=36)
def _globe_flow_relief(width, height, resource):
    x, y = _globe_flow_coordinates(width, height)
    grain = .5 + .5 * np.sin(71 * x + 42 * y) * np.sin(53 * y - 22 * x)
    if resource == "life":
        # A branching vein runs through dark red marbling.
        center = .21 * np.sin(2.9 * y) - .12 * y - .14
        veins = np.exp(-((x - center) / .055) ** 2)
        for start, direction in ((-.64, 1), (-.25, -1), (.02, 1), (.48, -1)):
            origin = .21 * np.sin(2.9 * start) - .12 * start - .14
            branch_x = (x - origin) * direction
            taper = np.clip(branch_x / .15, 0, 1) * np.clip((.95 - branch_x) / .24, 0, 1)
            course = start - .53 * branch_x + .07 * np.sin(8 * branch_x)
            branch = taper * np.exp(-((y - course) / .045) ** 2)
            veins = np.maximum(veins, branch)
        folds = (1 + np.sin(14 * x - 6 * y + 2.5 * np.sin(3.1 * y + x))) / 2
        detail = .37 * folds + .58 * veins
    elif resource == "mana":
        # Thin water contours wind around two overlapping eddies.
        bend = 1.7 * np.sin(4.5 * x - 2.2 * y) + 1.2 * np.cos(3.3 * y + x)
        caustics = np.exp(-(np.sin(9 * x + 8.5 * y + bend) / .35) ** 2)
        pools = (1 + np.sin(3.2 * y - 4.1 * x + bend)) / 2
        detail = .54 * caustics + .38 * pools
    elif resource == "shield":
        # Frosted plates have hard seams and fine diagonal scratches.
        seams, facets = _crystal_facets(x, y)
        scratches = np.exp(-(np.sin(52 * x - 30 * y) / .25) ** 2)
        detail = .53 * seams + .32 * facets + .10 * scratches
    elif resource == "ward":
        # Engraved bands and small seals give the Ward a forged appearance.
        arc = np.sin(10.5 * x)
        rings = np.exp(-((np.cos(8.5 * y + .9 * arc)) / .35) ** 2)
        seals = np.exp(-((np.sin(14 * x) / .35) ** 2 + (y / .32) ** 2))
        braid = (1 + np.cos(21 * x) * np.sin(9 * y)) / 2
        detail = .50 * rings + .28 * seals + .17 * braid
    elif resource == "spirit":
        # Fine interleaved wisps trail through a soft, silver fog.
        flow = 2.3 * np.sin(3.4 * y) + .7 * np.cos(8.1 * y + x)
        fog = (1 + np.cos(5.3 * x - 4.2 * y + flow)) / 2
        threads = np.exp(-(np.sin(18 * x + 7.4 * y + 1.7 * flow) / .34) ** 2)
        detail = .43 * fog + .42 * threads
    elif resource == "rage":
        # Charred islands leave warm cracks and short ember streaks.
        cracks, coal = _crystal_facets(y + .12 * np.sin(8 * x), x + .19 * np.sin(7 * y))
        flecks = (1 + np.sin(31 * x + 15 * y + 2 * np.sin(27 * y))) / 2
        detail = .61 * (1 - cracks) + .23 * coal + .10 * flecks
    else:
        # Dense pools of ink spread into curling, fine violet tendrils.
        curl = 2 * np.sin(4 * y - x) + 1.1 * np.sin(6 * x + 2.8 * y)
        ink = ((1 + np.cos(7.5 * x + 2 * y + curl)) / 2) ** 2
        tendrils = np.exp(-(np.sin(13 * x - 12 * y + 1.5 * curl) / .32) ** 2)
        detail = .63 * ink + .32 * tendrils
    return np.clip(detail + .05 * grain, 0, 1)
