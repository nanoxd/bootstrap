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
import recovery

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
    def test_setup_services_excluded_from_routine_preview(self):
        for platform, profile, service in (("darwin", "server", "firewall"), ("linux", "worker", "services")):
            with patch("sys.platform", platform):
                args = ("mise", {}, "layer", profile)
                self.assertEqual(set(preview.plan_scopes(*args, routine=True)), {"packages"})
                self.assertIn(service, preview.plan_scopes(*args))

    def test_invalid_plan_blocks_apply_and_marks_drift_unknown(self):
        with tempfile.TemporaryDirectory() as directory:
            mise = Path(directory) / "mise"
            mise.write_text("#!/bin/sh\necho null\n")
            mise.chmod(0o755)
            with self.assertRaises(ValueError):
                preview.pending(mise, {})
            self.assertEqual(preview.read_plan(mise, {}, detailed=True), (None, 1))

    def test_quiet_plan_preserves_unknowns_and_removals(self):
        rows = [{"action": "noop", "name": "git"}, {"action": "remove", "name": "old"},
                {"action": "unknown", "reason": "needs sudo"}]
        lines = list(preview.changes_only({"packages": {"resources": rows}, "tools": {"missing": ["bun"]}}))
        self.assertEqual(len(lines), 3)
        self.assertIn("remove", lines[0])
        self.assertIn("needs sudo", lines[1])
        self.assertEqual(lines[2], "tools: missing bun")

    def test_recovery_maps_tools_without_installing_mise_helpers(self):
        common, _, _ = recovery.manifest("macos")
        personal, _, _ = recovery.manifest("personal")
        self.assertIn("json-c", common)
        self.assertTrue({"git-delta", "leostera/cargo-gc/cargo-gc", "gh", "ack", "rename",
                         "create-dmg", "mattt/tap/mdexclude"}.issubset(common))
        self.assertFalse({"bun", "node", "arbitre", "tealdeer", "fzf-tmux", "fzf-preview.sh"}.intersection(common))
        self.assertFalse(any(":" in name for name in common))
        self.assertCountEqual(personal, ["ampcode/tap/ampcode", "tealdeer"])

    def test_missing_simslim_reaches_every_apple_silicon_installer(self):
        simslim = "mobai-app/tap/simslim"
        line = f"brew '{simslim}', trusted: true"
        with tempfile.TemporaryDirectory() as prefix, patch.object(recovery, "HOMEBREW", Path(prefix)):
            for arch, supported in (("arm64", True), ("x86_64", False)):
                with patch.object(recovery.os, "uname", return_value=os.uname_result(
                        ("Darwin", "mac", "25.0", "", arch))):
                    source = preview.bundle_exceptions(
                        recovery.brewfile("Brewfile", ROOT, fallback_casks=[]), recovery.core_formulae("macos"))
                    self.assertEqual(line in source.splitlines(), supported)
                    self.assertEqual(simslim in recovery.native("macos")[0], supported)
                    self.assertEqual(simslim in recovery.manifest("macos")[0], supported)
            # Bundle upgrades what it lists, so an installed copy stays out of it.
            (Path(prefix) / "opt/simslim").mkdir(parents=True)
            with patch.object(recovery.os, "uname", return_value=os.uname_result(
                    ("Darwin", "mac", "25.0", "", "arm64"))):
                self.assertNotIn("simslim", recovery.brewfile("Brewfile", ROOT, fallback_casks=[]))
                self.assertNotIn(simslim, recovery.native("macos")[0])
                self.assertIn(simslim, recovery.manifest("macos")[0])  # The audit still expects it.

    def test_tap_formula_requires_trust_and_bundle(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(recovery, "ROOT", Path(temp)):
            (Path(temp) / "packages").mkdir()
            valid = '"brew:org/tap/cli" = { env = "bundle" } # trusted'
            for rows in ('"brew:org/tap/cli" = {}', '"brew:org/tap/cli" = { env = "bundle" }',
                         valid + "\n" + valid):
                (Path(temp) / "packages/config.macos.toml").write_text(rows)
                with self.assertRaisesRegex(ValueError, "tap formula"):
                    recovery.manifest("macos")

    @patch.object(recovery, "supports_switchblade", return_value=True)
    def test_literal_package_inventory_matches_native_installers(self, _supported):
        # Keep the recovery check runnable even on hosts without mise.
        for name, native in (("macos", "Brewfile"), ("personal", "Brewfile.personal")):
            source = (ROOT / native).read_text()
            self.assertIn(recovery.directive(name), source.splitlines())
            expected = [("brew:" if kind == "brew" else "brew-cask:") + pkg
                        for kind, pkg in re.findall(r"^(brew|cask) '([^']+)'", source, re.M)
                        if pkg != "mas"]
            config = ROOT / "provisioning/packages" / f"config.{name}.toml"
            header, *rows = config.read_text().partition("\n\n")[0].splitlines()
            self.assertEqual(header, "[bootstrap.packages]")
            for row in rows:
                self.assertRegex(row.partition(" # ")[0], r'^"[a-z0-9:@+_./-]+" = \{(?: env = "[a-z0-9-]+" )?\}$')
            keys = [r.split('"')[1] for r in rows]
            formulae = recovery.core_formulae(name)
            casks = recovery.manifest(name)[1]
            expected.extend("brew:" + f for f in formulae)
            if name == "macos":
                expected.append("brew:mobai-app/tap/simslim")
            expected.extend("brew-cask:" + c for c in casks)
            self.assertCountEqual([k for k in keys if not k.startswith("brew:openssl@")], expected)

    def test_preview_uses_explicit_homebrew_tap_urls(self):
        # A nonstandard tap name otherwise resolves to owner/homebrew-tap.
        def native_taps(group):
            raw = subprocess.check_output(["/usr/bin/python3", "-IB", str(ROOT / "recovery.py"), group])
            return json.loads(raw)[3]

        self.assertEqual(native_taps("macos"), {
            "leostera/cargo-gc": "https://github.com/leostera/cargo-gc",
            "jdx/arbitre": "https://github.com/jdx/arbitre",
            "nanoxd/skl": "https://github.com/nanoxd/skl",
        })
        self.assertEqual(native_taps("personal"), {})

    def test_recovery_rejects_duplicate_tap_origins(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(recovery, "ROOT", Path(tmp)):
            directory = Path(tmp) / "packages"
            directory.mkdir()
            (directory / "config.bundle.toml").write_text(
                '[bootstrap.brew.taps]\n"org/tools" = "https://github.com/org/tools.git"\n'
                '"org/tools" = "https://github.com/other/tools.git"\n')
            with self.assertRaisesRegex(ValueError, "duplicate tap"):
                recovery.taps()

    def test_receipt_handoff_scope(self):
        self.assertFalse(preview.supports_receipts("Homebrew 6.0.21"))
        self.assertTrue(preview.supports_receipts("Homebrew 6.0.22"))
        for group, apps in (("macos", ["font-iosevka-nerd-font", "google-chrome", "zed"]), ("personal", ["mole-app", "firefox", "iina", "localsend", "imageoptim", "keepingyouawake", "discord", "notion", "spotify", "alfred", "bambu-studio", "claude", "cleanshot", "forklift", "itsycal", "prusaslicer", "quicklook-video", "macusb", "maestral", "android-studio", "fork", "hammerspoon"])):
            casks = [p for p in packages(group + ",receipts") if p.startswith("brew-cask:")]
            self.assertTrue({"brew-cask:" + app for app in apps}.issubset(casks))
            self.assertNotIn("brew-cask:orbstack", casks)
            self.assertNotIn("brew-cask:zoom", casks)

    def test_new_receipt_cask_reaches_only_its_native_profile(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp) / "packages"
            directory.mkdir()
            (directory / "config.personal.toml").write_text(
                '"brew-cask:editor-2" = { env = "receipts" }\n'
                '"brew-cask:other" = { env = "bundle" }\n')
            (directory / "config.macos.toml").write_text("")
            shutil.copytree(ROOT / "provisioning/appstore", directory.parent / "appstore")
            with patch.object(recovery, "ROOT", directory.parent):
                self.assertIn("cask 'other'", recovery.brewfile("Brewfile.personal", ROOT, fallback_casks=[]))
                self.assertNotIn("editor-2", recovery.brewfile("Brewfile.personal", ROOT, fallback_casks=[]))
                self.assertCountEqual(recovery.manifest("personal")[1], ["editor-2", "other"])
                self.assertNotIn("editor-2", recovery.manifest("macos")[1])

    def test_partial_handoff_only_retries_unreceipted_casks(self):
        with patch.object(recovery, "store_apps", side_effect=AssertionError("unexpected Store expansion")):
            source = recovery.brewfile("Brewfile.personal", ROOT, fallback_casks=["firefox"])
        self.assertEqual(source.count("cask 'firefox'"), 1)
        self.assertNotIn("cask 'iina'", source)
        self.assertNotIn("Recovery.apply", source)
        self.assertIn("cask 'zoom'", source)

    def test_bundle_preserves_guards_trust_and_native_only_exclusions(self):
        with patch.object(recovery, "supports_switchblade", return_value=True):
            server = recovery.brewfile("Brewfile", ROOT, fallback_casks=[])
        self.assertIn("cask 'anomalyco/tap/switchblade', trusted: true unless File.directory?('/Applications/Switchblade.app')", server)
        self.assertIn("cask 'ardia' unless File.directory?('/Applications/Ardia.app')", server)
        self.assertNotIn("jdx/arbitre/arbitre", server)
        with patch.object(recovery, "supports_switchblade", return_value=False):
            self.assertNotIn("switchblade", recovery.brewfile("Brewfile", ROOT, fallback_casks=[]))
            self.assertNotIn("anomalyco/tap/switchblade", recovery.manifest("macos")[1])
        personal = recovery.brewfile("Brewfile.personal", ROOT, fallback_casks=[])
        self.assertIn("cask 'grok-bot' unless File.directory?('/Applications/Grok Bot.app')", personal)
        self.assertIn("cask 'ampcode/tap/amp@beta', trusted: true", personal)
        self.assertNotIn("tuist", personal)

    def test_missing_guard_or_tap_consent_stops_recovery(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(recovery, "ROOT", Path(temp)):
            directory = Path(temp) / "packages"
            directory.mkdir()
            for row in ('"brew-cask:org/tap/app" = { env = "bundle" }',
                        '"brew-cask:app" = { env = "install-app" }',
                        '"brew-cask:org/tap/app" = { env = "receipts" } # trusted'):
                (directory / "config.macos.toml").write_text(row)
                with self.assertRaisesRegex(ValueError, "cask declaration"):
                    recovery.manifest("macos")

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

    def test_switchblade_requires_apple_silicon_and_sequoia(self):
        for arch, release, expected in (("arm64", "24.0", True), ("arm64", "23.6", False),
                                        ("x86_64", "25.0", False)):
            with patch.object(preview.os, "uname", return_value=os.uname_result(
                    ("Darwin", "mac", release, "", arch))), patch.object(Path, "is_dir", return_value=False):
                layers = preview.package_env("darwin", "server", "", preview=True).split(",")
                self.assertEqual("install-switchblade" in layers, expected)

    @patch.object(recovery, "supports_switchblade", return_value=True)
    def test_brewfile_parity(self, _supported):
        expected = []
        guards = {
            "ardia": "/Applications/Ardia.app",
            "anomalyco/tap/switchblade": "/Applications/Switchblade.app",
            "chatgpt": "/Applications/ChatGPT.app",
            "grok-bot": "/Applications/Grok Bot.app",
            "rex-app@snapshot": "/Applications/Rex.app",
        }
        for profile, group in (("server", "macos"), ("personal", "personal")):
            formulae = recovery.core_formulae(group)
            expected.extend("brew:" + f for f in formulae)
            if profile == "server":
                expected.extend(["brew:mise", "brew:openssl", "brew:mobai-app/tap/simslim"])
            casks = recovery.manifest(group)[1]
            for name, guard in casks.items():
                self.assertEqual(guard, guards.get(name))
                if name not in ("tuist", "jdx/arbitre/arbitre"):
                    expected.append("brew-cask:" + name)
            with patch.object(Path, "is_dir", return_value=False):
                layers = preview.package_env("darwin", profile, "", preview=True)
                self.assertEqual("install-chatgpt" in layers, profile == "personal")
                self.assertCountEqual(packages(layers), expected)
        core = [k for k in expected if k.startswith("brew:") and "/" not in k
                and k not in ("brew:openssl", "brew:mise")]
        self.assertCountEqual(packages("macos,personal"), core)
        with patch.object(Path, "is_dir", return_value=True):
            actual = packages(preview.package_env("darwin", "personal", "", preview=True))
            self.assertCountEqual(actual, set(expected) - {"brew-cask:" + name for name in guards})

    def test_personal_store_ids_and_standalone_guard(self):
        import runpy
        with patch.object(Path, "is_dir", return_value=True):
            packages, apps, present = runpy.run_path(str(ROOT / "audit"))["manifests"](True)
        self.assertIn("git-delta", packages["brew"])
        self.assertIn("firefox", packages["cask"])
        self.assertEqual(present["chatgpt"], "/Applications/ChatGPT.app")
        self.assertEqual(present["ardia"], "/Applications/Ardia.app")
        self.assertEqual(apps["477670270"], "2Do")
        self.assertEqual(present["477670270"], "/Applications/2Do.app")
        self.assertEqual(apps["899247664"], "TestFlight")
        self.assertNotIn("899247664", present)

    def test_omarchy_profiles_and_existing_providers(self):
        base = ("base-devel bc git mise-bin python docker docker-compose docker-buildx tailscale "
                "clang curl json-c openssl sqlite zlib").split()
        extras = ["postgresql-libs", "rust"]
        with patch("recovery.shutil.which", return_value=None):
            self.assertCountEqual(recovery.pacman("workstation", "native"),
                                  base + extras + ["github-cli", "uv", "ripgrep", "just", "tmux"])
            self.assertCountEqual(recovery.pacman("workstation", "mise"), base + extras)
        with patch("recovery.shutil.which", return_value="/bin/tool"):
            self.assertCountEqual(recovery.pacman("worker", "native"), base + ["github-cli", "uv", "ripgrep"])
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
if [ "$2" = status ]; then
  test "$MISE_OFFLINE" = 1 && test "$MISE_INSTALL_MISSING_TOOLS" = 0 || exit 4
  echo "${MISE_CONFIG_DIR##*/}"
else echo "${MISE_CONFIG_DIR##*/} $@"; fi
""")
            tool.chmod(0o755)
            env = dict(os.environ, HOME=path, PATH=path + ":/usr/bin:/bin", MISE_ENV="unexpected",
                       MISE_GLOBAL_CONFIG_FILE="/unrelated", BOOTSTRAP_PROFILE="server",
                       OMARCHY_PROFILE="worker")
            for target, command in (("mise-plan", "bootstrap plan --unprivileged"),
                                    ("mise-status", "packages")):
                output = subprocess.check_output(["make", "-s", target, "VERBOSE=1"], cwd=ROOT, env=env, text=True)
                if target == "mise-status":
                    self.assertEqual([v for v in output.splitlines() if not v.startswith("Bootstrap ")],
                                     ["packages", "tools", "resources"])
                else:
                    self.assertEqual(output.splitlines(), ["packages " + command, "resources " + command])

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
        remaining = preview.bundle_exceptions("brew 'git'\ncask 'browser'\n" + native, ["git"])
        self.assertNotIn("brew 'git'", remaining)
        self.assertNotIn("mas 'Editor'", remaining)
        self.assertNotIn("brew 'mas'", remaining)
        self.assertIn("cask 'browser'", remaining)
        self.assertIn("tap 'org/tools', 'https://example.org/tools'", remaining)
        self.assertIn("brew 'org/tools/cli', trusted: true", remaining)
        self.assertIn("brew 'new-unmirrored-formula'", remaining)

    def test_store_apply_uses_the_same_mas_as_its_plan(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            mise = root / "mise"
            mise.write_text("""#!/bin/sh
root=${0%/*}
case "$1 $2" in
  "which mas")
    if test -f "$root/planned"; then echo /other/bin/mas; else echo /selected/bin/mas; fi ;;
  "bootstrap plan")
    echo "$PATH" > "$root/planned"
    echo '{"resources":[{"action":"create","id":{"name":"mas:123"}}]}' ;;
  "bootstrap packages") echo "$PATH" > "$root/applied" ;;
  *) exit 9 ;;
esac
""")
            mise.chmod(0o755)
            preview.app_store(str(mise), "apply", {"PATH": "/usr/bin"})
            for step in ("planned", "applied"):
                self.assertEqual((root / step).read_text().strip(), "/selected/bin:/usr/bin")

    def test_install_routes_and_errors(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name, script in {
                "mise": """if [ "$1" = --version ]; then echo 2026.12.21; exit; fi
echo "$@" >> "$HOME/calls"
case "$1" in
  registry) echo "[]"; exit ;;
  ls) test "$#" = 3 || exit 8
      if test -f "$HOME/.config/mise/conf.d/mas.toml"; then
        cat "$HOME/with-mas"
      else cat "$HOME/without-mas"; fi; exit ;;
  which) echo "$HOME/selected/bin/mas"; exit ;;
  reshim) mkdir -p "$HOME/.local/share/mise/shims"
          for cmd in $(cat "$HOME/shims") mas; do ln -s "$HOME/mise" "$HOME/.local/share/mise/shims/$cmd"; done; exit ;;
esac
case "$MISE_CONFIG_DIR" in
  */packages) echo "env=$MISE_ENV" >> "$HOME/calls"
    for group in $(echo "$MISE_ENV" | tr , ' '); do
      file="$MISE_CONFIG_DIR/config.$group.toml"
      if test -f "$file" && grep -q "$(cat "$HOME/fail")" "$file"; then exit 17; fi
    done ;;
  */tools) test "$MISE_ENV" = mas || exit 20
    if grep -q "$(cat "$HOME/fail")" "$MISE_CONFIG_DIR/config.mas.toml"; then exit 17; fi ;;
  */t3) test "$*" = "bootstrap packages apply macos-app:t3-code-nightly --dry-run" || exit 21 ;;
  */appstore) echo "path=$PATH" >> "$HOME/calls"; cat "$MISE_CONFIG_DIR/config.toml" >> "$HOME/calls"
    if grep -q "$(cat "$HOME/fail")" "$MISE_CONFIG_DIR/config.toml"; then exit 17; fi ;;
  *) exit 19 ;;
esac
""",
                "brew": 'case "$*" in --version) echo "Homebrew 7.0.24"; exit ;; "list --cask") echo "font-iosevka-nerd-font google-chrome zed mole-app firefox iina localsend imageoptim keepingyouawake discord notion spotify alfred bambu-studio claude cleanshot forklift itsycal prusaslicer quicklook-video macusb maestral android-studio fork hammerspoon"; exit ;; esac\n'
                        'echo "$@" >> "$HOME/calls"\ncat >> "$HOME/calls"\n'
                        'if grep -q "mas .*TestFlight" "$HOME/calls"; then exit 17; fi',
                "pacman": 'test "$*" = "-Q omarchy"',
            }.items():
                binary = root / name
                binary.write_text("#!/bin/sh\n" + script + "\n")
                binary.chmod(0o755)

            expected_tools = ("ack rename create-dmg mattt/tap/mdexclude aria2 wget mosh gifsicle forgejo-cli getsentry/xcodebuildmcp/xcodebuildmcp age tealdeer getsentry/tools/sentry esptool fonttools xclogparser steipete/tap/sag leostera/cargo-gc/cargo-gc cargo-outdated cargo-update tmux ampcode/tap/ampcode gh httpie playwright-cli xcodes just jq cmake awscli neovim uv shellcheck swiftlint swiftformat xcbeautify xcsift cargo-nextest "
                              "stylua hyperfine oxipng sd dust lazygit golangci-lint go grex oha croc "
                              "bat git-delta tree-sitter-cli yt-dlp restic pi-coding-agent fd ripgrep "
                              "fzf zoxide starship sheldon eza go-task nanoxd/skl/skl").split()
            inventory = {tool: [{"installed": True}] for tool in preview.mise_tools.TOOLS["personal"]}
            (root / "shims").write_text(" ".join(preview.mise_tools.commands(inventory)))
            (root / "without-mas").write_text(json.dumps(inventory))
            (root / "with-mas").write_text(json.dumps(dict(inventory, mas=[{"installed": True}])))

            def invoke(platform, action, fail="never"):
                log = root / "calls"
                log.write_text("")
                env = dict(HOME=directory, PATH=directory + ":/usr/bin:/bin",
                           BOOTSTRAP_PROFILE="personal", OMARCHY_PROFILE="workstation")
                (root / "fail").write_text(fail)
                code = """import sys, os, types
import mise_packages
sys.platform = sys.argv.pop(1)
os.uname = lambda: types.SimpleNamespace(machine="arm64", sysname="Darwin", release="24.0")
mise_packages.check_cask_commands = lambda apps: None
mise_packages.recovery.HOMEBREW = mise_packages.Path.home()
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
            self.assertIn("ls --global --json", calls)
            for name in expected_tools:
                self.assertNotIn(f"brew '{name}'", calls)
            self.assertNotIn("tap 'nanoxd/skl'", calls)
            self.assertNotIn("brew 'nanoxd/skl/skl'", calls)
            self.assertNotIn("cask 'tuist'", calls)
            self.assertNotIn("jdx/arbitre", calls)
            self.assertLess(calls.index("bootstrap --only tools --yes"), calls.index("apply --manager mas --yes"))
            self.assertIn('"mas:899247664"', calls)
            self.assertIn("cask '1password-cli'", calls)
            self.assertIn("brew 'mobai-app/tap/simslim', trusted: true\n", calls)
            self.assertIn("cask 'karabiner-elements'", calls)
            self.assertIn("env=macos\n", calls)
            self.assertEqual(calls.count("apply --manager brew-cask --yes"), 2)
            for app in ("font-iosevka-nerd-font", "google-chrome", "zed", "mole-app", "firefox", "iina", "localsend", "imageoptim", "keepingyouawake", "discord", "notion", "spotify", "alfred", "bambu-studio", "claude", "cleanshot", "forklift", "itsycal", "prusaslicer", "quicklook-video", "macusb", "maestral", "android-studio", "fork", "hammerspoon"):
                self.assertNotIn(f"cask '{app}'", calls)
            self.assertNotIn("env=macos,bundle", calls)
            self.assertIn("brew 'openssl'", calls)
            self.assertNotIn('"brew:openssl"', calls)
            self.assertNotIn("brew 'git'", calls)
            self.assertEqual(link.readlink(), root / ".local/share/mise/shims/mas")
            for cmd in ("aria2c", "wget", "mosh", "mosh-client", "mosh-server", "gifsicle", "gifdiff", "fj", "xcodebuildmcp", "xcodebuildmcp-doctor", "age", "age-keygen", "age-inspect", "age-plugin-batchpass", "age-plugin-pq", "age-plugin-tag", "age-plugin-tagpq", "tldr", "sentry", "sentry-cli", "esptool", "espefuse", "espsecure", "esp_rfc2217_server", "esptool.py", "espefuse.py", "espsecure.py", "esp_rfc2217_server.py", "fonttools", "ttx", "pyftmerge", "pyftsubset", "xclogparser", "sag"):
                self.assertEqual((link.parent / cmd).readlink(), root / ".local/share/mise/shims" / cmd)
            for cmd in ("node", "npm", "npx"):
                self.assertTrue((link.parent / cmd).read_text().startswith("#!/bin/sh\n# bootstrap: mise launcher\n"))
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

    @patch.object(preview.mise_tools, "missing_tools", return_value=[])
    @patch.object(preview, "missing_dotfiles", return_value=[])
    def test_drift_preserves_both_scopes_and_prioritizes_errors(self, dots, tools):
        import contextlib
        import io
        with tempfile.TemporaryDirectory() as directory:
            mise = Path(directory) / "mise"
            mise.write_text("""#!/bin/sh
test "$*" = "bootstrap plan --unprivileged --json --detailed-exitcode" || exit 5
printf '{"scope":"%s"}' "$MISE_ENV"
case "$MISE_ENV" in
  omarchy) exit "$PACKAGES" ;;
  services) exit "$SERVICES" ;;
  *) exit 5 ;;
esac
""")
            mise.chmod(0o755)
            for packages_code, services_code, expected in ((0, 0, 0), (2, 0, 2), (0, 2, 2),
                                                           (1, 2, 1), (2, 1, 1), (2, 75, 1)):
                out = io.StringIO()
                env = dict(PACKAGES=str(packages_code), SERVICES=str(services_code))
                with patch("sys.platform", "linux"), contextlib.redirect_stdout(out):
                    result = preview.drift(mise, env, "omarchy", "worker")
                self.assertEqual(result, expected)
                self.assertEqual(json.loads(out.getvalue()), {
                    "packages": {"scope": "omarchy"}, "services": {"scope": "services"},
                    "tools": {"missing": []}, "dotfiles": {"missing": []}})
            tools.return_value = ["bun"]
            with patch("sys.platform", "linux"), contextlib.redirect_stdout(io.StringIO()):
                env.update(PACKAGES="0", SERVICES="0")
                self.assertEqual(preview.drift(mise, env, "omarchy", "worker"), 2)
                dots.side_effect = ValueError("foreign link")
                self.assertEqual(preview.drift(mise, env, "omarchy", "worker"), 1)

    def test_production_never_inherits_server_install_targets(self):
        names = preview.package_env("darwin", "production", "", preview=True)
        self.assertEqual(names, "production")
        items = packages(names)
        self.assertIn("brew:mise", items)
        self.assertIn("brew-cask:tailscale-app", items)
        self.assertFalse(set(items) & {"brew-cask:orbstack", "brew-cask:screens-connect",
                                       "brew-cask:zed", "brew:ffmpeg", "brew:handbrake"})
        for action in ("install", "apply", "dry-run"):
            with self.assertRaisesRegex(ValueError, "read-only"):
                preview.execute(preview.argparse.Namespace(action=action), "production")
        plan = subprocess.check_output(["/usr/bin/make", "-n", "plan"],
                                       env=dict(PATH="/usr/bin:/bin", BOOTSTRAP_PROFILE="production"))
        self.assertIn(b"mise_packages.py plan", plan)
        self.assertNotIn(b"mise_tools.py", plan)
        self.assertNotIn(b"apply", plan)
        for goals in ([], ["install"], ["apply"], ["plan", "brew"]):
            result = subprocess.run(["/usr/bin/make", "-n", *goals], capture_output=True,
                                    env=dict(PATH="/usr/bin:/bin", BOOTSTRAP_PROFILE="production"))
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(b"Production", result.stderr)

    @patch.object(preview.mise_tools, "missing_tools", return_value=[])
    @patch.object(preview, "missing_dotfiles", return_value=[])
    @patch("sys.platform", "darwin")
    def test_production_detects_missing_external_app_without_reinstall(self, dots, tools):
        import contextlib
        import io
        with tempfile.TemporaryDirectory() as directory:
            mise = Path(directory) / "mise"
            mise.write_text('#!/bin/sh\ntest "$2" = plan || exit 1\necho "{}"\n')
            mise.chmod(0o755)
            out = io.StringIO()
            with patch.object(Path, "is_dir", side_effect=[True, False, False]), contextlib.redirect_stdout(out):
                code = preview.drift(mise, {}, "production", "production")
            self.assertEqual(code, 2)
            self.assertEqual(json.loads(out.getvalue())["external_apps"]["missing"],
                             ["/Applications/Screens Connect.app"])
            with patch.object(Path, "is_dir", side_effect=[True, False, True]), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(preview.drift(mise, {}, "production", "production"), 0)
            tools.assert_called_with("production")
            dots.assert_called_with("server")

    @patch("sys.platform", "darwin")
    @patch.object(preview.mise_tools, "global_tools", return_value={})
    def test_mac_script_migration_preserves_production_inventory(self, _inventory):
        for profile in ("personal", "server"):
            self.assertTrue({"ack", "rename", "create-dmg", "mdexclude"} <=
                            set(preview.mise_tools.missing_tools(profile)))
        production = preview.mise_tools.missing_tools("production")
        self.assertNotIn("ack", production)
        self.assertNotIn("rename", production)
        self.assertNotIn("mdexclude", production)
        self.assertNotIn("create-dmg", production)
        self.assertIn("restic", production)

    def test_production_helpers_require_executable_matching_homebrew_files(self):
        import hashlib
        with tempfile.TemporaryDirectory() as temp:
            prefix = Path(temp)
            script = prefix / "Cellar/fzf/1/bin/fzf-tmux"
            script.parent.mkdir(parents=True)
            script.write_bytes(b"#!/bin/sh\nexit 0\n")
            (prefix / "bin").mkdir()
            link = prefix / "bin/fzf-tmux"
            link.symlink_to(script)
            digest = hashlib.sha256(script.read_bytes()).hexdigest()
            spec = f'checksum = "sha256:{digest}"'.encode()
            with patch.dict(preview.mise_tools.DECLARATIONS["macos"], {"http:fzf-tmux": spec}):
                self.assertFalse(preview.production_helper("fzf-tmux", prefix))
                script.chmod(0o755)
                self.assertTrue(preview.production_helper("fzf-tmux", prefix))
                script.write_bytes(b"changed")
                self.assertFalse(preview.production_helper("fzf-tmux", prefix))

    def test_global_pins_and_missing_companions_in_drift(self):
        selected = {"bun": [{"installed": True, "version": "1.4.2"}],
                    "node": [{"installed": False}], "python": [{"installed": True}]}
        with patch("sys.platform", "linux"), patch.object(preview.mise_tools, "global_tools", return_value=selected):
            missing = preview.mise_tools.missing_tools("worker")
        self.assertNotIn("bun", missing)
        self.assertIn("node", missing)
        self.assertIn("lazygit", missing)
        self.assertNotIn("xcodes", missing)

    def test_fleet_receipt_replaces_prior_result_without_plan_details(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(Path, "home", return_value=Path(directory)):
            receipt = Path(directory) / ".local/state/bootstrap/drift.json"
            for code, status in ((2, "drift"), (0, "clean"), (1, "unknown")):
                preview.record_drift("personal", code)
                result = json.loads(receipt.read_text())
                self.assertGreater(result.pop("checkedAt"), 0)
                repos = result.pop("repositories")
                self.assertEqual(repos["dotfiles"], {"state": "missing"})
                self.assertEqual(result, {"profile": "personal", "status": status})
            preview.record_drift("production", 0)
            self.assertNotIn("repositories", json.loads(receipt.read_text()))
            self.assertEqual(receipt.stat().st_mode & 0o777, 0o600)

    def test_failed_discovery_replaces_stale_clean_receipt(self):
        with tempfile.TemporaryDirectory() as home:
            result = subprocess.run(["/usr/bin/python3", "-B", "mise_packages.py", "drift", "--record"],
                                    cwd=ROOT, env={"PATH": home, "HOME": home}, capture_output=True)
            self.assertEqual(result.returncode, 1)
            self.assertIn(b"Install mise", result.stderr)
            receipt = Path(home) / ".local/state/bootstrap/drift.json"
            self.assertEqual(json.loads(receipt.read_text())["status"], "unknown")
