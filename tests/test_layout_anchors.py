import unittest

from vaal_layout_anchors import SnapGuide, clean_anchors, depends_on, resolve_positions, snap_drag, snap_position


class LayoutAnchorTests(unittest.TestCase):
    def setUp(self):
        self.base = {"row": (100, 100, 70, 30), "life": (10, 5, 30, 10), "buff": (10, -10, 15, 15)}
        self.screen = (-50, -20, 800, 600)
        self.anchors = {
            "row": {"primary": dict(target="screen", edge="right", x=-30, y=3)},
            "life": {"primary": dict(target="row", edge="above", x=1, y=-2),
                     "fallback": dict(target="screen", edge="left", x=3, y=0)},
        }

    def test_scaled_chain_preserves_legacy_follower(self):
        placed = resolve_positions(self.base, self.anchors, {"buff": "life"}, self.screen, 2, 3)
        self.assertEqual(placed["row"], (620, 274, 70, 30))
        self.assertEqual(placed["life"], (642, 258, 30, 10))
        self.assertEqual(placed["buff"], (642, 243, 15, 15))

    def test_hidden_target_uses_fallback_until_it_returns(self):
        hidden = {key: rect for key, rect in self.base.items() if key != "row"}
        placed = resolve_positions(hidden, self.anchors, {}, self.screen, 2, 3)
        self.assertEqual(placed["life"], (-44, 275, 30, 10))
        self.assertEqual(resolve_positions(self.base, self.anchors, {}, self.screen, 2, 3)["life"][1], 258)

    def test_checks_primary_fallback_and_legacy_links_for_cycles(self):
        self.anchors["row"]["fallback"] = dict(target="other", edge="above", x=0, y=0)
        self.assertTrue(depends_on("buff", "row", self.anchors, {"buff": "life"}))
        self.assertTrue(depends_on("buff", "other", self.anchors, {"buff": "life"}))
        self.assertFalse(depends_on("row", "buff", self.anchors, {"buff": "life"}))

    def test_old_and_malformed_settings(self):
        self.assertEqual(resolve_positions(self.base, {}, {}, self.screen, 1, 1), self.base)
        self.assertEqual(clean_anchors(self.anchors), self.anchors)
        self.anchors["row"]["primary"]["x"] = float("inf")
        self.anchors["life"]["primary"]["target"] = "life"
        self.assertEqual(clean_anchors(self.anchors), {})

    def test_snap_to_element_keeps_one_pixel_gap_and_aligns_the_other_axis(self):
        screen = (0, 0, 800, 600)
        result = snap_position((334, 178, 60, 20), {"target": (310, 160, 100, 20)}, screen)
        self.assertEqual(result, ((330, 181), (SnapGuide(360, "target"), SnapGuide(180, "target", "below"))))

    def test_distant_element_does_not_pull_a_shared_alignment(self):
        screen = (0, 0, 800, 600)
        result = snap_position((102, 32, 40, 20), {"target": (100, 165, 60, 20)}, screen)
        self.assertEqual(result, ((102, 32), (None, None)))

    def test_snap_to_screen_center_without_a_target(self):
        screen = (0, 0, 800, 600)
        result = snap_position((381, 32, 40, 20), {}, screen)
        self.assertEqual(result, ((380, 32), (SnapGuide(400, None), None)))

    def test_dock_stays_engaged_near_the_snap_boundary(self):
        screen = (0, 0, 800, 600)
        targets = {"target": (310, 160, 100, 20)}
        rect = (330, 190, 60, 20)
        guide = SnapGuide(180, "target", "below")
        self.assertIsNone(snap_position(rect, targets, screen)[1][1])
        self.assertEqual(snap_position(rect, targets, screen, previous_guides=(None, guide))[1][1], guide)

    def test_docks_by_overlap_along_the_edge_without_jumping_to_center(self):
        screen = (0, 0, 800, 600)
        result = snap_position((116, 241, 40, 20), {"tall": (67, 120, 50, 160)}, screen)
        self.assertEqual(result, ((118, 241), (SnapGuide(117, "tall", "right"), None)))

    def test_filters_out_a_snap_that_would_move_the_group_off_screen(self):
        screen = (0, 0, 800, 600)
        result = snap_position((253, 202, 40, 20), {"left": (100, 190, 150, 30), "below": (245, 220, 120, 20)},
                               screen, limits=((253, 400), (0, 600)))
        self.assertEqual(result, ((253, 199), (None, SnapGuide(220, "below", "above"))))

    def test_drag_snaps_each_outer_edge_of_the_selection(self):
        screen = (0, 0, 800, 600)
        group = ((200, 200, 30, 30), (230, 200, 30, 30), (200, 230, 30, 30), (230, 230, 30, 30))
        for axis, target, delta, guide in (
            (1, (200, 165, 60, 30), -4, SnapGuide(195, "target", "below")),
            (1, (200, 266, 60, 30), 5, SnapGuide(266, "target", "above")),
            (0, (165, 200, 30, 60), -4, SnapGuide(195, "target", "right")),
            (0, (266, 200, 30, 60), 5, SnapGuide(266, "target", "left")),
        ):
            for grabbed in group:
                with self.subTest(edge=guide.edge, grabbed=grabbed):
                    position, guides = snap_drag(grabbed, iter(group), {"target": target}, screen, 0, 0,
                                                 grid=1, snap=True, previous_guides=(None, None))
                    self.assertEqual(position, (delta, 0) if axis == 0 else (0, delta))
                    self.assertEqual(guides[axis], guide)


if __name__ == "__main__":
    unittest.main()
