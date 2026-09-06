from pathlib import Path
import sys
import unittest


EXP_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(EXP_DIR))

from qoe_test import (
    ABR_LOCK_REFERENCE_MODE,
    abr_lock_decision_key,
    build_abr_lock_reference_cli_args,
    build_parallel_abr_lock_waves,
)


class AbrLockTest(unittest.TestCase):
    def test_reference_cli_uses_oracle_chorus(self):
        source = {
            "-a": "100.64.0.1",
            "-c": "B",
            "-O": "16777216",
            "-M": "",
            "-R": "2",
            "-Q": "amphi",
            "-Y": "",
            "-P": "",
            "-X": "",
            "-u": "0.4",
            "-A": "",
            "-z": "old.trace",
        }

        reference = build_abr_lock_reference_cli_args(source)

        self.assertEqual(reference["-Q"], "oracle")
        self.assertEqual(reference["-R"], "2")
        self.assertIn("-M", reference)
        self.assertEqual(reference["-c"], "B")
        self.assertEqual(reference["-O"], "16777216")
        for option in ("-Y", "-P", "-X", "-u", "-A", "-z"):
            self.assertNotIn(option, reference)
        self.assertEqual(source["-Q"], "amphi")

    def test_reference_wave_precedes_all_result_modes(self):
        first = self._spec(
            run_idx=0,
            mode_name="Dashlet",
            decision_key=abr_lock_decision_key(1, "-h3", None),
        )
        second = self._spec(
            run_idx=1,
            mode_name="Amphi",
            decision_key=first["abr_lock_key"],
        )

        group_specs = [first, second]
        waves = build_parallel_abr_lock_waves(
            group_specs, lock_enabled=True
        )

        self.assertEqual(len(waves), 2)
        self.assertEqual(len(waves[0]), 1)
        reference = waves[0][0]
        self.assertEqual(reference["mode_name"], ABR_LOCK_REFERENCE_MODE)
        self.assertTrue(reference["lock_reference"])
        self.assertEqual(reference["cell_down"], "cell-original.down")
        self.assertEqual(reference["wifi_down"], "wifi-original.down")
        self.assertEqual(reference["cli_args"]["-Q"], "oracle")
        self.assertIs(waves[1], group_specs)

    def test_reference_wave_is_deduplicated_per_lock_key(self):
        first = self._spec(0, "Dashlet", "group1-h3")
        same_key = self._spec(1, "Amphi", "group1-h3")
        other_key = self._spec(2, "Amphi", "group1-h3-ccB")

        waves = build_parallel_abr_lock_waves(
            [first, same_key, other_key], lock_enabled=True
        )

        self.assertEqual(
            [spec["abr_lock_key"] for spec in waves[0]],
            ["group1-h3", "group1-h3-ccB"],
        )
        self.assertEqual(waves[1], [first, same_key, other_key])

    @staticmethod
    def _spec(run_idx, mode_name, decision_key):
        return {
            "run_idx": run_idx,
            "pair_group_idx": 1,
            "mode_name": mode_name,
            "result_mode_name": mode_name,
            "cca": None,
            "cli_args": {"-Q": mode_name.lower()},
            "cell_up": "single.up",
            "cell_down": "single.down",
            "wifi_up": "single.up",
            "wifi_down": "single.down",
            "wifi_rtt": 10,
            "lte_rtt": 10,
            "wifi_loss": 0.0,
            "lte_loss": 0.0,
            "log_tag": "-wifi-h3",
            "abr_lock_key": decision_key,
            "abr_lock_tag": "-h3",
            "abr_lock_cell_up": "cell-original.up",
            "abr_lock_cell_down": "cell-original.down",
            "abr_lock_wifi_up": "wifi-original.up",
            "abr_lock_wifi_down": "wifi-original.down",
            "abr_lock_wifi_rtt": 20,
            "abr_lock_lte_rtt": 30,
            "abr_lock_wifi_loss": 0.01,
            "abr_lock_lte_loss": 0.02,
            "amphi_prob_val": 0.2,
        }


if __name__ == "__main__":
    unittest.main()
