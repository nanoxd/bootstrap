from pathlib import Path
import shutil
import subprocess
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
        # A system uv or Graphviz dot would skip the fresh-install paths.
        for command in ("make", "env", "uname", "sh", "bash", "cat", "mkdir", "cp"):
            (self.bin / command).symlink_to(shutil.which(command))
        for name in ("Makefile", "cli_installs.py"):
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
    cp "$HOME/bin/cargo" "$HOME/.cargo/bin/rustup"
    exit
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
        self.tool("cargo", """
test -x "$HOME/.cargo/bin/rustup" || exit 1
echo "$*" >> "$HOME/commands"
cp /usr/bin/true "$HOME/.cargo/bin/dot"
""")

    def tool(self, name, body):
        path = self.bin / name
        path.write_text("#!/bin/sh\n" + body)
        path.chmod(0o755)

    def cli(self, *options, **env):
        return subprocess.run(["make", "cli", *options], cwd=self.home, capture_output=True, text=True,
                              env=dict(HOME=str(self.home), PATH=str(self.bin), **env))

    def test_mise_default_and_interrupted_migration_skip_legacy_linker(self):
        result = self.cli("CLI_STAGE=early", "BOOTSTRAP_BACKEND=mise")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((self.home / ".cargo/bin/dot").exists())
        state = self.home / ".bootstrap-dotfiles"
        state.mkdir()
        (state / "pending").touch()
        result = self.cli("CLI_STAGE=early", "DOTFILES_BACKEND=native")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((self.home / ".cargo/bin/dot").exists())

    def test_fresh_server_then_rerun_preserves_installs(self):
        result = self.cli("DOTFILES_BACKEND=native")
        self.assertEqual(result.returncode, 0, result.stderr)
        again = self.cli("DOTFILES_BACKEND=native")
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertEqual(self.log.read_text().splitlines(), [
            "https://sh.rustup.rs", "executed",
            "install --locked --git https://github.com/ubnt-intrepid/dot.git "
            "--rev 42504955722ca148a6749a7e02b70bb9fe760e7e",
            "https://chatgpt.com/codex/install.sh", "executed",
            "https://claude.ai/install.sh", "executed",
            "https://astral.sh/uv/install.sh", "executed",
        ])

    def test_existing_uv_on_path_skips_fallback(self):
        self.tool("uv", 'test "$1" = --version')
        result = self.cli("CLI_ITEM=uv")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.log.exists())

    def test_partial_script_is_never_executed(self):
        result = self.cli("CLI_ITEM=codex", DOWNLOAD_STATUS="18")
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
