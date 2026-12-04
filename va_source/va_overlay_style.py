"""Painted ornament for resource bars and icon frames."""

from functools import lru_cache

import numpy as np
from PIL import Image, ImageChops, ImageColor, ImageDraw, ImageFilter, ImageOps

from va_assets import open_asset_image, resolve_asset
from va_config import APP_DIR, DATA_DIR, RESOURCE_GLOBE_TRIM, RESOURCE_GLOBE_WARD_HEIGHT


_ATLAS_ROWS = {
    "Vaal": ("va_assets/va_artwork/vaalauras_overlay_ornaments.png", 0),
    "Divinity": ("va_assets/va_artwork/vaalauras_overlay_ornaments.png", 1),
    "Abyssal": ("va_assets/va_artwork/vaalauras_abyssal_kalguuran_ornaments.png", 0),
    "Kalguuran": ("va_assets/va_artwork/vaalauras_abyssal_kalguuran_ornaments.png", 1),
}
_AA = 3
_METAL = {
    "Vaal": ("#170c10", "#52252a", "#b47054", "#80413d"),
    "Divinity": ("#281c13", "#745435", "#ead2a2", "#ae804a"),
    "Abyssal": ("#151a10", "#384428", "#c5e197", "#668442"),
    "Kalguuran": ("#101b2a", "#334964", "#bee3fc", "#4a779e"),
}
_SLOT_SEALS = {
    "Divinity": ("#272018", "#8e6f43", "#655035"),
    "Abyssal": ("#1c2416", "#7a8d50", "#495a33"),
    "Kalguuran": ("#172432", "#5a83a4", "#3b5974"),
}


@lru_cache(maxsize=4)
def _overlay_art(filename):
    path = resolve_asset(filename, APP_DIR, DATA_DIR)
    if not path:
        return None
    try:
        with open_asset_image(path) as source:
            return source.convert("RGBA")
    except OSError:
        return None


@lru_cache(maxsize=12)
def _ornament(theme, column):
    filename, row = _ATLAS_ROWS[theme]
    atlas = _overlay_art(filename)
    if atlas is None:
        return None
    size = atlas.height // 2
    x, y = size * column, size * row
    return atlas.crop((x, y, x + size, y + (size if column else size // 4)))


def resource_ornament_width(width, height):
    """Space occupied by the end reliefs, within the resource bar itself."""
    return min(round(height * .82), width // 8) if width >= 40 and height >= 8 else 0


def _resource_rail(width, height):
    return min(max(_AA, round(height * .14)), (min(width, height) - 1) // 2)


def _globe_mask(inside):
    return Image.fromarray(inside.astype(np.uint8) * 255)


def _globe_rail(image, texture, radius, angle, inner, outer, visible, repeat):
    """Wrap the rectangular bar rail tangentially around the bezel."""
    pixels = np.asarray(texture)
    sample = visible & (radius >= inner) & (radius <= outer)
    u = (angle[sample] * repeat / 360 % 1 * texture.width).astype(np.intp)
    v = ((outer - radius[sample]) / (outer - inner) * (texture.height - 1)).astype(np.intp)
    mapped = np.zeros((image.height, image.width, 4), dtype=np.uint8)
    mapped[sample] = pixels[v, u]
    image.alpha_composite(Image.fromarray(mapped))


def _globe_relief(art, size):
    # Feather the tile corners into the ring while retaining the sculpted gem.
    relief = art.resize((size, size), Image.Resampling.LANCZOS)
    axis = np.arange(size, dtype=np.float32) / max(1, size - 1) * 2 - 1
    falloff = np.clip((1.05 - np.hypot(axis[:, None], axis)) * 4.5, 0, 1)
    alpha = Image.fromarray(np.rint(falloff * 255).astype(np.uint8))
    relief.putalpha(ImageChops.multiply(relief.getchannel("A"), alpha))
    return relief


def resource_globe_art(width, height, theme, background, members, selection=None):
    """Paint a circular bar-texture bezel, a recessed Ward arc, and glass shading."""
    aa = max(1, min(_AA, 900 // max(width, height)))
    size = (width, height)
    w, h = width * aa, height * aa
    has_ward = "ward" in members
    rim_scale = 1 + 2 * RESOURCE_GLOBE_TRIM
    diameter = min(w / rim_scale, h / (rim_scale + has_ward * RESOURCE_GLOBE_WARD_HEIGHT))
    r = diameter / 2
    cx, cy = w / 2, h - r - diameter * RESOURCE_GLOBE_TRIM
    x = (np.arange(w, dtype=np.float32)[None, :] + .5 - cx) / r
    y = (np.arange(h, dtype=np.float32)[:, None] + .5 - cy) / r
    radius = np.hypot(x, y)
    angle = np.degrees(np.arctan2(y, x)) % 360
    shadow, metal, light, shade = _METAL.get(theme, ("#0e1520", "#3a485a", "#c6d9e8", "#526479"))
    rail = _ornament(theme, 0) if theme in _ATLAS_ROWS else None
    relief = _ornament(theme, 1) if rail is not None else None

    face = (radius <= 1) & (((x < 0) & ("life" in members)) | ((x >= 0) & ("shield" in members)))
    ward_start, ward_end = 207, 333
    ward = has_ward & (radius >= .984) & (radius <= 1.24) & (angle >= ward_start) & (angle <= ward_end)
    shell = Image.new("RGBA", (w, h))
    shell.paste(shadow, (0, 0, w, h), _globe_mask(face | ward))

    # Bright outer lip, engraved inset and dark inner rim give the frame depth.
    directional = np.clip(((-x - y) * .19 + .52) * 255, 0, 255).astype(np.uint8)
    bezel = ImageOps.colorize(Image.fromarray(directional), shade, light, mid=metal).convert("RGBA")
    shell.paste(bezel, (0, 0), _globe_mask((face & (radius <= .985)) | (ward & (radius <= 1.223))))
    if rail is not None:
        _globe_rail(shell, rail, radius, angle, .827, .973, face, 6)
        if has_ward:
            _globe_rail(shell, rail, radius, angle, 1.187, 1.22, ward, 12)
    else:
        brushed = (.46 + .25 * np.cos(np.radians(angle + 65)) + .07 * np.cos(radius * 150)) * 255
        steel = ImageOps.colorize(Image.fromarray(brushed.astype(np.uint8)), shadow, light, mid=metal)
        shell.paste(steel, (0, 0), _globe_mask(face & (radius >= .842) & (radius <= .964)))
    shell.paste(shadow, (0, 0, w, h), _globe_mask(face & (radius <= .825)))
    shell.paste(light, (0, 0, w, h), _globe_mask(face & (radius > .805) & (radius <= .819) & (y < .38)))

    glass_light = np.exp(-((x + .34) ** 2 / .14 + (y + .48) ** 2 / .055))
    glass_shade = np.clip(1 - (radius / .85) ** 3, 0, 1)
    globe_glass = np.clip(.11 + .49 * glass_shade + .46 * glass_light, 0, 1)
    ward_glass = np.clip(1 - np.abs(radius - 1.107) / .094, 0, 1)
    ward_glass *= .68 + .32 * np.cos((angle - ward_start) * np.pi / 4.5) ** 2
    glass = Image.fromarray(np.rint(np.where(ward, ward_glass, globe_glass) * 255).astype(np.uint8))
    empty = ImageOps.colorize(glass, shadow, metal, mid=background).convert("RGBA")
    inset = radius <= .802
    interiors = {
        "life": inset & (x < -.012),
        "shield": inset & (x >= .012),
        "ward": ward & (radius >= 1.038) & (radius <= 1.18) & (angle >= ward_start + 2) & (angle <= ward_end - 2),
    }
    masks = {}
    for name in members:
        cutout = _globe_mask(interiors[name])
        shell.paste(empty, (0, 0), cutout)
        masks[name] = cutout.resize(size, Image.Resampling.BOX)
    if "life" in members and "shield" in members:
        seam = _globe_mask(inset & (x >= -.012) & (x < .012))
        shell.paste(bezel, (0, 0), seam)

    if relief is not None and ("life" in members or "shield" in members):
        ornaments = Image.new("RGBA", (w, h))
        sides = _globe_relief(relief, max(2, round(diameter * .21)))
        for name, sign in (("life", -1), ("shield", 1)):
            if name in members:
                ornaments.alpha_composite(sides, (round(cx + sign * .915 * r - sides.width / 2),
                                                   round(cy - sides.height / 2)))
        if "life" in members and "shield" in members:
            seal = _globe_relief(relief, max(2, round(diameter * .195)))
            ornaments.alpha_composite(seal, (round(cx - seal.width / 2), round(cy + .948 * r - seal.height / 2)))
        shell.alpha_composite(ornaments)
        uncovered = ImageChops.invert(ornaments.getchannel("A").resize(size, Image.Resampling.BOX))
        for name in masks:
            if name != "ward":
                masks[name] = ImageChops.multiply(masks[name], uncovered)

    shell = shell.resize(size, Image.Resampling.LANCZOS)
    # Opaque occupied pixels work with the Windows color key and the X11 shape.
    contour = shell.getchannel("A").point(lambda value: 255 if value >= 128 else 0)
    shell.putalpha(contour)
    if selection:
        edge = ImageChops.subtract(contour, contour.filter(ImageFilter.MinFilter(3)))
        shell.paste(selection, (0, 0, width, height), edge)
    for name in masks:
        masks[name] = ImageChops.multiply(masks[name], contour)
    ward_progress = None
    if has_ward:
        cut = np.clip((angle - (ward_start + 2)) / (ward_end - ward_start - 4), 0, 1)
        ward_progress = Image.fromarray(np.rint(cut * 255).astype(np.uint8)).resize(size, Image.Resampling.NEAREST)
    return shell, masks, glass.resize(size, Image.Resampling.BOX), ward_progress


def resource_globe_liquid(mask, glass, color):
    rgb = ImageColor.getrgb(color)
    highlight = tuple(round(value * .28 + 177) for value in rgb)
    deep = tuple(round(value * .18) for value in rgb)
    liquid = ImageOps.colorize(glass, deep, highlight, mid=rgb).convert("RGBA")
    liquid.putalpha(mask)
    return liquid


def _resource_frame(width, height, theme, radius, selection, endcaps):
    w, h = width * _AA, height * _AA
    shadow, metal, light, shade = _METAL[theme]
    rounding = min(radius * _AA, (w - 1) // 2, (h - 1) // 2)
    rail = _resource_rail(w, h)
    image = Image.new("RGBA", (w, h), shadow)
    draw = ImageDraw.Draw(image)

    def bezel(inset, fill, outline=None, weight=1):
        draw.rounded_rectangle((inset, inset, w - 1 - inset, h - 1 - inset),
                               radius=max(0, rounding - inset), fill=fill, outline=outline, width=weight)

    bezel(1, metal)
    bezel(rail, (0, 0, 0, 0))
    texture = _ornament(theme, 0)
    if texture is not None:
        # Scale the embossed rail by height and repeat it across wider bars.
        tile = texture.resize((max(1, min(w, h * 2)), rail), Image.Resampling.LANCZOS)
        lower = ImageOps.flip(tile)
        for x in range(0, w, tile.width):
            image.alpha_composite(tile, (x, 0))
            image.alpha_composite(lower, (x, h - rail))
    if rounding < (w - 2) // 2:
        draw.line((rounding + 1, 1, w - rounding - 2, 1), fill=light, width=1)
        draw.line((rounding + 1, h - 2, w - rounding - 2, h - 2), fill=shade, width=1)

    cap_width = resource_ornament_width(width, height) * _AA if endcaps else 0
    cap = _ornament(theme, 1) if cap_width else None
    if cap is not None:
        cap = cap.resize((cap_width, h), Image.Resampling.LANCZOS)
        # Blend the ends of the relief into the cut metal lip.
        ramp = Image.new("L", (cap_width, 1))
        ramp.putdata([min(255, round((cap_width - 1 - x) * 900 / cap_width)) for x in range(cap_width)])
        cap.putalpha(ImageChops.multiply(cap.getchannel("A"), ramp.resize(cap.size)))
        image.alpha_composite(cap)
        image.alpha_composite(ImageOps.mirror(cap), (w - cap_width, 0))

    start = max(rail, cap_width, rounding)
    end = w - start - 1
    if start < end:
        # Shade only the edges of the liquid, leaving the number band unobstructed.
        for offset, opacity in enumerate((78, 48, 24)):
            y = rail + offset
            if y < h // 3:
                draw.line((start, y, end, y), fill=(31, 15, 12, opacity))
                draw.line((start, h - 1 - y, end, h - 1 - y), fill=(15, 7, 10, opacity))
    if selection:
        bezel(0, None, selection, _AA)

    # Resolve the outside silhouette to whole pixels for Tk's color-keyed window.
    contour = Image.new("L", (w, h))
    ImageDraw.Draw(contour).rounded_rectangle((0, 0, w - 1, h - 1), radius=rounding, fill=255)
    contour = contour.resize((width, height), Image.Resampling.BOX).point(lambda alpha: 255 if alpha >= 128 else 0)
    image = image.resize((width, height), Image.Resampling.LANCZOS)
    image.putalpha(ImageChops.multiply(image.getchannel("A"), contour))
    return image


def _resource_divider(width, height, theme):
    frame = overlay_frame(width, height, theme, "resource_border")
    thickness = max(1, round(_resource_rail(width * _AA, height * _AA) / _AA))
    length = min(width, height)
    start = (width - length) // 2
    rail = frame.crop((start, 0, start + length, thickness)).transpose(Image.Transpose.ROTATE_270)
    divider = Image.new("RGBA", (thickness, height))
    for y in range(0, height, length):
        divider.paste(rail, (0, y))
    return divider


def _icon_frame(width, height, theme, kind):
    art = _ornament(theme, 2)
    if art is not None and kind == "charm" and theme in ("Vaal", "Divinity"):
        return art.resize((width, height), Image.Resampling.LANCZOS)
    frame = Image.new("RGBA", (width, height))
    shadow, metal, _, _ = _METAL[theme]
    draw = ImageDraw.Draw(frame)
    bounds = (0, 0, width - 1, height - 1)
    if art is None:
        draw.rectangle(bounds, outline=shadow)
        draw.rectangle((1, 1, width - 2, height - 2), outline=metal)
    else:
        # Cover the slot perimeter under the painted edges.
        extent = min(width, height)
        rim = round(extent / 26) if theme == "Vaal" else (extent + 15) // 16
        # Charm and effect artwork starts one pixel in from the slot perimeter.
        draw.rectangle(bounds, outline=shadow, width=max(1 if kind == "skill" else 2, rim))
        frame.alpha_composite(art.resize((width, height), Image.Resampling.LANCZOS))
    return frame


def slot_recess(theme):
    colors = _SLOT_SEALS.get(theme)
    return colors[0] if colors else None


def _slot_seal(width, height, theme):
    seal = Image.new("RGBA", (width, height))
    relief = _ornament(theme, 1)
    if relief is not None:
        recess, highlight, rim = _SLOT_SEALS[theme]
        size = round(min(width, height) * .54)
        relief = relief.crop((8, 2, 152, 146))
        etched = ImageOps.colorize(relief.convert("L"), recess, highlight).convert("RGBA")
        disc = Image.new("L", relief.size)
        ImageDraw.Draw(disc).ellipse((1, 1, relief.width - 2, relief.height - 2), fill=255)
        etched.putalpha(ImageChops.multiply(relief.getchannel("A"), disc))
        left, top = (width - size) // 2, (height - size) * 2 // 5
        ImageDraw.Draw(seal).ellipse((left - 1, top - 1, left + size, top + size), outline=rim)
        seal.alpha_composite(etched.resize((size, size), Image.Resampling.LANCZOS), (left, top))
    return seal


def _app_icon_seal(width, height):
    logo = _overlay_art("va_assets/va_artwork/vaalauras_logo.png")
    if logo is None:
        return None
    seal = Image.new("RGBA", (width, height))
    size = max(1, round(min(width, height) * .60))
    logo = logo.resize((size, size), Image.Resampling.LANCZOS)
    etched = ImageOps.colorize(logo.convert("L"), "#271b1d", "#c08c73",
                              blackpoint=18, whitepoint=133).convert("RGBA")
    etched.putalpha(logo.getchannel("A").point(lambda opacity: round(opacity * .72)))
    seal.alpha_composite(etched, ((width - size) // 2, round(height * .43 - size / 2)))
    return seal


def _divinity_wing(width, height, mirrored):
    wing = _overlay_art("va_assets/va_artwork/vaalauras_divinity_wing.png")
    if wing is None:
        return None
    wing = wing.resize((width, height), Image.Resampling.LANCZOS)
    # Resolve the edge for the transparent, color-keyed overlay window.
    wing.putalpha(wing.getchannel("A").point(lambda alpha: 255 if alpha >= 128 else 0))
    return ImageOps.mirror(wing) if mirrored else wing


def _flask_frame(width, height, theme, radius, selection):
    w, h = width * _AA, height * _AA
    shadow, metal, light, shade = _METAL[theme]
    rounding = min(radius * _AA, (w - 1) // 2, (h - 1) // 2)
    rail = min(max(_AA, round(min(w, h) * .16)), (min(w, h) - 1) // 2)
    image = Image.new("RGBA", (w, h), shadow)
    draw = ImageDraw.Draw(image)

    def bezel(inset, fill, outline=None, weight=1):
        draw.rounded_rectangle((inset, inset, w - 1 - inset, h - 1 - inset),
                               radius=max(0, rounding - inset), fill=fill, outline=outline, width=weight)

    bezel(1, metal)
    bezel(rail, (0, 0, 0, 0))
    texture = _ornament(theme, 0)
    if texture is not None:
        tile = texture.resize((max(1, min(h, w * 2)), rail), Image.Resampling.LANCZOS).rotate(90, expand=True)
        right_tile = ImageOps.mirror(tile)
        for y in range(0, h, tile.height):
            image.alpha_composite(tile, (0, y))
            image.alpha_composite(right_tile, (w - rail, y))
    if rounding < (h - 2) // 2:
        draw.line((1, rounding + 1, 1, h - rounding - 2), fill=light, width=1)
        draw.line((w - 2, rounding + 1, w - 2, h - rounding - 2), fill=shade, width=1)

    start = max(rail, rounding)
    end = h - start - 1
    if start < end:
        for offset, opacity in enumerate((72, 42, 20)):
            x = rail + offset
            if x < w // 3:
                draw.line((x, start, x, end), fill=(31, 15, 12, opacity))
                draw.line((w - 1 - x, start, w - 1 - x, end), fill=(15, 7, 10, opacity))
    if selection:
        bezel(0, None, selection, _AA)

    contour = Image.new("L", (w, h))
    ImageDraw.Draw(contour).rounded_rectangle((0, 0, w - 1, h - 1), radius=rounding, fill=255)
    contour = contour.resize((width, height), Image.Resampling.BOX).point(lambda alpha: 255 if alpha >= 128 else 0)
    image = image.resize((width, height), Image.Resampling.LANCZOS)
    image.putalpha(ImageChops.multiply(image.getchannel("A"), contour))
    return image


@lru_cache(maxsize=128)
def overlay_frame(width, height, theme, kind, radius=0, selection=None):
    """Render artwork at slot size, leaving icons and resource fill visible."""
    if kind in ("resource", "resource_border"):
        return _resource_frame(width, height, theme, radius, selection, endcaps=kind == "resource")
    if kind == "resource_divider":
        return _resource_divider(width, height, theme)
    if kind == "flask":
        return _flask_frame(width, height, theme, radius, selection)
    if kind == "flask_horizontal":
        return _flask_frame(height, width, theme, radius, selection).transpose(Image.Transpose.ROTATE_90)
    if kind == "seal":
        return _app_icon_seal(width, height) if theme in ("Modern", "Vaal") else _slot_seal(width, height, theme)
    if kind in ("wing_left", "wing_right"):
        return _divinity_wing(width, height, kind == "wing_left")
    return _icon_frame(width, height, theme, kind)
