import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import mise_tools as runtime


class BunTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.data = self.home / ".local/share/mise"
        self.local = self.home / ".local/bin"
        self.local.mkdir(parents=True)
        self.calls = self.home / "calls"
        mise = self.home / "mise"
        mise.write_text('''#!/bin/sh
set -e
echo "$*" >> "$HOME/calls"
case "$1" in
  ls) printf '{"bun":%s}' "$(cat selection)" ;;
  which)
    test "$MISE_OFFLINE" = 1
    echo "$PWD/.local/share/mise/installs/bun/1.4.5/bin/$2" ;;
  bootstrap) test -z "$MISE_ENV"
    test "$(wc -l < "$MISE_CONFIG_DIR/config.toml")" -eq 2
    grep -q 'bun = "1.5.0"' "$MISE_CONFIG_DIR/config.toml"
    echo '[{"installed":true}]' > "$HOME/selection" ;;
  install) echo '[{"installed":true}]' > selection ;;
  reshim) mkdir -p .local/share/mise/shims
    for tool in bun bunx; do ln -s "$PWD/mise" ".local/share/mise/shims/$tool"; done ;;
  *) exit 2 ;;
esac
''')
        mise.chmod(0o755)
        for change in (patch.object(runtime.sys, "platform", "darwin"),
                       patch.dict(os.environ, clear=True, HOME=str(self.home), PATH=f"{self.home}:/usr/bin:/bin")):
            change.start()
            self.addCleanup(change.stop)

    def test_fresh_and_repeat(self):
        (self.home / "selection").write_text("[]")
        runtime.install("bun", preview=False)
        runtime.install("bun", preview=False)
        self.assertEqual(self.calls.read_text().splitlines(), [
            "ls --global --json", "bootstrap --only tools --yes", "reshim", "ls --global --json"])
        for name in ("bun", "bunx"):
            self.assertEqual((self.local / name).readlink(), self.data / "shims" / name)

    def test_missing_pin_is_installed_without_reselecting(self):
        (self.home / "selection").write_text('[{"installed":false,"version":"1.4.5"}]')
        runtime.install("bun", preview=False)
        self.assertIn("install bun", self.calls.read_text().splitlines())
        self.assertNotIn("use ", self.calls.read_text())

    def test_conflict_leaves_both_paths_untouched(self):
        (self.home / "selection").write_text('[{"installed":true}]')
        (self.local / "bunx").write_text("mine")
        with self.assertRaisesRegex(ValueError, "Refusing"):
            runtime.install("bun", preview=False)
        self.assertFalse((self.local / "bun").is_symlink())
        self.assertEqual((self.local / "bunx").read_text(), "mine")

    def test_audit_rejects_external_binary_without_installing(self):
        binary = self.data / "installs/bun/1.4.5/bin/bun"
        binary.parent.mkdir(parents=True)
        binary.symlink_to("/bin/sh")
        with self.assertRaisesRegex(ValueError, "Expected mise-managed"):
            runtime.audit("bun")
        self.assertEqual(self.calls.read_text().splitlines(), ["bin-paths --json", "which bun"])
