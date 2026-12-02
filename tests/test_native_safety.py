from pathlib import Path
from queue import SimpleQueue
import os
import sys
import tempfile
import threading
import tkinter as tk
import unittest
from unittest.mock import Mock, patch

import build_native
import vaal_bars
import vaal_capture_backend
from vaal_app import VaalAurasApp


class NativeBuildAndCrashSafetyTests(unittest.TestCase):
    def test_windows_foreground_probe_skips_own_window_and_resumes_game(self):
        user32 = Mock()
        user32.GetForegroundWindow.side_effect = (101, 202, 202, 101)

        def window_process(hwnd, process_id):
            process_id._obj.value = os.getpid() if hwnd == 101 else os.getpid() + 1
            return 1

        def window_title(hwnd, buffer, length):
            self.assertEqual(hwnd, 202)
            self.assertEqual(length, len("Path of Exile 2") + 1)
            buffer.value = "Path of Exile 2"

        user32.GetWindowThreadProcessId.side_effect = window_process
        user32.GetWindowTextLengthW.return_value = len("Path of Exile 2")
        user32.GetWindowTextW.side_effect = window_title
        with (
            patch.object(vaal_capture_backend.sys, "platform", "win32"),
            patch.object(vaal_capture_backend, "_USER32", user32),
            patch.object(vaal_capture_backend, "_FG_CACHE", (None, 0.0, True)),
            patch.object(vaal_capture_backend.time, "monotonic", side_effect=(1.0, 1.1, 1.2, 1.3)),
        ):
            probe = vaal_capture_backend.is_poe2_in_foreground
            self.assertEqual([probe() for _ in range(4)], [False, True, True, False])
        user32.GetWindowTextLengthW.assert_called_once_with(202)
        self.assertEqual(user32.GetWindowTextW.call_count, 1)

    def test_build_native_disables_annotation_typing_and_forbids_bad_pointer_casts(self):
        src = Path(build_native.__file__).read_text(encoding="utf-8")
        self.assertIn("'annotation_typing': False", src)
        for flag in (
            "-Werror=int-to-pointer-cast",
            "-Werror=pointer-to-int-cast",
            "-Werror=incompatible-pointer-types",
            "-Werror=int-conversion",
        ):
            self.assertGreaterEqual(src.count(flag), 2, f"Expected {flag} for both Windows and Linux targets")

    def test_update_check_queues_result_without_touching_tk_from_worker_thread(self):
        app = VaalAurasApp.__new__(VaalAurasApp)
        app.messages = SimpleQueue()
        app._update_check_inflight = False
        app._update_status_label = None
        app.settings = {}
        app._schedule_save = Mock()
        app.root = Mock()
        app.root.winfo_exists.side_effect = AssertionError("worker thread must not call root.winfo_exists")
        app.root.after.side_effect = AssertionError("worker thread must not call root.after")

        done = threading.Event()
        fake_release = object()

        def fake_check(_version):
            done.set()
            return fake_release

        with patch("vaal_app.check_for_update", side_effect=fake_check):
            app._check_for_updates_async(manual=True)
            self.assertTrue(done.wait(timeout=3.0))

        kind, payload = app.messages.get(timeout=3.0)
        self.assertEqual(kind, "update_check")
        self.assertEqual(payload, (fake_release, True))

    def test_manual_update_cooldown_survives_reopening_and_allows_automatic_checks(self):
        app = VaalAurasApp.__new__(VaalAurasApp)
        app.root = Mock()
        app.check_updates_btn = Mock()
        app._schedule_save = Mock()

        with patch("vaal_app.time.time", return_value=10_000) as clock, patch("vaal_app.threading.Thread") as thread:
            app.settings = app._settings_from_data({})
            app._check_for_updates_async(manual=True)
            app.check_updates_btn.configure.assert_called_with(text="Check again in 60m", state="disabled")
            app._on_update_check_complete(None, manual=True)
            self.assertEqual(app.settings["last_manual_update_check"], 10_000)

            clock.return_value = 13_599
            app.settings = app._settings_from_data(app.settings)
            app._check_for_updates_async(manual=True)
            self.assertEqual(thread.call_count, 1)
            app.check_updates_btn.configure.assert_called_with(text="Check again in 1m", state="disabled")
            app._check_for_updates_async()
            self.assertEqual(thread.call_count, 2)
            app._on_update_check_complete(None)

            clock.return_value = 13_600
            app._sync_update_check_button()
            app.check_updates_btn.configure.assert_called_with(text="Check for updates", state="normal")
            app._check_for_updates_async(manual=True)
            self.assertEqual(thread.call_count, 3)
            self.assertEqual(app.settings["last_manual_update_check"], 13_600)

    def test_tick_handles_worker_messages_on_main_thread(self):
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        from tests.test_app_themes import _make_minimal_app

        app = _make_minimal_app(root)
        app.messages = SimpleQueue()
        app.overlay = None
        app._update_status = Mock()
        app._cd_anim_sig = Mock(return_value=())
        app._effect_views = Mock(return_value=())
        app._update_perf_display = Mock()
        app._on_update_check_complete = Mock()
        app._schedule_save = Mock()
        app._calibration_notice_until = 0
        app._last_logged_diag = None
        app.perf_monitor = Mock(enabled=False)

        fake_release = object()
        app.messages.put(("update_check", (fake_release, False)))
        app.messages.put(("schedule_save", None))
        app.messages.put(("diagnostic", ("Starting the overlay…", "Loading EasyOCR (CPU)...")))
        with patch.object(app.root, "after"):
            app._tick()

        app._on_update_check_complete.assert_called_once_with(fake_release, manual=False)
        app._schedule_save.assert_called_once_with()
        self.assertEqual(app.detection_note.cget("text"), "Starting the overlay…")
        app.perf_monitor.record_event.assert_called_once_with("diagnostic", "Loading EasyOCR (CPU)...")

    def test_crash_handler_rotates_nonempty_log_records_tracebacks_and_cleans_empty_log(self):
        orig_sys_hook = sys.excepthook
        orig_thread_hook = threading.excepthook
        try:
            with tempfile.TemporaryDirectory() as tmp:
                tmp_path = Path(tmp)
                log_file = tmp_path / "vaalauras_crash.log"
                prev_file = tmp_path / "vaalauras_crash.prev.log"
                native_dump = "Fatal Python error: Segmentation fault\n"
                log_file.write_text(native_dump, encoding="utf-8")

                installed = vaal_bars._install_crash_handlers(log_dir=tmp)
                self.assertEqual(Path(installed), log_file)
                self.assertTrue(prev_file.is_file())
                self.assertEqual(prev_file.read_text(encoding="utf-8"), native_dump)

                try:
                    raise RuntimeError("boom-test")
                except RuntimeError:
                    vaal_bars._write_crash_traceback("Test failure:", *sys.exc_info())

                vaal_bars._close_crash_log()
                content = log_file.read_text(encoding="utf-8")
                self.assertIn("Test failure:", content)
                self.assertIn("RuntimeError: boom-test", content)
                reports = [path.read_text(encoding="utf-8")
                           for path in (tmp_path / "incidents").glob("session-*/incident-*.json")]
                self.assertEqual(len(reports), 2)
                self.assertTrue(any('"kind": "native_crash"' in report for report in reports))
                self.assertTrue(any('"kind": "unhandled_exception"' in report for report in reports))
                self.assertTrue(all("boom-test" not in report for report in reports))

                # Clean exit with zero bytes written removes empty crash log.
                vaal_bars._install_crash_handlers(log_dir=tmp)
                vaal_bars._close_crash_log()
                self.assertFalse(log_file.exists())
        finally:
            vaal_bars._close_crash_log()
            sys.excepthook = orig_sys_hook
            threading.excepthook = orig_thread_hook

    def test_drain_messages_preserves_critical_update_and_save_messages(self):
        app = VaalAurasApp.__new__(VaalAurasApp)
        app.messages = SimpleQueue()
        fake_release = object()
        app.messages.put(("diagnostic", ("Transient", "Detail")))
        app.messages.put(("update_check", (fake_release, True)))
        app.messages.put(("overlay", {"life": (1, 1)}))
        app.messages.put(("schedule_save", None))

        app._drain_messages()

        remaining = []
        while not app.messages.empty():
            remaining.append(app.messages.get_nowait())
        self.assertEqual(remaining, [("update_check", (fake_release, True)), ("schedule_save", None)])

    def test_redact_home_path_handles_windows_case_and_slashes(self):
        with patch.object(vaal_bars.Path, "home", return_value=Path(r"C:\Users\Alice")), patch.object(
            vaal_bars.sys, "platform", "win32"
        ):
            self.assertEqual(
                vaal_bars._redact_home_path(r'File "c:/users/alice\AppData\foo.py"'),
                r'File "<home>\AppData\foo.py"',
            )


if __name__ == "__main__":
    unittest.main()
