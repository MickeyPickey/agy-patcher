import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


@unittest.skipUnless(os.name == "nt" and shutil.which("powershell.exe"), "Windows PowerShell required")
class WindowsLauncherTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.directory = Path(self.tmp.name)
        shutil.copy(Path(__file__).resolve().parents[1] / "launcher.ps1", self.directory)
        self.fixture = self.directory / "release.py"
        self.fixture.write_text(
            "import sys\nprint('Antigravity Patcher v1.6.1' if '--version' in sys.argv else 'RELEASE SCRIPT')\n",
            encoding="utf-8",
        )

    def launch(self, online):
        # Override the network functions in the parent scope; the launcher inherits them.
        fake_release = "[pscustomobject]@{tag_name='v1.6.1'}" if online else "throw 'offline'"
        command = (
            f"function Invoke-RestMethod {{ {fake_release} }}; "
            "function Invoke-WebRequest { param($Uri,$OutFile,$TimeoutSec,[switch]$UseBasicParsing) "
            "if ($Uri -like '*patcher.py') { Copy-Item -LiteralPath $env:FIXTURE -Destination $OutFile } "
            "else { throw 'no executable fixture' } }; "
            "& $env:LAUNCHER --status"
        )
        env = os.environ.copy()
        env.update(FIXTURE=str(self.fixture), LAUNCHER=str(self.directory / "launcher.ps1"))
        return subprocess.run(
            ["powershell.exe", "-NoProfile", "-Command", command],
            env=env, text=True, capture_output=True, timeout=30,
        )

    def test_downloads_latest_release_script(self):
        result = self.launch(online=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("RELEASE SCRIPT", result.stdout)
        self.assertEqual((self.directory / "patcher.py").read_bytes(), self.fixture.read_bytes())

    def test_offline_uses_cached_script(self):
        shutil.copy(self.fixture, self.directory / "patcher.py")
        result = self.launch(online=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("RELEASE SCRIPT", result.stdout)

    def test_wrong_version_keeps_cached_script(self):
        cached = self.directory / "patcher.py"
        shutil.copy(self.fixture, cached)
        self.fixture.write_text("print('Antigravity Patcher 1.5.2')\n", encoding="utf-8")
        result = self.launch(online=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("RELEASE SCRIPT", result.stdout)
        self.assertIn("1.6.1", cached.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
