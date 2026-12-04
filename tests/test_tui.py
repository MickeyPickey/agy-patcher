import io
import json
import os
import re
import tempfile
import unittest
from contextlib import ExitStack, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import patcher


class InlineMenuTests(unittest.TestCase):
    def test_expansion_selection_and_apply_stay_on_main_screen(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "agy.exe"
            target.write_bytes(b"ineligible https_proxy")
            keys = iter(["DOWN"] * 4 + [
                "RIGHT", "ENTER", "U", "", "DOWN", "DOWN", "ENTER", "SPACE", "ENTER",
                "DOWN", "DOWN", "SPACE", "ENTER", "LEFT", "ENTER",
                "RIGHT", "DOWN", "DOWN", "ENTER", "LEFT", "ENTER", "VERIFY_SELECTION", "U",
                "DOWN", "DOWN", "RIGHT", "DOWN", "ENTER", "LEFT", "ENTER", "ENTER",
                "R", "DOWN", "r", "QUIT",
            ])

            scan_finished = False
            machine_applied = False

            class Reader:
                def read_key(self, timeout=None):
                    nonlocal scan_finished
                    key = next(keys)
                    if key == "VERIFY_SELECTION":
                        self_test.assertFalse(machine_applied)
                        self_test.assertEqual(target.read_bytes(), b"inexigible AGY_U_PROXY")
                        return next(keys)
                    if not key:
                        self_test.assertIsNotNone(timeout)
                        self_test.assertEqual(target.read_bytes(), b"ineligible https_proxy")
                        scan_finished = True
                    return key

            self_test = self

            class ScanProcess:
                returncode = 0

                def poll(self):
                    return 0 if scan_finished else None

                def communicate(self):
                    return "Available\n", None

            vscode_extension = target.with_name("vscode-extension.js")
            vscode_extension.write_bytes(
                b"const existingValidVersion = await verifyBinaryVersion(installPath, exports.MIN_AGY_VERSION, outputChannel);\n"
                b"const isChannelChanged = manifestFetched && lastInstalledUrl !== releaseBaseUrl;\n"
                b'outputChannel.appendLine("[INSTALL] Checking Antigravity releases...");\n'
            )
            target.with_name("extension.js").write_bytes(b"unsupported")

            def patch_machine(path, category, *, revert):
                nonlocal machine_applied
                machine_applied = not revert
                return patcher.PatchResult(path)

            class State:
                def __init__(self, *args, **kwargs):
                    self.ag_env = "http://127.0.0.1:10808"
                    self.https_env = None
                    self.node_tls_env = None
                    self.auto_patch = False
                    self.notifications = True
                    self.watcher_pid = None
                    self.apps = {cat: {"target": None, "status": None} for cat in patcher.ALL_CATEGORIES}
                    self.apps[patcher.AppCategory.IDE] = {
                        "target": target,
                        "status": {"region": "Blocked", "proxy": "Disabled"},
                    }
                    self.apps[patcher.AppCategory.IDE_EXTENSION] = {
                        "target": target.with_name("extension.js"),
                        "extension_status": "Unsupported build",
                    }

                def refresh(self, **kwargs):
                    self.apps[patcher.AppCategory.VSCODE_EXTENSION] = {
                        "target": vscode_extension,
                        "extension_status": patcher._extension_patch(vscode_extension.read_bytes())[0],
                    }

            output = io.StringIO()
            with ExitStack() as stack:
                stack.enter_context(patch.object(patcher, "get_state_dir", return_value=Path(directory) / "state"))
                stack.enter_context(patch.object(patcher, "AppState", State))
                stack.enter_context(patch.object(patcher, "KeyReader", Reader))
                stack.enter_context(patch.object(patcher, "is_windows", return_value=True))
                stack.enter_context(patch.object(patcher, "enter_alternate_screen"))
                stack.enter_context(patch.object(patcher, "leave_alternate_screen"))
                stack.enter_context(patch.object(patcher, "move_cursor_home"))
                stack.enter_context(patch.object(patcher.subprocess, "Popen", return_value=ScanProcess()))
                stack.enter_context(patch.object(patcher.shutil, "get_terminal_size", return_value=os.terminal_size((50, 12))))
                stack.enter_context(patch.object(patcher, "machine_patch_status",
                                                 side_effect=lambda *_: "Applied" if machine_applied else "Available"))
                machine = stack.enter_context(patch.object(patcher, "patch_machine", side_effect=patch_machine))
                extension = stack.enter_context(patch.object(patcher, "toggle_extension_patch", wraps=patcher.toggle_extension_patch))
                stack.enter_context(redirect_stdout(output))
                patcher.run_interactive_tui()

            config = json.loads((Path(directory) / "state" / "config.json").read_text(encoding="utf-8"))
            self.assertFalse(config["patch_selections"][patcher.AppCategory.IDE]["machine"])
            self.assertTrue(config["patch_selections"][patcher.AppCategory.VSCODE_EXTENSION]["keep_backend"])
            self.assertNotIn("keep_backend", config["patch_selections"][patcher.AppCategory.IDE])
            raw_output = output.getvalue()
            self.assertIn(f"{patcher.Colors.GREEN}✓ Machine\x1b[39m", raw_output)
            self.assertIn(f"{patcher.Colors.GREEN}Applied\x1b[39m", raw_output)
            output = re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", raw_output)
            self.assertIn("APPLICATIONS", output)
            self.assertIn("Checking…", output)
            self.assertIn("Actions paused", output)
            self.assertIn("✓ Machine", output)
            self.assertIn("[x] Machine-code patch", output)
            self.assertIn("Enter/Space Toggle", output)
            self.assertNotIn("ACTIONS", output)
            self.assertNotIn("[ Refresh status ]", output)
            self.assertIn("R Refresh  Q Quit", output)
            self.assertEqual(output.splitlines().count("Refreshing status..."), 2)
            paths = [str(target), str(target.with_name("extension.js"))]
            wrapped = "".join(f"    {path[i:i + 45]}\n" for path in paths for i in range(0, len(path), 45))
            self.assertRegex(output, re.escape(wrapped) + r"(?:› +| +)\[x\] Region patch")
            self.assertIn("Keep backend", output)
            self.assertIn("Unsupported build", output)
            self.assertNotIn("▸ Antigravity IDE extension", output)
            self.assertIn("VS Code extension", output)
            self.assertIn("Enter Apply/Revert", output)
            self.assertIn("Selected patches applied.", output)
            self.assertIn("All patches reverted.", output)
            self.assertNotIn("Apply selected", output)
            self.assertNotIn("Antigravity Patcher - Antigravity IDE", output)
            self.assertTrue(all(len(line) < 50 for line in output.splitlines()))
            self.assertNotIn("Machine-code patch", output.rsplit("Antigravity Patcher", 1)[-1])
            self.assertEqual([call.kwargs["revert"] for call in machine.call_args_list], [False, True])
            self.assertEqual([call.args for call in extension.call_args_list], [(vscode_extension,)] * 2)
            self.assertEqual([call.kwargs["revert"] for call in extension.call_args_list], [False, True])
            self.assertEqual(target.read_bytes(), b"ineligible https_proxy")


if __name__ == "__main__":
    unittest.main()
