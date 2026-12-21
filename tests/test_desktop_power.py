import os
from pathlib import Path
import subprocess
import tempfile
import unittest


class DesktopPowerTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        self.tool("pmset", '''echo read >> calls
echo "AC Power:"
if test -f writes; then
    echo " sleep 0
 displaysleep 10
 autorestart 1
 womp 1"
else
    echo " sleep 1
 displaysleep 5
 autorestart 0
 womp 0"
fi
echo "UPS Power:
 sleep 2"''')
        self.tool("sudo", 'echo "$*" >> writes')

    def tool(self, name, body):
        path = self.root / name
        path.write_text("#!/bin/sh\n" + body + "\n")
        path.chmod(0o755)

    def install(self, model):
        self.tool("system_profiler", """echo '{"SPHardwareDataType":[{"machine_name":"%s"}]}'""" % model)
        script = Path(__file__).resolve().parents[1] / "desktop_power.py"
        return subprocess.run(["/usr/bin/python3", "-B", str(script), "install"],
                              cwd=self.root, env=dict(os.environ, PATH=str(self.root)),
                              capture_output=True, text=True)

    def test_only_desktops_touch_power_settings(self):
        for model in ("MacBook Pro", "MacBook Air", "MacBook", "Unknown Mac"):
            result = self.install(model)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse((self.root / "calls").exists())
            self.assertFalse((self.root / "writes").exists())

    def test_only_ac_changes_and_second_run_needs_no_sudo(self):
        for _ in range(2):
            result = self.install("Mac Studio")
            self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.root / "writes").read_text().splitlines(),
                         ["/usr/bin/pmset -c sleep 0 displaysleep 10 autorestart 1 womp 1"])

    def test_successful_command_with_unchanged_settings_fails(self):
        self.tool("sudo", "exit 0")
        result = self.install("iMac")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("did not persist", result.stderr)
