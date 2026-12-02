"""Tests for the PoE-style performance metric graph, self-cost exclusion, and Save Session logs."""

from copy import deepcopy
import ctypes
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import tkinter as tk
from types import SimpleNamespace
import unittest
from unittest import mock

import numpy as np

from vaal_app import VaalAurasApp
from vaal_capture import _install_cuda_ocr_gpu_timer
from vaal_capture_backend import _DxgiMultiRoiCapture
from vaal_config import DEFAULT_SETTINGS, STAT_NAMES
from vaal_gpu_backend import GpuAdapter, _PooledOrtSession
from vaal_gpu_capture import _GpuFrameChecker
from vaal_layout_share import IMPORT_SECTIONS, decode_layout, encode_layout, select_layout_settings
from vaal_perf_monitor import (
    FRAME_BUDGET_MS,
    PERF_OVERLAY_POSITIONS,
    PERF_SAMPLE_INTERVAL,
    PerfGraphWidget,
    PerfOverlayWindow,
    PerfSessionRecorder,
    _NvmlGpmTensorSampler,
    add_thread_gpu_ms,
    monitor_refresh_hz,
    process_ram_mb,
    process_vram_info,
    reset_thread_gpu_ms,
    set_perf_tracking_active,
    take_thread_gpu_ms,
)
from vaal_resources import Stat
from vaal_skills import _SkillCatalog
from vaal_debuff_tracking import DebuffTracker


class PerfMonitorLogicTests(unittest.TestCase):
    def tearDown(self):
        set_perf_tracking_active(False)
        reset_thread_gpu_ms()

    def test_self_graph_cost_and_ram_offset_are_excluded_from_reported_metrics(self):
        clock = [100.0]
        proc_cpu = [10.0]
        rec = PerfSessionRecorder(
            ram_probe=lambda: 312.5,
            vram_probe=lambda _c, _d: (245.0, 12288.0),
            cpu_time_probe=lambda: proc_cpu[0],
            clock_probe=lambda: clock[0],
            cpu_count=16,
        )
        try:
            rec.set_enabled(True)
            rec.set_graph_ram_offset(12.5)
            rec.set_active_backend("CUDA NVIDIA", cuda_index=0)
            # Simulate 1.0 s elapsed: 265 ms process CPU time, of which 25 ms is perf-graph overhead.
            # Net app CPU = 240 ms across 16 cores (16,000 ms capacity) -> exactly 1.5% CPU.
            clock[0] += 1.0
            proc_cpu[0] += 0.265
            rec.record_worker_cycle(
                12.0, 6.0,
                stages={"capture_ms": 2.0, "checker_ms": 0.5, "skills_ms": 1.5, "resources_ms": 14.0},
            )
            rec.record_ui_work(3.0)
            rec.record_self_graph_ms(25.0)  # Must be subtracted from OS CPU time, never added!

            snap = rec.sample(status="running", poll_delay=0.10)
            self.assertAlmostEqual(snap.cpu_pct, 1.5, places=1)
            self.assertAlmostEqual(snap.gpu_pct, 6.0, places=1)
            self.assertAlmostEqual(snap.cpu_ms, round(0.015 * FRAME_BUDGET_MS, 2), places=2)
            self.assertAlmostEqual(snap.gpu_ms, round(0.060 * FRAME_BUDGET_MS, 2), places=2)
            self.assertAlmostEqual(snap.ram_mb, 300.0, places=1)
            self.assertAlmostEqual(snap.vram_mb, 245.0, places=1)
            self.assertAlmostEqual(snap.self_graph_ms, 25.0, places=2)
            self.assertEqual(snap.engine, "CUDA NVIDIA")

            report = rec.build_session_report(status="running")
            self.assertEqual(report["performance_summary"]["metric_basis"], "system_usage_pct")
            self.assertEqual(report["performance_summary"]["cpu_count"], 16)
            self.assertEqual(report["performance_summary"]["monitor_refresh_hz"], 60.0)
            self.assertEqual(report["performance_summary"]["cpu_pct"]["max"], 1.5)
            self.assertEqual(report["performance_summary"]["gpu_pct"]["max"], 6.0)
            self.assertEqual(report["performance_summary"]["raw_cycle_ms"]["cpu_ms"]["max"], 12.0)
            self.assertEqual(report["performance_summary"]["raw_cycle_ms"]["gpu_ms"]["max"], 6.0)
            self.assertEqual(report["performance_summary"]["excluded_graph_overhead"]["render_ms"]["max"], 25.0)
            self.assertEqual(report["performance_summary"]["excluded_graph_overhead"]["ram_offset_mb"], 12.5)
        finally:
            rec.close()

    def test_cpu_pct_scales_with_cores_ignores_wait_time_and_tracks_live_fps_cleanly(self):
        hz = monitor_refresh_hz({"left": 0, "top": 0, "width": 1920, "height": 1080})
        self.assertGreaterEqual(hz, 24.0)
        self.assertLessEqual(hz, 1000.0)

        # Pure blocking wait (even with high wall-clock capture_ms reported) must read 0.0% CPU.
        clock = [50.0]
        proc_cpu = [5.0]
        rec_16 = PerfSessionRecorder(
            ram_probe=lambda: 200.0,
            vram_probe=lambda _c, _d: (100.0, 8192.0),
            cpu_time_probe=lambda: proc_cpu[0],
            clock_probe=lambda: clock[0],
            cpu_count=16,
        )
        rec_4 = PerfSessionRecorder(
            ram_probe=lambda: 200.0,
            vram_probe=lambda _c, _d: (100.0, 8192.0),
            cpu_time_probe=lambda: proc_cpu[0],
            clock_probe=lambda: clock[0],
            cpu_count=4,
        )
        try:
            rec_16.set_enabled(True)
            rec_4.set_enabled(True)
            rec_16.set_monitor_refresh_hz(165.0)
            qpc_freq = 10_000_000.0

            # 1 s passes with zero OS CPU burn, despite 18 ms DXcam wall wait logged per cycle.
            clock[0] += 1.0
            rec_16.record_present_frames(0, 1_000_000, qpc_freq=qpc_freq)
            rec_16.record_worker_cycle(18.0, 2.0)
            snap_wait = rec_16.sample(status="running", poll_delay=0.10)
            self.assertEqual(snap_wait.cpu_pct, 0.0)
            self.assertAlmostEqual(snap_wait.gpu_pct, 2.0, places=1)
            self.assertFalse(snap_wait.fps_live)
            self.assertEqual(snap_wait.fps_ref, 165.0)

            # Same 200 ms CPU burn over 1.0 s -> 1.3% on 16 cores vs 5.0% on 4 cores.
            rec_16.reset_metrics()
            rec_4.reset_metrics()
            clock[0] += 1.0
            proc_cpu[0] += 0.200
            snap_16 = rec_16.sample(status="running", poll_delay=0.10)
            snap_4 = rec_4.sample(status="running", poll_delay=0.10)
            self.assertAlmostEqual(snap_16.cpu_pct, 1.2, delta=0.11)  # 1.25% rounds to 1.2 or 1.3
            self.assertAlmostEqual(snap_4.cpu_pct, 5.0, places=1)

            # Changing PoE2 FPS across 30..1000 FPS keeps system CPU% and GPU% stable while logging live FPS.
            for target_fps in (30.0, 165.0, 240.0, 1000.0):
                rec_16.reset_metrics()
                rec_16.set_monitor_refresh_hz(165.0)
                t0 = 10_000_000
                dt_ticks = int(0.20 * qpc_freq)
                frames = int(round(target_fps * 0.20))
                rec_16.record_present_frames(frames, t0, qpc_freq=qpc_freq)
                clock[0] += 0.20
                rec_16.record_present_frames(frames, t0 + dt_ticks, qpc_freq=qpc_freq)
                clock[0] += 0.80
                proc_cpu[0] += 0.320  # 2.0% on 16 cores
                rec_16.record_worker_cycle(10.0, 2.0)  # 2.0% GPU duty at 100 ms poll_delay
                snap = rec_16.sample(status="running", poll_delay=0.10)
                self.assertTrue(snap.fps_live)
                self.assertAlmostEqual(snap.fps_ref, target_fps, places=1)
                self.assertAlmostEqual(snap.cpu_pct, 2.0, places=1)
                self.assertAlmostEqual(snap.gpu_pct, 2.0, places=1)

            rec_16.reset_live_fps()
            clock[0] += 0.25
            snap_after = rec_16.sample(status="running", poll_delay=0.10)
            self.assertFalse(snap_after.fps_live)
            self.assertEqual(snap_after.fps_ref, 165.0)
        finally:
            rec_16.close()
            rec_4.close()

    def test_gpu_pct_scales_with_poll_rate_averages_batches_and_real_sleep_reads_near_zero(self):
        import time as _time
        clock = [10.0]
        proc_cpu = [1.0]
        rec = PerfSessionRecorder(
            ram_probe=lambda: 200.0,
            vram_probe=lambda _c, _d: (100.0, 8192.0),
            cpu_time_probe=lambda: proc_cpu[0],
            clock_probe=lambda: clock[0],
            cpu_count=16,
        )
        try:
            rec.set_enabled(True)
            # Same 10 ms GPU call at 0.10 s (10 Hz) vs 0.50 s (2 Hz): 2 Hz reads 5x lower GPU %.
            clock[0] += 0.25
            rec.record_worker_cycle(2.0, 10.0)
            fast_snap = rec.sample(status="running", poll_delay=0.10)
            rec.reset_metrics()
            clock[0] += 0.25
            rec.record_worker_cycle(2.0, 10.0)
            slow_snap = rec.sample(status="running", poll_delay=0.50)
            self.assertAlmostEqual(fast_snap.gpu_pct, 10.0, places=1)
            self.assertAlmostEqual(slow_snap.gpu_pct, 2.0, places=1)

            # One GPU OCR cycle mixed with two non-GPU cycles averages across the batch.
            rec.reset_metrics()
            clock[0] += 0.25
            rec.record_worker_cycle(1.5, 0.0)
            rec.record_worker_cycle(5.0, 6.0)
            rec.record_worker_cycle(1.5, 0.0)
            mixed = rec.sample(status="running", poll_delay=0.10)
            self.assertAlmostEqual(mixed.gpu_pct, 2.0, places=1)

            # GPU % can never exceed 100.0%.
            rec.reset_metrics()
            clock[0] += 0.25
            rec.record_worker_cycle(0.0, 400.0)
            stall = rec.sample(status="running", poll_delay=0.10)
            self.assertLessEqual(stall.gpu_pct, 100.0)
        finally:
            rec.close()

        # Verify default OS time.process_time() ignores real thread sleep (zero wait inflation).
        real_rec = PerfSessionRecorder(
            ram_probe=lambda: 200.0,
            vram_probe=lambda _c, _d: (0.0, 0.0),
        )
        try:
            real_rec.set_enabled(True)
            _time.sleep(0.08)
            snap_sleep = real_rec.sample(status="stopped")
            self.assertLessEqual(snap_sleep.cpu_pct, 1.0)
        finally:
            real_rec.close()

    def test_directml_pooled_session_records_gpu_ms_only_when_tracking_active(self):
        class _FakeOrt:
            def get_providers(self):
                return ["DmlExecutionProvider", "CPUExecutionProvider"]

            def run(self, _outputs, _feed):
                # Busy-wait briefly so elapsed_ms is measurably > 0.
                total = 0
                for i in range(4000):
                    total += i
                return [total]

        pooled = _PooledOrtSession(("dml:0", "craft.onnx"), _FakeOrt())
        reset_thread_gpu_ms()
        set_perf_tracking_active(False)
        pooled.run(["y"], {"input": None})
        self.assertEqual(take_thread_gpu_ms(), 0.0)

        set_perf_tracking_active(True)
        pooled.run(["y"], {"input": None})
        measured = take_thread_gpu_ms()
        self.assertGreater(measured, 0.0)
        # Second take must be cleared to 0.
        self.assertEqual(take_thread_gpu_ms(), 0.0)

    def test_cuda_ocr_gpu_timer_times_only_actual_ocr_calls_without_double_counting(self):
        class _FakeCudaOcr:
            def detect(self, _img):
                total = 0
                for i in range(3000):
                    total += i
                return [total]

            def recognize(self, _img):
                total = 0
                for i in range(3000):
                    total += i
                return [total]

            def readtext(self, img):
                # Nested detect + recognize inside readtext must count once, not 3x.
                return self.detect(img) + self.recognize(img)

        ocr = _install_cuda_ocr_gpu_timer(_FakeCudaOcr())
        # Re-installing must be idempotent (no double-wrapping).
        _install_cuda_ocr_gpu_timer(ocr)

        reset_thread_gpu_ms()
        set_perf_tracking_active(False)
        ocr.readtext(None)
        self.assertEqual(take_thread_gpu_ms(), 0.0)

        set_perf_tracking_active(True)
        # Pure CPU work without calling EasyOCR must record 0.0 ms gpu_ms.
        _ = sum(range(4000))
        self.assertEqual(take_thread_gpu_ms(), 0.0)

        # Direct recognize call records > 0 ms.
        ocr.recognize(None)
        rec_ms = take_thread_gpu_ms()
        self.assertGreater(rec_ms, 0.0)
        self.assertEqual(take_thread_gpu_ms(), 0.0)

        # Nested readtext -> detect + recognize must NOT double-count (recorded <= wall + small slack).
        import time as _time
        t0 = _time.perf_counter()
        ocr.readtext(None)
        wall_ms = (_time.perf_counter() - t0) * 1000.0
        rt_ms = take_thread_gpu_ms()
        self.assertGreater(rt_ms, 0.0)
        self.assertLessEqual(rt_ms, wall_ms + 1.0)

        # CPU _GpuFrameChecker must never add to thread gpu_ms.
        import numpy as _np
        import torch as _torch
        checker = _GpuFrameChecker(_torch.device("cpu"), [], [("q", (0, 8, 0, 8), 0)], {}, {})
        try:
            checker.check_frame(_np.zeros((8, 8, 4), dtype=_np.uint8))
            self.assertEqual(take_thread_gpu_ms(), 0.0)
        finally:
            checker.release()

    def test_save_session_log_writes_complete_sanitized_json_and_tracks_spikes(self):
        rec = PerfSessionRecorder(
            ram_probe=lambda: 410.0,
            vram_probe=lambda _c, _d: (190.0, 8192.0),
        )
        try:
            rec.record_event("session", "App launched")
            rec.set_enabled(True)
            rec.set_active_backend("DirectML", dml_index=0)
            rec.record_worker_cycle(
                14.5, 11.2,
                stages={"capture_ms": 2.0, "resources_ms": 18.0, "effects_ms": 5.7},
                note="OCR spike",
            )
            rec.record_ui_work(1.5)
            rec.sample(status="running")
            rec.record_event("calibration", "Auto recalibration complete.")

            settings = deepcopy(DEFAULT_SETTINGS)
            settings["perf_monitor"]["enabled"] = True
            settings["skills"]["slots"][2]["name"] = "Hammer of the Gods"
            gpus = [GpuAdapter(name="Test GPU", vendor="NVIDIA", dml_index=0, cuda_index=0)]
            monitors = [{"left": 0, "top": 0, "width": 1920, "height": 1080}]

            with TemporaryDirectory() as tmp:
                out_path = Path(tmp) / "session_report.json"
                saved = rec.save_session_log(
                    out_path, settings=settings, gpus=gpus, monitors=monitors, status="running",
                )
                self.assertTrue(saved.is_file())
                data = json.loads(saved.read_text(encoding="utf-8"))

            self.assertEqual(data["app"], "VaalAuras")
            self.assertEqual(data["active_engine"], "DirectML")
            self.assertEqual(data["performance_summary"]["sample_count"], 1)
            self.assertEqual(len(data["spikes_over_20ms"]), 1)
            self.assertGreaterEqual(data["spikes_over_20ms"][0]["total_ms"], 25.0)
            self.assertGreaterEqual(len(data["events"]), 2)
            self.assertEqual(data["samples_format"], ["rel_s", "cpu_pct", "gpu_pct", "ram_mb", "vram_mb"])
            self.assertEqual(len(data["samples"]), 1)
            self.assertEqual(data["gpus"][0]["name"], "Test GPU")
            self.assertEqual(data["monitors"][0]["width"], 1920)
            self.assertEqual(data["settings"]["skills"]["slots"][2]["name"], "Hammer of the Gods")
        finally:
            rec.close()

    def test_session_export_caps_encoded_bytes_and_preserves_latest_events(self):
        rec = PerfSessionRecorder(ram_probe=lambda: 410.0, vram_probe=lambda *_: (190.0, 8192.0))
        self.addCleanup(rec.close)
        rec.sample(status="running", diagnostic_only=True)
        self.assertEqual(rec.snapshot_history(), [])
        for index in range(50):
            rec.record_event("skill_cooldown", f"slot {index}", details_text="é" * 100)
        report = rec.build_session_report(status="running")
        self.assertEqual(report["samples"][0][2:], [None, 410.0, 190.0])

        with TemporaryDirectory() as tmp, mock.patch("vaal_perf_monitor.SESSION_LOG_MAX_BYTES", 8000):
            path = rec.save_session_log(Path(tmp) / "session.json", status="running")
            data = path.read_bytes()
            self.assertLessEqual(len(data), 8000)
            saved = json.loads(data)
        self.assertGreater(saved["export_dropped"]["events"], 0)
        self.assertEqual(saved["events"][-1]["message"], "slot 49")
        self.assertEqual(saved["status"], "running")

    def test_system_memory_probes_return_finite_non_negative_values(self):
        ram_mb = process_ram_mb()
        vram_mb, budget_mb = process_vram_info(None, cuda_index=None, dml_index=None)
        self.assertGreater(ram_mb, 0.0)
        self.assertGreaterEqual(vram_mb, 0.0)
        self.assertGreaterEqual(budget_mb, 0.0)

    def test_perf_monitor_settings_validate_and_stay_local_in_layout_share(self):
        app = VaalAurasApp.__new__(VaalAurasApp)
        loaded = app._settings_from_data({
            "perf_monitor": {
                "enabled": True,
                "show_overlay": True,
                "overlay_position": "Bottom-Left",
                "unit": "pct",
            }
        })
        self.assertTrue(loaded["perf_monitor"]["enabled"])
        self.assertTrue(loaded["perf_monitor"]["show_overlay"])
        self.assertEqual(loaded["perf_monitor"]["overlay_position"], "Bottom-Left")
        self.assertEqual(loaded["perf_monitor"]["unit"], "pct")

        # Invalid values fall back cleanly to defaults (unit defaults to "ms").
        bad = app._settings_from_data({
            "perf_monitor": {"enabled": "yes", "show_overlay": 1, "overlay_position": "Nowhere", "unit": "fps"}
        })
        self.assertFalse(bad["perf_monitor"]["enabled"])
        self.assertFalse(bad["perf_monitor"]["show_overlay"])
        self.assertEqual(bad["perf_monitor"]["overlay_position"], "Top-Right")
        self.assertEqual(bad["perf_monitor"]["unit"], "ms")

        # Layout share keeps local perf_monitor preference intact.
        current = deepcopy(DEFAULT_SETTINGS)
        current["perf_monitor"] = {
            "enabled": True, "show_overlay": True, "overlay_position": "Top-Left", "unit": "ms",
        }
        incoming = deepcopy(DEFAULT_SETTINGS)
        incoming["perf_monitor"] = {
            "enabled": False, "show_overlay": False, "overlay_position": "Bottom-Right", "unit": "pct",
        }
        merged = select_layout_settings(current, incoming, IMPORT_SECTIONS)
        self.assertEqual(merged["perf_monitor"], current["perf_monitor"])

        # Encoded layout code without perf_monitor decodes cleanly.
        exported = deepcopy(DEFAULT_SETTINGS)
        exported.pop("perf_monitor", None)
        decoded = decode_layout(encode_layout(exported))
        self.assertNotIn("perf_monitor", decoded)


class PerfMonitorUiTests(unittest.TestCase):
    def test_exit_prompt_can_cancel_skip_and_retry_saving(self):
        root = tk.Tk()
        self.addCleanup(root.destroy)
        root.update()
        app = VaalAurasApp.__new__(VaalAurasApp)
        app.root = root
        app.settings = deepcopy(DEFAULT_SETTINGS)
        app._close = mock.Mock()
        app.save_session_log = mock.Mock(return_value=None)

        def button(label):
            body = app._quit_prompt.winfo_children()[0]
            actions = body.winfo_children()[-1]
            return next(widget for widget in actions.winfo_children() if widget.cget("text") == label)

        app._request_close()
        self.assertEqual(app._quit_prompt.cget("bg"), app._app_theme().panel)
        button("Save log and quit").invoke()
        app._close.assert_not_called()
        self.assertIsNotNone(app._quit_prompt)
        app.save_session_log.side_effect = lambda **kw: kw["on_error"]("Save failed.")
        button("Save log and quit").invoke()
        app._close.assert_not_called()
        self.assertIsNotNone(app._quit_prompt)
        app.save_session_log.side_effect = None
        button("Cancel").invoke()
        self.assertIsNone(app._quit_prompt)
        app._close.assert_not_called()

        app._request_close()
        button("Quit without saving").invoke()
        app._close.assert_called_once_with()
        app._close.reset_mock()

        app._request_close()
        app.save_session_log.return_value = Path("session.json")
        button("Save log and quit").invoke()
        self.assertIsNone(app._quit_prompt)
        app._close.assert_called_once_with()

    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f"Tk unavailable: {exc}")
        self.root.withdraw()

    def tearDown(self):
        if getattr(self, "root", None) is not None:
            try:
                self.root.destroy()
            except tk.TclError:
                pass

    def test_poe_graph_widget_and_overlay_window_render_and_position_all_corners(self):
        clock = [10.0]
        proc_cpu = [1.0]
        rec = PerfSessionRecorder(
            ram_probe=lambda: 350.0,
            vram_probe=lambda _c, _d: (280.0, 12288.0),
            cpu_time_probe=lambda: proc_cpu[0],
            clock_probe=lambda: clock[0],
            cpu_count=16,
        )
        overlay = None
        try:
            rec.set_enabled(True)
            rec.set_active_backend("CUDA NVIDIA", cuda_index=0)
            # 4 samples over 1.0 s (250 ms each), burning 240 ms total CPU (1.5% on 16 cores)
            # and 15 ms GPU over the final 250 ms span (6.0% GPU).
            for cpu_inc, gpu_ms in ((0.060, 0.0), (0.060, 7.5), (0.060, 10.0), (0.060, 15.0)):
                clock[0] += 0.25
                proc_cpu[0] += cpu_inc
                rec.record_worker_cycle(4.0, gpu_ms)
                rec.sample(status="running", poll_delay=0.10)
            samples = rec.snapshot_history()

            widget = PerfGraphWidget(self.root)
            widget.pack()
            widget.update_samples(samples)
            # Default unit mode is ms (frame equivalent).
            self.assertEqual(widget.canvas.itemcget(widget._basis_text, "text"), "VAALAURAS · CUDA · 60 HZ")
            self.assertEqual(widget.canvas.itemcget(widget._scale_text, "text"), "0–2 ms")
            self.assertEqual(widget._last_texts["cpu"], "CPU: 0.25 ms")
            self.assertEqual(widget._last_texts["gpu"], "GPU: 1.00 ms")
            self.assertEqual(widget._last_texts["ram"], "RAM: 350 MB")
            self.assertEqual(widget._last_texts["vram"], "VRAM: 280 MB")
            self.assertGreater(widget._last_bars["cpu"], 0)
            self.assertGreater(widget._last_bars["gpu"], 0)
            self.assertGreater(widget._last_bars["ram"], 0)
            self.assertGreater(widget._last_bars["vram"], 0)

            # A transient 16% GPU spike (2.67 ms at 60 Hz) cleanly steps the Y-axis scale from 0-2 ms to 0-4 ms.
            clock[0] += 0.25
            proc_cpu[0] += 0.060
            rec.set_active_backend("DirectML", dml_index=0)
            rec.record_worker_cycle(4.0, 40.0)
            rec.sample(status="running", poll_delay=0.10)
            spike_samples = rec.snapshot_history()
            widget.update_samples(spike_samples)
            self.assertEqual(widget.canvas.itemcget(widget._basis_text, "text"), "VAALAURAS · DML · 60 HZ")
            self.assertEqual(widget.canvas.itemcget(widget._scale_text, "text"), "0–4 ms")
            self.assertEqual(widget._last_texts["gpu"], "GPU: 2.67 ms")

            overlay = PerfOverlayWindow(self.root)
            self.assertEqual(overlay.graph.canvas.itemcget(overlay.graph._basis_text, "text"), "IDLE")
            monitor = {"left": 100, "top": 50, "width": 1920, "height": 1080}
            for corner in PERF_OVERLAY_POSITIONS:
                overlay.position_on_monitor(monitor, corner)
                self.assertIsNotNone(overlay._last_geometry)
            overlay.set_visible(True)
            overlay.update_samples(samples)
            self.assertEqual(overlay.graph._last_texts["_basis"], "CUDA · 60 HZ")
            self.assertEqual(overlay.graph._last_texts["cpu"], "CPU: 0.25 ms")

            # Switching widget & overlay to % mode renders Task-Manager-accurate % and clean round % scale.
            widget.set_unit_mode("pct")
            widget.update_samples(samples)
            self.assertEqual(widget.canvas.itemcget(widget._basis_text, "text"), "VAALAURAS · CUDA")
            self.assertEqual(widget.canvas.itemcget(widget._scale_text, "text"), "0–10%")
            self.assertEqual(widget._last_texts["cpu"], "CPU: 1.5%")
            self.assertEqual(widget._last_texts["gpu"], "GPU: 6.0%")

            widget.update_samples(spike_samples)
            self.assertEqual(widget.canvas.itemcget(widget._basis_text, "text"), "VAALAURAS · DML")
            self.assertEqual(widget.canvas.itemcget(widget._scale_text, "text"), "0–25%")
            self.assertEqual(widget._last_texts["gpu"], "GPU: 16.0%")

            overlay.set_unit_mode("pct")
            overlay.update_samples(samples)
            self.assertEqual(overlay.graph._last_texts["cpu"], "CPU: 1.5%")
            overlay.set_visible(False)
        finally:
            if overlay is not None:
                overlay.destroy()
            rec.close()

    def test_setup_tab_controls_toggle_app_graph_overlay_and_save_session(self):
        app = VaalAurasApp.__new__(VaalAurasApp)
        app.root = self.root
        app.settings = deepcopy(DEFAULT_SETTINGS)
        app.skill_catalog = _SkillCatalog("", (), "")
        app.stats = {name: Stat() for name in STAT_NAMES}
        app.status = "stopped"
        app._effect_trackers = {"buffs": DebuffTracker(), "debuffs": DebuffTracker()}
        app._effect_ui = {}
        app._effect_catalog_icons = {}
        app._effect_sound_names = {}
        app._effect_add_buttons = {}
        app.swatches = {}
        app.monitor_options = [{"left": 0, "top": 0, "width": 1920, "height": 1080}]
        app._cached_monitor = app.monitor_options[0]
        app.gpu_options = ()
        app.stop_event = None
        app._calibration_only = False
        app.overlay_test_mode = False
        app.layout_editor = None
        app.save_job = None
        app._layout_controls = {}
        app._skill_cooldown_states = {}
        app._skill_counts = {}
        app._skill_glory = {}
        app._charm_views = ()
        app._flask_views = ()
        app._skill_slot_rects = {}
        app._drag_source = None
        app._drag_target = None
        app._bar_drag = None
        app._selected_bars = ("life",)
        app._inspected_bar = "life"
        app._selected_skill_elements = ()
        app._selected_effect_slots = ()
        app._preview_transform = (0, 0, 1.0)
        app._preview_fit_key = None
        app._preview_bars = {}
        app._preview_skill_rows = {}
        app._preview_hidden_bars = ()
        app._preview_effects = {}
        app._effect_slot_rects = {}
        app._icon_cache = {}
        app._swipe_cache = {}
        app._glow_cache = {}
        app._effect_glow_photos = {}
        app._effect_glow_layer = None
        app._effect_glow_failed = False
        app._sample_glow_start = 0.0
        app._cd_font_cache = {}
        app._skill_name_vars = {}
        app._skill_cd_vars = {}
        app._skill_key_labels = {}
        app._skill_key_vars = {}
        app._ui_dirty_counter = 0
        app._layout_version = 0
        app._last_ui_status = None
        app._last_preview_sig = None
        app._hotkeys = None
        app._schedule_save = mock.Mock()
        app._apply_overlay_geometry = mock.Mock()
        app.perf_monitor = PerfSessionRecorder(
            ram_probe=lambda: 320.0,
            vram_probe=lambda _c, _d: (120.0, 8192.0),
        )
        app._perf_overlay = None
        app._last_perf_sample_at = 0.0
        app._perf_graph_ram_measured = True
        app._last_logged_diag = None
        try:
            app._style()
            app._build_ui()
            app._sync_perf_monitor_ui()

            # Disabled by default: dock is hidden and no overlay window exists.
            self.assertFalse(app._perf_enabled_var.get())
            self.assertFalse(bool(app._perf_dock.winfo_manager()))
            self.assertIsNone(app._perf_overlay)

            # Enabling "Show on in-game overlay" auto-enables performance tracking + dock + overlay window.
            app._perf_overlay_var.set(True)
            app._on_perf_settings_changed(enable_if_overlay=True)
            self.assertTrue(app.settings["perf_monitor"]["enabled"])
            self.assertTrue(app.settings["perf_monitor"]["show_overlay"])
            self.assertTrue(app.perf_monitor.enabled)
            self.assertTrue(bool(app._perf_dock.winfo_manager()))
            self.assertIsNotNone(app._perf_overlay)

            # Update perf display and save a session log cleanly.
            app.perf_monitor.record_worker_cycle(4.2, 1.8)
            app._update_perf_display(overlay_visible=True)
            self.assertTrue(app._perf_overlay._visible)
            self.assertEqual(len(app.perf_monitor.snapshot_history()), 1)

            # Toggling "Show in %" under Save session / Reset switches from default ms to % and back.
            self.assertFalse(app._perf_pct_var.get())
            self.assertEqual(app.settings["perf_monitor"]["unit"], "ms")
            self.assertEqual(app._perf_graph._unit_mode, "ms")
            self.assertIn("ms", app._perf_mode_label.cget("text"))
            self.assertTrue(app._perf_overlay.graph._last_texts["cpu"].endswith(" ms"))

            app._perf_pct_var.set(True)
            app._on_perf_settings_changed()
            self.assertEqual(app.settings["perf_monitor"]["unit"], "pct")
            self.assertEqual(app._perf_graph._unit_mode, "pct")
            self.assertEqual(app._perf_overlay.graph._unit_mode, "pct")
            self.assertIn("%", app._perf_mode_label.cget("text"))
            self.assertTrue(app._perf_graph._last_texts["cpu"].endswith("%"))

            app._perf_pct_var.set(False)
            app._on_perf_settings_changed()
            self.assertEqual(app.settings["perf_monitor"]["unit"], "ms")
            self.assertEqual(app._perf_graph._unit_mode, "ms")
            self.assertEqual(app._perf_overlay.graph._unit_mode, "ms")
            self.assertIn("ms", app._perf_mode_label.cget("text"))
            self.assertTrue(app._perf_graph._last_texts["cpu"].endswith(" ms"))

            with TemporaryDirectory() as tmp:
                saved = app.save_session_log(Path(tmp) / "test_session.json")
                self.assertIsNotNone(saved)
                payload = json.loads(saved.read_text(encoding="utf-8"))
                self.assertEqual(payload["performance_summary"]["sample_count"], 1)

            # Disabling from Setup tab hides dock and destroys overlay window.
            app._perf_enabled_var.set(False)
            app._on_perf_settings_changed()
            self.assertFalse(app.perf_monitor.enabled)
            self.assertFalse(bool(app._perf_dock.winfo_manager()))
            self.assertIsNone(app._perf_overlay)
        finally:
            if app._perf_overlay is not None:
                app._perf_overlay.destroy()
            app.perf_monitor.close()

    def test_nvml_gpm_tensor_sampler_handles_unsupported_and_supported_devices(self):
        # 1. Unsupported device caches unsupported state and never allocates samples.
        clock = [10.0]

        class _FakeNvml:
            def __init__(self, supported):
                self.supported = supported
                self.inited = 0
                self.shutdowns = 0
                self.allocs = 0
                self.frees = 0
                self.gets = 0
                self.metric_calls = 0
                self.any_val = 14.25
                self.hmma_val = 12.50

                def nvmlInit_v2():
                    self.inited += 1
                    return 0

                def nvmlShutdown():
                    self.shutdowns += 1
                    return 0

                def nvmlDeviceGetHandleByIndex_v2(idx, out_ptr):
                    out_ptr._obj.value = 0x1000 + int(idx.value if hasattr(idx, "value") else idx)
                    return 0

                def nvmlGpmQueryDeviceSupport(_handle, sup_ptr):
                    sup_ptr._obj.isSupportedDevice = 1 if self.supported else 0
                    return 0

                def nvmlGpmSampleAlloc(out_ptr):
                    self.allocs += 1
                    out_ptr._obj.value = 0x2000 + self.allocs
                    return 0

                def nvmlGpmSampleFree(_sample):
                    self.frees += 1
                    return 0

                def nvmlGpmSampleGet(_handle, _sample):
                    self.gets += 1
                    return 0

                def nvmlGpmMetricsGet(mg_ptr):
                    self.metric_calls += 1
                    mg = mg_ptr._obj
                    mg.metrics[0].nvmlReturn = 0
                    mg.metrics[0].value = self.any_val
                    mg.metrics[1].nvmlReturn = 0
                    mg.metrics[1].value = self.hmma_val
                    return 0

                self.nvmlInit_v2 = nvmlInit_v2
                self.nvmlShutdown = nvmlShutdown
                self.nvmlDeviceGetHandleByIndex_v2 = nvmlDeviceGetHandleByIndex_v2
                self.nvmlGpmQueryDeviceSupport = nvmlGpmQueryDeviceSupport
                self.nvmlGpmSampleAlloc = nvmlGpmSampleAlloc
                self.nvmlGpmSampleFree = nvmlGpmSampleFree
                self.nvmlGpmSampleGet = nvmlGpmSampleGet
                self.nvmlGpmMetricsGet = nvmlGpmMetricsGet

        unsup_lib = _FakeNvml(supported=False)
        unsup = _NvmlGpmTensorSampler(nvml_loader=lambda: unsup_lib, clock_probe=lambda: clock[0])
        self.assertIsNone(unsup.query_tensor_util(0))
        self.assertFalse(unsup.supported)
        self.assertEqual(unsup_lib.allocs, 0)
        unsup.close()
        self.assertEqual(unsup_lib.shutdowns, 1)

        # 2. Supported device takes baseline, debounces <50ms, then returns live GPM metrics.
        sup_lib = _FakeNvml(supported=True)
        sup = _NvmlGpmTensorSampler(nvml_loader=lambda: sup_lib, clock_probe=lambda: clock[0])
        self.assertEqual(sup.query_tensor_util(0), (0.0, 0.0))
        self.assertTrue(sup.supported)
        self.assertEqual(sup_lib.allocs, 2)
        self.assertEqual(sup_lib.metric_calls, 0)

        # Too-short delta (<50 ms) returns cached value without querying GPM metrics.
        clock[0] += 0.02
        self.assertEqual(sup.query_tensor_util(0), (0.0, 0.0))
        self.assertEqual(sup_lib.metric_calls, 0)

        # After 250 ms, queries GPM metrics and clamps values safely to [0, 100].
        clock[0] += 0.25
        self.assertEqual(sup.query_tensor_util(0), (14.25, 12.5))
        self.assertEqual(sup_lib.metric_calls, 1)

        sup_lib.any_val = 140.0
        sup_lib.hmma_val = -2.0
        clock[0] += 0.25
        self.assertEqual(sup.query_tensor_util(0), (100.0, 0.0))

        # Closing frees both allocated GPM sample handles and calls nvmlShutdown.
        sup.close()
        self.assertEqual(sup_lib.frees, 2)
        self.assertEqual(sup_lib.shutdowns, 1)

    def test_perf_recorder_and_graph_track_tensor_cores_via_gpm(self):
        clock = [50.0]
        proc_cpu = [5.0]
        tensor_reading = [(12.0, 10.0)]
        rec = PerfSessionRecorder(
            ram_probe=lambda: 310.0,
            vram_probe=lambda _c, _d: (480.0, 12288.0),
            tensor_probe=lambda _idx: tensor_reading[0],
            cpu_time_probe=lambda: proc_cpu[0],
            clock_probe=lambda: clock[0],
            cpu_count=16,
        )
        try:
            rec.set_enabled(True)
            rec.set_active_backend("CUDA NVIDIA", cuda_index=0)
            clock[0] += 0.25
            proc_cpu[0] += 0.04
            # Idle worker GPU (0.0 ms) + active 12% Tensor Cores -> GPU reflects Tensor Cores.
            rec.record_worker_cycle(1.0, 0.0)
            snap1 = rec.sample(status="running", poll_delay=0.10)
            self.assertAlmostEqual(snap1.worker_gpu_pct, 0.0, places=1)
            self.assertAlmostEqual(snap1.tensor_pct, 12.0, places=1)
            self.assertAlmostEqual(snap1.hmma_pct, 10.0, places=1)
            self.assertAlmostEqual(snap1.gpu_pct, 12.0, places=1)
            self.assertAlmostEqual(snap1.gpu_ms, round(0.12 * FRAME_BUDGET_MS, 2), places=2)
            self.assertAlmostEqual(snap1.tensor_ms, round(0.12 * FRAME_BUDGET_MS, 2), places=2)

            # Higher worker GPU (20%) than Tensor Cores (5%) preserves both metrics cleanly.
            tensor_reading[0] = (5.0, 4.0)
            clock[0] += 0.25
            proc_cpu[0] += 0.04
            rec.record_worker_cycle(2.0, 50.0)
            snap2 = rec.sample(status="running", poll_delay=0.10)
            self.assertAlmostEqual(snap2.worker_gpu_pct, 20.0, places=1)
            self.assertAlmostEqual(snap2.tensor_pct, 5.0, places=1)
            self.assertAlmostEqual(snap2.gpu_pct, 20.0, places=1)

            report = rec.build_session_report(status="running")
            self.assertTrue(report["environment"]["nvml_gpm_supported"])
            self.assertEqual(report["performance_summary"]["tensor_pct"]["max"], 12.0)
            self.assertEqual(report["performance_summary"]["hmma_tensor_pct"]["max"], 10.0)
            self.assertEqual(report["performance_summary"]["worker_gpu_pct"]["max"], 20.0)

            widget = PerfGraphWidget(self.root)
            widget.update_samples(rec.snapshot_history())
            self.assertTrue(widget._last_texts["gpu"].startswith("GPU·TC: "))
            self.assertEqual(widget.canvas.itemcget(widget._tensor_line, "state"), "normal")
            self.assertEqual(widget.canvas.itemcget(widget._tensor_dot, "state"), "normal")

            # Switching to non-CUDA backend hides Tensor Core trace and restores GPU tag.
            rec.set_active_backend("DirectML", cuda_index=None, dml_index=0)
            clock[0] += 0.25
            proc_cpu[0] += 0.04
            rec.record_worker_cycle(2.0, 0.0)
            snap3 = rec.sample(status="running", poll_delay=0.10)
            self.assertIsNone(snap3.tensor_pct)
            widget.update_samples([snap3])
            self.assertTrue(widget._last_texts["gpu"].startswith("GPU: "))
            self.assertEqual(widget.canvas.itemcget(widget._tensor_line, "state"), "hidden")
        finally:
            rec.close()

    def test_dxgi_multi_roi_capture_records_gpu_ms_only_when_tracking_active(self):
        class _FakeBox(ctypes.Structure):
            _fields_ = [
                ("left", ctypes.c_uint),
                ("top", ctypes.c_uint),
                ("front", ctypes.c_uint),
                ("right", ctypes.c_uint),
                ("bottom", ctypes.c_uint),
                ("back", ctypes.c_uint),
            ]

        class _FakeStage:
            def __init__(self, width, height):
                self.width = width
                self.height = height
                self.texture = np.zeros((height, width, 4), dtype=np.uint8)

            def rebuild(self, *, output, device, dim):
                self.width, self.height = dim
                self.texture = np.zeros((self.height, self.width, 4), dtype=np.uint8)

            def map(self):
                time.sleep(0.004)
                return SimpleNamespace(Pitch=self.width * 4, pBits=self.texture.reshape(self.height, self.width * 4))

            def unmap(self):
                pass

            def release(self):
                pass

        src_frame = np.full((120, 200, 4), 77, dtype=np.uint8)

        class _FakeCtx:
            def CopySubresourceRegion(self, dst_tex, _ds, dx, dy, _dz, src_tex, _ss, box_ref):
                b = box_ref._obj
                h = b.bottom - b.top
                w = b.right - b.left
                dst_tex[dy : dy + h, dx : dx + w] = src_tex[b.top : b.bottom, b.left : b.right]

        class _NullCtx:
            def __enter__(self):
                return self

            def __exit__(self, *_a):
                return False

        cam = SimpleNamespace(
            rotation_angle=0,
            is_capturing=False,
            _duplicator=SimpleNamespace(texture=src_frame, accumulated_frames=1, latest_frame_ticks=100),
            _device=SimpleNamespace(device=object(), im_context=_FakeCtx()),
            _output=object(),
            _acquire_new_frame=lambda wait_for_frame=True: True,
            _multithread_guard=lambda: _NullCtx(),
            _release_frame_if_early_release=lambda: None,
            _release_frame_if_late_release=lambda: None,
        )
        cap = _DxgiMultiRoiCapture(
            cam, 200, 120,
            box_cls=_FakeBox,
            stage_factory=lambda output, device: _FakeStage(200, 120),
        )
        rois = {"lower": (0, 60, 200, 120)}
        try:
            set_perf_tracking_active(False)
            reset_thread_gpu_ms()
            handled, frames, _ = cap.grab_rois(rois)
            self.assertTrue(handled)
            self.assertIsNotNone(frames)
            self.assertEqual(take_thread_gpu_ms(), 0.0)

            set_perf_tracking_active(True)
            reset_thread_gpu_ms()
            handled, frames, _ = cap.grab_rois(rois)
            self.assertTrue(handled)
            self.assertIsNotNone(frames)
            self.assertGreater(take_thread_gpu_ms(), 0.5)
        finally:
            set_perf_tracking_active(False)
            reset_thread_gpu_ms()
            cap.release()


if __name__ == "__main__":
    unittest.main()
