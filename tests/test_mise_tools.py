import json
import os
from pathlib import Path
import re
import subprocess
import shutil
import tempfile
import unittest

import mise_tools

ROOT = Path(__file__).resolve().parents[1]


class ToolTests(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.home = Path(home.name).resolve()
        self.config = self.home / ".config/mise/conf.d"
        self.bin = self.home / ".local/bin"
        self.log = self.home / "calls"
        self.mise = self.home / "mise"
        self.mise.write_text('''#!/bin/sh
set -e
case "$1" in
  ls)
    echo ls >> "$HOME/inventory"
    test "$MISE_OFFLINE" = 1
    test "$#" = 3
    /usr/bin/python3 -c '
import json, os, pathlib
tools = {}
if os.getenv("PIN"):
    tools[os.environ["PIN"]] = [{"installed": False}]
for f in pathlib.Path(".config/mise/conf.d").glob("bootstrap-*.toml"):
    tools[f.stem[10:]] = [{"installed": True}]
print(json.dumps(tools))' ;;
  registry) echo '[{"short":"cargo-nextest","backends":["aqua:nextest-rs/nextest/cargo-nextest"]}]' ;;
  install) echo "$*" >> "$HOME/calls" ;;
  bootstrap)
    if test -z "$MISE_ENV"; then
      MISE_ENV=$(sed -n 's/ = .*//p' "$MISE_CONFIG_DIR/config.toml" | sed 's|^"github:nanoxd/skl"$|skl|' | paste -sd, -)
    else
      MISE_ENV=$(for module in $(echo "$MISE_ENV" | tr , ' '); do
        sed -n 's/ = .*//p' "$MISE_CONFIG_DIR/config.$module.toml" || exit 1
      done | sed 's/"//g;s/^cargo://;s|^github:nanoxd/skl$|skl|' | paste -sd, -)
    fi
    echo "$* $MISE_ENV" >> "$HOME/calls"
    test "$FAIL" != yes || exit 5
    test "$4" != --dry-run || exit 0
    for name in $(echo "$MISE_ENV" | tr , ' '); do
      test -n "$name"
      mkdir -p "$HOME/.local/share/mise/shims"
      ln -s "$HOME/mise" "$HOME/.local/share/mise/shims/$name"
    done ;;
  reshim) exit 0 ;;
  *) exit 2 ;;
esac
''')
        self.mise.chmod(0o755)

    def run_tools(self, profile, *args, **env):
        script = 'import mise_tools,sys; sys.platform=sys.argv[1]; mise_tools.install(sys.argv[2], "--dry-run" in sys.argv)'
        return subprocess.run(["/usr/bin/python3", "-B", "-c", script,
                               "darwin" if profile in ("rust", "arbitre") else "linux", profile, *args],
                              cwd=ROOT, env=dict(HOME=str(self.home), PATH=f"{self.home}:/usr/bin:/bin",
                                                 MISE_GLOBAL_CONFIG_FILE="/unrelated", **env),
                              capture_output=True, text=True)

    def test_ambiguous_and_missing_commands_require_resolution(self):
        from unittest.mock import patch
        rows = [{"name": name, "path": "/bin/sh"} for name in ("unique", "duplicate", "duplicate")]
        with patch("subprocess.check_output", return_value=json.dumps(rows)), \
                patch.object(mise_tools, "tool_binary", return_value=None) as resolve:
            result = dict(mise_tools.binaries(["unique", "duplicate", "absent"]))
        self.assertEqual(result, {"unique": Path("/bin/sh"), "duplicate": None, "absent": None})
        self.assertEqual([call.args[1] for call in resolve.call_args_list], ["duplicate", "absent"])

    def test_setup_batches_rust_but_leaves_python_and_store_to_their_installers(self):
        subprocess.run(["/usr/bin/python3", "-B", "-c",
                        'import sys,mise_tools; sys.platform="darwin"; mise_tools.reconcile("personal", True, setup=True)'],
                       cwd=ROOT, check=True, env=dict(HOME=str(self.home), PATH=f"{self.home}:/usr/bin:/bin"))
        batch, = self.log.read_text().splitlines()
        tools = batch.split()[-1].split(",")
        self.assertTrue({"cargo-whatfeatures", "tuist", "bun"}.issubset(tools))
        self.assertFalse({"mas", "python"}.intersection(tools))

    def test_personal_preview_is_one_batch_and_preserves_pins(self):
        subprocess.run(["/usr/bin/python3", "-B", "-c",
                        'import sys, mise_tools; sys.platform="darwin"; mise_tools.reconcile("personal", True)'],
                       cwd=ROOT, check=True, env=dict(HOME=str(self.home), PIN="node",
                                                     PATH=f"{self.home}:/usr/bin:/bin"))
        self.assertEqual((self.home / "inventory").read_text().splitlines(), ["ls"])
        pin, batch = self.log.read_text().splitlines()
        self.assertEqual(pin, "install --dry-run node")
        tools = batch.split()[-1].split(",")
        self.assertNotIn("node", tools)
        self.assertTrue({"mas", "python", "tuist", "bun"}.issubset(tools))
        self.assertFalse(self.config.exists())

    def test_apply_adds_antigravity_everywhere_but_keeps_a_vendor_copy(self):
        def planned(platform, profile):
            self.log.write_text("")
            subprocess.run(["/usr/bin/python3", "-B", "-c",
                            'import sys, mise_tools; sys.platform=sys.argv[1]; mise_tools.reconcile(sys.argv[2], True)',
                            platform, profile],
                           cwd=ROOT, check=True, env=dict(HOME=str(self.home), PATH=f"{self.home}:/usr/bin:/bin"))
            return self.log.read_text().split()[-1].split(",")

        machines = (("darwin", "server"), ("darwin", "personal"), ("linux", "worker"), ("linux", "workstation"))
        for machine in machines:
            self.assertIn("agy", planned(*machine), machine)
        # Onyx kept a shim whose version was no longer selected.
        (self.home / "agy").symlink_to(self.mise)
        for machine in machines:
            self.assertIn("agy", planned(*machine), machine)
        # The vendor folder is not on this PATH, as in some noninteractive shells.
        self.bin.mkdir(parents=True)
        (self.bin / "agy").symlink_to("/usr/bin/true")
        for machine in machines:
            self.assertNotIn("agy", planned(*machine), machine)

    def test_new_tool_needs_only_a_profile_declaration(self):
        repo = self.home / "bootstrap"
        shutil.copytree(mise_tools.CONFIG, repo / "provisioning/tools")
        for name in ("mise_tools.py", "mise_shims.py", "mise_env.py", "profiles.py"):
            shutil.copy(ROOT / name, repo)
        for layer, tool in (("portable", "difftastic"), ("omarchy", "bottom"),
                            ("workstation", "watchexec")):
            with (repo / f"provisioning/tools/config.{layer}.toml").open("a") as file:
                file.write(f'{tool} = "latest"\n')
        for profile, expected in (("server", {"difftastic"}), ("personal", {"difftastic"}),
                                  ("omarchy-worker", {"difftastic", "bottom"}),
                                  ("omarchy-workstation", {"difftastic", "bottom", "watchexec"})):
            subprocess.run(["/usr/bin/python3", "-B", "mise_tools.py", profile, "--dry-run"],
                           cwd=repo, check=True, env=dict(HOME=str(self.home),
                           PATH=f"{self.home}:/usr/bin:/bin"))
            selected = set(self.log.read_text().splitlines()[-1].split()[-1].split(","))
            self.assertEqual(selected & {"difftastic", "bottom", "watchexec"}, expected)

    def test_http_executable_requires_a_digest(self):
        from unittest.mock import patch
        row = '"http:example" = { version = "1", url = "https://example.org/tool" }'
        with patch.object(mise_tools, "CONFIG", self.home):
            (self.home / "config.test.toml").write_text("[tools]\n" + row + "\n")
            with self.assertRaisesRegex(ValueError, "Invalid"):
                mise_tools.profile_defaults("test")

    def test_duplicate_layer_cannot_silently_override_a_pin(self):
        with self.assertRaisesRegex(ValueError, "Duplicate tools"):
            mise_tools.compose(("common", "common"))

    def test_destination_collision_stops_before_repairing_pins(self):
        from unittest.mock import patch
        env = dict(HOME=str(self.home), PATH=f"{self.home}:/usr/bin:/bin")
        for pair in (("demo", "npm:demo"), ("http:fzf-preview.sh", "fzf-preview-sh")):
            tools = dict.fromkeys(("uv", *pair), b"")
            with self.subTest(pair=pair), patch.dict(os.environ, env, clear=True), \
                    patch.dict(mise_tools.TOOLS, {"example": tools}):
                with self.assertRaisesRegex(ValueError, "both require .*bootstrap-"):
                    mise_tools.install_groups(["example"], False, {"uv": [{"installed": False}]})
                self.assertFalse(self.log.exists())
                self.assertFalse(self.config.exists())

    def test_machine_profiles_batch_tools_and_keep_personal_apps_scoped(self):
        for profile, include, exclude in (
                ("server", {"gh", "bun", "arbitre", "xcodes", "node"}, {"tuist", "mas", "amp"}),
                ("personal", {"gh", "bun", "arbitre", "tuist", "pipx:httpie", "npm:@playwright/cli"}, {"mas"}),
                ("omarchy-worker", {"bun", "node", "uv", "just"}, {"go", "java", "tmux", "tuist"}),
                ("omarchy-workstation", {"bun", "node", "uv", "go", "java"}, {"xcodes", "tuist"})):
            with self.subTest(profile=profile):
                self.log.write_text("")
                result = self.run_tools(profile, "--dry-run")
                self.assertEqual(result.returncode, 0, result.stderr)
                call, = self.log.read_text().splitlines()
                self.assertTrue(call.startswith("bootstrap --only tools --dry-run "))
                names = set(call.split()[-1].replace('"', '').split(","))
                self.assertTrue({"gh", "ripgrep", "opencode"} <= names)
                self.assertTrue({"lazygit", "fzf", "eza", "starship", "zoxide"} <= names)
                for script in ("http:fzf-preview.sh", "http:fzf-tmux", "http:ack", "http:rename",
                               "http:create-dmg", "github:mattt/mdexclude"):
                    self.assertEqual(script in names, profile in ("server", "personal"))
                for tool in ("sheldon", "github:leostera/cargo-gc", "cargo-update", "cargo-outdated"):
                    self.assertEqual(tool in names, profile in ("server", "personal"))
                self.assertEqual("yt-dlp" in names, profile in ("server", "personal"))
                self.assertEqual("tealdeer" in names, profile == "personal")
                self.assertEqual("amp" in names, profile == "personal")
                self.assertEqual("tmux" in names, profile != "omarchy-worker")
                self.assertFalse(include - names)
                self.assertFalse(exclude & names)
                self.assertFalse(self.config.exists())

    def test_preserve_fleet_tuist_link_and_reject_foreign_binary(self):
        import mise_shims
        data = self.home / "data"
        (data / "shims").mkdir(parents=True)
        (data / "shims/tuist").symlink_to(self.mise)
        self.bin.mkdir(parents=True)
        link = self.bin / "tuist"
        link.symlink_to(self.mise)
        mise_shims.ensure_shims(self.home, data, ["tuist"], self.bin)
        self.assertEqual(link.readlink(), self.mise)
        link.unlink()
        link.symlink_to("/bin/sh")
        with self.assertRaisesRegex(ValueError, "Refusing"):
            mise_shims.ensure_shims(self.home, data, ["tuist"], self.bin)

    def test_replaces_only_the_tuist_default_bootstrap_wrote(self):
        from unittest.mock import patch
        self.config.mkdir(parents=True)
        written = self.config / "bootstrap-tuist.toml"
        elsewhere = self.home / ".config/mise/config.toml"
        old, new = '[tools]\ntuist = "latest"\n', '[tools]\ntuist = "4.212.0"\n'
        custom = '[tools]\ntuist = "4.218.2"\n'

        def apply(text, source, preview=False):
            written.write_text(text)
            selected = {"tuist": [{"installed": True, "source": {"path": str(source)}}]}
            with patch.dict(os.environ, HOME=str(self.home), PATH=f"{self.home}:/usr/bin:/bin"), \
                    patch.dict(mise_tools.TOOLS, sample={"tuist": mise_tools.TOOLS["personal"]["tuist"]}), \
                    patch.object(mise_tools, "ensure_shims"):
                for name in ("MISE_CONFIG_DIR", "XDG_CONFIG_HOME"):
                    os.environ.pop(name, None)
                mise_tools.install_groups(("sample",), preview, selected)
                return mise_tools.superseded("tuist", selected["tuist"]), written.read_text()

        self.assertEqual(apply(old, written, preview=True), (True, old))
        self.assertEqual(apply(old, written), (False, new))
        self.log.unlink()
        # A pin edited here, or a selection in the owner's own config, stays.
        self.assertEqual(apply(custom, written), (False, custom))
        self.assertEqual(apply(old, elsewhere), (False, old))
        self.assertFalse(self.log.exists())

    def test_unresolved_seeded_mas_uses_existing_declaration(self):
        self.config.mkdir(parents=True)
        target = self.config / "mas.toml"
        target.write_text('[tools]\nmas = "latest"\n')
        original = target.stat().st_ino
        result = self.run_tools("mas", "--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.log.read_text(), "install --dry-run mas\n")
        self.assertEqual(target.stat().st_ino, original)
        self.assertFalse(self.bin.exists())
        target.write_text('[tools]\nmas = "6"\n')
        self.assertNotEqual(self.run_tools("mas").returncode, 0)
        self.assertEqual(self.log.read_text(), "install --dry-run mas\n")

    def test_xcodes_bootstraps_before_full_developer_profile(self):
        result = self.run_tools("xcodes")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.log.read_text().splitlines(), ["bootstrap --only tools --yes xcodes,conda:aria2"])
        self.assertTrue((self.config / "bootstrap-xcodes.toml").is_file())

    def test_audit_rejects_missing_companion_without_installing(self):
        self.mise.write_text("""#!/bin/sh
test "$MISE_OFFLINE" = 1 && test "$MISE_INSTALL_MISSING_TOOLS" = 0 || exit 2
test "$1" = which || exit 3
if test "$2" = ctest; then echo "$HOME/absent"; else echo /bin/sh; fi
""")
        result = subprocess.run(["/usr/bin/python3", "-B", "mise_tools.py", "developer", "--audit"],
                                cwd=ROOT, env=dict(HOME=str(self.home), PATH=str(self.home)),
                                capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Missing executable for ctest", result.stderr)

    def test_portable_tools_keep_existing_uv_and_exclude_apple_tools(self):
        result = self.run_tools("portable", PIN="uv")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.log.read_text().splitlines(), [
            "install uv", "bootstrap --only tools --yes shellcheck,cargo-nextest,stylua,hyperfine,bat,delta,fd,jq,cmake,just"])
        self.assertCountEqual([p.name for p in self.config.iterdir()],
                              ["bootstrap-shellcheck.toml", "bootstrap-cargo-nextest.toml",
                               "bootstrap-stylua.toml", "bootstrap-hyperfine.toml", "bootstrap-bat.toml",
                               "bootstrap-delta.toml", "bootstrap-fd.toml", "bootstrap-jq.toml",
                               "bootstrap-cmake.toml", "bootstrap-just.toml"])

    def test_arbitre_default_and_repeat(self):
        for _ in range(2):
            result = self.run_tools("arbitre")
            self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('arbitre = "3.2.0"', (self.config / "bootstrap-arbitre.toml").read_text())
        self.assertEqual(self.log.read_text().splitlines(), ["bootstrap --only tools --yes arbitre"])

    def test_skl_uses_pinned_prebuilt_release_once(self):
        for _ in range(2):
            result = self.run_tools("skl")
            self.assertEqual(result.returncode, 0, result.stderr)
        config = (self.config / "bootstrap-skl.toml").read_text()
        self.assertIn('"github:nanoxd/skl" = "0.5.1"', config)
        self.assertEqual(self.log.read_text().splitlines(), ["bootstrap --only tools --yes skl"])

    def test_partial_python_tools_use_selected_uv_inside_isolated_config(self):
        self.mise.write_text("""#!/bin/sh
case "$1" in
  ls) echo '{"uv":[{"installed":true,"active":true,"version":"0.13.2"}]}' ;;
  which) test "$2" = uv && echo /tools/bin/uv ;;
  bootstrap)
    test "$4" = --dry-run && test "$MISE_UV_VERSION" = 0.13.2 &&
    test "$UV_PYTHON_PREFERENCE" = only-managed &&
    grep -q 'pipx:fonttools' "$MISE_CONFIG_DIR/config.toml" &&
    ! grep -q '^uv =' "$MISE_CONFIG_DIR/config.toml" ;;
  *) exit 5 ;;
esac
""")
        result = self.run_tools("server", "--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.config.exists())

    def test_worker_then_workstation_preserves_node(self):
        result = self.run_tools("worker")
        self.assertEqual(result.returncode, 0, result.stderr)
        node = self.config / "bootstrap-node.toml"
        self.assertEqual(node.read_text(), '[tools]\nnode = "26.15.1"\n')
        self.assertEqual(list(self.config.iterdir()), [node])
        node.write_text('[tools]\nnode = "24"\n')
        for _ in range(2):
            result = self.run_tools("workstation")
            self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('node = "24"', node.read_text())
        self.assertIn('java = "temurin-21"', (self.config / "bootstrap-java.toml").read_text())
        self.assertIn('go = "latest"', (self.config / "bootstrap-go.toml").read_text())
        self.assertEqual(self.log.read_text().splitlines(), [
            "bootstrap --only tools --yes node", "bootstrap --only tools --yes java,go,tmux"])

    def test_omarchy_recovery_does_not_need_bootstrap_support(self):
        result = self.run_tools("worker", BOOTSTRAP_BACKEND="native")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.log.read_text(), "install\n")
        self.assertIn('node = "26.15.1"', (self.config / "bootstrap-node.toml").read_text())

    def test_missing_pinned_version_installs_by_name(self):
        result = self.run_tools("worker", PIN="node")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.log.read_text(), "install node\n")
        self.assertFalse(self.config.exists())

    def test_preview_and_failed_install_never_activate_defaults(self):
        result = self.run_tools("rust", "--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("--dry-run", self.log.read_text())
        self.assertFalse(self.config.exists())
        self.assertNotEqual(self.run_tools("rust", FAIL="yes").returncode, 0)
        self.assertFalse(self.config.exists())
        self.assertFalse(self.bin.exists())

    def test_rust_recovery_parity_and_links(self):
        crates = ["cargo-whatfeatures", "proximity-sort"]
        cargo = self.home / "cargo"
        cargo.write_text('#!/bin/sh\necho "$*" >> "$HOME/native"\n')
        cargo.chmod(0o755)
        subprocess.run([ROOT / "Cargofile"], check=True, env=dict(HOME=str(self.home), PATH=str(self.home)))
        self.assertEqual((self.home / "native").read_text().splitlines(),
                         ["install --locked cargo-whatfeatures", "install --locked proximity-sort"])
        for _ in range(2):
            result = self.run_tools("rust")
            self.assertEqual(result.returncode, 0, result.stderr)
        for crate in crates:
            self.assertIn(f'"cargo:{crate}" = "latest"', (self.config / f"bootstrap-{crate}.toml").read_text())
            self.assertEqual((self.bin / crate).readlink(), self.home / ".local/share/mise/shims" / crate)

    def test_python_and_pip_share_dedicated_shims_without_changing_fleet(self):
        from unittest.mock import patch
        self.bin.mkdir(parents=True)
        fleet = self.bin / "python3"
        fleet.symlink_to("/usr/bin/python3")
        shims = self.home / ".local/share/mise/shims"
        shims.mkdir(parents=True)
        for name in ("python", "python3", "pip", "pip3"):
            (shims / name).symlink_to(self.mise)
        dedicated = self.home / ".local/share/bootstrap/mise-python/bin"
        with patch.dict(os.environ, HOME=str(self.home), PATH=str(self.home) + ":/usr/bin:/bin",
                        PIN="python", clear=True):
            mise_tools.install("python", preview=False, directory=dedicated)
        for name in ("python", "python3", "pip", "pip3"):
            self.assertTrue(os.access(dedicated / name, os.X_OK))
            self.assertIn(str(shims / name), (dedicated / name).read_text())
        self.assertEqual(fleet.readlink(), Path("/usr/bin/python3"))

    def test_explicit_backend_pin_is_repaired_by_its_original_name(self):
        pin = "aqua:nextest-rs/nextest/cargo-nextest"
        result = self.run_tools("portable", "--dry-run", PIN=pin)
        self.assertEqual(result.returncode, 0, result.stderr)
        repair, defaults = self.log.read_text().splitlines()
        self.assertEqual(repair, "install --dry-run " + pin)
        self.assertNotIn("cargo-nextest", defaults)
        self.assertIn("shellcheck", defaults)

    def test_installed_aqua_pin_satisfies_worker_drift(self):
        from unittest.mock import patch
        pin = "aqua:nextest-rs/nextest/cargo-nextest"
        with patch.dict(os.environ, HOME=str(self.home), PATH=str(self.home) + ":/usr/bin:/bin"), \
                patch.object(mise_tools.sys, "platform", "linux"), \
                patch.object(mise_tools, "global_tools", return_value={pin: [{"installed": True}]}):
            missing = mise_tools.missing_tools("worker")
        self.assertNotIn("cargo-nextest", missing)
        self.assertIn("shellcheck", missing)
