import tkinter as tk
import unittest
from itertools import permutations

from PIL import ImageTk

from vaal_overlay import _bar_points
from vaal_preview_layer import PreviewOpacityLayer
from test_app_themes import _make_minimal_app


class PreviewScalingTests(unittest.TestCase):
    def setUp(self):
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        self.root = root

    def test_one_pixel_seams_survive_preview_resizing(self):
        app = _make_minimal_app(self.root)
        app.settings["skills"]["gap"] = 1
        bars, _, slots, icons, _ = app._layout_geometry()
        original = {**bars, **slots, **icons}
        seams = [
            (axis, left, right)
            for axis in (0, 1)
            for left, right in permutations(original, 2)
            if original[left][axis] + original[left][axis + 2] + 1 == original[right][axis]
            and max(original[left][1 - axis], original[right][1 - axis])
            < min(original[key][1 - axis] + original[key][3 - axis] for key in (left, right))
        ]
        self.assertTrue(any(axis == 0 for axis, _, _ in seams))
        self.assertTrue(any(axis == 1 for axis, _, _ in seams))

        for width, height in ((407, 148), (596, 206), (973, 302), (1500, 700)):
            with self.subTest(width=width, height=height):
                app._draw_preview(width, height, ())
                rendered = {**app._preview_bars, **app._skill_slot_rects, **app._effect_slot_rects}
                for axis, left, right in seams:
                    gap = rendered[right][axis] - rendered[left][axis] - rendered[left][axis + 2]
                    self.assertEqual(gap, 1, (left, right))
                self.assertEqual(app._layout_geometry()[0], bars)

    def test_translucent_bar_polygons_leave_the_seam_transparent(self):
        canvas = tk.Canvas(self.root)
        for radius in (0, 3):
            with self.subTest(radius=radius):
                layer = PreviewOpacityLayer(canvas, 70)
                layer.create_polygon(*_bar_points(5, 5, 20, 12, radius), smooth=bool(radius),
                                     fill="#ff0000", outline="")
                layer.create_polygon(*_bar_points(26, 5, 20, 12, radius), smooth=bool(radius),
                                     fill="#0000ff", outline="")
                layer.paint(50, 30)
                left, top = map(int, canvas.coords(layer._item))
                pixels = ImageTk.getimage(layer._photo).getchannel("A")
                self.assertEqual([pixels.getpixel((x - left, 10 - top)) for x in (24, 25, 26)], [178, 0, 178])
                layer.destroy()
