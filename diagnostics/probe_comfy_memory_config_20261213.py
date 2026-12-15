"""Validate shared memory configuration; never launches a server."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
import io
import json

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from ui.tabs.comfy_launcher import configured_vram_reservation  # noqa: E402


class MemoryConfig(unittest.TestCase):
    def config(self, value):
        return patch("builtins.open", return_value=io.StringIO(json.dumps(
            {"comfy_runtime": {"reserve_vram_gb": value}})))

    def test_explicit_reservation_becomes_native_cli_argument(self):
        with self.config(2):
            self.assertEqual(configured_vram_reservation(8), ["--reserve-vram", "2.0"])

    def test_zero_keeps_original_scheduler_default(self):
        with self.config(0):
            self.assertEqual(configured_vram_reservation(8), [])

    def test_invalid_budget_is_not_silently_applied(self):
        for value in (-1, float("inf"), float("nan"), 8, 9):
            with self.config(value), self.assertRaises(ValueError):
                configured_vram_reservation(8)


if __name__ == "__main__":
    unittest.main()
