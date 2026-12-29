import json
import os
import shutil
from pathlib import Path
import re
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import mise_packages as preview

ROOT = Path(__file__).resolve().parents[1]


def packages(names):
    mise = shutil.which("mise")
    if not mise:
        raise unittest.SkipTest("mise integration")
    with tempfile.TemporaryDirectory() as home:
        env = dict(HOME=home, PATH="/usr/bin:/bin", MISE_OFFLINE="1", MISE_AUTO_ENV="false", MISE_ENV=names,
                   MISE_CONFIG_DIR=str(ROOT / "provisioning/packages"), MISE_SYSTEM_CONFIG_DIR="/dev/null")
        data = json.loads(subprocess.check_output(
            [mise, "bootstrap", "packages", "status", "--json"], env=env, cwd="/"))
        return [manager + ":" + row["package"] for manager, group in data.items()
                for row in group["packages"]]


class PreviewTests(unittest.TestCase):
    def test_literal_package_inventory_matches_native_installers(self):
        # Keep the recovery check runnable even on hosts without mise.
        for name, native in (("macos", "Brewfile"), ("personal", "Brewfile.personal"),
                             ("omarchy", "omarchy"), ("workstation", "omarchy")):
            source = (ROOT / native).read_text()
            if native == "omarchy":
                base = re.search(r"^packages=\(([^)]+)\)", source, re.M)[1].split()
                shared, profiles = source.split('case "${OMARCHY_PROFILE', 1)
                extras = re.findall(r"packages\+=\(([^)]+)\)", shared if name == "omarchy" else profiles)
                expected = ["pacman:" + k for k in (base + extras if name == "omarchy" else extras)]
            else:
                expected = [("brew:" if kind == "brew" else "brew-cask:") + pkg
                            for kind, pkg in re.findall(r"^(brew|cask) '([^']+)'", source, re.M)
                            if pkg != "mas"]
            config = ROOT / "provisioning/packages" / f"config.{name}.toml"
            header, *rows = config.read_text().splitlines()
            self.assertEqual(header, "[bootstrap.packages]")
            for row in rows:
                self.assertRegex(row, r'^"[a-z0-9:@+_./-]+" = \{(?: env = "[a-z0-9-]+" )?\}$')
            keys = [r.split('"')[1] for r in rows]
            self.assertCountEqual([k for k in keys if not k.startswith("brew:openssl@")], expected)

    def test_preview_uses_explicit_homebrew_tap_urls(self):
        # A nonstandard tap name otherwise resolves to owner/homebrew-tap.
        source = (ROOT / "Brewfile").read_text() + (ROOT / "Brewfile.personal").read_text()
        expected = re.findall(r"^tap '([^']+)', '([^']+)'", source, re.M)
        config = (ROOT / "provisioning/packages/config.bundle.toml").read_text()
        self.assertTrue(config.startswith("[bootstrap.brew.taps]\n"))
        actual = re.findall(r'^"([^"]+)" = "([^"]+)\.git"$', config, re.M)
        self.assertCountEqual(actual, expected)

    def test_receipt_handoff_scope(self):
        self.assertFalse(preview.supports_receipts("Homebrew 6.0.21"))
        self.assertTrue(preview.supports_receipts("Homebrew 6.0.22"))
        for group, apps in (("macos", ["zed"]), ("personal", ["firefox", "iina", "localsend", "imageoptim", "keepingyouawake", "discord", "notion", "spotify", "fork", "hammerspoon"])):
            casks = [p for p in packages(group + ",receipts") if p.startswith("brew-cask:")]
            self.assertCountEqual(casks, ["brew-cask:" + app for app in apps])

    def test_cask_commands_reject_unrelated_executable(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            binary = root / "fork"
            binary.symlink_to("/bin/sh")
            with patch.object(preview, "CASK_COMMANDS", {"fork": (binary, Path("/bin/ls"))}):
                with self.assertRaisesRegex(ValueError, "fork"):
                    preview.check_cask_commands(["fork"])
                binary.unlink()
                binary.symlink_to("/bin/ls")
                preview.check_cask_commands(["fork"])

    def test_brewfile_parity(self):
        expected = []
        guards = {}
        for profile, filename in (("server", "Brewfile"), ("personal", "Brewfile.personal")):
            for line in (ROOT / filename).read_text().splitlines():
                if line in {f"brew '{name}'" for name in (
                        "grex",
                        "oha",
                        "croc",
                        "bat",
                        "git-delta",
                        "tree-sitter-cli",
                        "yt-dlp",
                        "restic",
                        "pi-coding-agent",
                        "fd",
                        "ripgrep",
                        "fzf",
                        "zoxide",
                        "starship",
                        "sheldon",
                        "eza",
                        "stylua",
                        "hyperfine",
                        "oxipng",
                        "sd",
                        "dust",
                        "lazygit",
                        "go-task",
                        "golangci-lint",
                        "go",
                        "swiftlint", "swiftformat", "xcbeautify", "xcsift", "cargo-nextest", "shellcheck", "uv")}:
                    continue
                if line.startswith(("cask 'jdx/arbitre/arbitre'", "brew 'nanoxd/skl/skl'")):
                    continue
                if line == "brew 'mas'" or not line.startswith(("brew ", "cask ")):
                    continue
                key = ("brew:" if line.startswith("brew ") else "brew-cask:") + line.split("'")[1]
                expected.append(key)
                if "unless" in line:
                    guards[key] = line.split("'")[3]
            with patch.object(Path, "is_dir", return_value=False):
                self.assertCountEqual(packages(preview.package_env("darwin", profile, "", preview=True)), expected)
        self.assertEqual(preview.APPS, guards)
        core = [k for k in expected if k.startswith("brew:") and "/" not in k
                and k not in ("brew:openssl", "brew:mise")]
        self.assertCountEqual(packages("macos,personal"), core)
        with patch.object(Path, "is_dir", return_value=True):
            actual = packages(preview.package_env("darwin", "personal", "", preview=True))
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
        base.remove("uv")
        with tempfile.TemporaryDirectory() as path:
            full = packages(preview.package_env("linux", "workstation", path))
            self.assertCountEqual(full, ["pacman:" + p for p in base + extras])
            for tool in ("cargo", "just"):
                binary = Path(path) / tool
                binary.touch(mode=0o755)
            worker = packages(preview.package_env("linux", "worker", path))
            self.assertCountEqual(worker, ["pacman:" + p for p in base])
            self.assertCountEqual(packages(preview.package_env("linux", "workstation", path)),
                                  worker + ["pacman:postgresql-libs"])

    def test_reject_wrong_platform_profile(self):
        with self.assertRaises(ValueError):
            preview.package_env("linux", "personal", "")

    def test_missing_layer_stops_instead_of_installing_partial_profile(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(preview, "ROOT", Path(directory)):
            with self.assertRaisesRegex(ValueError, "Missing package environment"):
                preview.package_env("linux", "worker", directory)

    def test_make_targets_isolate_config_and_restrict_commands(self):
        with tempfile.TemporaryDirectory() as path:
            tool = Path(path) / "mise"
            tool.write_text("""#!/bin/sh
if [ "$1" = --version ]; then echo 2026.12.21; exit; fi
test "$PWD" = / && test -f "$MISE_CONFIG_DIR/config.${MISE_ENV%%,*}.toml" || exit 2
test -z "$MISE_GLOBAL_CONFIG_FILE" && test "$MISE_SYSTEM_CONFIG_DIR" = /dev/null || exit 3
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
        managed, remaining = preview.split_bundle("brew 'git'\ncask 'browser'\n" + native, "macos")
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
                "mise": """if [ "$1" = --version ]; then echo 2026.12.21; exit; fi
echo "$@" >> "$HOME/calls"
case "$1" in
  ls) if test "$4" != mas; then
        echo '[{"installed":true}]'
      elif test -f "$HOME/.config/mise/conf.d/mas.toml"; then
        echo '[{"installed":true}]'
      else echo '[]'; fi; exit ;;
  which) echo "$HOME/selected/bin/mas"; exit ;;
  reshim) mkdir -p "$HOME/.local/share/mise/shims"
          for cmd in mas arbitre uv uvx shellcheck cargo-nextest swiftlint swiftformat stylua hyperfine oxipng sd dust lazygit task golangci-lint grex oha croc bat delta tree-sitter yt-dlp restic pi fd rg fzf zoxide starship sheldon eza go gofmt xcbeautify xcsift skl; do ln -s "$HOME/mise" "$HOME/.local/share/mise/shims/$cmd"; done; exit ;;
esac
case "$MISE_CONFIG_DIR" in
  */packages) echo "env=$MISE_ENV" >> "$HOME/calls"
    for group in $(echo "$MISE_ENV" | tr , ' '); do
      file="$MISE_CONFIG_DIR/config.$group.toml"
      if test -f "$file" && grep -q "$(cat "$HOME/fail")" "$file"; then exit 17; fi
    done ;;
  */tools) test "$MISE_ENV" = mas || exit 20
    if grep -q "$(cat "$HOME/fail")" "$MISE_CONFIG_DIR/config.mas.toml"; then exit 17; fi ;;
  */appstore) echo "path=$PATH" >> "$HOME/calls"; cat "$MISE_CONFIG_DIR/config.toml" >> "$HOME/calls"
    if grep -q "$(cat "$HOME/fail")" "$MISE_CONFIG_DIR/config.toml"; then exit 17; fi ;;
  *) exit 19 ;;
esac
""",
                "brew": 'case "$*" in --version) echo "Homebrew 7.0.24"; exit ;; "list --cask") echo "zed firefox iina localsend imageoptim keepingyouawake discord notion spotify fork hammerspoon"; exit ;; esac\n'
                        'echo "$@" >> "$HOME/calls"\ncat >> "$HOME/calls"\n'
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
mise_packages.check_cask_commands = lambda apps: None
mise_packages.main()
"""
                result = subprocess.run(["/usr/bin/python3", "-B", "-c", code, platform, action],
                                        cwd=ROOT, env=env, capture_output=True, text=True)
                return result.returncode, log.read_text()

            status, calls = invoke("darwin", "dry-run")
            self.assertEqual(status, 0)
            self.assertIn("apply --manager brew --dry-run", calls)
            self.assertNotIn("--yes", calls)
            self.assertNotIn("bootstrap --only tools --yes", calls)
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
            self.assertIn("ls --global --json arbitre", calls)
            for name in ("stylua", "hyperfine", "oxipng", "sd", "dust", "lazygit", "golangci-lint",
                         "go", "uv", "shellcheck", "swiftlint", "swiftformat", "xcbeautify",
                         "xcsift", "cargo-nextest"):
                self.assertIn(f"ls --global --json {name}", calls)
                self.assertNotIn(f"brew '{name}'", calls)
            self.assertIn("ls --global --json github:pemistahl/grex", calls)
            self.assertNotIn("brew 'grex'", calls)
            self.assertIn("ls --global --json github:hatoo/oha", calls)
            self.assertNotIn("brew 'oha'", calls)
            self.assertIn("ls --global --json croc", calls)
            self.assertNotIn("brew 'croc'", calls)
            self.assertIn("ls --global --json bat", calls)
            self.assertNotIn("brew 'bat'", calls)
            self.assertIn("ls --global --json delta", calls)
            self.assertNotIn("brew 'git-delta'", calls)
            self.assertIn("ls --global --json tree-sitter", calls)
            self.assertNotIn("brew 'tree-sitter-cli'", calls)
            self.assertIn("ls --global --json yt-dlp", calls)
            self.assertNotIn("brew 'yt-dlp'", calls)
            self.assertIn("ls --global --json restic", calls)
            self.assertNotIn("brew 'restic'", calls)
            self.assertIn("ls --global --json pi", calls)
            self.assertNotIn("brew 'pi-coding-agent'", calls)
            self.assertIn("ls --global --json fd", calls)
            self.assertNotIn("brew 'fd'", calls)
            self.assertIn("ls --global --json ripgrep", calls)
            self.assertNotIn("brew 'ripgrep'", calls)
            self.assertIn("ls --global --json fzf", calls)
            self.assertNotIn("brew 'fzf'", calls)
            self.assertIn("ls --global --json zoxide", calls)
            self.assertNotIn("brew 'zoxide'", calls)
            self.assertIn("ls --global --json starship", calls)
            self.assertNotIn("brew 'starship'", calls)
            self.assertIn("ls --global --json sheldon", calls)
            self.assertNotIn("brew 'sheldon'", calls)
            self.assertIn("ls --global --json eza", calls)
            self.assertNotIn("brew 'eza'", calls)
            self.assertIn("ls --global --json task", calls)
            self.assertNotIn("brew 'go-task'", calls)
            self.assertIn("ls --global --json github:nanoxd/skl", calls)
            self.assertNotIn("tap 'nanoxd/skl'", calls)
            self.assertNotIn("brew 'nanoxd/skl/skl'", calls)
            self.assertNotIn("jdx/arbitre", calls)
            self.assertLess(calls.index("bootstrap --only tools --yes"), calls.index("apply --manager mas --yes"))
            self.assertIn('"mas:899247664"', calls)
            self.assertIn("cask '1password-cli'", calls)
            self.assertIn("cask 'alfred'", calls)
            self.assertIn("env=macos\n", calls)
            self.assertEqual(calls.count("apply --manager brew-cask --yes"), 2)
            for app in ("zed", "firefox", "iina", "localsend", "imageoptim", "keepingyouawake", "discord", "notion", "spotify", "fork", "hammerspoon"):
                self.assertNotIn(f"cask '{app}'", calls)
            self.assertNotIn("env=macos,bundle", calls)
            self.assertIn("brew 'openssl'", calls)
            self.assertNotIn('"brew:openssl"', calls)
            self.assertNotIn("brew 'git'", calls)
            self.assertEqual(link.readlink(), root / ".local/share/mise/shims/mas")
            self.assertIn(f"path={root}/selected/bin:", calls)
            status, calls = invoke("darwin", "install")
            self.assertEqual(status, 0)
            self.assertNotIn("bootstrap --only tools --yes", calls)
            self.assertNotIn("reshim", calls)
            link.unlink()
            link.write_text("user command")
            status, calls = invoke("darwin", "install")
            self.assertEqual(link.read_text(), "user command")
            self.assertIn("apply --manager mas --yes", calls)
            (root / ".config/mise/conf.d/mas.toml").unlink()
            status, calls = invoke("darwin", "install", "mas = ")
            self.assertEqual(status, 0)
            self.assertIn("bootstrap --only tools --yes", calls)
            self.assertNotIn("apply --manager mas --yes", calls)
            status, calls = invoke("linux", "install")
            self.assertNotIn("bootstrap --only tools --yes", calls)
            self.assertEqual(status, 0)
            self.assertIn("apply --manager pacman --yes", calls)
            self.assertIn("env=omarchy,workstation", calls)
            self.assertNotIn("brew", calls)

    def test_openssl_alias_must_point_to_an_existing_versioned_keg(self):
        with tempfile.TemporaryDirectory() as directory:
            prefix = Path(directory)
            link = prefix / "opt/openssl"
            link.parent.mkdir()
            keg = prefix / "Cellar/openssl@4/4.1.1"
            link.symlink_to(keg)
            brew = prefix / "brew"
            brew.write_text(f'#!/bin/sh\necho "{prefix}"\n')
            brew.chmod(0o755)
            self.assertEqual(preview.openssl_env(directory), "openssl")
            keg.mkdir(parents=True)
            self.assertEqual(preview.openssl_env(directory), "openssl-4")
            self.assertIn("brew:openssl@4", packages("macos,openssl-4"))
