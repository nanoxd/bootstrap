from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


class CliInstallTests(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.home = Path(workspace.name)
        self.log = self.home / "commands"
        self.bin = self.home / "bin"
        self.bin.mkdir()
        # A system uv would skip the fresh-install paths.
        for command in ("make", "env", "uname", "sh", "bash", "cat", "mkdir", "cp", "ln"):
            (self.bin / command).symlink_to(shutil.which(command))
        for name in ("Makefile", "cli_installs.py", "mise_env.py"):
            shutil.copyfile(Path(__file__).resolve().parents[1] / name, self.home / name)
        # Keep even a wrongly scheduled app install inside this temporary home.
        (self.home / "install-muse").write_text("raise SystemExit('unexpected Muse install')")

        self.tool("curl", """
while [ "$1" != -o ]; do url=$1; shift; done
echo "$url" >> "$HOME/commands"
cat > "$2" <<'SCRIPT'
set -e
echo executed >> "$HOME/commands"
if [ "$CODEX_NON_INTERACTIVE" = 1 ]; then
    name=codex
elif [ "$UV_NO_MODIFY_PATH" = 1 ] && [ "$UV_INSTALL_DIR" = "$HOME/.local/bin" ]; then
    name=uv
elif [ "$*" = "-y --no-modify-path --default-toolchain stable" ]; then
    mkdir -p "$HOME/.cargo/bin"
    cp /usr/bin/true "$HOME/.cargo/bin/rustup"
    exit
elif [ "$SHELL" = /bin/sh ] && [ "$GROK_BIN_DIR" = "$HOME/.local/bin" ]; then
    name=grok
elif [ -n "$BASH_VERSION" ]; then
    name=claude
else
    exit 5
fi
mkdir -p "$HOME/.local/bin"
cp /usr/bin/true "$HOME/.local/bin/$name"
SCRIPT
exit "${DOWNLOAD_STATUS:-0}"
""")

        self.tool("brew", """if [ "$1" = --prefix ]; then echo "$HOME"; exit; fi
echo "brew $*" >> "$HOME/commands"
cp /usr/bin/true "$HOME/bin/agy"
""")

    def tool(self, name, body):
        path = self.bin / name
        path.write_text("#!/bin/sh\n" + body)
        path.chmod(0o755)

    def cli(self, *options, **env):
        return subprocess.run(["make", "cli", *options], cwd=self.home, capture_output=True, text=True,
                              env=dict(HOME=str(self.home), PATH=str(self.bin), **env))

    def test_fresh_server_then_rerun_preserves_installs(self):
        result = self.cli("BOOTSTRAP_BACKEND=native")
        self.assertEqual(result.returncode, 0, result.stderr)
        again = self.cli("BOOTSTRAP_BACKEND=native")
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertEqual(self.log.read_text().splitlines(), [
            "https://sh.rustup.rs", "executed",
            "https://chatgpt.com/codex/install.sh", "executed",
            "https://claude.ai/install.sh", "executed",
            "brew install --cask antigravity-cli",
            "https://astral.sh/uv/install.sh", "executed",
        ])

    @unittest.skipUnless(sys.platform == "darwin", "agent CLIs are linked into ~/.local/bin on Macs only")
    def test_mise_installs_only_missing_agent_and_preserves_vendor_binary(self):
        repo = Path(__file__).resolve().parents[1]
        for filename in ("mise_tools.py", "mise_shims.py", "mise_env.py", "profiles.py"):
            shutil.copyfile(repo / filename, self.home / filename)
        shutil.copytree(repo / "provisioning/tools", self.home / "provisioning/tools")
        vendor = self.home / ".local/bin/claude"
        vendor.parent.mkdir(parents=True)
        vendor.symlink_to("/usr/bin/true")
        self.tool("mise", """
case "$1" in
  ls) echo '{}' ;;
  bootstrap)
    /usr/bin/grep -q "^codex =" "$MISE_CONFIG_DIR/config.toml" || exit 2
    ! /usr/bin/grep -q "^claude =" "$MISE_CONFIG_DIR/config.toml" || exit 2
    echo "$*" >> "$HOME/commands"
    mkdir -p "$HOME/.local/share/mise/shims"
    cp /usr/bin/true "$HOME/.local/share/mise/shims/codex" ;;
  *) exit 3 ;;
esac""")
        for name in ("claude", "codex", "codex"):
            result = self.cli("BOOTSTRAP_BACKEND=mise", "CLI_ITEM=" + name)
            self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.log.read_text().splitlines(), ["bootstrap --only tools --yes"])
        self.assertEqual(vendor.readlink(), Path("/usr/bin/true"))
        self.assertEqual((vendor.parent / "codex").resolve(), self.home.resolve() / ".local/share/mise/shims/codex")

    def test_native_grok_is_personal_and_leaves_startup_files_alone(self):
        server = self.cli("BOOTSTRAP_BACKEND=native", "CLI_ITEM=grok")
        self.assertNotEqual(server.returncode, 0)
        self.assertFalse(self.log.exists())
        # The stub installs grok only if the vendor script would skip startup files.
        result = self.cli("BOOTSTRAP_BACKEND=native", "BOOTSTRAP_PROFILE=personal", "CLI_ITEM=grok",
                          SHELL="/bin/zsh")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.log.read_text().splitlines(), ["https://x.ai/cli/install.sh", "executed"])
        self.assertTrue((self.home / ".local/bin/grok").is_file())

    def test_existing_uv_on_path_skips_fallback(self):
        self.tool("uv", 'test "$1" = --version')
        result = self.cli("CLI_ITEM=uv")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.log.exists())

    def test_partial_script_is_never_executed(self):
        result = self.cli("BOOTSTRAP_BACKEND=native", "CLI_ITEM=codex", DOWNLOAD_STATUS="18")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.log.read_text().splitlines(), ["https://chatgpt.com/codex/install.sh"])

    def test_app_installer_preserves_existing_copy(self):
        from cli_installs import Installer

        app = self.home / "Example.app"
        installer = Installer("example", "apps", str(app), ("mkdir", str(app)), personal=True)
        installer.install()
        self.assertTrue(app.is_dir())
        installer.install()  # mkdir would fail if the installer ran twice.

    def test_server_rejects_personal_installer_before_running_commands(self):
        result = self.cli("CLI_ITEM=muse")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("outside the selected profile", result.stderr)
        self.assertFalse(self.log.exists())

    def test_nightly_installs_once_from_isolated_mise_config(self):
        from dataclasses import replace
        from unittest.mock import patch
        import os
        from cli_installs import T3, selected, t3_install

        self.assertNotIn(T3, selected("server"))
        self.assertIn(T3, selected("personal"))
        self.tool("mise", """
set -e
test -f "$MISE_CONFIG_DIR/config.$MISE_ENV.toml"
test -z "$MISE_GLOBAL_CONFIG_FILE"
echo "$*" >> "$HOME/commands"
if [ "$5" = --yes ]; then mkdir "$HOME/Nightly.app"; fi
""")
        app = replace(T3, target=str(self.home / "Nightly.app"))
        with patch.dict(os.environ, HOME=str(self.home), PATH=str(self.bin),
                        MISE_GLOBAL_CONFIG_FILE="/unrelated"):
            t3_install(preview=True)
            self.assertFalse(app.installed())
            app.install()
            app.install()
        self.assertEqual(self.log.read_text().splitlines(), [
            "bootstrap packages apply macos-app:t3-code-nightly --dry-run",
            "bootstrap packages apply macos-app:t3-code-nightly --yes"])

    def test_rust_profile_repairs_components_on_repeat_without_other_tools(self):
        repo = Path(__file__).resolve().parents[1]
        shutil.copytree(repo / "provisioning/rust", self.home / "provisioning/rust")
        self.tool("mise", """
set -e
test "$MISE_CONFIG_DIR" = "$HOME/provisioning/rust" || test "$MISE_CONFIG_DIR" = "/private$HOME/provisioning/rust"
test -z "$MISE_ENV"
echo "$*" >> "$HOME/commands"
mkdir -p "$HOME/.cargo/bin"
cp /usr/bin/true "$HOME/.cargo/bin/rustup"
""")
        for _ in range(2):
            result = self.cli("BOOTSTRAP_BACKEND=mise", "CLI_STAGE=early", MISE_ENV="other")
            self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.log.read_text().splitlines(), ["bootstrap --only tools --yes"] * 2)
