import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import mise_packages as preview

ROOT = Path(__file__).resolve().parents[1]


def packages(keys):
    return re.findall(r'^"([^"]+)"', preview.render(keys), re.M)


class PreviewTests(unittest.TestCase):
    def test_brewfile_parity(self):
        expected = []
        guards = {}
        for profile, filename in (("server", "Brewfile"), ("personal", "Brewfile.personal")):
            for line in (ROOT / filename).read_text().splitlines():
                if line == "brew 'mas'" or not line.startswith(("brew ", "cask ")):
                    continue
                key = ("brew:" if line.startswith("brew ") else "brew-cask:") + line.split("'")[1]
                expected.append(key)
                if "unless" in line:
                    guards[key] = line.split("'")[3]
            with patch.object(Path, "is_dir", return_value=False):
                self.assertCountEqual(packages(preview.selected("darwin", profile, "")), expected)
        self.assertEqual(preview.APPS, guards)
        with patch.object(Path, "is_dir", return_value=True):
            actual = packages(preview.selected("darwin", "personal", ""))
            self.assertCountEqual(actual, set(expected) - set(guards))

    def test_personal_store_ids_and_standalone_guard(self):
        source = (ROOT / "Brewfile.personal").read_text()
        apps = (ROOT / "provisioning/appstore/config.toml").read_text()
        self.assertCountEqual(re.findall(r"^mas '[^']+', id: (\d+)", source, re.M),
                              re.findall(r'^"mas:(\d+)"', apps, re.M))
        self.assertIn('"mas:477670270" = { env = "store-2do" }', apps)

    def test_omarchy_profiles_and_existing_providers(self):
        script = (ROOT / "omarchy").read_text()
        base = re.search(r"^packages=\(([^)]+)\)", script, re.M)[1].split()
        extras = re.findall(r"packages\+=\(([^)]+)\)", script)
        with tempfile.TemporaryDirectory() as path:
            full = packages(preview.selected("linux", "workstation", path))
            self.assertCountEqual(full, ["pacman:" + p for p in base + extras])
            for tool in ("cargo", "just"):
                binary = Path(path) / tool
                binary.touch(mode=0o755)
            worker = packages(preview.selected("linux", "worker", path))
            self.assertCountEqual(worker, ["pacman:" + p for p in base])
            self.assertCountEqual(packages(preview.selected("linux", "workstation", path)),
                                  worker + ["pacman:postgresql-libs"])

    def test_reject_wrong_platform_profile(self):
        with self.assertRaises(ValueError):
            preview.selected("linux", "personal", "")

    def test_make_targets_isolate_config_and_restrict_commands(self):
        with tempfile.TemporaryDirectory() as path:
            tool = Path(path) / "mise"
            tool.write_text("""#!/bin/sh
if [ "$1" = --version ]; then echo 2026.12.15; exit; fi
test "$HOME" = "$MISE_CONFIG_DIR" && test -f "$HOME/config.toml" || exit 2
test -z "$MISE_ENV" && test -z "$MISE_GLOBAL_CONFIG_FILE" || exit 3
echo "$@"
""")
            tool.chmod(0o755)
            env = dict(os.environ, PATH=path + ":/usr/bin:/bin", MISE_ENV="unexpected",
                       MISE_GLOBAL_CONFIG_FILE="/unrelated", BOOTSTRAP_PROFILE="server",
                       OMARCHY_PROFILE="worker")
            for target, command in (("mise-plan", "bootstrap plan --unprivileged"),
                                    ("mise-status", "bootstrap packages status")):
                output = subprocess.check_output(["make", "-s", target], cwd=ROOT, env=env, text=True)
                self.assertEqual(output.strip(), command)

    def test_bundle_routes_only_unconditional_core_packages(self):
        native = """tap 'org/tools', 'https://example.org/tools'
brew 'org/tools/cli', trusted: true
brew 'openssl'
brew 'mise'
brew 'mas'
cask 'app' unless File.directory?('/Applications/App.app')
mas 'Editor', id: 123
brew 'new-unmirrored-formula'
"""
        keys = ["brew:git", "brew:org/tools/cli", "brew:openssl", "brew:mise",
                "brew:mas", "brew-cask:app", "brew-cask:browser"]
        managed, remaining = preview.split_bundle("brew 'git'\ncask 'browser'\n" + native, keys)
        self.assertEqual(managed, ["brew:git"])
        self.assertNotIn("mas 'Editor'", remaining)
        self.assertNotIn("brew 'mas'", remaining)
        self.assertIn("cask 'browser'", remaining)
        self.assertIn("brew 'org/tools/cli', trusted: true", remaining)
        self.assertIn("brew 'new-unmirrored-formula'", remaining)

    def test_install_routes_and_errors(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name, script in {
                "mise": """if [ "$1" = --version ]; then echo 2026.12.15; exit; fi
echo "$@" >> "$HOME/calls"
case "$1" in
  ls) if test -f "$HOME/.config/mise/conf.d/mas.toml"; then
        echo '[{"installed":true}]'
      else echo '[]'; fi; exit ;;
  use) mkdir -p "$HOME/.config/mise/conf.d"; touch "$3"; exit ;;
  reshim) mkdir -p "$HOME/.local/share/mise/shims"
          ln -s "$HOME/mise" "$HOME/.local/share/mise/shims/mas"; exit ;;
esac
cat "$MISE_CONFIG_DIR/config.toml" >> "$HOME/calls"
if grep -q "$(cat "$HOME/fail")" "$MISE_CONFIG_DIR/config.toml"; then exit 17; fi
""",
                "brew": 'echo "$@" >> "$HOME/calls"\ncat >> "$HOME/calls"\n'
                        'if grep -q "mas .*TestFlight" "$HOME/calls"; then exit 17; fi',
                "pacman": 'test "$*" = "-Q omarchy"',
            }.items():
                binary = root / name
                binary.write_text("#!/bin/sh\n" + script + "\n")
                binary.chmod(0o755)

            def invoke(platform, action, fail="never"):
                log = root / "calls"
                log.write_text("")
                env = dict(HOME=directory, PATH=directory + ":/usr/bin:/bin",
                           BOOTSTRAP_PROFILE="personal", OMARCHY_PROFILE="workstation")
                (root / "fail").write_text(fail)
                code = """import sys, os, types
import mise_packages
sys.platform = sys.argv.pop(1)
os.uname = lambda: types.SimpleNamespace(machine="arm64")
mise_packages.main()
"""
                result = subprocess.run(["/usr/bin/python3", "-B", "-c", code, platform, action],
                                        cwd=ROOT, env=env, capture_output=True, text=True)
                return result.returncode, log.read_text()

            status, calls = invoke("darwin", "dry-run")
            self.assertEqual(status, 0)
            self.assertIn("apply --manager brew --dry-run", calls)
            self.assertNotIn("--yes", calls)
            self.assertNotIn("install mas", calls)
            self.assertNotIn("bundle", calls)
            self.assertNotIn("postinstall", calls)
            link = root / ".local/bin/mas"
            self.assertFalse(link.is_symlink())
            status, calls = invoke("darwin", "install", "brew:git")
            self.assertNotEqual(status, 0)
            self.assertNotIn("bundle", calls)
            status, calls = invoke("darwin", "install")
            self.assertEqual(status, 0)
            self.assertEqual(calls.count("bundle --verbose --file=-"), 2)
            self.assertEqual(calls.count("postinstall librsvg"), 1)
            self.assertNotIn("mas 'TestFlight'", calls)
            self.assertNotIn("brew 'mas'", calls)
            self.assertLess(calls.index("install mas"), calls.index("apply --manager mas --yes"))
            self.assertIn('"mas:899247664"', calls)
            self.assertIn("cask '1password-cli'", calls)
            self.assertIn("cask 'alfred'", calls)
            self.assertNotIn("brew-cask:", calls)
            self.assertIn("brew 'openssl'", calls)
            self.assertNotIn('"brew:openssl"', calls)
            self.assertNotIn("brew 'git'", calls)
            self.assertEqual(link.readlink(), root / ".local/share/mise/shims/mas")
            self.assertIn("use --path", calls)
            status, calls = invoke("darwin", "install")
            self.assertEqual(status, 0)
            self.assertNotIn("use --path", calls)
            self.assertNotIn("reshim", calls)
            link.unlink()
            link.write_text("user command")
            status, calls = invoke("darwin", "install")
            self.assertEqual(link.read_text(), "user command")
            self.assertIn("apply --manager mas --yes", calls)
            status, calls = invoke("darwin", "install", "mas:899247664")
            self.assertEqual(status, 0)
            self.assertIn("install mas", calls)
            self.assertNotIn("apply --manager mas --yes", calls)
            status, calls = invoke("linux", "install")
            self.assertNotIn("install mas", calls)
            self.assertEqual(status, 0)
            self.assertIn("apply --manager pacman --yes", calls)
            self.assertIn('"pacman:postgresql-libs"', calls)
            self.assertNotIn("brew", calls)

    def test_openssl_alias_must_point_to_an_existing_versioned_keg(self):
        with tempfile.TemporaryDirectory() as directory:
            prefix = Path(directory)
            link = prefix / "opt/openssl"
            link.parent.mkdir()
            keg = prefix / "Cellar/openssl@4/4.1.1"
            link.symlink_to(keg)
            keys = ["brew:openssl", "brew:git"]
            preview.resolve_openssl(keys, prefix)
            self.assertEqual(keys[0], "brew:openssl")
            keg.mkdir(parents=True)
            preview.resolve_openssl(keys, prefix)
            self.assertEqual(keys, ["brew:openssl@4", "brew:git"])
