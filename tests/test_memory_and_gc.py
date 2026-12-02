"""Tests for bounded UI caches, message queue backpressure, and main-thread GC hygiene."""

from collections import OrderedDict
import gc
import queue
import threading
import tkinter as tk
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import weakref

import vaal_gc
from vaal_app import VaalAurasApp, _CoalescingMessageQueue
from vaal_capture import _reclaim_cuda_idle_cache
from vaal_gpu_backend import _safe_gc_collect
from vaal_gpu_ocr import _GpuCrnnReader
from vaal_layout_presets import layout_snapshot
from vaal_overlay import (
    _CD_FONT_CACHE_MAX,
    _ICON_CACHE_MAX,
    _SWIPE_CACHE_MAX,
    OverlayRenderer,
    _lru_get,
    _lru_put,
)
from vaal_preview_layer import PreviewOpacityLayer
from test_app_themes import _make_minimal_app


class MemoryAndGcHardeningTests(unittest.TestCase):
    def test_lru_helpers_bound_both_ordered_and_plain_dicts(self):
        for cache in (OrderedDict(), {}):
            with self.subTest(cache_type=type(cache).__name__):
                _lru_put(cache, "a", 1, 3)
                _lru_put(cache, "b", 2, 3)
                _lru_put(cache, "c", 3, 3)
                # Touch "a" so "b" becomes least recently used.
                self.assertEqual(_lru_get(cache, "a"), 1)
                _lru_put(cache, "d", 4, 3)
                self.assertEqual(list(cache.keys()), ["c", "a", "d"])

    def test_overlay_swipe_icon_and_font_caches_stay_bounded(self):
        root = tk.Tk()
        root.withdraw()
        try:
            renderer = OverlayRenderer()
            renderer.root = root
            renderer._swipe_cache = OrderedDict()
            renderer._icon_cache = OrderedDict()
            renderer._cd_font_cache = OrderedDict()

            with patch("vaal_overlay._SWIPE_CACHE_MAX", 4):
                for step in range(1, 9):
                    renderer._get_cd_swipe(20, 20, step)
                self.assertEqual(len(renderer._swipe_cache), 4)
                self.assertEqual(list(renderer._swipe_cache.keys()), [(20, 20, s) for s in (5, 6, 7, 8)])

            with patch("vaal_overlay._CD_FONT_CACHE_MAX", 3):
                for px in (10, 12, 14, 16, 18):
                    renderer._cooldown_font(px)
                self.assertEqual(len(renderer._cd_font_cache), 3)
                self.assertEqual(list(renderer._cd_font_cache.keys()), [14, 16, 18])

            self.assertGreater(_ICON_CACHE_MAX, 0)
            self.assertGreater(_SWIPE_CACHE_MAX, 0)
            self.assertGreater(_CD_FONT_CACHE_MAX, 0)
        finally:
            root.destroy()

    def test_coalescing_message_queue_bounds_snapshots_and_preserves_critical_events(self):
        mq = _CoalescingMessageQueue(max_events=20)
        stop_ev = threading.Event()

        # Repeated state snapshots coalesce in place instead of piling up unboundedly.
        for i in range(100):
            mq.put(("buffs", (stop_ev, float(i), (f"obs-{i}",), "ok", None)))
            mq.put(("skills", ({f"s{i}": i}, {}, {})))
            mq.put(("diagnostic", f"diag-{i}"))
        self.assertEqual(mq.qsize(), 3)
        drained = []
        while not mq.empty():
            drained.append(mq.get_nowait())
        self.assertEqual(
            drained,
            [
                ("buffs", (stop_ev, 99.0, ("obs-99",), "ok", None)),
                ("skills", ({"s99": 99}, {}, {})),
                ("diagnostic", "diag-99"),
            ],
        )
        with self.assertRaises(queue.Empty):
            mq.get_nowait()

        # gc_collect merges boolean flags when coalesced.
        mq.put(("gc_collect", (True, False)))
        mq.put(("gc_collect", (False, True)))
        self.assertEqual(mq.qsize(), 1)
        self.assertEqual(mq.get_nowait(), ("gc_collect", (True, True)))

        # Critical lifecycle events survive when non-critical events flood the cap.
        mq.put(("status", "running"))
        for i in range(40):
            mq.put(("log", f"spam-{i}"))
        self.assertLessEqual(mq.qsize(), 20)
        items = []
        while not mq.empty():
            items.append(mq.get_nowait())
        self.assertIn(("status", "running"), items)

        mq.put(("log", "temp"))
        mq.clear()
        self.assertTrue(mq.empty())

    def test_safe_gc_collect_avoids_off_thread_collection_while_tk_root_exists(self):
        root = tk.Tk()
        root.withdraw()
        try:
            with patch("vaal_gpu_backend.gc.collect") as mock_collect:
                # On main thread, collection executes directly.
                _safe_gc_collect()
                self.assertEqual(mock_collect.call_count, 1)

                # On a background thread while Tk has a live root, off-thread gc.collect is skipped.
                ran = threading.Event()

                def bg():
                    _safe_gc_collect()
                    ran.set()

                t = threading.Thread(target=bg)
                t.start()
                t.join(timeout=2.0)
                self.assertTrue(ran.is_set())
                self.assertEqual(mock_collect.call_count, 1)
        finally:
            root.destroy()

        # Once no Tk default root exists, background thread collection is allowed.
        with patch("vaal_gpu_backend.gc.collect") as mock_collect:
            ran = threading.Event()

            def bg_headless():
                _safe_gc_collect()
                ran.set()

            t = threading.Thread(target=bg_headless)
            t.start()
            t.join(timeout=2.0)
            self.assertTrue(ran.is_set())
            self.assertEqual(mock_collect.call_count, 1)

    def test_ui_gc_collects_cycles_on_main_thread_even_after_root_is_destroyed(self):
        class Cycle:
            pass

        with patch.object(vaal_gc, "_ui_interpreter", None), patch("vaal_gc.atexit.register") as on_exit:
            gc_enabled = gc.isenabled()
            thresholds = gc.get_threshold()
            root = vaal_gc.create_ui_root()
            try:
                root.destroy()
                self.assertIs(vaal_gc._ui_interpreter, root.tk)
                on_exit.assert_called_once_with(gc.collect)
                self.assertFalse(gc.isenabled())
                gc.set_threshold(0, 0, 0)
                cycles = []
                for _ in range(32):
                    cycle = Cycle()
                    cycle.ref = cycle
                    cycles.append(weakref.ref(cycle))
                del cycle

                worker_allowed = []

                def try_worker_gc():
                    worker_allowed.append(vaal_gc.can_collect_here())
                    vaal_gc.collect_ui_cycles()
                    _safe_gc_collect()

                worker = threading.Thread(target=try_worker_gc)
                worker.start()
                worker.join(timeout=2)
                self.assertEqual(worker_allowed, [False])
                self.assertTrue(all(ref() is not None for ref in cycles))
                vaal_gc.collect_ui_cycles()
                self.assertTrue(all(ref() is None for ref in cycles))
            finally:
                gc.set_threshold(*thresholds)
                if gc_enabled:
                    gc.enable()

    def test_preview_opacity_layer_clears_image_refs_on_delete_and_destroy(self):
        root = tk.Tk()
        root.withdraw()
        try:
            canvas = tk.Canvas(root, width=100, height=100)
            layer = PreviewOpacityLayer(canvas, 60)
            photo = tk.PhotoImage(master=root, width=8, height=8)
            item = layer.create_image(0, 0, anchor="nw", image=photo)
            self.assertIn(item, layer._images)

            layer.delete(item)
            self.assertNotIn(item, layer._images)

            layer.create_image(0, 0, anchor="nw", image=photo)
            layer.delete("all")
            self.assertEqual(layer._images, {})

            layer.create_image(0, 0, anchor="nw", image=photo)
            layer._fonts["sample"] = (None, 10)
            layer.destroy()
            self.assertIsNone(layer._photo)
            self.assertEqual(layer._images, {})
            self.assertEqual(layer._fonts, {})
        finally:
            root.destroy()

    def test_stop_drains_messages_and_runs_main_thread_gc(self):
        app = VaalAurasApp.__new__(VaalAurasApp)
        app._clear_skill_switch = Mock()
        app.stop_event = threading.Event()
        app.worker = None
        app.messages = _CoalescingMessageQueue()
        app.messages.put(("diagnostic", "stale"))
        app._sound_alert_state = Mock()
        app._sound_player = Mock()
        app._effect_trackers = {}
        app._destroy_overlay = Mock()
        app._sync_overlay_button = Mock()
        app.detection_note = Mock()
        app._run_main_thread_gc = Mock()

        app.stop()

        self.assertTrue(app.messages.empty())
        app._run_main_thread_gc.assert_called_once_with(cuda_empty_cache=True, trim=True)

    def test_reclaim_cuda_idle_cache_respects_threshold_and_force(self):
        cpu_dev = SimpleNamespace(type="cpu")
        cuda_dev = SimpleNamespace(type="cuda")

        empty_cache = Mock()
        fake_torch = SimpleNamespace(
            cuda=SimpleNamespace(
                memory_reserved=Mock(return_value=140 * 1048576),
                memory_allocated=Mock(return_value=120 * 1048576),
                empty_cache=empty_cache,
            )
        )
        # CPU device never triggers CUDA cache cleanup.
        self.assertFalse(_reclaim_cuda_idle_cache(fake_torch, cpu_dev, force=True))
        empty_cache.assert_not_called()

        # Below 32 MB idle threshold -> no empty_cache unless forced.
        self.assertFalse(_reclaim_cuda_idle_cache(fake_torch, cuda_dev, force=False, min_idle_mb=32.0))
        empty_cache.assert_not_called()

        # Forced cleanup always calls empty_cache on CUDA/ROCm.
        self.assertTrue(_reclaim_cuda_idle_cache(fake_torch, cuda_dev, force=True, min_idle_mb=32.0))
        self.assertEqual(empty_cache.call_count, 1)

        # At/above threshold (80 MB idle) -> triggers automatic empty_cache.
        fake_torch.cuda.memory_reserved.return_value = 200 * 1048576
        self.assertTrue(_reclaim_cuda_idle_cache(fake_torch, cuda_dev, force=False, min_idle_mb=32.0))
        self.assertEqual(empty_cache.call_count, 2)

        # Non-numeric mocks or exceptions fail safe without crashing.
        bad_torch = SimpleNamespace(
            cuda=SimpleNamespace(
                memory_reserved=Mock(return_value=Mock()),
                memory_allocated=Mock(return_value=Mock()),
                empty_cache=Mock(),
            )
        )
        self.assertFalse(_reclaim_cuda_idle_cache(bad_torch, cuda_dev, force=False))
        bad_torch.cuda.empty_cache.assert_not_called()

    def test_skill_switch_prompt_rescan_layout_and_relog_trigger_vram_gc_cleanup(self):
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        app = _make_minimal_app(root)
        app.stop_event = threading.Event()
        app._run_main_thread_gc = Mock()
        slot = app.settings["skills"]["slots"][0]
        slot.update(name="Blink", cooldown=0.0)
        key = slot.get("detect_id") or slot["key"]
        detected = {key: "Leap Slam"}

        with patch("vaal_app.is_poe2_in_foreground", return_value=False):
            # 1. Opening the "Different skills detected" prompt cleans VRAM + RAM.
            app._review_detected_skills(app.stop_event, detected)
            self.assertIsNotNone(app._skill_switch_prompt)
            app._run_main_thread_gc.assert_called_once_with(cuda_empty_cache=True, trim=True)
            app._dismiss_skill_switch_prompt()

            # 2. Accepting a skill rescan cleans VRAM + RAM.
            app._run_main_thread_gc.reset_mock()
            req = (app.stop_event, app._skill_assignment_signature())
            app._skill_rescan_request = req
            app._accept_skill_rescan(req, detected)
            app._run_main_thread_gc.assert_called_once_with(cuda_empty_cache=True, trim=True)

            # 3. Switching to a saved layout cleans VRAM + RAM.
            app._run_main_thread_gc.reset_mock()
            app._apply_saved_layout(layout_snapshot(app.settings))
            app._run_main_thread_gc.assert_called_once_with(cuda_empty_cache=True, trim=True)

            # 4. Receiving character_relogged cleans VRAM + RAM on the main thread.
            app._run_main_thread_gc.reset_mock()
            app.messages = _CoalescingMessageQueue()
            app.overlay = None
            app._update_status = Mock()
            app._cd_anim_sig = Mock(return_value=())
            app._effect_views = Mock(return_value=())
            app._update_perf_display = Mock()
            app.messages.put(("character_relogged", app.stop_event))
            app._tick()
            app._run_main_thread_gc.assert_called_once_with(cuda_empty_cache=True, trim=True)

    def test_gpu_crnn_dim_cache_is_bounded(self):
        reader = _GpuCrnnReader.__new__(_GpuCrnnReader)
        reader.img_h = 64
        reader._dim_cache = {}
        for w in range(1, 310):
            tw = reader._get_target_w(24, w)
            self.assertGreaterEqual(tw, 16)
        self.assertLessEqual(len(reader._dim_cache), 256)

    def test_main_thread_gc_is_deferred_while_skill_cooldown_animates(self):
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        app = _make_minimal_app(root)
        app.status = "warning"
        app.overlay = None
        app.messages = _CoalescingMessageQueue()
        app._update_status = Mock()
        app._effect_views = Mock(return_value=())
        app._update_perf_display = Mock()
        app._run_main_thread_gc = Mock()
        cd_active = [True]
        app._cd_anim_sig = lambda: (("slot_rmb", 20, "0.4", 0),) if cd_active[0] else ()

        with patch("vaal_app.is_poe2_in_foreground", return_value=False), \
                patch("vaal_app.collect_ui_cycles") as collect_ui_cycles:
            app.messages.put(("gc_collect", (True, True)))
            app._tick()
            # Must NOT pause main thread while a cooldown swipe is animating.
            app._run_main_thread_gc.assert_not_called()
            collect_ui_cycles.assert_called_once_with(young_only=True)
            self.assertEqual(app._deferred_gc, (True, True))

            # Once cooldown finishes, the deferred GC executes immediately on the next tick.
            cd_active[0] = False
            app._tick()
            app._run_main_thread_gc.assert_called_once_with(cuda_empty_cache=True, trim=True)
            self.assertIsNone(app._deferred_gc)


if __name__ == "__main__":
    unittest.main()
