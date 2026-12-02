from contextlib import ExitStack
from datetime import datetime
import json
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from vaal_incidents import IncidentLog, ResourceOcrIncidents
from vaal_overlay import OverlayRenderer


class IncidentTests(unittest.TestCase):
    def test_sessions_started_in_the_same_minute_have_separate_folders(self):
        with tempfile.TemporaryDirectory() as directory, ExitStack() as cleanup:
            with patch("vaal_incidents.datetime") as clock:
                clock.now.return_value = datetime(2026, 11, 29, 15, 3)
                first = IncidentLog(directory, "test-version")
                second = IncidentLog(directory, "test-version")
            cleanup.callback(first.close)
            cleanup.callback(second.close)

            root = Path(directory) / "incidents"
            self.assertEqual(first.directory, root / "session-1503-29112026")
            self.assertEqual(second.directory, root / "session-1503-29112026-2")
            for log in (first, second):
                log.record("test")
                (report,) = log.directory.glob("incident-*.json")
                self.assertEqual(json.loads(report.read_text(encoding="utf-8"))["session"], log.session)

    def test_report_limit_includes_legacy_files_and_other_sessions(self):
        with tempfile.TemporaryDirectory() as directory, ExitStack() as cleanup:
            first = IncidentLog(directory, "test-version")
            second = IncidentLog(directory, "test-version")
            cleanup.callback(first.close)
            cleanup.callback(second.close)
            legacy = Path(directory) / "incidents" / "incident-20000101T000000000000-legacy.json"
            legacy.touch()
            for n in range(49):
                (first.directory / f"incident-20010101T000000{n:06d}-old.json").touch()
            second.record("test")

            self.assertFalse(legacy.exists())
            self.assertEqual(len(list(first.directory.glob("*.json"))), 49)
            self.assertEqual(len(list(second.directory.glob("*.json"))), 1)

    def test_startup_removes_only_empty_folders_from_previous_sessions(self):
        with tempfile.TemporaryDirectory() as directory, ExitStack() as cleanup:
            with patch("vaal_incidents.datetime") as clock:
                clock.now.return_value = datetime(2026, 11, 29, 15, 3)
                previous = IncidentLog(directory, "test-version")
                previous.close()
                clock.now.return_value = datetime(2026, 11, 29, 15, 4)
                active = IncidentLog(directory, "test-version")
                cleanup.callback(active.close)
                clock.now.return_value = datetime(2026, 11, 29, 15, 5)
                finished = IncidentLog(directory, "test-version")
                (finished.directory / ".keep").touch()
                finished.close()
                legacy = Path(directory) / "incidents" / "session-1502-29112026"
                legacy.mkdir()
                unrelated = legacy.with_name("session-notes")
                unrelated.mkdir()
                clock.now.return_value = datetime(2026, 11, 29, 15, 6)
                current = IncidentLog(directory, "test-version")
                cleanup.callback(current.close)

            self.assertFalse(previous.directory.exists())
            self.assertFalse(legacy.exists())
            self.assertTrue(active.directory.is_dir())
            self.assertTrue((finished.directory / ".keep").is_file())
            self.assertTrue(unrelated.is_dir())
            self.assertTrue(current.directory.is_dir())

    def test_resource_failures_require_two_bad_samples_for_the_same_resource(self):
        detector = ResourceOcrIncidents()
        bad = {"life": {"no_valid_pair": 8, "accepted": 2}}
        self.assertEqual(detector.observe(5, {"life": {"no_valid_pair": 1}}), {})
        self.assertEqual(detector.observe(10, bad), {})
        self.assertEqual(detector.observe(15, {"life": {"no_valid_pair": 8, "reused": 3}}), {})
        self.assertEqual(detector.observe(20, bad), {})
        self.assertEqual(detector.observe(25, bad), {"life": (16, 20)})
        self.assertEqual(detector.observe(30, bad), {})
        detector.reset(32)
        self.assertEqual(detector.observe(35, bad), {})
        self.assertEqual(detector.observe(40, bad), {})
        self.assertEqual(detector.observe(45, bad), {"life": (16, 20)})

    def test_hidden_cooldown_timer_writes_a_report_after_one_second(self):
        with tempfile.TemporaryDirectory() as directory, ExitStack() as cleanup:
            log = IncidentLog(directory, "test-version")
            cleanup.callback(log.close)
            overlay = OverlayRenderer()
            canvas = Mock()
            window = Mock()
            window.winfo_viewable.return_value = True
            overlay.overlay_canvas = canvas
            overlay._last_overlay_ver = (1,)
            overlay._overlay_surfaces = [(window, canvas)]
            overlay.settings = {"skills": {"enabled": True}, "overlay_alpha": {"skills": 100, "bars": 0}}
            overlay._overlay_cache = {"canvases": {"skills": canvas}, "skills": {"slot_e": {"text": 1}}}
            cooldowns = (("slot_e", 0, "2.0", 0),)

            canvas.itemcget.return_value = "hidden"
            with patch("vaal_overlay.time.monotonic", return_value=100):
                overlay._check_overlay_incidents(log, cooldowns, False)
            reports = log.directory
            self.assertEqual(list(reports.iterdir()), [])
            with patch("vaal_overlay.time.monotonic", return_value=101):
                overlay._check_overlay_incidents(log, cooldowns, False)
            with patch("vaal_overlay.time.monotonic", return_value=102):
                overlay._check_overlay_incidents(log, cooldowns, False)
            (report,) = reports.glob("*.json")
            data = json.loads(report.read_text(encoding="utf-8"))
            self.assertEqual((data["kind"], data["target"]), ("cooldown_not_rendered", "slot_e"))
            self.assertEqual(data["details"]["duration_s"], 1.0)

            canvas.itemcget.side_effect = lambda _, option: "normal" if option == "state" else "2.0"
            audit = SimpleNamespace(next_overlay_check=0, observe_overlay=Mock())
            overlay._check_overlay_incidents(audit, cooldowns, False)
            self.assertEqual(audit.observe_overlay.call_args.args[1], [])

    def test_valid_visible_resource_is_checked_against_the_last_rendered_value(self):
        overlay = OverlayRenderer()
        canvas = Mock()
        window = Mock()
        window.winfo_viewable.return_value = True
        overlay.overlay_canvas = canvas
        overlay._last_overlay_ver = (1,)
        overlay._overlay_surfaces = [(window, canvas)]
        overlay.settings = {
            "skills": {"enabled": False},
            "overlay_alpha": {"skills": 0, "bars": 100},
            "bar_visibility": {"darkness": False},
        }
        overlay._values = lambda: {"life": (50, 100), "darkness": (None, None)}
        bar = {"last_value": (30, 100), "last_state": (30,), "fill_id": 1, "text_id": None}
        overlay._overlay_cache = {"canvases": {"bars": canvas}, "bars": {"life": bar}}

        audit = SimpleNamespace(next_overlay_check=0, observe_overlay=Mock())
        overlay._check_overlay_incidents(audit, (), False)
        self.assertEqual(audit.observe_overlay.call_args.args[1], [("resource_bar_not_rendered", "life")])

        bar["last_value"] = (50, 100)
        audit.next_overlay_check = 0
        overlay._check_overlay_incidents(audit, (), False)
        self.assertEqual(audit.observe_overlay.call_args.args[1], [])
