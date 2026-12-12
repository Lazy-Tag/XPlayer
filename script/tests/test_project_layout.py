import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from experiments import config


class ProjectLayoutTest(unittest.TestCase):
    def test_playback_binaries(self):
        for binary in (config.player_binary(), config.player_binary("debug"),
                       config.server_binary()):
            with self.subTest(binary=binary):
                self.assertTrue(binary.is_file() and os.access(binary, os.X_OK),
                                f"Missing executable {binary}. Run ./script/tests/validate.sh build")

    def test_missing_xquic_fails_before_dependency_discovery(self):
        with tempfile.TemporaryDirectory() as root:
            result = subprocess.run(
                ["cmake", "-S", str(config.PROJECT_ROOT), "-B", root,
                 f"-DXPLAYER_XQUIC_DIR={root}/missing"],
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("XQUIC submodule missing", result.stdout)
        self.assertIn("README.md", result.stdout)

    def test_missing_nested_boringssl_has_initialization_hint(self):
        with tempfile.TemporaryDirectory() as root:
            xquic = Path(root, "xquic")
            xquic.mkdir()
            (xquic / "CMakeLists.txt").write_text("")
            result = subprocess.run(
                ["cmake", "-S", str(config.PROJECT_ROOT), "-B", root,
                 f"-DXPLAYER_XQUIC_DIR={xquic}",
                 "-DSSL_TYPE=boringssl", f"-DSSL_PATH={root}/missing"],
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("BoringSSL source missing", result.stdout)
        self.assertIn("docs/development.md", result.stdout)
