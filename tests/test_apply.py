"""Exercise incremental reconciliation with isolated command-line providers."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import mise_tools


class ApplyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.log = self.home / "calls"
        self.log.touch()
        (self.home / ".bootstrap-dotfiles").mkdir()
        (self.home / ".bootstrap-dotfiles/active").touch()
        (self.home / ".dotfiles").mkdir()
        (self.home / "inventory").write_text(json.dumps({
            name: [{"installed": True}] for name in
            [*mise_tools.TOOLS["server"], *mise_tools.RUST, "python"]
        }))
        self.command("mise", """
case "$1 $2" in
  "--version ") echo 2026.12.21 ;;
  "bootstrap plan") cat "$HOME/plan" ;;
  "bootstrap --only") test "$*" = "bootstrap --only tools --dry-run" || exit 1
    cat "$MISE_CONFIG_DIR/config.toml" ;;
  "bootstrap packages") echo "$*" >> "$HOME/calls" ;;
  "ls --global") cat "$HOME/inventory" ;;
  "registry --json") echo "[]" ;;
  *) exit 9 ;;
esac""")
        self.command("brew", """
case "$1" in
  --prefix) echo "$HOME" ;;
  --version) echo 'Homebrew 6.0.21' ;;
  bundle) echo "$*" >> "$HOME/calls"; cat >/dev/null ;;
  postinstall) echo "$*" >> "$HOME/calls" ;;
  *) exit 8 ;;
esac""")
        self.command("agy", "exit 0")
        self.command("pacman", 'test "$*" = "-Q omarchy"')
        shims = self.home / ".local/share/mise/shims"
        shims.mkdir(parents=True)
        for cmd in mise_tools.commands([*mise_tools.TOOLS["server"], *mise_tools.RUST]):
            (shims / cmd).symlink_to(self.home / "mise")

    def command(self, name, script):
        path = self.home / name
        path.write_text("#!/bin/sh\n" + script)
        path.chmod(0o755)

    def apply(self, platform, action):
        row = {"id": {"name": "brew:git" if platform == "darwin" else "pacman:git"},
               "action": action}
        (self.home / "plan").write_text(json.dumps({"resources": [row]}))
        return subprocess.run(["/usr/bin/python3", "-B", "-c", """
import os, sys, types
import mise_packages
sys.platform = sys.argv.pop(1)
os.uname = lambda: types.SimpleNamespace(machine="arm64", sysname="Darwin", release="24.0")
mise_packages.missing_dotfiles = lambda profile: []
sys.exit(mise_packages.main())
""", platform, "apply"], env=dict(HOME=str(self.home), PATH=f"{self.home}:/usr/bin:/bin"),
                              capture_output=True, text=True)

    def test_routine_preview_includes_missing_tools_without_installing(self):
        (self.home / "plan").write_text('{"resources":[]}')
        inventory = json.loads((self.home / "inventory").read_text())
        del inventory["bun"]
        (self.home / "inventory").write_text(json.dumps(inventory))
        # No dotfiles checkout yet. The package-only plan should stay usable too.
        (self.home / ".dotfiles").rmdir()
        (self.home / ".bootstrap-dotfiles/active").unlink()
        for target in ("plan", "mise-plan"):
            result = subprocess.run(["make", "-s", target], check=True, capture_output=True, text=True,
                                    env=dict(HOME=str(self.home), PATH=f"{self.home}:/usr/bin:/bin",
                                             BOOTSTRAP_BACKEND="mise"))
            self.assertEqual("bun = " in result.stdout, target == "plan")
            self.assertNotIn("node = ", result.stdout)
        self.assertFalse((self.home / ".config/mise").exists())

    def test_apply_installs_missing_packages_once_without_upgrading(self):
        for platform, manager in (("darwin", "brew"), ("linux", "pacman")):
            self.log.write_text("")
            result = self.apply(platform, "create")
            self.assertEqual(result.returncode, 0, result.stderr)
            calls = self.log.read_text()
            self.assertIn(f"packages apply --manager {manager} --yes", calls)
            if platform == "darwin":
                self.assertIn("--no-upgrade", calls)
                self.assertNotIn("postinstall", calls)
                self.assertTrue((self.home / ".local/bin/bunx").is_symlink())
                self.assertTrue((self.home / ".local/bin/cargo-whatfeatures").is_symlink())
            result = self.apply(platform, "noop")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(self.log.read_text(), calls)

    def test_apply_upgrades_launchers_on_hosts_that_already_have_python(self):
        shims = self.home / ".local/share/mise/shims"
        dedicated = self.home / ".local/share/bootstrap/mise-python/bin"
        local = self.home / ".local/bin"
        for directory in (dedicated, local):
            directory.mkdir(parents=True)
        names = ("python", "python3", "pip", "pip3")
        for name in names:
            (shims / name).symlink_to(self.home / "mise")
            (dedicated / name).symlink_to(shims / name)
        (local / "just").symlink_to(shims / "just")
        result = self.apply("darwin", "noop")
        self.assertEqual(result.returncode, 0, result.stderr)
        for link in (*(dedicated / name for name in (*names, "just")), local / "just"):
            self.assertFalse(link.is_symlink(), link)
            self.assertTrue(os.access(link, os.X_OK), link)
        # Login Bash gets the same setup without a separate make python.
        found = subprocess.check_output(["/bin/bash", "-lc", "command -v just"], text=True,
                                        env=dict(HOME=str(self.home), PATH="/usr/bin:/bin"))
        self.assertEqual(found.strip(), str(dedicated / "just"))

    def test_declines_removals_unknown_plans_and_unenrolled_hosts(self):
        for action in ("remove", "update", "unknown"):
            self.assertNotEqual(self.apply("linux", action).returncode, 0)
        (self.home / ".bootstrap-dotfiles/active").unlink()
        self.assertNotEqual(self.apply("darwin", "create").returncode, 0)
        self.assertEqual(self.log.read_text(), "")

    def test_native_mode_does_not_fall_back_to_provisioning(self):
        result = subprocess.run(["make", "apply", "BOOTSTRAP_BACKEND=native"],
                                env=dict(HOME=str(self.home), PATH="/usr/bin:/bin"),
                                capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("requires mise", result.stderr)
