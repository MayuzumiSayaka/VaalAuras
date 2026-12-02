"""Unit tests for VaalAuras release update checker, signed manifests, and smart delta updater."""

from http.server import BaseHTTPRequestHandler, HTTPServer
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import tempfile
import threading
import unittest
from unittest.mock import patch

import build_linux_installer
import vaal_manifest_sig
from vaal_manifest_sig import (
    MANIFEST_PUBLIC_KEY_SPKI_B64,
    generate_keypair,
    sign_manifest,
    verify_manifest_signature,
)
from vaal_updater import (
    _APPLY_HELPER_SCRIPT,
    DEPS_FINGERPRINT,
    DeltaUpdatePlan,
    ReleaseAsset,
    ReleaseInfo,
    check_for_update,
    download_file_verified,
    is_newer_version,
    is_safe_download_url,
    parse_release_payload,
    parse_version,
    plan_delta_update,
    stage_delta_update,
)

REPO_ROOT = Path(__file__).resolve().parent.parent


class _UpdateTestServer:
    def __init__(self, routes: dict[str, tuple[int, bytes, str]]):
        self.routes = routes
        self.requests: list[str] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                outer.requests.append(self.path)
                entry = outer.routes.get(self.path)
                if entry is None:
                    self.send_response(404)
                    self.end_headers()
                    return
                status, body, ctype = entry
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, _fmt, *_args):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *_exc):
        self.server.shutdown()
        self.server.server_close()


class UpdaterTests(unittest.TestCase):
    def test_version_parsing_and_comparison(self):
        self.assertEqual(parse_version("v1.0.2"), (1, 0, 2))
        self.assertEqual(parse_version("1.10.0"), (1, 10, 0))
        self.assertTrue(is_newer_version("1.0.3", "1.0.2"))
        self.assertTrue(is_newer_version("v1.1.0", "1.0.9"))
        self.assertFalse(is_newer_version("v1.0.2", "1.0.2"))
        self.assertFalse(is_newer_version("1.0.1", "1.0.2"))

    def test_beta_versions_sort_before_the_matching_stable_version(self):
        self.assertTrue(is_newer_version("v1.0.5", "1.0.5-beta"))
        self.assertTrue(is_newer_version("1.0.5-beta", "1.0.5-alpha"))
        self.assertTrue(is_newer_version("1.0.5-beta.2", "1.0.5-beta.1"))
        self.assertTrue(is_newer_version("1.0.5-rc.1", "1.0.5-beta.9"))
        self.assertTrue(is_newer_version("1.0.5", "1.0.5-rc.1"))
        self.assertFalse(is_newer_version("1.0.5-alpha", "1.0.5-beta"))
        self.assertFalse(is_newer_version("v1.0.5-beta", "1.0.5beta"))
        self.assertFalse(is_newer_version("1.0.5-beta", "1.0.5"))
        self.assertFalse(is_newer_version("1.0.4", "1.0.5-beta"))

    def test_is_safe_download_url_blocks_unsafe_schemes_and_remote_http(self):
        self.assertTrue(is_safe_download_url("https://vaalauras.com/api/releases/download/v1.0.4/app.tar.gz"))
        self.assertTrue(is_safe_download_url("http://127.0.0.1:8080/dl/code.tar.gz"))
        self.assertTrue(is_safe_download_url("http://localhost/dl/code.tar.gz"))
        for bad in ("", "http://example.com/code.tar.gz", "file:///etc/passwd", "javascript:alert(1)", "ftp://a/b"):
            self.assertFalse(is_safe_download_url(bad), bad)

        rel = parse_release_payload({
            "version": "1.0.5",
            "assets": [
                {"name": "bad1.tar.gz", "size": 10, "downloadUrl": "file:///C:/Windows/win.ini"},
                {"name": "bad2.tar.gz", "size": 10, "downloadUrl": "http://evil.example/a.tar.gz"},
                {"name": "good.tar.gz", "size": 10, "downloadUrl": "https://vaalauras.com/good.tar.gz"},
            ],
        })
        self.assertEqual([a.name for a in rel.assets], ["good.tar.gz"])
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "out.bin"
            with self.assertRaises(ValueError):
                download_file_verified("http://example.com/a.bin", dest, expected_sha256="a" * 64)
            self.assertFalse(dest.exists())

    def test_deps_fingerprint_change_requires_full_installer_even_without_installer_asset(self):
        priv, pub = generate_keypair()
        code_sha = "a" * 64
        signed = json.dumps(
            sign_manifest(
                {
                    "version": "2.0.0",
                    "deps_fingerprint": f"{DEPS_FINGERPRINT}-next",
                    "python_abi": "cp312",
                    "code_win_x64": {"file": "vaalauras-code-win-x64.tar.gz", "size": 100, "sha256": code_sha},
                },
                priv,
            )
        ).encode("utf-8")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "VaalAuras"
            app_dir = root / "app"
            (root / "venv").mkdir(parents=True)
            app_dir.mkdir(parents=True)
            (root / "install_manifest.json").write_text(
                json.dumps({"version": "1.0.4", "depsFingerprint": DEPS_FINGERPRINT}),
                encoding="utf-8",
            )
            with _UpdateTestServer({"/dl/manifest.json": (200, signed, "application/json")}) as srv, patch.object(
                vaal_manifest_sig, "MANIFEST_PUBLIC_KEY_SPKI_B64", pub
            ):
                rel = ReleaseInfo(
                    version="2.0.0",
                    tag="v2.0.0",
                    name="v2.0.0",
                    notes="",
                    published_at="",
                    assets=(
                        ReleaseAsset("vaalauras-update-manifest.json", len(signed), f"{srv.base_url}/dl/manifest.json"),
                        ReleaseAsset("vaalauras-code-win-x64.tar.gz", 100, f"{srv.base_url}/dl/code.tar.gz"),
                    ),
                )
                plan = plan_delta_update(rel, app_dir=app_dir, platform_name="win32")
                self.assertTrue(plan.needs_full_installer)
                self.assertIsNone(plan.installer_asset)

    def test_apply_helper_aborts_without_mutating_manifest_on_file_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "VaalAuras"
            app_dir = root / "app"
            staging = root / ".update-staging"
            (staging / "code").mkdir(parents=True)
            app_dir.mkdir(parents=True)
            (staging / "code" / "vaal_bars.cp312-win_amd64.pyd").write_bytes(b"new-binary")
            # Place nested directories at the target file path so shutil.copy2 fails cross-platform with OSError.
            (app_dir / "vaal_bars.cp312-win_amd64.pyd" / "vaal_bars.cp312-win_amd64.pyd").mkdir(parents=True)
            manifest_path = root / "install_manifest.json"
            manifest_path.write_text(json.dumps({"version": "1.0.4"}), encoding="utf-8")
            helper = Path(tmp) / "apply.py"
            helper.write_text("import time\ntime.sleep = lambda _s: None\n" + _APPLY_HELPER_SCRIPT, encoding="utf-8")

            proc = subprocess.run(
                [sys.executable, str(helper), "0", str(root), str(staging), "1.0.5", "", DEPS_FINGERPRINT, ""],
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertNotEqual(proc.returncode, 0)
            self.assertEqual(json.loads(manifest_path.read_text(encoding="utf-8"))["version"], "1.0.4")
            self.assertTrue(staging.is_dir())

    def test_embedded_public_key_matches_across_python_windows_and_linux(self):
        self.assertTrue(MANIFEST_PUBLIC_KEY_SPKI_B64)
        cs_src = (REPO_ROOT / "installer" / "VaalAuras.Setup" / "Services" / "InstallerEngine.cs").read_text(
            encoding="utf-8"
        )
        self.assertIn(f'ManifestPublicKeySpkiB64 = "{MANIFEST_PUBLIC_KEY_SPKI_B64}"', cs_src)
        self.assertNotIn("VerifyFileSha256IfPresent", cs_src)
        self.assertIn("VerifyFileSha256Required", cs_src)
        linux_src = Path(build_linux_installer.__file__).read_text(encoding="utf-8")
        self.assertIn("__MANIFEST_PUBLIC_KEY_SPKI_B64__", linux_src)

    def test_manifest_signature_roundtrip_and_tamper_rejection(self):
        priv, pub = generate_keypair()
        _, other_pub = generate_keypair()
        base = {
            "version": "1.0.4",
            "deps_fingerprint": DEPS_FINGERPRINT,
            "python_abi": "cp312",
            "assets_pak": {"file": "vaalauras-assets.pak", "size": 1234, "sha256": "a" * 64},
            "code_win_x64": {"file": "vaalauras-code-win-x64.tar.gz", "size": 5678, "sha256": "b" * 64},
            "code_linux_x64": {"file": "vaalauras-code-linux-x64.tar.gz", "size": 4321, "sha256": "c" * 64},
        }
        signed = sign_manifest(base, priv)
        verify_manifest_signature(signed, expected_version="1.0.4", public_key_spki_b64=pub)

        # Wrong public key
        with self.assertRaises(ValueError):
            verify_manifest_signature(signed, expected_version="1.0.4", public_key_spki_b64=other_pub)

        # Version mismatch binding
        with self.assertRaises(ValueError):
            verify_manifest_signature(signed, expected_version="1.0.5", public_key_spki_b64=pub)

        # Tampered checksum
        tampered = json.loads(json.dumps(signed))
        tampered["code_win_x64"]["sha256"] = "f" * 64
        with self.assertRaises(ValueError):
            verify_manifest_signature(tampered, expected_version="1.0.4", public_key_spki_b64=pub)

        # Unsigned manifest
        with self.assertRaises(ValueError):
            verify_manifest_signature(base, expected_version="1.0.4", public_key_spki_b64=pub)

    def test_parse_release_payload_supports_worker_relay_and_github_shapes(self):
        rel = parse_release_payload({
            "ok": True,
            "version": "1.0.3",
            "tag": "v1.0.3",
            "name": "VaalAuras v1.0.3",
            "notes": "Bug fixes",
            "assets": [
                {"name": "vaalauras-code-win-x64.tar.gz", "size": 5000, "downloadUrl": "https://vaalauras.com/a"},
            ],
        })
        self.assertIsNotNone(rel)
        self.assertEqual(rel.version, "1.0.3")
        self.assertEqual(rel.find_asset("vaalauras-code-win-x64.tar.gz").download_url, "https://vaalauras.com/a")

        gh = parse_release_payload({
            "tag_name": "v2.0.0",
            "body": "Major update",
            "assets": [
                {"name": "VaalAurasSetup.exe", "size": 100, "browser_download_url": "https://example.com/setup.exe"},
            ],
        })
        self.assertIsNotNone(gh)
        self.assertEqual(gh.version, "2.0.0")
        self.assertEqual(gh.notes, "Major update")

    def test_delta_update_skips_unchanged_assets_pak_and_verifies_signed_manifest(self):
        priv, pub = generate_keypair()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "VaalAuras"
            app_dir = root / "app"
            (root / "venv").mkdir(parents=True)
            app_dir.mkdir(parents=True)

            pak_bytes = b"VAALPAK1-unchanged-assets-payload"
            pak_sha = hashlib.sha256(pak_bytes).hexdigest()
            (app_dir / "vaalauras.pak").write_bytes(pak_bytes)
            (root / "install_manifest.json").write_text(
                json.dumps({
                    "version": "1.0.2",
                    "depsFingerprint": DEPS_FINGERPRINT,
                    "assetsSha256": pak_sha,
                }),
                encoding="utf-8",
            )

            # Create a fake compiled code tar.gz archive.
            code_tgz = Path(tmp) / "vaalauras-code-win-x64.tar.gz"
            fake_pyd = Path(tmp) / "vaal_bars.cp312-win_amd64.pyd"
            fake_pyd.write_bytes(b"MZ-updated-native-binary")
            with tarfile.open(code_tgz, "w:gz") as tf:
                tf.add(fake_pyd, arcname=fake_pyd.name)
            code_bytes = code_tgz.read_bytes()
            code_sha = hashlib.sha256(code_bytes).hexdigest()

            signed_manifest = sign_manifest(
                {
                    "version": "1.0.3",
                    "deps_fingerprint": DEPS_FINGERPRINT,
                    "python_abi": "cp312",
                    "code_win_x64": {"file": "vaalauras-code-win-x64.tar.gz", "size": len(code_bytes), "sha256": code_sha},
                    "assets_pak": {"file": "vaalauras-assets.pak", "size": len(pak_bytes), "sha256": pak_sha},
                },
                priv,
            )
            manifest_bytes = json.dumps(signed_manifest).encode("utf-8")

            with _UpdateTestServer({}) as srv, patch.object(vaal_manifest_sig, "MANIFEST_PUBLIC_KEY_SPKI_B64", pub):
                latest_json = json.dumps({
                    "ok": True,
                    "version": "1.0.3",
                    "tag": "v1.0.3",
                    "name": "VaalAuras v1.0.3",
                    "notes": "Faster OCR",
                    "assets": [
                        {
                            "name": "vaalauras-update-manifest.json",
                            "size": len(manifest_bytes),
                            "downloadUrl": f"{srv.base_url}/dl/manifest.json",
                        },
                        {
                            "name": "vaalauras-code-win-x64.tar.gz",
                            "size": len(code_bytes),
                            "downloadUrl": f"{srv.base_url}/dl/code.tar.gz",
                        },
                        {
                            "name": "vaalauras-assets.pak",
                            "size": len(pak_bytes),
                            "downloadUrl": f"{srv.base_url}/dl/assets.pak",
                        },
                    ],
                }).encode("utf-8")
                srv.routes.update({
                    "/latest": (200, latest_json, "application/json"),
                    "/dl/manifest.json": (200, manifest_bytes, "application/json"),
                    "/dl/code.tar.gz": (200, code_bytes, "application/gzip"),
                    "/dl/assets.pak": (200, pak_bytes, "application/octet-stream"),
                })

                rel = check_for_update("1.0.2", url=f"{srv.base_url}/latest")
                self.assertIsNotNone(rel)
                self.assertEqual(rel.version, "1.0.3")

                # Because local vaalauras.pak SHA-256 matches, plan must skip downloading assets.pak!
                plan = plan_delta_update(rel, app_dir=app_dir, platform_name="win32")
                self.assertFalse(plan.need_assets_pak)
                self.assertFalse(plan.needs_full_installer)
                self.assertEqual(plan.estimated_download_bytes, len(code_bytes))

                staging = stage_delta_update(plan, app_dir=app_dir)
                self.assertTrue((staging / "code" / "vaal_bars.cp312-win_amd64.pyd").is_file())
                self.assertFalse((staging / "vaalauras.pak").exists())
                # Confirm assets.pak URL was NEVER requested!
                self.assertNotIn("/dl/assets.pak", srv.requests)
                self.assertIn("/dl/code.tar.gz", srv.requests)

                # Now simulate changed assets -> plan must download BOTH code and assets.pak.
                (app_dir / "vaalauras.pak").write_bytes(b"VAALPAK1-older-assets")
                (root / "install_manifest.json").write_text(
                    json.dumps({"version": "1.0.2", "depsFingerprint": DEPS_FINGERPRINT, "assetsSha256": "0" * 64}),
                    encoding="utf-8",
                )
                plan2 = plan_delta_update(rel, app_dir=app_dir, platform_name="win32")
                self.assertTrue(plan2.need_assets_pak)
                self.assertEqual(plan2.estimated_download_bytes, len(code_bytes) + len(pak_bytes))
                staging2 = stage_delta_update(plan2, app_dir=app_dir)
                self.assertTrue((staging2 / "vaalauras.pak").is_file())
                self.assertIn("/dl/assets.pak", srv.requests)

    def test_updater_blocks_missing_signature_missing_hash_and_mismatched_hash(self):
        priv, pub = generate_keypair()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "VaalAuras"
            app_dir = root / "app"
            (root / "venv").mkdir(parents=True)
            app_dir.mkdir(parents=True)

            payload_bytes = b"binary-content"
            good_sha = hashlib.sha256(payload_bytes).hexdigest()
            unsigned_manifest = json.dumps({
                "version": "1.0.4",
                "deps_fingerprint": DEPS_FINGERPRINT,
                "code_win_x64": {"file": "vaalauras-code-win-x64.tar.gz", "size": len(payload_bytes), "sha256": good_sha},
            }).encode("utf-8")
            missing_hash_manifest = json.dumps(
                sign_manifest(
                    {
                        "version": "1.0.4",
                        "deps_fingerprint": DEPS_FINGERPRINT,
                        "code_win_x64": {"file": "vaalauras-code-win-x64.tar.gz", "size": len(payload_bytes), "sha256": ""},
                    },
                    priv,
                )
            ).encode("utf-8")

            with _UpdateTestServer({}) as srv, patch.object(vaal_manifest_sig, "MANIFEST_PUBLIC_KEY_SPKI_B64", pub):
                srv.routes.update({
                    "/dl/unsigned.json": (200, unsigned_manifest, "application/json"),
                    "/dl/nohash.json": (200, missing_hash_manifest, "application/json"),
                    "/dl/code.tar.gz": (200, payload_bytes, "application/gzip"),
                })

                # Missing manifest asset -> rejected
                rel_no_manifest = ReleaseInfo(
                    version="1.0.4", tag="v1.0.4", name="v1.0.4", notes="", published_at="",
                    assets=(ReleaseAsset("vaalauras-code-win-x64.tar.gz", len(payload_bytes), f"{srv.base_url}/dl/code.tar.gz"),),
                )
                with self.assertRaises(ValueError):
                    plan_delta_update(rel_no_manifest, app_dir=app_dir, platform_name="win32")

                # Unsigned manifest -> rejected
                rel_unsigned = ReleaseInfo(
                    version="1.0.4", tag="v1.0.4", name="v1.0.4", notes="", published_at="",
                    assets=(
                        ReleaseAsset("vaalauras-update-manifest.json", len(unsigned_manifest), f"{srv.base_url}/dl/unsigned.json"),
                        ReleaseAsset("vaalauras-code-win-x64.tar.gz", len(payload_bytes), f"{srv.base_url}/dl/code.tar.gz"),
                    ),
                )
                with self.assertRaises(ValueError):
                    plan_delta_update(rel_unsigned, app_dir=app_dir, platform_name="win32")

                # Signed manifest with empty code hash -> rejected
                rel_no_hash = ReleaseInfo(
                    version="1.0.4", tag="v1.0.4", name="v1.0.4", notes="", published_at="",
                    assets=(
                        ReleaseAsset("vaalauras-update-manifest.json", len(missing_hash_manifest), f"{srv.base_url}/dl/nohash.json"),
                        ReleaseAsset("vaalauras-code-win-x64.tar.gz", len(payload_bytes), f"{srv.base_url}/dl/code.tar.gz"),
                    ),
                )
                with self.assertRaises(ValueError):
                    plan_delta_update(rel_no_hash, app_dir=app_dir, platform_name="win32")

                # download_file_verified rejects missing or mismatched hash
                dest = Path(tmp) / "out.tar.gz"
                with self.assertRaises(ValueError):
                    download_file_verified(f"{srv.base_url}/dl/code.tar.gz", dest, expected_sha256="")
                self.assertFalse(dest.exists())

                with self.assertRaises(ValueError):
                    download_file_verified(f"{srv.base_url}/dl/code.tar.gz", dest, expected_sha256="0" * 64)
                self.assertFalse(dest.exists())

                # stage_delta_update rejects a plan missing code_sha256
                bad_plan = DeltaUpdatePlan(
                    release=rel_no_manifest,
                    code_asset=rel_no_manifest.assets[0],
                    code_sha256="",
                    assets_pak_asset=None,
                    assets_pak_sha256="",
                    need_assets_pak=False,
                    needs_full_installer=False,
                    installer_asset=None,
                    estimated_download_bytes=len(payload_bytes),
                )
                with self.assertRaises(ValueError):
                    stage_delta_update(bad_plan, app_dir=app_dir)

    def test_linux_embedded_verifier_accepts_valid_and_rejects_tampered_manifest(self):
        match = re.search(
            r'python3 - "\$STAGE_DIR/vaalauras-update-manifest\.json".*?<<\'PY\'\n(.*?)\nPY',
            build_linux_installer._LINUX_INSTALLER_SCRIPT,
            re.DOTALL,
        )
        self.assertIsNotNone(match, "Could not locate embedded Linux manifest verifier script")
        verifier_code = match.group(1)

        priv, pub = generate_keypair()
        code_sha = "1" * 64
        pak_sha = "2" * 64
        signed = sign_manifest(
            {
                "version": "1.0.4",
                "deps_fingerprint": DEPS_FINGERPRINT,
                "python_abi": "cp312",
                "code_linux_x64": {"file": "vaalauras-code-linux-x64.tar.gz", "size": 1000, "sha256": code_sha},
                "assets_pak": {"file": "vaalauras-assets.pak", "size": 2000, "sha256": pak_sha},
            },
            priv,
        )

        with tempfile.TemporaryDirectory() as tmp:
            mpath = Path(tmp) / "manifest.json"
            mpath.write_text(json.dumps(signed), encoding="utf-8")

            ok = subprocess.run(
                [sys.executable, "-c", verifier_code, str(mpath), "1.0.4", pub, "https://vaalauras.com/pak"],
                capture_output=True,
                text=True,
            )
            self.assertEqual(ok.returncode, 0, ok.stderr)
            self.assertEqual(ok.stdout.splitlines(), [code_sha, pak_sha, DEPS_FINGERPRINT])

            # Empty pak URL emits an empty middle line without shifting deps_fingerprint
            ok_no_pak = subprocess.run(
                [sys.executable, "-c", verifier_code, str(mpath), "1.0.4", pub, ""],
                capture_output=True,
                text=True,
            )
            self.assertEqual(ok_no_pak.returncode, 0, ok_no_pak.stderr)
            self.assertEqual(ok_no_pak.stdout.splitlines(), [code_sha, pak_sha, DEPS_FINGERPRINT])

            # Tampered code hash fails verification
            tampered = json.loads(json.dumps(signed))
            tampered["code_linux_x64"]["sha256"] = "f" * 64
            mpath.write_text(json.dumps(tampered), encoding="utf-8")
            bad = subprocess.run(
                [sys.executable, "-c", verifier_code, str(mpath), "1.0.4", pub, "https://vaalauras.com/pak"],
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(bad.returncode, 0)

            # Unsigned manifest fails verification
            unsigned = dict(signed)
            unsigned.pop("signature", None)
            mpath.write_text(json.dumps(unsigned), encoding="utf-8")
            bad2 = subprocess.run(
                [sys.executable, "-c", verifier_code, str(mpath), "1.0.4", pub, "https://vaalauras.com/pak"],
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(bad2.returncode, 0)

    def test_blood_progress_bar_clamps_progress_reveals_drips_and_stops_cleanly(self):
        import tkinter as tk
        from vaal_controls import _BloodProgressBar

        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)

        bar = _BloodProgressBar(root, width=380)
        bar.pack()
        root.update_idletasks()

        self.assertEqual(bar.value, 0.0)
        self.assertEqual(bar.itemcget(bar._pct_text, "text"), "0%")
        self.assertTrue(all(bar.itemcget(drop, "state") == "hidden" for _, drop, _ in bar._drips))

        bar.set(42.6)
        self.assertAlmostEqual(bar.value, 42.6)
        self.assertEqual(bar.itemcget(bar._pct_text, "text"), "43%")
        visible_drips = [bar.itemcget(drop, "state") == "normal" for _, drop, _ in bar._drips]
        # Drips at 13% and 31% are revealed while 49%/69%/86% remain hidden.
        self.assertEqual(visible_drips, [True, True, False, False, False])

        bar.set(150.0)
        self.assertEqual(bar.value, 100.0)
        self.assertEqual(bar.itemcget(bar._pct_text, "text"), "100%")
        self.assertTrue(all(bar.itemcget(drop, "state") == "normal" for _, drop, _ in bar._drips))

        bar.set(-10.0)
        self.assertEqual(bar.value, 0.0)
        bar.start()
        self.assertIsNotNone(bar._anim_job)
        bar.stop()
        self.assertIsNone(bar._anim_job)


if __name__ == "__main__":
    unittest.main()
