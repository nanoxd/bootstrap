import os
import shutil
import sys
from pathlib import Path
import subprocess
import tempfile
import unittest

from mise_audit import preferences
from preferences import targets

ROOT = Path(__file__).resolve().parents[1]


class MacDefaultsTests(unittest.TestCase):
    @unittest.skipUnless(sys.platform == "darwin" and shutil.which("mise"), "macOS mise status")
    def test_checked_in_settings_match_native_fallback(self):
        for personal in (False, True):
            with self.subTest(personal=personal):
                settings = targets(personal)
                self.assertIs(settings["com.apple.dock", "autohide", "any"], not personal)
                self.assertEqual(settings["com.apple.dock", "tilesize", "any"], 45.0)
                preferences(settings, personal)

    def test_reject_expansions_and_duplicate_writes(self):
        with tempfile.TemporaryDirectory() as tmp:
            for value in ('"$(date)"', '"{{ exec() }}"', '1\n"key" = 2'):
                with self.subTest(value=value), self.assertRaises(ValueError):
                    (Path(tmp) / "config.macos.toml").write_text(
                        '[bootstrap.settings.macos.defaults."example"]\n"key" = ' + value)
                    targets(False, Path(tmp))

    def test_shell_dispatch_and_failure_recovery(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            # No host commands on PATH. Redirect the absolute plist writer too.
            script = (ROOT / "macOS").read_text().replace("/usr/libexec/PlistBuddy", "plistbuddy")
            (home / "macOS").write_text(script)
            shutil.copy(ROOT / "mise-bootstrap", home)
            shutil.copy(ROOT / "preferences.py", home)
            shutil.copytree(ROOT / "provisioning/packages", home / "provisioning/packages")
            for name in ("osascript", "killall", "defaults", "plistbuddy", "tput", "sysctl",
                         "dirname", "mise", "mktemp", "rm"):
                tool = home / name
                tool.write_text("""#!/bin/sh
case "${0##*/}" in
  mktemp) echo "$HOME/snapshot" ;;
  rm) /bin/rm "$@" ;;
  dirname) echo "$HOME" ;;
  sysctl) echo 12 ;;
  mise) test "$MISE_ENV" = macos,personal || exit 4; echo "$*" >> "$HOME/log"; read result < "$HOME/result"; exit "$result" ;;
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
                    self.assertEqual("-currentHost write com.apple.ImageCapture" in calls,
                                     backend == "native" or code == "1")
                    self.assertEqual("autohide-time-modifier -float 0.4" in calls,
                                     backend == "native" or code == "1")
                    self.assertIn("IDEBuildOperationMaxNumberOfConcurrentCompileTasks -int 12", calls)
                    self.assertIn("IconViewSettings:showItemInfo", calls)
                    self.assertIn("imported preserved", calls)
                    self.assertFalse((home / "snapshot").exists())
