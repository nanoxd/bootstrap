from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class BackendTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        for name in ("Makefile", "omarchy"):
            shutil.copy(ROOT / name, self.home)
        self.env = dict(HOME=tmp.name, PATH=tmp.name, OS_NAME="Darwin",
                        CPU="arm64")
        self.tool("uname", 'if [ "$1" = -s ]; then echo "$OS_NAME"; else echo "$CPU"; fi')
        self.tool("brew", '''echo "brew $*" >> calls
if [ "$*" = "install mise" ]; then
  /bin/cp "$HOME/provider" "$HOME/mise"
fi''')
        self.tool("provider", 'echo "mise $*" >> calls')
        self.tool("macOS", 'echo "preferences $MACOS_BACKEND" >> calls')
        (self.home / "audit").write_text('import os; print("audit", os.environ["AUDIT_BACKEND"])')
        for script in ("cli_installs.py", "python_runtime.py"):
            (self.home / script).write_text("")
        (self.home / "mise_packages.py").write_text(
            'import subprocess, sys\nsubprocess.run(["mise", sys.argv[1]], check=True)\n')

    def tool(self, name, body):
        path = self.home / name
        path.write_text("#!/bin/sh\nset -e\n" + body + "\n")
        path.chmod(0o755)

    def make(self, *args, **env):
        log = self.home / "calls"
        log.write_text("")
        result = subprocess.run(["/usr/bin/make", "-s", *args], env=dict(self.env, **env),
                                cwd=self.home, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return log.read_text().splitlines(), result.stdout

    def test_first_and_repeat_mac_install(self):
        calls, output = self.make("brew", "macOS", "audit")
        self.assertEqual(calls, ["brew install mise", "mise install", "preferences mise"])
        self.assertIn("audit mise", output)
        self.assertEqual(self.make("brew")[0], ["mise install"])

    def test_native_recovery_and_intel(self):
        for env in (dict(BOOTSTRAP_BACKEND="native"), dict(CPU="x86_64")):
            calls, output = self.make("brew", "macOS", "audit", **env)
            self.assertEqual(calls, ["brew bundle --verbose --file=./Brewfile", "preferences native"])
            self.assertIn("audit native", output)

    def test_per_stage_override(self):
        calls, output = self.make("brew", "macOS", "audit", PACKAGE_BACKEND="native")
        self.assertEqual(calls, ["brew bundle --verbose --file=./Brewfile", "preferences mise"])
        self.assertIn("audit mise", output)

    def test_omarchy_stages_missing_mise_before_packages(self):
        # Only expose test executables, even on hosts with /usr/bin/mise.
        self.tool("dirname", "echo .")
        self.tool("pacman", 'test "$*" = "-Q omarchy"')
        self.tool("sudo", '''echo "$*" >> calls
/bin/cp "$HOME/provider" "$HOME/mise"''')
        self.tool("systemctl", "exit 0")
        self.tool("make", "exit 0")
        for name in ("skl", "gh", "omabox", "t3"):
            self.tool(name, "exit 0")
        for expected in (["pacman -S --needed mise-bin", "mise install"], ["mise install"]):
            log = self.home / "calls"
            log.write_text("")
            subprocess.run(["/bin/bash", "omarchy", "install"], cwd=self.home, check=True,
                           env=dict(self.env, PATH=str(self.home)))
            self.assertEqual(log.read_text().splitlines()[:len(expected)], expected)
