import os
import tempfile
import threading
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

    def test_watchdog_respects_manual_revert_until_file_is_replaced(self):
        self.assertIsNone(patcher.patch_file(self.target, region_only=True).error)
        with patcher._target_lock(self.target):
            self.assertIsNone(patcher.patch_file(self.target, unpatch=True, region_only=True).error)
            patcher._record_manual_patch(self.target, revert=True)
            outcomes = []
            watcher = threading.Thread(target=lambda: outcomes.append(
                patcher._watchdog_patch(self.target, {}, False)
            ))
            watcher.start()
            watcher.join(timeout=3)
            self.assertFalse(watcher.is_alive())
            self.assertTrue(outcomes[0].locked)

        self.assertEqual(patcher._watchdog_patch(self.target, {}, False), [])
        self.assertEqual(self.target.read_bytes(), self.original)

        # An installer can swap in a new file without changing size or timestamps.
        original_stat = self.target.stat()
        replacement = self.target.with_name("new-agy")
        replacement.write_bytes(self.original)
        os.utime(replacement, ns=(original_stat.st_atime_ns, original_stat.st_mtime_ns))
        replacement.replace(self.target)
        result, = patcher._watchdog_patch(self.target, {}, False)
        self.assertIsNone(result.error)
        self.assertIn(b"inexigible", self.target.read_bytes())

    def test_manual_apply_clears_watchdog_pause(self):
        with patcher._target_lock(self.target):
            patcher._record_manual_patch(self.target, revert=True)
            patcher._record_manual_patch(self.target, revert=False)
            self.assertFalse(patcher._watchdog_paused_for(self.target))

    def test_watchdog_restores_selected_extension_after_update(self):
        path = self.root / "extension.js"
        original = (b"const existingValidVersion = await verifyBinaryVersion(installPath, exports.MIN_AGY_VERSION, outputChannel);\n"
                    b"const isChannelChanged = manifestFetched && lastInstalledUrl !== releaseBaseUrl;\n"
                    b'outputChannel.appendLine("[INSTALL] Checking Antigravity releases...");\n')
        path.write_bytes(original)
        config = patcher.load_config()
        config["patch_selections"] = {patcher.AppCategory.IDE: {"keep_backend": True}}
        self.assertTrue(patcher.save_config(config))

        class FakeWatcher:
            step = 0

            def __init__(self, _event):
                pass

            def sync_dirs(self, _dirs):
                pass

            def wait(self, _timeout):
                self.step += 1
                if self.step == 1:
                    self_test.assertEqual(patcher._extension_patch(path.read_bytes())[0], "Applied")
                    with patcher._target_lock(path):
                        self_test.assertIsNone(patcher.toggle_extension_patch(path, revert=True).error)
                        patcher._record_manual_patch(path, revert=True)
                    return True
                if self.step == 2:
                    self_test.assertEqual(path.read_bytes(), original)
                    replacement = path.with_suffix(".update")
                    replacement.write_bytes(original + b"// updated build")
                    replacement.replace(path)
                    return True
                self_test.assertEqual(patcher._extension_patch(path.read_bytes())[0], "Applied")
                raise KeyboardInterrupt

            def close(self):
                pass

        self_test = self
        with (patch.object(patcher, "is_windows", return_value=os.name == "nt"),
              patch.object(patcher, "_WindowsDirWatcher", FakeWatcher),
              patch.object(patcher._InotifyWatcher, "create", return_value=None),
              patch.object(patcher, "_StatPollWatcher", lambda **_: FakeWatcher(None)),
              patch.object(patcher, "_get_watch_directories", return_value=[]),
              patch.object(patcher, "_collect_all_watch_targets", return_value=[]),
              patch.object(patcher, "get_current_env_var", return_value=None),
              patch.object(patcher, "find_antigravity_extensions", return_value={
                  patcher.AppCategory.IDE_EXTENSION: path,
              }), patch.object(patcher, "send_notification"), patch.object(patcher.time, "sleep")):
            patcher.run_watch_loop(foreground=False)
        self.assertIsNone(patcher.toggle_extension_patch(path, revert=True).error)
        self.assertEqual(path.read_bytes(), original + b"// updated build")

    def test_watchdog_skips_unselected_or_unsupported_extensions(self):
        extension = self.root / "extension.js"
        extension.write_bytes(b"unknown update")
        with patch.object(patcher, "find_antigravity_extensions", return_value={
            patcher.AppCategory.VSCODE_EXTENSION: extension,
        }) as discover:
            self.assertEqual(patcher._selected_watch_extensions(None, {}), [])
            discover.assert_not_called()
            self.assertEqual(patcher._selected_watch_extensions(
                None, {patcher.AppCategory.VSCODE_EXTENSION: {"keep_backend": True}}), [extension])
        result, = patcher._watchdog_patch(extension, {}, False, extension=True)
        self.assertTrue(result.unsupported)
        self.assertEqual(extension.read_bytes(), b"unknown update")


if __name__ == "__main__":
    unittest.main()
