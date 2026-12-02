"""Unit tests for Python-packed asset generation and lazy chunk loading."""

import io
import json
from pathlib import Path
import py_compile
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from PIL import Image

import build_exe
import build_installer
import build_linux_installer
import vaal_assets
from vaal_config import _resolve_app_dir
from vaal_debuff_detection import load_debuff_icons
from vaal_skills import _SkillCatalog
from vaal_sound_alerts import SoundPlayer, sound_presets


def _png_bytes(color=(180, 60, 40, 255), size=(32, 32)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGBA", size, color).save(buf, format="PNG")
    return buf.getvalue()


class PackedAssetsTests(unittest.TestCase):
    def tearDown(self):
        for name in list(sys.modules):
            if name == "_vaalauras_assets" or name.startswith("_vaalauras_assets."):
                sys.modules.pop(name, None)
        vaal_assets._reset_pack_state_for_tests()

    def test_generate_and_load_sharded_python_asset_package(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            pkg_parent = Path(tmp) / "gen"
            pkg_dir = pkg_parent / "_vaalauras_assets"

            (root / "vaal_skill_icons").mkdir(parents=True)
            (root / "vaal_player_debuff_icons").mkdir(parents=True)
            (root / "vaal_sounds").mkdir(parents=True)
            (root / "abilities.txt").write_text("Freezing Mark\nFrost Wall\n", encoding="utf-8")
            (root / "player_debuffs.txt").write_text("Chilled\n", encoding="utf-8")
            (root / "vaalauras_logo.png").write_bytes(_png_bytes((220, 40, 40, 255), (24, 24)))
            (root / "vaal_skill_icons" / "freezing_mark.png").write_bytes(_png_bytes((40, 140, 220, 255), (32, 32)))
            (root / "vaal_skill_icons" / "frost_wall.png").write_bytes(_png_bytes((120, 190, 255, 255), (32, 32)))
            (root / "vaal_player_debuff_icons" / "Chilled.png").write_bytes(_png_bytes((90, 160, 230, 255), (48, 48)))
            (root / "vaal_sounds" / "Chime.ogg").write_bytes(b"OggSfake-ogg-payload")

            # Force small chunk size so multiple sharded Python modules are created.
            count, chunks, total_bytes = build_exe.generate_asset_package(
                root, pkg_dir, chunk_target_bytes=200
            )
            self.assertEqual(count, 7)
            self.assertGreaterEqual(chunks, 4)
            self.assertGreater(total_bytes, 0)

            sys.path.insert(0, str(pkg_parent))
            try:
                vaal_assets._reset_pack_state_for_tests()
                self.assertTrue(vaal_assets.has_packed_assets())
                self.assertEqual(
                    vaal_assets.list_packed_dir("vaal_skill_icons"),
                    ("freezing_mark.png", "frost_wall.png"),
                )

                # Resolution falls back to asset:// when disk root does not contain the file.
                empty_disk = Path(tmp) / "empty_disk"
                empty_disk.mkdir()
                logo_ref = vaal_assets.resolve_asset("vaalauras_logo.png", empty_disk)
                self.assertEqual(logo_ref, "asset://vaalauras_logo.png")
                with vaal_assets.open_asset_image(logo_ref) as img:
                    self.assertEqual(img.size, (24, 24))

                # User disk overrides take precedence over packed Python assets.
                override_logo = empty_disk / "vaalauras_logo.png"
                override_logo.write_bytes(_png_bytes((10, 250, 10, 255), (16, 16)))
                self.assertEqual(vaal_assets.resolve_asset("vaalauras_logo.png", empty_disk), str(override_logo))

                # _SkillCatalog loads abilities + icons + templates straight from asset:// URIs.
                catalog = _SkillCatalog("asset://abilities.txt", ("asset://vaal_skill_icons",))
                self.assertEqual(sorted(catalog.bundled.keys()), ["freezing mark", "frost wall"])
                catalog._load_templates()
                self.assertEqual(len(catalog._template_names), 2)
                # Bulk scan clears the bounded chunk cache afterward so icon bytes do not linger in RAM.
                self.assertEqual(len(vaal_assets._CHUNK_CACHE), 0)

                # Debuff icon loader works directly on asset:// directory + list.
                load_debuff_icons.cache_clear()
                entries, aliases = load_debuff_icons("asset://vaal_player_debuff_icons", "asset://player_debuffs.txt")
                self.assertEqual(len(entries), 1)
                self.assertEqual(entries[0][0], "Chilled")
                self.assertEqual(entries[0][1], "asset://vaal_player_debuff_icons/Chilled.png")
                self.assertEqual(aliases["Chilled"], "Chilled")
                load_debuff_icons.cache_clear()

                # Sound presets resolve from packed assets and load through BytesIO.
                presets = sound_presets(empty_disk)
                self.assertEqual(presets["Chime.ogg"], "asset://vaal_sounds/Chime.ogg")
                player = SoundPlayer()
                loaded_inputs = []

                class _FakeMixer:
                    def Sound(self, *, file):
                        loaded_inputs.append(file.read())
                        return "fake-clip"

                player._mixer = _FakeMixer()
                clip = player.load(presets["Chime.ogg"])
                self.assertEqual(clip, "fake-clip")
                self.assertEqual(loaded_inputs, [b"OggSfake-ogg-payload"])

                # Chunk LRU stays bounded and does not pin chunk modules in sys.modules.
                loaded_chunk_mods = [m for m in sys.modules if m.startswith("_vaalauras_assets.")]
                self.assertEqual(loaded_chunk_mods, [])
                self.assertLessEqual(len(vaal_assets._CHUNK_CACHE), vaal_assets._CHUNK_CACHE_MAX)
            finally:
                if str(pkg_parent) in sys.path:
                    sys.path.remove(str(pkg_parent))

    def test_resolve_app_dir_handles_compiled_pyz_archive(self):
        with tempfile.TemporaryDirectory() as tmp:
            app_dir = Path(tmp) / "app"
            app_dir.mkdir()
            pyz = app_dir / "vaalauras.pyz"
            pyz.write_bytes(b"PK\x05\x06" + b"\x00" * 18)

            self.assertEqual(_resolve_app_dir(str(pyz / "vaal_config.pyc")), str(app_dir))
            self.assertEqual(_resolve_app_dir(str(app_dir / "vaal_config.py")), str(app_dir))

    def test_vaalpak1_binary_archive_and_native_installer_strict_whitelists(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repo"
            (root / "vaal_skill_icons").mkdir(parents=True)
            (root / "abilities.txt").write_text("Spark\n", encoding="utf-8", newline="\n")
            (root / "vaalauras_logo.png").write_bytes(_png_bytes((220, 40, 40, 255), (24, 24)))
            (root / "vaal_skill_icons" / "spark.png").write_bytes(_png_bytes((40, 140, 220, 255), (32, 32)))

            # Build VAALPAK1 binary archive and verify direct reads via vaal_assets.
            pak_path = Path(tmp) / "vaalauras.pak"
            entries = [
                ("abilities.txt", root / "abilities.txt"),
                ("vaalauras_logo.png", root / "vaalauras_logo.png"),
                ("vaal_skill_icons/spark.png", root / "vaal_skill_icons" / "spark.png"),
            ]
            count, raw_bytes, pak_sha = vaal_assets.build_asset_pak(entries, pak_path)
            self.assertEqual(count, 3)
            self.assertGreater(raw_bytes, 0)
            self.assertEqual(len(pak_sha), 64)
            self.assertEqual(pak_path.read_bytes()[:8], vaal_assets.PAK_MAGIC)

            with patch.dict("os.environ", {"VAALAURAS_ASSET_PAK": str(pak_path)}):
                try:
                    vaal_assets._reset_pack_state_for_tests()
                    self.assertTrue(vaal_assets.has_packed_assets())
                    self.assertEqual(vaal_assets.read_asset_text("asset://abilities.txt").splitlines(), ["Spark"])
                    with vaal_assets.open_asset_image("asset://vaalauras_logo.png") as img:
                        self.assertEqual(img.size, (24, 24))
                    self.assertEqual(vaal_assets.list_packed_dir("vaal_skill_icons"), ("spark.png",))
                finally:
                    vaal_assets._reset_pack_state_for_tests()

            # Verify Windows native installer tar strict whitelist (no .py, .pyc, README.md, or stray files).
            win_native = Path(tmp) / "win_native"
            win_native.mkdir()
            (win_native / "vaal_bars.cp312-win_amd64.pyd").write_bytes(b"MZ-fake-pyd")
            (win_native / "vaal_helper.cp312-win_amd64.pyd").write_bytes(b"MZ-fake-pyd2")
            (win_native / "README.md").write_text("forbidden", encoding="utf-8")
            (win_native / "vaal_bars.py").write_text("forbidden", encoding="utf-8")
            (win_native / "vaal_bars.pyc").write_bytes(b"forbidden")
            manifest = Path(tmp) / "vaalauras-update-manifest.json"
            manifest.write_text(json.dumps({"version": "1.0.2", "assets_pak": {"sha256": pak_sha}}), encoding="utf-8")

            out_tar = Path(tmp) / "vaalauras-app.tar"
            tar_count, _ = build_installer._pack_native_win_tar(win_native, pak_path, manifest, out_tar)
            self.assertEqual(tar_count, 4)
            with tarfile.open(out_tar, "r") as tf:
                names = sorted(tf.getnames())
            self.assertEqual(
                names,
                [
                    "vaal_bars.cp312-win_amd64.pyd",
                    "vaal_helper.cp312-win_amd64.pyd",
                    "vaalauras-update-manifest.json",
                    "vaalauras.pak",
                ],
            )

            # Verify Linux single-file installer bundles only native .so + pak + manifest + icon, LF-only header.
            lin_native = Path(tmp) / "lin_native"
            lin_native.mkdir()
            (lin_native / "vaal_bars.cpython-312-x86_64-linux-gnu.so").write_bytes(b"\x7fELF-fake-so")
            (lin_native / "README.md").write_text("forbidden", encoding="utf-8")
            (lin_native / "vaal_bars.py").write_text("forbidden", encoding="utf-8")
            out_sh = Path(tmp) / "VaalAurasSetup-linux-x86_64.sh"
            build_linux_installer.build_linux_installer(
                native_dir=lin_native,
                pak_path=pak_path,
                manifest_path=manifest,
                output_path=out_sh,
                skip_native=True,
            )
            raw_sh = out_sh.read_bytes()
            marker = (build_linux_installer._PAYLOAD_MARKER + "\n").encode("utf-8")
            idx = raw_sh.index(marker)
            header_text = raw_sh[:idx].decode("utf-8")
            self.assertNotIn("\r\n", header_text)
            license_text = (build_linux_installer.ROOT / "LICENSE").read_text(encoding="utf-8")
            notices = (build_linux_installer.ROOT / "THIRD_PARTY_NOTICES").read_text(encoding="utf-8")
            self.assertNotRegex(header_text.replace(license_text, "", 1).replace(notices, "", 1), r"\bAI\b")
            self.assertIn(
                f'cat > "$INSTALL_DIR/LICENSE" <<\'VAALAURAS_LICENSE_EOF\'\n{license_text}VAALAURAS_LICENSE_EOF\n',
                header_text,
            )
            self.assertIn(
                f'cat > "$INSTALL_DIR/THIRD_PARTY_NOTICES" <<\'VAALAURAS_NOTICES_EOF\'\n{notices}VAALAURAS_NOTICES_EOF\n',
                header_text,
            )
            payload_bytes = raw_sh[idx + len(marker):]
            with tarfile.open(fileobj=io.BytesIO(payload_bytes), mode="r:gz") as tf:
                lin_names = sorted(tf.getnames())
            self.assertIn("vaal_bars.cpython-312-x86_64-linux-gnu.so", lin_names)
            self.assertIn("vaalauras.pak", lin_names)
            self.assertIn("vaalauras-update-manifest.json", lin_names)
            self.assertNotIn("LICENSE", lin_names)
            self.assertNotIn("THIRD_PARTY_NOTICES", lin_names)
            self.assertFalse(any(n.endswith((".py", ".pyc")) or "AGENTS" in n for n in lin_names))


if __name__ == "__main__":
    unittest.main()
