from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

import paths
from analysis import preload_switch_replay as replay
from experiments import qoe
from rl import gamora_policy_server, train_gamora


class ModelPathsTest(unittest.TestCase):
    def test_training_serving_and_replay_share_the_relocated_checkpoint(self):
        expected = paths.SCRIPT_DIR / "rl/models/gamora/policy.pt"
        self.assertTrue(expected.is_file())
        self.assertEqual(paths.DEFAULT_GAMORA_MODEL, expected)
        self.assertEqual(paths.SCRIPT_DIR / qoe.default_gamora_model(), expected)
        with mock.patch.object(sys, "argv", ["train_gamora.py"]):
            self.assertEqual(Path(train_gamora.parse_args().output), expected)
        with mock.patch.object(sys, "argv", ["gamora_policy_server.py"]):
            self.assertEqual(Path(gamora_policy_server.parse_args().model), expected)
        with mock.patch.object(sys, "argv", ["preload_switch_replay.py", "result"]):
            self.assertEqual(replay.parse_args().gamora_model, expected)

    def test_legacy_input_and_log_paths_find_the_same_model(self):
        expected = paths.DEFAULT_GAMORA_MODEL
        for old in ("models/gamora/policy.pt",
                    str(paths.SCRIPT_DIR / "models/gamora/policy.pt")):
            with self.subTest(path=old):
                self.assertEqual(paths.resolve_legacy_model_path(old), expected)
        for old in ("models/gamora/policy.pt",
                    "/old/exp/models/gamora/policy.pt",
                    "/old/script/models/gamora/policy.pt",
                    "/old/script/rl/models/gamora/policy.pt"):
            with self.subTest(log_path=old):
                self.assertEqual(replay.resolve_logged_path(old), expected)

    def test_custom_model_and_output_overrides_remain_explicit(self):
        with tempfile.TemporaryDirectory() as root:
            custom = Path(root, "custom.pt")
            custom.write_bytes(b"user checkpoint")
            self.assertEqual(paths.resolve_legacy_model_path(str(custom)), custom)
        with mock.patch.object(sys, "argv", ["train_gamora.py", "--output", "custom.pt"]):
            self.assertEqual(train_gamora.parse_args().output, "custom.pt")
        with mock.patch.object(sys, "argv", ["gamora_policy_server.py", "--model", "custom.pt"]):
            self.assertEqual(gamora_policy_server.parse_args().model, "custom.pt")

    def test_missing_model_never_resolves_to_the_default_checkpoint(self):
        with tempfile.TemporaryDirectory() as root:
            missing = Path(root, "missing.pt")
            self.assertEqual(paths.resolve_legacy_model_path(str(missing)), missing)
        old = "models/gamora/missing-checkpoint.pt"
        migrated = paths.resolve_legacy_model_path(old)
        self.assertEqual(migrated, paths.MODEL_DIR / "gamora/missing-checkpoint.pt")
        self.assertFalse(migrated.exists())
        self.assertEqual(replay.resolve_logged_path(old), Path(old))


if __name__ == "__main__":
    unittest.main()
