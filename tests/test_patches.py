import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import patcher


class PatchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.state = patch.object(patcher, "get_state_dir", return_value=self.root / "state")
        self.state.start()
        self.addCleanup(self.state.stop)
        self.target = self.root / "agy"
        self.signature = (b"\x48\x85\xc0\x0f\x84\x11\x22\x33\x44"
                          b"\x80\x78\x08\x00\x0f\x85\x11\x22\x33\x44")
        self.original = b"ineligible https_proxy " + self.signature
        self.target.write_bytes(self.original)

    def test_independent_patches_and_rollback(self):
        self.assertIsNone(patcher.patch_machine(self.target, patcher.AppCategory.CLI).error)
        self.assertIsNone(patcher.patch_file(self.target, region_only=True).error)
        self.assertIsNone(patcher.patch_file(self.target, patch_proxy=True, proxy_only=True).error)
        self.assertIsNone(patcher.patch_machine(self.target, patcher.AppCategory.CLI, True).error)
        self.assertEqual(self.target.read_bytes(), self.original.replace(b"ineligible", b"inexigible").replace(b"https_proxy", b"AGY_U_PROXY"))
        self.assertIsNone(patcher.patch_file(self.target, unpatch=True, region_only=True).error)
        self.assertIsNone(patcher.patch_file(self.target, unpatch=True, proxy_only=True).error)
        self.assertEqual(self.target.read_bytes(), self.original)

    def test_ambiguous_signature_is_not_modified(self):
        self.target.write_bytes(self.signature * 2)
        result = patcher.patch_machine(self.target, patcher.AppCategory.CLI)
        self.assertIsNotNone(result.error)
        self.assertEqual(self.target.read_bytes(), self.signature * 2)

    def test_changed_binary_cannot_be_restored(self):
        self.assertIsNone(patcher.patch_machine(self.target, patcher.AppCategory.CLI).error)
        changed = self.target.read_bytes() + b"updated"
        self.target.write_bytes(changed)
        self.assertIsNotNone(patcher.patch_machine(self.target, patcher.AppCategory.CLI, True).error)
        self.assertEqual(self.target.read_bytes(), changed)

    def test_unknown_binary_is_not_modified(self):
        self.target.write_bytes(b"unknown binary")
        self.assertIsNotNone(patcher.patch_machine(self.target, patcher.AppCategory.CLI).error)
        self.assertEqual(self.target.read_bytes(), b"unknown binary")


if __name__ == "__main__":
    unittest.main()
