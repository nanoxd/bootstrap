import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import mise_audit

ROOT = Path(__file__).resolve().parents[1]


class MiseAuditTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.tool = self.home / "mise"
        self.env = dict(PATH=str(self.home), HOME=str(self.home),
                        MISE_ENV="unrelated", MISE_GLOBAL_CONFIG_FILE="/unrelated")

    def response(self, command, data):
        self.tool.write_text(f"""#!/bin/sh
if [ "$1" = --version ]; then echo 2026.12.15; exit; fi
test "$*" = "bootstrap {command + " " if command else ""}status --json" || exit 10
test "$MISE_OFFLINE" = 1 && test -z "$MISE_GLOBAL_CONFIG_FILE" || exit 11
if test "$2" = macos; then
  test "$PWD" = / && test -f "$MISE_CONFIG_DIR/config.macos.toml" || exit 13
  case "$MISE_ENV" in
    macos) ;;
    macos,personal) test -f "$MISE_CONFIG_DIR/config.personal.toml" || exit 13 ;;
    *) exit 13 ;;
  esac
else
  test -z "$MISE_ENV" && test "$MISE_CONFIG_DIR" = "$PWD" && test -f config.toml || exit 12
fi
echo '{json.dumps(data)}'
""")
        self.tool.chmod(0o755)

    def pacman(self, packages):
        self.response("", {"packages": {"pacman": {"available": True, "packages": packages}}})
        return subprocess.run(["/usr/bin/python3", "-B", str(ROOT / "mise_audit.py"), "git", "uv"],
                              env=self.env, text=True, capture_output=True)

    def test_linux_missing_package_is_a_failed_prerequisite(self):
        result = self.pacman([{"package": "uv", "state": "missing"},
                              {"package": "git", "state": "installed"}])
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Missing packages: uv", result.stderr)
        self.assertNotIn("unavailable", result.stderr)

    def test_incomplete_inventory_does_not_claim_absence(self):
        git = {"package": "git", "state": "installed"}
        for rows in ([git], [git, git], [git, {"package": "uv", "state": "unknown"}]):
            with self.subTest(rows=rows):
                result = self.pacman(rows)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("unavailable", result.stderr)
                self.assertNotIn("Missing packages", result.stderr)

    def test_preference_drift_includes_profile_and_unset_value(self):
        settings = {("com.apple.dock", "autohide", "any"): False, ("NSGlobalDomain", "KeyRepeat", "any"): 2}
        rows = [dict(scope="user", host="any", domain="NSGlobalDomain", key="KeyRepeat",
                     value=2, state="unset", current=""),
                dict(scope="user", host="any", domain="com.apple.dock", key="autohide",
                     value=False, state="differs", current="true")]
        self.response("macos defaults", {"macos_defaults": {"available": True, "entries": rows}})
        with patch.dict(os.environ, self.env, clear=True):
            self.assertCountEqual(mise_audit.preferences(settings, True), [
                "  com.apple.dock autohide: true (expected false)",
                "  NSGlobalDomain KeyRepeat: unset (expected 2)"])
            with self.assertRaisesRegex(ValueError, "unexpected target"):
                mise_audit.preferences({**settings, ("com.apple.dock", "autohide", "any"): True}, False)
            with self.assertRaisesRegex(ValueError, "missing"):
                mise_audit.preferences({**settings, ("test", "extra", "any"): 1}, True)

    def test_old_mise_cannot_report_install_readiness(self):
        self.tool.write_text('#!/bin/sh\ntest "$*" = --version || exit 1\necho 2026.12.14\n')
        self.tool.chmod(0o755)
        with patch.dict(os.environ, self.env, clear=True):
            with self.assertRaisesRegex(ValueError, "2026.12.15.*found 2026.12.14"):
                mise_audit.installed("brew", {"git"})
