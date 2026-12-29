"""Exercise the standalone curl entry point without host installers or Git."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

INSTALL = (Path(__file__).resolve().parents[1] / "install").read_text()


class InstallTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.home = Path(scratch.name).resolve()
        self.tool("uname", 'echo "${PLATFORM:-Darwin}"')
        self.tool("mise", '''
test "$PWD" = / && test "$MISE_CONFIG_DIR" = /dev/null || exit 8
test -z "$MISE_GLOBAL_CONFIG_FILE$MISE_ENV" || exit 9
echo "$*" >> "$HOME/log"
case "$*" in
  "bootstrap macos command-line-tools apply --help") test ! -e "$HOME/old" ;;
  "bootstrap macos command-line-tools apply --yes")
    test "$MISE_STATE_DIR" = "$HOME/.local/state/bootstrap/mise-clt" || exit 12
    test ! -e "$HOME/fail" || exit 13
    : > "$HOME/installed" ;;
  "bootstrap macos command-line-tools status --missing") test -f "$HOME/installed" && test ! -e "$HOME/missing" ;;
  *) exit 10 ;;
esac''')
        self.tool("xcode-select", '''
case "$1" in
  -p) test -f "$HOME/installed" ;;
  --install) echo dialog >> "$HOME/log"; : > "$HOME/installed" ;;
  *) exit 11 ;;
esac''')
        self.tool("git", 'echo git >> "$HOME/log"; /bin/mkdir -p "$BOOTSTRAP_DIR/.git"')
        self.tool("make", 'echo "make $*" >> "$HOME/log"')
        self.tool("pacman", 'test "$*" = "-Q omarchy"')
        self.tool("sleep", "exit 12")
        for name in ("mkdir", "dirname"):
            (self.home / name).symlink_to("/bin/mkdir" if name == "mkdir" else "/usr/bin/dirname")
        self.log = self.home / "log"

    def tool(self, name, script):
        target = self.home / name
        target.write_text("#!/bin/sh\nset -e\n" + script + "\n")
        target.chmod(0o755)

    def invoke(self, **env):
        self.log.write_text("")
        result = subprocess.run(["/bin/bash", "-c", INSTALL], cwd=self.home,
                                env=dict(HOME=str(self.home), PATH=str(self.home),
                                         BOOTSTRAP_DIR=str(self.home / "repo"),
                                         MISE_ENV="unrelated", MISE_GLOBAL_CONFIG_FILE="/unexpected", **env),
                                capture_output=True, text=True, timeout=5)
        return result.returncode, self.log.read_text().splitlines()

    def test_headless_first_and_repeat_verify_before_git(self):
        status = "bootstrap macos command-line-tools status --missing"
        apply = "bootstrap macos command-line-tools apply --yes"
        code, calls = self.invoke(SSH_CONNECTION="remote")
        self.assertEqual(code, 0)
        self.assertEqual(calls[-5:], [status, apply, status, "git", "make install"])
        code, calls = self.invoke(SSH_CONNECTION="remote")
        self.assertEqual(code, 0)
        self.assertEqual(calls[-3:], [status, "git", "make install"])
        self.assertNotIn(apply, calls)

    def test_failed_apply_or_failed_readback_stops_before_git(self):
        for marker in ("fail", "missing"):
            (self.home / marker).touch()
            code, calls = self.invoke()
            self.assertNotEqual(code, 0)
            self.assertNotIn("git", calls)
            self.assertNotIn("dialog", calls)
            (self.home / marker).unlink()

    def test_older_mise_never_waits_for_a_dialog_over_ssh(self):
        (self.home / "old").touch()
        code, calls = self.invoke(SSH_CONNECTION="remote")
        self.assertNotEqual(code, 0)
        self.assertNotIn("dialog", calls)
        self.assertNotIn("git", calls)
        self.assertEqual(self.invoke()[1][-3:], ["dialog", "git", "make install"])

    def test_native_recovery_and_linux_bypass_mise(self):
        self.assertEqual(self.invoke(BOOTSTRAP_BACKEND="native"), (0, ["dialog", "git", "make install"]))
        self.assertEqual(self.invoke(BOOTSTRAP_BACKEND="native"), (0, ["git", "make install"]))
        self.assertEqual(self.invoke(PLATFORM="Linux"), (0, ["git", "make install"]))
