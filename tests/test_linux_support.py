"""Unit tests for native Linux (X11 / XWayland / Proton) support."""

from copy import deepcopy
import ctypes
import gc
import os
from pathlib import Path
import tempfile
import tkinter as tk
from types import SimpleNamespace
import unittest
from unittest import mock

from vaal_app import VaalAurasApp
from vaal_config import DEFAULT_SETTINGS, REFERENCE_SIZE
from vaal_debuff_tracking import DebuffObservation, DebuffTracker
import vaal_hotkeys
from vaal_layout_editor import LayoutEditor
import vaal_linux
from vaal_overlay import OverlayRenderer
import vaal_watchdog


class _FakeWindow:
    def __init__(self, wid=0x1234, frame_hex="0x1234"):
        self._wid = wid
        self._frame_hex = frame_hex

    def winfo_id(self):
        return self._wid

    def wm_frame(self):
        return self._frame_hex


class LinuxX11HelpersTests(unittest.TestCase):
    def setUp(self):
        vaal_linux._FG_CACHE_XID = None
        vaal_linux._FG_CACHE_TIME = 0.0
        vaal_linux._FG_CACHE_RESULT = True

    def test_configure_and_shape_linux_overlay_sets_ewmh_and_xshape_regions(self):
        x11 = mock.Mock()
        x11.XInternAtom.side_effect = lambda _dpy, name, _only: abs(hash(name)) % 10000 + 1
        xext = mock.Mock()
        win = _FakeWindow(wid=0x2000, frame_hex="0x2000")

        with mock.patch.object(vaal_linux, "_thread_display", return_value=(x11, xext, 0x9999)):
            self.assertTrue(vaal_linux.configure_linux_overlay(win))
            self.assertTrue(vaal_linux.set_linux_overlay_shape(win, [(10, 20, 120, 24), (-5, 5, 30, 10), (0, 0, 0, 10)]))

        x11.XChangeProperty.assert_called_once()
        # configure_linux_overlay calls ShapeInput once; set_linux_overlay_shape calls ShapeBounding + ShapeInput.
        self.assertEqual(xext.XShapeCombineRectangles.call_count, 3)
        bounding_call = xext.XShapeCombineRectangles.call_args_list[1]
        input_call = xext.XShapeCombineRectangles.call_args_list[2]
        self.assertEqual(bounding_call.args[2], vaal_linux.SHAPE_BOUNDING)
        self.assertEqual(bounding_call.args[6], 2)  # zero-width rect dropped, negative x clamped
        rects = bounding_call.args[5]
        self.assertEqual((rects[0].x, rects[0].y, rects[0].width, rects[0].height), (10, 20, 120, 24))
        self.assertEqual((rects[1].x, rects[1].y, rects[1].width, rects[1].height), (0, 5, 25, 10))
        self.assertEqual(input_call.args[2], vaal_linux.SHAPE_INPUT)
        self.assertIsNone(input_call.args[5])
        self.assertEqual(input_call.args[6], 0)

    def test_is_poe2_in_foreground_linux_checks_title_and_fails_open_on_wayland(self):
        with (
            mock.patch.object(vaal_linux, "get_active_window", return_value=0x4444),
            mock.patch.object(vaal_linux, "get_window_title", return_value="Path of Exile 2"),
        ):
            self.assertTrue(vaal_linux.is_poe2_in_foreground_linux())

        with (
            mock.patch.object(vaal_linux, "get_active_window", return_value=0x5555),
            mock.patch.object(vaal_linux, "get_window_title", return_value="Mozilla Firefox"),
        ):
            self.assertFalse(vaal_linux.is_poe2_in_foreground_linux())

        # Wayland / missing active window fails open so overlay stays visible.
        with mock.patch.object(vaal_linux, "get_active_window", return_value=None):
            self.assertTrue(vaal_linux.is_poe2_in_foreground_linux())

    def test_focus_window_sends_ewmh_client_message_and_raises(self):
        x11 = mock.Mock()
        x11.XDefaultRootWindow.return_value = 0x100
        x11.XInternAtom.return_value = 42
        with mock.patch.object(vaal_linux, "_thread_display", return_value=(x11, None, 0x9999)):
            self.assertTrue(vaal_linux.focus_window(0x7777))
        x11.XSendEvent.assert_called_once()
        x11.XRaiseWindow.assert_called_once_with(0x9999, 0x7777)
        x11.XFlush.assert_called_once_with(0x9999)


class LinuxOverlayAndEditorTests(unittest.TestCase):
    def test_linux_overlay_skips_transparentcolor_and_updates_xshape_on_active_elements(self):
        root = tk.Tk()
        root.withdraw()
        try:
            renderer = OverlayRenderer()
            renderer.root = root
            renderer.settings = deepcopy(DEFAULT_SETTINGS)
            renderer.stats = {}
            renderer.overlay = None
            renderer.overlay_canvas = None
            renderer._effect_glow_layer = None
            renderer._effect_glow_failed = False
            renderer._overlay_cache = {}
            renderer._last_overlay_ver = None
            renderer._ui_dirty_counter = 0
            renderer._stats_version = 0
            renderer.overlay_test_mode = True
            renderer._sample_glow_start = 0.0
            renderer._charm_views = ()
            renderer._flask_views = ()
            renderer._selected_effect_slots = ()
            renderer._skill_cooldown_states = {}
            renderer._skill_counts = {}
            renderer._skill_glory = {}
            renderer._icon_cache = {}
            renderer._swipe_cache = {}
            renderer._glow_cache = {}
            renderer._cd_font_cache = {}
            renderer.skill_catalog = SimpleNamespace(icon_path=lambda *_a, **_k: None)
            renderer.monitor_options = [{"left": 0, "top": 0, "width": REFERENCE_SIZE[0], "height": REFERENCE_SIZE[1]}]
            renderer._cached_monitor = renderer.monitor_options[0]
            renderer._effect_trackers = {kind: DebuffTracker() for kind in ("buffs", "debuffs")}

            with (
                mock.patch("vaal_overlay.sys.platform", "linux"),
                mock.patch("vaal_overlay.configure_linux_overlay", return_value=True) as cfg_linux,
                mock.patch("vaal_overlay.set_linux_overlay_shape", return_value=True) as shape_linux,
                mock.patch("vaal_overlay.make_click_through"),
            ):
                renderer._create_overlay()
                cfg_linux.assert_called_once_with(renderer.overlay)
                renderer._render_overlay_inplace(renderer._cached_monitor, (), ())
                self.assertEqual(shape_linux.call_count, 1)
                first_shape = shape_linux.call_args.args[1]
                self.assertGreater(len(first_shape), 0)

                # Calling again with identical visible rects skips redundant XShape IPC.
                renderer._render_overlay_inplace(renderer._cached_monitor, (), ())
                self.assertEqual(shape_linux.call_count, 1)
                renderer._destroy_overlay()
        finally:
            root.destroy()

    def test_linux_layout_editor_builds_without_win32_apis_or_transparentcolor(self):
        root = tk.Tk()
        root.withdraw()
        try:
            monitor = {"left": 0, "top": 0, "width": 640, "height": 360}
            with (
                mock.patch("vaal_layout_editor.sys.platform", "linux"),
                mock.patch("vaal_layout_editor._linux_toplevel_window_id", return_value=0x8888),
            ):
                editor = LayoutEditor(
                    root, monitor, 1.0, 1.0, {}, {"life": "Life"},
                    lambda _anchors: ({"life": (100, 100, 180, 24)}, {}),
                    lambda _name: [], lambda _anchors: None, lambda _anchors: [],
                    set_icon_geometry=lambda *_a: None,
                )
                self.assertFalse(editor._is_win32)
                self.assertIsNone(editor.intro)
                self.assertTrue(editor.scene_revealed)
                self.assertEqual(editor.hwnd, 0x8888)
                editor.window.destroy()
        finally:
            root.destroy()


class LinuxWatchdogScrollAndHotkeysTests(unittest.TestCase):
    def test_linux_client_log_paths_include_steam_flatpak_vdf_and_env_override(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            steam_apps = home / ".local/share/Steam/steamapps"
            steam_apps.mkdir(parents=True)
            extra = home / "ssd/SteamLibrary"
            (steam_apps / "libraryfolders.vdf").write_text(
                f'"libraryfolders"\n{{\n\t"1"\n\t{{\n\t\t"path"\t\t"{extra.as_posix()}"\n\t}}\n}}\n',
                encoding="utf-8",
            )
            custom_log = home / "custom/Client.txt"
            with (
                mock.patch("vaal_watchdog.sys.platform", "linux"),
                mock.patch("vaal_watchdog.Path.home", return_value=home),
                mock.patch.dict(os.environ, {"POE2_CLIENT_LOG": str(custom_log)}, clear=False),
            ):
                paths = vaal_watchdog._default_client_log_paths()

        self.assertEqual(paths[0], custom_log)
        self.assertIn(home / ".local/share/Steam/steamapps/common/Path of Exile 2/logs/Client.txt", paths)
        self.assertIn(extra / "steamapps/common/Path of Exile 2/logs/Client.txt", paths)
        self.assertIn(
            home / ".var/app/com.valvesoftware.Steam/.local/share/Steam/steamapps/common/Path of Exile 2/logs/Client.txt",
            paths,
        )

    def test_mousewheel_supports_linux_button_4_and_button_5(self):
        app = VaalAurasApp.__new__(VaalAurasApp)
        scroll_canvas = mock.Mock()
        scroll_canvas.winfo_class.return_value = "Canvas"
        scroll_canvas.master = None
        app.scroll_canvas = scroll_canvas
        app.root = mock.Mock()
        app.root.winfo_containing.return_value = scroll_canvas

        app._on_mousewheel(SimpleNamespace(x_root=10, y_root=10, num=4, delta=0))
        app._on_mousewheel(SimpleNamespace(x_root=10, y_root=10, num=5, delta=0))
        self.assertEqual(
            scroll_canvas.yview_scroll.call_args_list,
            [mock.call(-1, "units"), mock.call(1, "units")],
        )

    def test_x11_hotkeys_grab_dispatch_and_ungrab_cleanly(self):
        # Destroyed Tk windows from earlier tests can still be in reference cycles.
        # Collect them on this thread before the listener can trigger cyclic GC.
        gc.collect()
        x11 = mock.Mock()
        x11.XOpenDisplay.return_value = 0x1111
        x11.XDefaultRootWindow.return_value = 0x2222
        x11.XKeysymToKeycode.side_effect = lambda _dpy, ks: {ord("1"): 10, ord("2"): 11, 0x006C: 46}.get(ks, 0)
        x11.XConnectionNumber.return_value = 7
        x11.XSetErrorHandler.return_value = None

        delivered = [False]

        def fake_select(rlist, _w, _x, _timeout):
            if not delivered[0]:
                delivered[0] = True
                return (rlist, [], [])
            return ([], [], [])

        pending_calls = [1, 0]

        def fake_pending(_dpy):
            return pending_calls.pop(0) if pending_calls else 0

        def fake_next_event(_dpy, ev_ptr):
            ev = ctypes.cast(ev_ptr, ctypes.POINTER(vaal_linux.XEvent)).contents
            ev.xkey.type = vaal_linux.KEY_PRESS
            ev.xkey.keycode = 10
            ev.xkey.state = vaal_linux.CONTROL_MASK | vaal_linux.MOD2_MASK  # NumLock active
            return 0

        x11.XPending.side_effect = fake_pending
        x11.XNextEvent.side_effect = fake_next_event

        hit = mock.Mock()
        unlock_hit = mock.Mock()
        with (
            mock.patch.object(vaal_hotkeys, "load_x11", return_value=(x11, None)),
            mock.patch("vaal_hotkeys.select.select", side_effect=fake_select),
        ):
            hk = vaal_hotkeys.X11Hotkeys({1: hit, 2: mock.Mock()}, unlock_action=unlock_hit)
            # Wait briefly for event processing then dispatch on main thread
            hk._stop.wait(0.05)
            hk.dispatch()
            hk.close()

        self.assertEqual(hk.unavailable, ())
        hit.assert_called_once()
        # 3 grabbed shortcuts (Ctrl+1, Ctrl+2, Ctrl+Alt+L) x 4 lock-mask combos = 12 grabs and 12 ungrabs.
        self.assertEqual(x11.XGrabKey.call_count, 12)
        self.assertEqual(x11.XUngrabKey.call_count, 12)
        x11.XCloseDisplay.assert_called_once_with(0x1111)


if __name__ == "__main__":
    unittest.main()
