from pathlib import Path
import subprocess
import tempfile
import unittest


class TokenPassTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.config = self.home / ".config/opencode/opencode.json"
        self.calls = self.home / "args"
        npx = self.home / "npx"
        npx.write_text("""#!/bin/sh
set -eu
printf '%s\\n' "$@" > args
touch .config/opencode/opencode.json
exit "${RESULT:-0}"
""")
        npx.chmod(0o700)

    def run_setup(self, platform, result=0):
        return subprocess.run([
            "/usr/bin/python3", "-B", "-c",
            "import sys, opencode_token_pass as setup; sys.platform=sys.argv[1]; sys.exit(setup.main())",
            platform], cwd=Path(__file__).resolve().parents[1], capture_output=True,
            env=dict(HOME=str(self.home), PATH=f"{self.home}:/usr/bin:/bin", RESULT=str(result)))

    def test_linux_scoped_interactive_setup_and_private_files(self):
        self.assertEqual(self.run_setup("linux").returncode, 0)
        self.assertEqual(self.calls.read_text().splitlines(), [
            "--yes", "vercel@latest", "token-pass", "setup", "--agent", "opencode",
            "--agent-config", f"opencode={self.config}"])
        self.assertEqual(self.config.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.calls.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.config.parent.stat().st_mode & 0o777, 0o700)

    def test_existing_linux_files_stay_private_on_failure(self):
        self.config.parent.mkdir(parents=True)
        backup = self.config.with_suffix(".json.bak")
        for path in (self.config, backup):
            path.write_text("original")
            path.chmod(0o644)
        self.assertEqual(self.run_setup("linux", 1).returncode, 1)
        for path in (self.config, backup):
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(path.read_text(), "original")

    def test_macos_avoids_managed_shell_file_and_propagates_failure(self):
        self.assertEqual(self.run_setup("darwin", 7).returncode, 7)
        self.assertEqual(self.calls.read_text().splitlines()[-2:], [
            "--shell-rc", str(self.home / ".config/fish/conf.d/vercel-token-pass.fish")])

    def test_refuses_redirected_config_backup_and_checkout(self):
        self.config.parent.mkdir(parents=True)
        for path in (self.config, self.config.with_suffix(".json.bak")):
            path.symlink_to(self.home / "elsewhere")
            self.assertNotEqual(self.run_setup("linux").returncode, 0)
            path.unlink()
        (self.config.parent / ".git").touch()
        self.assertNotEqual(self.run_setup("linux").returncode, 0)
        self.assertFalse(self.calls.exists())
