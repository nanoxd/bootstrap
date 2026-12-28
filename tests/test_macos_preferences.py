import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from macos_preferences import configuration

ROOT = Path(__file__).resolve().parents[1]


class MacDefaultsTests(unittest.TestCase):
    def test_typed_values_and_native_exceptions(self):
        script = (ROOT / "macOS").read_text()
        server = configuration(script, "server")
        self.assertIn('[bootstrap.settings.macos.defaults."com.apple.dock"]', server)
        self.assertIn('"autohide" = true', server)
        self.assertIn('"autohide" = false', configuration(script, "personal"))
        self.assertIn('"KeyRepeat" = 2\n', server)
        self.assertIn('"ClockFormat" = "h:mm a"', server)
        self.assertIn('"Quit When Finished" = true', server)
        self.assertIn('"BuildSystemScheduleInherentlyParallelCommandsExclusively" = false', server)
        for native in ("disableHotPlug", "autohide-time-modifier", "showItemInfo",
                       "IDEBuildOperationMaxNumberOfConcurrentCompileTasks"):
            self.assertNotIn(native, server)

    def test_reject_expansions_and_duplicate_writes(self):
        for value in ('"$(date)"', '"{{ exec() }}"', 'A\npreference example key -string B'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                configuration("preference example key -string " + value, "server")

    def test_shell_dispatch_and_failure_recovery(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            # No host commands on PATH. Redirect the absolute plist writer too.
            script = (ROOT / "macOS").read_text().replace("/usr/libexec/PlistBuddy", "plistbuddy")
            (home / "macOS").write_text(script)
            # Exercise the macOS dispatch on Linux without any real defaults writes.
            (home / "macos_preferences.py").write_text(
                'import sys\nsys.platform = "darwin"\n' +
                (ROOT / "macos_preferences.py").read_text())
            for name in ("osascript", "killall", "defaults", "plistbuddy", "tput", "sysctl",
                         "dirname", "mise", "mktemp", "rm"):
                tool = home / name
                tool.write_text("""#!/bin/sh
case "${0##*/}" in
  mktemp) echo "$HOME/snapshot" ;;
  rm) /bin/rm "$@" ;;
  dirname) echo "$HOME" ;;
  sysctl) echo 12 ;;
  mise) echo "$*" >> "$HOME/log"; read result < "$HOME/result"; exit "$result" ;;
  defaults|plistbuddy)
    echo "$*" >> "$HOME/log"
    case "$1" in
      export) echo preserved ;;
      import) read marker; echo "imported $marker" >> "$HOME/log" ;;
    esac ;;

esac
""")
                tool.chmod(0o755)
            for backend, code in (("native", "0"), ("mise", "0"), ("mise", "1")):
                with self.subTest(backend=backend, code=code):
                    log = home / "log"
                    log.write_text("")
                    env = dict(PATH=tmp, HOME=tmp, BOOTSTRAP_PROFILE="personal",
                               MACOS_BACKEND=backend)
                    (home / "result").write_text(code + "\n")
                    subprocess.run(["/bin/bash", str(home / "macOS")], env=env, check=True,
                                   capture_output=True, text=True)
                    calls = log.read_text()
                    self.assertEqual("bootstrap macos defaults apply --yes" in calls,
                                     backend == "mise")
                    self.assertEqual("write com.apple.dock autohide -bool false" in calls,
                                     backend == "native" or code == "1")
                    self.assertIn("-currentHost write com.apple.ImageCapture", calls)
                    self.assertIn("autohide-time-modifier -float 0.4", calls)
                    self.assertIn("IDEBuildOperationMaxNumberOfConcurrentCompileTasks -int 12", calls)
                    self.assertIn("IconViewSettings:showItemInfo", calls)
                    self.assertIn("imported preserved", calls)
                    self.assertFalse((home / "snapshot").exists())
