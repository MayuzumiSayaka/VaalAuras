import copy
import queue
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np
import torch

import vaal_gpu_backend as gpu_backend
from vaal_app import VaalAurasApp
from vaal_capture import CaptureWorker
from vaal_config import (
    DEFAULT_SETTINGS,
    DETECTION_SYSTEM_CUDA,
    DETECTION_SYSTEM_DIRECTML,
    DETECTION_SYSTEM_ROCM,
    DETECTION_SYSTEMS,
    STAT_NAMES,
    available_detection_systems,
    normalize_detection_system,
)
from vaal_gpu_backend import (
    DirectMLOcrBackend,
    GpuAdapter,
    _CrnnFeExportWrapper,
    _DirectMLCraftModule,
    _DirectMLCrnnModule,
    default_detection_system,
    enumerate_gpus,
    format_gpu_labels,
    resolve_detection_backend,
    select_gpu_adapter,
)
from vaal_gpu_ocr import _CudaGraphCrnnModule, _GpuCrnnReader, _GraphSafeBiLstm, _replace_bilstm_for_cuda_graph
from vaal_layout_share import IMPORT_SECTIONS, decode_layout, encode_layout, select_layout_settings
from vaal_resources import SpatialAnchorMemory, Stat


class _FakeCombo:
    def __init__(self, values=()):
        self._values = tuple(values)
        self._index = 0 if self._values else -1
        self._text = self._values[0] if self._values else ""

    def __setitem__(self, key, value):
        if key == "values":
            self._values = tuple(value)

    def __getitem__(self, key):
        if key == "values":
            return self._values
        raise KeyError(key)

    def current(self, index=None):
        if index is None:
            return self._index
        self._index = int(index)
        self._text = self._values[self._index] if 0 <= self._index < len(self._values) else ""
        return self._index

    def set(self, value):
        self._text = value
        self._index = self._values.index(value) if value in self._values else -1

    def get(self):
        return self._text


class _TinyCraft(torch.nn.Module):
    def __init__(self):
        super().__init__()
        self.conv = torch.nn.Conv2d(3, 2, kernel_size=1)

    def forward(self, x):
        y = self.conv(x).permute(0, 2, 3, 1)
        return y, x


class _TinyCrnn(torch.nn.Module):
    def __init__(self):
        super().__init__()
        self.FeatureExtraction = torch.nn.Sequential(
            torch.nn.Conv2d(1, 8, kernel_size=3, padding=1),
            torch.nn.BatchNorm2d(8),
            torch.nn.ReLU(),
        )
        self.SequenceModeling = torch.nn.Identity()
        self.Prediction = torch.nn.Linear(8, 12)

    def forward(self, x, text=None):
        feat = self.FeatureExtraction(x).permute(0, 3, 1, 2).mean(dim=3)
        return self.Prediction(self.SequenceModeling(feat))


class _FakeOrtSession:
    def __init__(self, providers, mode):
        self._providers = list(providers)
        self._mode = mode
        self.calls = 0

    def get_providers(self):
        return list(self._providers)

    def run(self, output_names, input_feed):
        self.calls += 1
        arr = next(iter(input_feed.values()))
        if self._mode == "craft":
            b, _, h, w = arr.shape
            return [
                np.zeros((b, h, w, 2), dtype=np.float32),
                np.zeros((b, 3, h, w), dtype=np.float32),
            ]
        if self._mode == "fe":
            b, _, _, w = arr.shape
            return [np.ones((b, w, 8), dtype=np.float32)]
        b, t, _ = arr.shape
        return [np.full((b, t, 12), 0.5, dtype=np.float32)]


class GpuDetectionDefaultsTests(unittest.TestCase):
    def test_detection_system_labels_and_legacy_migration(self):
        self.assertEqual(DETECTION_SYSTEMS, ("CUDA NVIDIA", "ROCm AMD", "DirectML"))
        self.assertEqual(available_detection_systems("win32"), ("CUDA NVIDIA", "ROCm AMD", "DirectML"))
        self.assertEqual(available_detection_systems("linux"), ("CUDA NVIDIA", "ROCm AMD"))
        self.assertEqual(available_detection_systems("darwin"), ("CUDA NVIDIA", "ROCm AMD"))
        self.assertEqual(normalize_detection_system("CUDA"), "CUDA NVIDIA")
        self.assertEqual(normalize_detection_system("CUDA NVIDIA"), "CUDA NVIDIA")
        self.assertEqual(normalize_detection_system("ROCm"), "ROCm AMD")
        self.assertEqual(normalize_detection_system("ROCm AMD"), "ROCm AMD")
        self.assertEqual(normalize_detection_system("DirectML"), "DirectML")
        self.assertEqual(normalize_detection_system("Unknown"), "")

        app = VaalAurasApp.__new__(VaalAurasApp)
        migrated = app._settings_from_data({"detection_system": "CUDA"})
        self.assertEqual(migrated["detection_system"], "CUDA NVIDIA")
        rocm = app._settings_from_data({"detection_system": "ROCm AMD"})
        self.assertEqual(rocm["detection_system"], "ROCm AMD")

    def test_non_windows_hides_directml_from_setup_and_defaults(self):
        amd = [GpuAdapter(name="AMD Radeon RX 7900 XTX", vendor="AMD", dml_index=None, cuda_index=None, rocm_index=0)]
        intel = [GpuAdapter(name="Intel(R) Arc(TM) A770 Graphics", vendor="Intel", dml_index=None, cuda_index=None)]
        with (
            mock.patch("vaal_config.sys.platform", "linux"),
            mock.patch("vaal_gpu_backend.sys.platform", "linux"),
            mock.patch.object(gpu_backend, "rocm_available", return_value=False),
            mock.patch.object(gpu_backend, "nvidia_cuda_available", return_value=False),
        ):
            self.assertEqual(available_detection_systems(), ("CUDA NVIDIA", "ROCm AMD"))
            self.assertFalse(gpu_backend.directml_available())
            self.assertEqual(default_detection_system(amd), DETECTION_SYSTEM_ROCM)
            self.assertNotEqual(default_detection_system(intel), DETECTION_SYSTEM_DIRECTML)

            app = VaalAurasApp.__new__(VaalAurasApp)
            app.settings = copy.deepcopy(DEFAULT_SETTINGS)
            app.settings["detection_system"] = DETECTION_SYSTEM_DIRECTML
            app.gpu_options = amd
            app.detection_system_combo = _FakeCombo()
            app.gpu_combo = _FakeCombo()
            app._sync_gpu_controls()
            self.assertEqual(app.detection_system_combo["values"], ("CUDA NVIDIA", "ROCm AMD"))
            self.assertEqual(app.settings["detection_system"], DETECTION_SYSTEM_ROCM)
            self.assertEqual(app.detection_system_combo.get(), DETECTION_SYSTEM_ROCM)

    def test_defaults_to_cuda_nvidia_rocm_amd_and_directml_by_vendor(self):
        nvidia = [GpuAdapter(name="NVIDIA GeForce RTX 5070", vendor="NVIDIA", dml_index=0, cuda_index=0)]
        hybrid = [
            GpuAdapter(name="AMD Radeon(TM) Graphics", vendor="AMD", dml_index=0, cuda_index=None),
            GpuAdapter(name="NVIDIA GeForce RTX 4080", vendor="NVIDIA", dml_index=1, cuda_index=0),
        ]
        hybrid_rocm = [
            GpuAdapter(name="AMD Radeon RX 7900 XTX", vendor="AMD", dml_index=0, cuda_index=None, rocm_index=0),
            GpuAdapter(name="NVIDIA GeForce RTX 4080", vendor="NVIDIA", dml_index=1, cuda_index=None),
        ]
        amd_only = [GpuAdapter(name="AMD Radeon RX 7900 XTX", vendor="AMD", dml_index=0, cuda_index=None)]
        amd_linux = [GpuAdapter(name="AMD Radeon RX 7900 XTX", vendor="AMD", dml_index=None, cuda_index=None, rocm_index=0)]
        intel_only = [GpuAdapter(name="Intel(R) Arc(TM) A770 Graphics", vendor="Intel", dml_index=0, cuda_index=None)]
        amd_intel = [
            GpuAdapter(name="AMD Radeon RX 7800 XT", vendor="AMD", dml_index=0, cuda_index=None),
            GpuAdapter(name="Intel(R) UHD Graphics 770", vendor="Intel", dml_index=1, cuda_index=None),
        ]

        self.assertEqual(default_detection_system(nvidia), DETECTION_SYSTEM_CUDA)
        self.assertEqual(default_detection_system(hybrid), DETECTION_SYSTEM_CUDA)
        with (
            mock.patch("vaal_config.sys.platform", "linux"),
            mock.patch("vaal_gpu_backend.sys.platform", "linux"),
        ):
            self.assertEqual(default_detection_system(hybrid_rocm), DETECTION_SYSTEM_ROCM)
            self.assertEqual(default_detection_system(amd_only), DETECTION_SYSTEM_ROCM)
            self.assertEqual(default_detection_system(amd_linux), DETECTION_SYSTEM_ROCM)
            self.assertEqual(default_detection_system(amd_intel), DETECTION_SYSTEM_ROCM)
        with (
            mock.patch("vaal_config.sys.platform", "win32"),
            mock.patch("vaal_gpu_backend.sys.platform", "win32"),
            mock.patch.object(gpu_backend, "_torch_dist_is_rocm", return_value=False),
        ):
            # Windows AMD without PyTorch ROCm defaults cleanly to DirectML (no fallback warning).
            self.assertEqual(default_detection_system(amd_only), DETECTION_SYSTEM_DIRECTML)
            self.assertEqual(default_detection_system(amd_intel), DETECTION_SYSTEM_DIRECTML)
            # Windows AMD WITH ROCm runtime present still defaults to ROCm AMD.
            self.assertEqual(default_detection_system(amd_linux), DETECTION_SYSTEM_ROCM)
            self.assertEqual(default_detection_system(intel_only), DETECTION_SYSTEM_DIRECTML)

    def test_windows_with_nvidia_gpu_hides_rocm_option(self):
        nvidia = [GpuAdapter(name="NVIDIA GeForce RTX 5070", vendor="NVIDIA", dml_index=0, cuda_index=0)]
        hybrid = [
            GpuAdapter(name="NVIDIA GeForce RTX 5070", vendor="NVIDIA", dml_index=0, cuda_index=0),
            GpuAdapter(name="AMD Radeon(TM) Graphics", vendor="AMD", dml_index=1, cuda_index=None),
        ]
        amd_only = [GpuAdapter(name="AMD Radeon RX 7900 XTX", vendor="AMD", dml_index=0, cuda_index=None)]

        self.assertEqual(available_detection_systems("win32", nvidia), ("CUDA NVIDIA", "DirectML"))
        self.assertEqual(available_detection_systems("win32", hybrid), ("CUDA NVIDIA", "DirectML"))
        self.assertEqual(available_detection_systems("win32", amd_only), ("CUDA NVIDIA", "ROCm AMD", "DirectML"))
        self.assertEqual(available_detection_systems("linux", hybrid), ("CUDA NVIDIA", "ROCm AMD"))

        with mock.patch("vaal_config.sys.platform", "win32"):
            app = VaalAurasApp.__new__(VaalAurasApp)
            app.settings = copy.deepcopy(DEFAULT_SETTINGS)
            app.settings["detection_system"] = DETECTION_SYSTEM_ROCM
            app.gpu_options = nvidia
            app.detection_system_combo = _FakeCombo()
            app.gpu_combo = _FakeCombo()
            app._sync_gpu_controls()
            self.assertEqual(app.detection_system_combo["values"], ("CUDA NVIDIA", "DirectML"))
            self.assertEqual(app.settings["detection_system"], DETECTION_SYSTEM_CUDA)
            self.assertEqual(app.detection_system_combo.get(), DETECTION_SYSTEM_CUDA)

    def test_enumerate_gpus_correlates_dxgi_cuda_and_rocm_indices(self):
        dxgi_entries = [
            {"dml_index": 0, "name": "NVIDIA GeForce RTX 4090", "vendor": "NVIDIA", "vram_mb": 24576},
            {"dml_index": 1, "name": "AMD Radeon(TM) Graphics", "vendor": "AMD", "vram_mb": 512},
            {"dml_index": 2, "name": "NVIDIA GeForce RTX 3060", "vendor": "NVIDIA", "vram_mb": 12288},
        ]
        cuda_entries = [
            (0, "NVIDIA GeForce RTX 4090"),
            (1, "NVIDIA GeForce RTX 3060"),
        ]
        with (
            mock.patch.object(gpu_backend, "_enum_dxgi_adapters", return_value=dxgi_entries),
            mock.patch.object(gpu_backend, "_enum_cuda_devices", return_value=cuda_entries),
            mock.patch.object(gpu_backend, "_enum_rocm_devices", return_value=[]),
        ):
            gpus = enumerate_gpus()

        self.assertEqual(len(gpus), 3)
        self.assertEqual((gpus[0].dml_index, gpus[0].cuda_index, gpus[0].rocm_index, gpus[0].vendor), (0, 0, None, "NVIDIA"))
        self.assertEqual((gpus[1].dml_index, gpus[1].cuda_index, gpus[1].rocm_index, gpus[1].vendor), (1, None, None, "AMD"))
        self.assertEqual((gpus[2].dml_index, gpus[2].cuda_index, gpus[2].rocm_index, gpus[2].vendor), (2, 1, None, "NVIDIA"))

        # Linux / WSL2 ROCm PyTorch enumeration (no DXGI)
        rocm_entries = [
            (0, "AMD Radeon RX 7900 XTX"),
            (1, "AMD Radeon RX 6800 XT"),
        ]
        with (
            mock.patch.object(gpu_backend, "_enum_dxgi_adapters", return_value=[]),
            mock.patch.object(gpu_backend, "_enum_cuda_devices", return_value=[]),
            mock.patch.object(gpu_backend, "_enum_rocm_devices", return_value=rocm_entries),
        ):
            rocm_gpus = enumerate_gpus()
        self.assertEqual(len(rocm_gpus), 2)
        self.assertEqual((rocm_gpus[0].dml_index, rocm_gpus[0].cuda_index, rocm_gpus[0].rocm_index, rocm_gpus[0].vendor),
                         (None, None, 0, "AMD"))
        self.assertEqual((rocm_gpus[1].dml_index, rocm_gpus[1].cuda_index, rocm_gpus[1].rocm_index, rocm_gpus[1].vendor),
                         (None, None, 1, "AMD"))
        self.assertTrue(rocm_gpus[0].supports_rocm)
        self.assertFalse(rocm_gpus[0].supports_cuda)
        self.assertEqual(rocm_gpus[0].key, "rocm0:AMD Radeon RX 7900 XTX")

    def test_format_gpu_labels_disambiguates_identical_dual_gpus(self):
        gpus = [
            GpuAdapter(name="NVIDIA GeForce RTX 4090", vendor="NVIDIA", dml_index=0, cuda_index=0),
            GpuAdapter(name="NVIDIA GeForce RTX 4090", vendor="NVIDIA", dml_index=1, cuda_index=1),
        ]
        labels = format_gpu_labels(gpus)
        self.assertEqual(labels, [
            "GPU 0 · NVIDIA GeForce RTX 4090 (#1)",
            "GPU 1 · NVIDIA GeForce RTX 4090 (#2)",
        ])
        self.assertNotEqual(gpus[0].key, gpus[1].key)


class ResolveDetectionBackendTests(unittest.TestCase):
    def test_dual_nvidia_selects_secondary_cuda_gpu(self):
        gpus = [
            GpuAdapter(name="NVIDIA GeForce RTX 4090", vendor="NVIDIA", dml_index=0, cuda_index=0),
            GpuAdapter(name="NVIDIA GeForce RTX 3060", vendor="NVIDIA", dml_index=1, cuda_index=1),
        ]
        settings = {"detection_system": DETECTION_SYSTEM_CUDA, "gpu_device": gpus[1].key}
        with mock.patch.object(gpu_backend, "nvidia_cuda_available", return_value=True):
            resolved = resolve_detection_backend(settings, gpus=gpus)

        self.assertEqual(resolved.active_system, DETECTION_SYSTEM_CUDA)
        self.assertTrue(resolved.use_cuda)
        self.assertTrue(resolved.use_torch_gpu)
        self.assertFalse(resolved.use_rocm)
        self.assertEqual(resolved.torch_device, torch.device("cuda:1"))
        self.assertEqual(resolved.cuda_index, 1)
        self.assertEqual(resolved.torch_gpu_index, 1)
        self.assertEqual(resolved.gpu_name, "NVIDIA GeForce RTX 3060")
        self.assertIsNone(resolved.fallback_reason)

    def test_dual_amd_rocm_selects_secondary_hip_gpu(self):
        gpus = [
            GpuAdapter(name="AMD Radeon RX 7900 XTX", vendor="AMD", dml_index=None, cuda_index=None, rocm_index=0),
            GpuAdapter(name="AMD Radeon RX 6800 XT", vendor="AMD", dml_index=None, cuda_index=None, rocm_index=1),
        ]
        settings = {"detection_system": DETECTION_SYSTEM_ROCM, "gpu_device": gpus[1].key}
        with mock.patch.object(gpu_backend, "rocm_available", return_value=True):
            resolved = resolve_detection_backend(settings, gpus=gpus)

        self.assertEqual(resolved.active_system, DETECTION_SYSTEM_ROCM)
        self.assertTrue(resolved.use_rocm)
        self.assertTrue(resolved.use_torch_gpu)
        self.assertFalse(resolved.use_cuda)
        self.assertEqual(resolved.torch_device, torch.device("cuda:1"))
        self.assertEqual(resolved.rocm_index, 1)
        self.assertEqual(resolved.torch_gpu_index, 1)
        self.assertIsNone(resolved.cuda_index)
        self.assertEqual(resolved.gpu_name, "AMD Radeon RX 6800 XT")
        self.assertIsNone(resolved.fallback_reason)

    def test_rocm_unavailable_falls_back_to_directml_on_windows_or_cpu_on_linux(self):
        amd_win = [GpuAdapter(name="AMD Radeon RX 7900 XTX", vendor="AMD", dml_index=0, cuda_index=None)]
        with (
            mock.patch.object(gpu_backend, "rocm_available", return_value=False),
            mock.patch.object(gpu_backend, "directml_available", return_value=True),
        ):
            resolved_dml = resolve_detection_backend(
                {"detection_system": DETECTION_SYSTEM_ROCM, "gpu_device": amd_win[0].key}, gpus=amd_win
            )
        self.assertEqual(resolved_dml.active_system, DETECTION_SYSTEM_DIRECTML)
        self.assertEqual(resolved_dml.dml_index, 0)
        self.assertIn("DirectML", resolved_dml.fallback_reason)

        amd_linux = [GpuAdapter(name="AMD Radeon RX 7900 XTX", vendor="AMD", dml_index=None, cuda_index=None)]
        with (
            mock.patch.object(gpu_backend, "rocm_available", return_value=False),
            mock.patch.object(gpu_backend, "directml_available", return_value=False),
        ):
            resolved_cpu = resolve_detection_backend(
                {"detection_system": DETECTION_SYSTEM_ROCM, "gpu_device": amd_linux[0].key}, gpus=amd_linux
            )
        self.assertEqual(resolved_cpu.active_system, "CPU")
        self.assertIn("ROCm/HIP", resolved_cpu.fallback_reason)

    def test_multi_gpu_selects_amd_secondary_gpu_with_directml(self):
        gpus = [
            GpuAdapter(name="NVIDIA GeForce RTX 5070", vendor="NVIDIA", dml_index=0, cuda_index=0),
            GpuAdapter(name="AMD Radeon(TM) Graphics", vendor="AMD", dml_index=1, cuda_index=None),
        ]
        settings = {"detection_system": DETECTION_SYSTEM_DIRECTML, "gpu_device": gpus[1].key}
        with mock.patch.object(gpu_backend, "directml_available", return_value=True):
            resolved = resolve_detection_backend(settings, gpus=gpus)

        self.assertEqual(resolved.active_system, DETECTION_SYSTEM_DIRECTML)
        self.assertEqual(resolved.torch_device, torch.device("cpu"))
        self.assertEqual(resolved.dml_index, 1)
        self.assertEqual(resolved.gpu_name, "AMD Radeon(TM) Graphics")
        self.assertIsNone(resolved.fallback_reason)

    def test_picking_amd_gpu_while_cuda_requested_falls_back_to_directml(self):
        gpus = [
            GpuAdapter(name="NVIDIA GeForce RTX 5070", vendor="NVIDIA", dml_index=0, cuda_index=0),
            GpuAdapter(name="AMD Radeon(TM) Graphics", vendor="AMD", dml_index=1, cuda_index=None),
        ]
        settings = {"detection_system": DETECTION_SYSTEM_CUDA, "gpu_device": gpus[1].key}
        with (
            mock.patch.object(gpu_backend, "nvidia_cuda_available", return_value=True),
            mock.patch.object(gpu_backend, "directml_available", return_value=True),
        ):
            resolved = resolve_detection_backend(settings, gpus=gpus)

        self.assertEqual(resolved.active_system, DETECTION_SYSTEM_DIRECTML)
        self.assertEqual(resolved.dml_index, 1)
        self.assertIn("DirectML", resolved.fallback_reason)

    def test_graceful_cpu_fallback_when_cuda_or_directml_unavailable(self):
        amd = [GpuAdapter(name="AMD Radeon RX 7900 XTX", vendor="AMD", dml_index=0, cuda_index=None)]
        with mock.patch.object(gpu_backend, "directml_available", return_value=False):
            resolved_dml = resolve_detection_backend(
                {"detection_system": DETECTION_SYSTEM_DIRECTML, "gpu_device": amd[0].key}, gpus=amd
            )
        self.assertEqual(resolved_dml.active_system, "CPU")
        self.assertIsNotNone(resolved_dml.fallback_reason)

        nvidia = [GpuAdapter(name="NVIDIA GeForce RTX 5070", vendor="NVIDIA", dml_index=0, cuda_index=0)]
        with mock.patch.object(gpu_backend, "nvidia_cuda_available", return_value=False):
            resolved_cuda = resolve_detection_backend(
                {"detection_system": DETECTION_SYSTEM_CUDA, "gpu_device": nvidia[0].key}, gpus=nvidia
            )
        self.assertEqual(resolved_cuda.active_system, "CPU")
        self.assertIsNotNone(resolved_cuda.fallback_reason)

    def test_select_gpu_adapter_prefers_matching_backend_when_unset(self):
        gpus = [
            GpuAdapter(name="Intel(R) UHD Graphics 770", vendor="Intel", dml_index=0, cuda_index=None),
            GpuAdapter(name="AMD Radeon RX 7900 XTX", vendor="AMD", dml_index=1, cuda_index=None, rocm_index=0),
            GpuAdapter(name="NVIDIA GeForce RTX 5070", vendor="NVIDIA", dml_index=2, cuda_index=0),
        ]
        self.assertEqual(select_gpu_adapter(gpus, "", DETECTION_SYSTEM_CUDA), gpus[2])
        self.assertEqual(select_gpu_adapter(gpus, "", DETECTION_SYSTEM_ROCM), gpus[1])
        self.assertEqual(select_gpu_adapter(gpus, "", DETECTION_SYSTEM_DIRECTML), gpus[0])

    def test_select_gpu_adapter_prefers_discrete_radeon_over_ryzen_igpu(self):
        ryzen_and_rx = [
            GpuAdapter(name="AMD Radeon(TM) Graphics", vendor="AMD", dml_index=0, cuda_index=None, vram_mb=512, rocm_index=0),
            GpuAdapter(name="AMD Radeon RX 7900 XTX", vendor="AMD", dml_index=1, cuda_index=None, vram_mb=24576, rocm_index=1),
        ]
        self.assertEqual(select_gpu_adapter(ryzen_and_rx, "", DETECTION_SYSTEM_ROCM), ryzen_and_rx[1])
        self.assertEqual(select_gpu_adapter(ryzen_and_rx, "", DETECTION_SYSTEM_DIRECTML), ryzen_and_rx[1])

    def test_rocm_env_defaults_and_setup_hint_respect_existing_env(self):
        import os
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("MIOPEN_FIND_MODE", None)
            os.environ.pop("MIOPEN_LOG_LEVEL", None)
            gpu_backend.configure_rocm_env()
            self.assertEqual(os.environ["MIOPEN_FIND_MODE"], "FAST")
            self.assertEqual(os.environ["MIOPEN_LOG_LEVEL"], "3")
            os.environ["MIOPEN_FIND_MODE"] = "NORMAL"
            gpu_backend.configure_rocm_env()
            self.assertEqual(os.environ["MIOPEN_FIND_MODE"], "NORMAL")

        with (
            mock.patch("vaal_gpu_backend.sys.platform", "win32"),
            mock.patch.object(gpu_backend, "rocm_available", return_value=False),
            mock.patch.object(gpu_backend, "directml_available", return_value=True),
        ):
            self.assertIn("DirectML", gpu_backend.rocm_setup_issue())
        with mock.patch.object(gpu_backend, "rocm_available", return_value=True):
            self.assertEqual(gpu_backend.rocm_setup_issue(), "")


class DirectMLBackendAndPoolingTests(unittest.TestCase):
    def setUp(self):
        with gpu_backend._ORT_SESSION_POOL_LOCK:
            gpu_backend._ORT_SESSION_POOL.clear()

    def tearDown(self):
        with gpu_backend._ORT_SESSION_POOL_LOCK:
            gpu_backend._ORT_SESSION_POOL.clear()

    def test_crnn_fe_wrapper_matches_adaptive_avg_pool(self):
        fe = torch.nn.Conv2d(1, 8, kernel_size=3, padding=1).eval()
        pool = torch.nn.AdaptiveAvgPool2d((None, 1))
        wrapper = _CrnnFeExportWrapper(fe).eval()
        x = torch.randn((3, 1, 16, 40), dtype=torch.float32)
        with torch.inference_mode():
            ref = pool(fe(x).permute(0, 3, 1, 2)).squeeze(3)
            got = wrapper(x)
        self.assertEqual(tuple(got.shape), tuple(ref.shape))
        self.assertLess((got - ref).abs().max().item(), 1e-6)

    def test_overlapping_directml_backends_share_pooled_sessions_until_last_release(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = Path(tmp)
            created_dml = []
            created_cpu = []

            def fake_dml(onnx_path, dml_index, *, static_dims=None):
                mode = "craft" if "craft_" in Path(onnx_path).name else "fe"
                sess = _FakeOrtSession(["DmlExecutionProvider", "CPUExecutionProvider"], mode)
                created_dml.append((Path(onnx_path).name, dml_index, static_dims, sess))
                return sess

            def fake_cpu(onnx_path):
                name = Path(onnx_path).name
                mode = "craft" if "craft_" in name else ("fe" if "crnn_fe_" in name else "seq")
                sess = _FakeOrtSession(["CPUExecutionProvider"], mode)
                created_cpu.append((name, sess))
                return sess

            def fake_export(module, dummy_input, target, **_kwargs):
                Path(target).write_bytes(b"onnx")

            ocr1 = SimpleNamespace(detector=_TinyCraft().eval(), recognizer=_TinyCrnn().eval(), imgH=32, model_storage_directory=tmp)
            ocr2 = SimpleNamespace(detector=_TinyCraft().eval(), recognizer=_TinyCrnn().eval(), imgH=32, model_storage_directory=tmp)

            with (
                mock.patch.object(gpu_backend, "directml_available", return_value=True),
                mock.patch.object(gpu_backend, "_onnx_cache_dir", return_value=cache_dir),
                mock.patch.object(gpu_backend, "_export_onnx_atomic", side_effect=fake_export),
                mock.patch.object(gpu_backend, "_create_dml_session", side_effect=fake_dml),
                mock.patch.object(gpu_backend, "_create_cpu_ort_session", side_effect=fake_cpu),
            ):
                b1 = DirectMLOcrBackend(ocr1, dml_index=1)
                self.assertTrue(b1.enabled and b1.craft_on_dml and b1.crnn_on_dml)
                self.assertIsInstance(ocr1.detector, _DirectMLCraftModule)
                self.assertIsInstance(ocr1.recognizer, _DirectMLCrnnModule)
                # Only 2 safe FP32 DirectML sessions (1 CRAFT + 1 CRNN FE); no raw FP16 static sprawl.
                self.assertEqual(len(created_dml), 2)
                self.assertEqual(len(created_cpu), 1)
                self.assertEqual(created_dml[0][1], 1)
                self.assertTrue(all("fp16" not in name for name, *_ in created_dml))

                # Overlapping second instance reuses all pooled sessions without recreating them.
                b2 = DirectMLOcrBackend(ocr2, dml_index=1)
                self.assertTrue(b2.enabled)
                self.assertEqual(len(created_dml), 2)
                self.assertEqual(len(created_cpu), 1)

                # Releasing the second instance leaves the first instance fully operational.
                b2.release()
                b2.release()  # idempotent
                y, feat = ocr1.detector(torch.zeros((1, 3, 16, 32), dtype=torch.float32))
                logits = ocr1.recognizer(torch.zeros((2, 1, 32, 48), dtype=torch.float32))
                wide_logits = ocr1.recognizer(torch.zeros((1, 1, 32, 320), dtype=torch.float32))
                self.assertEqual(tuple(y.shape), (1, 16, 32, 2))
                self.assertEqual(tuple(feat.shape), (1, 3, 16, 32))
                self.assertEqual(tuple(logits.shape), (2, 48, 12))
                self.assertEqual(tuple(wide_logits.shape), (1, 320, 12))
                self.assertEqual(created_dml[1][3].calls, 2)

                # Releasing the last instance clears the pool completely.
                b1.release()
                with gpu_backend._ORT_SESSION_POOL_LOCK:
                    self.assertEqual(len(gpu_backend._ORT_SESSION_POOL), 0)

    def test_create_dml_session_disables_mem_pattern_and_metacommands_even_with_static_dims(self):
        captured = {}

        class _FakeSessionOptions:
            def __init__(self):
                self.enable_mem_pattern = True
                self.execution_mode = None
                self.graph_optimization_level = None
                self.log_severity_level = None
                self.overrides = {}

            def add_free_dimension_override_by_name(self, k, v):
                self.overrides[k] = v

        def fake_session(path, *, sess_options, providers):
            captured["path"] = path
            captured["opts"] = sess_options
            captured["providers"] = providers
            return mock.Mock()

        fake_ort = SimpleNamespace(
            SessionOptions=_FakeSessionOptions,
            ExecutionMode=SimpleNamespace(ORT_SEQUENTIAL="SEQ"),
            GraphOptimizationLevel=SimpleNamespace(ORT_ENABLE_BASIC="BASIC", ORT_ENABLE_ALL="ALL"),
            InferenceSession=fake_session,
        )
        with mock.patch.dict("sys.modules", {"onnxruntime": fake_ort}):
            gpu_backend._create_dml_session(Path("model.onnx"), 2, static_dims={"batch": 4, "width": 256})

        self.assertFalse(captured["opts"].enable_mem_pattern)
        self.assertEqual(captured["opts"].execution_mode, "SEQ")
        self.assertEqual(captured["opts"].graph_optimization_level, "BASIC")
        self.assertEqual(captured["opts"].overrides, {"batch": 4, "width": 256})
        dml_name, dml_opts = captured["providers"][0]
        self.assertEqual(dml_name, "DmlExecutionProvider")
        self.assertEqual(dml_opts["device_id"], 2)
        self.assertEqual(dml_opts["disable_metacommands"], "true")
        self.assertEqual(dml_opts["enable_dynamic_graph_fusion"], "0")

    def test_directml_modules_fall_back_to_cpu_ort_on_device_removed_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            craft_path = Path(tmp) / "craft_test.onnx"
            fe_path = Path(tmp) / "crnn_fe_test.onnx"
            craft_path.write_bytes(b"onnx")
            fe_path.write_bytes(b"onnx")

            class _FailingDmlSession:
                def get_providers(self):
                    return ["DmlExecutionProvider", "CPUExecutionProvider"]

                def run(self, *_args, **_kwargs):
                    raise RuntimeError("DXGI_ERROR_DEVICE_REMOVED")

            cpu_created = []

            def fake_cpu(path):
                mode = "craft" if "craft_" in Path(path).name else "fe"
                sess = _FakeOrtSession(["CPUExecutionProvider"], mode)
                cpu_created.append((Path(path).name, sess))
                return sess

            with mock.patch.object(gpu_backend, "_create_cpu_ort_session", side_effect=fake_cpu):
                dml_craft = gpu_backend._acquire_pooled_session(("dml", str(craft_path), 0), _FailingDmlSession)
                dml_fe = gpu_backend._acquire_pooled_session(("dml", str(fe_path), 0), _FailingDmlSession)
                seq_sess = _FakeOrtSession(["CPUExecutionProvider"], "seq")

                craft_mod = _DirectMLCraftModule(dml_craft, onnx_path=craft_path)
                crnn_mod = _DirectMLCrnnModule(dml_fe, seq_sess, fe_onnx_path=fe_path)
                on_fallback = mock.Mock()
                craft_mod.on_fallback = crnn_mod.on_fallback = on_fallback

                y, feat = craft_mod(torch.zeros((1, 3, 16, 32), dtype=torch.float32))
                logits = crnn_mod(torch.zeros((2, 1, 32, 48), dtype=torch.float32))
                self.assertEqual(tuple(y.shape), (1, 16, 32, 2))
                self.assertEqual(tuple(feat.shape), (1, 3, 16, 32))
                self.assertEqual(tuple(logits.shape), (2, 48, 12))
                self.assertIsNone(craft_mod._session)
                self.assertIsNone(crnn_mod._fe_session)
                self.assertEqual(len(cpu_created), 2)

                # Subsequent calls stay on CPU ORT without retrying faulted DirectML.
                _ = craft_mod(torch.zeros((1, 3, 16, 32), dtype=torch.float32))
                _ = crnn_mod(torch.zeros((1, 1, 32, 48), dtype=torch.float32))
                self.assertEqual(cpu_created[0][1].calls, 2)
                self.assertEqual(cpu_created[1][1].calls, 2)
                self.assertEqual(on_fallback.call_args_list, [
                    mock.call("CRAFT", "RuntimeError"), mock.call("CRNN", "RuntimeError"),
                ])

                craft_mod.release()
                crnn_mod.release()
                with gpu_backend._ORT_SESSION_POOL_LOCK:
                    self.assertEqual(len(gpu_backend._ORT_SESSION_POOL), 0)

    def test_directml_backend_reports_error_when_provider_missing(self):
        ocr = SimpleNamespace(detector=_TinyCraft().eval(), recognizer=_TinyCrnn().eval(), imgH=64)
        with mock.patch.object(gpu_backend, "directml_available", return_value=False):
            backend = DirectMLOcrBackend(ocr, dml_index=0)
        self.assertFalse(backend.enabled)
        self.assertIn("onnxruntime-directml", backend.error)


class SetupControlsAndWorkerIntegrationTests(unittest.TestCase):
    def _make_fake_app(self, gpus, *, system="", gpu_device="", running=False):
        app = VaalAurasApp.__new__(VaalAurasApp)
        app.settings = copy.deepcopy(DEFAULT_SETTINGS)
        app.settings["detection_system"] = system
        app.settings["gpu_device"] = gpu_device
        app.gpu_options = list(gpus)
        app.detection_system_combo = _FakeCombo(DETECTION_SYSTEMS)
        app.gpu_combo = _FakeCombo()
        app.stop_event = threading.Event() if running else None
        app.root = SimpleNamespace(after=mock.Mock())
        app.stop = mock.Mock()
        app.start = mock.Mock()
        app._settings_changed = mock.Mock()
        app._sync_gpu_controls()
        return app

    def test_amd_setup_defaults_to_rocm_and_gpu_switch_updates_system(self):
        gpus = [
            GpuAdapter(name="NVIDIA GeForce RTX 5070", vendor="NVIDIA", dml_index=0, cuda_index=0),
            GpuAdapter(name="AMD Radeon(TM) Graphics", vendor="AMD", dml_index=1, cuda_index=None),
        ]
        # AMD-only on Windows defaults cleanly to DirectML when PyTorch ROCm isn't installed,
        # and to ROCm AMD when ROCm is available (e.g. Linux or Windows ROCm build).
        with (
            mock.patch("vaal_config.sys.platform", "win32"),
            mock.patch("vaal_gpu_backend.sys.platform", "win32"),
            mock.patch.object(gpu_backend, "_torch_dist_is_rocm", return_value=False),
        ):
            amd_win_app = self._make_fake_app([gpus[1]])
            self.assertEqual(amd_win_app.settings["detection_system"], DETECTION_SYSTEM_DIRECTML)
            self.assertEqual(amd_win_app.detection_system_combo.get(), DETECTION_SYSTEM_DIRECTML)
            self.assertEqual(amd_win_app.settings["gpu_device"], gpus[1].key)
        with (
            mock.patch("vaal_config.sys.platform", "linux"),
            mock.patch("vaal_gpu_backend.sys.platform", "linux"),
        ):
            amd_app = self._make_fake_app([gpus[1]])
            self.assertEqual(amd_app.settings["detection_system"], DETECTION_SYSTEM_ROCM)
            self.assertEqual(amd_app.detection_system_combo.get(), DETECTION_SYSTEM_ROCM)
            self.assertEqual(amd_app.settings["gpu_device"], gpus[1].key)

        # Multi-GPU Windows setup hides ROCm AMD and defaults to CUDA NVIDIA; picking AMD switches to DirectML
        with mock.patch("vaal_config.sys.platform", "win32"):
            multi_app = self._make_fake_app(gpus, running=True)
            self.assertEqual(multi_app.detection_system_combo["values"], ("CUDA NVIDIA", "DirectML"))
            self.assertEqual(multi_app.settings["detection_system"], DETECTION_SYSTEM_CUDA)
            self.assertEqual(multi_app.settings["gpu_device"], gpus[0].key)

            multi_app.gpu_combo.current(1)
            multi_app._gpu_changed()
            self.assertEqual(multi_app.settings["gpu_device"], gpus[1].key)
            self.assertEqual(multi_app.settings["detection_system"], DETECTION_SYSTEM_DIRECTML)
            self.assertEqual(multi_app.detection_system_combo.get(), DETECTION_SYSTEM_DIRECTML)
            multi_app.stop.assert_called_once()
            multi_app.root.after.assert_called_once_with(150, multi_app.start)

            # Switching Detection System back to CUDA NVIDIA auto-selects the NVIDIA GPU
            multi_app.detection_system_combo.set(DETECTION_SYSTEM_CUDA)
            multi_app._detection_system_changed()
            self.assertEqual(multi_app.settings["detection_system"], DETECTION_SYSTEM_CUDA)
            self.assertEqual(multi_app.settings["gpu_device"], gpus[0].key)

        # On Linux, ROCm AMD is shown alongside CUDA NVIDIA (DirectML hidden)
        with mock.patch("vaal_config.sys.platform", "linux"):
            linux_app = self._make_fake_app(gpus, system=DETECTION_SYSTEM_CUDA, gpu_device=gpus[0].key)
            self.assertEqual(linux_app.detection_system_combo["values"], ("CUDA NVIDIA", "ROCm AMD"))
            linux_app.detection_system_combo.set(DETECTION_SYSTEM_ROCM)
            linux_app._detection_system_changed()
            self.assertEqual(linux_app.settings["detection_system"], DETECTION_SYSTEM_ROCM)
            self.assertEqual(linux_app.settings["gpu_device"], gpus[1].key)

            linux_app.gpu_combo.current(0)
            linux_app._gpu_changed()
            self.assertEqual(linux_app.settings["gpu_device"], gpus[0].key)
            self.assertEqual(linux_app.settings["detection_system"], DETECTION_SYSTEM_CUDA)

            rocm_hybrid = [
                GpuAdapter(name="NVIDIA GeForce RTX 5070", vendor="NVIDIA", dml_index=None, cuda_index=0),
                GpuAdapter(name="AMD Radeon RX 7900 XTX", vendor="AMD", dml_index=None, cuda_index=None, rocm_index=0),
            ]
            rocm_app = self._make_fake_app(rocm_hybrid, system=DETECTION_SYSTEM_CUDA, gpu_device=rocm_hybrid[0].key)
            rocm_app.gpu_combo.current(1)
            rocm_app._gpu_changed()
            self.assertEqual(rocm_app.settings["detection_system"], DETECTION_SYSTEM_ROCM)
            self.assertEqual(rocm_app.settings["gpu_device"], rocm_hybrid[1].key)

    def test_layout_share_preserves_local_detection_hardware_settings(self):
        # Legacy code without detection_system / gpu_device still decodes cleanly.
        legacy = copy.deepcopy(DEFAULT_SETTINGS)
        legacy.pop("detection_system", None)
        legacy.pop("gpu_device", None)
        decoded = decode_layout(encode_layout(legacy))
        self.assertNotIn("detection_system", decoded)
        self.assertNotIn("gpu_device", decoded)

        current = copy.deepcopy(DEFAULT_SETTINGS)
        current["detection_system"] = DETECTION_SYSTEM_ROCM
        current["gpu_device"] = "rocm0:AMD Radeon RX 7900 XTX"

        incoming = copy.deepcopy(DEFAULT_SETTINGS)
        incoming["detection_system"] = DETECTION_SYSTEM_CUDA
        incoming["gpu_device"] = "dml0:NVIDIA GeForce RTX 5070"

        merged = select_layout_settings(current, incoming, IMPORT_SECTIONS)
        self.assertEqual(merged["detection_system"], DETECTION_SYSTEM_ROCM)
        self.assertEqual(merged["gpu_device"], "rocm0:AMD Radeon RX 7900 XTX")

    def test_worker_loop_initializes_and_releases_directml_backend(self):
        worker = CaptureWorker()
        worker.settings = copy.deepcopy(DEFAULT_SETTINGS)
        worker.settings["detection_system"] = DETECTION_SYSTEM_DIRECTML
        worker.settings["gpu_device"] = "dml1:AMD Radeon RX 7900 XTX"
        worker.stats = {name: Stat() for name in STAT_NAMES}
        worker.messages = queue.Queue()
        worker.calibration_requested = threading.Event()
        worker._layout_version = 0
        worker._skill_calibration = (None, {})
        worker.anchor_memory = SpatialAnchorMemory({})
        worker.skill_catalog = SimpleNamespace(icon_path=lambda *_args, **_kw: None)
        worker._selected_monitor = lambda cap: {"left": 0, "top": 0, "width": 1920, "height": 1080}

        stop_event = threading.Event()
        stop_event.set()
        fake_ocr = SimpleNamespace(detector=None, recognizer=None)
        fake_dml = mock.Mock(enabled=True, error=None)
        fake_crnn = mock.Mock(enabled=True)
        resolved = gpu_backend.ResolvedDetectionBackend(
            requested_system=DETECTION_SYSTEM_DIRECTML,
            active_system=DETECTION_SYSTEM_DIRECTML,
            torch_device=torch.device("cpu"),
            cuda_index=None,
            dml_index=1,
            gpu_name="AMD Radeon RX 7900 XTX",
            gpu_key="dml1:AMD Radeon RX 7900 XTX",
        )
        fake_mss = mock.MagicMock()
        fake_mss.__enter__.return_value = fake_mss

        with (
            mock.patch("vaal_capture.resolve_detection_backend", return_value=resolved),
            mock.patch("vaal_capture._open_ocr_reader", return_value=fake_ocr) as open_ocr,
            mock.patch("vaal_capture.DirectMLOcrBackend", return_value=fake_dml) as dml_cls,
            mock.patch("vaal_capture._GpuCrnnReader", return_value=fake_crnn),
            mock.patch("vaal_capture._open_mss", return_value=fake_mss),
            mock.patch("vaal_capture._create_dxcam_for_monitor", return_value=None),
        ):
            worker._worker_loop(stop_event)

        open_ocr.assert_called_once_with(False, quantize=False)
        dml_cls.assert_called_once_with(fake_ocr, dml_index=1)
        fake_dml.release.assert_called_once()
        diags = []
        while not worker.messages.empty():
            kind, value = worker.messages.get_nowait()
            if kind == "diagnostic" and isinstance(value, tuple):
                diags.append(value[1])
        self.assertTrue(any("DirectML · AMD Radeon RX 7900 XTX" in d for d in diags), diags)

    def test_worker_loop_selects_explicit_secondary_cuda_gpu(self):
        worker = CaptureWorker()
        worker.settings = copy.deepcopy(DEFAULT_SETTINGS)
        worker.settings["detection_system"] = DETECTION_SYSTEM_CUDA
        worker.settings["gpu_device"] = "dml1:NVIDIA GeForce RTX 3060"
        worker.stats = {name: Stat() for name in STAT_NAMES}
        worker.messages = queue.Queue()
        worker.calibration_requested = threading.Event()
        worker._layout_version = 0
        worker._skill_calibration = (None, {})
        worker.anchor_memory = SpatialAnchorMemory({})
        worker.skill_catalog = SimpleNamespace(icon_path=lambda *_args, **_kw: None)
        worker._selected_monitor = lambda cap: {"left": 0, "top": 0, "width": 1920, "height": 1080}

        stop_event = threading.Event()
        stop_event.set()
        fake_ocr = SimpleNamespace(detector=None, recognizer=None)
        fake_crnn = mock.Mock(enabled=True)
        resolved = gpu_backend.ResolvedDetectionBackend(
            requested_system=DETECTION_SYSTEM_CUDA,
            active_system=DETECTION_SYSTEM_CUDA,
            torch_device=torch.device("cuda:1"),
            cuda_index=1,
            dml_index=1,
            gpu_name="NVIDIA GeForce RTX 3060",
            gpu_key="dml1:NVIDIA GeForce RTX 3060",
        )
        fake_mss = mock.MagicMock()
        fake_mss.__enter__.return_value = fake_mss

        with (
            mock.patch("vaal_capture.resolve_detection_backend", return_value=resolved),
            mock.patch("vaal_capture._open_ocr_reader", return_value=fake_ocr) as open_ocr,
            mock.patch("vaal_capture._GpuCrnnReader", return_value=fake_crnn),
            mock.patch("vaal_capture._open_mss", return_value=fake_mss),
            mock.patch("vaal_capture._create_dxcam_for_monitor", return_value=None),
            mock.patch("vaal_capture.torch.cuda.set_device") as set_device,
            mock.patch("vaal_capture.torch.cuda.Stream") as stream_cls,
            mock.patch("vaal_capture.torch.cuda.set_stream") as set_stream,
            mock.patch("vaal_capture.torch.cuda.synchronize"),
            mock.patch("vaal_capture.torch.cuda.empty_cache"),
        ):
            worker._worker_loop(stop_event)

        set_device.assert_called_once_with(torch.device("cuda:1"))
        open_ocr.assert_called_once_with("cuda:1")
        # NVIDIA CUDA runs eager FP32 on the default stream (no custom CUDA stream / CUDA Graph capture)
        # to prevent WDDM ~CUDAEvent illegal memory access and CachingHostAllocator free() crashes.
        stream_cls.assert_not_called()
        set_stream.assert_not_called()
        fake_crnn.build_graphs.assert_not_called()
        fake_crnn.release.assert_called_once_with(None)

    def test_worker_loop_initializes_and_releases_rocm_amd_backend(self):
        worker = CaptureWorker()
        worker.settings = copy.deepcopy(DEFAULT_SETTINGS)
        worker.settings["detection_system"] = DETECTION_SYSTEM_ROCM
        worker.settings["gpu_device"] = "rocm1:AMD Radeon RX 7900 XTX"
        worker.stats = {name: Stat() for name in STAT_NAMES}
        worker.messages = queue.Queue()
        worker.calibration_requested = threading.Event()
        worker._layout_version = 0
        worker._skill_calibration = (None, {})
        worker.anchor_memory = SpatialAnchorMemory({})
        worker.skill_catalog = SimpleNamespace(icon_path=lambda *_args, **_kw: None)
        worker._selected_monitor = lambda cap: {"left": 0, "top": 0, "width": 1920, "height": 1080}

        stop_event = threading.Event()
        stop_event.set()
        fake_ocr = SimpleNamespace(detector=None, recognizer=None)
        fake_crnn = mock.Mock(enabled=True, use_cuda_graphs=False, infer_dtype=torch.float16)
        fake_perf = mock.Mock()
        worker.perf_monitor = fake_perf
        resolved = gpu_backend.ResolvedDetectionBackend(
            requested_system=DETECTION_SYSTEM_ROCM,
            active_system=DETECTION_SYSTEM_ROCM,
            torch_device=torch.device("cuda:1"),
            cuda_index=None,
            dml_index=1,
            gpu_name="AMD Radeon RX 7900 XTX",
            gpu_key="rocm1:AMD Radeon RX 7900 XTX",
            rocm_index=1,
        )
        fake_mss = mock.MagicMock()
        fake_mss.__enter__.return_value = fake_mss

        with (
            mock.patch("vaal_capture.resolve_detection_backend", return_value=resolved),
            mock.patch("vaal_capture.configure_rocm_env") as cfg_rocm,
            mock.patch("vaal_capture._open_ocr_reader", return_value=fake_ocr) as open_ocr,
            mock.patch("vaal_capture._GpuCrnnReader", return_value=fake_crnn),
            mock.patch("vaal_capture._open_mss", return_value=fake_mss),
            mock.patch("vaal_capture._create_dxcam_for_monitor", return_value=None),
            mock.patch("vaal_capture.torch.cuda.set_device") as set_device,
            mock.patch("vaal_capture.torch.cuda.Stream") as stream_cls,
            mock.patch("vaal_capture.torch.cuda.set_stream") as set_stream,
            mock.patch("vaal_capture.torch.cuda.synchronize"),
            mock.patch("vaal_capture.torch.cuda.empty_cache"),
        ):
            worker._worker_loop(stop_event)

        cfg_rocm.assert_called_once_with()
        set_device.assert_called_once_with(torch.device("cuda:1"))
        open_ocr.assert_called_once_with("cuda:1")
        # ROCm runs eager fused CRNN on the default stream (no HIP stream sync overhead or HIP Graph capture).
        stream_cls.assert_not_called()
        set_stream.assert_not_called()
        fake_crnn.build_graphs.assert_not_called()
        fake_crnn.release.assert_called_once_with(None)
        fake_perf.set_active_backend.assert_any_call("ROCm AMD", cuda_index=1, dml_index=1)
        diags = []
        while not worker.messages.empty():
            kind, value = worker.messages.get_nowait()
            if kind == "diagnostic" and isinstance(value, tuple):
                diags.append(value[1])
        self.assertTrue(any("ROCm AMD · AMD Radeon RX 7900 XTX" in d for d in diags), diags)
        self.assertTrue(any("ROCm AMD + CRNN-FP16" in d for d in diags), diags)


class _FakeBiLstm(torch.nn.Module):
    def __init__(self):
        super().__init__()
        self.rnn = torch.nn.LSTM(8, 6, bidirectional=True, batch_first=True)
        self.linear = torch.nn.Linear(12, 10)

    def forward(self, x):
        self.rnn.flatten_parameters()
        recurrent, _ = self.rnn(x)
        return self.linear(recurrent)


class _FakeGraph:
    def __init__(self, sx, so):
        self.sx = sx
        self.so = so
        self.replays = 0

    def replay(self):
        self.replays += 1
        # Deterministic output derived from sx mean per row so chunk aliasing & padding are testable.
        row_means = self.sx.float().mean(dim=(1, 2, 3))
        for r in range(self.so.shape[0]):
            self.so[r].fill_(float(row_means[r].item()))


class CudaGraphCrnnTests(unittest.TestCase):
    def test_replace_bilstm_for_cuda_graph_skips_flatten_parameters_and_preserves_output(self):
        seq = torch.nn.Sequential(_FakeBiLstm(), _FakeBiLstm()).eval()
        ref = copy.deepcopy(seq).eval()
        _replace_bilstm_for_cuda_graph(seq)
        self.assertIsInstance(seq[0], _GraphSafeBiLstm)
        self.assertIsInstance(seq[1], _GraphSafeBiLstm)

        x = torch.randn((2, 15, 8), dtype=torch.float32)
        with (
            mock.patch.object(seq[0].rnn, "flatten_parameters", side_effect=AssertionError("must not call")) as fp0,
            mock.patch.object(seq[1].rnn, "flatten_parameters", side_effect=AssertionError("must not call")) as fp1,
            torch.no_grad(),
        ):
            # Wire a simple 1-layer check directly on seq[0] since seq[0] outputs 10 channels.
            got = seq[0](x)
            expected = ref[0](x)
        self.assertEqual(fp0.call_count, 0)
        self.assertEqual(fp1.call_count, 0)
        self.assertLess((got - expected).abs().max().item(), 1e-6)

    def test_cuda_graph_crnn_module_routes_buckets_chunks_without_aliasing_and_falls_back(self):
        fallback = mock.Mock(side_effect=lambda x, t=None: torch.full((x.shape[0], 5, 12), -7.0))
        buckets = {}
        graphs = {}
        for bk, wk in ((1, 128), (4, 128), (8, 128), (1, 256), (4, 256), (8, 256)):
            sx = torch.zeros((bk, 1, 64, wk), dtype=torch.float32)
            st = torch.zeros((bk, 26), dtype=torch.long)
            so = torch.zeros((bk, wk // 4 - 1, 12), dtype=torch.float32)
            g = _FakeGraph(sx, so)
            buckets[(bk, wk)] = (g, sx, st, so)
            graphs[(bk, wk)] = g

        mod = _CudaGraphCrnnModule(fallback, torch.nn.Identity(), buckets, pool=object(), img_h=64, max_bucket_w=256)

        # 1. Single narrow image -> (1, 128), edge-replicated padding
        x1 = torch.full((1, 1, 64, 96), 2.0)
        y1 = mod(x1)
        self.assertEqual(tuple(y1.shape), (1, 23, 12))
        self.assertEqual(graphs[(1, 128)].replays, 1)
        self.assertTrue(torch.allclose(y1, torch.full_like(y1, 2.0)))
        self.assertTrue(torch.allclose(buckets[(1, 128)][1][0, 0, :, 96:128], torch.full((64, 32), 2.0)))

        # 2. Batch of 3 narrow images -> (4, 128), unused slot 3 zeroed
        x3 = torch.full((3, 1, 64, 120), 3.0)
        y3 = mod(x3)
        self.assertEqual(tuple(y3.shape), (3, 29, 12))
        self.assertEqual(graphs[(4, 128)].replays, 1)
        self.assertEqual(float(buckets[(4, 128)][1][3].abs().max().item()), 0.0)

        # 3. Batch of 18 wide-ish images -> replays (8, 256) TWICE + (4, 256) without aliasing chunk 1
        x18 = torch.stack([torch.full((1, 64, 160), float(i + 1)) for i in range(18)], dim=0)
        y18 = mod(x18)
        self.assertEqual(tuple(y18.shape), (18, 39, 12))
        self.assertEqual(graphs[(8, 256)].replays, 2)
        self.assertEqual(graphs[(4, 256)].replays, 1)
        for i in range(18):
            self.assertAlmostEqual(float(y18[i, 0, 0].item()), float(i + 1), places=4)

        # 4. Wide crop (> 256) and non-64px height fall back to fallback_model
        y_wide = mod(torch.zeros((2, 1, 64, 320)))
        y_short = mod(torch.zeros((1, 1, 32, 128)))
        self.assertEqual(fallback.call_count, 2)
        self.assertEqual(tuple(y_wide.shape), (2, 5, 12))
        self.assertEqual(tuple(y_short.shape), (1, 5, 12))

        # 5. After release(), calls fall back cleanly, reset graphs, and free buffers
        for g in graphs.values():
            g.reset = mock.Mock()
        mod.release()
        for g in graphs.values():
            g.reset.assert_called_once()
        self.assertEqual(len(mod._buckets), 0)
        _ = mod(torch.zeros((1, 1, 64, 128)))
        self.assertEqual(fallback.call_count, 3)

    def test_try_optimize_crnn_preserves_eager_lstm_and_flattens_parameters(self):
        model = torch.nn.Sequential(_FakeBiLstm()).eval()
        reader = _GpuCrnnReader.__new__(_GpuCrnnReader)
        reader.img_h = 64
        with (
            mock.patch.object(torch.jit, "trace", side_effect=AssertionError("must not jit-trace LSTM")),
            mock.patch.object(model[0].rnn, "flatten_parameters", wraps=model[0].rnn.flatten_parameters) as fp,
        ):
            out = reader._try_optimize_crnn(model, torch.device("cpu"))
        self.assertIs(out, model)
        self.assertEqual(fp.call_count, 1)

    def test_gpu_frame_checker_allocates_non_inference_tensors_and_resets_graph_on_release(self):
        from vaal_gpu_capture import _GpuFrameChecker

        strip_boxes = [("life", (0, 16, 0, 64))]
        with torch.inference_mode():
            checker = _GpuFrameChecker(torch.device("cpu"), strip_boxes, [], {}, {}, roi_offset=(0, 0))
            self.assertFalse(checker.cpu_packed.is_inference())
            self.assertFalse(checker.gpu_packed.is_inference())
            self.assertFalse(checker.gpu_flags_out.is_inference())
            self.assertFalse(checker.gpu_prev_whiteness.is_inference())
            self.assertFalse(checker.cpu_packed.is_pinned())
            self.assertFalse(checker.cpu_flags_out.is_pinned())
            self.assertIsNone(checker._sync_event)
        fake_graph = mock.Mock()
        checker.graph = fake_graph
        checker.release()
        fake_graph.reset.assert_called_once()
        self.assertIsNone(checker.graph)
        self.assertIsNone(checker.cpu_packed)

    def test_nvidia_cuda_skips_cuda_graph_capture_and_events(self):
        from vaal_gpu_capture import _GpuFrameChecker

        reader = _GpuCrnnReader.__new__(_GpuCrnnReader)
        reader.use_cuda = True
        reader.use_rocm = False
        reader.enabled = True
        reader.use_cuda_graphs = False
        reader._graph_source_model = object()
        self.assertFalse(reader.build_graphs(mock.Mock()))
        self.assertIsNone(reader._graph_source_model)

        checker = _GpuFrameChecker.__new__(_GpuFrameChecker)
        checker.use_cuda = True
        checker.use_rocm = False
        checker.total_flags = 2
        checker.graph = None
        checker.build_graph(mock.Mock())
        self.assertIsNone(checker.graph)

        # ROCm also skips fragile HIP Graph capture in favor of eager fused CRNN + CPU checker.
        reader.use_rocm = True
        reader._graph_source_model = object()
        self.assertFalse(reader.build_graphs(mock.Mock()))
        self.assertIsNone(reader._graph_source_model)
        checker.use_rocm = True
        checker.build_graph(mock.Mock())
        self.assertIsNone(checker.graph)

    def test_rocm_eager_fp16_promotes_on_gfx9_and_keeps_fp32_on_older_arch(self):
        from vaal_gpu_ocr import _EagerFp16CrnnWrapper

        class _TinyCrnn(torch.nn.Module):
            def __init__(self):
                super().__init__()
                self.conv = torch.nn.Conv2d(1, 4, kernel_size=3, padding=1)

            def forward(self, x, _text=None):
                return self.conv(x).mean(dim=2).permute(0, 2, 1)

        reader = _GpuCrnnReader.__new__(_GpuCrnnReader)
        reader.img_h = 16
        reader.infer_dtype = torch.float32
        fp32 = _TinyCrnn().eval()

        with mock.patch("vaal_gpu_ocr.torch.cuda.get_device_capability", return_value=(8, 0)):
            kept = reader._try_rocm_eager_fp16(fp32, torch.device("cpu"))
            self.assertIs(kept, fp32)
            self.assertEqual(reader.infer_dtype, torch.float32)

        with mock.patch("vaal_gpu_ocr.torch.cuda.get_device_capability", return_value=(11, 0)):
            promoted = reader._try_rocm_eager_fp16(fp32, torch.device("cpu"))
            self.assertIsInstance(promoted, _EagerFp16CrnnWrapper)
            self.assertEqual(reader.infer_dtype, torch.float16)
            out = promoted(torch.randn((1, 1, 16, 32), dtype=torch.float32))
            self.assertEqual(out.dtype, torch.float32)

    def test_lazy_startup_does_not_import_torch_or_easyocr(self):
        import subprocess
        import sys

        code = (
            "import sys, vaal_bars; "
            "from vaal_gpu_backend import enumerate_gpus; "
            "enumerate_gpus(); "
            "assert 'torch' not in sys.modules, 'torch imported eagerly'; "
            "assert 'easyocr' not in sys.modules, 'easyocr imported eagerly'; "
            "print('OK')"
        )
        proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
        self.assertIn("OK", proc.stdout)

    def test_directml_cached_onnx_attaches_without_pytorch_weights(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = Path(tmp)
            sig = gpu_backend._model_signature_for_dir(str(cache_dir), 64)
            for name in (f"craft_{sig}.onnx", f"crnn_fe_{sig}.onnx", f"crnn_seq_{sig}.onnx"):
                (cache_dir / name).write_bytes(b"fake-onnx")
            ocr = SimpleNamespace(
                model_storage_directory=str(cache_dir),
                imgH=64,
                detector=None,
                recognizer=None,
                converter=None,
                character="0123456789",
            )
            fake_craft = _FakeOrtSession(["DmlExecutionProvider", "CPUExecutionProvider"], "craft")
            fake_fe = _FakeOrtSession(["DmlExecutionProvider", "CPUExecutionProvider"], "fe")
            fake_seq = _FakeOrtSession(["CPUExecutionProvider"], "seq")

            def make_dml(path, _idx, **_kw):
                return fake_craft if "craft_" in Path(path).name else fake_fe

            with (
                mock.patch.object(gpu_backend, "_onnx_cache_dir", return_value=cache_dir),
                mock.patch.object(gpu_backend, "directml_available", return_value=True),
                mock.patch.object(gpu_backend, "_create_dml_session", side_effect=make_dml),
                mock.patch.object(gpu_backend, "_create_cpu_ort_session", return_value=fake_seq),
                mock.patch.object(gpu_backend, "trim_process_working_set") as trim_mock,
            ):
                self.assertTrue(DirectMLOcrBackend.has_cached_models(storage=str(cache_dir)))
                backend = DirectMLOcrBackend(ocr, dml_index=0)
                try:
                    self.assertTrue(backend.enabled)
                    self.assertTrue(backend.craft_on_dml)
                    self.assertTrue(backend.crnn_on_dml)
                    self.assertIsNotNone(ocr.detector)
                    self.assertIsNotNone(ocr.recognizer)
                    self.assertIsNotNone(getattr(ocr, "get_textbox", None))
                    self.assertIsNotNone(ocr.converter)
                    trim_mock.assert_called_once()
                finally:
                    backend.release()

    def test_setup_directml_hint_warns_when_provider_missing(self):
        app = VaalAurasApp.__new__(VaalAurasApp)
        app.settings = copy.deepcopy(DEFAULT_SETTINGS)
        app.settings["detection_system"] = DETECTION_SYSTEM_DIRECTML
        app.gpu_options = [GpuAdapter(name="NVIDIA GeForce RTX 5070", vendor="NVIDIA", dml_index=0, cuda_index=0)]
        app.detection_system_combo = _FakeCombo(("CUDA NVIDIA", "DirectML"))
        app.gpu_combo = _FakeCombo()
        app.gpu_combo.master = object()
        hint_state = {"text": "", "packed": False}

        class _FakeHint:
            def winfo_exists(self):
                return True

            def winfo_manager(self):
                return "pack" if hint_state["packed"] else ""

            def configure(self, **kw):
                if "text" in kw:
                    hint_state["text"] = kw["text"]

            def pack(self, **_kw):
                hint_state["packed"] = True

            def pack_forget(self):
                hint_state["packed"] = False

        app.detection_system_hint = _FakeHint()
        with mock.patch("vaal_gpu_backend.directml_available", return_value=False):
            app._sync_gpu_controls()
            self.assertIn("onnxruntime-directml", hint_state["text"])
            self.assertTrue(hint_state["packed"])
        with (
            mock.patch("vaal_gpu_backend.directml_available", return_value=True),
            mock.patch.object(DirectMLOcrBackend, "has_cached_models", return_value=False),
            mock.patch("vaal_gpu_backend.importlib.util.find_spec", return_value=None),
        ):
            app._sync_gpu_controls()
            self.assertIn("pip install onnx", hint_state["text"])
            self.assertTrue(hint_state["packed"])
        with (
            mock.patch("vaal_gpu_backend.directml_available", return_value=True),
            mock.patch.object(DirectMLOcrBackend, "has_cached_models", return_value=True),
        ):
            app._sync_gpu_controls()
            self.assertEqual(hint_state["text"], "")
            self.assertFalse(hint_state["packed"])

    def test_dxcam_live_loop_slices_game_screens_without_mss_grabs(self):
        worker = CaptureWorker()
        worker.settings = copy.deepcopy(DEFAULT_SETTINGS)
        worker.settings["detection_system"] = "CPU"
        worker.settings["poll_delay"] = 0.05
        worker.settings["show_charms"] = False
        worker.settings["show_flasks"] = False
        worker.settings["buffs"]["enabled"] = False
        worker.settings["debuffs"]["enabled"] = False
        worker.settings["skills"]["enabled"] = False
        worker.settings["bar_visibility"] = {name: name in ("life", "mana") for name in STAT_NAMES}
        worker.stats = {name: Stat() for name in STAT_NAMES}
        worker.messages = queue.Queue()
        worker.calibration_requested = threading.Event()
        worker._layout_version = 0
        worker._skill_calibration = (None, {})
        worker.anchor_memory = SpatialAnchorMemory({})
        worker.skill_catalog = SimpleNamespace(icon_path=lambda *_a, **_k: None, bundled={})
        worker._selected_monitor = lambda _cap: {"left": 0, "top": 0, "width": 1920, "height": 1080}
        worker._bump_stats_version = lambda: None
        worker._tracks_sound = lambda _group: False
        worker.root = SimpleNamespace(after=lambda *_a, **_k: None)
        worker._schedule_save = lambda: None

        full_bgra = np.full((1080, 1920, 4), 20, dtype=np.uint8)
        state = {"running": False, "live_ticks": 0, "mss_live_grabs": 0}
        dxcam_regions = []
        stop_event = threading.Event()
        orig_put = worker.messages.put

        def spy_put(item):
            if item == ("status", "running"):
                state["running"] = True
            return orig_put(item)

        worker.messages.put = spy_put

        def fake_camera_grab(region=None):
            dxcam_regions.append(region)
            x0, y0, x1, y1 = region
            return full_bgra[y0:y1, x0:x1]

        def fake_mss_grab(box):
            if state["running"]:
                state["mss_live_grabs"] += 1
            return np.full((box["height"], box["width"], 4), 20, dtype=np.uint8)

        def fake_observe(panels, pause, hud, _now):
            if state["running"] and panels is not None and pause is not None and hud is not None:
                state["live_ticks"] += 1
                if state["live_ticks"] >= 4:
                    stop_event.set()
            return False

        def fake_cal(_ocr, _frame, side, *_a, **_k):
            if side == "left":
                return {"life": (100, 100)}, {"life": (10, 36, 10, 120)}, {}, {}
            return {"mana": (100, 100)}, {"mana": (10, 36, 1700, 1810)}, {}, {}

        camera = mock.Mock()
        camera.grab.side_effect = fake_camera_grab
        capture = mock.Mock()
        capture.grab.side_effect = fake_mss_grab
        screens = mock.Mock(blocked=False)
        screens.observe.side_effect = fake_observe
        log = mock.Mock(load_revision=0)
        log.in_safe_area.return_value = True
        resolved = gpu_backend.ResolvedDetectionBackend(
            requested_system="CPU", active_system="CPU", torch_device=torch.device("cpu"),
            cuda_index=None, dml_index=None, gpu_name="CPU", gpu_key="",
        )
        fake_clock = {"t": 10.0}

        def advance_wait(dt):
            fake_clock["t"] += max(0.09, float(dt or 0.0))
            return stop_event.is_set()

        stop_event.wait = advance_wait

        with (
            mock.patch.multiple(
                "vaal_capture",
                resolve_detection_backend=mock.Mock(return_value=resolved),
                _open_ocr_reader=mock.Mock(return_value=SimpleNamespace()),
                _GpuCrnnReader=mock.Mock(return_value=mock.Mock(enabled=False)),
                _open_mss=mock.Mock(return_value=mock.MagicMock(__enter__=lambda _s: capture, __exit__=lambda *_a: False)),
                _create_dxcam_for_monitor=mock.Mock(return_value=camera),
                is_poe2_in_foreground=mock.Mock(return_value=True),
                GameScreenDetector=mock.Mock(return_value=screens),
                ClientAreaLog=mock.Mock(return_value=log),
                _read_hud_labels=mock.Mock(return_value=[]),
                _calibrate_side_strips=fake_cal,
                detect_skill_keybinds=mock.Mock(return_value={}),
            ),
            mock.patch("vaal_capture.time.monotonic", side_effect=lambda: fake_clock["t"]),
        ):
            worker._worker_loop(stop_event)

        self.assertGreaterEqual(state["live_ticks"], 4)
        self.assertIn((0, 0, 1920, 1080), dxcam_regions)
        self.assertEqual(state["mss_live_grabs"], 0)

    def test_directml_resolve_does_not_probe_cuda_on_windows(self):
        dxgi = [{"dml_index": 0, "name": "NVIDIA GeForce RTX 5070", "vendor": "NVIDIA", "vram_mb": 12288}]
        with (
            mock.patch("vaal_gpu_backend.sys.platform", "win32"),
            mock.patch("vaal_config.sys.platform", "win32"),
            mock.patch.object(gpu_backend, "_enum_dxgi_adapters", return_value=dxgi),
            mock.patch.object(gpu_backend, "directml_available", return_value=True),
            mock.patch.object(gpu_backend, "_enum_cuda_devices", side_effect=AssertionError("must not probe CUDA")),
            mock.patch.object(gpu_backend, "_enum_rocm_devices", side_effect=AssertionError("must not probe ROCm")),
        ):
            resolved = resolve_detection_backend({"detection_system": DETECTION_SYSTEM_DIRECTML})
        self.assertEqual(resolved.active_system, DETECTION_SYSTEM_DIRECTML)
        self.assertEqual(resolved.dml_index, 0)
        self.assertIsNone(resolved.cuda_index)

    def test_switching_from_cuda_opens_restart_dialog_and_restarts_cleanly(self):
        import tkinter as tk

        try:
            root = tk.Tk()
        except tk.TclError:
            self.skipTest("Tk display unavailable")
        root.withdraw()
        try:
            app = VaalAurasApp.__new__(VaalAurasApp)
            app.root = root
            app.settings = copy.deepcopy(DEFAULT_SETTINGS)
            app.settings["detection_system"] = DETECTION_SYSTEM_CUDA
            app.gpu_options = [
                GpuAdapter(name="NVIDIA GeForce RTX 5060 Ti", vendor="NVIDIA", dml_index=0, cuda_index=0),
            ]
            app.detection_system_combo = _FakeCombo(("CUDA NVIDIA", "DirectML"))
            app.detection_system_combo.set(DETECTION_SYSTEM_DIRECTML)
            app.gpu_combo = _FakeCombo()
            app.stop_event = None
            app._save_settings = mock.Mock()
            app._settings_changed = mock.Mock()
            app._restart_worker_if_running = mock.Mock()
            app._close = mock.Mock()
            app._style_windows_title_bar = mock.Mock()

            with (
                mock.patch("vaal_config.sys.platform", "win32"),
                mock.patch("vaal_app.cuda_context_active", return_value=True),
                mock.patch("vaal_app.subprocess.Popen") as popen_mock,
            ):
                app._detection_system_changed()
                win = getattr(app, "_cuda_restart_prompt", None)
                self.assertIsNotNone(win)
                self.assertTrue(win.winfo_exists())
                app._save_settings.assert_called()

                # Clicking "Later" dismisses without spawning a new process.
                win._later_btn.invoke()
                self.assertIsNone(getattr(app, "_cuda_restart_prompt", None))
                popen_mock.assert_not_called()

                # Re-open and click "Restart now" -> saves, spawns new process, closes current.
                win2 = app._prompt_restart_after_cuda_switch(DETECTION_SYSTEM_DIRECTML, cuda_active=True)
                self.assertTrue(win2.winfo_exists())
                win2._restart_btn.invoke()
                popen_mock.assert_called_once()
                app._close.assert_called_once()
                self.assertIsNone(getattr(app, "_cuda_restart_prompt", None))
        finally:
            root.destroy()


if __name__ == "__main__":
    unittest.main()
